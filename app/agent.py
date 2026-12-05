"""The agent loop, hand-written.

A turn: send the thread to the model, run the tools it asks for, send the
results back, and stop when it answers in plain text.

Each turn runs on one model, picked when the message arrives (router.py):
rules for obvious small jobs, otherwise a quick call to the router model.
If a reply fails router.check, or the call fails, it's dropped before
anything is saved or run and the next model up (models.toml) redoes it. Routing only picks the model;
every tool call goes through the same guards whichever model asked.

A tool tagged NEEDS_APPROVAL doesn't run. Its call is saved with its exact
inputs and the turn stops there. When someone approves (a separate request,
maybe much later), `decide` runs exactly that saved call, adds the results
and picks the turn back up. Nothing is held in memory between requests;
the thread in the store is the whole state.

A check-in (`check_in`) is a turn nobody typed: the scheduler asks Sidney
to write someone a message, like a morning brief. Its instructions are
saved hidden, so the thread opens with Sidney's message and the person can
reply to it like any chat. Check-ins only look things up: a tool that
would change anything isn't run, since nobody is there to ask.

`send` and `decide` are generators of small event dicts the web page shows:

    {"type": "text", "text": "..."}                 reply text as it streams
    {"type": "tool", "call_id", "name", "status", "input"}   a tool ran (done)
    {"type": "approval", "call_id", "name", "input", "can_decide"}
                                                    a tool is waiting for a yes
                                                    (a kid's waits for a parent)
    {"type": "waiting"}                             turn paused for approvals
    {"type": "retry"}                               drop the reply text streamed so
                                                    far; a bigger model is redoing it
    {"type": "done", "text": "..."}                 the full reply
"""

from datetime import datetime
from pathlib import Path

from . import attachments, guards, images, router, tools
from .guards import NEEDS_APPROVAL, READ

HERE = Path(__file__).parent


def build_system_prompt(base_dir=HERE):
    parts = [(base_dir / "prompts" / "prompt.md").read_text()]
    for skill in sorted((base_dir / "skills").glob("*.md")):
        parts.append(skill.read_text())
    return "\n\n---\n\n".join(parts)


class NotAllowed(Exception):
    """Asked for a thread or approval that isn't this user's, or isn't waiting."""


