"""Offline tests for check-ins, devices and Apple push. Apple is replaced by
a mock transport and the model by test_app's stand-in, so nothing leaves
the computer.

    python3 -m unittest tests.test_push
"""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from starlette.testclient import TestClient

from app import push
from app.agent import Agent
from app.push import APNs, Notifier, build_payload, preview, valid_topic, valid_token
from app.scheduler import Scheduler, describe, parse_days, parse_time
from app.server import create_app, thread_view
from tests.test_app import Base, ends, events_of, text, tool_use, uses

HOME = ZoneInfo("America/New_York")
TOKEN = "ab" * 32


def at(day, hour, minute=0):
    """A time on Thursday Dec 3 2026 (day=3) and the days around it."""
    return datetime(2026, 12, day, hour, minute, tzinfo=HOME)


class FakeNotifier:
    def __init__(self):
        self.sent = []

    def notify(self, user_id, body, title="SidneyBot", data=None, category=None):
        self.sent.append({"user_id": user_id, "body": body, "title": title, "data": data,
                          "category": category})
        return 1


class ParsingTest(Base):
    def test_times(self):
        for said, saved in [("7", "07:00"), ("7:30", "07:30"), ("7am", "07:00"),
                            ("4:15 pm", "16:15"), ("12am", "00:00"), ("12pm", "12:00"),
                            ("19:30", "19:30")]:
            self.assertEqual(parse_time(said), saved, said)
        for bad in ("25:00", "13pm", "noonish", "7:75"):
            with self.assertRaises(ValueError):
                parse_time(bad)

    def test_days(self):
        self.assertEqual(parse_days("weekdays"), "mon,tue,wed,thu,fri")
        self.assertEqual(parse_days("Every day"), "mon,tue,wed,thu,fri,sat,sun")
        self.assertEqual(parse_days("mon-thu"), "mon,tue,wed,thu")
        self.assertEqual(parse_days("fri-mon"), "mon,fri,sat,sun")
        self.assertEqual(parse_days("Tuesday and Thursday"), "tue,thu")
        self.assertEqual(parse_days("wed, mon"), "mon,wed")
        with self.assertRaises(ValueError):
            parse_days("someday")

    def test_describe(self):
        schedule = {"name": "Morning brief", "at": "07:00", "days": "mon,tue,wed,thu,fri"}
        self.assertEqual(describe(schedule), "Morning brief, weekdays at 7:00 AM")
        schedule.update(days="sat", at="16:30", enabled=False)
        self.assertEqual(describe(schedule), "Morning brief, sat at 4:30 PM (paused)")

    def test_preview_is_one_plain_short_line(self):
        self.assertEqual(preview("**Good morning!**\n\n- Dinner vote is open\n- [List](x)"),
                         "Good morning! Dinner vote is open List")
        long = preview("word " * 100)
        self.assertLessEqual(len(long), push.BODY_CHARS)
        self.assertTrue(long.endswith("…"))

    def test_tokens_and_topics(self):
        self.assertTrue(valid_token(TOKEN))
        self.assertFalse(valid_token("not hex"))
        self.assertTrue(valid_topic("com.example.homebase", "com.example.homebase"))
        self.assertTrue(valid_topic("com.example.homebase.watchkitapp", "com.example.homebase"))
        self.assertFalse(valid_topic("com.other.app", "com.example.homebase"))
        self.assertTrue(valid_topic("com.other.app", None))
        self.assertFalse(valid_topic("no spaces allowed.x y", None))


