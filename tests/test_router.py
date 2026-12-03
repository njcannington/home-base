"""Offline tests for model routing: the model list (models.toml), the rules,
the router pick, moving up a model when a reply fails the check, the
routing log, and the calls to Anthropic and OpenRouter (with stand-in
clients, so no keys or network are needed).

    python3 -m unittest tests.test_router
"""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from app import config, router
from app import model as model_module
from app.agent import Agent
from app.model import Models, Reply
from app.router import Router
from tests.test_app import TEST_MODELS, Base, ends, fake_catalog, text, tool_use, uses


class RoutedBase(Base):
    def setUp(self):
        super().setUp()
        self.agent = Agent(self.store, self.model, router=Router(self.model))

    def picked(self):
        return [c["model"] for c in self.model.calls]

    def log(self):
        return [(r["source"], r["name"]) for r in reversed(self.store.routes())]


class PickTest(RoutedBase):
    def test_obvious_list_jobs_skip_the_router(self):
        for message in ["add milk", "Please put eggs on the list", "remove the bread",
                        "take eggs off the list", "what's on the grocery list?",
                        "show me the list", "clear the shopping list", "thanks!"]:
            self.assertTrue(router.by_rules(message), message)
        self.model.add(uses(tool_use("t1", "add_grocery_item", {"name": "milk"})), ends("Added milk."))
        self.send(self.nic, None, "add milk")
        self.assertEqual(self.model.route_calls, [])
        self.assertEqual(self.picked(), ["small", "small"])
        self.assertEqual(self.log(), [("rule", "small")])

    def test_everything_else_asks_the_router(self):
        for message in ["plan dinners for next week", "take the kids to soccer at 5",
                        "add milk\nand also plan the week", "x " * 80]:
            self.assertIsNone(router.by_rules(message), message)
        self.model.route_answer = {"model": "medium", "reason": "a few dinners to plan"}
        self.model.add(ends("Here are three ideas."))
        self.send(self.nic, None, "plan three dinners for this week")
        self.assertEqual(self.picked(), ["medium"])
        row = self.store.routes()[0]
        self.assertEqual((row["source"], row["name"], row["model"], row["reason"]),
                         ("router", "medium", "medium-model", "a few dinners to plan"))
        self.assertEqual(row["message"], "plan three dinners for this week")
        self.assertEqual(row["user_name"], "Nic")

    def test_router_sees_a_little_context_and_the_new_message(self):
        self.model.route_answer = {"model": "small", "reason": "yes"}
        self.model.add(ends("Want me to add taco stuff?"), ends("Okay."))
        thread_id = self.send(self.nic, None, "tacos tuesday")[0]["id"]
        self.send(self.nic, thread_id, "yes do it")
        sent = self.model.route_calls[1]
        self.assertIn("user: tacos tuesday", sent)
        self.assertIn("assistant: Want me to add taco stuff?", sent)
        self.assertIn("<newest_message>\nyes do it\n</newest_message>", sent)

    def test_router_failure_uses_the_fallback_model(self):
        for answer in [RuntimeError("timed out"), {"model": "huge", "reason": "?"}, {"oops": 1}]:
            self.model.route_answer = answer
            self.model.add(ends("Sure."))
            self.send(self.nic, None, "help me think about the weekend")
            self.assertEqual(self.picked()[-1], "medium")
            self.assertEqual(self.store.routes()[0]["source"], "fallback")

    def test_routing_off_runs_everything_on_the_default(self):
        agent = Agent(self.store, self.model)
        self.model.add(ends("Hi."))
        list(agent.send(self.nic, None, "add milk"))
        self.assertEqual(self.picked(), ["large"])
        self.assertEqual(self.store.routes(), [])


