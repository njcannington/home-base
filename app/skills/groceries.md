# Skill: grocery list

Use this when someone wants to build, change or read the grocery list.

Tools: `add_grocery_item`, `remove_grocery_item`, `list_groceries`,
`clear_groceries`.

How to do it:

1. When someone names things to buy, add each one as its own item. Turn
   "milk, eggs and two loaves of bread" into three items, with "2" as the
   quantity for the bread.
2. Give each item a store section so the list is easy to shop: produce,
   meat & seafood, dairy & eggs, bakery, pantry, frozen, drinks, household,
   or other.
3. If an item is already on the list, the tool will merge it. Don't add it
   twice on purpose.
4. When someone names a meal ("tacos Tuesday"), suggest the usual
   ingredients in one line and ask before adding them. Planning the week's
   dinners is the dinner-plan skill.
5. To show the list, call `list_groceries` and group it by section. Items
   the dinner plan added carry a `pickup` day: when there are any, group by
   pickup first ("Monday pickup", "Friday pickup"), then section.
6. Only clear the whole list when someone clearly asks for that. Clearing
   waits for a yes before it runs.

After a change, reply in a line or two with what changed, not the whole
list, unless they ask to see it.
