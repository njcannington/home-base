NAME = "save_team"
DESCRIPTION = (
    "Remember which team a family member is on, so a league schedule can be cut down to their "
    "games next time. Use the team's name as the schedule writes it, e.g. 'Owls (Grant)'.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "who": {"type": "string", "description": "The family member, e.g. 'Sam'."},
        "team": {"type": "string", "description": "The team, as the schedule writes it."},
        "activity": {"type": "string", "description": "e.g. 'basketball', 'soccer'."},
    },
    "required": ["who", "team"],
}


def run(ctx, who, team, activity=""):
    who, team, activity = who.strip()[:60], team.strip()[:100], activity.strip()[:40]
    if not who or not team:
        raise ValueError("who and team are both needed")
    existed = ctx.store.save_team(who, team, activity, ctx.user["id"])
    what = f"{who}: {team}" + (f" ({activity})" if activity else "")
    return f"{'Updated' if existed else 'Saved'} {what}."
