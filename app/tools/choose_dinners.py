import json

from .. import meals
from . import _shared

NAME = "choose_dinners"
DESCRIPTION = ("Lock in this week's dinners from the vote (parents only) and fill the grocery "
               "list with what they need: only the chosen dinners' ingredients, minus what's in "
               "the pantry, each marked with the Kroger pickup that covers its day, or put on "
               "the Publix list when it matches a Publix deal the family saved. Give each "
               "dinner a day if the family said one; otherwise days are filled from Monday.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "dinners": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "number": {"type": "integer", "description": "The option number."},
                    "day": {"type": "string", "enum": meals.DAYS},
                },
                "required": ["number"],
            },
        },
    },
    "required": ["dinners"],
}


def run(ctx, dinners):
    if ctx.user.get("role") != "parent":
        raise ValueError("only a parent can lock in the week's dinners; kids can vote")
    if not isinstance(dinners, list) or not dinners:
        raise ValueError("pick at least one dinner")
    picks = []
    for d in dinners:
        if not isinstance(d, dict):
            raise ValueError("each dinner is {number, day}")
        _shared.number_list([d.get("number")], "number")
        day = d.get("day")
        if day is not None and day not in meals.DAYS:
            raise ValueError(f"{day} isn't a day of the week")
        picks.append((d["number"], day))
    if len({n for n, _ in picks}) != len(picks):
        raise ValueError("a dinner is picked twice")

    plan = ctx.store.meal_plan(_shared.plan_week(ctx))
    if not plan:
        raise ValueError("there's no dinner vote this week; propose dinners first")
    if plan["status"] != "voting":
        raise ValueError("this week's dinners are already chosen")
    by_number = {o["number"]: o for o in plan["options"]}
    missing = [n for n, _ in picks if n not in by_number]
    if missing:
        raise ValueError(f"no dinner numbered {', '.join(map(str, missing))}")

    pickups = meals.load_settings()["pickups"]
    pantry = ctx.store.list_pantry()
    deals = ctx.store.deals("publix", _shared.today(ctx).isoformat())
    chosen, at_home, added, no_pickup, publix = [], [], 0, [], []
    choices = []
    on_list = [i["name"] for i in ctx.store.list_groceries()]
    days = sorted(meals.assign_days(picks), key=lambda p: meals.DAYS.index(p[1]))
    for number, day in days:
        option = by_number[number]
        pickup = meals.pickup_for(day, pickups)
        if not pickup:
            no_pickup.append(option["name"])
        choices.append((option["id"], day, pickup))
        chosen.append({"dinner": option["name"], "day": day, "pickup": pickup})
        for ing in option["ingredients"]:
            have = meals.in_pantry(ing["name"], pantry)
            if have:
                at_home.append(f"{ing['name']} ({option['name']})")
                continue
            # "Potato" joins an existing "potatoes" line rather than adding a second one.
            name = meals.same_item(ing["name"], on_list) or ing["name"]
            if name not in on_list:
                on_list.append(name)
            deal = meals.publix_deal_for(ing["name"], deals)
            if deal:
                publix.append(f"{name} ({deal['item']}, {deal['deal']})")
            ctx.store.add_meal_ingredient(name, ing["quantity"], ing["section"],
                                          option["name"], pickup, ctx.user["id"], meals.DAYS,
                                          store="publix" if deal else None)
            added += 1
    ctx.store.choose_meals(plan["id"], choices, ctx.user["id"])
    result = {"chosen": chosen, "ingredients_added": added, "already_at_home": at_home}
    if publix:
        result["publix_list"] = publix
    if no_pickup:
        result["no_pickup_covers"] = no_pickup
    return json.dumps(result)
