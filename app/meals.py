"""The weekly dinner plan, built around what's on sale.

How a week goes:

1. The agent reads Kroger's sales (kroger_sales tool, kroger.py) and
   suggests five or six dinners built around them (propose_dinners).
2. Everyone votes for the dinners they want (vote_dinners).
3. A parent locks in the week, a day for each dinner (choose_dinners).
4. The grocery list gets the ingredients of the chosen dinners only, minus
   what's in the pantry, split by Kroger pickup (groceries.toml `pickups`).
   A sale item that no chosen dinner uses never goes on the list.

Nobody places an order here: the list is for whoever does the pickup.

This file holds the logic that isn't storage: which week is being planned,
which pickup covers a dinner, what counts as already at home, and the text
for the morning dinner vote (`morning_vote_text`, the hook for the
scheduled morning messages, which come later).
"""

import os
import re
import sys
from datetime import date, timedelta
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # Ubuntu 22.04 ships Python 3.10
    import tomli as tomllib

SETTINGS_FILE = Path(os.environ.get("HOME_BASE_GROCERIES_FILE")
                     or Path(__file__).resolve().parent / "groceries.toml")
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MIN_DINNERS, MAX_DINNERS = 3, 7


def load_settings(path=None):
    with open(path or SETTINGS_FILE, "rb") as f:
        data = tomllib.load(f)
    pickups = {day.lower(): [d.lower() for d in covers]
               for day, covers in data.get("pickups", {}).items()}
    for day, covers in pickups.items():
        bad = [d for d in [day, *covers] if d not in DAYS]
        if bad:
            raise ValueError(f"groceries.toml pickups: {', '.join(bad)} isn't a day of the week")
    return {"sale_terms": list(data.get("sale_terms", [])), "pickups": pickups}


def week_of(today=None):
    """The Monday of the week being planned. On a weekend that's the coming
    week, since that's when people plan; otherwise this week."""
    today = today or date.today()
    monday = today - timedelta(days=today.weekday())
    return monday + timedelta(days=7) if today.weekday() >= 5 else monday


def pickup_for(day, pickups):
    """Which pickup day covers dinner on `day`, or None if none does."""
    for pickup, covers in pickups.items():
        if day in covers:
            return pickup
    return None


def assign_days(picks):
    """picks: [(number, day or None)]. Fill in missing days with the earliest
    days not taken, in the order given. Two dinners on one day is refused."""
    taken = [d for _, d in picks if d]
    if len(taken) != len(set(taken)):
        raise ValueError("two dinners are on the same day")
    free = [d for d in DAYS if d not in taken]
    out = []
    for number, day in picks:
        if not day:
            if not free:
                raise ValueError("more dinners than days in the week")
            day = free.pop(0)
        out.append((number, day))
    return out


def normalize(name):
    """'Yellow Onions' -> 'yellow onion', for matching list and pantry items."""
    name = re.sub(r"[^a-z0-9 ]", "", name.lower()).strip()
    name = re.sub(r"\s+", " ", name)
    if name.endswith("ies") and len(name) > 4:
        return name[:-3] + "y"
    if name.endswith("oes"):
        return name[:-2]
    if name.endswith("s") and not name.endswith("ss"):
        return name[:-1]
    return name


def same_item(name, names):
    """The one of `names` that is the same item as `name`, or None. Exact
    match after normalize, so 'rice' matches 'Rice' but not 'rice vinegar'."""
    wanted = normalize(name)
    return next((n for n in names if normalize(n) == wanted), None)


in_pantry = same_item


def morning_vote_text(store, user, today=None):
    """The dinner-vote part of `user`'s morning message, or None when there's
    nothing for them to vote on (no plan open, or they've already voted).
    Called by the scheduled morning messages once those are built; a reply
    with numbers goes through vote_dinners like a vote in the chat."""
    plan = store.meal_plan(week_of(today).isoformat())
    if not plan or plan["status"] != "voting":
        return None
    if any(user["name"] in o["votes"] for o in plan["options"]):
        return None
    lines = [f"{o['number']}. {o['name']}" for o in plan["options"]]
    return ("What do you want for dinner this week? Pick as many as you like:\n"
            + "\n".join(lines) + "\nReply with the numbers.")
