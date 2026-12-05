"""Schedule files, the family calendar and Google Calendar, offline.

    python3 -m unittest tests.test_calendar

The league schedules here are made up and built as PDFs in the test. To
also check a real league's schedule PDF, put it in tests/samples/ (not
committed) or point HOME_BASE_SAMPLE_SCHEDULE at it.
"""

import base64
import io
import json
import os
import sys
import tempfile
import types
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import httpx
from starlette.testclient import TestClient

from app import attachments, family_calendar, gcal, guards, schedule_import
from app.agent import Agent
from app.scheduler import home_zone
from app.server import create_app
from app.store import Store
from tests.test_app import FakeModel, ends, events_of, tool_use, uses

TODAY = date(2026, 12, 5)

LEAGUE = [
    "                     League Schedule",
    "      Team              Contact Person        Phone",
    "    1 Owls (Grant)",
    "    2 Foxes (Lee)",
    "",
    "Date            Time       Visitor              Home                Location",
    "Sat  12/12/26    1:00 pm   Owls (Grant)     at  Foxes (Lee)         North Gym",
    "Sat  12/12/26    1:00 pm   Bears (Ruiz)     at  Hawks (Park)        Main Court 2",
    "Mon  12/14/26    7:00 pm   Foxes (Lee)      at  Bears (Ruiz)        Main Court 1",
    "Thu  01/07/27    8:00 pm   Hawks (Park)     at  Owls (Grant)        South Elementary",
    "Sat  01/09/27   10:00 am   Owls (Grant)     at  Bears (Ruiz)        Main Court 2",
]


def make_pdf(lines):
    """A one-page PDF with these lines in a fixed-width font, like a
    league's printed schedule."""
    ops = ["BT", "/F1 9 Tf", "11 TL", "30 760 Td"]
    for line in lines:
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops.append(f"({escaped}) Tj T*")
    ops.append("ET")
    stream = "\n".join(ops).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % number + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for offset in offsets:
        out.write(b"%010d 00000 n \n" % offset)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
              % (len(objects) + 1, xref))
    return out.getvalue()


PDF = make_pdf(LEAGUE)


def b64(data):
    return base64.b64encode(data).decode()


class FakeCalendar:
    """Stands in for gcal.GoogleCalendar: keeps events in a dict."""
    name = "Google Calendar"

    def __init__(self, by_hand=()):
        self.events = {}   # id -> event
        for event_id, event in by_hand:
            self.events[event_id] = event
        self.calls = []

    def find_same(self, event, words):
        for event_id, other in self.events.items():
            if (other["day"], other.get("start")) != (event["day"], event.get("start")):
                continue
            title = other["title"].lower()
            if title == event["title"].lower() or (words and all(w.lower() in title
                                                                  for w in words)):
                return event_id
        return None

    def insert(self, event, event_id):
        self.calls.append(("insert", event_id))
        self.events[event_id] = dict(event)
        return event_id

    def update(self, event, event_id):
        self.calls.append(("update", event_id))
        if event_id not in self.events:
            return False
        self.events[event_id] = dict(event)
        return True

    def delete(self, event_id):
        self.calls.append(("delete", event_id))
        return self.events.pop(event_id, None) is not None


class Base(unittest.TestCase):
    def setUp(self):
        # Never reach a real calendar from the tests, whatever .env says.
        patcher = mock.patch.dict(os.environ, {"HOME_BASE_CALENDAR": ""})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "test.db")
        self.store.set_user("Nic", "correct horse", "parent")
        self.store.set_user("Hudson", "kid password")
        users = {u["name"]: u for u in self.store.list_users()}
        self.nic, self.hudson = users["Nic"], users["Hudson"]
        self.model = FakeModel()
        self.calendar = FakeCalendar()

    def agent(self):
        return Agent(self.store, self.model, today=TODAY, calendar=self.calendar)

    def send_file(self, user, text, data=PDF, name="Winter League.pdf",
                  media_type="application/pdf"):
        files = attachments.decode([{"name": name, "media_type": media_type, "data": b64(data)}])
        return list(self.agent().send(user, None, text, files=files))


