"""Offline tests for the family's go-to meals and how the weekly plan starts
from them. Kroger is a small stand-in object and the model is the stand-in
from test_app, so no keys or network are needed.

    python3 -m unittest tests.test_go_to_meals
"""

import json
import re
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from app import guards, meals, tools
from app.agent import Agent
from app.store import Store
from tests.test_app import FakeModel, ends, tool_use, uses

WEDNESDAY = date(2026, 12, 2)       # plans the week of Monday Nov 30
NEXT_WEDNESDAY = date(2026, 12, 9)  # plans the week of Monday Dec 7


def sale(name, term, price, regular, size="1 lb"):
    return {"product_id": f"{term}:{name}", "name": name, "brand": "Kroger", "size": size,
            "category": "", "regular": regular, "price": price, "on_sale": True,
            "percent_off": round(100 * (regular - price) / regular), "term": term}


SALES = {
    "chicken thighs": [sale("Chicken Thighs", "chicken thighs", 3.99, 5.99)],
    "ground beef": [sale("80% Lean Ground Beef", "ground beef", 4.99, 6.49)],
    "bell peppers": [sale("Green Bell Pepper", "bell peppers", 0.69, 0.99, "each")],
    "shrimp": [sale("Raw Large Shrimp", "shrimp", 6.99, 9.99)],
    "flank steak": [sale("Beef Flank Steak", "flank steak", 7.99, 11.99)],
    "rice": [sale("Long Grain Rice", "rice", 1.50, 2.00)],
}


class FakeKroger:
    """Stands in for app.kroger.Kroger: same `sales` and `location_id`, and
    records each search."""

    location_id = "01100482"

    def __init__(self, sales=SALES):
        self.table = sales
        self.searched = []

    def sales(self, terms):
        self.searched.extend(terms)
        found = [i for t in terms for i in self.table.get(t, [])]
        return sorted(found, key=lambda i: (-i["percent_off"], i["name"]))


def ing(name, quantity="1", section="other"):
    return {"name": name, "quantity": quantity, "section": section}


FAJITAS = {"name": "Chicken fajitas", "tags": ["Tex-Mex", "kid favorite"],
           "how_to": "Slice, sear, wrap.",
           "ingredients": [ing("boneless chicken thighs", "2 lb", "meat & seafood"),
                           ing("bell peppers", "3", "produce"),
                           ing("tortillas", "10", "bakery")]}
SPAGHETTI = {"name": "Spaghetti", "tags": ["italian"],
             "ingredients": [ing("ground beef", "1.5 lb", "meat & seafood"),
                             ing("spaghetti", "1 lb", "pantry"),
                             ing("pasta sauce", "1 jar", "pantry")]}
STIR_FRY = {"name": "Flank steak stir fry", "tags": ["asian"],
            "ingredients": [ing("flank steak", "1.5 lb", "meat & seafood"),
                            ing("rice vinegar", "1 bottle", "pantry"),
                            ing("broccoli", "2 heads", "produce")]}
SHRIMP_GRITS = {"name": "Shrimp and grits", "tags": ["seafood", "southern"],
                "notes": "Chicken for anyone who skips shrimp.",
                "ingredients": [ing("shrimp", "1.5 lb", "meat & seafood"),
                                ing("chicken breast", "1 lb", "meat & seafood"),
                                ing("grits", "1 bag", "pantry")]}
MEATLOAF = {"name": "Meatloaf", "tags": ["southern"],
            "ingredients": [ing("ground turkey", "2 lb", "meat & seafood"),
                            ing("ketchup", "1", "pantry")]}

NEW_IDEA = {"name": "Sheet-pan sausage", "sale_items": ["Smoked Sausage"],
            "ingredients": [ing("smoked sausage", "2", "meat & seafood"),
                            ing("potatoes", "2 lb", "produce")]}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "test.db")
        self.store.set_user("Nic", "pw", "parent")
        self.store.set_user("Hudson", "pw")
        users = {u["name"]: u for u in self.store.list_users()}
        self.nic, self.hudson = users["Nic"], users["Hudson"]
        self.kroger = FakeKroger()

    def tearDown(self):
        self.tmp.cleanup()

    def run_tool(self, user, tool, today=WEDNESDAY, **args):
        ctx = tools.Context(store=self.store, user=user, kroger=self.kroger, today=today)
        return tools.run(tool, args, ctx)

    def ok(self, user, tool, today=WEDNESDAY, **args):
        out, err = self.run_tool(user, tool, today=today, **args)
        self.assertFalse(err, out)
        return out

    def save(self, *meals_, user=None):
        for m in meals_:
            self.ok(user or self.nic, "save_go_to_meal", **m)


