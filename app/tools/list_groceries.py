import json

NAME = "list_groceries"
DESCRIPTION = ("Return every item on the grocery list as JSON. Items the dinner plan added "
               "also have the dinners they're for (`meal`) and their Kroger `pickup` day. "
               "Items with a `store` (Publix, Costco) go on that store's list; the rest are "
               "the Kroger list.")
INPUT_SCHEMA = {"type": "object", "properties": {}}


def run(ctx):
    items = ctx.store.list_groceries()
    if not items:
        return "The grocery list is empty."
    return json.dumps(items)
