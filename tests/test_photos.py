"""Photos in a chat, and the pantry list a photo fills in.

    python3 -m unittest tests.test_photos
"""

import base64
import json
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from starlette.testclient import TestClient

from app import config, guards, images, tools
from app.agent import Agent
from app.model import to_openai_messages
from app.router import Router
from app.server import create_app
from app.store import Store
from tests.test_app import FakeModel, ends, events_of, tool_use, uses

JPEG = b"\xff\xd8\xff\xe0" + b"photo bytes"
PNG = b"\x89PNG\r\n\x1a\n" + b"png bytes"
TODAY = date(2026, 12, 4)

# "small" can't read photos; "medium" and "large" can.
PHOTO_MODELS = {
    "router": "small", "rules": "small", "fallback": "medium", "default": "large",
    "providers": {"anthropic": {"key": "TEST_KEY"}},
    "models": [
        {"name": "small", "provider": "anthropic", "id": "small-model", "use_for": "small jobs"},
        {"name": "medium", "provider": "anthropic", "id": "medium-model", "use_for": "medium jobs",
         "images": True},
        {"name": "large", "provider": "anthropic", "id": "large-model", "use_for": "large jobs",
         "images": True},
    ],
}


def catalog(data=PHOTO_MODELS):
    return config.from_dict(data, {"TEST_KEY": "x"})


def b64(data):
    return base64.b64encode(data).decode()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "test.db")
        self.store.set_user("Nic", "correct horse", "parent")
        self.store.set_user("Hudson", "kid password")
        users = {u["name"]: u for u in self.store.list_users()}
        self.nic, self.hudson = users["Nic"], users["Hudson"]
        self.model = FakeModel(catalog=catalog())

    def tearDown(self):
        self.tmp.cleanup()

    def agent(self, routing=True):
        return Agent(self.store, self.model, router=Router(self.model) if routing else None,
                     today=TODAY)


class DecodeTest(unittest.TestCase):
    def test_good_photos(self):
        got = images.decode([{"media_type": "image/jpeg", "data": b64(JPEG)},
                             {"media_type": "image/png", "data": b64(PNG)}])
        self.assertEqual(got, [("image/jpeg", JPEG), ("image/png", PNG)])
        self.assertEqual(images.decode(None), [])

    def test_bad_photos_are_refused(self):
        bad = [
            [{"media_type": "image/heic", "data": b64(JPEG)}],          # kind not taken
            [{"media_type": "image/jpeg", "data": "not base64!"}],      # garbled
            [{"media_type": "image/png", "data": b64(JPEG)}],           # says PNG, is JPEG
            [{"media_type": "image/jpeg", "data": b64(b"<script>")}],   # not a photo at all
            [{"media_type": "image/webp", "data": b64(b"RIFF1234WAVE")}],
            [{"media_type": "image/jpeg", "data": b64(JPEG)}] * (images.MAX_IMAGES + 1),
            [{"media_type": "image/jpeg",
              "data": b64(JPEG + b"0" * images.MAX_BYTES)}],            # too big
            "a photo",
        ]
        for images_in in bad:
            with self.subTest(images_in=str(images_in)[:60]):
                with self.assertRaises(images.BadImage):
                    images.decode(images_in)


class CatalogTest(unittest.TestCase):
    def test_which_models_read_photos(self):
        cat = catalog()
        self.assertEqual(cat.names(images=True), ["medium", "large"])
        self.assertFalse(cat.sees_images("small"))
        self.assertEqual(cat.for_images("small"), "medium")
        self.assertEqual(cat.for_images("large"), "large")
        self.assertEqual(cat.next_after("small", images=True), "medium")
        self.assertIsNone(cat.next_after("large", images=True))

    def test_shipped_models_file(self):
        cat = config.load(env={"ANTHROPIC_API_KEY": "x", "OPENROUTER_API_KEY": "y"})
        self.assertEqual(cat.names(images=True), ["haiku", "sonnet", "opus"])
        self.assertFalse(cat.sees_images("deepseek-flash"))


