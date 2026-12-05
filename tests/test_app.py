"""Offline tests for the Home Base web app. A stand-in model replays canned
replies, so no API key or network is needed.

    python3 -m unittest tests.test_app
"""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from app import agent, config, guards, tools
from app.agent import Agent, NotAllowed
from app.model import Reply
from app.server import create_app
from app.store import Store


def text(t):
    return {"type": "text", "text": t}


def tool_use(id, name, args):
    return {"type": "tool_use", "id": id, "name": name, "input": args}


# Three stand-in models, cheapest first, as models.toml would list them.
TEST_MODELS = {
    "router": "small", "rules": "small", "fallback": "medium", "default": "large",
    "providers": {"anthropic": {"key": "TEST_KEY"}},
    "models": [{"name": n, "provider": "anthropic", "id": f"{n}-model", "use_for": f"{n} jobs"}
               for n in ("small", "medium", "large")],
}


def fake_catalog(data=TEST_MODELS, env=None):
    return config.from_dict(data, {"TEST_KEY": "not-a-real-key"} if env is None else env)


class FakeModel:
    """Replays canned replies and records what it was sent. `route_answer`
    is what the router model says (or an exception it raises)."""

    def __init__(self, *replies, catalog=None):
        self.replies = list(replies)
        self.calls = []
        self.route_answer = {"model": "large", "reason": "test"}
        self.route_calls = []
        self.catalog = catalog or fake_catalog()

    def add(self, *replies):
        self.replies.extend(replies)

    @property
    def default_name(self):
        return self.catalog.default

    def model_id(self, name):
        return self.catalog.get(name).id

    def route(self, system, text, schema):
        self.route_calls.append(text)
        if isinstance(self.route_answer, Exception):
            raise self.route_answer
        return self.route_answer

    def stream(self, system, messages, tools, model):
        self.calls.append({"system": system, "messages": copy.deepcopy(messages), "tools": tools,
                           "model": model})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        for block in reply.content:
            if block["type"] == "text":
                yield "text", block["text"]
        yield "reply", reply


def ends(t):
    return Reply("end_turn", [text(t)])


def uses(*blocks):
    return Reply("tool_use", list(blocks))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "test.db")
        self.store.set_user("Nic", "correct horse", "parent")
        self.store.set_user("Molly", "battery staple", "parent")
        self.store.set_user("Hudson", "kid password")
        users = {u["name"]: u for u in self.store.list_users()}
        self.nic, self.molly, self.hudson = users["Nic"], users["Molly"], users["Hudson"]
        self.model = FakeModel()
        self.agent = Agent(self.store, self.model)

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, user, thread_id, message):
        return list(self.agent.send(user, thread_id, message))


