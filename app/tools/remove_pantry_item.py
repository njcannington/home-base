NAME = "remove_pantry_item"
DESCRIPTION = "Take something out of the pantry list when it's used up or gone."
INPUT_SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
}


def run(ctx, name):
    if ctx.store.remove_pantry(name.strip()):
        return f"Took {name.strip()} out of the pantry."
    return f"{name} isn't in the pantry."
