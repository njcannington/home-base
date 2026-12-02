"""The one file that knows the model provider, key and fallback.

Everything else talks to a model through `stream(system, messages, tools)`,
a generator that yields:

    ("text", "...")    pieces of the reply as they arrive
    ("reply", Reply)   once, at the end: the whole reply

Switching providers or models means changing this file only. Tests pass in
their own stand-in with the same `stream` method.
"""

import os
from dataclasses import dataclass

MODEL = os.environ.get("HOME_BASE_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("HOME_BASE_EFFORT", "low")  # low | medium | high | xhigh | max
MAX_TOKENS = 64000
BAD_JSON_RETRIES = 2


@dataclass
class Reply:
    stop_reason: str  # end_turn | tool_use | max_tokens | refusal | pause_turn
    content: list     # content blocks as plain dicts, ready to save and resend


class ClaudeModel:
    def __init__(self, client=None):
        if client is None:
            import anthropic  # only needed when talking to the real API

            client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
        self.client = client

    def stream(self, system, messages, tools):
        # Tool inputs stream as they're generated; tools/__init__.py checks
        # each input against its schema before anything runs.
        tools = [{**t, "eager_input_streaming": True} for t in tools]
        for attempt in range(BAD_JSON_RETRIES + 1):
            try:
                with self.client.beta.messages.stream(
                    model=MODEL,
                    max_tokens=MAX_TOKENS,
                    system=system,
                    tools=tools,
                    messages=messages,
                    output_config={"effort": EFFORT},
                    # If the model declines on a safety check, the API retries
                    # on a fallback model instead of returning nothing.
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                ) as stream:
                    for text in stream.text_stream:
                        yield "text", text
                    message = stream.get_final_message()
                break
            except ValueError:
                # The model wrote a tool input the SDK couldn't parse at all.
                # Nothing was saved yet, so ask again (a couple of times).
                if attempt == BAD_JSON_RETRIES:
                    raise
        content = [b.model_dump(mode="json", exclude_none=True) for b in message.content]
        yield "reply", Reply(message.stop_reason, content)
