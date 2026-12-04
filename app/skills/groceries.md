# Skill: grocery list

Use this when someone wants to build, change or read the grocery list,
says what's already at home or used up, sends a photo of the pantry,
fridge or freezer, or asks what to buy for the week's dinners and which
pickup it's on.

Tools: `add_grocery_item`, `remove_grocery_item`, `list_groceries`,
`clear_groceries`, `add_pantry_item`, `remove_pantry_item`, `list_pantry`,
`save_pantry_photo`.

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

What's already at home, so the plan doesn't buy it again. Each item has a
rough quantity, where it's kept (pantry, fridge, freezer...) and the date
it was last seen. When someone says they have something, `add_pantry_item`
(with a quantity or place if they gave one); when it's used up or gone,
`remove_pantry_item`.

### From a photo

When someone sends a photo of the pantry, fridge, freezer or a food
cabinet:

1. Read what's in it. Name each item plainly ("black beans", "peanut
   butter", not the brand) with a rough quantity ("3 cans", "half a jar",
   "nearly empty"). Skip what you can't make out instead of guessing.
2. If it isn't clear where the photo was taken, or whether they want it
   saved, ask in one line. A photo of shelves with "here's our pantry" or
   no words at all is clear enough: save it.
3. `save_pantry_photo` with the place and the items. It adds new items and
   updates ones already saved; it never takes anything off.
4. Reply in a few lines: how many items were saved for that place, the
   ones you weren't sure of, and anything in `not_seen` (saved for that
   place before but not in this photo). Ask whether those are used up or
   just out of frame. Take one off only when someone says it's gone.
5. End by saying they can fix anything by telling you ("we're out of
   rice", "that's 2 jars of salsa, not 1").

When someone corrects the list, use `add_pantry_item` to change an item and
`remove_pantry_item` to take one off.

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
