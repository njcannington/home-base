NAME = "remove_publix_deal"
DESCRIPTION = "Take a Publix deal off, e.g. when someone says it's over or was wrong."
INPUT_SCHEMA = {
    "type": "object",
    "properties": {"item": {"type": "string"}},
    "required": ["item"],
}


def run(ctx, item):
    if ctx.store.remove_deal("publix", item.strip()):
        return f"Took the Publix deal on {item} off."
    return f"There's no Publix deal saved on {item}."
