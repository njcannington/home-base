import json

from .. import meals
from . import _shared

NAME = "kroger_sales"
DESCRIPTION = ("What's on sale this week at the family's Kroger: everyday dinner items that are "
               "marked down, biggest discount first, with the sale price and the regular price. "
               "Use it to plan dinners around the sales. `look_for` narrows it to items whose "
               "name contains that word.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "look_for": {"type": "string", "description": "Optional word to filter by, e.g. 'chicken'."},
    },
}
SHOW = 40   # most sale items returned, to keep the reply small


def run(ctx, look_for=""):
    client = _shared.kroger(ctx)
    day = _shared.today(ctx).isoformat()
    items = ctx.store.cached_sales(day, client.location_id)
    if items is None:
        items = client.sales(meals.load_settings()["sale_terms"])
        ctx.store.save_sales(day, client.location_id, items)
    if look_for.strip():
        word = look_for.strip().lower()
        items = [i for i in items if word in i["name"].lower() or word in i["term"].lower()]
    if not items:
        return "Nothing matching is on sale at Kroger right now." if look_for.strip() else \
            "Nothing on the usual dinner list is on sale at Kroger right now."
    return json.dumps({
        "checked": day,
        "sales": [{"name": i["name"], "size": i["size"], "sale_price": i["price"],
                   "regular_price": i["regular"], "percent_off": i["percent_off"]}
                  for i in items[:SHOW]],
        "more": max(0, len(items) - SHOW),
    })
