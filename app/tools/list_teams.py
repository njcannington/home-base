import json

NAME = "list_teams"
DESCRIPTION = "List the teams saved for the family (who plays on which team), as JSON."
INPUT_SCHEMA = {"type": "object", "properties": {}}


def run(ctx):
    teams = ctx.store.list_teams()
    return json.dumps(teams) if teams else "No teams saved yet."
