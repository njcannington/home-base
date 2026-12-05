from .. import family_calendar

NAME = "remove_calendar_event"
DESCRIPTION = ("Take an event off the family calendar (and Google Calendar, when it's set up), "
               "by its event_id from list_calendar or read_schedule_file. A parent approves first.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {"event_id": {"type": "integer"}},
    "required": ["event_id"],
}


def run(ctx, event_id):
    if not isinstance(event_id, int) or isinstance(event_id, bool):
        raise ValueError("event_id must be a number")
    return "Removed " + family_calendar.remove(ctx.store, event_id, calendar=ctx.calendar) + "."
