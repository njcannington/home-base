import json

from .. import meals
from . import _shared

NAME = "go_to_meals_on_sale"
DESCRIPTION = ("Start the week's dinner ideas here. Checks every go-to meal against this "
               "week's Kroger sales and returns each one with the sale items it would use. "
               "Ones with something on sale come first, and among those, ones the family "
               "hasn't had in the last two weeks; ones with nothing on sale come last.")
INPUT_SCHEMA = {"type": "object", "properties": {}}


def run(ctx):
    go_to = ctx.store.list_go_to_meals()
    if not go_to:
        return "No go-to meals saved yet, so plan from kroger_sales alone."
    items = _shared.sales(ctx)
    found = meals.go_to_on_sale(go_to, items, _shared.plan_week(ctx))
    return json.dumps({"checked": _shared.today(ctx).isoformat(), "go_to_meals": found})
