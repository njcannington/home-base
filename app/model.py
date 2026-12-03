"""The one file that knows the model provider, the models, the key and fallback.

Everything else talks to a model through two methods:

`stream(system, messages, tools, tier="large")`, a generator that yields:

    ("text", "...")    pieces of the reply as they arrive
    ("reply", Reply)   once, at the end: the whole reply

`route(system, text, schema)`, one quick call to the router model that
returns a dict matching `schema` (see router.py).

A tier is a size of model, not a name: router.py picks "small", "medium"
or "large" and this file says which model each one is. Switching providers
or models means changing this file only. Tests pass in their own stand-in
with the same methods.
"""

import json
import os
from dataclasses import dataclass

# Which model each tier uses. HOME_BASE_MODEL still works for the large one.
TIER_MODELS = {
    "small": os.environ.get("HOME_BASE_MODEL_SMALL", "claude-haiku-5-5"),
    "medium": os.environ.get("HOME_BASE_MODEL_MEDIUM", "claude-sonnet-5-5"),
    "large": os.environ.get("HOME_BASE_MODEL_LARGE")
    or os.environ.get("HOME_BASE_MODEL", "claude-opus-5-5"),
}
ROUTER_MODEL = os.environ.get("HOME_BASE_ROUTER_MODEL", "claude-haiku-5-5")
EFFORT = os.environ.get("HOME_BASE_EFFORT", "low")  # low | medium | high | xhigh | max
MAX_TOKENS = 64000
ROUTER_MAX_TOKENS = 1024
ROUTER_TIMEOUT = 15  # seconds; a slow router falls back instead of stalling the chat
BAD_JSON_RETRIES = 2

# Models the API can't retry on a fallback model when they decline on a
# safety check. On these, a refusal fails router.check and the turn moves
# up a tier instead.
NO_SERVER_FALLBACK = {"claude-haiku-5-5"}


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

    def model_id(self, tier):
        return TIER_MODELS[tier]

    def stream(self, system, messages, tools, tier="large"):
        model = TIER_MODELS[tier]
        # Tool inputs stream as they're generated; tools/__init__.py checks
        # each input against its schema before anything runs.
        tools = [{**t, "eager_input_streaming": True} for t in tools]
        extra = {}
        if model not in NO_SERVER_FALLBACK:
            # If the model declines on a safety check, the API retries on a
            # fallback model instead of returning nothing.
            extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        for attempt in range(BAD_JSON_RETRIES + 1):
            try:
                with self.client.beta.messages.stream(
                    model=model,
                    max_tokens=MAX_TOKENS,
                    system=system,
                    tools=tools,
                    messages=messages,
                    output_config={"effort": EFFORT},
                    **extra,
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

    def route(self, system, text, schema):
        """Ask the router model to classify `text`. Returns the parsed JSON;
        raises if the call fails or the answer isn't usable."""
        message = self.client.with_options(timeout=ROUTER_TIMEOUT, max_retries=1).messages.create(
            model=ROUTER_MODEL,
            max_tokens=ROUTER_MAX_TOKENS,
            system=system,
            messages=[{"role": "user", "content": text}],
            # A one-word classification doesn't need thinking; skipping it
            # keeps the extra step fast and nearly free.
            thinking={"type": "disabled"},
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
        )
        if message.stop_reason != "end_turn":
            raise ValueError(f"router stopped with {message.stop_reason}")
        return json.loads(next(b.text for b in message.content if b.type == "text"))
