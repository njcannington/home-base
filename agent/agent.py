"""The agent loop.

Builds the system prompt from prompt.md plus every skill in skills/, then
loops: send the conversation to the model, run any tools it asks for, send
the results back, and stop when it answers in plain text.

Nothing in here knows about groceries. New skills are new files in skills/
and new tools in tools.py.
"""

import os
from pathlib import Path

import tools

HERE = Path(__file__).parent
MODEL = os.environ.get("HOME_BASE_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("HOME_BASE_EFFORT", "low")  # low | medium | high | xhigh | max
MAX_STEPS = 10  # tool rounds per message, so a confused model can't loop forever


def build_system_prompt(base_dir=HERE):
    parts = [(base_dir / "prompt.md").read_text()]
    for skill in sorted((base_dir / "skills").glob("*.md")):
        parts.append(skill.read_text())
    return "\n\n---\n\n".join(parts)


def call_model(client, system, messages):
    """The one place that talks to the model. Swap this to change providers."""
    return client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        system=system,
        tools=tools.tool_schemas(),
        messages=messages,
        output_config={"effort": EFFORT},
        # If the model declines on a safety check, let the API retry on a
        # fallback model instead of returning nothing.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )


class Agent:
    def __init__(self, client, base_dir=HERE):
        self.client = client
        self.system = build_system_prompt(base_dir)
        self.messages = []

    def ask(self, text):
        """Send one user message and return the agent's reply text."""
        self.messages.append({"role": "user", "content": text})

        for _ in range(MAX_STEPS):
            response = call_model(self.client, self.system, self.messages)
            self.messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "refusal":
                return "Sorry, I can't help with that one."
            if response.stop_reason == "pause_turn":
                continue
            if response.stop_reason != "tool_use":
                return _text_of(response)

            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                output, is_error = tools.run_tool(block.name, block.input)
                results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": output,
                    "is_error": is_error,
                })
            self.messages.append({"role": "user", "content": results})

        return "I got stuck going back and forth on that. Can you try again?"


def _text_of(response):
    return "\n".join(b.text for b in response.content if b.type == "text").strip()
