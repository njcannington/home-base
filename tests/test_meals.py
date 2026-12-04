"""Offline tests for the Kroger sales and the weekly dinner plan. Kroger is a
fake HTTP transport and the model is the stand-in from test_app, so no keys
or network are needed.

    python3 -m unittest tests.test_meals
"""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

import httpx

from app import guards, meals, tools
from app.agent import Agent
from app.kroger import Kroger, KrogerError, NotSetUp, product
from app.store import Store
from tests.test_app import FakeModel, ends, tool_use, uses

WEDNESDAY = date(2026, 12, 2)       # plans the week of Monday Nov 30
SATURDAY = date(2026, 12, 5)        # plans the coming week, Monday Dec 7


def kroger_product(pid, name, regular, promo=0, size="1 lb"):
    return {"productId": pid, "description": name, "brand": "Kroger", "categories": ["Meat"],
            "items": [{"size": size, "price": {"regular": regular, "promo": promo}}]}


class FakeKroger:
    """A stand-in for Kroger's API: answers the token, products and locations
    calls, and records every request."""

    def __init__(self, products=None, token_status=200):
        self.products = products or {}
        self.token_status = token_status
        self.requests = []
        self.tokens = 0
        self.expire_next = False

    def __call__(self, request):
        self.requests.append(request)
        if request.url.path == "/v1/connect/oauth2/token":
            self.tokens += 1
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "invalid_client"})
            return httpx.Response(200, json={"access_token": f"tok{self.tokens}",
                                             "expires_in": 1800})
        if self.expire_next:
            self.expire_next = False
            return httpx.Response(401, json={"error": "expired"})
        if request.url.path == "/v1/products":
            term = request.url.params["filter.term"]
            return httpx.Response(200, json={"data": self.products.get(term, [])})
        if request.url.path == "/v1/locations":
            return httpx.Response(200, json={"data": [{
                "locationId": "01100482", "name": "Kroger Richmond Hill",
                "address": {"addressLine1": "1 Main St", "city": "Richmond Hill", "state": "GA"}}]})
        return httpx.Response(404)


def client(fake, location="01100482"):
    return Kroger("id", "secret", location, http=httpx.Client(transport=httpx.MockTransport(fake)))


SALES = {
    "chicken thighs": [kroger_product("1", "Chicken Thighs", 5.99, 3.99),
                       kroger_product("2", "Organic Chicken Thighs", 8.99)],
    "ground beef": [kroger_product("3", "80% Lean Ground Beef", 6.49, 4.99)],
    "salmon": [kroger_product("4", "Atlantic Salmon", 11.99, 8.99)],
}


class KrogerTest(unittest.TestCase):
    def test_sales_keeps_only_marked_down_items_biggest_discount_first(self):
        fake = FakeKroger(SALES)
        found = client(fake).sales(["chicken thighs", "ground beef", "salmon", "chicken thighs"])
        self.assertEqual([i["name"] for i in found],
                         ["Chicken Thighs", "Atlantic Salmon", "80% Lean Ground Beef"])
        self.assertEqual(found[0]["price"], 3.99)
        self.assertEqual(found[0]["regular"], 5.99)
        self.assertEqual(found[0]["percent_off"], 33)

    def test_search_sends_the_store_and_signs_in_once(self):
        fake = FakeKroger(SALES)
        kroger = client(fake)
        kroger.search("salmon")
        kroger.search("ground beef")
        self.assertEqual(fake.tokens, 1)
        token_call = fake.requests[0]
        self.assertEqual(token_call.method, "POST")
        self.assertIn(b"grant_type=client_credentials", token_call.content)
        self.assertIn(b"scope=product.compact", token_call.content)
        self.assertTrue(token_call.headers["authorization"].startswith("Basic "))
        search = fake.requests[1]
        self.assertEqual(search.url.params["filter.locationId"], "01100482")
        self.assertEqual(search.headers["authorization"], "Bearer tok1")

    def test_an_expired_token_is_renewed_once(self):
        fake = FakeKroger(SALES)
        kroger = client(fake)
        kroger.search("salmon")
        fake.expire_next = True
        self.assertEqual(kroger.search("salmon")[0]["name"], "Atlantic Salmon")
        self.assertEqual(fake.tokens, 2)

    def test_bad_keys_and_missing_settings_say_what_to_fix(self):
        with self.assertRaisesRegex(KrogerError, "KROGER_CLIENT_ID"):
            client(FakeKroger(token_status=401)).search("salmon")
        with self.assertRaisesRegex(NotSetUp, "KROGER_LOCATION_ID"):
            client(FakeKroger(), location="").search("salmon")
        with self.assertRaisesRegex(NotSetUp, "KROGER_CLIENT_ID"):
            Kroger.from_env({})

    def test_stores_lists_ids(self):
        stores = client(FakeKroger()).stores("31324")
        self.assertEqual(stores[0]["location_id"], "01100482")
        self.assertEqual(stores[0]["address"], "1 Main St, Richmond Hill, GA")

    def test_product_with_no_price_or_promo(self):
        self.assertFalse(product({"productId": "9", "description": "Seasonal Pie"})["on_sale"])
        regular = product(kroger_product("5", "Rice", 2.49))
        self.assertEqual((regular["price"], regular["on_sale"]), (2.49, False))


