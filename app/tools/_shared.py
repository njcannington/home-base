"""Helpers the meal-plan tools share. Not a tool (the name starts with "_")."""

from datetime import date

from .. import meals
from ..kroger import Kroger

_client = None


def kroger(ctx):
    """The Kroger client: the one the agent was given (tests), or one made
    from .env the first time it's needed. Raises kroger.NotSetUp with what to
    set when the keys are missing, which the agent passes on."""
    global _client
    if ctx.kroger is not None:
        return ctx.kroger
    if _client is None:
        _client = Kroger.from_env()
    return _client


def today(ctx):
    return ctx.today or date.today()


def plan_week(ctx):
    return meals.week_of(today(ctx)).isoformat()


def number_list(value, name):
    """A list of whole numbers from the model, or ValueError saying what's wrong."""
    if not isinstance(value, list) or not value:
        raise ValueError(f"{name} must be a list of numbers")
    if not all(isinstance(n, int) and not isinstance(n, bool) for n in value):
        raise ValueError(f"{name} must be whole numbers")
    return value