class ReadingTest(unittest.TestCase):
    def test_pdf_keeps_its_columns(self):
        text = attachments.pdf_text(PDF)
        self.assertIn("Owls (Grant)", text)
        rows = schedule_import.games(text, TODAY)
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0], {"day": "2026-12-12", "start": "13:00",
                                   "visitor": "Owls (Grant)", "home": "Foxes (Lee)",
                                   "location": "North Gym"})
        self.assertEqual(rows[4]["start"], "10:00")
        self.assertEqual(rows[3]["day"], "2027-01-07")
        self.assertEqual(schedule_import.teams_in(rows),
                         ["Owls (Grant)", "Foxes (Lee)", "Bears (Ruiz)", "Hawks (Park)"])

    def test_one_teams_games_home_and_away(self):
        rows = schedule_import.games(attachments.pdf_text(PDF), TODAY)
        team = schedule_import.find_team("owls", schedule_import.teams_in(rows))
        self.assertEqual(team, ["Owls (Grant)"])
        self.assertEqual(schedule_import.find_team("grant", schedule_import.teams_in(rows)),
                         ["Owls (Grant)"])
        games = schedule_import.for_team(rows, "Owls (Grant)")
        self.assertEqual([(g["day"], g["home"]) for g in games],
                         [("2026-12-12", False), ("2027-01-07", True), ("2027-01-09", False)])
        events = schedule_import.events("Owls (Grant)", games, "Sam", "basketball", "x.pdf")
        self.assertEqual([e["title"] for e in events], [
            "Sam basketball: Owls at Foxes (away)",
            "Sam basketball: Owls vs Hawks (home)",
            "Sam basketball: Owls at Bears (away)"])
        self.assertEqual((events[1]["start"], events[1]["end"]), ("20:00", "21:00"))
        self.assertEqual(events[1]["location"], "South Elementary")
        self.assertEqual(events[1]["notes"], "Hawks at Owls. From x.pdf.")

    def test_other_layouts(self):
        text = "\n".join([
            "12/12  9:30am  Owls vs Foxes  North Gym",          # vs: home team first
            "Saturday, 1/9/2027, 11 a.m.    Owls @ Bears    Field 3",
            "Practice moved, see coach",                       # not a game
        ])
        rows = schedule_import.games(text, TODAY)
        self.assertEqual(rows[0], {"day": "2026-12-12", "start": "09:30", "visitor": "Foxes",
                                   "home": "Owls", "location": "North Gym"})
        self.assertEqual(rows[1], {"day": "2027-01-09", "start": "11:00", "visitor": "Owls",
                                   "home": "Bears", "location": "Field 3"})
        self.assertEqual(len(rows), 2)
        # A date with no year read in late December lands in the right year.
        self.assertEqual(schedule_import.games("1/9  1:00 pm  A  at  B  Gym",
                                               date(2026, 12, 20))[0]["day"], "2027-01-09")

    def test_a_csv_reads_the_same_way(self):
        csv_data = (b"Date,Time,Visitor,,Home,Location\n"
                    b"Sat 12/12/26,1:00 pm,Owls (Grant),at,Foxes (Lee),North Gym\n")
        name, media_type, _, text = attachments.decode([
            {"name": "games.csv", "media_type": "", "data": b64(csv_data)}])[0]
        self.assertEqual(media_type, "text/csv")
        self.assertEqual(schedule_import.games(text, TODAY)[0]["home"], "Foxes (Lee)")

    def test_bad_files_are_refused(self):
        bad = [
            [{"name": "x.pdf", "media_type": "application/pdf", "data": b64(b"<html>")}],
            [{"name": "x.exe", "media_type": "application/octet-stream", "data": b64(b"MZ")}],
            [{"name": "x.pdf", "media_type": "application/pdf", "data": "not base64!"}],
            [{"name": "x.pdf", "media_type": "application/pdf", "data": b64(PDF)}] * 3,
            [{"name": "x.pdf", "media_type": "application/pdf", "data": ""}],
            "a file",
        ]
        for files in bad:
            with self.subTest(files=str(files)[:60]):
                with self.assertRaises(attachments.BadFile):
                    attachments.decode(files)

    def test_same_game_same_key_even_when_moved(self):
        game = {"day": "2026-12-12", "start": "13:00", "opponent": "Foxes (Lee)",
                "home": False, "location": "North Gym"}
        moved = {**game, "start": "15:00", "location": "South Gym"}
        self.assertEqual(schedule_import.game_key("Owls (Grant)", game),
                         schedule_import.game_key("Owls (Grant)", moved))
        uid = schedule_import.uid("x")
        self.assertTrue(set(uid) <= set("0123456789abcdefghijklmnopqrstuv"))


