import json

from . import _shared

NAME = "show_dinner_vote"
DESCRIPTION = ("This week's dinner plan: the options with their numbers, the sale items each "
               "uses, who voted for which, and, once chosen, the day and pickup for each.")
INPUT_SCHEMA = {"type": "object", "properties": {}}


def run(ctx):
    week = _shared.plan_week(ctx)
    plan = ctx.store.meal_plan(week)
    if not plan:
        return f"No dinner plan yet for the week of {week}."
    options = []
    for o in plan["options"]:
        option = {"number": o["number"], "name": o["name"], "sale_items": o["sale_items"],
                  "votes": o["votes"]}
        if o.get("go_to"):
            option["go_to_meal"] = True
        if o["day"]:
            option.update(day=o["day"], pickup=o["pickup"])
        options.append(option)
    return json.dumps({"week": week, "status": plan["status"], "options": options})
