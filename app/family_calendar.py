"""The family calendar: what's on, for the calendar skill and the morning message.

Sidney keeps every event in the store (calendar_events), so the morning
message and "what's on this week" work the same whether or not a calendar
app is connected. When HOME_BASE_CALENDAR=google, each event added here is
also written to the family's Google Calendar (gcal.py), and removing one
here removes it there.

Adding events is the tool add_calendar_events, which waits for a parent's
Approve. Before adding, each event is checked against what's already
there, so the same game isn't added twice:

- in the store by its key (schedule_import.game_key): a game whose time or
  gym changed in a newer schedule is updated, not added again;
- in Google Calendar by start time and title, so a game somebody already
  put in by hand is linked to, not copied.

Homework isn't kept here. The homework skill owns assignments; this file
only asks it for due dates through `homework_due` (below), so the calendar
can show them next to games.
"""

import importlib
import logging
import os
import re

from . import schedule_import
from .scheduler import home_zone

log = logging.getLogger("home_base.calendar")

MAX_EVENTS = 60   # per add, so one approval can't flood the calendar
_CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class NotSetUp(RuntimeError):
    pass


_provider = None


def provider():
    """Where events also go: a GoogleCalendar, or None when only Sidney's
    own calendar is used (HOME_BASE_CALENDAR unset or "none")."""
    global _provider
    kind = os.environ.get("HOME_BASE_CALENDAR", "").strip().lower()
    if kind in ("", "none", "off"):
        return None
    if kind != "google":
        raise NotSetUp(f"HOME_BASE_CALENDAR={kind} isn't a calendar Home Base knows. "
                       "Use google, or leave it empty.")
    if _provider is None:
        from .gcal import GoogleCalendar

        _provider = GoogleCalendar.from_env(home_zone())
    return _provider


def clean(event):
    """One event from a tool call, checked and tidied. Raises ValueError."""
    if not isinstance(event, dict):
        raise ValueError("each event must be an object")
    title = str(event.get("title", "")).strip()[:200]
    day = str(event.get("day", "")).strip()
    start = (event.get("start") or "").strip() or None
    end = (event.get("end") or "").strip() or None
    if not title:
        raise ValueError("each event needs a title")
    if not _DAY.match(day):
        raise ValueError(f"{title}: day must be YYYY-MM-DD")
    for clock in (start, end):
        if clock and not _CLOCK.match(clock):
            raise ValueError(f"{title}: times must be HH:MM, 24-hour")
    if end and not start:
        raise ValueError(f"{title}: an end time needs a start time")
    who = str(event.get("who") or "").strip()[:60]
    key = str(event.get("key") or "").strip()[:300] or f"event|{who.lower()}|{day}|{start}|" \
        f"{schedule_import.normalize(title)}"
    return {
        "uid": schedule_import.uid(key), "title": title, "day": day, "start": start,
        "end": end, "who": who,
        "location": str(event.get("location") or "").strip()[:200],
        "notes": str(event.get("notes") or "").strip()[:1000],
        "team": str(event.get("team") or "").strip()[:100] or None,
    }


def _same_words(event):
    """Words a hand-made entry for this game would have: both teams' names."""
    if not event["team"]:
        return []
    match = re.search(r"\b(?:vs|at)\s+(.+?)\s+\((?:home|away)\)\s*$", event["title"])
    words = [schedule_import.short(event["team"])]
    if match:
        words.append(match.group(1))
    return words


def add(store, events, user_id, calendar=None):
    """Save the events and write them to the calendar app, if there is one.
    Returns what happened to each: added, updated, already there (same
    game, nothing changed) or linked (already in the calendar app)."""
    if calendar is None:
        calendar = provider()
    cleaned = [clean(e) for e in events]
    result = {"added": [], "updated": [], "already_there": [], "linked": [], "failed": []}
    for event in cleaned:
        saved = store.calendar_event(uid=event["uid"])
        # Notes only say which file it came from, so a newer copy of the
        # same schedule doesn't count as a change.
        changed = saved and any(saved.get(k) != event[k] for k in (
            "title", "day", "start", "end", "location", "who"))
        line = describe(event)
        if saved and not changed and (saved["provider_id"] or calendar is None):
            result["already_there"].append(line)
            continue
        event_id = store.save_calendar_event(event, user_id)
        if calendar is None:
            result["updated" if saved else "added"].append(line)
            continue
        try:
            if saved and saved["provider_id"]:
                if calendar.update(event, saved["provider_id"]):
                    result["updated"].append(line)
                    continue
            found = calendar.find_same(event, _same_words(event))
            if found:
                store.set_calendar_provider_id(event_id, found)
                if found != event["uid"]:
                    result["linked"].append(line)
                    continue
                calendar.update(event, found)
                result["updated" if saved else "added"].append(line)
                continue
            store.set_calendar_provider_id(event_id, calendar.insert(event, event["uid"]))
            result["updated" if saved else "added"].append(line)
        except Exception as err:
            log.warning("Couldn't write %s to %s: %s", event["title"], calendar.name, err)
            result["failed"].append(f"{line}: {err}")
    result = {k: v for k, v in result.items() if v}
    result["calendar"] = calendar.name if calendar else "Sidney's calendar only (no calendar app set up)"
    return result


def remove(store, event_id, calendar=None):
    event = store.calendar_event(event_id=event_id)
    if not event:
        raise ValueError(f"no event {event_id}")
    if calendar is None:
        calendar = provider()
    if calendar and event["provider_id"]:
        calendar.delete(event["provider_id"])
    store.remove_calendar_event(event_id)
    return describe(event)


def describe(event):
    """"Sat Dec 12, 1:00 PM: Sam basketball: Owls vs Foxes (home), North Gym"."""
    from datetime import datetime

    when = datetime.fromisoformat(event["day"]).strftime("%a %b %-d")
    if event.get("start"):
        when += ", " + datetime.strptime(event["start"], "%H:%M").strftime("%-I:%M %p")
    where = f", {event['location']}" if event.get("location") else ""
    return f"{when}: {event['title']}{where}"


# --- homework due dates (owned by the homework skill) ------------------------

HOMEWORK_MODULE = "app.homework"


def homework_due(store, first_day, last_day, who=None):
    """Homework due from first_day to last_day (YYYY-MM-DD, both included),
    as the homework skill reports it. The calendar never keeps assignments.

    The homework skill provides this by defining, in app/homework.py (or an
    app/homework/ package):

        def due_between(store, first_day, last_day, who=None):
            return [{"who": "Sam", "class": "Science 7",
                     "title": "Cell model", "due": "2026-12-08",
                     "status": "not collected"}, ...]

    `who` is a family member's name or None for everyone; `status` is the
    homework skill's own word for it and may be empty. Until that exists,
    or if it fails, this returns [] so the calendar still works.
    """
    try:
        module = importlib.import_module(HOMEWORK_MODULE)
    except ModuleNotFoundError as err:
        if err.name != HOMEWORK_MODULE:
            log.exception("The homework skill couldn't be loaded")
        return []
    except Exception:
        log.exception("The homework skill couldn't be loaded")
        return []
    due_between = getattr(module, "due_between", None)
    if due_between is None:
        return []
    try:
        items = due_between(store, first_day, last_day, who) or []
    except Exception:
        log.exception("The homework skill couldn't list due dates")
        return []
    out = []
    for item in items:
        if not isinstance(item, dict) or not item.get("due"):
            continue
        out.append({k: str(item.get(k) or "") for k in ("who", "class", "title", "due", "status")})
    return sorted(out, key=lambda i: (i["due"], i["who"], i["class"]))
