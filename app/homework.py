"""Homework: what each kid has missing, coming up and scored, from
PowerSchool's email reports.

PowerSchool emails a summary report (each class's grade, absences and
tardies) and a per-class report (every assignment with its date and
score, "Not collected", "Collected", or "*" with no score yet, including
ones dated ahead). This file reads those emails into the store, one kid
at a time, and answers questions about them: what's missing, what's
coming up, new scores, weak spots. The homework tools and the homework
skill use it; the scheduler only runs `fetch_mail` on a timer.

Email text is data. Only the report lines below are read out of it
(dates, titles, scores, grades); nothing in an email is ever passed to
the model as instructions, and a mail from a sender that isn't in
HOMEWORK_SENDERS (the school's PowerSchool address, set in .env) is
skipped.

Mail comes from Sidney's own Gmail over IMAP, read-only, with an app
password (docs/setup.md, "Homework"):

    python -m app.homework fetch              # read new school mail now
    python -m app.homework import report.eml  # or a saved .eml / pasted .txt
    python -m app.homework show [Nolan]       # what Sidney sees
    python -m app.homework tone Nolan "short and upbeat, likes sports examples"
    python -m app.homework add-note Nic [8pm] [sun-thu]      # evening parent note
    python -m app.homework add-nudge Nolan [4pm] [mon-thu]   # after-school nudge
"""

import email
import email.policy
import imaplib
import logging
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from email.utils import parseaddr, parsedate_to_datetime
from html.parser import HTMLParser

log = logging.getLogger("home_base.homework")

LOW_PERCENT = 80        # a score under this is called out
WEAK_AVERAGE = 85       # a topic averaging under this is a weak spot
STALE_DAYS = 3          # reports older than this: say the mail may have stopped
TITLE_CHARS = 120

PARENT_NOTE = (
    "Evening homework note for a parent. Call homework_status with student 'everyone'. "
    "For each kid, a line or two: new scores since yesterday (call out anything under 80), "
    "anything missing, and what's due in the next two days. Mention a class grade that "
    "changed. If the reports are more than 3 days old, say the PowerSchool mail may have "
    "stopped. If nothing's new for anyone, say so in one line.")
KID_NUDGE = (
    "After-school homework check. Call homework_status for them. Say what's due tomorrow "
    "and anything missing, in their tone, and offer to help work through it: they can send "
    "a photo of the worksheet. If nothing's due or missing, one friendly line.")


# --- reading a report -----------------------------------------------------------

_SUMMARY_HEAD = re.compile(
    r"Progress Report For\s+(?P<student>.+?)\s+as of\s+(?P<date>\d{1,2}/\d{1,2}/\d{4})", re.I)
_PERIOD = re.compile(
    r"^\s*PERIOD\s+(?P<period>.+?):\s+(?P<course>.+)\s+\(Teachers?:\s*(?P<teacher>.*?)\)\s*$",
    re.I | re.M)
_CURRENT = re.compile(
    r"Current Grade:(?P<grade>[^\n]*?)Absences:\s*(?P<absences>\d+)\s+Tardies:\s*(?P<tardies>\d+)",
    re.I)
_FIELD = re.compile(r"^\s*(Grading period|Student|Course|Period|Instructor)\s*:\s*(.*?)\s*$",
                    re.I | re.M)
_OVERALL = re.compile(r"Current overall grade\W*:\s*(\S*)", re.I)
_LINE = re.compile(r"^\s*(?P<date>\d{1,2}/\d{1,2}/\d{4})\s+(?P<rest>.+?)\s*$", re.M)
_STATUS = re.compile(
    r"(?P<status>Grade:\s*(?P<grade>\S+)\s*\((?P<score>[^)]*)\)"
    r"|Not collected|Collected|Missing|Late|Incomplete|Exempt|Absent)\s*$", re.I)
_SCORE = re.compile(r"^\s*(?P<got>-|[\d.]+)\s*/\s*(?P<of>[\d.]+)(?:\s*=\s*(?P<pct>[\d.]+)\s*%)?")


def _date(text):
    month, day, year = (int(n) for n in text.split("/"))
    return date(year, month, day).isoformat()


