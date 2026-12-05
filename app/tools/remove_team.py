NAME = "remove_team"
DESCRIPTION = "Forget that a family member is on a team (the season's over, they switched)."
INPUT_SCHEMA = {
    "type": "object",
    "properties": {"who": {"type": "string"}, "team": {"type": "string"}},
    "required": ["who", "team"],
}


def run(ctx, who, team):
    if ctx.store.remove_team(who.strip(), team.strip()):
        return f"Removed {who}: {team}. Games already on the calendar stay there."
    return f"{who} wasn't saved on {team}."