class EscalationTest(RoutedBase):
    def test_refusal_moves_up_without_saving_the_first_reply(self):
        self.model.add(Reply("refusal", [text("I can't")]), ends("Sure, here you go."))
        events = self.send(self.nic, None, "add milk")
        thread_id = events[0]["id"]
        self.assertEqual(self.picked(), ["small", "medium"])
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
        self.assertEqual(self.picked(), ["small", "medium", "medium"])
        self.assertEqual([i["name"] for i in self.store.list_groceries()], ["milk"])

    def test_bad_tool_call_moves_up_before_anything_runs(self):
        self.model.add(
            uses(tool_use("t1", "add_grocery_item", {"name": "milk", "section": "garage"})),
            uses(tool_use("t2", "add_grocery_item", {"name": "milk", "section": "dairy & eggs"})),
            ends("Added milk."),
        )
        self.send(self.nic, None, "add milk")
        self.assertEqual(self.picked(), ["small", "medium", "medium"])
        self.assertEqual(self.store.list_groceries(),
                         [{"name": "milk", "quantity": "1", "section": "dairy & eggs"}])
        self.assertEqual(len(self.store.tool_calls(1)), 1, "the bad call was never recorded")

    def test_stops_at_the_last_model(self):
        self.model.add(*[Reply("refusal", []) for _ in range(3)])
        events = self.send(self.nic, None, "add milk")
        self.assertEqual(self.picked(), ["small", "medium", "large"])
        self.assertEqual(events[-1]["text"], "Sorry, I can't help with that one.")

    def test_a_pick_of_the_last_model_never_moves(self):
        self.model.route_answer = {"model": "large", "reason": "money"}
        self.model.add(Reply("max_tokens", [text("half an ans")]))
        self.send(self.nic, None, "help me compare two mortgage offers")
        self.assertEqual(self.picked(), ["large"])

    def test_routing_never_skips_an_approval(self):
        self.store.save_grocery("eggs", "12", "dairy & eggs", self.nic["id"])
        self.model.add(uses(tool_use("t1", "clear_groceries", {})))
        events = self.send(self.hudson, None, "clear the list")
        approval = next(e for e in events if e["type"] == "approval")
        self.assertEqual(self.picked(), ["small"])
        self.assertEqual(len(self.store.list_groceries()), 1, "still waits for a parent")

        self.model.add(ends("The list is clear."))
        list(self.agent.decide(self.molly, approval["call_id"], approve=True))
        self.assertEqual(self.picked(), ["small", "small"], "resumes on the same model")
        self.assertEqual(self.store.list_groceries(), [])
        self.assertEqual(self.log(), [("rule", "small"), ("resume", "small")])


    def test_a_failed_call_moves_up(self):
        self.model.add(RuntimeError("provider is down"), ends("Here you go."))
        events = self.send(self.nic, None, "add milk")
        self.assertEqual(self.picked(), ["small", "medium"])
        self.assertEqual(events[-1]["text"], "Here you go.")
        self.assertIn("call failed: provider is down", self.store.routes()[0]["reason"])

    def test_a_failed_call_on_the_last_model_is_reported(self):
        self.model.route_answer = {"model": "large", "reason": "big"}
        self.model.add(RuntimeError("provider is down"))
        with self.assertRaises(RuntimeError):
            self.send(self.nic, None, "plan the whole month")

    def test_router_only_offers_and_moves_through_usable_models(self):
        # No key for the "other" provider: its model is left out everywhere.
        data = {**TEST_MODELS,
                "providers": {**TEST_MODELS["providers"], "other": {"key": "OTHER_KEY"}},
                "models": [{"name": "cheap", "provider": "other", "id": "c"}, *TEST_MODELS["models"]]}
        self.model.catalog = fake_catalog(data)
        self.agent = Agent(self.store, self.model, router=Router(self.model))
        self.assertEqual(self.model.catalog.names(), ["small", "medium", "large"])
        self.assertEqual(self.model.catalog.skipped, ["cheap"])
        self.model.route_answer = {"model": "cheap", "reason": "?"}
        self.model.add(ends("Sure."))
        self.send(self.nic, None, "what's a good word for happy")
        self.assertEqual(self.picked(), ["medium"])
        self.assertEqual(self.store.routes()[0]["source"], "fallback")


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



class EscalatedLogTest(RoutedBase):
    def test_escalated_only_shows_the_move_and_the_pick_before_it(self):
        self.model.add(ends("Hi."), Reply("refusal", []), ends("Okay."))
        thread_id = self.send(self.nic, None, "thanks")[0]["id"]
        self.send(self.nic, thread_id, "add milk")
        rows = self.store.routes(escalated_only=True)
        self.assertEqual([(r["source"], r["message"]) for r in reversed(rows)],
                         [("rule", "add milk"), ("escalation", "")])