class SchedulerTest(Base):
    def setUp(self):
        super().setUp()
        self.notifier = FakeNotifier()
        self.scheduler = Scheduler(self.store, self.agent, self.notifier, zone=HOME)
        # Thursday Dec 3 2026, weekdays at 7.
        self.brief = self.store.add_schedule(self.nic["id"], "Morning brief", "07:00",
                                             parse_days("weekdays"), "Say good morning.")

    def test_due_only_on_its_days_from_its_time_for_two_hours_once(self):
        self.assertEqual(self.scheduler.due(at(3, 6, 59)), [])
        self.assertEqual([s["id"] for s in self.scheduler.due(at(3, 7))], [self.brief])
        self.assertEqual([s["id"] for s in self.scheduler.due(at(3, 8, 59))], [self.brief])
        self.assertEqual(self.scheduler.due(at(3, 9, 1)), [], "too late: wait for tomorrow")
        self.assertEqual(self.scheduler.due(at(5, 7, 30)), [], "Saturday isn't a weekday")

        self.model.add(ends("Morning, Nic!"))
        self.scheduler.run_due(at(3, 7, 0))
        self.assertEqual(self.scheduler.due(at(3, 7, 30)), [], "once a day")
        self.assertEqual(self.scheduler.run_due(at(3, 7, 30)), [])
        self.assertEqual([s["id"] for s in self.scheduler.due(at(4, 7, 0))], [self.brief])

    def test_paused_check_ins_dont_go_out(self):
        self.store.set_schedule_enabled(self.brief, False)
        self.assertEqual(self.scheduler.due(at(3, 7)), [])

    def test_check_in_writes_a_thread_and_notifies_that_person(self):
        self.model.add(ends("Morning, Nic! The dinner vote is open."))
        [(thread_id, message, _)] = self.scheduler.run_due(at(3, 7, 1))

        self.assertEqual(message, "Morning, Nic! The dinner vote is open.")
        self.assertEqual(self.notifier.sent, [{
            "user_id": self.nic["id"], "body": message, "title": "SidneyBot",
            "data": {"thread_id": thread_id}, "category": None}])
        thread = self.store.get_thread(thread_id, self.nic["id"])
        self.assertEqual(thread["title"], "Morning brief · Thu Dec 3")
        # The model saw the instructions; the person sees only SidneyBot's message.
        sent = self.model.calls[0]["messages"][0]["content"][0]["text"]
        self.assertIn("Say good morning.", sent)
        self.assertIn("Thursday December 3, 7:01 AM", sent)
        self.assertEqual(thread_view(self.store, thread_id, self.nic),
                         [{"role": "assistant", "text": message}])

    def test_replying_to_a_check_in_continues_it(self):
        self.model.add(ends("Morning!"), ends("Sure, added milk."))
        [(thread_id, _, _)] = self.scheduler.run_due(at(3, 7))
        list(self.agent.send(self.nic, thread_id, "add milk"))
        roles = [m["role"] for m in self.model.calls[1]["messages"]]
        self.assertEqual(roles, ["user", "assistant", "user"])

    def test_check_ins_only_look_things_up(self):
        self.store.save_grocery("eggs", "12", "dairy & eggs", self.nic["id"])
        self.model.add(
            uses(tool_use("t1", "list_groceries", {}),
                 tool_use("t2", "add_grocery_item", {"name": "milk"}),
                 tool_use("t3", "clear_groceries", {})),
            ends("Eggs are on the list. Want me to add milk?"))
        self.scheduler.run_due(at(3, 7))

        self.assertEqual([i["name"] for i in self.store.list_groceries()], ["eggs"])
        results = self.model.calls[1]["messages"][-1]["content"]
        self.assertFalse(results[0]["is_error"])
        self.assertTrue(results[1]["is_error"] and "only looks things up" in results[1]["content"])
        self.assertTrue(results[2]["is_error"])
        self.assertEqual(self.store.kids_waiting(), [])

    def test_a_failed_check_in_doesnt_stop_the_others(self):
        self.store.add_schedule(self.molly["id"], "Brief", "07:00", "thu", "Say hi.")
        self.model.add(RuntimeError("model is down"), ends("Hi Molly!"))
        with self.assertLogs("home_base.scheduler", "ERROR"):
            sent = self.scheduler.run_due(at(3, 7))
        self.assertEqual([s[1] for s in sent], ["Hi Molly!"])

    def test_people_set_their_own_check_ins_through_sidney(self):
        self.model.add(
            uses(tool_use("t1", "set_check_in", {"name": "Homework nudge", "time": "4pm",
                                                 "days": "mon-thu", "what": "Ask what's due."})),
            ends("Homework nudge, mon, tue, wed, thu at 4:00 PM."))
        list(self.agent.send(self.hudson, None, "remind me about homework at 4 on school days"))
        [mine] = self.store.schedules(user_id=self.hudson["id"])
        self.assertEqual((mine["at"], mine["days"]), ("16:00", "mon,tue,wed,thu"))

        # Nobody else's check-ins can be removed from your chat.
        self.model.add(uses(tool_use("t2", "remove_check_in", {"number": self.brief})), ends("No."))
        list(self.agent.send(self.hudson, None, "remove check-in 1"))
        self.assertIsNotNone(self.store.get_schedule(self.brief))


def ec_key():
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    return key, pem