def _sample_path():
    named = os.environ.get("HOME_BASE_SAMPLE_SCHEDULE")
    if named:
        return Path(named)
    found = sorted((Path(__file__).parent / "samples").glob("*.pdf"))
    return found[0] if found else None


@unittest.skipUnless(_sample_path() and _sample_path().is_file(),
                     "no real schedule PDF in tests/samples/")
class RealScheduleTest(unittest.TestCase):
    """A real league's schedule: every game row is read, and every team's
    games come out home or away."""

    def test_every_row_and_every_team(self):
        text = attachments.text_of("application/pdf", _sample_path().read_bytes())
        lines = [line for line in text.splitlines()
                 if schedule_import._ROW.match(line) and " at " in line]
        rows = schedule_import.games(text, TODAY)
        self.assertGreater(len(rows), 0)
        self.assertEqual(len(rows), len(lines))
        teams = schedule_import.teams_in(rows)
        total = 0
        for team in teams:
            self.assertEqual(schedule_import.find_team(team, teams), [team])
            games = schedule_import.for_team(rows, team)
            self.assertTrue(games, team)
            total += len(games)
            for event in schedule_import.events(team, games):
                self.assertRegex(event["title"], r" (vs|at) .* \((home|away)\)$")
        self.assertEqual(total, 2 * len(rows))