class AgentTest(Base):
    def test_system_prompt_includes_prompt_and_every_skill(self):
        system = agent.build_system_prompt()
        self.assertIn("You are SidneyBot", system)
        for skill in (Path(agent.__file__).parent / "skills").glob("*.md"):
            self.assertIn(skill.read_text().strip(), system)

    def test_adding_groceries_runs_without_approval_and_is_saved(self):
        self.model.add(
            uses(tool_use("t1", "add_grocery_item", {"name": "milk", "section": "dairy & eggs"}),
                 tool_use("t2", "add_grocery_item", {"name": "bread", "quantity": "2", "section": "bakery"})),
            ends("Added milk and 2 loaves of bread."),
        )
        events = self.send(self.nic, None, "milk and two loaves of bread")

        self.assertEqual(events[0]["type"], "thread")
        self.assertEqual(events[-1], {"type": "done", "text": "Added milk and 2 loaves of bread."})
        self.assertEqual([i["name"] for i in self.store.list_groceries()], ["milk", "bread"])
        # Both results go back in one message, in order.
        results = self.model.calls[1]["messages"][2]["content"]
        self.assertEqual([r["tool_use_id"] for r in results], ["t1", "t2"])

    def test_conversation_is_saved_and_continues(self):
        self.model.add(ends("Hi Nic."), ends("Still here."))
        thread_id = self.send(self.nic, None, "hello")[0]["id"]
        self.send(self.nic, thread_id, "you there?")

        sent = self.model.calls[1]["messages"]
        self.assertEqual([m["role"] for m in sent], ["user", "assistant", "user"])
        self.assertEqual(sent[2]["content"], [text("you there?")])
        self.assertEqual(self.store.list_threads(self.nic["id"])[0]["title"], "hello")

    def test_needs_approval_pauses_then_runs_exactly_the_saved_call(self):
        self.store.save_grocery("eggs", "12", "dairy & eggs", self.nic["id"])
        self.model.add(uses(text("Clearing it."), tool_use("t1", "clear_groceries", {})))
        events = self.send(self.nic, None, "clear the list")
        thread_id = events[0]["id"]

        approval = next(e for e in events if e["type"] == "approval")
        self.assertEqual(events[-1], {"type": "waiting"})
        self.assertEqual(len(self.store.list_groceries()), 1, "nothing runs before the yes")
        self.assertEqual(len(self.model.calls), 1, "the turn stopped")

        # Later, a separate request: a fresh Agent, as a new server process would have.
        self.model.add(ends("The list is empty now."))
        later = Agent(self.store, self.model)
        events = list(later.decide(self.nic, approval["call_id"], approve=True))

        self.assertEqual(self.store.list_groceries(), [])
        self.assertEqual(events[-1]["text"], "The list is empty now.")
        result = self.model.calls[1]["messages"][-1]["content"][0]
        self.assertEqual(result["tool_use_id"], "t1")
        self.assertEqual(result["content"], "Cleared the grocery list.")
        self.assertEqual(self.store.get_tool_call(approval["call_id"])["status"], "approved")
        # Can't be approved twice.
        with self.assertRaises(NotAllowed):
            list(later.decide(self.nic, approval["call_id"], approve=True))
        self.assertEqual(thread_id, self.store.get_tool_call(approval["call_id"])["thread_id"])

    def test_declining_tells_the_model_and_changes_nothing(self):
        self.store.save_grocery("eggs", "12", "dairy & eggs", self.nic["id"])
        self.model.add(uses(tool_use("t1", "clear_groceries", {})), ends("Okay, left it alone."))
        events = self.send(self.nic, None, "clear the list")
        call_id = next(e for e in events if e["type"] == "approval")["call_id"]

        list(self.agent.decide(self.nic, call_id, approve=False))

        self.assertEqual(len(self.store.list_groceries()), 1)
        result = self.model.calls[1]["messages"][-1]["content"][0]
        self.assertIn("declined", result["content"])

    def test_safe_calls_in_the_same_step_run_while_one_waits(self):
        self.model.add(
            uses(tool_use("t1", "add_grocery_item", {"name": "milk"}),
                 tool_use("t2", "clear_groceries", {})),
            ends("Done."),
        )
        events = self.send(self.nic, None, "add milk then clear everything")
        self.assertEqual(self.store.list_groceries()[0]["name"], "milk")
        call_id = next(e for e in events if e["type"] == "approval")["call_id"]

        list(self.agent.decide(self.nic, call_id, approve=True))
        results = self.model.calls[1]["messages"][-1]["content"]
        self.assertEqual([r["tool_use_id"] for r in results], ["t1", "t2"])

    def test_new_message_while_waiting_declines_and_keeps_history_valid(self):
        self.model.add(uses(tool_use("t1", "clear_groceries", {})))
        thread_id = self.send(self.nic, None, "clear the list")[0]["id"]

        self.model.add(ends("Sure, milk it is."))
        self.send(self.nic, thread_id, "actually never mind, add milk")

        last = self.model.calls[1]["messages"][-1]
        self.assertEqual(last["role"], "user")
        self.assertEqual(last["content"][0]["type"], "tool_result")
        self.assertIn("moved on", last["content"][0]["content"])
        self.assertEqual(last["content"][1], text("actually never mind, add milk"))
        self.assertEqual(self.store.tool_calls(thread_id, status="pending"), [])

    def test_only_the_threads_owner_can_use_it_or_approve(self):
        self.model.add(uses(tool_use("t1", "clear_groceries", {})))
        events = self.send(self.nic, None, "clear the list")
        thread_id, call_id = events[0]["id"], events[1]["call_id"]

        with self.assertRaises(NotAllowed):
            self.send(self.molly, thread_id, "hi")
        with self.assertRaises(NotAllowed):
            list(self.agent.decide(self.molly, call_id, approve=True))
        self.assertEqual(self.store.list_threads(self.molly["id"]), [])

    def test_parents_approve_kids_requests(self):
        self.store.save_grocery("eggs", "12", "dairy & eggs", self.nic["id"])
        self.model.add(uses(tool_use("t1", "clear_groceries", {})))
        events = self.send(self.hudson, None, "clear the list")
        approval = next(e for e in events if e["type"] == "approval")
        self.assertFalse(approval["can_decide"])

        with self.assertRaises(NotAllowed):  # kids can't approve, even their own
            list(self.agent.decide(self.hudson, approval["call_id"], approve=True))
        self.assertEqual([c["asked_by"] for c in self.store.kids_waiting()], ["Hudson"])

        self.model.add(ends("Your mom said yes, the list is clear."))
        events = list(self.agent.decide(self.molly, approval["call_id"], approve=True))
        self.assertEqual(self.store.list_groceries(), [])
        self.assertEqual(events[-1]["type"], "done")
        self.assertEqual(self.store.get_tool_call(approval["call_id"])["decided_by"], self.molly["id"])
        self.assertEqual(self.store.kids_waiting(), [])
        # The resumed turn lands in Hudson's own conversation.
        thread_id = self.store.get_tool_call(approval["call_id"])["thread_id"]
        self.assertEqual(self.store.messages(thread_id)[-1]["role"], "assistant")

    def test_a_parent_approves_their_own(self):
        self.model.add(uses(tool_use("t1", "clear_groceries", {})))
        events = self.send(self.nic, None, "clear the list")
        self.assertTrue(next(e for e in events if e["type"] == "approval")["can_decide"])
        self.assertEqual(self.store.kids_waiting(), [])

    def test_offer_choices_shows_a_form_without_asking(self):
        form = {"question": "Which dinners?", "multiple": True,
                "options": [{"label": "Tacos", "detail": "a favorite"}, {"label": "Chili"}]}
        self.model.add(uses(tool_use("t1", "offer_choices", form)), ends("Pick the ones you want."))
        events = self.send(self.nic, None, "what's for dinner?")

        shown = [e for e in events if e["type"] == "tool"]
        self.assertEqual(shown[0]["name"], "offer_choices")
        self.assertEqual(shown[0]["status"], "done")
        self.assertEqual(shown[0]["input"], form)  # the page builds the form from this
        self.assertEqual(guards.access_for("offer_choices"), guards.READ)

    def test_offer_choices_refuses_a_bad_form(self):
        ctx = tools.Context(self.store, self.nic)
        for bad in ({"question": "Pick", "multiple": True, "options": [{"label": "only one"}]},
                    {"question": "Pick", "multiple": True, "options": [{"label": ""}, {"label": "b"}]},
                    {"question": "", "multiple": False, "options": [{"label": "a"}, {"label": "b"}]}):
            output, is_error = tools.run("offer_choices", bad, ctx)
            self.assertTrue(is_error, bad)

    def test_bad_tool_input_is_refused_before_running(self):
        output, is_error = tools.run("add_grocery_item", {"name": "milk", "section": "garage"},
                                     tools.Context(self.store, self.nic))
        self.assertTrue(is_error)
        self.assertIn("section", output)
        self.assertEqual(self.store.list_groceries(), [])
        self.assertTrue(tools.run("remove_grocery_item", {}, tools.Context(self.store, self.nic))[1])
        self.assertTrue(tools.run("nope", {}, tools.Context(self.store, self.nic))[1])

    def test_a_model_that_never_stops_is_cut_off(self):
        self.model.add(*[uses(tool_use(f"t{i}", "list_groceries", {})) for i in range(guards.MAX_STEPS)])
        events = self.send(self.nic, None, "loop")
        self.assertIn("stuck", events[-1]["text"])
        self.assertEqual(len(self.model.calls), guards.MAX_STEPS)

    def test_cut_off_tool_call_is_answered_not_run(self):
        self.model.add(Reply("max_tokens", [tool_use("t1", "add_grocery_item", {"name": "mi"})]),
                       ends("ok"))
        thread_id = self.send(self.nic, None, "add milk")[0]["id"]
        self.assertEqual(self.store.list_groceries(), [])
        self.send(self.nic, thread_id, "try again")
        sent = self.model.calls[1]["messages"]
        self.assertEqual(sent[2]["content"][0]["tool_use_id"], "t1")


