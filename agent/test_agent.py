"""Offline tests: a fake model stands in for the API, so no key is needed.

    python3 -m unittest test_agent
"""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

os.environ["HOME_BASE_DATA"] = tempfile.mkdtemp()

import agent  # noqa: E402
import tools  # noqa: E402


def text(t):
    return NS(type="text", text=t)


def tool_use(id, name, args):
    return NS(type="tool_use", id=id, name=name, input=args)


class FakeClient:
    """Replays canned responses and records what the agent sent."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


class AgentTest(unittest.TestCase):
    def setUp(self):
        tools.clear_groceries()

    def test_system_prompt_includes_every_skill(self):
        system = agent.build_system_prompt()
        self.assertIn("You are Home Base", system)
        for skill in (Path(agent.__file__).parent / "skills").glob("*.md"):
            self.assertIn(skill.read_text().strip(), system)

    def test_builds_a_grocery_list(self):
        client = FakeClient([
            NS(stop_reason="tool_use", content=[
                tool_use("t1", "add_grocery_item", {"name": "milk", "section": "dairy & eggs"}),
                tool_use("t2", "add_grocery_item", {"name": "bread", "quantity": "2", "section": "bakery"}),
            ]),
            NS(stop_reason="end_turn", content=[text("Added milk and 2 loaves of bread.")]),
        ])
        reply = agent.Agent(client).ask("milk and two loaves of bread")

        self.assertEqual(reply, "Added milk and 2 loaves of bread.")
        self.assertEqual([i["name"] for i in tools._load_groceries()], ["milk", "bread"])
        # history: user, assistant (tool calls), user (tool results), assistant (reply)
        results = client.calls[1]["messages"][2]["content"]
        self.assertEqual([r["tool_use_id"] for r in results], ["t1", "t2"])

    def test_adding_twice_merges(self):
        tools.add_grocery_item("Eggs", "12", "dairy & eggs")
        tools.add_grocery_item("eggs", "18", "dairy & eggs")
        self.assertEqual(tools._load_groceries(), [{"name": "Eggs", "quantity": "18", "section": "dairy & eggs"}])

    def test_bad_tool_call_comes_back_as_error(self):
        output, is_error = tools.run_tool("remove_grocery_item", {})
        self.assertTrue(is_error)
        output, is_error = tools.run_tool("nope", {})
        self.assertTrue(is_error)


if __name__ == "__main__":
    unittest.main()
