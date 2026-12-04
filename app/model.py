"""The one file that talks to model providers.

Which models exist is in models.toml (read by config.py). This file knows
how to call each provider. Everything else talks to a model through:

`stream(system, messages, tools, model=name)`, a generator that yields:

    ("text", "...")    pieces of the reply as they arrive
    ("reply", Reply)   once, at the end: the whole reply

`route(system, text, schema)`, one quick call to the router model that
returns a dict matching `schema` (see router.py).

Conversations are saved in Anthropic's message format. OpenRouter speaks
the OpenAI chat format, so its calls are translated on the way out and
the reply is translated back before it's saved. Tests pass in their own
stand-in with the same methods.
"""

import json
import os
import re
import uuid
from dataclasses import dataclass

from . import config

MAX_TOKENS = 64000
OPENROUTER_MAX_TOKENS = 16000
ROUTER_MAX_TOKENS = 1024
ROUTER_TIMEOUT = 15  # seconds; a slow router falls back instead of stalling the chat
BAD_JSON_RETRIES = 2

# Models the API can't retry on a fallback model when they decline on a
# safety check. On these, a refusal fails router.check and the turn moves
# up to the next model instead.
NO_SERVER_FALLBACK = {"claude-haiku-5-5"}

# Lets a request say what to do with saved thinking that no longer matches
# the conversation (see _anthropic_stream).
THINKING_BINDING_BETA = "thinking-binding-controls-2026-08-01"
_THINKING = {"thinking", "redacted_thinking"}


@dataclass
class Reply:
    stop_reason: str  # end_turn | tool_use | max_tokens | refusal | pause_turn
    content: list     # content blocks as plain dicts, ready to save and resend


