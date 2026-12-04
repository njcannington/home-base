NAME = "remove_go_to_meal"
DESCRIPTION = ("Take a meal off the go-to meals, with its ingredients and how-to. Waits for a "
               "yes, since it can't be undone.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
}


def run(ctx, name):
    if ctx.store.remove_go_to_meal(name.strip()):
        return f"Took {name} off the go-to meals."
    return f"There's no go-to meal called {name}."