class APNsTest(Base):
    def setUp(self):
        super().setUp()
        self.key, pem = ec_key()
        self.requests = []
        self.answers = []

        def handler(request):
            self.requests.append(request)
            status, body = self.answers.pop(0) if self.answers else (200, None)
            return httpx.Response(status, json=body)

        self.now = 1_000_000.0
        client = httpx.Client(transport=httpx.MockTransport(handler))
        self.apns = APNs("KEY1234567", "TEAM123456", pem, client=client, clock=lambda: self.now)
        session = self.store.start_session(self.nic["id"])
        self.store.save_device(TOKEN, session, "iphone", "com.example.homebase", False)
        self.store.save_device("cd" * 32, session, "watch", "com.example.homebase.watchkitapp", True)
        self.notifier = Notifier(self.store, self.apns)

    def test_sends_a_signed_request_to_each_device(self):
        self.assertEqual(self.notifier.notify(self.nic["id"], "Hi", data={"thread_id": 4}), 2)
        phone, watch = self.requests
        self.assertEqual(str(phone.url), f"https://api.push.apple.com/3/device/{TOKEN}")
        self.assertTrue(str(watch.url).startswith("https://api.sandbox.push.apple.com/3/device/"))
        self.assertEqual(phone.headers["apns-topic"], "com.example.homebase")
        self.assertEqual(watch.headers["apns-topic"], "com.example.homebase.watchkitapp")
        self.assertEqual(phone.headers["apns-push-type"], "alert")
        self.assertEqual(json.loads(phone.content), {
            "aps": {"alert": {"title": "SidneyBot", "body": "Hi"}, "sound": "default",
                    "thread-id": "thread-4"},
            "thread_id": 4})

        signed = phone.headers["authorization"].removeprefix("bearer ")
        self.assertEqual(jwt.get_unverified_header(signed)["kid"], "KEY1234567")
        claims = jwt.decode(signed, self.key.public_key(), algorithms=["ES256"],
                            options={"verify_iat": False})
        self.assertEqual(claims, {"iss": "TEAM123456", "iat": 1_000_000})
        self.assertEqual(watch.headers["authorization"], phone.headers["authorization"],
                         "the signed token is reused")

    def test_signed_token_is_remade_after_50_minutes_or_when_apple_says_so(self):
        first = self.apns.auth_token()
        self.now += 49 * 60
        self.assertEqual(self.apns.auth_token(), first)
        self.now += 2 * 60
        second = self.apns.auth_token()
        self.assertNotEqual(second, first)

        self.answers = [(403, {"reason": "ExpiredProviderToken"}), (200, None)]
        self.now += 1
        ok, _ = self.apns.send(self.store.devices_for(self.nic["id"])[0], build_payload("t", "b"))
        self.assertTrue(ok)
        self.assertEqual(len(self.requests), 2)

    def test_dead_tokens_are_forgotten_other_failures_kept(self):
        self.answers = [(410, {"reason": "Unregistered"}), (429, {"reason": "TooManyRequests"})]
        with self.assertLogs("home_base.push", "INFO"):
            self.assertEqual(self.notifier.notify(self.nic["id"], "Hi"), 0)
        [left] = self.store.devices_for(self.nic["id"])
        self.assertEqual(left["platform"], "watch")

    def test_without_push_set_up_it_only_logs(self):
        quiet = Notifier(self.store, None)
        with self.assertLogs("home_base.push", "INFO"):
            self.assertEqual(quiet.notify(self.nic["id"], "Hi"), 0)
        self.assertEqual(self.requests, [])

    def test_from_env_says_whats_missing(self):
        with self.assertRaises(push.NotSetUp) as err:
            APNs.from_env({"APNS_KEY_ID": "x"})
        self.assertIn("APNS_KEY_FILE", str(err.exception))
        with self.assertRaises(push.NotSetUp):
            APNs.from_env({"APNS_KEY_FILE": "/nope.p8", "APNS_KEY_ID": "x", "APNS_TEAM_ID": "y",
                           "APNS_BUNDLE_ID": "z.z"})


