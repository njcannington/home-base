import json

NAME = "list_pantry"
DESCRIPTION = ("Return everything noted as already at home (the pantry, fridge, freezer...) as "
               "JSON: name, rough quantity, location, and last_seen (the date it was last said "
               "or seen in a photo to be there). Pass location to see one spot only.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {"location": {"type": "string"}},
}


def run(ctx, location=None):
    items = ctx.store.pantry_items(location.strip() if location else None)
    if items:
        return json.dumps(items)
    return f"Nothing is saved for the {location}." if location else "The pantry list is empty."