class GuardsTest(unittest.TestCase):
    def test_every_tool_is_tagged(self):
        self.assertEqual(set(tools.TOOLS), set(guards.ACCESS))
        self.assertTrue(set(guards.ACCESS.values()) <= {guards.READ, guards.SAFE, guards.NEEDS_APPROVAL})

    def test_unknown_tools_need_approval(self):
        self.assertEqual(guards.access_for("send_money"), guards.NEEDS_APPROVAL)

    def test_screen_message(self):
        self.assertEqual(guards.screen_message("  hi "), "hi")
        with self.assertRaises(guards.Rejected):
            guards.screen_message("   ")
        with self.assertRaises(guards.Rejected):
            guards.screen_message("x" * (guards.MAX_MESSAGE_CHARS + 1))


class StoreTest(Base):
    def test_passwords_and_sessions(self):
        self.assertIsNone(self.store.check_login("Nic", "wrong"))
        self.assertIsNone(self.store.check_login("Nobody", "correct horse"))
        user = self.store.check_login("nic", "correct horse")  # names ignore case
        self.assertEqual(user["name"], "Nic")
        token = self.store.start_session(user["id"])
        self.assertEqual(self.store.user_for_session(token)["id"], user["id"])
        self.store.end_session(token)
        self.assertIsNone(self.store.user_for_session(token))

    def test_passwords_are_not_stored_plain(self):
        with self.store._db() as db:
            stored = db.execute("SELECT password_hash FROM users").fetchone()[0]
        self.assertNotIn("correct horse", stored)

    def test_adding_twice_updates(self):
        self.store.save_grocery("Eggs", "12", "dairy & eggs", self.nic["id"])
        self.assertTrue(self.store.save_grocery("eggs", "18", "dairy & eggs", self.nic["id"]))
        self.assertEqual(self.store.list_groceries(),
                         [{"name": "Eggs", "quantity": "18", "section": "dairy & eggs"}])


