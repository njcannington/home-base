from .. import meals
from ._shared import today

NAME = "add_pantry_item"
DESCRIPTION = ("Note something the family already has at home, so the dinner plan doesn't put "
               "it on the grocery list, or update how much there is or where it is. Use the "
               "plain name, e.g. 'rice' or 'olive oil'. quantity is rough ('2 cans', 'half a "
               "bag', 'low'); location is where it's kept ('pantry', 'fridge', 'freezer'). "
               "Leave either out to keep what was saved before.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "quantity": {"type": "string"},
        "location": {"type": "string"},
    },
    "required": ["name"],
}


def run(ctx, name, quantity=None, location=None):
    name = name.strip()
    if not name:
        raise ValueError("name is empty")
    # "Black beans" and "black bean" are one item.
    name = meals.same_item(name, ctx.store.list_pantry()) or name
    existed = ctx.store.save_pantry(name, ctx.user["id"], _clean(quantity), _clean(location),
                                    today(ctx).isoformat())
    if existed:
        return f"Updated {name} in the pantry." if quantity or location \
            else f"{name} was already in the pantry."
    return f"Added {name} to the pantry."


def _clean(value):
    value = (value or "").strip()
    return value[:60] or None
