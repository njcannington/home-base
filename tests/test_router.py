"""Offline tests for model routing: the rules, the router pick, moving up a
tier when a reply fails the check, and the routing log.

    python3 -m unittest tests.test_router
"""

import unittest
from types import SimpleNamespace as NS

from app import model as model_module
from app import router
from app.agent import Agent
from app.model import ClaudeModel, Reply
from app.router import Router
from tests.test_app import Base, ends, text, tool_use, uses


class RoutedBase(Base):
    def setUp(self):
        super().setUp()
        self.agent = Agent(self.store, self.model, router=Router(self.model))

    def tiers(self):
        return [c["tier"] for c in self.model.calls]

    def log(self):
        return [(r["source"], r["tier"]) for r in reversed(self.store.routes())]


class PickTest(RoutedBase):
    def test_obvious_list_jobs_skip_the_router(self):
        for message in ["add milk", "Please put eggs on the list", "remove the bread",
                        "take eggs off the list", "what's on the grocery list?",
                        "show me the list", "clear the shopping list", "thanks!"]:
            self.assertTrue(router.by_rules(message), message)
        self.model.add(uses(tool_use("t1", "add_grocery_item", {"name": "milk"})), ends("Added milk."))
        self.send(self.nic, None, "add milk")
        self.assertEqual(self.model.route_calls, [])
        self.assertEqual(self.tiers(), ["small", "small"])
        self.assertEqual(self.log(), [("rule", "small")])

    def test_everything_else_asks_the_router(self):
        for message in ["plan dinners for next week", "take the kids to soccer at 5",
                        "add milk\nand also plan the week", "x " * 80]:
            self.assertIsNone(router.by_rules(message), message)
        self.model.route_answer = {"tier": "medium", "reason": "a few dinners to plan"}
        self.model.add(ends("Here are three ideas."))
        self.send(self.nic, None, "plan three dinners for this week")
        self.assertEqual(self.tiers(), ["medium"])
        row = self.store.routes()[0]
        self.assertEqual((row["source"], row["tier"], row["model"], row["reason"]),
                         ("router", "medium", "medium-model", "a few dinners to plan"))
        self.assertEqual(row["message"], "plan three dinners for this week")
        self.assertEqual(row["user_name"], "Nic")

    def test_router_sees_a_little_context_and_the_new_message(self):
        self.model.route_answer = {"tier": "small", "reason": "yes"}
        self.model.add(ends("Want me to add taco stuff?"), ends("Okay."))
        thread_id = self.send(self.nic, None, "tacos tuesday")[0]["id"]
        self.send(self.nic, thread_id, "yes do it")
        sent = self.model.route_calls[1]
        self.assertIn("user: tacos tuesday", sent)
        self.assertIn("assistant: Want me to add taco stuff?", sent)
        self.assertIn("<newest_message>\nyes do it\n</newest_message>", sent)

    def test_router_failure_falls_back_to_medium(self):
        for answer in [RuntimeError("timed out"), {"tier": "huge", "reason": "?"}, {"oops": 1}]:
            self.model.route_answer = answer
            self.model.add(ends("Sure."))
            self.send(self.nic, None, "help me think about the weekend")
            self.assertEqual(self.tiers()[-1], "medium")
            self.assertEqual(self.store.routes()[0]["source"], "fallback")

    def test_routing_off_runs_everything_on_large(self):
        agent = Agent(self.store, self.model)
        self.model.add(ends("Hi."))
        list(agent.send(self.nic, None, "add milk"))
        self.assertEqual(self.tiers(), ["large"])
        self.assertEqual(self.store.routes(), [])


class EscalationTest(RoutedBase):
    def test_refusal_moves_up_without_saving_the_first_reply(self):
        self.model.add(Reply("refusal", [text("I can't")]), ends("Sure, here you go."))
        events = self.send(self.nic, None, "add milk")
        thread_id = events[0]["id"]
        self.assertEqual(self.tiers(), ["small", "medium"])
        self.assertIn({"type": "retry"}, events)
        self.assertEqual(events[-1], {"type": "done", "text": "Sure, here you go."})
        saved = self.store.messages(thread_id)
        self.assertEqual([m["role"] for m in saved], ["user", "assistant"])
        self.assertEqual(saved[1]["content"], [text("Sure, here you go.")])
        # The bigger model sees the same thread the small one did.
        self.assertEqual(self.model.calls[0]["messages"], self.model.calls[1]["messages"])
        self.assertEqual(self.log(), [("rule", "small"), ("escalation", "medium")])
        self.assertEqual(self.store.routes()[0]["reason"], "declined on a safety check")

    def test_claiming_a_change_no_tool_made_moves_up(self):
        self.model.add(
            ends("Added milk."),  # small: says it, didn't do it
            uses(tool_use("t1", "add_grocery_item", {"name": "milk"})),
            ends("Added milk."),  # fine now: a tool ran this turn
        )
        self.send(self.nic, None, "add milk")
        self.assertEqual(self.tiers(), ["small", "medium", "medium"])
        self.assertEqual([i["name"] for i in self.store.list_groceries()], ["milk"])

    def test_bad_tool_call_moves_up_before_anything_runs(self):
        self.model.add(
            uses(tool_use("t1", "add_grocery_item", {"name": "milk", "section": "garage"})),
            uses(tool_use("t2", "add_grocery_item", {"name": "milk", "section": "dairy & eggs"})),
            ends("Added milk."),
        )
        self.send(self.nic, None, "add milk")
        self.assertEqual(self.tiers(), ["small", "medium", "medium"])
        self.assertEqual(self.store.list_groceries(),
                         [{"name": "milk", "quantity": "1", "section": "dairy & eggs"}])
        self.assertEqual(len(self.store.tool_calls(1)), 1, "the bad call was never recorded")

    def test_stops_at_large(self):
        self.model.add(*[Reply("refusal", []) for _ in range(3)])
        events = self.send(self.nic, None, "add milk")
        self.assertEqual(self.tiers(), ["small", "medium", "large"])
        self.assertEqual(events[-1]["text"], "Sorry, I can't help with that one.")

    def test_a_large_pick_never_moves(self):
        self.model.route_answer = {"tier": "large", "reason": "money"}
        self.model.add(Reply("max_tokens", [text("half an ans")]))
        self.send(self.nic, None, "help me compare two mortgage offers")
        self.assertEqual(self.tiers(), ["large"])

    def test_routing_never_skips_an_approval(self):
        self.store.save_grocery("eggs", "12", "dairy & eggs", self.nic["id"])
        self.model.add(uses(tool_use("t1", "clear_groceries", {})))
        events = self.send(self.hudson, None, "clear the list")
        approval = next(e for e in events if e["type"] == "approval")
        self.assertEqual(self.tiers(), ["small"])
        self.assertEqual(len(self.store.list_groceries()), 1, "still waits for a parent")

        self.model.add(ends("The list is clear."))
        list(self.agent.decide(self.molly, approval["call_id"], approve=True))
        self.assertEqual(self.tiers(), ["small", "small"], "resumes on the same model")
        self.assertEqual(self.store.list_groceries(), [])
        self.assertEqual(self.log(), [("rule", "small"), ("resume", "small")])