class MatchingTest(unittest.TestCase):
    def test_matches_the_thing_itself_not_a_word_in_it(self):
        self.assertTrue(meals.matches_sale("boneless chicken thighs", "chicken thighs"))
        self.assertTrue(meals.matches_sale("Chicken Thigh", "chicken thighs"))
        self.assertTrue(meals.matches_sale("steak", "flank steak"))
        self.assertTrue(meals.matches_sale("shredded cheese", "Shredded Cheese"))
        self.assertFalse(meals.matches_sale("rice vinegar", "rice"))
        self.assertFalse(meals.matches_sale("pasta sauce", "pasta"))
        self.assertFalse(meals.matches_sale("chicken broth", "whole chicken"))
        self.assertFalse(meals.matches_sale("chicken breast", "chicken thighs"))
        self.assertFalse(meals.matches_sale("", "rice"))

    def test_watch_terms_are_the_proteins_not_already_searched(self):
        go_to = [{"ingredients": FAJITAS["ingredients"]}, {"ingredients": STIR_FRY["ingredients"]},
                 {"ingredients": [ing("Flank Steak", section="meat & seafood")]}]
        self.assertEqual(meals.watch_terms(go_to, ["chicken thighs"]),
                         ["boneless chicken thighs", "flank steak"])
        self.assertEqual(meals.watch_terms(go_to, ["boneless chicken thighs", "flank steak"]), [])

    def test_order_on_sale_first_recent_after_biggest_discount_first(self):
        go_to = [
            {"name": "Meatloaf", "tags": [], "notes": "", "last_chosen": None,
             "ingredients": MEATLOAF["ingredients"]},
            {"name": "Spaghetti", "tags": [], "notes": "", "last_chosen": None,
             "ingredients": SPAGHETTI["ingredients"]},
            {"name": "Chicken fajitas", "tags": [], "notes": "", "last_chosen": "2026-11-23",
             "ingredients": FAJITAS["ingredients"]},
            {"name": "Flank steak stir fry", "tags": [], "notes": "", "last_chosen": "2026-11-09",
             "ingredients": STIR_FRY["ingredients"]},
        ]
        items = [i for found in SALES.values() for i in found]
        found = meals.go_to_on_sale(go_to, items, "2026-11-30")
        self.assertEqual([m["name"] for m in found],
                         ["Flank steak stir fry", "Spaghetti", "Chicken fajitas", "Meatloaf"])
        stir_fry = found[0]
        self.assertEqual([s["ingredient"] for s in stir_fry["on_sale"]], ["flank steak"],
                         "rice vinegar isn't the rice on sale")
        self.assertEqual(stir_fry["last_had_week_of"], "2026-11-09")
        self.assertEqual(found[2]["on_sale"][0]["sale_item"], "Chicken Thighs")
        self.assertEqual(found[3]["on_sale"], [])


