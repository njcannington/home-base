"""Notifications to the family's phones, iPads and watches, through Apple's
push service (APNs).

    python -m app.push status                  # is push set up? who has devices?
    python -m app.push test Nic "Hi from SidneyBot"

How it works: the Swift app asks Apple for a push token, then sends it to
POST /api/devices (see server.py), which saves it for whoever is signed in.
To notify someone, Home Base posts a small JSON payload for each of their
devices to Apple, signed with a key from your Apple developer account.
Apple delivers it, even when the app isn't open.

Settings in .env (docs/setup.md, "Apple push notifications"):

    APNS_KEY_FILE   path to the .p8 key file you download from Apple
    APNS_KEY_ID     the key's 10-character id
    APNS_TEAM_ID    your developer team id
    APNS_BUNDLE_ID  the app's bundle id; the watch app's id starts with it

Leave them out and nothing is sent: Notifier just logs what it would have
sent, and everything else in Home Base works.
"""

import logging
import os
import re
import sys
import time
from pathlib import Path

import httpx

log = logging.getLogger("home_base.push")

HOSTS = {False: "https://api.push.apple.com", True: "https://api.sandbox.push.apple.com"}
TOKEN_MINUTES = 50          # Apple wants a fresh signed token at least hourly
BODY_CHARS = 178            # what fits on a lock screen
# Apple's answers that mean this token will never work again.
DEAD_TOKEN = {"BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic"}


class NotSetUp(RuntimeError):
    pass


class APNs:
    """Sends one notification at a time to Apple, over HTTP/2.

    `client` and `clock` are for tests: pass an httpx client with a mock
    transport and no request leaves the computer."""

    def __init__(self, key_id, team_id, key_pem, client=None, clock=time.time):
        self.key_id = key_id
        self.team_id = team_id
        self.key_pem = key_pem
        self.client = client or httpx.Client(http2=True, timeout=10)
        self.clock = clock
        self._jwt = None
        self._jwt_made = 0

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        missing = [k for k in ("APNS_KEY_FILE", "APNS_KEY_ID", "APNS_TEAM_ID", "APNS_BUNDLE_ID")
                   if not env.get(k, "").strip()]
        if missing:
            raise NotSetUp(f"set {', '.join(missing)} in .env")
        key_file = Path(env["APNS_KEY_FILE"].strip()).expanduser()
        if not key_file.is_absolute():
            key_file = Path(__file__).resolve().parent.parent / key_file
        if not key_file.exists():
            raise NotSetUp(f"APNS_KEY_FILE {key_file} doesn't exist")
        return cls(env["APNS_KEY_ID"].strip(), env["APNS_TEAM_ID"].strip(), key_file.read_text())

    def auth_token(self):
        """The signed token Apple checks on every request (a JWT, ES256).
        Made once and reused, since Apple refuses a new one more often than
        every 20 minutes."""
        import jwt  # PyJWT; only needed once push is set up

        now = self.clock()
        if not self._jwt or now - self._jwt_made > TOKEN_MINUTES * 60:
            self._jwt = jwt.encode({"iss": self.team_id, "iat": int(now)}, self.key_pem,
                                   algorithm="ES256", headers={"kid": self.key_id})
            self._jwt_made = now
        return self._jwt

    def send(self, device, payload):
        """Post one notification. Returns (ok, reason): reason is Apple's
        word for what went wrong, e.g. "Unregistered", or "" when it worked."""
        for attempt in range(2):
            response = self.client.post(
                f"{HOSTS[device['sandbox']]}/3/device/{device['token']}",
                json=payload,
                headers={
                    "authorization": f"bearer {self.auth_token()}",
                    "apns-topic": device["topic"],
                    "apns-push-type": "alert",
                    "apns-priority": "10",
                },
            )
            if response.status_code == 200:
                return True, ""
            try:
                reason = response.json().get("reason", "")
            except ValueError:
                reason = ""
            reason = reason or f"HTTP {response.status_code}"
            if reason == "ExpiredProviderToken" and attempt == 0:
                self._jwt = None  # make a new one and try once more
                continue
            return False, reason
        return False, reason