class MealLogicTest(unittest.TestCase):
    def test_week_being_planned(self):
        self.assertEqual(meals.week_of(WEDNESDAY), date(2026, 11, 30))
        self.assertEqual(meals.week_of(SATURDAY), date(2026, 12, 7))
        self.assertEqual(meals.week_of(date(2026, 12, 7)), date(2026, 12, 7))

    def test_default_pickups_split_the_week(self):
        pickups = meals.load_settings()["pickups"]
        self.assertEqual(meals.pickup_for("wednesday", pickups), "monday")
        self.assertEqual(meals.pickup_for("thursday", pickups), "monday")
        self.assertEqual(meals.pickup_for("saturday", pickups), "friday")
        for day in meals.DAYS:
            self.assertIsNotNone(meals.pickup_for(day, pickups), day)

    def test_assign_days_fills_the_gaps(self):
        self.assertEqual(meals.assign_days([(1, None), (2, "monday"), (3, None)]),
                         [(1, "tuesday"), (2, "monday"), (3, "wednesday")])
        with self.assertRaises(ValueError):
            meals.assign_days([(1, "monday"), (2, "monday")])

    def test_pantry_matching(self):
        pantry = ["Rice", "yellow onions", "Olive Oil", "tomatoes"]
        self.assertEqual(meals.in_pantry("rice", pantry), "Rice")
        self.assertEqual(meals.in_pantry("Yellow onion", pantry), "yellow onions")
        self.assertEqual(meals.in_pantry("tomato", pantry), "tomatoes")
        self.assertIsNone(meals.in_pantry("rice vinegar", pantry))

    def test_bad_settings_are_refused(self):
        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
            f.write('[pickups]\nmonday = ["moonday"]\n')
        try:
            with self.assertRaisesRegex(ValueError, "moonday"):
                meals.load_settings(f.name)
        finally:
            Path(f.name).unlink()


DINNERS = [
    {"name": "Sheet-pan chicken thighs", "sale_items": ["Chicken Thighs"],
     "ingredients": [{"name": "chicken thighs", "quantity": "2 lb", "section": "meat & seafood"},
                     {"name": "potatoes", "quantity": "2 lb", "section": "produce"},
                     {"name": "olive oil", "section": "pantry"}]},
    {"name": "Beef tacos", "sale_items": ["80% Lean Ground Beef"],
     "ingredients": [{"name": "ground beef", "quantity": "1 lb", "section": "meat & seafood"},
                     {"name": "tortillas", "section": "bakery"},
                     {"name": "Potato", "quantity": "1", "section": "produce"}]},
    {"name": "Salmon and rice", "sale_items": ["Atlantic Salmon"],
     "ingredients": [{"name": "salmon", "quantity": "1.5 lb", "section": "meat & seafood"},
                     {"name": "rice", "section": "pantry"}]},
]


class MealPlanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "test.db")
        self.store.set_user("Nic", "pw", "parent")
        self.store.set_user("Hudson", "pw")
        users = {u["name"]: u for u in self.store.list_users()}
        self.nic, self.hudson = users["Nic"], users["Hudson"]
        self.fake = FakeKroger(SALES)
        self.kroger = client(self.fake)

    def tearDown(self):
        self.tmp.cleanup()

    def run_tool(self, user, tool, today=WEDNESDAY, **args):
        ctx = tools.Context(store=self.store, user=user, kroger=self.kroger, today=today)
        return tools.run(tool, args, ctx)

    def test_kroger_tools_are_read_only_and_new_tools_are_tagged(self):
        self.assertEqual(guards.access_for("kroger_sales"), guards.READ)
        self.assertEqual(guards.access_for("kroger_price"), guards.READ)
        for name in tools.TOOLS:
            self.assertIn(name, guards.ACCESS)

    def test_sales_are_kept_for_the_day(self):
        out, err = self.run_tool(self.nic, "kroger_sales")
        self.assertFalse(err, out)
        sales = json.loads(out)["sales"]
        self.assertEqual(sales[0], {"name": "Chicken Thighs", "size": "1 lb", "sale_price": 3.99,
                                    "regular_price": 5.99, "percent_off": 33})
        calls = len(self.fake.requests)
        out, _ = self.run_tool(self.nic, "kroger_sales", look_for="salmon")
        self.assertEqual(len(self.fake.requests), calls, "second ask the same day uses the saved sales")
        self.assertEqual([s["name"] for s in json.loads(out)["sales"]], ["Atlantic Salmon"])
        self.run_tool(self.nic, "kroger_sales", today=date(2026, 12, 3))
        self.assertGreater(len(self.fake.requests), calls, "a new day checks again")

    def test_not_set_up_is_said_plainly(self):
        self.kroger = None
        import os
        from unittest import mock
        from app.tools import _shared
        with mock.patch.dict(os.environ, {"KROGER_CLIENT_ID": "", "KROGER_CLIENT_SECRET": ""}), \
                mock.patch.object(_shared, "_client", None):
            out, err = self.run_tool(self.nic, "kroger_sales")
        self.assertTrue(err)
        self.assertIn("Kroger isn't set up yet", out)

    def test_price_lookup(self):
        out, err = self.run_tool(self.nic, "kroger_price", item="chicken thighs")
        self.assertFalse(err, out)
        found = json.loads(out)
        self.assertEqual(found[0], {"name": "Chicken Thighs", "size": "1 lb", "price": 3.99,
                                    "on_sale": True, "regular_price": 5.99})
        self.assertEqual(found[1]["on_sale"], False)

    def test_a_week_from_ideas_to_list(self):
        self.store.save_grocery("milk", "1", "dairy & eggs", self.nic["id"])
        self.run_tool(self.nic, "add_pantry_item", name="Rice")
        self.run_tool(self.nic, "add_pantry_item", name="olive oil")

        out, err = self.run_tool(self.nic, "propose_dinners", dinners=DINNERS)
        self.assertFalse(err, out)
        self.assertIn("1. Sheet-pan chicken thighs", out)
        self.assertEqual(self.store.list_groceries(), [
            {"name": "milk", "quantity": "1", "section": "dairy & eggs"}],
            "ideas alone add nothing to the list")

        self.assertFalse(self.run_tool(self.nic, "vote_dinners", numbers=[1, 2])[1])
        self.assertFalse(self.run_tool(self.hudson, "vote_dinners", numbers=[2])[1])
        self.run_tool(self.hudson, "vote_dinners", numbers=[2, 3])   # replaces his vote
        vote = json.loads(self.run_tool(self.nic, "show_dinner_vote")[0])
        self.assertEqual(vote["status"], "voting")
        self.assertEqual([o["votes"] for o in vote["options"]],
                         [["Nic"], ["Hudson", "Nic"], ["Hudson"]])

        out, err = self.run_tool(self.hudson, "choose_dinners", dinners=[{"number": 1}])
        self.assertTrue(err)
        self.assertIn("only a parent", out)

        out, err = self.run_tool(self.nic, "choose_dinners",
                                 dinners=[{"number": 2, "day": "friday"}, {"number": 1}])
        self.assertFalse(err, out)
        result = json.loads(out)
        self.assertEqual(result["chosen"], [   # in week order
            {"dinner": "Sheet-pan chicken thighs", "day": "monday", "pickup": "monday"},
            {"dinner": "Beef tacos", "day": "friday", "pickup": "friday"}])
        self.assertEqual(result["already_at_home"], ["olive oil (Sheet-pan chicken thighs)"])

        items = {i["name"]: i for i in self.store.list_groceries()}
        self.assertNotIn("salmon", items, "an unchosen dinner's sale item stays off")
        self.assertNotIn("rice", items)
        self.assertNotIn("olive oil", items, "already at home")
        self.assertEqual(items["milk"], {"name": "milk", "quantity": "1", "section": "dairy & eggs"})
        self.assertEqual(items["ground beef"]["pickup"], "friday")
        self.assertEqual(items["chicken thighs"]["pickup"], "monday")
        # 'Potato' for the tacos joined the chicken's 'potatoes' line; the
        # earlier pickup wins so they're there for Monday.
        self.assertNotIn("Potato", items)
        self.assertEqual(items["potatoes"]["quantity"], "2 lb + 1")
        self.assertEqual(items["potatoes"]["meal"], "Sheet-pan chicken thighs; Beef tacos")
        self.assertEqual(items["potatoes"]["pickup"], "monday")

        vote = json.loads(self.run_tool(self.nic, "show_dinner_vote")[0])
        self.assertEqual(vote["status"], "chosen")
        self.assertEqual(vote["options"][0]["day"], "monday")
        out, err = self.run_tool(self.nic, "vote_dinners", numbers=[3])
        self.assertTrue(err)
        out, err = self.run_tool(self.nic, "propose_dinners", dinners=DINNERS)
        self.assertTrue(err, "a chosen week isn't replaced")

    def test_same_ingredient_in_two_dinners_adds_up(self):
        dinners = [DINNERS[0], {**DINNERS[1], "ingredients": [
            {"name": "ground beef", "quantity": "1 lb", "section": "meat & seafood"},
            {"name": "Potatoes", "quantity": "1 lb", "section": "produce"}]}, DINNERS[2]]
        self.store.save_grocery("POTATOES", "1 bag", "produce", self.nic["id"])  # added by hand
        self.run_tool(self.nic, "propose_dinners", dinners=dinners)
        self.run_tool(self.nic, "choose_dinners", dinners=[{"number": 2, "day": "saturday"},
                                                           {"number": 1, "day": "tuesday"}])
        potatoes = [i for i in self.store.list_groceries() if i["name"].lower() == "potatoes"]
        self.assertEqual(len(potatoes), 1)
        self.assertEqual(potatoes[0]["quantity"], "1 bag + 2 lb + 1 lb")
        self.assertEqual(potatoes[0]["meal"], "Sheet-pan chicken thighs; Beef tacos")
        self.assertEqual(potatoes[0]["pickup"], "monday")

    def test_bad_proposals_and_votes_are_refused(self):
        out, err = self.run_tool(self.nic, "propose_dinners", dinners=DINNERS[:2])
        self.assertTrue(err)
        self.assertIn("3 to 7", out)
        bad = [*DINNERS[:2], {"name": "Mystery", "ingredients": []}]
        self.assertTrue(self.run_tool(self.nic, "propose_dinners", dinners=bad)[1])
        self.assertTrue(self.run_tool(self.nic, "vote_dinners", numbers=[1])[1], "no vote open")
        self.run_tool(self.nic, "propose_dinners", dinners=DINNERS)
        out, err = self.run_tool(self.nic, "vote_dinners", numbers=[9])
        self.assertTrue(err)
        self.assertIn("9", out)
        self.assertTrue(self.run_tool(self.nic, "choose_dinners",
                                      dinners=[{"number": 1, "day": "monday"},
                                               {"number": 2, "day": "monday"}])[1])
        self.assertEqual(self.store.meal_plan("2026-11-30")["status"], "voting",
                         "a refused choice changes nothing")

    def test_a_new_proposal_replaces_an_open_vote(self):
        self.run_tool(self.nic, "propose_dinners", dinners=DINNERS)
        self.run_tool(self.nic, "vote_dinners", numbers=[1])
        self.run_tool(self.nic, "propose_dinners", dinners=list(reversed(DINNERS)))
        plan = self.store.meal_plan("2026-11-30")
        self.assertEqual(plan["options"][0]["name"], "Salmon and rice")
        self.assertEqual([o["votes"] for o in plan["options"]], [[], [], []])

    def test_weekend_planning_is_for_next_week(self):
        self.run_tool(self.nic, "propose_dinners", today=SATURDAY, dinners=DINNERS)
        self.assertIsNotNone(self.store.meal_plan("2026-12-07"))
        self.assertIsNone(self.store.meal_plan("2026-11-30"))

    def test_morning_vote_text_hook(self):
        self.assertIsNone(meals.morning_vote_text(self.store, self.hudson, WEDNESDAY))
        self.run_tool(self.nic, "propose_dinners", dinners=DINNERS)
        text = meals.morning_vote_text(self.store, self.hudson, WEDNESDAY)
        self.assertIn("1. Sheet-pan chicken thighs", text)
        self.assertIn("Reply with the numbers", text)
        self.run_tool(self.hudson, "vote_dinners", numbers=[2])
        self.assertIsNone(meals.morning_vote_text(self.store, self.hudson, WEDNESDAY),
                          "already voted")

    def test_pantry_tools(self):
        self.assertIn("Added", self.run_tool(self.nic, "add_pantry_item", name="rice")[0])
        self.assertIn("already", self.run_tool(self.nic, "add_pantry_item", name="Rice")[0])
        self.assertEqual([i["name"] for i in json.loads(self.run_tool(self.nic, "list_pantry")[0])],
                         ["rice"])
        self.assertIn("Took", self.run_tool(self.nic, "remove_pantry_item", name="RICE")[0])
        self.assertEqual(self.run_tool(self.nic, "list_pantry")[0], "The pantry list is empty.")

    def test_through_the_agent_kid_votes_and_tools_run_without_approval(self):
        self.run_tool(self.nic, "propose_dinners", dinners=DINNERS)
        model = FakeModel(uses(tool_use("t1", "vote_dinners", {"numbers": [1, 3]})),
                          ends("Got your votes."))
        agent = Agent(self.store, model, kroger=self.kroger, today=WEDNESDAY)
        events = list(agent.send(self.hudson, None, "1 and 3 please"))
        self.assertEqual(events[-1], {"type": "done", "text": "Got your votes."})
        self.assertNotIn("approval", [e["type"] for e in events])
        plan = self.store.meal_plan("2026-11-30")
        self.assertEqual([o["votes"] for o in plan["options"]], [["Hudson"], [], ["Hudson"]])
        self.assertIn("Skill: weekly dinner plan", model.calls[0]["system"])
        self.assertIn("choose_dinners", [t["name"] for t in model.calls[0]["tools"]])


class StoreMigrationTest(unittest.TestCase):
    def test_an_old_grocery_table_gets_the_new_columns(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.db"
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE grocery_items (name TEXT PRIMARY KEY COLLATE NOCASE, "
                       "quantity TEXT NOT NULL, section TEXT NOT NULL, added_by INTEGER, "
                       "position INTEGER NOT NULL)")
            db.execute("INSERT INTO grocery_items VALUES ('milk', '1', 'dairy & eggs', NULL, 1)")
            db.commit()
            db.close()
            store = Store(path)
            self.assertEqual(store.list_groceries(),
                             [{"name": "milk", "quantity": "1", "section": "dairy & eggs"}])
            store.add_meal_ingredient("eggs", "12", "dairy & eggs", "Breakfast tacos", "monday",
                                      None, meals.DAYS)
            self.assertEqual(store.list_groceries()[1]["pickup"], "monday")


if __name__ == "__main__":
    unittest.main()
