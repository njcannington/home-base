"""Offline tests for Publix deals the family finds and tells SidneyBot about,
and how the dinner plan and the grocery list use them.

    python3 -m unittest tests.test_publix_deals
"""

import json
import unittest
from datetime import date

from app import guards, meals, tools
from app.kroger import NotSetUp
from tests.test_go_to_meals import (Base, FAJITAS, NEW_IDEA, SPAGHETTI, WEDNESDAY, ing)

BACON_CARBONARA = {"name": "Bacon carbonara", "tags": ["italian"],
                   "ingredients": [ing("bacon", "1 lb", "meat & seafood"),
                                   ing("spaghetti", "1 lb", "pantry"),
                                   ing("parmesan", "1 cup", "dairy & eggs")]}


class NoKroger:
    location_id = "x"

    def sales(self, terms):
        raise NotSetUp("Kroger isn't set up yet")


class DealLogicTest(unittest.TestCase):
    def test_deal_percent(self):
        self.assertEqual(meals.deal_percent("BOGO"), 50)
        self.assertEqual(meals.deal_percent("buy one get one free"), 50)
        self.assertEqual(meals.deal_percent("25% off"), 25)
        self.assertEqual(meals.deal_percent("$2.99/lb"), 0)

    def test_a_deal_covers_the_ingredient_it_names(self):
        deals = [{"item": "Hormel bacon", "deal": "BOGO", "ends_on": "2026-12-08"},
                 {"item": "spaghetti sauce", "deal": "2 for $5", "ends_on": "2026-12-08"}]
        self.assertEqual(meals.publix_deal_for("bacon", deals)["item"], "Hormel bacon")
        self.assertIsNone(meals.publix_deal_for("spaghetti", deals))
        self.assertIsNone(meals.publix_deal_for("turkey bacon bits", deals))


class PublixDealToolsTest(Base):
    def test_every_deal_tool_is_tagged(self):
        self.assertEqual(guards.access_for("save_publix_deal"), guards.SAFE)
        self.assertEqual(guards.access_for("list_publix_deals"), guards.READ)
        self.assertEqual(guards.access_for("remove_publix_deal"), guards.SAFE)

    def test_save_replace_list_remove_and_expire(self):
        out = self.ok(self.hudson, "save_publix_deal", item="Hormel bacon", deal="BOGO",
                      ends_on="2026-12-08")
        self.assertEqual(out, "Saved the Publix deal: Hormel bacon, BOGO, through 2026-12-08.")
        out = self.ok(self.nic, "save_publix_deal", item="chicken wings", deal="$2.49/lb")
        self.assertIn("through 2026-12-08 (a week", out)
        out = self.ok(self.nic, "save_publix_deal", item="hormel BACON", deal="2 for $9",
                      ends_on="2026-12-05")
        self.assertIn("Updated", out)
        self.assertEqual(json.loads(self.ok(self.nic, "list_publix_deals")), [
            {"item": "Hormel bacon", "deal": "2 for $9", "ends_on": "2026-12-05"},
            {"item": "chicken wings", "deal": "$2.49/lb", "ends_on": "2026-12-08"}])

        later = date(2026, 12, 6)
        self.assertEqual([d["item"] for d in json.loads(
            self.ok(self.nic, "list_publix_deals", today=later))], ["chicken wings"],
            "an ended deal drops off")
        self.assertIn("Took", self.ok(self.nic, "remove_publix_deal", item="Chicken Wings"))
        self.assertEqual(self.ok(self.nic, "list_publix_deals", today=later),
                         "No Publix deals saved right now.")

    def test_bad_deals_are_refused(self):
        for args in ({"item": " ", "deal": "BOGO"},
                     {"item": "bacon", "deal": "BOGO", "ends_on": "next tuesday"},
                     {"item": "bacon", "deal": "BOGO", "ends_on": "2026-12-01"},
                     {"item": "bacon", "deal": "BOGO", "ends_on": "2027-06-01"}):
            out, err = self.run_tool(self.nic, "save_publix_deal", **args)
            self.assertTrue(err, args)
        self.assertEqual(self.store.deals("publix", "2026-12-02"), [])


