NAME = "set_homework_tone"
DESCRIPTION = (
    "Parents only. Save how Sidney talks to one kid about homework and tutoring, in the "
    "parent's words: 'short and upbeat', 'patient, he gets frustrated with math', 'push "
    "him a bit, he rushes'. Replaces that kid's tone.")
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "student": {"type": "string", "description": "The kid's first name."},
        "tone": {"type": "string", "description": "How to talk to them, in the parent's words."},
    },
    "required": ["student", "tone"],
}


def run(ctx, student, tone):
    if ctx.user["role"] != "parent":
        return "Only a parent can set how Sidney talks to each kid."
    name, tone = student.strip().split()[0] if student.strip() else "", tone.strip()[:300]
    if not name or not tone:
        return "Say which kid and how to talk to them."
    ctx.store.set_homework_tone(name, tone, ctx.user["id"])
    return f"Saved: homework tone for {name.capitalize()}: {tone}"
