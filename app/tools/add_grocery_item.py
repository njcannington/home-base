NAME = "add_grocery_item"
DESCRIPTION = ("Add an item to the grocery list, or update its quantity and section "
               "if it's already there. `store` puts it on that store's list; leave it out for "
               "the usual Kroger list.")
STORES = ["kroger", "publix", "costco"]
SECTIONS = ["produce", "meat & seafood", "dairy & eggs", "bakery",
            "pantry", "frozen", "drinks", "household", "other"]
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "The item, e.g. 'milk'."},
        "quantity": {"type": "string", "description": "How many or how much, e.g. '2' or '1 lb'."},
        "section": {"type": "string", "description": "Store section.", "enum": SECTIONS},
        "store": {"type": "string", "enum": STORES,
                  "description": "Only when they say where to buy it."},
    },
    "required": ["name"],
}


def run(ctx, name, quantity="1", section="other", store=None):
    name = name.strip()
    if not name:
        raise ValueError("name is empty")
    existed = ctx.store.save_grocery(name, quantity, section, ctx.user["id"], store)
    where = f", {store.title()}" if store else ""
    if existed:
        return f"Updated {name} (qty {quantity}{where})."
    return f"Added {name} (qty {quantity}, {section}{where})."
