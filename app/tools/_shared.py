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


def sales(ctx):
    """Today's Kroger sales: groceries.toml's sale_terms plus the main
    ingredients of the go-to meals (meals.watch_terms). Searched once a day;
    a go-to meal added later in the day only searches what's new."""
    client = kroger(ctx)
    day = today(ctx).isoformat()
    sale_terms = meals.load_settings()["sale_terms"]
    wanted = sale_terms + meals.watch_terms(ctx.store.list_go_to_meals(), sale_terms)
    saved = ctx.store.cached_sales(day, client.location_id) or {"terms": [], "items": []}
    searched = {t.lower() for t in saved["terms"]}
    missing = list(dict.fromkeys(t for t in wanted if t.lower() not in searched))
    if not missing:
        return saved["items"]
    found = {i["product_id"]: i for i in saved["items"]}
    for item in client.sales(missing):
        found.setdefault(item["product_id"], item)
    items = sorted(found.values(), key=lambda i: (-i["percent_off"], i["name"]))
    ctx.store.save_sales(day, client.location_id, saved["terms"] + missing, items)
    return items
