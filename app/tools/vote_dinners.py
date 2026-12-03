from . import _shared

NAME = "vote_dinners"
DESCRIPTION = ("Record the signed-in person's dinner votes for this week, by option number. "
               "Replaces their earlier votes, so pass every dinner they want.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {"numbers": {"type": "array", "items": {"type": "integer"},
                               "description": "The option numbers they want, e.g. [1, 3, 4]."}},
    "required": ["numbers"],
}


def run(ctx, numbers):
    numbers = _shared.number_list(numbers, "numbers")
    plan = ctx.store.meal_plan(_shared.plan_week(ctx))
    if not plan:
        raise ValueError("there's no dinner vote open this week")
    if plan["status"] != "voting":
        raise ValueError("this week's dinners are already chosen")
    by_number = {o["number"]: o for o in plan["options"]}
    missing = [n for n in numbers if n not in by_number]
    if missing:
        raise ValueError(f"no dinner numbered {', '.join(map(str, missing))}")
    picked = [by_number[n] for n in dict.fromkeys(numbers)]
    ctx.store.set_votes(plan["id"], ctx.user["id"], [o["id"] for o in picked])
    return f"{ctx.user['name']} voted for " + ", ".join(o["name"] for o in picked) + "."
