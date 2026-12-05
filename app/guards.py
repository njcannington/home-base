"""Guards: what each tool may do on its own, call limits, and an input screen.

Every tool gets one tag:

    READ            only looks at things            runs right away
    SAFE            changes something small, at home runs right away
    NEEDS_APPROVAL  acts outward or can't be undone  waits for a yes

A tool missing from ACCESS is treated as NEEDS_APPROVAL, so a new tool can't
quietly act on its own. Tag it here when you add it.
"""

READ = "read"
SAFE = "safe"
NEEDS_APPROVAL = "needs_approval"

ACCESS = {
    # Shows the person a pick-from-a-list form; changes nothing.
    "offer_choices": READ,
    # Reads one public web page (app/webpage.py): GET only, no sign-in, and
    # never this computer or the home network.
    "fetch_web_page": READ,
    "list_groceries": READ,
    "add_grocery_item": SAFE,
    "remove_grocery_item": SAFE,
    # Wipes the whole list and can't be undone, so it asks first.
    "clear_groceries": NEEDS_APPROVAL,
    # Weekly dinner plan. Kroger is only read (prices and sales); nothing
    # here orders, pays or touches a Kroger cart.
    "kroger_sales": READ,
    "kroger_price": READ,
    "show_dinner_vote": READ,
    "propose_dinners": SAFE,
    "vote_dinners": SAFE,
    "choose_dinners": SAFE,      # parents only; adds to the home list, easy to undo
    # Pantry: notes about what's at home. A photo adds and updates items but
    # never takes any off: what a photo didn't show is only listed, and an
    # item comes off when someone says it's gone (remove_pantry_item).
    "list_pantry": READ,
    "add_pantry_item": SAFE,
    "remove_pantry_item": SAFE,
    "save_pantry_photo": SAFE,
    # Go-to meals: anyone in the family adds and edits them; taking one off
    # loses its ingredients and how-to, so it asks first.
    "list_go_to_meals": READ,
    "go_to_meals_on_sale": READ,
    "save_go_to_meal": SAFE,
    "remove_go_to_meal": NEEDS_APPROVAL,
    # Publix deals the family found: notes at home, easy to redo.
    "list_publix_deals": READ,
    "save_publix_deal": SAFE,
    "remove_publix_deal": SAFE,
    # Calendar (family_calendar.py). Reading a schedule file and saving
    # which team someone is on stay at home. Adding or taking events off
    # writes to the family's Google Calendar, which everyone sees, so a
    # parent approves it (a kid's request waits for a parent).
    "read_schedule_file": READ,
    "list_calendar": READ,
    "list_teams": READ,
    "save_team": SAFE,
    "remove_team": SAFE,
    "add_calendar_events": NEEDS_APPROVAL,
    "remove_calendar_event": NEEDS_APPROVAL,
    # Check-ins: only the person's own, and easy to undo.
    "list_check_ins": READ,
    "set_check_in": SAFE,
    "remove_check_in": SAFE,
}

MAX_STEPS = 10           # model calls per turn, so a confused model can't loop forever
MAX_TOOL_CALLS = 25      # tool calls per turn
MAX_MESSAGE_CHARS = 4000


class Rejected(ValueError):
    """A message the agent won't take. The text is safe to show the user."""


def can_decide(user, owner):
    """Who may approve a call made in `owner`'s conversation: parents approve
    their own, and any parent approves a kid's. Kids don't approve."""
    if owner["role"] == "kid":
        return user["role"] == "parent"
    return user["id"] == owner["id"]


def access_for(tool_name):
    return ACCESS.get(tool_name, NEEDS_APPROVAL)


def screen_message(text, photos=0):
    """Return the cleaned message, or raise Rejected. A message with a photo
    or a file (`photos` counts both) may have no words."""
    text = (text or "").strip()
    if not text and not photos:
        raise Rejected("Type a message first.")
    if len(text) > MAX_MESSAGE_CHARS:
        raise Rejected(f"That's too long. Keep it under {MAX_MESSAGE_CHARS} characters.")
    return text
