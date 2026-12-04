"""Model routing: pick the cheapest model that will do the job, per turn.

A turn is routed once, when the message arrives:

1. Rules: obvious small jobs (add milk, what's on the list, thanks) go
   straight to the `rules` model in models.toml, with no router call.
2. Router: anything else goes to the `router` model (Haiku 5.5), which
   reads the new message with a little of the conversation and picks one
   of the usable models from their `use_for` lines. If the router fails,
   the turn uses the `fallback` model.

The whole turn, tool calls included, then stays on that model. After each
model reply, `check` looks for signs the reply isn't usable (a refusal, a
cut-off reply, a call to a tool that doesn't exist or with bad inputs, an
empty answer, or saying something changed when no tool ran). If one shows,
or the call itself fails, the reply is thrown away before anything is saved
or run, and the same step is asked of the next model down models.toml.

A turn that resumes after an approval reuses the model the turn was on.

A message with a photo is only routed among models that read photos
(`images = true` in models.toml), skips the rules, and only moves up to
models that read photos.

Routing only chooses the model. Every tool call still goes through
guards.py the same way, whichever model asked for it.

Every pick and every move up is logged (store.add_route); see
`python3 -m app.routes` to read the log and spot misroutes.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from . import tools

MAX_ESCALATIONS = 3        # moves up per turn

PROMPT = (Path(__file__).parent / "prompts" / "router.md").read_text()


def schema(names):
    return {
        "type": "object",
        "properties": {
            "model": {"type": "string", "enum": list(names)},
            "reason": {"type": "string"},
        },
        "required": ["model", "reason"],
        "additionalProperties": False,
    }


def prompt(catalog, names=None):
    """The router prompt, listing the usable models (cheapest first), or
    only `names` when given."""
    lines = "\n".join(f"- {m.name}: {m.use_for}" for m in catalog.models
                      if names is None or m.name in names)
    return PROMPT.replace("{models}", lines)

CONTEXT_MESSAGES = 6     # earlier messages the router sees
CONTEXT_CHARS = 300      # of each

# --- rules: obvious cases that skip the router ---------------------------------

RULE_MAX_CHARS = 120
_LIST = r"(?:grocery |shopping )?list"
RULES = [
    (re.compile(r"^(?:please\s+)?(?:add|put|grab|get us)\b", re.I),
     "adds to the list"),
    (re.compile(r"^(?:please\s+)?(?:remove|delete|take|cross)\b.*\b(?:off|from|out)\b", re.I),
     "removes from the list"),
    (re.compile(r"^(?:please\s+)?(?:remove|delete)\s+\w+", re.I),
     "removes from the list"),
    (re.compile(rf"^(?:what'?s|what is|show(?: me)?|read(?: me)?|see)\b.*\b{_LIST}\b", re.I),
     "reads the list"),
    (re.compile(rf"^(?:please\s+)?(?:clear|empty|wipe)\b.*\b{_LIST}\b", re.I),
     "clears the list (still asks for a yes)"),
    (re.compile(r"^(?:thanks|thank you|thx|ok(?:ay)?|cool|great|perfect|got it|nice)\W*$", re.I),
     "a thanks or an okay"),
]


def by_rules(text):
    """The reason a message is an obvious small job, or None."""
    text = text.strip()
    if len(text) > RULE_MAX_CHARS or "\n" in text:
        return None
    for pattern, reason in RULES:
        if pattern.search(text):
            return reason
    return None


# --- the pick ----------------------------------------------------------------


@dataclass
class Pick:
    model: str    # a model name from models.toml
    source: str   # rule | router | fallback | resume | escalation
    reason: str


class Router:
    def __init__(self, model):
        """`model` is the Models object (or a stand-in) with its catalog."""
        self.model = model
        self.catalog = model.catalog

    def pick(self, history, text, photos=0):
        """Choose a model for a new message. `history` is the thread so far,
        without the new message. With `photos`, only models that read
        photos (models.toml `images = true`) are picked."""
        cat = self.catalog
        names = cat.names(images=bool(photos))
        # Reading a photo is never an "obvious small job", so photos skip the rules.
        reason = not photos and by_rules(text)
        if reason:
            return Pick(cat.rules, "rule", reason)
        fallback = cat.for_images(cat.fallback) if photos else cat.fallback
        if not cat.router:
            return Pick(fallback, "fallback", "router model's key isn't set")
        try:
            answer = self.model.route(prompt(cat, names), router_input(history, text, photos),
                                      schema(names))
            name = answer["model"]
            if name not in names:
                raise ValueError(f"unknown model {name!r}")
            return Pick(name, "router", str(answer.get("reason", ""))[:200])
        except Exception as err:  # the router must never stop a chat
            return Pick(fallback, "fallback", f"router failed: {err}"[:200])

    def resume(self, name):
        """The model to pick a turn back up on after an approval."""
        return name if self.catalog.get(name) else self.catalog.fallback

    def next_up(self, name, photos=False):
        return self.catalog.next_after(name, images=photos)


def router_input(history, text, photos=0):
    """The new message, with a little of the conversation before it."""
    if photos:
        sent = f"[{photos} photo{'s' if photos > 1 else ''} attached]"
        text = f"{sent} {text}".strip()
    lines = []
    for message in history[-CONTEXT_MESSAGES:]:
        said = _text_of(message["content"])
        if said:
            lines.append(f"{message['role']}: {said[:CONTEXT_CHARS]}")
    earlier = "\n".join(lines) or "(none)"
    return (f"<earlier_conversation>\n{earlier}\n</earlier_conversation>\n\n"
            f"<newest_message>\n{text}\n</newest_message>")


def _text_of(content):
    if isinstance(content, str):
        return content.strip()
    return " ".join(b["text"] for b in content if b.get("type") == "text").strip()


# --- the check ---------------------------------------------------------------

# "Added milk." / "I've removed the eggs." with no tool run means it made it up.
_CLAIM = re.compile(
    r"(?:^|[.!?]\s+)(?:added|removed|cleared|deleted|saved|updated)\b"
    r"|\bI(?:'ve| have)?\s+(?:just\s+|now\s+|also\s+)?(?:added|removed|cleared|deleted|saved|updated)\b",
    re.I)


def check(reply, acted):
    """Why a reply isn't usable, or None if it's fine.

    `acted` says whether a tool already ran earlier in this turn."""
    if reply.stop_reason == "refusal":
        return "declined on a safety check"
    if reply.stop_reason == "max_tokens":
        return "reply was cut off"
    uses = [b for b in reply.content if b.get("type") == "tool_use"]
    for use in uses:
        tool = tools.TOOLS.get(use.get("name"))
        if tool is None:
            return f"asked for a tool that doesn't exist: {use.get('name')}"
        problem = tools.problem_with(use.get("input"), tool.INPUT_SCHEMA)
        if problem:
            return f"bad input for {use['name']}: {problem}"
    if uses or reply.stop_reason == "pause_turn":
        return None
    said = _text_of(reply.content)
    if not said:
        return "empty answer"
    if not acted and _CLAIM.search(said):
        return "said it changed something, but no tool ran"
    return None
