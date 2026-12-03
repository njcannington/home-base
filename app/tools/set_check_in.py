from ..scheduler import describe, parse_days, parse_time

NAME = "set_check_in"
DESCRIPTION = (
    "Schedule a message you send this person first, like a morning brief or a homework "
    "nudge, as a notification on their phone, iPad or watch. Only for the person you're "
    "talking to.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "Short name, e.g. 'Morning brief'."},
        "time": {"type": "string", "description": "Home time, e.g. '7:00', '4pm'."},
        "days": {"type": "string",
                 "description": "'weekdays', 'weekends', 'every day', 'mon-thu' or 'mon,wed,fri'."},
        "what": {"type": "string",
                 "description": "What to write each time, in their words, e.g. 'say good "
                                "morning and tell me if there's a dinner vote'."},
    },
    "required": ["name", "time", "days", "what"],
}


def run(ctx, name, time, days, what):
    schedule_id = ctx.store.add_schedule(ctx.user["id"], name.strip()[:60], parse_time(time),
                                         parse_days(days), what.strip()[:1000], ctx.user["id"])
    return f"Scheduled check-in {schedule_id}: {describe(ctx.store.get_schedule(schedule_id))}."