class AgentPhotoTest(Base):
    def test_photo_is_saved_and_sent_to_a_model_that_reads_photos(self):
        self.model.route_answer = {"model": "medium", "reason": "pantry photo"}
        self.model.add(ends("I see rice and beans."))
        events = list(self.agent().send(self.nic, None, "our pantry", [("image/jpeg", JPEG)]))
        thread_id = events[0]["id"]

        # The router only got the models that read photos, and knew a photo came.
        self.assertIn("[1 photo attached] our pantry", self.model.route_calls[0])
        self.assertEqual(self.model.calls[0]["model"], "medium")

        # Saved as a pointer, sent as the photo itself, before the words.
        saved = self.store.messages(thread_id)[0]["content"]
        self.assertEqual(saved[0]["type"], "image")
        self.assertIn("image_id", saved[0])
        sent = self.model.calls[0]["messages"][0]["content"]
        self.assertEqual(sent[0]["source"], {"type": "base64", "media_type": "image/jpeg",
                                             "data": b64(JPEG)})
        self.assertEqual(sent[1], {"type": "text", "text": "our pantry"})

    def test_router_picking_a_text_only_model_is_impossible_for_a_photo(self):
        # The schema the router answers in only lists models that read photos.
        names = []
        original = self.model.route

        def route(system, text, schema):
            names.extend(schema["properties"]["model"]["enum"])
            return original(system, text, schema)

        self.model.route = route
        self.model.route_answer = {"model": "medium", "reason": "x"}
        self.model.add(ends("ok"))
        list(self.agent().send(self.nic, None, "add these", [("image/jpeg", JPEG)]))
        self.assertEqual(names, ["medium", "large"])  # "add these" skipped the rules too

    def test_router_failing_falls_back_to_a_photo_model(self):
        data = {**PHOTO_MODELS, "fallback": "small"}
        self.model = FakeModel(catalog=catalog(data))
        self.model.route_answer = RuntimeError("down")
        self.model.add(ends("ok"))
        list(self.agent().send(self.nic, None, "", [("image/jpeg", JPEG)]))
        self.assertEqual(self.model.calls[0]["model"], "medium")

    def test_photo_with_no_words_is_fine_and_titles_the_chat(self):
        self.model.add(ends("That's the fridge."))
        events = list(self.agent(routing=False).send(self.nic, None, "  ", [("image/jpeg", JPEG)]))
        self.assertEqual(self.store.get_thread(events[0]["id"])["title"], "Photo")
        self.assertEqual(self.model.calls[0]["model"], "large")
        # Words alone still need words.
        with self.assertRaises(guards.Rejected):
            list(self.agent().send(self.nic, None, "  "))

    def test_no_model_reads_photos(self):
        data = {**PHOTO_MODELS, "models": [{**m, "images": False} for m in PHOTO_MODELS["models"]]}
        self.model = FakeModel(catalog=catalog(data))
        with self.assertRaises(guards.Rejected) as err:
            list(self.agent().send(self.nic, None, "pantry", [("image/jpeg", JPEG)]))
        self.assertIn("can read photos", str(err.exception))

    def test_a_later_text_only_turn_gets_a_note_instead_of_the_photo(self):
        self.model.route_answer = {"model": "medium", "reason": "photo"}
        self.model.add(ends("Rice and beans."), ends("You're welcome."))
        agent = self.agent()
        thread_id = list(agent.send(self.nic, None, "pantry", [("image/jpeg", JPEG)]))[0]["id"]
        self.model.route_answer = {"model": "small", "reason": "chat"}
        list(agent.send(self.nic, thread_id, "cool, so what's for dinner"))
        self.assertEqual(self.model.calls[1]["model"], "small")
        first = self.model.calls[1]["messages"][0]["content"]
        self.assertEqual(first[0], {"type": "text", "text": images.NOT_SEEN})

    def test_moving_up_from_a_photo_turn_skips_text_only_models(self):
        data = {**PHOTO_MODELS, "models": [
            {**PHOTO_MODELS["models"][1], "name": "eyes1"},
            {**PHOTO_MODELS["models"][0], "name": "blind"},
            {**PHOTO_MODELS["models"][2], "name": "eyes2"}],
            "router": "eyes1", "rules": "eyes1", "fallback": "eyes2", "default": "eyes2"}
        self.model = FakeModel(catalog=catalog(data))
        self.model.route_answer = {"model": "eyes1", "reason": "x"}
        self.model.add(RuntimeError("busy"), ends("ok"))
        list(self.agent().send(self.nic, None, "pantry", [("image/jpeg", JPEG)]))
        self.assertEqual([c["model"] for c in self.model.calls], ["eyes1", "eyes2"])

    def test_openrouter_format_sends_photos_as_data_urls(self):
        messages = [{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                         "data": "QUJD"}},
            {"type": "text", "text": "what's this"}]}]
        out = to_openai_messages("sys", messages)
        self.assertEqual(out[1]["content"], [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}},
            {"type": "text", "text": "what's this"}])


