NAME = "remove_grocery_item"
DESCRIPTION = "Remove an item from the grocery list by name."
INPUT_SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
}


def run(ctx, name):
    if ctx.store.remove_grocery(name.strip()):
        return f"Removed {name.strip()}."
    return f"{name} isn't on the list."