class Agent:
    def __init__(self, store, model, base_dir=HERE, router=None, kroger=None, today=None,
                 calendar=None):
        """`router`: a router.Router, or None to run every turn on the
        model's default (models.toml `default`) with no routing.
        `kroger`, `today` and `calendar` are for tests; normally the tools
        make the Kroger client and the calendar app from .env and use the
        real date."""
        self.store = store
        self.model = model
        self.router = router
        self.kroger = kroger
        self.today = today
        self.calendar = calendar
        self.system = build_system_prompt(base_dir)

    # --- entry points ----------------------------------------------------------

    def send(self, user, thread_id, text, photos=None, files=None):
        """A new message from `user`. Pass thread_id=None to start a thread.
        `photos`: [(media_type, bytes)] from images.decode, sent with it.
        `files`: [(name, media_type, bytes, text)] from attachments.decode."""
        photos = photos or []
        files = files or []
        text = guards.screen_message(text, len(photos) + len(files))
        name = self.model.default_name
        if photos:
            # Only a model that reads photos can take this turn.
            name = self.model.catalog.for_images(name)
            if name is None:
                raise guards.Rejected("None of the models set up here can read photos. "
                                      "Add an Anthropic key to .env to send them.")
        if thread_id is None:
            title = text or (files[0][0] if files else "Photo")
            thread_id = self.store.new_thread(user["id"], title)
            yield {"type": "thread", "id": thread_id}
        elif not self.store.get_thread(thread_id, user["id"]):
            raise NotAllowed("No such conversation.")

        if self.router:
            # A file is never an "obvious small job": naming it keeps the rules out.
            routed = (f"[file attached: {', '.join(f[0] for f in files)}] {text}".strip()
                      if files else text)
            pick = self.router.pick(self.store.messages(thread_id), routed, photos=len(photos))
            name = pick.model
            logged = text if not photos else f"[{len(photos)} photo] {text}".strip()
            if files:
                logged = f"[file: {', '.join(f[0] for f in files)}] {logged}".strip()
            self._log_route(thread_id, user, logged, name, pick.source, pick.reason)

        # If calls are still waiting, the user moved on: decline them so the
        # history stays valid (every tool call needs a result).
        content = []
        for message_id in self._messages_waiting(thread_id):
            for call in self.store.tool_calls_for_message(message_id):
                if call["status"] == "pending":
                    self.store.finish_tool_call(
                        call["id"], "declined", "Not done: they moved on without approving it.",
                        decided_by=user["id"])
            content += self._results(message_id)
        # Photos go before the words, as the Claude API suggests.
        for media_type, data in photos:
            image_id = self.store.add_image(thread_id, user["id"], media_type, data)
            content.append({"type": "image", "image_id": image_id})
        for name, media_type, data, file_text in files:
            file_id = self.store.add_file(thread_id, user["id"], name, media_type, data, file_text)
            content.append({"type": "file", "file_id": file_id, "name": name})
        if text:
            content.append({"type": "text", "text": text})
        self.store.add_message(thread_id, "user", content)
        yield from self._loop(user, thread_id, name, photos=bool(photos))

    def decide(self, user, call_id, approve):
        """Approve or decline a waiting tool call, then resume the turn.

        The call runs, and the turn resumes, as the person who asked
        (the conversation's owner), whoever approved it."""
        call = self.store.get_tool_call(call_id)
        thread = call and self.store.get_thread(call["thread_id"])
        owner = thread and self.store.get_user(thread["user_id"])
        if not call or call["status"] != "pending" or not guards.can_decide(user, owner):
            raise NotAllowed("That isn't waiting for you.")

        if approve:
            # Exactly the saved call: same tool, same inputs. The model isn't asked again.
            output, is_error = tools.run(call["name"], call["input"], self._ctx(owner))
            self.store.finish_tool_call(call_id, "approved", output, is_error, user["id"])
            yield {"type": "tool", "call_id": call_id, "name": call["name"], "status": "approved"}
        else:
            self.store.finish_tool_call(
                call_id, "declined", f"Not done: {user['name']} declined it.", decided_by=user["id"])
            yield {"type": "tool", "call_id": call_id, "name": call["name"], "status": "declined"}

        siblings = self.store.tool_calls_for_message(call["message_id"])
        if any(c["status"] == "pending" for c in siblings):
            yield {"type": "waiting"}  # more calls from the same step still need a decision
            return
        self.store.add_message(call["thread_id"], "user", self._results(call["message_id"]))
        # Pick the turn back up on the model it was on.
        name = self.model.default_name
        if self.router:
            name = self.router.resume(self.store.last_route(call["thread_id"]))
            self._log_route(call["thread_id"], owner, "", name, "resume", "after an approval")
        yield from self._loop(owner, call["thread_id"], name, acted=True,
                              photos=_turn_has_photo(self.store.messages(call["thread_id"])))

    def check_in(self, user, title, instructions, now=None):
        """Have Sidney write `user` a message first, in a new thread.
        Returns (thread_id, the message text)."""
        now = now or datetime.now()
        thread_id = self.store.new_thread(user["id"], title)
        prompt = (HERE / "prompts" / "check_in.md").read_text().format(
            name=user["name"], role=user["role"], title=title, instructions=instructions,
            when=now.strftime("%A %B %-d, %-I:%M %p"))
        self.store.add_message(thread_id, "user", [{"type": "text", "text": prompt}], hidden=True)
        name = self.model.default_name
        if self.router:
            pick = self.router.pick([], instructions)
            name = pick.model
            self._log_route(thread_id, user, f"check-in: {title}", name, pick.source, pick.reason)
        text = ""
        for event in self._loop(user, thread_id, name, read_only=True):
            if event["type"] == "done":
                text = event["text"]
        return thread_id, text

    # --- the loop --------------------------------------------------------------

    def _loop(self, user, thread_id, name, acted=False, read_only=False, photos=False):
        """`photos`: this turn's message has a photo, so moving up skips
        models that can't read it."""
        calls_this_turn = 0
        escalations = 0
        for _ in range(guards.MAX_STEPS):
            up = (self.router and escalations < router.MAX_ESCALATIONS
                  and self.router.next_up(name, photos=photos))
            reply, problem = None, None
            messages = images.for_model(self.store.messages(thread_id), self.store,
                                        self.model.catalog.sees_images(name))
            messages = attachments.for_model(messages, self.store)
            try:
                for kind, data in self.model.stream(
                        self.system, messages, tools.schemas(), model=name):
                    if kind == "text":
                        yield {"type": "text", "text": data}
                    else:
                        reply = data
            except Exception as err:
                if not up:
                    raise  # nothing bigger to try: the page shows the error
                problem = f"call failed: {err}"[:200]

            # A reply that fails the check is dropped (nothing saved, nothing
            # run) and the same step is asked of the next model up.
            if up and not problem:
                problem = router.check(reply, acted or calls_this_turn > 0)
            if up and problem:
                escalations += 1
                name = up
                self._log_route(thread_id, user, "", name, "escalation", problem)
                yield {"type": "retry"}
                continue

            message_id = self.store.add_message(thread_id, "assistant", reply.content)
            uses = [b for b in reply.content if b.get("type") == "tool_use"]

            if reply.stop_reason == "pause_turn":
                continue
            if reply.stop_reason != "tool_use" or not uses:
                if uses:  # cut off or refused mid-call: answer the calls without running them
                    for use in uses:
                        self._record(thread_id, message_id, use, "done",
                                     "Not run: the request was cut off.", True)
                    self.store.add_message(thread_id, "user", self._results(message_id))
                if reply.stop_reason == "refusal":
                    yield {"type": "done", "text": "Sorry, I can't help with that one."}
                else:
                    yield {"type": "done", "text": _text_of(reply.content)}
                return

            waiting = False
            for use in uses:
                calls_this_turn += 1
                access = guards.access_for(use["name"])
                if calls_this_turn > guards.MAX_TOOL_CALLS:
                    self._record(thread_id, message_id, use, "done",
                                 "Not run: too many tool calls in one turn.", True)
                elif read_only and access != READ:
                    self._record(thread_id, message_id, use, "done",
                                 "Not run: a check-in only looks things up. Offer it in "
                                 "your message instead, and do it if they reply yes.", True)
                elif access == NEEDS_APPROVAL:
                    call_id = self._record(thread_id, message_id, use, "pending")
                    waiting = True
                    yield {"type": "approval", "call_id": call_id,
                           "name": use["name"], "input": use["input"],
                           "can_decide": guards.can_decide(user, user)}
                else:
                    output, is_error = tools.run(use["name"], use["input"], self._ctx(user))
                    call_id = self._record(thread_id, message_id, use, "done", output, is_error)
                    yield {"type": "tool", "call_id": call_id, "name": use["name"],
                           "status": "error" if is_error else "done", "input": use["input"]}

            if waiting:
                yield {"type": "waiting"}
                return
            self.store.add_message(thread_id, "user", self._results(message_id))

        yield {"type": "done", "text": "I got stuck going back and forth on that. Can you try again?"}

    # --- helpers ---------------------------------------------------------------

    def _log_route(self, thread_id, user, message, name, source, reason):
        self.store.add_route(thread_id, user["id"], message, name, self.model.model_id(name),
                             source, reason)

    def _ctx(self, user):
        return tools.Context(store=self.store, user=user, kroger=self.kroger, today=self.today,
                             calendar=self.calendar)

    def _record(self, thread_id, message_id, use, status, result=None, is_error=False):
        return self.store.add_tool_call(
            thread_id, message_id, use["id"], use["name"], use["input"],
            guards.access_for(use["name"]), status, result, is_error)

    def _results(self, message_id):
        """tool_result blocks for every call in one assistant message, in order."""
        return [
            {"type": "tool_result", "tool_use_id": c["tool_use_id"],
             "content": c["result"] or "", "is_error": c["is_error"]}
            for c in self.store.tool_calls_for_message(message_id)
        ]

    def _messages_waiting(self, thread_id):
        pending = self.store.tool_calls(thread_id, status="pending")
        return sorted({c["message_id"] for c in pending})


def _turn_has_photo(messages):
    """Whether the message that started the current turn had a photo: the
    last user message that isn't only tool results."""
    for message in reversed(messages):
        content = message["content"]
        if message["role"] != "user":
            continue
        if isinstance(content, str):
            return False
        if any(b.get("type") != "tool_result" for b in content):
            return any(b.get("type") == "image" for b in content)
    return False


def _text_of(content):
    return "\n".join(b["text"] for b in content if b.get("type") == "text").strip()
