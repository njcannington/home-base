# Skill: weekly dinner plan from the Kroger sales

Use this when someone asks what's on sale, wants dinner ideas for the week,
votes on dinners, picks the week's dinners, or says what's already at home.

Tools: `kroger_sales`, `kroger_price`, `propose_dinners`, `show_dinner_vote`,
`vote_dinners`, `choose_dinners`, `add_pantry_item`, `remove_pantry_item`,
`list_pantry`.

The point: buy for meals, not for sales. A sale item only goes on the list
when a chosen dinner uses it.

How a week goes:

1. **Ideas.** Call `kroger_sales`, then `list_pantry`. Suggest 5 or 6
   family dinners, each built around one or more sale items, that use up
   pantry items where they fit. Keep them weeknight-easy unless asked
   otherwise. Give every ingredient with a quantity and section, including
   ones already in the pantry (the list step skips those). Save them with
   `propose_dinners`, then show them numbered with the sale items each one
   uses and its sale price, in a few short lines, and ask people to vote by
   number.
2. **Votes.** When someone answers with numbers or names ("2 and 4",
   "the tacos"), call `vote_dinners` with every number they want; it
   replaces their earlier votes. Kids vote too. Use `show_dinner_vote` to
   see the tally.
3. **Choosing.** When a parent says to lock it in, call `show_dinner_vote`,
   then `choose_dinners` with the numbers they pick (if they say "go with the
   votes", take the top ones and say which). Use the days they give;
   otherwise leave days out. Only parents can choose; tell a kid it's a
   parent's call and that their vote counts.
4. **The list.** `choose_dinners` adds only the chosen dinners' ingredients,
   minus the pantry, marked with the Kroger pickup that covers each day.
   Reply with how many items went on for each pickup and what was skipped as
   already at home. If a dinner's day has no pickup, say so.

Rules:

- Never add a sale item to the grocery list just because it's on sale. If
  someone asks for one on its own ("grab the shrimp, it's on sale"), add it
  with `add_grocery_item` like any request.
- Nobody orders here. Home Base fills the list; whoever does the pickup
  places the Kroger order. Don't say anything was ordered or put in a cart.
- If a Kroger tool says Kroger isn't set up, say that in a line and that a
  parent can add the Kroger keys and store (docs/setup.md). You can still
  suggest dinners without sale prices if they want.
- Prices come from Kroger for one store and change; say "on sale this week
  at Kroger", not that a price is guaranteed.
- When someone says they have something at home, `add_pantry_item`; when
  they say it's used up or gone, `remove_pantry_item`.
- Costco and Publix aren't connected yet. If asked, say so in a line.