class ImportFlowTest(Base):
    """From a dropped PDF to games on the calendar, through the agent."""

    def read(self, team=None, file_id=1, **more):
        self.model.add(uses(tool_use("r1", "read_schedule_file",
                                     {"file_id": file_id, **({"team": team} if team else {}),
                                      **more})),
                       ends("Here are the games."))

    def test_file_is_saved_and_the_model_is_told_how_to_read_it(self):
        self.model.add(ends("Which team?"))
        events = self.send_file(self.nic, "add our games to the calendar")
        thread_id = events[0]["id"]
        saved = self.store.messages(thread_id)[0]["content"]
        self.assertEqual(saved[0], {"type": "file", "file_id": 1, "name": "Winter League.pdf"})
        sent = self.model.calls[0]["messages"][0]["content"]
        self.assertIn("read_schedule_file using file_id 1", sent[0]["text"])
        self.assertEqual(sent[1]["text"], "add our games to the calendar")
        self.assertEqual(self.store.list_threads(self.nic["id"])[0]["title"],
                         "add our games to the calendar")

    def test_without_a_team_it_asks(self):
        self.read()
        self.send_file(self.nic, "add these")
        result = json.loads(self.model.calls[1]["messages"][-1]["content"][0]["content"])
        self.assertIn("Which team", result["problem"])
        self.assertEqual(len(result["teams_in_file"]), 4)

    def test_import_links_a_game_added_by_hand(self):
        # Somebody already typed the first game into Google Calendar.
        self.calendar = FakeCalendar(by_hand=[("handmade1", {
            "title": "Sam basketball: Owls at Foxes", "day": "2026-12-12", "start": "13:00"})])
        self.read("Owls", who="Sam", activity="basketball")
        self.send_file(self.nic, "Sam's on the Owls, add their games")
        result = json.loads(self.model.calls[1]["messages"][-1]["content"][0]["content"])
        self.assertEqual((result["team"], result["games"]), ("Owls (Grant)", 3))
        self.assertEqual(result["status"], ["new"] * 3)

        # Saving the team runs straight away; adding waits for a parent.
        self.assertEqual(guards.access_for("save_team"), guards.SAFE)
        self.assertEqual(guards.access_for("add_calendar_events"), guards.NEEDS_APPROVAL)
        thread_id = self.store.list_threads(self.nic["id"])[0]["id"]
        self.model.add(uses(
            tool_use("s1", "save_team", {"who": "Sam", "team": "Owls (Grant)",
                                         "activity": "basketball"}),
            tool_use("a1", "add_calendar_events", {"events": result["events"]})))
        events = list(self.agent().send(self.nic, thread_id, "yes add them"))
        self.assertEqual(events[-1], {"type": "waiting"})
        self.assertEqual(self.calendar.calls, [])
        self.assertEqual(self.store.list_teams(),
                         [{"who": "Sam", "team": "Owls (Grant)", "activity": "basketball"}])

        call_id = next(e["call_id"] for e in events if e["type"] == "approval")
        self.model.add(ends("Added 2, 1 was already there."))
        list(self.agent().decide(self.nic, call_id, True))
        added = json.loads(self.store.get_tool_call(call_id)["result"])
        self.assertEqual(len(added["added"]), 2)
        self.assertEqual(len(added["linked"]), 1)
        self.assertEqual(len(self.calendar.events), 3)   # not 4: the hand-made one is kept
        self.assertEqual([c[0] for c in self.calendar.calls], ["insert", "insert"])
        saved = self.store.calendar_events("2026-12-01", "2027-02-01")
        self.assertEqual(len(saved), 3)
        self.assertEqual(saved[0]["provider_id"], "handmade1")

    def test_a_kids_import_waits_for_a_parent(self):
        self.read("Owls", who="Hudson")
        self.send_file(self.hudson, "my games")
        result = json.loads(self.model.calls[1]["messages"][-1]["content"][0]["content"])
        thread_id = self.store.list_threads(self.hudson["id"])[0]["id"]
        self.model.add(uses(tool_use("a1", "add_calendar_events", {"events": result["events"]})))
        events = list(self.agent().send(self.hudson, thread_id, "add them"))
        approval = next(e for e in events if e["type"] == "approval")
        self.assertFalse(approval["can_decide"])
        self.assertEqual(self.calendar.calls, [])

    def test_saved_team_is_used_and_a_newer_schedule_updates_games(self):
        self.store.save_team("Sam", "Owls (Grant)", "basketball", self.nic["id"])
        self.read()
        self.send_file(self.nic, "here's the schedule")
        first = json.loads(self.model.calls[1]["messages"][-1]["content"][0]["content"])
        self.assertEqual((first["team"], first["who"], first["activity"]),
                         ("Owls (Grant)", "Sam", "basketball"))
        family_calendar.add(self.store, first["events"], self.nic["id"], self.calendar)
        self.assertEqual(len(self.calendar.events), 3)

        # The league moves one game and drops another.
        newer = [line.replace("8:00 pm", "6:00 pm") for line in LEAGUE
                 if "01/09/27" not in line]
        self.model = FakeModel()
        self.read(file_id=2)
        self.send_file(self.nic, "updated schedule", data=make_pdf(newer), name="Winter v2.pdf")
        second = json.loads(self.model.calls[1]["messages"][-1]["content"][0]["content"])
        self.assertEqual(second["status"][0], "already on the calendar")
        self.assertTrue(second["status"][1].startswith("changed (was 20:00"))
        self.assertEqual([g["day"] for g in second["not_in_this_file"]], ["2027-01-09"])

        result = family_calendar.add(self.store, second["events"], self.nic["id"],
                                     self.calendar)
        self.assertEqual(len(result["updated"]), 1)
        self.assertEqual(len(result["already_there"]), 1)
        self.assertEqual(len(self.calendar.events), 3)   # moved, not added again
        moved = self.store.calendar_events("2027-01-07", "2027-01-07")[0]
        self.assertEqual((moved["start"], moved["end"]), ("18:00", "19:00"))

        gone = second["not_in_this_file"][0]["event_id"]
        family_calendar.remove(self.store, gone, self.calendar)
        self.assertEqual(len(self.calendar.events), 2)
        self.assertEqual(len(self.store.team_events("Owls (Grant)")), 2)

    def test_without_a_calendar_app_events_stay_with_sidney(self):
        self.store.save_team("Sam", "Owls (Grant)", "basketball", self.nic["id"])
        rows = schedule_import.games(attachments.pdf_text(PDF), TODAY)
        events = schedule_import.events("Owls (Grant)",
                                        schedule_import.for_team(rows, "Owls (Grant)"), "Sam")
        result = family_calendar.add(self.store, events, self.nic["id"])  # none set up
        self.assertEqual(len(result["added"]), 3)
        self.assertIn("no calendar app", result["calendar"])
        again = family_calendar.add(self.store, events, self.nic["id"])
        self.assertEqual(len(again["already_there"]), 3)

    def test_bad_events_are_refused(self):
        for event in [{"title": "x", "day": "12/12"}, {"title": "", "day": "2026-12-12"},
                      {"title": "x", "day": "2026-12-12", "start": "7pm"},
                      {"title": "x", "day": "2026-12-12", "end": "19:00"}]:
            with self.subTest(event=event):
                with self.assertRaises(ValueError):
                    family_calendar.add(self.store, [event], self.nic["id"], self.calendar)


