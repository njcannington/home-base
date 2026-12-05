import json

from .. import homework
from ._homework import students_for, today

NAME = "homework_scores"
DESCRIPTION = (
    "A kid's scores from PowerSchool, as JSON: recent_scores (last `days` days), low_scores "
    "(under 80%), weak_spots (topics, from the part of a title before the colon, that "
    "average under 85% or have a score under 80%), and class grades. Use it for 'how's he "
    "doing', what to study, or what to practice in tutoring. A kid only sees their own.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "student": {"type": "string",
                    "description": "First name, or 'everyone' (parents). Leave out for yourself."},
        "course": {"type": "string", "description": "One class, by its name in PowerSchool."},
        "days": {"type": "integer", "description": "How far back recent_scores go. Default 30."},
    },
}


def run(ctx, student=None, course=None, days=30):
    try:
        names = students_for(ctx, student)
    except ValueError as err:
        return str(err)
    days = max(1, min(int(days or 30), 365))
    found = [homework.scores(ctx.store, name, today(ctx), days, course) for name in names]
    return json.dumps(found if len(found) > 1 else found[0])