class ConfigTest(unittest.TestCase):
    def test_the_real_models_toml_loads(self):
        everything = {"ANTHROPIC_API_KEY": "a", "OPENROUTER_API_KEY": "o"}
        catalog = config.load(env=everything)
        self.assertEqual(catalog.names()[0], "deepseek-flash", "cheapest first")
        self.assertEqual((catalog.router, catalog.rules, catalog.fallback, catalog.default),
                         ("haiku", "haiku", "sonnet", "opus"))
        self.assertEqual(catalog.next_after("haiku"), "sonnet")
        self.assertIsNone(catalog.next_after("opus"))
        deepseek = catalog.get("deepseek-flash")
        self.assertEqual(deepseek.options["openrouter_provider"]["allow_fallbacks"], False)

    def test_a_missing_key_takes_its_models_out(self):
        only_openrouter = config.load(env={"OPENROUTER_API_KEY": "o"})
        self.assertEqual(only_openrouter.names(), ["deepseek-flash"])
        self.assertIsNone(only_openrouter.router, "no Haiku, so no router call")
        self.assertEqual(only_openrouter.fallback, "deepseek-flash")
        only_anthropic = config.load(env={"ANTHROPIC_API_KEY": "a", "OPENROUTER_API_KEY": " "})
        self.assertNotIn("deepseek-flash", only_anthropic.names())
        with self.assertRaises(config.ConfigError):
            config.load(env={})

    def test_no_router_key_skips_the_router(self):
        data = {**TEST_MODELS, "router": "nobody"}
        model = NS(catalog=fake_catalog(data), route=lambda *a: self.fail("router was called"))
        pick = Router(model).pick([], "plan the weekend")
        self.assertEqual((pick.model, pick.source), ("medium", "fallback"))

    def test_load_env_reads_dotenv_without_overriding(self):
        import os

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text("# keys\nHB_TEST_A=from-file\nHB_TEST_B='quoted'\nHB_TEST_EMPTY=\n")
            os.environ["HB_TEST_A"] = "already set"
            try:
                config.load_env(path)
                self.assertEqual(os.environ["HB_TEST_A"], "already set")
                self.assertEqual(os.environ["HB_TEST_B"], "quoted")
                self.assertNotIn("HB_TEST_EMPTY", os.environ)
            finally:
                for key in ("HB_TEST_A", "HB_TEST_B"):
                    os.environ.pop(key, None)


def mixed_catalog():
    """One OpenRouter model and two Anthropic ones, with stand-in keys."""
    data = {
        "router": "haiku", "rules": "haiku", "fallback": "sonnet", "default": "sonnet",
        "providers": {"anthropic": {"key": "A"},
                      "openrouter": {"key": "O", "base_url": "https://openrouter.ai/api/v1"}},
        "models": [
            {"name": "flash", "provider": "openrouter", "id": "deepseek/deepseek-v4-flash",
             "openrouter_provider": {"only": ["deepinfra"], "allow_fallbacks": False}},
            {"name": "haiku", "provider": "anthropic", "id": "claude-haiku-5-5"},
            {"name": "sonnet", "provider": "anthropic", "id": "claude-sonnet-5-5"},
        ],
    }
    return config.from_dict(data, {"A": "a", "O": "o"})


class AnthropicCallsTest(unittest.TestCase):
    """The Anthropic calls, with a stand-in client."""

    def client(self, sent, answer='{"model": "haiku", "reason": "list add"}', stop="end_turn"):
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
            return NS(stop_reason=stop, content=[NS(type="text", text=answer)])

        def with_options(**options):
            sent["options"] = options
            return NS(messages=NS(create=create))

        return NS(beta=NS(messages=NS(stream=stream)), with_options=with_options)

    def models(self, client):
        return Models(mixed_catalog(), clients={"anthropic": client})

    def test_each_model_gets_its_id_and_haiku_skips_server_fallback(self):
        sent = {}
        models = self.models(self.client(sent))
        list(models.stream("sys", [], [], model="haiku"))
        self.assertEqual(sent["stream"]["model"], "claude-haiku-5-5")
        self.assertNotIn("fallbacks", sent["stream"])
        list(models.stream("sys", [], [], model="sonnet"))
        self.assertEqual(sent["stream"]["model"], "claude-sonnet-5-5")
        self.assertEqual(sent["stream"]["fallbacks"], "default")

    def test_route_asks_haiku_for_json_without_thinking(self):
        sent = {}
        schema = router.schema(["haiku", "sonnet"])
        answer = self.models(self.client(sent)).route("pick", "add milk", schema)
        self.assertEqual(answer, {"model": "haiku", "reason": "list add"})
        call = sent["create"]
        self.assertEqual(call["model"], "claude-haiku-5-5")
        self.assertEqual(call["thinking"], {"type": "disabled"})
        self.assertEqual(call["output_config"]["format"]["schema"], schema)
        self.assertEqual(sent["options"]["timeout"], model_module.ROUTER_TIMEOUT)

    def test_route_raises_on_a_refusal(self):
        with self.assertRaises(ValueError):
            self.models(self.client({}, stop="refusal")).route("pick", "x", router.schema(["haiku"]))

    def test_router_prompt_lists_the_models_cheapest_first(self):
        listed = router.prompt(mixed_catalog())
        self.assertLess(listed.index("- flash:"), listed.index("- haiku:"))
        self.assertLess(listed.index("- haiku:"), listed.index("- sonnet:"))
        self.assertNotIn("{models}", listed)


