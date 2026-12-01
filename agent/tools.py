"""Tools the agent can call.

Each tool is a plain Python function plus a JSON schema the model reads.
To add a tool: write the function, then add an entry to TOOLS at the bottom.

The grocery list lives in a small JSON file (data/groceries.json by default,
or wherever HOME_BASE_DATA points).
"""

import json
import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("HOME_BASE_DATA", Path(__file__).parent / "data"))
GROCERY_FILE = DATA_DIR / "groceries.json"


# --- storage -------------------------------------------------------------

def _load_groceries():
    if not GROCERY_FILE.exists():
        return []
    return json.loads(GROCERY_FILE.read_text())


def _save_groceries(items):
    GROCERY_FILE.parent.mkdir(parents=True, exist_ok=True)
    GROCERY_FILE.write_text(json.dumps(items, indent=2) + "\n")


def _find(items, name):
    for item in items:
        if item["name"].lower() == name.strip().lower():
            return item
    return None


# --- grocery tools ---------------------------------------------------------

def add_grocery_item(name, quantity="1", section="other"):
    items = _load_groceries()
    existing = _find(items, name)
    if existing:
        existing["quantity"] = quantity
        existing["section"] = section
        _save_groceries(items)
        return f"Updated {existing['name']} (qty {quantity})."
    items.append({"name": name.strip(), "quantity": quantity, "section": section})
    _save_groceries(items)
    return f"Added {name.strip()} (qty {quantity}, {section})."


def remove_grocery_item(name):
    items = _load_groceries()
    existing = _find(items, name)
    if not existing:
        return f"{name} isn't on the list."
    items.remove(existing)
    _save_groceries(items)
    return f"Removed {existing['name']}."


def list_groceries():
    items = _load_groceries()
    if not items:
        return "The grocery list is empty."
    return json.dumps(items)


def clear_groceries():
    _save_groceries([])
    return "Cleared the grocery list."


# --- registry --------------------------------------------------------------
# name -> (function, description, input schema)

TOOLS = {
    "add_grocery_item": (
        add_grocery_item,
        "Add an item to the grocery list, or update its quantity and section "
        "if it's already there.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "The item, e.g. 'milk'."},
                "quantity": {"type": "string", "description": "How many or how much, e.g. '2' or '1 lb'."},
                "section": {
                    "type": "string",
                    "description": "Store section.",
                    "enum": ["produce", "meat & seafood", "dairy & eggs", "bakery",
                             "pantry", "frozen", "drinks", "household", "other"],
                },
            },
            "required": ["name"],
        },
    ),
    "remove_grocery_item": (
        remove_grocery_item,
        "Remove an item from the grocery list by name.",
        {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    ),
    "list_groceries": (
        list_groceries,
        "Return every item on the grocery list as JSON.",
        {"type": "object", "properties": {}},
    ),
    "clear_groceries": (
        clear_groceries,
        "Empty the whole grocery list. Only when someone clearly asks.",
        {"type": "object", "properties": {}},
    ),
}


def tool_schemas():
    """The tool list in the shape the Claude API expects."""
    return [
        {"name": name, "description": desc, "input_schema": schema}
        for name, (_, desc, schema) in TOOLS.items()
    ]


def run_tool(name, args):
    """Run a tool by name. Errors come back as text so the model can recover."""
    if name not in TOOLS:
        return f"Unknown tool: {name}", True
    func = TOOLS[name][0]
    try:
        return func(**args), False
    except Exception as err:  # keep the chat alive on a bad call
        return f"{name} failed: {err}", True
