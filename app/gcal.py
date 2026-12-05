"""Google Calendar, written through a Google service account.

A service account is a robot Google account with its own key file. Share
the family calendar with its email address ("Make changes to events") and
it can add, move and delete events on that calendar, and nothing else of
yours. It needs no sign-in on the mini PC and nothing expires. Setup is in
docs/setup.md ("Google Calendar").

Settings in .env:

    HOME_BASE_CALENDAR=google
    GOOGLE_CALENDAR_ID=...@group.calendar.google.com   (or your Gmail address)
    GOOGLE_SERVICE_ACCOUNT_FILE=/home/nic/home-base-calendar.json

Only `family_calendar.py` uses this; tests pass a stand-in with the same
methods (find_same, insert, update, delete).

    python -m app.gcal check      # can it see the calendar?
"""

import json
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import httpx
import jwt

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/calendar/v3"
SCOPE = "https://www.googleapis.com/auth/calendar.events"


class NotSetUp(RuntimeError):
    """Google Calendar settings are missing. The text says what to set."""


class GoogleError(RuntimeError):
    pass


class GoogleCalendar:
    name = "Google Calendar"

    def __init__(self, calendar_id, key, zone, client=None):
        """`key`: the service account's key file, parsed."""
        self.calendar_id = calendar_id
        self.key = key
        self.zone = zone
        self.client = client or httpx.Client(timeout=20)
        self._token, self._token_until = None, 0

    @classmethod
    def from_env(cls, zone):
        calendar_id = os.environ.get("GOOGLE_CALENDAR_ID", "").strip()
        key_file = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE", "").strip()
        if not calendar_id or not key_file:
            raise NotSetUp("Google Calendar isn't set up: put GOOGLE_CALENDAR_ID and "
                           "GOOGLE_SERVICE_ACCOUNT_FILE in .env (docs/setup.md).")
        path = Path(key_file).expanduser()
        try:
            key = json.loads(path.read_text())
        except (OSError, ValueError) as err:
            raise NotSetUp(f"Can't read the Google key file {path}: {err}") from None
        if key.get("type") != "service_account" or "private_key" not in key:
            raise NotSetUp(f"{path} isn't a service account key file.")
        return cls(calendar_id, key, zone)

    # --- the Google API -------------------------------------------------------

    def _access_token(self):
        if self._token and time.time() < self._token_until - 60:
            return self._token
        now = int(time.time())
        claims = {"iss": self.key["client_email"], "scope": SCOPE,
                  "aud": self.key.get("token_uri", TOKEN_URL), "iat": now, "exp": now + 3600}
        assertion = jwt.encode(claims, self.key["private_key"], algorithm="RS256")
        res = self.client.post(self.key.get("token_uri", TOKEN_URL), data={
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion})
        if res.status_code != 200:
            raise GoogleError(f"Google sign-in failed ({res.status_code}): {res.text[:200]}")
        body = res.json()
        self._token, self._token_until = body["access_token"], now + body.get("expires_in", 3600)
        return self._token

    def _call(self, method, path, **kwargs):
        url = f"{API}/calendars/{quote(self.calendar_id, safe='')}/events{path}"
        res = self.client.request(method, url, headers={
            "Authorization": f"Bearer {self._access_token()}"}, **kwargs)
        if res.status_code == 404 and method != "GET":
            return None
        if res.status_code == 409:
            return "exists"
        if res.status_code >= 400:
            hint = ""
            if res.status_code in (403, 404):
                hint = (" Check that the calendar is shared with "
                        f"{self.key.get('client_email')} with 'Make changes to events'.")
            raise GoogleError(f"Google Calendar said {res.status_code}: {res.text[:200]}{hint}")
        return res.json() if res.content else {}

    def _body(self, event):
        body = {"summary": event["title"], "location": event.get("location") or "",
                "description": event.get("notes") or ""}
        if event.get("start"):
            start = f"{event['day']}T{event['start']}:00"
            end_time = event.get("end") or _plus_hour(event["start"])
            end_day = event["day"] if end_time > event["start"] else _next_day(event["day"])
            body["start"] = {"dateTime": start, "timeZone": self.zone.key}
            body["end"] = {"dateTime": f"{end_day}T{end_time}:00", "timeZone": self.zone.key}
        else:
            body["start"] = {"date": event["day"]}
            body["end"] = {"date": _next_day(event["day"])}
        return body

    # --- what family_calendar.py uses ----------------------------------------

    def find_same(self, event, words):
        """The id of an event already on the calendar at the same start that
        looks like this one (its title has the same title, or all of `words`),
        e.g. one somebody added by hand. None if there isn't one."""
        if not event.get("start"):
            begin = datetime.fromisoformat(event["day"]).replace(tzinfo=self.zone)
        else:
            begin = datetime.fromisoformat(f"{event['day']}T{event['start']}").replace(
                tzinfo=self.zone)
        found = self._call("GET", "", params={
            "timeMin": (begin - timedelta(minutes=1)).isoformat(),
            "timeMax": (begin + timedelta(minutes=1)).isoformat(),
            "singleEvents": "true", "maxResults": 50})
        title = event["title"].lower()
        for item in (found or {}).get("items", []):
            if item.get("status") == "cancelled":
                continue
            starts = item.get("start", {})
            when = starts.get("dateTime") or starts.get("date")
            if event.get("start") and starts.get("dateTime"):
                if datetime.fromisoformat(when.replace("Z", "+00:00")) != begin:
                    continue
            summary = (item.get("summary") or "").lower()
            if summary == title or (words and all(w.lower() in summary for w in words)):
                return item["id"]
        return None

    def insert(self, event, event_id):
        """Add it with our own id. Returns the id (also when it was already there)."""
        result = self._call("POST", "", json={**self._body(event), "id": event_id})
        if result == "exists":
            self.update(event, event_id)
        return event_id

    def update(self, event, event_id):
        """Change an event. Returns False when it's no longer on the calendar."""
        return self._call("PATCH", f"/{quote(event_id, safe='')}", json=self._body(event)) \
            is not None

    def delete(self, event_id):
        """Returns False when it was already gone."""
        return self._call("DELETE", f"/{quote(event_id, safe='')}") is not None

    def check(self):
        """How many events are on the calendar in the next 30 days."""
        now = datetime.now(self.zone)
        found = self._call("GET", "", params={
            "timeMin": now.isoformat(), "timeMax": (now + timedelta(days=30)).isoformat(),
            "singleEvents": "true", "maxResults": 250})
        return len((found or {}).get("items", []))


def _plus_hour(clock):
    hour, minute = map(int, clock.split(":"))
    return f"{(hour + 1) % 24:02d}:{minute:02d}"


def _next_day(day):
    return (datetime.fromisoformat(day) + timedelta(days=1)).date().isoformat()


def main(argv=None):
    from .config import load_env
    from .scheduler import home_zone

    argv = sys.argv[1:] if argv is None else argv
    load_env()
    if argv[:1] != ["check"]:
        print(__doc__.split("\n\n")[-1])
        return 1
    try:
        calendar = GoogleCalendar.from_env(home_zone())
        count = calendar.check()
    except (NotSetUp, GoogleError) as err:
        print(err)
        return 1
    print(f"Connected. {count} event(s) in the next 30 days on {calendar.calendar_id}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