class PublixInThePlanTest(Base):
    def test_go_to_meals_on_sale_at_either_store(self):
        self.save(BACON_CARBONARA, SPAGHETTI, FAJITAS)
        self.ok(self.nic, "save_publix_deal", item="Hormel bacon", deal="BOGO")
        found = json.loads(self.ok(self.nic, "go_to_meals_on_sale"))["go_to_meals"]
        self.assertEqual(found[0]["name"], "Bacon carbonara", "BOGO counts as 50% off")
        self.assertEqual(found[0]["on_sale"], [
            {"ingredient": "bacon", "store": "Publix", "sale_item": "Hormel bacon",
             "deal": "BOGO", "ends_on": "2026-12-08", "percent_off": 50}])
        self.assertEqual(found[1]["on_sale"][0]["store"], "Kroger")

    def test_publix_deals_still_count_without_kroger(self):
        self.kroger = NoKroger()
        self.save(BACON_CARBONARA)
        self.ok(self.nic, "save_publix_deal", item="bacon", deal="BOGO")
        result = json.loads(self.ok(self.nic, "go_to_meals_on_sale"))
        self.assertIn("Kroger isn't set up yet", result["kroger"])
        self.assertEqual(result["go_to_meals"][0]["on_sale"][0]["store"], "Publix")

    def test_a_chosen_dinner_puts_publix_deal_items_on_the_publix_list(self):
        self.save(BACON_CARBONARA)
        self.ok(self.nic, "save_publix_deal", item="Hormel bacon", deal="BOGO")
        self.ok(self.nic, "save_publix_deal", item="smoked sausage", deal="2 for $6")
        self.store.save_grocery("bacon", "1", "meat & seafood", self.nic["id"])  # on Kroger list
        self.ok(self.nic, "propose_dinners", dinners=[
            {"go_to_meal": "Bacon carbonara", "sale_items": ["Hormel bacon (Publix)"]},
            NEW_IDEA, {**NEW_IDEA, "name": "Other"}])
        result = json.loads(self.ok(self.nic, "choose_dinners",
                                    dinners=[{"number": 1}, {"number": 2, "day": "friday"}]))
        self.assertEqual(result["publix_list"], ["bacon (Hormel bacon, BOGO)",
                                                 "smoked sausage (smoked sausage, 2 for $6)"])
        items = {i["name"]: i for i in self.store.list_groceries()}
        self.assertEqual(items["smoked sausage"]["store"], "publix")
        self.assertNotIn("pickup", items["smoked sausage"], "Publix items have no Kroger pickup")
        self.assertEqual(items["potatoes"]["pickup"], "friday")
        self.assertNotIn("store", items["potatoes"])
        self.assertNotIn("store", items["bacon"], "already on the Kroger list, so it stays there")
        self.assertEqual(items["bacon"]["quantity"], "1 + 1 lb")

    def test_adding_to_a_store_list_by_hand(self):
        self.assertIn("Publix", self.ok(self.nic, "add_grocery_item", name="bacon",
                                        section="meat & seafood", store="publix"))
        self.ok(self.nic, "add_grocery_item", name="paper towels", section="household",
                store="costco")
        self.ok(self.nic, "add_grocery_item", name="milk", section="dairy & eggs")
        self.ok(self.nic, "add_grocery_item", name="bacon", quantity="2")   # store stays
        listed = json.loads(self.ok(self.nic, "list_groceries"))
        self.assertEqual([(i["name"], i.get("store")) for i in listed],
                         [("bacon", "publix"), ("paper towels", "costco"), ("milk", None)])
        self.assertEqual(listed[0]["quantity"], "2")
        out, err = self.run_tool(self.nic, "add_grocery_item", name="x", store="walmart")
        self.assertTrue(err)


if __name__ == "__main__":
    unittest.main()
