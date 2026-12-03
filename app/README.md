# Home Base agent (web)

A family agent with a chat page. Each family member signs in, their
conversations are saved and can be reopened, and anything that acts outward
waits for an Approve tap. Its first skill is the grocery list.

## Files

- `server.py`: the web app. Serves the page, login, saved threads, and
  `POST /api/chat`, which streams the reply.
- `agent.py`: the loop (model, run tools, repeat), hand-written. Pauses a
  turn when a tool needs a yes and resumes it on approval.
- `model.py`: the one file that knows the provider, models, key and fallback.
- `router.py`: picks which model answers each turn (see "How a message is
  routed"); its prompt is `prompts/router.md`.
- `routes.py`: shows the routing log.
- `guards.py`: each tool tagged `read`, `safe` or `needs_approval`; call
  limits; the input screen.
- `store.py`: SQLite: users, login sessions, threads, messages, tool calls
  waiting on approval, the grocery list.
- `tools/`: one file per tool (the function plus its description and schema).
- `prompts/prompt.md`: who the agent is.
- `skills/*.md`: one playbook per kind of request; all are added to the prompt.
- `users.py`: add family members from the command line.
- `../web/`: the chat page (plain HTML, CSS and JavaScript, no build step).

## Run it locally

From the repo root:

    python3 -m venv .venv && . .venv/bin/activate
    pip install -r app/requirements.txt
    python3 -m app.users add Nic --parent   # asks for a password
    export ANTHROPIC_API_KEY=sk-ant-...
    python3 -m app.server

Open http://127.0.0.1:8000 and sign in. To use it from your phone over
Tailscale or your home network, run `python3 -m app.server --host 0.0.0.0`
and open `http://<mini-pc-address>:8000`.

Try "add milk, eggs and two loaves of bread", then "clear the list" to see
an approval.

Tests run offline with a stand-in model, no key needed:

    python3 -m unittest tests.test_app

## How approvals work

When the model asks for a tool tagged `needs_approval`, the call is saved
with its exact inputs and the turn stops. The page shows Approve and Decline.
Approving runs exactly that saved call (the model isn't asked again), adds
the result to the conversation and resumes the turn, even from a different
request or after a restart. Declining tells the model it wasn't done. If you
send a new message instead, waiting calls are declined.

Right now only `clear_groceries` needs approval; adding and removing items
run straight away.

Parents approve their own requests. A kid's request waits for any parent:
it shows under "Waiting for you" in a parent's sidebar, with who asked and
what it would do, and the kid sees it as waiting. Approving runs it as the
kid and the reply lands in the kid's conversation. Parents don't see the
rest of a kid's chat.

## How a message is routed

Each new message is routed once, and the whole turn (tool calls included)
runs on that model:

1. Rules first. Obvious small jobs ("add milk", "take eggs off the list",
   "what's on the list", "thanks") go straight to the small model with no
   router call.
2. Anything else goes to the router, Claude Haiku 5.5, which reads the
   message plus the last few lines of the conversation and picks small,
   medium or large. If the router fails or times out, the turn uses medium.

| Tier   | Model             | Price per million tokens (in / out) |
|--------|-------------------|-------------------------------------|
| small  | Claude Haiku 5.5  | $0.10 / $0.50                       |
| medium | Claude Sonnet 5.5 | $2 / $10                            |
| large  | Claude Opus 5.5   | $4 / $20                            |

After each reply, a check looks for a reply that isn't usable: a refusal,
a reply cut off at the length limit, a call to a tool that doesn't exist or
with bad inputs, an empty answer, or saying something was added or removed
when no tool ran. If one shows, that reply is thrown away before anything
is saved or run, the page drops its text, and the same step is asked again
one tier up (at most small to medium to large). Haiku has no server-side
fallback on a refusal, so this is also how a Haiku refusal gets retried.

A turn that resumes after an approval stays on the model it was on.
Routing only picks the model: every tool call goes through `guards.py`
the same way, so a turn on Haiku still waits for Approve where it should.

Every pick and every move up is saved in the database. To read it:

    python3 -m app.routes               # the latest 30 picks
    python3 -m app.routes --escalated   # only turns that had to move up

A turn that keeps moving up from small, or a pick that should have gone
bigger, is a misroute: adjust `prompts/router.md` or the rules in
`router.py`.

## Sign-in

Each family member has a name, a password (scrypt-hashed) and a role,
parent or kid. Signing in sets
an HttpOnly, SameSite=Strict cookie that lasts 30 days. Everyone sees only
their own conversations; the grocery list is shared. There's no sign-up
page: add people with `python3 -m app.users add <name>` (kids) or
`python3 -m app.users add <name> --parent`. Run it again to reset a password
or change a role.

## Settings

- `HOME_BASE_ROUTING=off`: skip routing and run every turn on the large model
- `HOME_BASE_MODEL_SMALL`, `HOME_BASE_MODEL_MEDIUM`, `HOME_BASE_MODEL_LARGE`:
  the model for each tier (defaults above; `HOME_BASE_MODEL` still sets
  the large one)
- `HOME_BASE_ROUTER_MODEL`: the router (default `claude-haiku-5-5`)
- `HOME_BASE_EFFORT`: `low` (default) up to `max`, for every tier; higher
  thinks harder and costs more
- `HOME_BASE_DB`: the SQLite file (default `data/home-base.db`, not committed)
- `HOME_BASE_SECURE_COOKIE=1`: once it's served over https

## Adding things

- New skill: drop a Markdown file in `skills/`. No code change.
- New tool: add a file to `tools/` and tag it in `guards.py`. Untagged
  tools need approval, and a test fails until you tag it.
- Different model or provider: change `model.py`.
- New skill that needs a bigger model: say so in `prompts/router.md`.
- Postgres later: rewrite `store.py`; nothing else touches the database.