class CheckTest(unittest.TestCase):
    def test_check(self):
        ok = [
            (ends("Milk is already on the list."), False),
            (ends("I haven't added anything yet. Want me to?"), False),
            (ends("Added milk."), True),
            (uses(tool_use("t1", "list_groceries", {})), False),
        ]
        for reply, acted in ok:
            self.assertIsNone(router.check(reply, acted), reply)
        bad = [
            (Reply("refusal", []), "safety"),
            (Reply("max_tokens", [text("cut")]), "cut off"),
            (ends("  "), "empty"),
            (ends("Done! I've added milk."), "no tool ran"),
            (ends("Sure. Removed the eggs."), "no tool ran"),
            (uses(tool_use("t1", "order_pizza", {})), "doesn't exist"),
            (uses(tool_use("t1", "remove_grocery_item", {})), "bad input"),
        ]
        for reply, why in bad:
            self.assertIn(why, router.check(reply, acted=False), reply)

    def test_bigger(self):
        self.assertEqual(router.bigger("small"), "medium")
        self.assertEqual(router.bigger("medium"), "large")
        self.assertIsNone(router.bigger("large"))


class EscalatedLogTest(RoutedBase):
    def test_escalated_only_shows_the_move_and_the_pick_before_it(self):
        self.model.add(ends("Hi."), Reply("refusal", []), ends("Okay."))
        thread_id = self.send(self.nic, None, "thanks")[0]["id"]
        self.send(self.nic, thread_id, "add milk")
        rows = self.store.routes(escalated_only=True)
        self.assertEqual([(r["source"], r["message"]) for r in reversed(rows)],
                         [("rule", "add milk"), ("escalation", "")])


class ClaudeModelRoutingTest(unittest.TestCase):
    """The real model wrapper's routing calls, with a stand-in client."""

    def client(self, sent, answer='{"tier": "small", "reason": "list add"}'):
        class Stream:
            text_stream = iter([])

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def get_final_message(self):
                return NS(stop_reason="end_turn", content=[])

        def stream(**kwargs):
            sent["stream"] = kwargs
            return Stream()

        def create(**kwargs):
            sent["create"] = kwargs
            return NS(stop_reason="end_turn", content=[NS(type="text", text=answer)])

        def with_options(**options):
            sent["options"] = options
            return NS(messages=NS(create=create))

        return NS(beta=NS(messages=NS(stream=stream)), with_options=with_options)

    def test_each_tier_gets_its_model_and_haiku_skips_server_fallback(self):
        sent = {}
        model = ClaudeModel(self.client(sent))
        list(model.stream("sys", [], [], tier="small"))
        self.assertEqual(sent["stream"]["model"], model_module.TIER_MODELS["small"])
        if model_module.TIER_MODELS["small"] == "claude-haiku-5-5":
            self.assertNotIn("fallbacks", sent["stream"])
        list(model.stream("sys", [], [], tier="medium"))
        self.assertEqual(sent["stream"]["model"], model_module.TIER_MODELS["medium"])
        self.assertEqual(sent["stream"]["fallbacks"], "default")

    def test_route_asks_haiku_for_json_without_thinking(self):
        sent = {}
        answer = ClaudeModel(self.client(sent)).route("pick", "add milk", router.SCHEMA)
        self.assertEqual(answer, {"tier": "small", "reason": "list add"})
        call = sent["create"]
        self.assertEqual(call["model"], model_module.ROUTER_MODEL)
        self.assertEqual(call["thinking"], {"type": "disabled"})
        self.assertEqual(call["output_config"]["format"]["schema"], router.SCHEMA)
        self.assertEqual(sent["options"]["timeout"], model_module.ROUTER_TIMEOUT)

    def test_route_raises_on_a_refusal(self):
        sent = {}
        client = self.client(sent)
        client.with_options = lambda **o: NS(messages=NS(create=lambda **k: NS(
            stop_reason="refusal", content=[])))
        with self.assertRaises(ValueError):
            ClaudeModel(client).route("pick", "x", router.SCHEMA)


if __name__ == "__main__":
    unittest.main()
