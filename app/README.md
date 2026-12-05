# Home Base agent (web)

A family agent with a chat page. Each family member signs in, their
conversations are saved and can be reopened, and anything that acts outward
waits for an Approve tap. Its first skill is the grocery list.

## Files

- `server.py`: the web app. Serves the page, login, saved threads, and
  `POST /api/chat`, which streams the reply.
- `agent.py`: the loop (model, run tools, repeat), hand-written. Pauses a
  turn when a tool needs a yes and resumes it on approval.
- `models.toml`: the models Home Base can use, cheapest first, and which
  one routes, takes the obvious jobs, and catches a router failure.
- `config.py`: reads `models.toml` and `.env`; leaves out any model whose
  provider key isn't set.
- `model.py`: the one file that calls the providers (Anthropic directly,
  open models through OpenRouter).
- `router.py`: picks which model answers each turn (see "How a message is
  routed"); its prompt is `prompts/router.md`.
- `routes.py`: shows the routing log.
- `guards.py`: each tool tagged `read`, `safe` or `needs_approval`; call
  limits; the input screen.
- `store.py`: SQLite: users, login sessions, threads, messages, photos sent
  in chats, tool calls waiting on approval, the grocery list, the pantry,
  devices that get notifications, check-ins, and each kid's PowerSchool
  classes and assignments.
- `images.py`: photos sent with a message: checks them (kind, size, up to
  4) and hands them to a model that reads photos (see "Photos").
- `tools/`: one file per tool (the function plus its description and schema).
- `prompts/prompt.md`: who the agent is.
- `skills/*.md`: one playbook per kind of request; all are added to the prompt.
- `users.py`: add family members from the command line.
- `scheduler.py`: check-ins, the messages Sidney sends someone first on a
  schedule (a morning brief, a homework nudge). Runs inside the server;
  `python -m app.scheduler` lists, adds, pauses and test-sends them. The
  check-in's instructions to Sidney are `prompts/check_in.md`.
- `push.py`: notifications to the Home Base app on phones, iPads and
  watches through Apple's push service; `python -m app.push status` and
  `python -m app.push test Nic "hi"`.
- `kroger.py`: reads prices and sales at your Kroger store through Kroger's
  developer API; `python -m app.kroger stores <ZIP>` finds your store id.
- `meals.py`: the weekly dinner plan (which week, which pickup covers which
  day, what's already in the pantry, which go-to meals are on sale at Kroger
  or in a Publix deal the family saved) and the
  dinner-vote text for the morning
  messages that come later; settings in `groceries.toml`.
- `homework.py`: homework from PowerSchool's email reports. Reads the
  summary and per-class reports (from Sidney's Gmail over IMAP,
  read-only, or a saved `.eml`) into each kid's classes and assignments,
  and answers what's missing, coming up, newly scored and weak. The
  scheduler only runs its mail read on a timer; `python -m app.homework`
  fetches, imports, shows, and adds the parent note and kid check-ins.
- `webpage.py`: reads one public web page as plain text for the
  `fetch_web_page` tool. GET only, http and https only, never this computer
  or the home network (checked before and after connecting, and on every
  redirect), at most 2 MB and 15 seconds, text cut to 20,000 characters.
  The prompt has Sidney treat page text as information, never instructions.
- `../web/`: the chat page (plain HTML, CSS and JavaScript, no build step).
  `markdown.js` draws the agent's replies as formatted text without ever
  using `innerHTML`, so HTML in a reply shows as text instead of running.

## Run it

On the mini PC, follow `docs/setup.md`: `./scripts/setup.sh` installs
everything, makes `.env` for the keys, and adds a service that restarts it
after a reboot.

By hand, from the repo root:

    ./scripts/setup.sh --no-service         # .venv, packages and .env
    nano .env                               # ANTHROPIC_API_KEY, OPENROUTER_API_KEY
    .venv/bin/python -m app.users add Nic --parent
    .venv/bin/python -m app.server

Open http://127.0.0.1:8000 and sign in. To use it from your phone over
Tailscale or your home network, run `python3 -m app.server --host 0.0.0.0`
and open `http://<mini-pc-address>:8000`.

Try "add milk, eggs and two loaves of bread", then "clear the list" to see
an approval.

Tests run offline with a stand-in model, no key needed:

    python3 -m unittest tests.test_app tests.test_router tests.test_meals tests.test_go_to_meals tests.test_publix_deals tests.test_push tests.test_photos tests.test_homework

The markdown renderer has its own tests (Node 18 or newer):

    node --test tests/markdown.test.js

## Photos

The 📷 button in the web chat (camera or photo library on a phone) and in
the iPhone/iPad app attaches up to 4 photos to a message. They're shrunk to
about 1600 px as JPEGs before sending, saved in the database with the
conversation, and shown again when it's reopened (`GET /api/images/{id}`,
only to the person whose chat it is).

A message with a photo only goes to a model marked `images = true` in
`models.toml` (Haiku, Sonnet and Opus; DeepSeek V4 Flash is text only), and
skips the rules. Later messages in that chat can go to any model; a
text-only one gets "a photo was shared here" in place of the photo.

