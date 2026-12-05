"""Helpers the homework tools share. Not a tool (the name starts with "_")."""

from datetime import date

from .. import homework


def today(ctx):
    return ctx.today or date.today()


def students_for(ctx, student=None):
    """The PowerSchool students this person may see. A kid sees only their
    own; a parent names a kid, or "everyone" (also when left out). Raises
    ValueError with what to say."""
    store, user = ctx.store, ctx.user
    if user["role"] != "parent":
        own = homework.students_named(store, user["name"])
        if student and student.strip().lower() not in ("me", "myself", "everyone") \
                and student.strip().split()[0].lower() != user["name"].lower():
            raise ValueError("Kids can only see their own homework.")
        if not own:
            raise ValueError(f"No PowerSchool reports for {user['name']} yet.")
        return own
    if not student or student.strip().lower() in ("everyone", "all", "the kids"):
        found = store.homework_students()
        if not found:
            raise ValueError("No PowerSchool reports have come in yet.")
        return found
    found = homework.students_named(store, student)
    if not found:
        raise ValueError(f"No PowerSchool reports for {student} yet. Reports so far: "
                         + (", ".join(store.homework_students()) or "none"))
    return found
