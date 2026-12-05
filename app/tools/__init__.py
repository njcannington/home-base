"""Tools the agent can call: one file per tool in this folder.

Each tool file defines:

    NAME          the name the model uses
    DESCRIPTION   what it does, for the model
    INPUT_SCHEMA  JSON schema of its arguments
    run(ctx, **args) -> str

`ctx` carries the store and the signed-in user, so a tool acts as that user,
plus the Kroger client, the calendar app and today's date (all None
normally: tools make the clients from .env and use the real date; tests
pass their own).
To add a tool, add a file here and tag it in guards.py. Files starting with
"_" are helpers, not tools.
"""

import importlib
import json
import pkgutil
from dataclasses import dataclass


@dataclass
class Context:
    store: object  # app.store.Store
    user: dict     # {"id": ..., "name": ..., "role": ...}
    kroger: object = None   # app.kroger.Kroger
    today: object = None    # datetime.date
    calendar: object = None  # app.gcal.GoogleCalendar or a stand-in; None: from .env


def _discover():
    found = {}
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        found[module.NAME] = module
    return found


TOOLS = _discover()


def schemas():
    """The tool list in the shape the Claude API expects."""
    return [
        {"name": t.NAME, "description": t.DESCRIPTION, "input_schema": t.INPUT_SCHEMA}
        for t in TOOLS.values()
    ]


def problem_with(args, schema):
    """Why `args` doesn't fit the schema, or None if it does."""
    if not isinstance(args, dict):
        return "input must be an object"
    props = schema.get("properties", {})
    for key in schema.get("required", []):
        if key not in args:
            return f"missing {key}"
    for key, value in args.items():
        if key not in props:
            return f"unexpected field {key}"
        spec = props[key]
        if spec.get("type") == "string" and not isinstance(value, str):
            return f"{key} must be text"
        if "enum" in spec and value not in spec["enum"]:
            return f"{key} must be one of {', '.join(spec['enum'])}"
    return None


def run(name, args, ctx):
    """Run a tool. Returns (output, is_error); errors come back as text so the
    model can recover."""
    tool = TOOLS.get(name)
    if tool is None:
        return f"Unknown tool: {name}", True
    problem = problem_with(args, tool.INPUT_SCHEMA)
    if problem:
        return json.dumps({"INVALID_INPUT": problem, "input": args}), True
    try:
        return tool.run(ctx, **args), False
    except Exception as err:  # keep the chat alive on a bad call
        return f"{name} failed: {err}", True
