"""Check-ins: messages Sidney sends someone first, on a schedule.

Each check-in belongs to one person and has a time, the days it runs and
what Sidney should write ("say good morning and tell me what's for
dinner"). When one is due, Sidney writes it in a new thread (agent.check_in)
and the person gets a notification that opens it.

The scheduler runs inside the web app (server.py starts it), waking every
30 seconds. Times are home time, HOME_BASE_TZ (America/New_York by
default). A check-in goes out at most once a day. If the mini PC was off
at the time, it still goes out when it's back, as long as that's within
two hours; later than that it waits for the next day, so nobody gets a
"good morning" at dinner time.

It also runs jobs on a timer (`every`), like reading school mail for the
homework skill once an hour. A job is any function; the scheduler only
calls it and keeps going if it fails. What the job does lives with its
skill (homework.py), not here.

Set them up with Sidney ("send me a brief every weekday at 7") or here:

    python -m app.scheduler list
    python -m app.scheduler add Nic "Morning brief" 7:00 weekdays
    python -m app.scheduler add Hudson "Homework nudge" 4pm mon-thu "Ask what's due tomorrow"
    python -m app.scheduler run 3        # send check-in 3 now, to try it
    python -m app.scheduler off 3        # pause it (on 3 to turn it back on)
    python -m app.scheduler remove 3
"""

import asyncio
import logging
import os
import re
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from starlette.concurrency import run_in_threadpool

log = logging.getLogger("home_base.scheduler")

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
GRACE = timedelta(hours=2)
TICK_SECONDS = 30
DEFAULT_INSTRUCTIONS = (
    "A good-morning message: say hi by name, then anything for today that your tools "
    "show, like an open dinner vote they haven't voted in, a grocery pickup today, or "
    "homework due today or tomorrow or missing. If there's nothing, keep it to one "
    "friendly line.")


def home_zone():
    return ZoneInfo(os.environ.get("HOME_BASE_TZ", "").strip() or "America/New_York")


def parse_time(text):
    """"7", "7:30", "7am", "4:15 pm", "19:30" -> "HH:MM"."""
    match = re.fullmatch(r"\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm|a|p)?\.?\s*", text.lower())
    if not match:
        raise ValueError(f"can't read the time {text!r}; try 7:00 or 4pm")
    hour, minute, half = int(match[1]), int(match[2] or 0), match[3]
    if half:
        if not 1 <= hour <= 12:
            raise ValueError(f"can't read the time {text!r}")
        hour = hour % 12 + (12 if half.startswith("p") else 0)
    if hour > 23 or minute > 59:
        raise ValueError(f"can't read the time {text!r}")
    return f"{hour:02d}:{minute:02d}"


def parse_days(text):
    """"weekdays", "weekends", "every day", "mon-thu", "mon,wed,fri",
    "tuesday thursday" -> "mon,tue,...", in week order."""
    text = text.lower().strip()
    named = {"weekdays": DAYS[:5], "weekends": DAYS[5:], "daily": DAYS,
             "every day": DAYS, "everyday": DAYS, "all": DAYS}
    if text in named:
        return ",".join(named[text])
    chosen = set()
    for part in re.split(r"[,\s]+(?:and\s+)?|\s+and\s+", text):
        if not part:
            continue
        ends = part.split("-")
        if len(ends) > 2:
            raise ValueError(f"can't read the days {text!r}")
        try:
            first, last = (DAYS.index(e[:3]) for e in (ends[0], ends[-1]))
        except ValueError:
            raise ValueError(f"can't read the days {text!r}; try weekdays or mon,wed,fri")
        chosen.update(DAYS[first:last + 1] if first <= last else DAYS[first:] + DAYS[:last + 1])
    if not chosen:
        raise ValueError("say which days")
    return ",".join(d for d in DAYS if d in chosen)


def describe(schedule):
    """"Morning brief, weekdays at 7:00 AM" for lists and replies."""
    days = schedule["days"]
    words = {",".join(DAYS): "every day", ",".join(DAYS[:5]): "weekdays",
             ",".join(DAYS[5:]): "weekends"}.get(days, days.replace(",", ", "))
    at = datetime.strptime(schedule["at"], "%H:%M").strftime("%-I:%M %p")
    paused = "" if schedule.get("enabled", True) else " (paused)"
    return f"{schedule['name']}, {words} at {at}{paused}"