class OpenRouterTest(unittest.TestCase):
    """The OpenRouter calls and the translation to and from its format."""

    def client(self, sent, message, finish="stop"):
        def create(**kwargs):
            sent.update(kwargs)
            return NS(choices=[NS(message=message, finish_reason=finish)])

        completions = NS(create=create)
        return NS(chat=NS(completions=completions),
                  with_options=lambda **o: NS(chat=NS(completions=completions)))

    def call(self, function, arguments, id="call_1"):
        return NS(id=id, function=NS(name=function, arguments=arguments))

    def test_tool_call_comes_back_in_anthropics_format(self):
        sent = {}
        message = NS(content=None, tool_calls=[self.call("add_grocery_item", '{"name": "milk"}')])
        models = Models(mixed_catalog(), clients={"openrouter": self.client(sent, message, "tool_calls")})
        tools = [{"name": "add_grocery_item", "description": "Add", "input_schema": {"type": "object"}}]
        out = list(models.stream("sys", [{"role": "user", "content": "add milk"}], tools, model="flash"))
        self.assertEqual(out, [("reply", Reply("tool_use", [
            {"type": "tool_use", "id": "call_1", "name": "add_grocery_item", "input": {"name": "milk"}}]))])
        self.assertEqual(sent["model"], "deepseek/deepseek-v4-flash")
        self.assertEqual(sent["extra_body"], {"provider": {"only": ["deepinfra"], "allow_fallbacks": False}})
        self.assertEqual(sent["tools"][0]["function"]["parameters"], {"type": "object"})
        self.assertEqual(sent["messages"][0], {"role": "system", "content": "sys"})

    def test_text_reply_and_odd_ids_and_bad_json(self):
        message = NS(content="Hi there.", tool_calls=[self.call("list_groceries", "{nope", id="bad id!")])
        reply = model_module.from_openai_choice(NS(message=message, finish_reason="tool_calls"))
        self.assertEqual(reply.content[0], text("Hi there."))
        use = reply.content[1]
        self.assertRegex(use["id"], r"^toolu_[0-9a-f]+$")
        self.assertEqual(use["input"], {"_unreadable_input": "{nope"})
        self.assertIn("bad input", router.check(reply, acted=False))
        cut = model_module.from_openai_choice(NS(message=NS(content="half", tool_calls=None),
                                                 finish_reason="length"))
        self.assertEqual(cut.stop_reason, "max_tokens")

    def test_saved_history_translates_to_openai_messages(self):
        history = [
            {"role": "user", "content": [text("add milk")]},
            {"role": "assistant", "content": [
                {"type": "thinking", "thinking": "hmm", "signature": "x"},
                text("Adding."),
                tool_use("toolu_1", "add_grocery_item", {"name": "milk"})]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "toolu_1", "content": "no such section",
                 "is_error": True},
                text("thanks")]},
        ]
        out = model_module.to_openai_messages("sys", history)
        self.assertEqual(out, [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "add milk"},
            {"role": "assistant", "content": "Adding.", "tool_calls": [
                {"id": "toolu_1", "type": "function",
                 "function": {"name": "add_grocery_item", "arguments": json.dumps({"name": "milk"})}}]},
            {"role": "tool", "tool_call_id": "toolu_1", "content": "Error: no such section"},
            {"role": "user", "content": "thanks"},
        ])

    def test_route_on_openrouter_uses_a_json_schema(self):
        catalog = mixed_catalog()
        catalog.router = "flash"
        sent = {}
        message = NS(content='{"model": "sonnet", "reason": "plan"}', tool_calls=None)
        models = Models(catalog, clients={"openrouter": self.client(sent, message)})
        schema = router.schema(catalog.names())
        self.assertEqual(models.route("pick", "plan dinners", schema), {"model": "sonnet", "reason": "plan"})
        self.assertEqual(sent["response_format"]["json_schema"]["schema"], schema)


if __name__ == "__main__":
    unittest.main()
