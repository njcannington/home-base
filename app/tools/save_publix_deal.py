from datetime import date, timedelta

from . import _shared

NAME = "save_publix_deal"
DESCRIPTION = ("Save a Publix deal someone in the family found, e.g. Hormel bacon BOGO through "
               "Tuesday. The dinner plan uses it like a sale, and dinners that use it put that "
               "item on the Publix list. Saving the same item again replaces its deal. Without "
               "an end date it's kept for a week (Publix's weekly ad). Ended deals drop off.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "item": {"type": "string", "description": "What's on sale, e.g. 'Hormel bacon'."},
        "deal": {"type": "string",
                 "description": "The deal in their words, e.g. 'BOGO', '$2.99/lb', '2 for $5'."},
        "ends_on": {"type": "string",
                    "description": "Last day it's good, YYYY-MM-DD. Work out the date from "
                                   "'through Tuesday'; leave out if they didn't say."},
    },
    "required": ["item", "deal"],
}
DEFAULT_DAYS = 6   # a week, counting today


def run(ctx, item, deal, ends_on=None):
    item, deal = item.strip(), deal.strip()
    if not item or not deal:
        raise ValueError("give the item and the deal")
    today = _shared.today(ctx)
    if ends_on:
        try:
            end = date.fromisoformat(ends_on.strip())
        except ValueError:
            raise ValueError("ends_on must be a date like 2026-12-08")
        if end < today:
            raise ValueError(f"that deal ended on {end.isoformat()}")
        if end > today + timedelta(days=60):
            raise ValueError("that end date is more than two months out; check it")
        said = True
    else:
        end, said = today + timedelta(days=DEFAULT_DAYS), False
    replaced = ctx.store.save_deal("publix", item, deal, end.isoformat(), ctx.user["id"],
                                   today.isoformat())
    verb = "Updated" if replaced else "Saved"
    until = f"through {end.isoformat()}" + ("" if said else " (a week, since no end date was given)")
    return f"{verb} the Publix deal: {item}, {deal}, {until}."
