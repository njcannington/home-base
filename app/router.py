"""Model routing: pick the cheapest model that will do the job, per turn.

A turn is routed once, when the message arrives:

1. Rules: obvious small jobs (add milk, what's on the list, thanks) go
   straight to the small model, with no router call at all.
2. Router: anything else goes to the router model (Haiku 5.5), which reads
   the new message with a little of the conversation and picks a tier.
   If the router fails, the turn uses the medium tier.

The whole turn, tool calls included, then stays on that tier. After each
model reply, `check` looks for signs the reply isn't usable (a refusal, a
cut-off reply, a call to a tool that doesn't exist or with bad inputs, an
empty answer, or saying something changed when no tool ran). If one shows,
the reply is thrown away before anything is saved or run, and the same step
is asked again one tier up.

A turn that resumes after an approval reuses the tier the turn was on.

Routing only chooses the model. Every tool call still goes through
guards.py the same way, whichever model asked for it.

Every pick and every move up is logged (store.add_route); see
`python3 -m app.routes` to read the log and spot misroutes.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from . import tools

TIERS = ("small", "medium", "large")
FALLBACK_TIER = "medium"   # when the router can't answer
DEFAULT_TIER = "large"     # when routing is off
MAX_ESCALATIONS = 2        # per turn: small -> medium -> large

PROMPT = (Path(__file__).parent / "prompts" / "router.md").read_text()

SCHEMA = {
    "type": "object",
    "properties": {
        "tier": {"type": "string", "enum": list(TIERS)},
        "reason": {"type": "string"},
    },
    "required": ["tier", "reason"],
    "additionalProperties": False,
}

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
    tier: str
    source: str   # rule | router | fallback | resume | escalation | off
    reason: str


class Router:
    def __init__(self, model):
        self.model = model

    def pick(self, history, text):
        """Choose a tier for a new message. `history` is the thread so far,
        without the new message."""
        reason = by_rules(text)
        if reason:
            return Pick("small", "rule", reason)
        try:
            answer = self.model.route(PROMPT, router_input(history, text), SCHEMA)
            tier = answer["tier"]
            if tier not in TIERS:
                raise ValueError(f"unknown tier {tier!r}")
            return Pick(tier, "router", str(answer.get("reason", ""))[:200])
        except Exception as err:  # the router must never stop a chat
            return Pick(FALLBACK_TIER, "fallback", f"router failed: {err}"[:200])


def router_input(history, text):
    """The new message, with a little of the conversation before it."""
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


def bigger(tier):
    """The next tier up, or None from the top."""
    i = TIERS.index(tier)
    return TIERS[i + 1] if i + 1 < len(TIERS) else None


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
