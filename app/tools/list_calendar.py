"""What's on the family calendar, with homework due dates beside it."""

import json
from datetime import date, timedelta

from .. import family_calendar
from ._shared import today

NAME = "list_calendar"
DESCRIPTION = (
    "What's on the family calendar for some days (games, practices, events), with homework "
    "due in those days from the homework skill, as JSON. Defaults to the next 7 days from "
    "today. `who` keeps one person's events plus the whole family's.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "first_day": {"type": "string", "description": "YYYY-MM-DD; today if left out."},
        "days": {"type": "integer", "description": "How many days, 1 to 60."},
        "who": {"type": "string"},
    },
}


def run(ctx, first_day=None, days=7, who=None):
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 60:
        raise ValueError("days must be 1 to 60")
    start = date.fromisoformat(first_day) if first_day else today(ctx)
    last = (start + timedelta(days=days - 1)).isoformat()
    events = ctx.store.calendar_events(start.isoformat(), last, who=who)
    homework = family_calendar.homework_due(ctx.store, start.isoformat(), last, who)
    return json.dumps({
        "from": start.isoformat(), "to": last,
        "events": [{"event_id": e["id"], "when": family_calendar.describe(e), "who": e["who"]}
                   for e in events],
        "homework_due": homework})