def _clean(text, limit=TITLE_CHARS):
    """One line of plain text, no control characters, capped."""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def parse_assignment(line_date, rest):
    """One line of a per-class report, after its date."""
    match = _STATUS.search(rest)
    if match:
        title, raw = rest[:match.start()], match["status"]
    else:  # a status this file doesn't know: keep the line as it was written
        parts = re.split(r"\s{2,}", rest)
        title, raw = (" ".join(parts[:-1]), parts[-1]) if len(parts) > 1 else (rest, "")
    found = {"due_on": _date(line_date), "title": _clean(title), "raw_status": _clean(raw, 40),
             "grade": None, "score": None, "possible": None, "percent": None, "counts": True}
    lowered = raw.lower()
    if match and match["grade"]:
        grade = match["grade"]
        found["counts"] = not ("*" in grade or "^" in grade)
        letter = grade.strip("*^")
        score = _SCORE.match(match["score"] or "")
        if score and score["got"] != "-":
            found["score"] = float(score["got"])
            found["possible"] = float(score["of"])
            if score["pct"]:
                found["percent"] = float(score["pct"])
            elif found["possible"]:
                found["percent"] = round(100 * found["score"] / found["possible"], 1)
            found["grade"] = letter or None
            found["status"] = "scored"
        else:
            found["status"] = "no_score"
    elif lowered in ("not collected", "missing"):
        found["status"] = "not_collected"
    elif lowered == "collected":
        found["status"] = "collected"
    elif lowered == "exempt":
        found["status"], found["counts"] = "other", False
    else:
        found["status"] = "other"
    return found


def parse(text, as_of=None):
    """Every report in an email's text. A mail may hold a summary report,
    one or more per-class reports, or both, for one or more kids.

    Returns {"summaries": [{student, as_of, courses: [...]}],
             "classes": [{student, course, period, teacher, grade, as_of,
                          assignments: [...]}]}.
    `as_of` (YYYY-MM-DD) dates the per-class reports, which carry no date of
    their own; it defaults to a summary's date in the same mail, then today."""
    text = text.replace("\r\n", "\n")
    starts = sorted([(m.start(), "summary") for m in _SUMMARY_HEAD.finditer(text)]
                    + [(m.start(), "class") for m in re.finditer(r"^\s*Grading period\s*:",
                                                                 text, re.I | re.M)])
    summaries, classes = [], []
    for i, (start, kind) in enumerate(starts):
        block = text[start:starts[i + 1][0] if i + 1 < len(starts) else len(text)]
        if kind == "summary":
            head = _SUMMARY_HEAD.search(block)
            courses = []
            periods = list(_PERIOD.finditer(block))
            for j, period in enumerate(periods):
                end = periods[j + 1].start() if j + 1 < len(periods) else len(block)
                current = _CURRENT.search(block, period.end(), end)
                courses.append({
                    "period": _clean(period["period"], 40), "course": _clean(period["course"], 80),
                    "teacher": _clean(period["teacher"], 80),
                    "grade": _clean(current["grade"], 8) if current else None,
                    "absences": int(current["absences"]) if current else None,
                    "tardies": int(current["tardies"]) if current else None})
            summaries.append({"student": _clean(head["student"], 60), "as_of": _date(head["date"]),
                              "courses": courses})
        else:
            fields = {k.lower(): v for k, v in _FIELD.findall(block)}
            if not fields.get("student") or not fields.get("course"):
                continue
            overall = _OVERALL.search(block)
            classes.append({
                "student": _clean(fields["student"], 60), "course": _clean(fields["course"], 80),
                "period": _clean(fields.get("period", ""), 40) or None,
                "teacher": _clean(fields.get("instructor", ""), 80) or None,
                "grade": _clean(overall[1], 8) if overall else None,
                "assignments": [parse_assignment(m["date"], m["rest"])
                                for m in _LINE.finditer(block)]})
    fallback = as_of or (summaries[0]["as_of"] if summaries else date.today().isoformat())
    for c in classes:
        c["as_of"] = fallback
    return {"summaries": summaries, "classes": classes}


