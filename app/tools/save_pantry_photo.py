"""Save what a photo of the pantry, fridge or freezer shows."""

import json

from .. import meals
from ._shared import today

NAME = "save_pantry_photo"
DESCRIPTION = (
    "After reading a photo of where food is kept (pantry shelves, fridge, freezer, a cabinet), "
    "save what you can see in it. Each item gets a plain name ('black beans', not a brand) and a "
    "rough quantity ('3 cans', 'half a bag', 'nearly empty'). Items already saved are updated "
    "and marked as seen today. This never takes anything off: the result lists what's saved for "
    "that spot but wasn't in this photo (not_seen), so you can ask whether those are used up "
    "or just out of frame. Only take one off when someone says it's gone.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "location": {"type": "string",
                     "description": "Where the photo was taken: pantry, fridge, freezer..."},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"name": {"type": "string"}, "quantity": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    "required": ["location", "items"],
}

MAX_ITEMS = 100


def run(ctx, location, items):
    location = location.strip().lower()[:40]
    if not location:
        raise ValueError("location is empty")
    if not isinstance(items, list) or not items:
        raise ValueError("items must be a list of what's in the photo")
    if len(items) > MAX_ITEMS:
        raise ValueError(f"at most {MAX_ITEMS} items per photo")

    seen_on = today(ctx).isoformat()
    known = ctx.store.list_pantry()
    added, updated, seen = [], [], []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise ValueError("each item needs a name")
        name = item["name"].strip()[:60]
        if not name:
            continue
        quantity = item.get("quantity")
        quantity = (quantity.strip()[:60] or None) if isinstance(quantity, str) else None
        name = meals.same_item(name, known) or name
        if ctx.store.save_pantry(name, ctx.user["id"], quantity, location, seen_on):
            updated.append(name)
        else:
            added.append(name)
            known.append(name)
        seen.append(name)

    seen_keys = {meals.normalize(n) for n in seen}
    not_seen = [i for i in ctx.store.pantry_items(location)
                if meals.normalize(i["name"]) not in seen_keys]
    return json.dumps({"location": location, "added": added, "updated": updated,
                       "not_seen": not_seen})