class WhatsOnTest(Base):
    def setUp(self):
        super().setUp()
        family_calendar.add(self.store, [
            {"title": "Sam basketball: Owls at Foxes (away)", "day": "2026-12-07",
             "start": "19:00", "end": "20:00", "location": "North Gym", "who": "Sam"},
            {"title": "Pizza night", "day": "2026-12-08"},
            {"title": "Ava recital", "day": "2026-12-08", "start": "18:00", "who": "Ava"},
            {"title": "Later", "day": "2026-12-20"},
        ], self.nic["id"], self.calendar)

    def list_calendar(self, **args):
        from app import tools
        ctx = tools.Context(store=self.store, user=self.nic, today=TODAY, calendar=self.calendar)
        output, is_error = tools.run("list_calendar", args, ctx)
        self.assertFalse(is_error, output)
        return json.loads(output)

    def test_next_week_with_homework_from_the_homework_skill(self):
        def due_between(store, first_day, last_day, who=None):
            self.assertEqual((first_day, last_day), ("2026-12-05", "2026-12-11"))
            return [{"who": "Sam", "class": "Science 7", "title": "Cell model",
                     "due": "2026-12-08", "status": "not collected"}]

        homework = types.ModuleType("app.homework")
        homework.due_between = due_between
        with mock.patch.dict(sys.modules, {"app.homework": homework}):
            got = self.list_calendar()
        self.assertEqual([e["when"] for e in got["events"]], [
            "Mon Dec 7, 7:00 PM: Sam basketball: Owls at Foxes (away), North Gym",
            "Tue Dec 8: Pizza night",
            "Tue Dec 8, 6:00 PM: Ava recital"])
        self.assertEqual(got["homework_due"][0]["title"], "Cell model")

    def test_one_persons_week_keeps_family_events(self):
        got = self.list_calendar(who="Sam")
        self.assertEqual([e["who"] for e in got["events"]], ["Sam", ""])

    def test_no_homework_skill_yet_means_no_homework(self):
        with mock.patch.dict(sys.modules, {"app.homework": None}):
            self.assertEqual(self.list_calendar()["homework_due"], [])

    def test_a_broken_homework_skill_doesnt_break_the_calendar(self):
        homework = types.ModuleType("app.homework")
        homework.due_between = mock.Mock(side_effect=RuntimeError("PowerSchool down"))
        with mock.patch.dict(sys.modules, {"app.homework": homework}):
            with self.assertLogs("home_base.calendar", level="ERROR"):
                self.assertEqual(self.list_calendar()["homework_due"], [])


class ServerFileTest(Base):
    def setUp(self):
        super().setUp()
        self.client = TestClient(create_app(self.store, self.model, routing=False))

    def login(self, name, password):
        self.client.cookies.clear()
        self.assertEqual(self.client.post(
            "/api/login", json={"name": name, "password": password}).status_code, 200)

    def test_send_a_schedule_reopen_and_download_it(self):
        self.login("Nic", "correct horse")
        self.model.add(ends("Which team is yours?"))
        events = events_of(self.client.post("/api/chat", json={"text": "", "files": [
            {"name": "Winter League.pdf", "media_type": "application/pdf", "data": b64(PDF)}]}))
        thread_id = events[0]["id"]
        self.assertEqual(events[-1]["type"], "done")
        items = self.client.get(f"/api/threads/{thread_id}").json()["items"]
        self.assertEqual(items[0], {"role": "user", "file_id": 1,
                                    "file_name": "Winter League.pdf"})
        got = self.client.get("/api/files/1")
        self.assertEqual(got.content, PDF)
        self.assertIn('filename="Winter League.pdf"', got.headers["content-disposition"])
        self.login("Hudson", "kid password")
        self.assertEqual(self.client.get("/api/files/1").status_code, 404)

    def test_a_bad_file_is_refused_before_anything_is_saved(self):
        self.login("Nic", "correct horse")
        response = self.client.post("/api/chat", json={"text": "hi", "files": [
            {"name": "x.pdf", "media_type": "application/pdf", "data": b64(b"nope")}]})
        self.assertEqual(response.status_code, 400)
        self.assertIn("isn't a PDF", response.json()["error"])
        self.assertEqual(self.model.calls, [])