class Notifier:
    """Notifies a person on every device they're signed in on.

    With apns=None (push not set up), it logs instead of sending, so the
    scheduler and the rest of the app behave the same either way."""

    def __init__(self, store, apns=None):
        self.store = store
        self.apns = apns

    @classmethod
    def from_env(cls, store, env=None):
        try:
            apns = APNs.from_env(env)
        except NotSetUp as err:
            log.info("Push notifications are off: %s", err)
            apns = None
        return cls(store, apns)

    def notify(self, user_id, body, title="SidneyBot", data=None, category=None):
        """Send to all of a person's devices. Returns how many took it.
        `data` rides along for the app (e.g. {"thread_id": 7}) to open the
        right screen when it's tapped. `category` picks the buttons the app
        shows on the notification (APPROVAL: Approve and Decline)."""
        payload = build_payload(title, body, data, category)
        devices = self.store.devices_for(user_id)
        if self.apns is None:
            log.info("Would notify user %s on %d device(s): %s", user_id, len(devices),
                     payload["aps"]["alert"]["body"])
            return 0
        sent = 0
        for device in devices:
            try:
                ok, reason = self.apns.send(device, payload)
            except httpx.HTTPError as err:
                log.warning("Couldn't reach Apple's push service: %s", err)
                continue
            if ok:
                sent += 1
            elif reason in DEAD_TOKEN:
                # The app was deleted, or the token belongs to another build.
                self.store.remove_device(device["token"])
                log.info("Removed a device Apple no longer knows (%s)", reason)
            else:
                log.warning("Apple refused a notification: %s", reason)
        return sent


def build_payload(title, body, data=None, category=None):
    aps = {"alert": {"title": title, "body": preview(body)}, "sound": "default"}
    if data and "thread_id" in data:
        aps["thread-id"] = f"thread-{data['thread_id']}"  # groups a thread's notifications
    if category:
        aps["category"] = category
    return {"aps": aps, **(data or {})}


def preview(text, limit=BODY_CHARS):
    """SidneyBot's reply as one short plain line: markdown marks out, cut at
    a word near the limit."""
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)      # [words](link) -> words
    text = re.sub(r"[*_`#>]+", "", text)
    text = re.sub(r"^\s*[-+]\s+", "", text, flags=re.M)       # list dashes
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit - 1].rsplit(" ", 1)[0]
    return cut.rstrip(",.;:") + "…"


TOKEN_RE = re.compile(r"^[0-9a-fA-F]{32,200}$")
BUNDLE_RE = re.compile(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")


def valid_token(token):
    return isinstance(token, str) and bool(TOKEN_RE.match(token))


def valid_topic(topic, bundle_id=None):
    """A bundle id, and, once APNS_BUNDLE_ID is set, this app's or one inside
    it (the watch app is <bundle id>.watchkitapp)."""
    if not isinstance(topic, str) or not BUNDLE_RE.match(topic):
        return False
    return not bundle_id or topic == bundle_id or topic.startswith(bundle_id + ".")


def main(argv=None):
    from .config import load_env
    from .store import Store

    argv = sys.argv[1:] if argv is None else argv
    load_env()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    store = Store()
    if argv[:1] == ["status"]:
        try:
            APNs.from_env()
            print("Push is set up.")
        except NotSetUp as err:
            print(f"Push isn't set up: {err}.")
        for user in store.list_users():
            devices = store.devices_for(user["id"])
            kinds = ", ".join(f"{d['platform']}{' (Xcode build)' if d['sandbox'] else ''}"
                              for d in devices) or "no devices"
            print(f"  {user['name']}: {kinds}")
        return 0
    if len(argv) == 3 and argv[0] == "test":
        user = next((u for u in store.list_users() if u["name"].lower() == argv[1].lower()), None)
        if not user:
            print(f"No one called {argv[1]}. See: python -m app.users list")
            return 1
        try:
            notifier = Notifier(store, APNs.from_env())
        except NotSetUp as err:
            print(f"Push isn't set up: {err}.")
            return 1
        sent = notifier.notify(user["id"], argv[2])
        print(f"Sent to {sent} of {len(store.devices_for(user['id']))} device(s).")
        return 0 if sent else 1
    print(__doc__.split("\n\n")[1])
    return 1


if __name__ == "__main__":
    sys.exit(main())
