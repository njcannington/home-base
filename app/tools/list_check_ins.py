import json

from ..scheduler import describe

NAME = "list_check_ins"
DESCRIPTION = ("List the check-ins this person gets from you on a schedule (like a morning "
               "brief), with each one's number, as JSON.")
INPUT_SCHEMA = {"type": "object", "properties": {}}


def run(ctx):
    rows = ctx.store.schedules(user_id=ctx.user["id"])
    if not rows:
        return "They don't have any check-ins yet."
    return json.dumps([{"number": s["id"], "check_in": describe(s), "what": s["prompt"]}
                       for s in rows])