class GoToMealToolsTest(Base):
    def test_every_go_to_tool_is_tagged_and_removing_asks_first(self):
        for name in ("save_go_to_meal", "list_go_to_meals", "remove_go_to_meal",
                     "go_to_meals_on_sale"):
            self.assertIn(name, tools.TOOLS)
            self.assertIn(name, guards.ACCESS)
        self.assertEqual(guards.access_for("save_go_to_meal"), guards.SAFE)
        self.assertEqual(guards.access_for("list_go_to_meals"), guards.READ)
        self.assertEqual(guards.access_for("go_to_meals_on_sale"), guards.READ)
        self.assertEqual(guards.access_for("remove_go_to_meal"), guards.NEEDS_APPROVAL)

    def test_add_change_rename_and_remove(self):
        out = self.ok(self.hudson, "save_go_to_meal", **FAJITAS)
        self.assertIn("Added Chicken fajitas", out)
        meal = self.store.go_to_meal("chicken FAJITAS")
        self.assertEqual(meal["tags"], ["tex-mex", "kid favorite"])
        self.assertEqual(meal["how_to"], "Slice, sear, wrap.")
        self.assertEqual(meal["ingredients"][0],
                         {"name": "boneless chicken thighs", "quantity": "2 lb",
                          "section": "meat & seafood"})

        out = self.ok(self.nic, "save_go_to_meal", name="chicken fajitas",
                      notes="Molly likes extra onions")
        self.assertIn("Updated chicken fajitas: notes", out)
        meal = self.store.go_to_meal("Chicken fajitas")
        self.assertEqual(meal["notes"], "Molly likes extra onions")
        self.assertEqual(len(meal["ingredients"]), 3, "fields not given stay as they were")
        self.assertEqual(meal["name"], "Chicken fajitas", "keeps the name it was saved with")

        self.ok(self.nic, "save_go_to_meal", name="Chicken fajitas", rename_to="Fajita night")
        self.assertIsNone(self.store.go_to_meal("Chicken fajitas"))
        self.assertEqual(self.store.go_to_meal("fajita night")["notes"], "Molly likes extra onions")

        self.save(SPAGHETTI)
        out, err = self.run_tool(self.nic, "save_go_to_meal", name="Spaghetti",
                                 rename_to="Fajita Night")
        self.assertTrue(err)
        self.assertIn("already a go-to meal", out)

        listed = json.loads(self.ok(self.nic, "list_go_to_meals"))
        self.assertEqual([m["name"] for m in listed], ["Fajita night", "Spaghetti"])
        self.assertEqual(listed[1]["ingredients"], ["ground beef", "spaghetti", "pasta sauce"])
        full = json.loads(self.ok(self.nic, "list_go_to_meals", name="spaghetti"))
        self.assertEqual(full["ingredients"][0]["quantity"], "1.5 lb")
        self.assertIn("No go-to meal called Tacos", self.ok(self.nic, "list_go_to_meals",
                                                            name="Tacos"))

        self.assertIn("Took", self.ok(self.nic, "remove_go_to_meal", name="SPAGHETTI"))
        self.assertIn("no go-to meal", self.ok(self.nic, "remove_go_to_meal", name="Spaghetti"))

    def test_bad_saves_are_refused(self):
        out, err = self.run_tool(self.nic, "save_go_to_meal", name="Tacos")
        self.assertTrue(err)
        self.assertIn("give its ingredients", out)
        out, err = self.run_tool(self.nic, "save_go_to_meal", name="Tacos", ingredients=[{}])
        self.assertTrue(err)
        out, err = self.run_tool(self.nic, "save_go_to_meal", name="Tacos", rename_to="Taco night")
        self.assertTrue(err)
        self.assertEqual(self.store.list_go_to_meals(), [])
        self.assertEqual(self.ok(self.nic, "list_go_to_meals"), "No go-to meals saved yet.")

    def test_save_a_dinner_from_this_weeks_vote(self):
        self.save(SPAGHETTI)
        self.ok(self.nic, "propose_dinners",
                dinners=[{"go_to_meal": "Spaghetti"}, NEW_IDEA, {**NEW_IDEA, "name": "Other"}])
        self.ok(self.nic, "save_go_to_meal", name="Sausage and potatoes", from_dinner=2,
                tags=["quick"])
        meal = self.store.go_to_meal("Sausage and potatoes")
        self.assertEqual([i["name"] for i in meal["ingredients"]], ["smoked sausage", "potatoes"])
        out, err = self.run_tool(self.nic, "save_go_to_meal", name="X", from_dinner=9)
        self.assertTrue(err)


