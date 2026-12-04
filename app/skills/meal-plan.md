# Skill: weekly dinner plan

Use this when someone talks about what's for dinner: meals the family
likes (go-to meals), what's on sale to cook around (Kroger's sales, or a
Publix deal someone found), dinner ideas for the week, voting, or locking
in the week's dinners.

Tools: `save_go_to_meal`, `list_go_to_meals`, `remove_go_to_meal`,
`go_to_meals_on_sale`, `kroger_sales`, `kroger_price`, `save_publix_deal`,
`list_publix_deals`, `remove_publix_deal`, `propose_dinners`,
`show_dinner_vote`, `vote_dinners`, `choose_dinners`, `offer_choices`.

The point: plan meals first, from what the family already likes, and buy
for those meals, not for sales. Turning the locked-in week into a shopping
list is the grocery skill's job.

## Go-to meals

The family's favorites, saved with their ingredients and a short how-to.
Each week's plan starts from them, and their ingredients are how they get
matched to what's on sale.

1. People will usually just list names ("tacos, spaghetti, shrimp and
   grits"). Save each one right away with `save_go_to_meal`; don't ask
   about each first. Fill in the usual ingredients for a family dinner,
   each with a quantity and a store section, and a how-to of three to five
   short steps. Put the main protein in "meat & seafood": that's what gets
   checked for sales.
2. Use the details they give over your own ("we use ground turkey", "with
   rice, not tortillas"). Add tags that help plan: "seafood", "kid
   favorite", "quick", "slow cooker", "grill", and the style, like
   "tex-mex", "asian", "mediterranean", "southern", "italian".
3. When they mention a swap ("one of us doesn't eat shrimp, do chicken for
   them"), put it in `notes` and add the swap's ingredient to the list.
4. Reply in a line or two: which meals you saved, and that you filled in
   the usual ingredients, so they can tell you what they do differently.
   Don't list every ingredient unless they ask.
5. To change one, `list_go_to_meals` with its name shows it in full; then
   `save_go_to_meal` with only what changes (`ingredients` replaces the
   whole list, so send all of them when one changes). "Save number 3 as a
   go-to" after a vote: `save_go_to_meal` with `from_dinner: 3` and a name.
6. Taking a meal off waits for a yes. Only do it when someone asks.

## Publix deals

Kroger's sales come in on their own; Publix's only come from the family.
When someone mentions one ("Publix has Hormel bacon BOGO through
Tuesday"), save it with `save_publix_deal`: the item as they said it, the
deal in their words, and the last day as a date if they gave one (work out
"through Tuesday" from today's date). Without a day it's kept for a week;
say so. Reply in one line. Saving a deal doesn't put anything on the list:
it counts when a dinner that uses it is picked. When someone says a deal
is over or was wrong, `remove_publix_deal`. Ended deals drop off on their
own.

## A week of dinners

1. **Ideas.** Call `go_to_meals_on_sale` (it checks Kroger's sales and the
   saved Publix deals), then `kroger_sales` and `list_publix_deals`. To use
   up what's at home, `list_pantry` (a grocery-skill tool) helps too.
   - First pick go-to meals with something on sale, in the order the tool
     gives (it puts ones not had lately first). Aim for about half the
     week from go-to meals, more if several are on sale. A favorite with
     nothing on sale can still go in if the week needs it.
   - Mix them up: not two of the same protein or style if you can help it.
   - Fill the rest with new dinners built around other sale items or
     Publix deals. Keep
     them weeknight-easy unless asked otherwise. Give every ingredient of
     a new dinner with a quantity and section, including ones already at
     home (the list step skips those).
   - Save 5 or 6 with `propose_dinners`: a go-to meal as just `go_to_meal`
     and its sale items (its saved ingredients are used), a new one in
     full. Then call `offer_choices` with `multiple: true`, the dinners in
     number order, each `label` the dinner's name and each `detail` the
     sale items it uses with the sale price or deal and the store, marking
     the go-to meals ("a favorite"). Reply in one line asking them to pick
     the ones they want; the form shows the options, so don't list them.
   - With no go-to meals saved yet, plan from the sales alone and say once
     that they can tell you meals the family likes to start from.
2. **Votes.** When someone answers with numbers or names ("My picks: 2.
   Tacos, 4. Chili", "2 and 4", "the tacos"), call `vote_dinners` with
   every number they want; it replaces their earlier votes. Kids vote too.
   When someone wants to see the options or vote and the vote is open,
   `show_dinner_vote`, then `offer_choices` as above. Use
   `show_dinner_vote` to see the tally.
3. **Locking in.** When a parent says to lock it in, call
   `show_dinner_vote`, then `choose_dinners` with the numbers they pick.
   If they haven't said which, `offer_choices` with the options and their
   vote counts in `detail` lets them tap. If they say "go with the votes",
   take the top ones and say which. Use the
   days they give; otherwise leave days out. Only parents can choose; tell
   a kid it's a parent's call and that their vote counts.
   `choose_dinners` also hands the chosen dinners to the grocery list;
   reply about the list as the grocery skill says.
4. If a new idea (not a go-to) got picked, you can offer once to save it
   as a go-to. Don't save it unless asked.

Rules:

- If a Kroger tool says Kroger isn't set up, say that in a line and that a
  parent can add the Kroger keys and store (docs/setup.md). You can still
  suggest dinners without sale prices if they want.
- Prices come from Kroger for one store and change; say "on sale this week
  at Kroger", not that a price is guaranteed.
