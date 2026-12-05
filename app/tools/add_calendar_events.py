"""Add events to the family calendar (and Google Calendar, when it's set up)."""

import json

from .. import family_calendar

NAME = "add_calendar_events"
DESCRIPTION = (
    "Add events to the family calendar, and to the family's Google Calendar when it's set up. "
    "A parent approves first. For games from read_schedule_file, pass its events exactly as "
    "they came (keep each one's key, so a game is updated rather than added twice). For other "
    "events, give a title, day and start (and end if known). Games already there are skipped, "
    "including ones somebody put in Google Calendar by hand.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "events": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "day": {"type": "string", "description": "YYYY-MM-DD"},
                    "start": {"type": "string", "description": "HH:MM, 24-hour, home time. "
                                                               "Leave out for all day."},
                    "end": {"type": "string", "description": "HH:MM, 24-hour"},
                    "location": {"type": "string"},
                    "notes": {"type": "string"},
                    "who": {"type": "string", "description": "Whose event, if one person's."},
                    "team": {"type": "string"},
                    "key": {"type": "string",
                            "description": "From read_schedule_file; leave out otherwise."},
                },
                "required": ["title", "day"],
            },
        },
    },
    "required": ["events"],
}


def run(ctx, events):
    if not isinstance(events, list) or not events:
        raise ValueError("events must be a list")
    if len(events) > family_calendar.MAX_EVENTS:
        raise ValueError(f"at most {family_calendar.MAX_EVENTS} events at a time")
    return json.dumps(family_calendar.add(ctx.store, events, ctx.user["id"],
                                          calendar=ctx.calendar))