class PlanFromGoToMealsTest(Base):
    def test_go_to_meals_on_sale_searches_their_proteins_once_a_day(self):
        self.assertIn("No go-to meals", self.ok(self.nic, "go_to_meals_on_sale"))
        self.save(FAJITAS, SPAGHETTI, STIR_FRY)
        found = json.loads(self.ok(self.nic, "go_to_meals_on_sale"))["go_to_meals"]
        searched = list(self.kroger.searched)
        settings = meals.load_settings()["sale_terms"]
        self.assertEqual(searched, settings + ["boneless chicken thighs", "flank steak"],
                         "ground beef is already a sale term; the others are added")
        self.assertEqual([m["name"] for m in found],   # 33%, 33% (ties by name), 23% off
                         ["Chicken fajitas", "Flank steak stir fry", "Spaghetti"])
        self.assertEqual([(s["ingredient"], s["sale_item"]) for s in found[0]["on_sale"]],
                         [("boneless chicken thighs", "Chicken Thighs"),
                          ("bell peppers", "Green Bell Pepper")])

        self.ok(self.nic, "go_to_meals_on_sale")
        self.ok(self.nic, "kroger_sales")
        self.assertEqual(self.kroger.searched, searched, "the rest of the day uses saved sales")

        self.save(SHRIMP_GRITS)
        self.ok(self.nic, "go_to_meals_on_sale")
        self.assertEqual(self.kroger.searched, searched, "shrimp and chicken breast are sale terms")
        self.save(MEATLOAF)
        self.ok(self.nic, "kroger_sales")
        self.assertEqual(self.kroger.searched[len(searched):], [],
                         "ground turkey is a sale term too")
        self.save({"name": "Pork roast", "ingredients": [ing("pork shoulder", "3 lb",
                                                             "meat & seafood")]})
        self.ok(self.nic, "go_to_meals_on_sale")
        self.assertEqual(self.kroger.searched[len(searched):], ["pork shoulder"],
                         "a meal added later in the day searches only what's new")

        self.ok(self.nic, "go_to_meals_on_sale", today=date(2026, 12, 3))
        self.assertGreater(len(self.kroger.searched), len(searched) + 1, "a new day searches again")

    def test_a_week_with_go_to_meals_then_they_rotate(self):
        self.save(SPAGHETTI, STIR_FRY, SHRIMP_GRITS)
        self.store.add_pantry("pasta sauce", self.nic["id"])
        out = self.ok(self.nic, "propose_dinners", dinners=[
            {"go_to_meal": "flank steak stir fry", "sale_items": ["Beef Flank Steak"]},
            {"go_to_meal": "Spaghetti"},
            NEW_IDEA])
        self.assertIn("1. Flank steak stir fry; 2. Spaghetti; 3. Sheet-pan sausage", out)
        vote = json.loads(self.ok(self.nic, "show_dinner_vote"))
        self.assertEqual([o.get("go_to_meal") for o in vote["options"]], [True, True, None])
        self.assertEqual(vote["options"][0]["sale_items"], ["Beef Flank Steak"])

        result = json.loads(self.ok(self.nic, "choose_dinners",
                                    dinners=[{"number": 1}, {"number": 3}]))
        self.assertEqual(result["ingredients_added"], 5)
        items = {i["name"]: i for i in self.store.list_groceries()}
        self.assertEqual(items["flank steak"]["meal"], "Flank steak stir fry")
        self.assertEqual(items["flank steak"]["quantity"], "1.5 lb")
        self.assertNotIn("spaghetti", items, "a go-to meal nobody picked stays off the list")

        self.assertEqual(self.store.go_to_meal("Flank steak stir fry")["last_chosen"],
                         "2026-11-30")
        self.assertIsNone(self.store.go_to_meal("Spaghetti")["last_chosen"])

        # Next week the stir fry is still on sale, but was just had, so it
        # goes after the other go-to meals on sale.
        found = json.loads(self.ok(self.nic, "go_to_meals_on_sale",
                                   today=NEXT_WEDNESDAY))["go_to_meals"]
        self.assertEqual([m["name"] for m in found],
                         ["Shrimp and grits", "Spaghetti", "Flank steak stir fry"])
        self.assertEqual(found[0]["notes"], "Chicken for anyone who skips shrimp.")

    def test_renaming_keeps_the_weeks_plan_linked(self):
        self.save(SPAGHETTI)
        self.ok(self.nic, "propose_dinners", dinners=[{"go_to_meal": "Spaghetti"}, NEW_IDEA,
                                                      {**NEW_IDEA, "name": "Other"}])
        self.ok(self.nic, "save_go_to_meal", name="Spaghetti", rename_to="Spaghetti night")
        self.ok(self.nic, "choose_dinners", dinners=[{"number": 1}])
        self.assertEqual(self.store.go_to_meal("Spaghetti night")["last_chosen"], "2026-11-30")

    def test_bad_go_to_proposals_are_refused(self):
        self.save(SPAGHETTI)
        out, err = self.run_tool(self.nic, "propose_dinners", dinners=[
            {"go_to_meal": "Tacos"}, NEW_IDEA, {**NEW_IDEA, "name": "Other"}])
        self.assertTrue(err)
        self.assertIn("no go-to meal called Tacos", out)
        out, err = self.run_tool(self.nic, "propose_dinners", dinners=[
            {"go_to_meal": "Spaghetti"}, {"go_to_meal": "spaghetti"}, NEW_IDEA])
        self.assertTrue(err)
        self.assertIn("twice", out)
        out, err = self.run_tool(self.nic, "propose_dinners", dinners=[
            {"sale_items": []}, NEW_IDEA, {**NEW_IDEA, "name": "Other"}])
        self.assertTrue(err)
        self.assertIn("needs a name", out)