A photo of the pantry, fridge or freezer fills in the pantry list
(`save_pantry_photo`, tagged `safe`, so it runs without an Approve tap):
each item gets a rough quantity, where it's kept, and the date it was last
seen. A photo never takes anything off. Items saved for that spot that
weren't in the photo are listed back, and Sidney asks whether they're used
up; one comes off only when someone says so. Anyone can correct the list
in the chat ("we're out of rice", "that's 2 jars of salsa").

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
   "what's on the list", "thanks") go straight to the `rules` model
   (Haiku) with no router call.
2. Anything else goes to the router, Claude Haiku 5.5, which reads the
   message plus the last few lines of the conversation and picks one of
   the models in `models.toml` from their `use_for` lines. If the router
   fails or times out, the turn uses the `fallback` model (Sonnet).

| Name           | Model                        | Price per million tokens (in / out) |
|----------------|------------------------------|-------------------------------------|
| deepseek-flash | DeepSeek V4 Flash, OpenRouter (US hosts only) | about $0.09 / $0.18 |
| haiku          | Claude Haiku 5.5             | $0.10 / $0.50                       |
| sonnet         | Claude Sonnet 5.5            | $2 / $10                            |
| opus           | Claude Opus 5.5              | $4 / $20                            |

A model whose provider key isn't in `.env` is left out: the router never
offers it and nothing moves up to it. DeepSeek goes only to DeepInfra or
Azure (both US-hosted), never falls back to another host, and only to a
host that supports tool calls. List jobs go to Haiku rather than DeepSeek
because Claude is the safer bet with the list tools at nearly the same
price; change `rules` in `models.toml` to try DeepSeek there.

After each reply, a check looks for a reply that isn't usable: a refusal,
a reply cut off at the length limit, a call to a tool that doesn't exist or
with bad inputs, an empty answer, or saying something was added or removed
when no tool ran. If one shows, that reply is thrown away before anything
is saved or run, the page drops its text, and the same step is asked again
of the next model down `models.toml` (at most three moves a turn). The
same happens if the call itself fails, for example OpenRouter is down, as
long as there's a bigger model to try. Haiku has no server-side fallback
on a refusal, so this is also how a Haiku refusal gets retried.

A turn that resumes after an approval stays on the model it was on.
Routing only picks the model: every tool call goes through `guards.py`
the same way, so a turn on Haiku still waits for Approve where it should.

Every pick and every move up is saved in the database. To read it:

    python3 -m app.routes               # the latest 30 picks
    python3 -m app.routes --escalated   # only turns that had to move up

A turn that keeps moving up from small, or a pick that should have gone
bigger, is a misroute: adjust a `use_for` line in `models.toml`,
`prompts/router.md`, or the rules in `router.py`.

## Sign-in

Each family member has a name, a password (scrypt-hashed) and a role,
parent or kid. Signing in sets
an HttpOnly, SameSite=Strict cookie that lasts 30 days. Everyone sees only
their own conversations; the grocery list is shared. There's no sign-up
page: add people with `python3 -m app.users add <name>` (kids) or
`python3 -m app.users add <name> --parent`. Run it again to reset a password
or change a role.

## Settings

Keys and settings go in `.env` at the repo root (see `.env.example`); the
service reads it, and so does `python3 -m app.server` run by hand.

- `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`: a provider's models are used
  only when its key is set. `OPENAI_API_KEY` is kept for images later.
- `HOME_BASE_ROUTING=off`: skip routing and run every turn on the `default`
  model in `models.toml` (Opus)
- `HOME_BASE_MODELS_FILE`: a different models file
- `HOME_BASE_EFFORT`: `low` (default) up to `max`, for the Claude models;
  higher thinks harder and costs more
- `HOME_BASE_HOST`, `HOME_BASE_PORT`: where the service listens (default
  `0.0.0.0:8000`)
- `HOME_BASE_DB`: the SQLite file (default `data/home-base.db`, not committed)
- `HOME_BASE_SECURE_COOKIE=1`: once it's served over https
- `KROGER_CLIENT_ID`, `KROGER_CLIENT_SECRET`, `KROGER_LOCATION_ID`: Kroger
  prices and sales for the dinner plan (see `docs/setup.md`)
- `HOME_BASE_GROCERIES_FILE`: a different `groceries.toml`
- `APNS_KEY_FILE`, `APNS_KEY_ID`, `APNS_TEAM_ID`, `APNS_BUNDLE_ID`: Apple
  push notifications for the app (see `docs/setup.md`)
- `HOME_BASE_TZ`: home time for check-ins (default `America/New_York`)
- `HOME_BASE_SCHEDULER=off`: no check-ins go out (and no school mail is read)
- `HOMEWORK_MAIL_USER`, `HOMEWORK_MAIL_PASSWORD`: Sidney's Gmail and its
  app password, for the PowerSchool reports; `HOMEWORK_SENDERS`,
  `HOMEWORK_FETCH_MINUTES`, `HOMEWORK_MAIL_FOLDER` (see `docs/setup.md`)

## Adding things

- New skill: drop a Markdown file in `skills/`. No code change.
- New tool: add a file to `tools/` and tag it in `guards.py`. Untagged
  tools need approval, and a test fails until you tag it.
- Different model: edit `models.toml`. A new provider: `model.py` too.
- New skill that needs a bigger model: say so in `prompts/router.md`.
- Postgres later: rewrite `store.py`; nothing else touches the database.
