NAME = "clear_groceries"
DESCRIPTION = "Empty the whole grocery list. Only when someone clearly asks."
INPUT_SCHEMA = {"type": "object", "properties": {}}


def run(ctx):
    ctx.store.clear_groceries()
    return "Cleared the grocery list."