class PantryTest(Base):
    def run_tool(self, user, tool, **args):
        ctx = tools.Context(store=self.store, user=user, today=TODAY)
        output, is_error = tools.run(tool, args, ctx)
        self.assertFalse(is_error, output)
        return output

    def test_photo_save_is_tagged_safe(self):
        self.assertEqual(guards.access_for("save_pantry_photo"), guards.SAFE)

    def test_photo_adds_updates_and_never_removes(self):
        self.run_tool(self.nic, "add_pantry_item", name="Black beans", quantity="1 can",
                      location="pantry")
        self.run_tool(self.nic, "add_pantry_item", name="peanut butter", location="pantry")
        self.run_tool(self.nic, "add_pantry_item", name="milk", location="fridge")

        out = json.loads(self.run_tool(self.nic, "save_pantry_photo", location="Pantry", items=[
            {"name": "black bean", "quantity": "3 cans"},
            {"name": "rice", "quantity": "half a bag"},
            {"name": "pasta"}]))

        self.assertEqual(out["added"], ["rice", "pasta"])
        self.assertEqual(out["updated"], ["Black beans"])  # matched despite the plural
        # In the pantry before, not in this photo: listed, not removed.
        self.assertEqual([i["name"] for i in out["not_seen"]], ["peanut butter"])
        items = {i["name"]: i for i in self.store.pantry_items()}
        self.assertEqual(set(items), {"Black beans", "peanut butter", "milk", "rice", "pasta"})
        self.assertEqual(items["Black beans"]["quantity"], "3 cans")
        self.assertEqual(items["Black beans"]["last_seen"], "2026-12-04")
        self.assertEqual(items["rice"]["location"], "pantry")
        self.assertIsNone(items["pasta"]["quantity"])

    def test_list_by_place_and_keep_what_was_left_out(self):
        self.run_tool(self.nic, "add_pantry_item", name="eggs", quantity="a dozen", location="fridge")
        self.run_tool(self.nic, "add_pantry_item", name="eggs")  # no quantity: keeps a dozen
        fridge = json.loads(self.run_tool(self.nic, "list_pantry", location="fridge"))
        self.assertEqual(fridge, [{"name": "eggs", "quantity": "a dozen", "location": "fridge",
                                   "last_seen": "2026-12-04"}])
        self.assertIn("Nothing is saved", self.run_tool(self.nic, "list_pantry", location="freezer"))

    def test_bad_photo_input(self):
        ctx = tools.Context(store=self.store, user=self.nic, today=TODAY)
        for args in ({"location": "pantry", "items": []},
                     {"location": " ", "items": [{"name": "rice"}]},
                     {"location": "pantry", "items": ["rice"]}):
            with self.subTest(args=args):
                _, is_error = tools.run("save_pantry_photo", args, ctx)
                self.assertTrue(is_error)
        self.assertEqual(self.store.pantry_items(), [])

    def test_old_pantry_table_gets_the_new_columns(self):
        path = Path(self.tmp.name) / "old.db"
        db = sqlite3.connect(path)
        db.executescript("""
            CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, password_hash TEXT,
                                role TEXT, created_at REAL);
            CREATE TABLE pantry_items (name TEXT PRIMARY KEY COLLATE NOCASE,
                                       added_by INTEGER, created_at REAL NOT NULL);
            INSERT INTO pantry_items VALUES ('rice', NULL, 1);
        """)
        db.commit()
        db.close()
        store = Store(path)
        self.assertEqual(store.pantry_items(), [{"name": "rice", "quantity": None,
                                                 "location": None, "last_seen": None}])
        store.save_pantry("rice", None, "2 bags", "pantry", "2026-12-04")
        self.assertEqual(store.pantry_items()[0]["quantity"], "2 bags")

    def test_through_the_agent_photo_save_runs_without_approval(self):
        self.model.route_answer = {"model": "medium", "reason": "photo"}
        self.model.add(
            uses(tool_use("t1", "save_pantry_photo",
                          {"location": "pantry", "items": [{"name": "rice"}]})),
            ends("Saved 1 thing from the pantry."))
        events = list(self.agent().send(self.hudson, None, "", [("image/jpeg", JPEG)]))
        self.assertNotIn("approval", [e["type"] for e in events])
        self.assertEqual([i["name"] for i in self.store.pantry_items()], ["rice"])


class ServerPhotoTest(Base):
    def setUp(self):
        super().setUp()
        self.client = TestClient(create_app(self.store, self.model, routing=False))

    def login(self, name, password):
        self.client.cookies.clear()
        self.assertEqual(self.client.post(
            "/api/login", json={"name": name, "password": password}).status_code, 200)

    def test_send_a_photo_reopen_and_fetch_it(self):
        self.login("Nic", "correct horse")
        self.model.add(ends("That's the pantry."))
        events = events_of(self.client.post("/api/chat", json={
            "text": "pantry", "images": [{"media_type": "image/jpeg", "data": b64(JPEG)}]}))
        thread_id = events[0]["id"]
        self.assertEqual(events[-1], {"type": "done", "text": "That's the pantry."})

        items = self.client.get(f"/api/threads/{thread_id}").json()["items"]
        self.assertEqual(items[0]["role"], "user")
        image_id = items[0]["image_id"]
        self.assertEqual(items[1], {"role": "user", "text": "pantry"})

        photo = self.client.get(f"/api/images/{image_id}")
        self.assertEqual(photo.status_code, 200)
        self.assertEqual(photo.content, JPEG)
        self.assertEqual(photo.headers["content-type"], "image/jpeg")

        # Someone else can't see it, and nobody signed out can.
        self.login("Hudson", "kid password")
        self.assertEqual(self.client.get(f"/api/images/{image_id}").status_code, 404)
        self.client.cookies.clear()
        self.assertEqual(self.client.get(f"/api/images/{image_id}").status_code, 401)

    def test_a_bad_photo_is_refused_before_anything_is_saved(self):
        self.login("Nic", "correct horse")
        response = self.client.post("/api/chat", json={
            "text": "hi", "images": [{"media_type": "image/jpeg", "data": b64(b"nope")}]})
        self.assertEqual(response.status_code, 400)
        self.assertIn("isn't the kind of photo", response.json()["error"])
        self.assertEqual(self.client.get("/api/threads").json(), [])
        self.assertEqual(self.model.calls, [])


if __name__ == "__main__":
    unittest.main()