class AppServerTest(Base):
    """The routes the Swift app uses."""

    def setUp(self):
        super().setUp()
        self.notifier = FakeNotifier()
        self.client = TestClient(create_app(self.store, self.model, routing=False,
                                            notifier=self.notifier))

    def app_login(self, name="Nic", password="correct horse"):
        response = self.client.post("/api/login", json={"name": name, "password": password,
                                                        "client": "app"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("hb_session", response.cookies, "the app gets a token, not a cookie")
        return {"Authorization": f"Bearer {response.json()['token']}"}

    def register(self, auth, token=TOKEN, **extra):
        body = {"token": token, "platform": "iphone", "topic": "com.example.homebase",
                "sandbox": True, **extra}
        return self.client.post("/api/devices", json=body, headers=auth)

    def test_app_signs_in_with_a_bearer_token(self):
        auth = self.app_login()
        self.assertEqual(self.client.get("/api/me", headers=auth).json()["name"], "Nic")
        self.assertEqual(self.client.get("/api/me", headers={"Authorization": "Bearer nope"})
                         .status_code, 401)
        self.model.add(ends("Hi."))
        events = events_of(self.client.post("/api/chat", json={"text": "hi"}, headers=auth))
        self.assertEqual(events[-1], {"type": "done", "text": "Hi."})

    def test_devices_follow_the_sign_in(self):
        auth = self.app_login()
        self.assertEqual(self.register(auth).status_code, 200)
        self.assertEqual(self.register(auth).status_code, 200, "registering again is fine")
        [device] = self.store.devices_for(self.nic["id"])
        self.assertEqual((device["platform"], device["sandbox"]), ("iphone", True))

        for bad in ({"token": "zz"}, {"platform": "tv"}, {"topic": "not a bundle"},
                    {"sandbox": "yes"}):
            self.assertEqual(self.register(auth, **bad).status_code, 400, bad)
        self.assertEqual(self.register({}).status_code, 401)

        # Hudson signs in on the same iPad: it's his now.
        self.register(self.app_login("Hudson", "kid password"))
        self.assertEqual(self.store.devices_for(self.nic["id"]), [])
        self.assertEqual(len(self.store.devices_for(self.hudson["id"])), 1)

    def test_signing_out_stops_notifications(self):
        auth = self.app_login()
        self.register(auth)
        self.client.post("/api/logout", json={}, headers=auth)
        self.assertEqual(self.store.devices_for(self.nic["id"]), [])

    def test_removing_a_device_only_removes_your_own(self):
        nic = self.app_login()
        self.register(nic)
        molly = self.app_login("Molly", "battery staple")
        self.client.delete(f"/api/devices/{TOKEN}", headers=molly)
        self.assertEqual(len(self.store.devices_for(self.nic["id"])), 1)
        self.client.delete(f"/api/devices/{TOKEN}", headers=nic)
        self.assertEqual(self.store.devices_for(self.nic["id"]), [])

    def test_kids_requests_notify_parents_and_the_answer_notifies_the_kid(self):
        hudson = self.app_login("Hudson", "kid password")
        self.model.add(uses(text("Asking."), tool_use("t1", "clear_groceries", {})))
        events = events_of(self.client.post("/api/chat", json={"text": "clear the list"},
                                            headers=hudson))
        thread_id, call_id = events[0]["id"], events[2]["call_id"]
        self.assertEqual(sorted((n["user_id"], n["category"]) for n in self.notifier.sent),
                         sorted([(self.nic["id"], "APPROVAL"), (self.molly["id"], "APPROVAL")]))
        self.assertEqual(self.notifier.sent[0]["body"], "Hudson asked to clear groceries.")
        self.assertEqual(self.notifier.sent[0]["data"], {"call_id": call_id})

        self.notifier.sent.clear()
        self.model.add(ends("Cleared it."))
        nic = self.app_login()
        events_of(self.client.post(f"/api/approvals/{call_id}", json={"approve": True},
                                   headers=nic))
        self.assertEqual(self.notifier.sent, [{
            "user_id": self.hudson["id"], "body": "Cleared it.", "title": "SidneyBot",
            "data": {"thread_id": thread_id}, "category": None}])

    def test_parents_own_requests_notify_nobody(self):
        self.model.add(uses(tool_use("t1", "clear_groceries", {})), ends("Cleared."))
        nic = self.app_login()
        events = events_of(self.client.post("/api/chat", json={"text": "clear"}, headers=nic))
        call_id = next(e for e in events if e["type"] == "approval")["call_id"]
        events_of(self.client.post(f"/api/approvals/{call_id}", json={"approve": True},
                                   headers=nic))
        self.assertEqual(self.notifier.sent, [])


class AgentCheckInTest(Base):
    def test_check_in_runs_on_the_router_pick_and_logs_it(self):
        from app.router import Router

        agent = Agent(self.store, self.model, router=Router(self.model))
        self.model.route_answer = {"model": "medium", "reason": "a short summary"}
        self.model.add(ends("Hi!"))
        thread_id, message = agent.check_in(self.nic, "Brief", "Say hi.", at(3, 7))
        self.assertEqual(message, "Hi!")
        self.assertEqual(self.model.calls[0]["model"], "medium")
        [route] = self.store.routes()
        self.assertEqual(route["message"], "check-in: Brief")


if __name__ == "__main__":
    import unittest

    unittest.main()