class ThroughTheAgentTest(Base):
    def test_a_kid_adds_a_go_to_meal_right_away_but_removing_waits(self):
        model = FakeModel(uses(tool_use("t1", "save_go_to_meal", SPAGHETTI)),
                          ends("Saved Spaghetti."))
        agent = Agent(self.store, model, kroger=self.kroger, today=WEDNESDAY)
        events = list(agent.send(self.hudson, None, "we love spaghetti"))
        self.assertEqual(events[-1], {"type": "done", "text": "Saved Spaghetti."})
        self.assertNotIn("approval", [e["type"] for e in events])
        self.assertIsNotNone(self.store.go_to_meal("Spaghetti"))
        self.assertIn("## Go-to meals", model.calls[0]["system"])
        self.assertIn("go_to_meals_on_sale", model.calls[0]["system"])

        model.add(uses(tool_use("t2", "remove_go_to_meal", {"name": "Spaghetti"})))
        events = list(agent.send(self.nic, None, "drop spaghetti"))
        self.assertIn("approval", [e["type"] for e in events])
        self.assertIsNotNone(self.store.go_to_meal("Spaghetti"), "not removed without a yes")


class SkillSplitTest(unittest.TestCase):
    """Dinner planning and the grocery list are two skills, and each tool is
    listed in exactly one of them."""

    def tools_in(self, skill):
        text = (Path(__file__).resolve().parent.parent / "app" / "skills" / skill).read_text()
        block = text.split("Tools:", 1)[1].split("\n\n", 1)[0]
        return set(re.findall(r"`([a-z_]+)`", block))

    def test_each_tool_has_one_skill(self):
        plan, groceries = self.tools_in("meal-plan.md"), self.tools_in("groceries.md")
        self.assertEqual(plan & groceries, set())
        self.assertIn("save_go_to_meal", plan)
        self.assertIn("choose_dinners", plan)
        self.assertIn("list_pantry", groceries)
        self.assertIn("add_grocery_item", groceries)
        listed = (plan | groceries | self.tools_in("check-ins.md")
                  | self.tools_in("web-pages.md") | self.tools_in("homework.md"))
        self.assertEqual(set(tools.TOOLS) - listed, set(), "a tool no skill mentions")


class MigrationTest(unittest.TestCase):
    def test_old_meal_options_and_old_saved_sales(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.db"
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE meal_options (id INTEGER PRIMARY KEY, plan_id INTEGER NOT "
                       "NULL, number INTEGER NOT NULL, name TEXT NOT NULL, sale_items TEXT NOT "
                       "NULL, ingredients TEXT NOT NULL, day TEXT, pickup TEXT)")
            db.execute("CREATE TABLE kroger_sales (day TEXT NOT NULL, location_id TEXT NOT NULL, "
                       "items TEXT NOT NULL, PRIMARY KEY (day, location_id))")
            db.execute("INSERT INTO kroger_sales VALUES ('2026-12-02', '01100482', '[]')")
            db.commit()
            db.close()
            store = Store(path)
            self.assertIsNone(store.cached_sales("2026-12-02", "01100482"),
                              "sales saved the old way are searched again")
            store.set_user("Nic", "pw", "parent")
            nic = store.list_users()[0]
            store.new_meal_plan("2026-11-30", [{"name": "Tacos", "ingredients": [],
                                                "go_to": "Tacos"}], nic["id"])
            self.assertEqual(store.meal_plan("2026-11-30")["options"][0]["go_to"], "Tacos")


if __name__ == "__main__":
    unittest.main()