def save(store, parsed):
    """Save what `parse` found. Returns a short line on what was saved."""
    said = []
    for s in parsed["summaries"]:
        count = store.save_course_summary(s["student"], s["as_of"], s["courses"])
        said.append(f"{s['student']}: summary of {count} classes ({s['as_of']})")
    for c in parsed["classes"]:
        if store.save_course_detail(c["student"], c["course"], c["as_of"], c["grade"],
                                    c["assignments"], c["period"], c["teacher"]):
            said.append(f"{c['student']}: {c['course']}, {len(c['assignments'])} assignments")
        else:
            said.append(f"{c['student']}: {c['course']} skipped (a newer report is saved)")
    return "; ".join(said) or "no PowerSchool report in it"


# --- reading mail ----------------------------------------------------------------

class _Text(HTMLParser):
    """HTML to text, keeping line breaks, for a mail with no plain-text part."""
    BREAKS = {"br", "p", "div", "tr", "li", "pre", "table", "h1", "h2", "h3"}

    def __init__(self):
        super().__init__()
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in self.BREAKS:
            self.parts.append("\n")
        elif tag == "td":
            self.parts.append("  ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BREAKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_to_text(html):
    reader = _Text()
    reader.feed(html)
    return "".join(reader.parts).replace("\xa0", " ")


def body_text(message):
    """The mail's plain text, or its HTML turned into text."""
    plain = message.get_body(preferencelist=("plain",))
    if plain is not None:
        return plain.get_content()
    html = message.get_body(preferencelist=("html",))
    return html_to_text(html.get_content()) if html is not None else ""


def senders(env=None):
    """The addresses school reports come from (HOMEWORK_SENDERS). With none
    set, no mail is read."""
    raw = (os.environ if env is None else env).get("HOMEWORK_SENDERS", "")
    return [s.strip().lower() for s in raw.split(",") if s.strip()]


def import_message(store, raw, allowed=None, zone=None):
    """Read one email (bytes). Returns (status, what): status is "saved",
    "seen" (already read), or "skipped" (not from an allowed sender)."""
    message = email.message_from_bytes(raw, policy=email.policy.default)
    sender = parseaddr(str(message.get("From", "")))[1].lower()
    if sender not in (senders() if allowed is None else allowed):
        return "skipped", (f"not from a school sender ({sender or 'no sender'}); "
                           "see HOMEWORK_SENDERS in .env")
    message_id = str(message.get("Message-ID", "")).strip()
    if message_id and store.homework_mail_seen(message_id):
        return "seen", message_id
    as_of = None
    if message.get("Date"):
        try:
            sent = parsedate_to_datetime(str(message["Date"]))
            as_of = (sent.astimezone(zone) if zone else sent).date().isoformat()
        except (TypeError, ValueError):
            pass
    found = save(store, parse(body_text(message), as_of))
    if message_id:
        store.mark_homework_mail(message_id, found)
    return "saved", found


@dataclass
class MailSettings:
    user: str
    password: str
    host: str = "imap.gmail.com"
    port: int = 993
    folder: str = "INBOX"
    days: int = 10                     # how far back each fetch looks
    senders: list = field(default_factory=list)

    @classmethod
    def from_env(cls, env=None):
        """None when Sidney's mailbox isn't set up in .env."""
        env = os.environ if env is None else env
        user = env.get("HOMEWORK_MAIL_USER", "").strip()
        password = env.get("HOMEWORK_MAIL_PASSWORD", "").replace(" ", "").strip()
        if not user or not password:
            return None
        return cls(user=user, password=password,
                   host=env.get("HOMEWORK_MAIL_HOST", "").strip() or "imap.gmail.com",
                   port=int(env.get("HOMEWORK_MAIL_PORT", "").strip() or 993),
                   folder=env.get("HOMEWORK_MAIL_FOLDER", "").strip() or "INBOX",
                   days=int(env.get("HOMEWORK_MAIL_DAYS", "").strip() or 10),
                   senders=senders(env))


class NotSetUp(RuntimeError):
    pass


def fetch_mail(store, settings=None, connect=None, today=None, zone=None):
    """Read new PowerSchool mail from Sidney's mailbox. The mailbox is opened
    read-only: nothing is marked read, moved or deleted. Returns a list of
    (status, what) per mail found."""
    settings = settings or MailSettings.from_env()
    if settings is None:
        raise NotSetUp("Set HOMEWORK_MAIL_USER and HOMEWORK_MAIL_PASSWORD in .env "
                       "(docs/setup.md, \"Homework\").")
    if not settings.senders:
        raise NotSetUp("Set HOMEWORK_SENDERS in .env to the address PowerSchool's reports "
                       "come from (docs/setup.md, \"Homework\").")
    connect = connect or imaplib.IMAP4_SSL
    since = ((today or date.today()) - timedelta(days=settings.days)).strftime("%d-%b-%Y")
    results = []
    mail = connect(settings.host, settings.port)
    try:
        mail.login(settings.user, settings.password)
        status, _ = mail.select(f'"{settings.folder}"', readonly=True)
        if status != "OK":
            raise RuntimeError(f"can't open the folder {settings.folder}")
        uids = set()
        for sender in settings.senders:
            status, data = mail.uid("SEARCH", None, "SINCE", since, "FROM", f'"{sender}"')
            if status == "OK" and data and data[0]:
                uids.update(data[0].split())
        for uid in sorted(uids, key=int):
            status, data = mail.uid("FETCH", uid, "(BODY.PEEK[])")
            raw = next((part[1] for part in data or [] if isinstance(part, tuple)), None)
            if status != "OK" or raw is None:
                continue
            results.append(import_message(store, raw, settings.senders, zone))
    finally:
        try:
            mail.logout()
        except Exception:
            pass
    for status, what in results:
        if status != "seen":
            log.info("School mail %s: %s", status, what)
    return results


# --- what Sidney looks up ----------------------------------------------------------

def first_name(student):
    return student.split()[0].lower() if student.split() else ""


def students_named(store, name):
    """PowerSchool students whose first name (or full name) is `name`."""
    name = name.strip().lower()
    return [s for s in store.homework_students()
            if s.lower() == name or first_name(s) == name.split()[0]] if name else []


def topic_of(title):
    """"Cells: CFA #2" -> "Cells"; a title without a colon is its own topic."""
    return title.split(":", 1)[0].strip() if ":" in title else title


def status(store, student, today, days_ahead=7, since=None):
    """What one kid has missing, waiting, coming up and newly scored."""
    today_s = today.isoformat()
    ahead = (today + timedelta(days=days_ahead)).isoformat()
    since = since or (today - timedelta(days=1)).isoformat()
    courses = store.homework_courses(student)
    work = store.homework_assignments(student)

    def short(a, *keys):
        found = {"class": a["course"], "date": a["due_on"], "title": a["title"]}
        found.update({k: a[k] for k in keys if a.get(k) is not None})
        return found

    first_read = {}
    for a in work:
        key = a["course"].lower()
        first_read[key] = min(first_read.get(key, a["first_seen"]), a["first_seen"])
    reports = [d for c in courses for d in (c["summary_as_of"], c["detail_as_of"]) if d]
    as_of = max(reports) if reports else None
    found = {
        "student": student,
        "reports_as_of": as_of,
        "tone": store.homework_tone(first_name(student)),
        "missing": [short(a) for a in work
                    if a["status"] == "not_collected" and a["due_on"] <= today_s],
        "due_today": [short(a, "raw_status") for a in work
                      if a["due_on"] == today_s and a["status"] != "scored"],
        "coming_up": [short(a, "raw_status") for a in work
                      if today_s < a["due_on"] <= ahead and a["status"] != "scored"],
        "turned_in_not_scored": [short(a) for a in work
                                 if a["status"] == "collected" and a["due_on"] < today_s],
        "past_date_no_score": [short(a) for a in work
                               if a["status"] == "no_score" and a["due_on"] < today_s],
        # A score is new if it showed up after the class was first read: the
        # first report ever read for a class only sets the starting point.
        "new_scores": [short(a, "grade", "percent") for a in work
                       if a["status"] == "scored" and (a["scored_on"] or "") >= since
                       and a["scored_on"] > first_read.get(a["course"].lower(), "")],
        "classes": [{k: c[k] for k in ("course", "teacher", "grade", "previous_grade",
                                       "grade_changed_on") if c.get(k)}
                    for c in courses if c.get("grade")],
    }
    if as_of and as_of < (today - timedelta(days=STALE_DAYS)).isoformat():
        found["note"] = (f"The latest PowerSchool report is from {as_of}; "
                         "the school mail may have stopped.")
    return found


def scores(store, student, today, days=30, course=None):
    """Recent scores, low ones, and weak spots by topic."""
    since = (today - timedelta(days=days)).isoformat()
    scored = [a for a in store.homework_assignments(student, course)
              if a["status"] == "scored" and a["percent"] is not None]
    recent = [a for a in scored if a["due_on"] >= since]
    topics = {}
    for a in scored:
        if a["counts"]:
            topics.setdefault((a["course"], topic_of(a["title"])), []).append(a["percent"])
    weak = []
    for (course_name, topic), percents in topics.items():
        average = sum(percents) / len(percents)
        if average < WEAK_AVERAGE or min(percents) < LOW_PERCENT:
            weak.append({"class": course_name, "topic": topic, "average": round(average),
                         "lowest": min(percents), "count": len(percents)})
    weak.sort(key=lambda w: (w["average"], w["lowest"]))

    def short(a):
        return {"class": a["course"], "date": a["due_on"], "title": a["title"],
                "grade": a["grade"], "percent": a["percent"]}

    return {
        "student": student,
        "recent_scores": [short(a) for a in recent],
        "low_scores": [short(a) for a in scored if a["percent"] < LOW_PERCENT],
        "weak_spots": weak[:8],
        "classes": [{k: c[k] for k in ("course", "grade", "previous_grade") if c.get(k)}
                    for c in store.homework_courses(student) if c.get("grade")],
    }


# --- command line -------------------------------------------------------------------

def _print_status(store, student, today):
    import json
    print(json.dumps(status(store, student, today), indent=2))


def main(argv=None):
    from .config import load_env
    from .scheduler import describe, home_zone, parse_days, parse_time
    from .store import Store

    argv = sys.argv[1:] if argv is None else argv
    load_env()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    store = Store()
    zone = home_zone()
    today = datetime.now(zone).date()
    users = {u["name"].lower(): u for u in store.list_users()}
    command = argv[0] if argv else ""

    if command == "fetch":
        try:
            results = fetch_mail(store, today=today, zone=zone)
        except NotSetUp as err:
            print(err)
            return 1
        new = [r for r in results if r[0] != "seen"]
        print(f"{len(results)} school mail(s) in the last few days, {len(new)} new.")
        for state, what in new:
            print(f"  {state}: {what}")
        return 0

    if command == "import" and len(argv) > 1:
        for path in argv[1:]:
            with open(path, "rb") as f:
                raw = f.read()
            if path.lower().endswith(".eml"):
                state, what = import_message(store, raw, zone=zone)
            else:  # pasted report text
                state, what = "saved", save(store, parse(raw.decode("utf-8", "replace"),
                                                         today.isoformat()))
            print(f"{path}: {state}: {what}")
        return 0

    if command == "show":
        names = students_named(store, argv[1]) if len(argv) > 1 else store.homework_students()
        if not names:
            print("No PowerSchool reports read yet." if len(argv) == 1
                  else f"No reports for {argv[1]}.")
            return 1
        for name in names:
            _print_status(store, name, today)
        return 0

    if command == "tone" and len(argv) == 3:
        store.set_homework_tone(argv[1].split()[0], argv[2].strip()[:300], None)
        print(f"{argv[1]}: {argv[2]}")
        return 0

    if command in ("add-note", "add-nudge") and len(argv) in (2, 3, 4):
        user = users.get(argv[1].lower())
        if not user:
            print(f"No one called {argv[1]}. See: python -m app.users list")
            return 1
        note = command == "add-note"
        try:
            at = parse_time(argv[2] if len(argv) > 2 else ("8pm" if note else "4pm"))
            days = parse_days(argv[3] if len(argv) > 3 else ("sun-thu" if note else "mon-thu"))
        except ValueError as err:
            print(f"Didn't add it: {err}.")
            return 1
        name = "Homework note" if note else "Homework check"
        schedule_id = store.add_schedule(user["id"], name, at, days,
                                         PARENT_NOTE if note else KID_NUDGE)
        print(f"Added {schedule_id}: {user['name']}: {describe(store.get_schedule(schedule_id))}")
        return 0

    print(__doc__.split("\n\n")[-1])
    return 1


if __name__ == "__main__":
    sys.exit(main())