class GoogleCalendarTest(unittest.TestCase):
    """gcal.GoogleCalendar against a stand-in for Google's servers."""

    def setUp(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
        self.requests = []
        self.existing = []
        self.conflict = False
        client = httpx.Client(transport=httpx.MockTransport(self.handle))
        self.google = gcal.GoogleCalendar(
            "family@group.calendar.google.com",
            {"type": "service_account", "client_email": "robot@x.iam.gserviceaccount.com",
             "private_key": pem}, home_zone(), client=client)
        self.event = {"title": "Sam basketball: Owls vs Hawks (home)", "day": "2027-01-07",
                      "start": "20:00", "end": "21:00", "location": "South Elementary",
                      "notes": "Hawks at Owls."}

    def handle(self, request):
        self.requests.append(request)
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        self.assertEqual(request.headers["authorization"], "Bearer tok")
        if request.method == "GET":
            return httpx.Response(200, json={"items": self.existing})
        if request.method == "POST" and self.conflict:
            return httpx.Response(409, json={"error": "duplicate"})
        return httpx.Response(200, json={"id": "x"})

    def test_insert_sends_home_time_and_our_id(self):
        self.google.insert(self.event, "hbabc123")
        token, insert = self.requests
        self.assertIn(b"jwt-bearer", token.content)
        body = json.loads(insert.content)
        self.assertEqual(body["id"], "hbabc123")
        self.assertEqual(body["start"], {"dateTime": "2027-01-07T20:00:00",
                                         "timeZone": home_zone().key})
        self.assertEqual(body["end"]["dateTime"], "2027-01-07T21:00:00")
        self.assertEqual(body["summary"], self.event["title"])
        self.assertIn("family%40group.calendar.google.com", str(insert.url))

    def test_already_there_is_updated_not_doubled(self):
        self.conflict = True
        self.google.insert(self.event, "hbabc123")
        self.assertEqual([r.method for r in self.requests[1:]], ["POST", "PATCH"])

    def test_finds_a_game_typed_in_by_hand(self):
        self.existing = [
            {"id": "other", "summary": "Dentist", "start": {"dateTime": "2027-01-07T20:00:00-05:00"}},
            {"id": "typed", "summary": "Sam basketball: Owls vs Hawks",
             "start": {"dateTime": "2027-01-08T01:00:00Z"}},   # 8 PM Eastern
        ]
        self.assertEqual(self.google.find_same(self.event, ["Owls", "Hawks"]), "typed")
        self.assertIsNone(self.google.find_same(self.event, ["Owls", "Bears"]))

    def test_all_day_and_late_events(self):
        all_day = self.google._body({"title": "Tournament", "day": "2027-01-09"})
        self.assertEqual(all_day["start"], {"date": "2027-01-09"})
        self.assertEqual(all_day["end"], {"date": "2027-01-10"})
        late = self.google._body({"title": "Late", "day": "2027-01-09", "start": "23:30"})
        self.assertEqual(late["end"]["dateTime"], "2027-01-10T00:30:00")

    def test_settings_are_checked(self):
        with mock.patch.dict(os.environ, {"GOOGLE_CALENDAR_ID": "", "HOME_BASE_CALENDAR": "google",
                                          "GOOGLE_SERVICE_ACCOUNT_FILE": ""}):
            with self.assertRaises(gcal.NotSetUp):
                gcal.GoogleCalendar.from_env(home_zone())
        with mock.patch.dict(os.environ, {"HOME_BASE_CALENDAR": "outlook"}):
            with self.assertRaises(family_calendar.NotSetUp):
                family_calendar.provider()


if __name__ == "__main__":
    unittest.main()
