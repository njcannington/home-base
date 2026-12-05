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

## 6. Apple push notifications, for the app (optional)

This is what lets Sidney message each of you first: a morning brief, a
homework nudge, a parent's "Hudson asked to clear the list" with Approve
and Decline on the notification. It needs the Home Base app on your
phones, iPads and watch (`ios/README.md`, which comes with the app). Skip it and the web chat works
as before.

### Make the push key (once, at developer.apple.com)

1. Sign in at developer.apple.com, then Account > Certificates, IDs &
   Profiles > Keys, and press +.
2. Name it "Home Base push", tick **Apple Push Notifications service
   (APNs)**, and if it asks, choose **Sandbox & Production**. Continue,
   then Register.
3. Download the `.p8` file. Apple lets you download it only once, so keep
   a copy somewhere safe (a password manager is good). Note the **Key ID**
   on that page.
4. Your **Team ID** is under Account > Membership details.

One key works for every app on your account, so you'll never need another.

### Put it on the mini PC

Copy the `.p8` file into the repo's `data/` folder on the mini PC (it's
never committed), e.g. from your Mac:

    scp ~/Downloads/AuthKey_ABC123DEFG.p8 <mini-pc-name>:code/home-base/data/

Then on the mini PC:

    chmod 600 data/AuthKey_*.p8
    nano .env

and fill in (add the lines if your `.env` is older than this step):

    APNS_KEY_FILE=data/AuthKey_ABC123DEFG.p8
    APNS_KEY_ID=ABC123DEFG
    APNS_TEAM_ID=XYZ987TEAM
    APNS_BUNDLE_ID=com.cannington.homebase

`APNS_BUNDLE_ID` is the app's bundle id, the same one as in
`ios/project.yml` (the watch app's id starts with it). Then:

    ./scripts/setup.sh                       # picks up the new packages
    .venv/bin/python -m app.push status      # "Push is set up." and who has devices

Once someone has signed in on the app and allowed notifications, they're
listed with their devices, and you can try it:

    .venv/bin/python -m app.push test Nic "Hi from Sidney"

### The app has to reach the server over https

The app only talks https, so use Tailscale's https address (see "HTTPS"
above): `sudo tailscale serve --bg 8000`, then sign in on the app with
the `https://<mini-pc-name>.<your-tailnet>.ts.net` address that
`tailscale serve status` shows. Every phone and iPad needs Tailscale
installed and on, signed in to your tailnet.

Notifications themselves come from Apple, so they arrive anywhere, even
with Tailscale off. Only opening a chat or tapping Approve needs Tailscale.
Apple Watch can't run Tailscale: the watch gets notifications anywhere,
but to open a chat from the watch it needs the server reachable without
Tailscale. More on that in `ios/README.md`.

## 7. Check-ins (Sidney messages you first)

Each person can have check-ins: a message Sidney writes at a set time on
set days, sent as a notification that opens a new chat. Anyone can set
their own by asking Sidney ("send me a morning brief every weekday at 7",
"what check-ins do I have?", "stop the homework one"). For someone else,
use the mini PC:

    .venv/bin/python -m app.scheduler add Nic "Morning brief" 7:00 weekdays
    .venv/bin/python -m app.scheduler add Hudson "Homework nudge" 4pm mon-thu "Ask what's due tomorrow and offer to help"
    .venv/bin/python -m app.scheduler list
    .venv/bin/python -m app.scheduler run 1      # send it right now, to try it
    .venv/bin/python -m app.scheduler off 1      # pause (on 1 to resume)
    .venv/bin/python -m app.scheduler remove 1

Leave out the last part and it's a plain morning brief. Times are home
time (`HOME_BASE_TZ`, Eastern by default). If the mini PC was off at 7:00,
a 7:00 check-in still goes out when it's back up, until 9:00; after that it
waits for the next day.

During a check-in Sidney only looks things up (the dinner vote, the
grocery list); it can't add, remove or order anything, since nobody's
there to ask. It offers instead, and you can reply. Without push set up,
check-ins still happen; they just show up as new chats with no
notification. Sidney knows the grocery list, the dinner plan and, once
section 8 is set up, homework; the calendar comes with its skill.

## 8. Homework, from PowerSchool's emails (optional)

PowerSchool emails a summary report and a report per class. Sidney gets
those in its own Gmail, and the mini PC reads that mailbox every hour,
read-only (nothing is marked read, moved or deleted). Only mail from the
school's PowerSchool address (`HOMEWORK_SENDERS`) is read, and only the
report lines in it.

### Make Sidney's Gmail (once)

1. Make a new Gmail account for Sidney (a new account, not an alias of
   yours).
2. Turn on 2-Step Verification for it (Google Account > Security), then
   make an app password at myaccount.google.com/apppasswords, named
   "Home Base". Google shows 16 letters once; copy them.
3. In PowerSchool's parent portal (Email Notifications), add Sidney's
   Gmail under "Additional Email Addresses", with the summary and the
   detailed assignment reports, daily, for all students. Or keep them
   coming to your Gmail and add a filter there that forwards mail from
   the school's PowerSchool address to Sidney's Gmail (Gmail asks
   Sidney's inbox to confirm the forwarding first).

### Put it on the mini PC

In `.env`:

    HOMEWORK_MAIL_USER=sidney.example@gmail.com
    HOMEWORK_MAIL_PASSWORD=abcdefghijklmnop
    HOMEWORK_SENDERS=powerschool@yourdistrict.k12.ga.us

`HOMEWORK_SENDERS` is the address on the From line of a PowerSchool
report (several can be comma-separated). It lives only in `.env`, so the
school isn't named in the code.

Then:

    systemctl --user restart home-base
    .venv/bin/python -m app.homework fetch       # read school mail now
    .venv/bin/python -m app.homework show        # what Sidney sees, per kid

`fetch` lists each school mail it found. Nothing found usually means
`HOMEWORK_SENDERS` doesn't match the From line exactly. Before the mailbox is set up, you can try it with a
report saved from your own Gmail (Download message, an `.eml` file) or
pasted into a `.txt` file:

    .venv/bin/python -m app.homework import report.eml

A kid's Home Base account is matched to PowerSchool by first name ("Nolan"
sees "Nolan C." in the reports). Kids see only their own homework; parents see everyone's.

### Check-ins and tone

    .venv/bin/python -m app.homework add-note Nic            # 8 PM, sun-thu
    .venv/bin/python -m app.homework add-nudge Nolan 4pm mon-thu
    .venv/bin/python -m app.homework tone Nolan "short and upbeat, sports examples"

The parent note gives each kid's new scores, anything missing and what's
due in the next two days. The kid's check-in says what's due tomorrow and
offers help. A parent can also set a kid's tone by telling Sidney ("keep
it short with Nolan"). In a chat, a kid can send a photo of a worksheet and
Sidney works through it with them, with hints and questions, never the
answers.

What Sidney can't see: assignments a teacher keeps only in Google
Classroom or sends by email, and anything newer than the last report.

## 9. Click through a chat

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

8. "send me a check-in every day at 7 with what's for dinner", then
   `.venv/bin/python -m app.scheduler list` and `run` its number.
9. With homework set up: "what's missing for Nolan?" as a parent, then
   sign in as Nolan, send a worksheet photo and say "help me with this".
   Sidney should ask questions and give hints, not answers.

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
