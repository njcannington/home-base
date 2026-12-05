"""Reading a league schedule into games for one team.

A league schedule is usually one table for every team:

    Date          Time      Visitor            Home              Location
    Sat 12/12/26  1:00 pm   Owls (Grant)   at  Foxes (Lee)       North Gym

`games` reads each row of that table from a file's text (attachments.py
keeps a PDF's columns apart, and a CSV's cells come joined the same way).
`for_team` keeps one team's games, each marked home or away, and
`events` turns them into calendar events (family_calendar.py) titled like

    Sam basketball: Owls vs Foxes (home)
    Sam basketball: Owls at Bears (away)

Rows that don't look like a game are skipped; when no rows do, the agent
gets the file's text and reads it itself. A photo of a schedule goes to a
model that reads photos instead, and it makes the events.
"""

import hashlib
import re
from datetime import date, datetime, timedelta

GAME_MINUTES = 60

_DATE = r"(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?"
_TIME = r"(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?"
_ROW = re.compile(
    r"^\s*(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+)?" + _DATE + r",?\s+"
    + _TIME + r"\s+(?P<rest>\S.*?)\s*$", re.IGNORECASE)
_SPLIT = re.compile(r"\s{2,}|\t+")
_JOINERS = {"at", "@", "vs", "vs.", "v", "v."}


def games(text, today=None):
    """Every game row in the text, in order:
    [{"day": "2026-12-12", "start": "13:00", "visitor", "home", "location"}].
    A date with no year is taken as the next time that date comes round."""
    today = today or date.today()
    found = []
    for line in text.replace("\f", "\n").splitlines():
        match = _ROW.match(line)
        if not match:
            continue
        cells = [c for c in _SPLIT.split(match["rest"]) if c]
        teams = _teams(cells)
        if not teams:
            continue
        visitor, home, location = teams
        try:
            day = _day(match.group(1), match.group(2), match.group(3), today)
            start = _clock(match.group(4), match.group(5), match.group(6))
        except ValueError:
            continue
        found.append({"day": day.isoformat(), "start": start, "visitor": visitor,
                      "home": home, "location": location})
    return found


def _teams(cells):
    """(visitor, home, location) from the cells after the time, or None."""
    if len(cells) >= 3 and cells[1].lower() in _JOINERS:
        visitor, joiner, home, rest = cells[0], cells[1].lower(), cells[2], cells[3:]
    elif len(cells) >= 2:
        # "Owls (Grant) at Foxes (Lee)" squeezed into one cell.
        joined = re.split(r"\s+(at|@|vs\.?|v\.?)\s+", cells[0], maxsplit=1,
                          flags=re.IGNORECASE)
        if len(joined) == 3:
            visitor, joiner, home, rest = joined[0], joined[1].lower(), joined[2], cells[1:]
        else:
            visitor, joiner, home, rest = cells[0], "at", cells[1], cells[2:]
    else:
        return None
    if joiner.startswith("v"):
        # "Home vs Visitor" is the usual way round when it says "vs".
        visitor, home = home, visitor
    location = "  ".join(rest).strip()
    if not visitor.strip() or not home.strip():
        return None
    return visitor.strip(), home.strip(), location


def _day(month, day_of_month, year, today):
    month, day_of_month = int(month), int(day_of_month)
    if year:
        year = int(year)
        year = year + 2000 if year < 100 else year
        return date(year, month, day_of_month)
    found = date(today.year, month, day_of_month)
    if found < today - timedelta(days=60):  # a December list read in January, etc.
        found = date(today.year + 1, month, day_of_month)
    return found


def _clock(hour, minute, half):
    hour, minute = int(hour), int(minute or 0)
    if not 1 <= hour <= 12 or minute > 59:
        raise ValueError("not a time")
    hour = hour % 12 + (12 if half.lower() == "p" else 0)
    return f"{hour:02d}:{minute:02d}"


def teams_in(rows):
    """Every team name in the games, as written, in first-seen order."""
    seen = {}
    for row in rows:
        for name in (row["visitor"], row["home"]):
            seen.setdefault(normalize(name), name)
    return list(seen.values())


def normalize(name):
    return " ".join(re.sub(r"[^\w\s]", " ", name.lower()).split())


def short(name):
    """"Owls (Grant)" -> "Owls": the coach's name in brackets dropped."""
    return re.sub(r"\s*\([^)]*\)\s*", " ", name).strip() or name.strip()


def find_team(wanted, names):
    """The team names that `wanted` could mean: an exact match if there is
    one, else every name that has all of its words ("owls" finds
    "Owls (Grant)"; "grant" does too)."""
    key = normalize(wanted)
    if not key:
        return []
    exact = [n for n in names if normalize(n) == key or normalize(short(n)) == key]
    if exact:
        return exact
    words = key.split()
    return [n for n in names if all(w in normalize(n).split() for w in words)]


def for_team(rows, team):
    """That team's games: [{"day", "start", "opponent", "home" (bool), "location"}]."""
    key = normalize(team)
    out = []
    for row in rows:
        if normalize(row["home"]) == key:
            out.append({**_base(row), "opponent": row["visitor"], "home": True})
        elif normalize(row["visitor"]) == key:
            out.append({**_base(row), "opponent": row["home"], "home": False})
    return out


def _base(row):
    return {"day": row["day"], "start": row["start"], "location": row["location"]}


def title(team, game, who="", activity=""):
    lead = " ".join(part for part in (who, activity) if part).strip()
    where = "vs" if game["home"] else "at"
    words = f"{short(team)} {where} {short(game['opponent'])} ({'home' if game['home'] else 'away'})"
    return f"{lead}: {words}" if lead else words


def game_key(team, game):
    """Stays the same for the same game when a newer schedule moves its time
    or gym, so the calendar updates it instead of adding a second one."""
    return f"game|{normalize(team)}|{game['day']}|{normalize(game['opponent'])}"


def events(team, team_games, who="", activity="", source="", minutes=GAME_MINUTES):
    """Calendar events for the team's games, in the shape add_calendar_events takes."""
    out = []
    for game in team_games:
        begin = datetime.strptime(f"{game['day']} {game['start']}", "%Y-%m-%d %H:%M")
        home_away = (f"{short(game['opponent'])} at {short(team)}" if game["home"]
                     else f"{short(team)} at {short(game['opponent'])}")
        notes = f"{home_away}."
        if source:
            notes += f" From {source}."
        out.append({
            "title": title(team, game, who, activity),
            "day": game["day"],
            "start": game["start"],
            "end": (begin + timedelta(minutes=minutes)).strftime("%H:%M"),
            "location": game["location"],
            "notes": notes,
            "who": who,
            "team": team,
            "key": game_key(team, game),
        })
    return out


def uid(key):
    """A stable id for an event key. Hex, so it's also a valid Google
    Calendar event id."""
    return "hb" + hashlib.sha1(key.encode()).hexdigest()