class Scheduler:
    def __init__(self, store, agent, notifier, zone=None, clock=None):
        """`clock` returns the current time in home time; tests pass their own."""
        self.store = store
        self.agent = agent
        self.notifier = notifier
        self.zone = zone or home_zone()
        self.clock = clock or (lambda: datetime.now(self.zone))
        self.jobs = []

    def every(self, minutes, name, job):
        """Run `job()` every `minutes`, first on the next tick."""
        self.jobs.append({"name": name, "every": timedelta(minutes=minutes), "job": job,
                          "next": None})

    def run_jobs(self, now=None):
        """Run the timed jobs that are due. Returns their names."""
        now = now or self.clock()
        ran = []
        for job in self.jobs:
            if job["next"] is not None and now < job["next"]:
                continue
            job["next"] = now + job["every"]
            try:
                job["job"]()
                ran.append(job["name"])
            except Exception:
                log.exception("%s failed", job["name"])
        return ran

    def due(self, now=None):
        """Check-ins that should go out now and haven't today."""
        now = now or self.clock()
        today, weekday = now.date().isoformat(), DAYS[now.weekday()]
        found = []
        for schedule in self.store.schedules(enabled_only=True):
            at = datetime.combine(now.date(), datetime.strptime(schedule["at"], "%H:%M").time(),
                                  now.tzinfo)
            if (weekday in schedule["days"].split(",") and at <= now < at + GRACE
                    and schedule["last_run_on"] != today):
                found.append(schedule)
        return found

    def run_due(self, now=None):
        now = now or self.clock()
        sent = []
        for schedule in self.due(now):
            # Claim it first, so a crash or a second process can't send it twice.
            if self.store.claim_schedule_run(schedule["id"], now.date().isoformat()):
                try:
                    sent.append(self.send(schedule, now))
                except Exception:
                    log.exception("Check-in %s for %s failed", schedule["name"],
                                  schedule["user_name"])
        return sent

    def send(self, schedule, now=None):
        """Write and deliver one check-in now. Returns (thread_id, text, devices)."""
        now = now or self.clock()
        user = self.store.get_user(schedule["user_id"])
        title = f"{schedule['name']} · {now.strftime('%a %b %-d')}"
        thread_id, text = self.agent.check_in(user, title, schedule["prompt"], now)
        devices = self.notifier.notify(user["id"], text or schedule["name"],
                                       data={"thread_id": thread_id})
        log.info("Sent %s to %s (%d device(s))", schedule["name"], user["name"], devices)
        return thread_id, text, devices

    async def run_forever(self):
        log.info("Check-ins are on (home time %s)", self.zone.key)
        while True:
            try:
                await run_in_threadpool(self.run_due)
                await run_in_threadpool(self.run_jobs)
            except Exception:
                log.exception("Scheduler tick failed")
            await asyncio.sleep(TICK_SECONDS)


def main(argv=None):
    from .agent import Agent
    from .config import load_env
    from .push import Notifier
    from .store import Store

    argv = sys.argv[1:] if argv is None else argv
    load_env()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    store = Store()
    users = {u["name"].lower(): u for u in store.list_users()}

    if argv[:1] == ["list"] or not argv:
        rows = store.schedules()
        if not rows:
            print("No check-ins yet.")
        for s in rows:
            print(f"{s['id']:>3}  {s['user_name']}: {describe(s)}")
            print(f"       {s['prompt']}")
        return 0

    if argv[0] == "add" and len(argv) in (5, 6):
        user = users.get(argv[1].lower())
        if not user:
            print(f"No one called {argv[1]}. See: python -m app.users list")
            return 1
        try:
            at, days = parse_time(argv[3]), parse_days(argv[4])
        except ValueError as err:
            print(f"Didn't add it: {err}.")
            return 1
        prompt = argv[5] if len(argv) == 6 else DEFAULT_INSTRUCTIONS
        schedule_id = store.add_schedule(user["id"], argv[2], at, days, prompt)
        print(f"Added {schedule_id}: {user['name']}: {describe(store.get_schedule(schedule_id))}")
        return 0

    if argv[0] in ("run", "remove", "on", "off") and len(argv) == 2 and argv[1].isdigit():
        schedule = store.get_schedule(int(argv[1]))
        if not schedule:
            print(f"No check-in {argv[1]}. See: python -m app.scheduler list")
            return 1
        if argv[0] == "remove":
            store.remove_schedule(schedule["id"])
            print(f"Removed {schedule['name']}.")
        elif argv[0] in ("on", "off"):
            store.set_schedule_enabled(schedule["id"], argv[0] == "on")
            print(f"{schedule['name']} is {argv[0]}.")
        else:
            from .model import Models
            from .router import Router

            model = Models()
            routing = os.environ.get("HOME_BASE_ROUTING", "on") != "off"
            agent = Agent(store, model, router=Router(model) if routing else None)
            schedule["user_name"] = store.get_user(schedule["user_id"])["name"]
            scheduler = Scheduler(store, agent, Notifier.from_env(store))
            thread_id, text, devices = scheduler.send(schedule)
            print(f"{text}\n\n(Thread {thread_id}; notified {devices} device(s).)")
        return 0

    print(__doc__.split("\n\n", 4)[-1])
    return 1


if __name__ == "__main__":
    sys.exit(main())
