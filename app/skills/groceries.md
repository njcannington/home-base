# Skill: grocery list

Use this when someone wants to build, change or read the grocery list,
says what's already at home or used up, or asks what to buy for the
week's dinners and which pickup it's on.

Tools: `add_grocery_item`, `remove_grocery_item`, `list_groceries`,
`clear_groceries`, `add_pantry_item`, `remove_pantry_item`, `list_pantry`.

Picking the dinners is the dinner-plan skill. This skill is the shopping:
the list the family shops from, fed by the locked-in week.

## From the week's dinners to the list

When a parent locks in the week (`choose_dinners`), the list gets only the
chosen dinners' ingredients, minus what's in the pantry, each marked with
the Kroger pickup that covers its day (groceries.toml `pickups`; Monday's
covers Monday to Thursday and Friday's the weekend unless changed). An
ingredient that matches a Publix deal the family saved goes on the Publix
list instead (`publix_list` in the result), with no pickup. Reply with how
many items went on for each pickup, what's on the Publix list, and what was
skipped as already at home. If a dinner's day has no pickup, say so.

## The pantry

What's already at home, so the plan doesn't buy it again. When someone
says they have something, `add_pantry_item`; when it's used up or gone,
`remove_pantry_item`.

## Changing and reading the list

1. When someone names things to buy, add each one as its own item. Turn
   "milk, eggs and two loaves of bread" into three items, with "2" as the
   quantity for the bread.
2. Give each item a store section so the list is easy to shop: produce,
   meat & seafood, dairy & eggs, bakery, pantry, frozen, drinks, household,
   or other.
3. If an item is already on the list, the tool will merge it. Don't add it
   twice on purpose.
4. When someone names a meal ("tacos Tuesday"), suggest the usual
   ingredients in one line and ask before adding them.
5. When someone says where to buy something ("get the bacon at Publix",
   "paper towels from Costco"), add it with that `store`. Otherwise leave
   the store out: it goes on the Kroger list.
6. To show the list, call `list_groceries` and group it by section. Items
   with a `store` go under that store ("Publix"), after the Kroger list.
   Kroger items the dinner plan added carry a `pickup` day: when there are
   any, group them by pickup first ("Monday pickup", "Friday pickup"),
   then section.
7. Only clear the whole list when someone clearly asks for that. Clearing
   waits for a yes before it runs.

After a change, reply in a line or two with what changed, not the whole
list, unless they ask to see it.

Rules:

- Never add a sale item just because it's on sale. If someone asks for one
  on its own ("grab the shrimp, it's on sale"), add it like any request.
- Nobody orders here. Home Base fills the list; whoever does the pickup
  places the Kroger order. Don't say anything was ordered or put in a cart.
- Kroger is the only store connected: Home Base reads its sales and
  prices. Publix deals come only from what the family tells you, and
  Costco isn't connected; if asked, say so in a line. Items for either
  can still go on the list.