class AnthropicStreamTest(unittest.TestCase):
    """The real model wrapper, with a stand-in for the Anthropic client."""

    def test_streams_text_and_returns_plain_dict_blocks(self):
        from types import SimpleNamespace as NS

        from app.model import Models

        class Block(NS):
            def model_dump(self, **kwargs):
                return {k: v for k, v in vars(self).items() if v is not None}

        sent = {}

        class Stream:
            text_stream = iter(["Hel", "lo"])

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def get_final_message(self):
                return NS(stop_reason="end_turn", content=[Block(type="text", text="Hello", citations=None)])

        def stream(**kwargs):
            sent.update(kwargs)
            return Stream()

        client = NS(beta=NS(messages=NS(stream=stream)))
        models = Models(fake_catalog(), clients={"anthropic": client})
        out = list(models.stream("sys", [{"role": "user", "content": "hi"}], tools.schemas(),
                                 model="large"))

        self.assertEqual(out[:2], [("text", "Hel"), ("text", "lo")])
        self.assertEqual(out[2][1], Reply("end_turn", [{"type": "text", "text": "Hello"}]))
        self.assertEqual(sent["model"], "large-model")
        self.assertEqual(sent["fallbacks"], "default")
        self.assertIn("thinking-binding-controls-2026-08-01", sent["betas"])
        self.assertEqual(sent["thinking"]["block_binding"], {"prefix_mismatch_behavior": "drop_block"})
        self.assertTrue(all(t["eager_input_streaming"] for t in sent["tools"]))


def events_of(response):
    return [json.loads(line[6:]) for line in response.text.split("\n") if line.startswith("data: ")]


