import json

NAME = "list_pantry"
DESCRIPTION = "Return everything noted as already at home (the pantry), as JSON."
INPUT_SCHEMA = {"type": "object", "properties": {}}


def run(ctx):
    items = ctx.store.list_pantry()
    return json.dumps(items) if items else "The pantry list is empty."
