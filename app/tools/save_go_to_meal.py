from . import _shared
from .add_grocery_item import SECTIONS

NAME = "save_go_to_meal"
DESCRIPTION = ("Add a meal the family already likes to the go-to meals, or change one. The "
               "weekly dinner plan starts from these when their ingredients are on sale. A new "
               "meal needs its ingredients (or `from_dinner`); on an existing one, give only "
               "what changes, and `ingredients` replaces the whole list. `from_dinner` copies "
               "this week's dinner option with that number.")
INGREDIENT = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "Plain name, e.g. 'chicken thighs'."},
        "quantity": {"type": "string", "description": "For the family, e.g. '2 lb'."},
        "section": {"type": "string", "enum": SECTIONS},
    },
    "required": ["name"],
}
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "e.g. 'Chicken fajitas'."},
        "ingredients": {"type": "array", "items": INGREDIENT},
        "how_to": {"type": "string", "description": "A few short steps."},
        "tags": {"type": "array", "items": {"type": "string"},
                 "description": "e.g. 'seafood', 'kid favorite', 'quick', 'grill', 'tex-mex'. "
                                "Replaces the tags."},
        "notes": {"type": "string",
                  "description": "Swaps and the like, e.g. 'chicken for anyone who skips shrimp'."},
        "rename_to": {"type": "string"},
        "from_dinner": {"type": "integer",
                        "description": "This week's dinner option number to copy from."},
    },
    "required": ["name"],
}


def clean_ingredients(items, meal):
    if not isinstance(items, list):
        raise ValueError("ingredients must be a list")
    out = []
    for ing in items:
        if not isinstance(ing, dict) or not str(ing.get("name", "")).strip():
            raise ValueError(f"{meal}: every ingredient needs a name")
        section = ing.get("section") if ing.get("section") in SECTIONS else "other"
        out.append({"name": ing["name"].strip(), "quantity": str(ing.get("quantity") or "1"),
                    "section": section})
    return out


def run(ctx, name, ingredients=None, how_to=None, tags=None, notes=None, rename_to=None,
        from_dinner=None):
    name = name.strip()
    if not name:
        raise ValueError("name is empty")
    if from_dinner is not None:
        _shared.number_list([from_dinner], "from_dinner")
        plan = ctx.store.meal_plan(_shared.plan_week(ctx))
        option = next((o for o in (plan or {}).get("options", [])
                       if o["number"] == from_dinner), None)
        if not option:
            raise ValueError(f"there's no dinner numbered {from_dinner} this week")
        ingredients = ingredients or option["ingredients"]
    if ingredients is not None:
        ingredients = clean_ingredients(ingredients, name)
        if not ingredients:
            raise ValueError(f"{name}: list its ingredients")
    if tags is not None:
        if not isinstance(tags, list):
            raise ValueError("tags must be a list")
        tags = list(dict.fromkeys(str(t).strip().lower() for t in tags if str(t).strip()))
    rename_to = (rename_to or "").strip() or None
    existed = ctx.store.save_go_to_meal(name, ctx.user["id"], ingredients=ingredients,
                                        how_to=how_to, tags=tags, notes=notes,
                                        rename_to=rename_to)
    saved = rename_to or name
    if not existed:
        return f"Added {saved} to the go-to meals with {len(ingredients)} ingredients."
    changed = [k for k, v in (("name", rename_to), ("ingredients", ingredients),
                              ("how-to", how_to), ("tags", tags), ("notes", notes))
               if v is not None]
    return f"Updated {saved}: {', '.join(changed) or 'nothing changed'}."