class ServerTest(Base):
    def setUp(self):
        super().setUp()
        self.client = TestClient(create_app(self.store, self.model))

    def login(self, name="Nic", password="correct horse"):
        return self.client.post("/api/login", json={"name": name, "password": password})

    def test_needs_sign_in(self):
        self.assertEqual(self.client.get("/api/threads").status_code, 401)
        self.assertEqual(self.client.post("/api/chat", json={"text": "hi"}).status_code, 401)

    def test_page_loads(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)

    def test_page_and_scripts_are_checked_for_updates(self):
        # A phone must not keep an old script after an update.
        for path in ("/", "/static/app.js", "/static/photos.js"):
            self.assertEqual(self.client.get(path).headers["cache-control"], "no-cache", path)

    def test_page_asks_for_the_current_scripts(self):
        page = self.client.get("/").text
        self.assertRegex(page, r'src="/static/app\.js\?v=\d+"')
        self.assertRegex(page, r'src="/static/photos\.js\?v=\d+"')
        self.assertEqual(self.client.get("/static/app.js?v=1").status_code, 200)

    def test_chat_approve_and_reopen(self):
        self.assertEqual(self.login().status_code, 200)
        self.model.add(uses(tool_use("t1", "clear_groceries", {})))
        events = events_of(self.client.post("/api/chat", json={"text": "clear the list"}))
        thread_id = events[0]["id"]
        call_id = events[1]["call_id"]
        self.assertEqual(events[-1]["type"], "waiting")

        # The paused turn shows up when the thread is reopened.
        view = self.client.get(f"/api/threads/{thread_id}").json()
        self.assertEqual(view["items"][-1]["status"], "pending")

        self.model.add(ends("All clear."))
        events = events_of(self.client.post(f"/api/approvals/{call_id}", json={"approve": True}))
        self.assertEqual(events[-1], {"type": "done", "text": "All clear."})

        listed = self.client.get("/api/threads").json()
        self.assertEqual([t["id"] for t in listed], [thread_id])
        view = self.client.get(f"/api/threads/{thread_id}").json()
        self.assertEqual([i["role"] for i in view["items"]], ["user", "tool", "assistant"])

    def test_other_users_cannot_see_or_approve(self):
        self.login()
        self.model.add(uses(tool_use("t1", "clear_groceries", {})))
        events = events_of(self.client.post("/api/chat", json={"text": "clear the list"}))
        thread_id, call_id = events[0]["id"], events[1]["call_id"]

        self.client.post("/api/logout", json={})
        self.login("Molly", "battery staple")
        self.assertEqual(self.client.get(f"/api/threads/{thread_id}").status_code, 404)
        self.assertEqual(
            self.client.post(f"/api/approvals/{call_id}", json={"approve": True}).status_code, 404)
        self.assertEqual(self.client.get("/api/threads").json(), [])

    def test_parent_sees_and_approves_a_kids_request(self):
        self.login("Hudson", "kid password")
        self.model.add(uses(tool_use("t1", "clear_groceries", {})))
        events = events_of(self.client.post("/api/chat", json={"text": "clear the list"}))
        thread_id, call_id = events[0]["id"], events[1]["call_id"]
        self.assertEqual(self.client.get("/api/approvals").json(), [])
        self.assertEqual(
            self.client.post(f"/api/approvals/{call_id}", json={"approve": True}).status_code, 404)

        self.client.post("/api/logout", json={})
        self.login()
        waiting = self.client.get("/api/approvals").json()
        self.assertEqual([(w["call_id"], w["asked_by"]) for w in waiting], [(call_id, "Hudson")])
        # Nic can approve it but still can't read Hudson's conversation.
        self.assertEqual(self.client.get(f"/api/threads/{thread_id}").status_code, 404)
        self.model.add(ends("Cleared."))
        events = events_of(self.client.post(f"/api/approvals/{call_id}", json={"approve": True}))
        self.assertEqual(events[-1], {"type": "done", "text": "Cleared."})

    def test_bad_login_and_bad_requests(self):
        self.assertEqual(self.login(password="nope").status_code, 401)
        self.login()
        self.assertEqual(self.client.post("/api/chat", json={"text": " "}).status_code, 400)
        # Plain form posts (what another site could send) are refused.
        self.assertEqual(self.client.post("/api/chat", data={"text": "hi"}).status_code, 400)

    def test_model_failure_is_reported(self):
        self.login()

        broken = FakeModel(RuntimeError("no API key"))
        client = TestClient(create_app(self.store, broken, routing=False))
        client.cookies = self.client.cookies
        events = events_of(client.post("/api/chat", json={"text": "hi"}))
        self.assertEqual(events[-1]["type"], "error")


if __name__ == "__main__":
    unittest.main()
