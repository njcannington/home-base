"""The weekly dinner plan, built around what's on sale.

How a week goes:

1. The agent reads Kroger's sales (kroger_sales tool, kroger.py) and
   suggests five or six dinners built around them (propose_dinners).
2. Everyone votes for the dinners they want (vote_dinners).
3. A parent locks in the week, a day for each dinner (choose_dinners).
4. The grocery list gets the ingredients of the chosen dinners only, minus
   what's in the pantry, split by Kroger pickup (groceries.toml `pickups`).
   A sale item that no chosen dinner uses never goes on the list.

Before step 1, the family's go-to meals (meals they already like, saved
with their ingredients) are checked against the same sales
(`go_to_on_sale`), so the week starts from favorites that are cheap this
week and new sale ideas fill the rest.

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


# --- go-to meals against the sales ---------------------------------------------

WATCH_SECTION = "meat & seafood"
RECENT_WEEKS = 2    # a go-to had this recently goes after the others


def watch_terms(go_to_meals, sale_terms=()):
    """Extra Kroger searches so each go-to meal's main ingredients get
    checked: its meat and seafood (the part worth planning around), unless
    groceries.toml's sale_terms already covers it. Produce, cheese and the
    rest are still matched against whatever sale_terms finds."""
    seen = {normalize(t) for t in sale_terms}
    out = []
    for meal in go_to_meals:
        for ing in meal["ingredients"]:
            key = normalize(ing["name"])
            if ing.get("section") == WATCH_SECTION and key and key not in seen:
                seen.add(key)
                out.append(ing["name"])
    return out


def _words(name):
    return [normalize(w) for w in re.sub(r"[^a-z0-9 ]", " ", name.lower()).split()]


def matches_sale(ingredient, term):
    """Is a sale found by searching `term` the same thing as `ingredient`?
    Same last word (the thing itself) and one name's words all in the
    other's: 'boneless chicken thighs' matches 'chicken thighs' and 'steak'
    matches 'flank steak', but 'rice vinegar' doesn't match 'rice'."""
    a, b = _words(ingredient), _words(term)
    if not a or not b or a[-1] != b[-1]:
        return False
    return set(a) <= set(b) or set(b) <= set(a)


def weeks_between(earlier, later):
    return (date.fromisoformat(later) - date.fromisoformat(earlier)).days // 7


def deal_percent(deal):
    """A rough percent off from a deal in words, for ranking: BOGO is 50.
    Anything else counts as 0 (still a deal, just not ranked by size)."""
    text = deal.lower()
    if "bogo" in text or "buy one get one" in text or "buy 1 get 1" in text:
        return 50
    found = re.search(r"(\d+)\s*%", text)
    return min(int(found.group(1)), 100) if found else 0


def publix_deal_for(ingredient, deals):
    """The Publix deal (from store.deals) that covers `ingredient`, or None."""
    found = [d for d in deals if matches_sale(ingredient, d["item"])]
    return max(found, key=lambda d: deal_percent(d["deal"])) if found else None


def go_to_on_sale(go_to_meals, sale_items, week, deals=()):
    """Each go-to meal with what it would use that's on sale this week: Kroger
    sales (`sale_items`) and Publix deals the family found (`deals`).
    Order: ones with something on sale first, and among those the ones not
    had in the last RECENT_WEEKS weeks, then the biggest discount. The ones
    with nothing on sale come last, so the plan can still use a favorite."""
    out = []
    for meal in go_to_meals:
        on_sale = []
        for ing in meal["ingredients"]:
            found = [i for i in sale_items
                     if matches_sale(ing["name"], i.get("term") or i["name"])]
            if found:  # the biggest discount for that ingredient
                item = max(found, key=lambda i: i["percent_off"])
                on_sale.append({"ingredient": ing["name"], "store": "Kroger",
                                "sale_item": item["name"],
                                "size": item.get("size", ""), "sale_price": item["price"],
                                "regular_price": item["regular"],
                                "percent_off": item["percent_off"]})
            deal = publix_deal_for(ing["name"], deals)
            if deal:
                on_sale.append({"ingredient": ing["name"], "store": "Publix",
                                "sale_item": deal["item"], "deal": deal["deal"],
                                "ends_on": deal["ends_on"],
                                "percent_off": deal_percent(deal["deal"])})
        recent = bool(meal.get("last_chosen")) and \
            0 <= weeks_between(meal["last_chosen"], week) < RECENT_WEEKS
        entry = {"name": meal["name"], "tags": meal["tags"], "on_sale": on_sale}
        if meal.get("notes"):
            entry["notes"] = meal["notes"]
        if meal.get("last_chosen"):
            entry["last_had_week_of"] = meal["last_chosen"]
        out.append((not on_sale, recent,
                    -max((s["percent_off"] for s in on_sale), default=0), meal["name"].lower(),
                    entry))
    return [e for *_, e in sorted(out, key=lambda t: t[:4])]
