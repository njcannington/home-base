# Setting up Home Base on the mini PC

This gets the Home Base web app running on the Ubuntu mini PC, restarting
by itself after a reboot, and reachable from your phone over Tailscale.
It takes about 15 minutes. The app is light: the N95 with 8 GB is plenty,
since the models run at Anthropic and OpenRouter, not on the box.

## 1. Get the code and run the setup script

On the mini PC, in a terminal:

    cd ~/code/home-base          # or wherever you cloned it
    git pull
    ./scripts/setup.sh

The script checks Python (3.10 or newer), installs the Python packages
into `.venv/`, makes `.env` from `.env.example`, runs the offline tests,
and installs a `home-base` service that starts the app and brings it back
after a crash or a reboot. It asks for your password once or twice (for
`python3-venv` if it's missing, and to let the service run without you
logged in). It's safe to run again any time; it keeps your `.env` and data.

## 2. Put your keys in `.env`

    nano .env

Fill in the values after the `=`, with no quotes or spaces:

- `ANTHROPIC_API_KEY`: Claude (Haiku, Sonnet, Opus) and the router.
- `OPENROUTER_API_KEY`: DeepSeek V4 Flash on US-hosted providers.
- `OPENAI_API_KEY`: not used yet (image generation later).

A key you leave empty takes that provider's models out completely, so
nothing is sent there. `.env` is only readable by you and is never
committed. Then start the app:

    systemctl --user restart home-base
    systemctl --user status home-base      # should say "active (running)"

## 3. Add the family

    .venv/bin/python -m app.users add Nic --parent    # asks for a password
    .venv/bin/python -m app.users add Molly --parent
    .venv/bin/python -m app.users add Hudson          # kids: no --parent
    .venv/bin/python -m app.users list

Run `add` again for someone to reset their password.

## 4. Tailscale, so your phone can reach it

On the mini PC:

    curl -fsSL https://tailscale.com/install.sh | sh
    sudo tailscale up            # opens a sign-in link; use your Tailscale account

On your iPhone: install Tailscale from the App Store and sign in with the
same account. Turn it on.

Find the mini PC's name with `tailscale status` (the first line). With
Tailscale on, open this on your phone:

    http://<mini-pc-name>:8000

Sign in with the name and password from step 3. Add it to your home
screen from Safari's share menu so it opens like an app.

The app also answers on your home Wi-Fi at the mini PC's local address.
To allow only Tailscale and this computer, see "HTTPS" below.

### HTTPS (optional, recommended once it works)

Tailscale can put the app behind https at a `.ts.net` address that only
your devices can reach:

    sudo tailscale serve --bg 8000

The first time, Tailscale may ask you to turn on HTTPS certificates in its
admin page; follow its link. `tailscale serve status` shows the address.
Then, in `.env`:

    HOME_BASE_HOST=127.0.0.1         # only Tailscale (and this computer) reach it
    HOME_BASE_SECURE_COOKIE=1        # sign-in cookie only sent over https

and `systemctl --user restart home-base`.

## 5. Kroger, for the dinner plan (optional)

Home Base reads Kroger's prices and sales at your store to suggest dinners
around what's marked down. It only reads products: it can't see your Kroger
account, touch your cart or order anything. Skip this and everything else
still works.

1. Make a free developer account at developer.kroger.com and sign in.
2. Register an app. Any name works ("Home Base"). If it asks for a
   redirect URL, `http://localhost:8000` is fine (nothing uses it yet); if
   it asks which APIs, pick Products and Locations. Read and accept Kroger's
   terms there yourself.
3. Kroger shows a client id and a client secret. Add them to `.env`. If
   your `.env` was made before this step, add these lines yourself (the
   setup script keeps your existing `.env`):

       KROGER_CLIENT_ID=your-client-id
       KROGER_CLIENT_SECRET=your-client-secret
       KROGER_LOCATION_ID=

4. Find your store's id and put it after `KROGER_LOCATION_ID=`:

       .venv/bin/python -m app.kroger stores 31324     # your ZIP code

   Each line starts with the store id, then the name and address. Pick the
   one you pick up from.

5. Check it works, then restart:

       .venv/bin/python -m app.kroger sales            # this week's markdowns
       .venv/bin/python -m app.kroger price "salmon"
       systemctl --user restart home-base

What gets checked for sales, and which pickup covers which dinners, is in
`app/groceries.toml`: by default a Monday pickup covers Monday to Thursday
dinners and a Friday pickup covers the weekend. Add a `wednesday` line to
split the week three ways.

## 6. Click through a chat

Try these, in order, and check each reply makes sense:

1. "add milk, eggs and two loaves of bread" (should use Haiku, no router call)
2. "what's on the list?"
3. "what's a good substitute for buttermilk?" (a general question: the
   router may send it to DeepSeek)
4. "plan three easy dinners this week and add what I need" (should go to
   Sonnet or bigger)
5. "clear the list" (should show Approve / Decline)
6. Sign in as a kid and ask to clear the list; it should wait for a parent.
7. With Kroger set up: "what's on sale at Kroger?", then "plan this week's
   dinners around the sales". Vote by number ("1, 3 and 4"), sign in as
   someone else and vote, then as a parent say "lock in 1, 3 and 4" and
   "what's on the list?". The list should hold only those dinners'
   ingredients, grouped by pickup. Say "we have rice and olive oil" before
   locking in, and they should be left off.

Then see which model answered each one:

    .venv/bin/python -m app.routes
    .venv/bin/python -m app.routes --escalated   # turns that had to move up

## Day to day

    systemctl --user status home-base
    systemctl --user restart home-base       # after a git pull or a .env change
    journalctl --user -u home-base -f        # live logs

To update: `git pull`, then `./scripts/setup.sh` (it refreshes packages and
the service).

If it won't start, `journalctl --user -u home-base -n 30` shows why. "No
model can be used" means `.env` has no Anthropic or OpenRouter key.

## Changing models

`app/models.toml` lists the models, cheapest first, and which one does
what. Edit a model's `use_for` line to change what the router sends there,
or the `rules` line to change where obvious list jobs go. Restart the
service after editing.
