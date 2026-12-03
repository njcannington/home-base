import json

from . import _shared

NAME = "kroger_price"
DESCRIPTION = ("Look up one item's current price at the family's Kroger, and whether it's on "
               "sale. Returns up to five matching products.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {"item": {"type": "string", "description": "What to look up, e.g. 'salmon'."}},
    "required": ["item"],
}


def run(ctx, item):
    found = _shared.kroger(ctx).search(item.strip(), limit=10)[:5]
    if not found:
        return f"Kroger has nothing matching {item}."
    return json.dumps([{"name": p["name"], "size": p["size"], "price": p["price"],
                        "on_sale": p["on_sale"],
                        **({"regular_price": p["regular"]} if p["on_sale"] else {})}
                       for p in found])
