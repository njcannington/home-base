import json

NAME = "list_go_to_meals"
DESCRIPTION = ("The family's go-to meals (meals they already like). With `name`, that one "
               "meal in full: ingredients with quantities, how to make it, tags, notes. "
               "Without, every go-to meal with its tags and ingredient names.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string", "description": "One meal to show in full."}},
}


def run(ctx, name=""):
    if name.strip():
        meal = ctx.store.go_to_meal(name.strip())
        if not meal:
            names = [m["name"] for m in ctx.store.list_go_to_meals()]
            return f"No go-to meal called {name}. The go-to meals: {', '.join(names) or 'none yet'}."
        return json.dumps(meal)
    meals = ctx.store.list_go_to_meals()
    if not meals:
        return "No go-to meals saved yet."
    out = []
    for m in meals:
        entry = {"name": m["name"], "tags": m["tags"],
                 "ingredients": [i["name"] for i in m["ingredients"]]}
        if m["notes"]:
            entry["notes"] = m["notes"]
        if m["last_chosen"]:
            entry["last_had_week_of"] = m["last_chosen"]
        out.append(entry)
    return json.dumps(out)
