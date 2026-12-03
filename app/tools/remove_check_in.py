NAME = "remove_check_in"
DESCRIPTION = "Stop one of this person's scheduled check-ins, by its number from list_check_ins."
INPUT_SCHEMA = {
    "type": "object",
    "properties": {"number": {"type": "integer"}},
    "required": ["number"],
}


def run(ctx, number):
    number = int(number)
    if ctx.store.remove_schedule(number, user_id=ctx.user["id"]):
        return f"Removed check-in {number}."
    return f"They don't have a check-in {number}."
