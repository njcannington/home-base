from .. import meals
from . import _shared
from .add_grocery_item import SECTIONS

NAME = "propose_dinners"
DESCRIPTION = ("Put this week's dinner ideas up for the family to vote on. Give 5 or 6 dinners "
               "(3 to 7 allowed). For a go-to meal, give just `go_to_meal` (its name) and the "
               "sale items it uses: its ingredients come from the saved meal. For a new idea, "
               "give its name, the sale items it's built around and every ingredient it needs. "
               "Replaces a vote that's still open this week. Doesn't touch the grocery list: "
               "only the dinners chosen later go on it.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "dinners": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "go_to_meal": {"type": "string",
                                   "description": "A go-to meal's name, as list_go_to_meals has it."},
                    "name": {"type": "string", "description": "e.g. 'Sheet-pan chicken thighs'. "
                             "Needed for a new idea; a go-to meal keeps its own."},
                    "sale_items": {"type": "array", "items": {"type": "string"},
                                   "description": "The sale items it uses, as kroger_sales named them."},
                    "ingredients": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "quantity": {"type": "string"},
                                "section": {"type": "string", "enum": SECTIONS},
                            },
                            "required": ["name"],
                        },
                    },
                },
                "required": [],
            },
        },
    },
    "required": ["dinners"],
}


def run(ctx, dinners):
    if not isinstance(dinners, list) or not meals.MIN_DINNERS <= len(dinners) <= meals.MAX_DINNERS:
        raise ValueError(f"give {meals.MIN_DINNERS} to {meals.MAX_DINNERS} dinners")
    clean = []
    for dinner in dinners:
        if not isinstance(dinner, dict):
            raise ValueError("every dinner is an object")
        if str(dinner.get("go_to_meal") or "").strip():
            clean.append(_from_go_to(ctx, dinner))
            continue
        if not str(dinner.get("name", "")).strip():
            raise ValueError("every dinner needs a name (or a go_to_meal)")
        ingredients = []
        for ing in dinner.get("ingredients") or []:
            if not isinstance(ing, dict) or not str(ing.get("name", "")).strip():
                raise ValueError(f"{dinner['name']}: every ingredient needs a name")
            section = ing.get("section") if ing.get("section") in SECTIONS else "other"
            ingredients.append({"name": ing["name"].strip(),
                                "quantity": str(ing.get("quantity") or "1"), "section": section})
        if not ingredients:
            raise ValueError(f"{dinner['name']}: list its ingredients")
        sale_items = [str(s) for s in dinner.get("sale_items") or []]
        clean.append({"name": dinner["name"].strip(), "sale_items": sale_items,
                      "ingredients": ingredients})
    names = [d["name"].lower() for d in clean]
    if len(set(names)) != len(names):
        raise ValueError("the same dinner is in there twice")
    week = _shared.plan_week(ctx)
    ctx.store.new_meal_plan(week, clean, ctx.user["id"])
    lines = "; ".join(f"{n}. {d['name']}" for n, d in enumerate(clean, 1))
    return f"Vote open for the week of {week}: {lines}."


def _from_go_to(ctx, dinner):
    meal = ctx.store.go_to_meal(dinner["go_to_meal"].strip())
    if not meal:
        raise ValueError(f"there's no go-to meal called {dinner['go_to_meal']}; "
                         "check list_go_to_meals")
    return {"name": meal["name"], "go_to": meal["name"],
            "sale_items": [str(s) for s in dinner.get("sale_items") or []],
            "ingredients": meal["ingredients"]}