class Models:
    def __init__(self, catalog=None, clients=None):
        self.catalog = catalog or config.load()
        self.clients = dict(clients or {})  # provider -> client; made when first needed

    @property
    def default_name(self):
        return self.catalog.default

    def model_id(self, name):
        return self.catalog.get(name).id

    def stream(self, system, messages, tools, model):
        spec = self.catalog.get(model)
        if spec.provider == "anthropic":
            return self._anthropic_stream(spec, system, messages, tools)
        if spec.provider == "openrouter":
            return self._openrouter_stream(spec, system, messages, tools)
        raise config.ConfigError(f"unknown provider {spec.provider}")

    def route(self, system, text, schema):
        """Ask the router model to classify `text`. Returns the parsed JSON;
        raises if the call fails or the answer isn't usable."""
        spec = self.catalog.get(self.catalog.router)
        if spec.provider == "anthropic":
            client = self._client("anthropic").with_options(timeout=ROUTER_TIMEOUT, max_retries=1)
            message = client.messages.create(
                model=spec.id,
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

        client = self._client(spec.provider).with_options(timeout=ROUTER_TIMEOUT, max_retries=1)
        response = client.chat.completions.create(
            model=spec.id,
            max_tokens=ROUTER_MAX_TOKENS,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": text}],
            response_format={"type": "json_schema",
                             "json_schema": {"name": "pick", "strict": True, "schema": schema}},
            **_openrouter_extra(spec),
        )
        choice = response.choices[0]
        if choice.finish_reason not in ("stop", None):
            raise ValueError(f"router stopped with {choice.finish_reason}")
        return json.loads(choice.message.content)

    # --- providers -------------------------------------------------------------

    def _client(self, provider):
        if provider not in self.clients:
            settings = self.catalog.providers[provider]
            if provider == "anthropic":
                import anthropic

                self.clients[provider] = anthropic.Anthropic(api_key=settings["api_key"])
            else:
                import openai  # OpenRouter speaks the OpenAI API

                self.clients[provider] = openai.OpenAI(
                    api_key=settings["api_key"], base_url=settings["base_url"])
        return self.clients[provider]

    def _anthropic_stream(self, spec, system, messages, tools):
        client = self._client("anthropic")
        # Tool inputs stream as they're generated; tools/__init__.py checks
        # each input against its schema before anything runs.
        tools = [{**t, "eager_input_streaming": True} for t in tools]
        betas = [THINKING_BINDING_BETA]
        extra = {}
        if spec.id not in NO_SERVER_FALLBACK:
            # If the model declines on a safety check, the API retries on a
            # fallback model instead of returning nothing.
            betas.append("server-side-fallback-2026-07-01")
            extra = {"fallbacks": "default"}
        attempt, stripped = 0, False
        while True:
            try:
                with client.beta.messages.stream(
                    model=spec.id,
                    max_tokens=MAX_TOKENS,
                    system=system,
                    tools=tools,
                    messages=messages,
                    # Saved replies carry Claude's thinking, and each piece is
                    # tied to the system prompt and tools it was made with.
                    # After an update changes either, the API drops the old
                    # thinking instead of refusing the whole chat.
                    thinking={"type": "adaptive",
                              "block_binding": {"prefix_mismatch_behavior": "drop_block"}},
                    # HOME_BASE_EFFORT: low | medium | high | xhigh | max
                    output_config={"effort": os.environ.get("HOME_BASE_EFFORT", "low")},
                    betas=betas,
                    **extra,
                ) as stream:
                    for text in stream.text_stream:
                        yield "text", text
                    message = stream.get_final_message()
                break
            except ValueError:
                # The model wrote a tool input the SDK couldn't parse at all.
                # Nothing was saved yet, so ask again (a couple of times).
                attempt += 1
                if attempt > BAD_JSON_RETRIES:
                    raise
            except Exception as err:
                # Backstop: if old thinking is still refused, send the chat
                # once more without any of it. Nothing streamed before a 400.
                if stripped or not _thinking_refused(err):
                    raise
                messages, stripped = without_thinking(messages), True
        content = [b.model_dump(mode="json", exclude_none=True) for b in message.content]
        yield "reply", Reply(message.stop_reason, content)

    def _openrouter_stream(self, spec, system, messages, tools):
        # Not streamed: the reply arrives whole, then shows at once.
        response = self._client(spec.provider).chat.completions.create(
            model=spec.id,
            max_tokens=OPENROUTER_MAX_TOKENS,
            messages=to_openai_messages(system, messages),
            tools=[{"type": "function", "function": {
                "name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
                for t in tools],
            **_openrouter_extra(spec),
        )
        reply = from_openai_choice(response.choices[0])
        text = "".join(b["text"] for b in reply.content if b["type"] == "text")
        if text:
            yield "text", text
        yield "reply", reply


def without_thinking(messages):
    """The conversation with Claude's saved thinking taken out. A reply that
    was only thinking keeps a short stand-in, since a reply can't be empty."""
    out = []
    for message in messages:
        content = message["content"]
        if message["role"] != "assistant" or not isinstance(content, list):
            out.append(message)
            continue
        kept = [b for b in content if b.get("type") not in _THINKING]
        out.append({**message, "content": kept or [{"type": "text", "text": "(no reply)"}]})
    return out


def _thinking_refused(err):
    """Whether an API error is the one about saved thinking that doesn't fit."""
    return getattr(err, "status_code", None) == 400 and "thinking" in str(err)


def _openrouter_extra(spec):
    provider = spec.options.get("openrouter_provider")
    return {"extra_body": {"provider": provider}} if provider else {}


# --- translating to and from the OpenAI chat format ---------------------------

_STOP = {"stop": "end_turn", "tool_calls": "tool_use", "length": "max_tokens",
         "content_filter": "refusal"}
_TOOL_ID = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")  # what Anthropic accepts as a tool_use id


def to_openai_messages(system, messages):
    out = [{"role": "system", "content": system}]
    for message in messages:
        content = message["content"]
        if isinstance(content, str):
            out.append({"role": message["role"], "content": content})
            continue
        if message["role"] == "assistant":
            text = "".join(b["text"] for b in content if b.get("type") == "text")
            calls = [{"id": b["id"], "type": "function",
                      "function": {"name": b["name"], "arguments": json.dumps(b["input"])}}
                     for b in content if b.get("type") == "tool_use"]
            entry = {"role": "assistant", "content": text or None}
            if calls:
                entry["tool_calls"] = calls
            out.append(entry)  # thinking blocks are Claude's own and are left out
        else:
            for b in content:
                if b.get("type") == "tool_result":
                    result = b.get("content") or ""
                    if b.get("is_error"):
                        result = f"Error: {result}"
                    out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": result})
            text = "\n".join(b["text"] for b in content if b.get("type") == "text")
            photos = [b["source"] for b in content
                      if b.get("type") == "image" and b.get("source", {}).get("type") == "base64"]
            if photos:  # OpenAI's format: the photo as a data URL
                parts = [{"type": "image_url", "image_url": {
                    "url": f"data:{p['media_type']};base64,{p['data']}"}} for p in photos]
                if text:
                    parts.append({"type": "text", "text": text})
                out.append({"role": "user", "content": parts})
            elif text:
                out.append({"role": "user", "content": text})
    return out


def from_openai_choice(choice):
    """An OpenAI-format choice as a Reply in Anthropic's format, ready to save."""
    msg = choice.message
    content = []
    if msg.content:
        content.append({"type": "text", "text": msg.content})
    for call in msg.tool_calls or []:
        try:
            args = json.loads(call.function.arguments or "{}")
        except ValueError:
            # Unreadable inputs fail router.check, so a bigger model redoes the step.
            args = {"_unreadable_input": call.function.arguments}
        call_id = call.id if call.id and _TOOL_ID.match(call.id) else f"toolu_{uuid.uuid4().hex}"
        content.append({"type": "tool_use", "id": call_id, "name": call.function.name, "input": args})
    stop = _STOP.get(choice.finish_reason, "end_turn")
    if stop == "end_turn" and msg.tool_calls:
        stop = "tool_use"
    return Reply(stop, content)
