import json

from .. import meals
from ..kroger import KrogerError, NotSetUp
from . import _shared

NAME = "go_to_meals_on_sale"
DESCRIPTION = ("Start the week's dinner ideas here. Checks every go-to meal against this "
               "week's Kroger sales and the Publix deals the family saved, and returns each "
               "one with what it would use that's on sale, and at which store. "
               "Ones with something on sale come first, and among those, ones the family "
               "hasn't had in the last two weeks; ones with nothing on sale come last.")
INPUT_SCHEMA = {"type": "object", "properties": {}}


def run(ctx):
    go_to = ctx.store.list_go_to_meals()
    if not go_to:
        return "No go-to meals saved yet, so plan from kroger_sales alone."
    deals = ctx.store.deals("publix", _shared.today(ctx).isoformat())
    try:
        items = _shared.sales(ctx)
        kroger_note = None
    except (KrogerError, NotSetUp) as err:  # no keys yet, or Kroger is down: Publix deals still count
        items, kroger_note = [], f"Kroger sales not checked: {err}"
    found = meals.go_to_on_sale(go_to, items, _shared.plan_week(ctx), deals)
    result = {"checked": _shared.today(ctx).isoformat(), "go_to_meals": found}
    if kroger_note:
        result["kroger"] = kroger_note
    return json.dumps(result)
