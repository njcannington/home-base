import json

from . import _shared

NAME = "list_publix_deals"
DESCRIPTION = ("The Publix deals the family saved that are still good, soonest to end first, "
               "as JSON: item, deal, last day.")
INPUT_SCHEMA = {"type": "object", "properties": {}}


def run(ctx):
    deals = ctx.store.deals("publix", _shared.today(ctx).isoformat())
    if not deals:
        return "No Publix deals saved right now."
    return json.dumps([{"item": d["item"], "deal": d["deal"], "ends_on": d["ends_on"]}
                       for d in deals])
