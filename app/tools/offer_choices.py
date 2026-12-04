NAME = "offer_choices"
DESCRIPTION = ("Show the person a short form to pick from: checkboxes when they can pick "
               "several (multiple: true), round buttons when they pick one, and a Submit "
               "button. Use it whenever you ask them to choose from a list, like the dinner "
               "vote. The form numbers the options 1, 2, 3 in the order you give them, so "
               "for numbered things (dinner options) give them in number order. Their picks "
               "come back as their next message, e.g. 'My picks: 1. Tacos, 3. Chili'. "
               "Don't list the options again in your reply: say in a line what to pick, "
               "and that they can also just reply with numbers.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "question": {"type": "string", "description": "e.g. 'Which dinners do you want this week?'"},
        "options": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "label": {"type": "string", "description": "Short name, e.g. 'Chicken tacos'."},
                    "detail": {"type": "string",
                               "description": "Optional second line, e.g. 'a favorite; ground beef $3.99/lb at Kroger'."},
                },
                "required": ["label"],
            },
        },
        "multiple": {"type": "boolean", "description": "True if they can pick more than one."},
    },
    "required": ["question", "options", "multiple"],
}

MIN_OPTIONS = 2
MAX_OPTIONS = 10


def run(ctx, question, options, multiple):
    if not str(question).strip():
        raise ValueError("give the question")
    if not isinstance(options, list) or not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
        raise ValueError(f"give {MIN_OPTIONS} to {MAX_OPTIONS} options")
    for option in options:
        if not isinstance(option, dict) or not str(option.get("label", "")).strip():
            raise ValueError("every option needs a label")
    if not isinstance(multiple, bool):
        raise ValueError("multiple must be true or false")
    how = "pick any number" if multiple else "pick one"
    return (f"Shown as a form ({how}). Their picks come back as their next message. "
            "Now end your turn with one short line; don't list the options again.")
