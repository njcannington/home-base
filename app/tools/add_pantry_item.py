NAME = "add_pantry_item"
DESCRIPTION = ("Note something the family already has at home, so the dinner plan doesn't put "
               "it on the grocery list. Use the plain name, e.g. 'rice' or 'olive oil'.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
}


def run(ctx, name):
    name = name.strip()
    if not name:
        raise ValueError("name is empty")
    if ctx.store.add_pantry(name, ctx.user["id"]):
        return f"{name} was already in the pantry."
    return f"Added {name} to the pantry."
