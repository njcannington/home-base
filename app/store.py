"""Everything saved: users, login sessions, threads (conversations), their
messages, tool calls waiting on approval, the routing log, the grocery
list, the pantry, photos sent in chats, the family's go-to meals, Publix deals the family found,
the weekly dinner plan and votes, a day's Kroger sales,
the phones, iPads and watches that get Sidney's notifications, the
check-ins Sidney sends on a schedule, and each kid's PowerSchool courses
and assignments (homework.py).

SQLite for now: one file (data/home-base.db, or HOME_BASE_DB). Every other
file goes through Store, so moving to Postgres later means rewriting this
file, not the app.
"""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "home-base.db"
SESSION_DAYS = 30

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'kid',   -- parent | kid
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS threads (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    thread_id INTEGER NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
    role TEXT NOT NULL,          -- user | assistant
    content TEXT NOT NULL,       -- JSON, exactly what goes to the model
    hidden INTEGER NOT NULL DEFAULT 0,  -- 1: sent to the model, not shown (a check-in's instructions)
    created_at REAL NOT NULL
);
-- One row per tool the model asked for. status: done | pending | approved | declined
CREATE TABLE IF NOT EXISTS tool_calls (
    id INTEGER PRIMARY KEY,
    thread_id INTEGER NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    tool_use_id TEXT NOT NULL,
    name TEXT NOT NULL,
    input TEXT NOT NULL,         -- JSON; an approved call runs exactly this
    access TEXT NOT NULL,
    status TEXT NOT NULL,
    result TEXT,
    is_error INTEGER NOT NULL DEFAULT 0,
    decided_by INTEGER REFERENCES users(id),
    created_at REAL NOT NULL
);
-- One row per routing pick, plus one per move up to a bigger model (see router.py).
-- source: rule | router | fallback | resume | escalation
CREATE TABLE IF NOT EXISTS routing_log (
    id INTEGER PRIMARY KEY,
    thread_id INTEGER NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    message TEXT NOT NULL,       -- start of the message that was routed ('' when not a new message)
    name TEXT NOT NULL,          -- the model's name in models.toml
    model TEXT NOT NULL,         -- the provider's model id
    source TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS grocery_items (
    name TEXT PRIMARY KEY COLLATE NOCASE,
    quantity TEXT NOT NULL,
    section TEXT NOT NULL,
    added_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    position INTEGER NOT NULL,
    meal TEXT,                   -- the chosen dinners it's for, if any
    pickup TEXT,                 -- the Kroger pickup day it's for, if any
    store TEXT                   -- publix | costco | kroger; none means the Kroger list
);
-- Deals the family spotted themselves ("Publix has bacon BOGO"), since
-- Publix has no API. They drop off after ends_on.
CREATE TABLE IF NOT EXISTS store_deals (
    store TEXT NOT NULL,         -- publix
    item TEXT NOT NULL COLLATE NOCASE,
    deal TEXT NOT NULL,          -- in their words: "BOGO", "$2.99/lb", "2 for $5"
    ends_on TEXT NOT NULL,       -- YYYY-MM-DD, the last day it's good
    added_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (store, item)
);
-- What's already at home, so the meal plan doesn't buy it again. Filled
-- by hand ("we have rice") or from a photo of the pantry or fridge.
CREATE TABLE IF NOT EXISTS pantry_items (
    name TEXT PRIMARY KEY COLLATE NOCASE,
    quantity TEXT,               -- rough: "2 cans", "half a bag", "low"
    location TEXT,               -- where it is: pantry, fridge, freezer...
    last_seen TEXT,              -- YYYY-MM-DD it was last said or seen to be there
    added_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at REAL NOT NULL,
    updated_at REAL
);
-- Photos sent in a chat. Messages point at them by id ({"type": "image",
-- "image_id": 3}); agent.py swaps the photo in when it calls a model.
CREATE TABLE IF NOT EXISTS images (
    id INTEGER PRIMARY KEY,
    thread_id INTEGER NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    media_type TEXT NOT NULL,    -- image/jpeg | image/png | image/webp | image/gif
    data BLOB NOT NULL,
    created_at REAL NOT NULL
);
-- Meals the family already likes, with what's in them and how to make
-- them. The weekly plan starts from these when their ingredients are on sale.
CREATE TABLE IF NOT EXISTS go_to_meals (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    ingredients TEXT NOT NULL,   -- JSON list of {name, quantity, section}
    how_to TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '[]',   -- JSON list: "seafood", "kid favorite", ...
    notes TEXT NOT NULL DEFAULT '',    -- swaps and the like
    last_chosen TEXT,            -- the week it was last picked for dinner
    added_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_at REAL NOT NULL
);
-- One plan per week (week = that Monday's date). status: voting | chosen
CREATE TABLE IF NOT EXISTS meal_plans (
    id INTEGER PRIMARY KEY,
    week TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,
    proposed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    chosen_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS meal_options (
    id INTEGER PRIMARY KEY,
    plan_id INTEGER NOT NULL REFERENCES meal_plans(id) ON DELETE CASCADE,
    number INTEGER NOT NULL,     -- what people vote with: 1, 2, 3...
    name TEXT NOT NULL,
    sale_items TEXT NOT NULL,    -- JSON list of the sale items it uses
    ingredients TEXT NOT NULL,   -- JSON list of {name, quantity, section}
    day TEXT,                    -- set when chosen
    pickup TEXT,
    go_to TEXT                   -- the go-to meal it came from, if any
);
CREATE TABLE IF NOT EXISTS meal_votes (
    option_id INTEGER NOT NULL REFERENCES meal_options(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (option_id, user_id)
);
-- Phones, iPads and watches signed in to the app, so Sidney can send them
-- notifications. Tied to the sign-in: signing out (or the sign-in running
-- out) stops that device's notifications.
CREATE TABLE IF NOT EXISTS devices (
    token TEXT PRIMARY KEY,      -- the Apple push token, as hex
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_hash TEXT NOT NULL REFERENCES sessions(token_hash) ON DELETE CASCADE,
    platform TEXT NOT NULL,      -- iphone | ipad | watch
    topic TEXT NOT NULL,         -- the app's bundle id (the watch app has its own)
    sandbox INTEGER NOT NULL,    -- 1: built from Xcode, so Apple's test push server
    updated_at REAL NOT NULL
);
-- Messages Sidney sends someone first, on a schedule (see scheduler.py).
CREATE TABLE IF NOT EXISTS schedules (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,          -- what it's called: "Morning brief"
    at TEXT NOT NULL,            -- HH:MM, home time (HOME_BASE_TZ)
    days TEXT NOT NULL,          -- mon,tue,wed,thu,fri
    prompt TEXT NOT NULL,        -- what Sidney is asked to write
    enabled INTEGER NOT NULL DEFAULT 1,
    last_run_on TEXT,            -- YYYY-MM-DD it last went out, so it's once a day
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at REAL NOT NULL
);
-- A day's Kroger sales, so every chat that day doesn't search again.
CREATE TABLE IF NOT EXISTS kroger_sales (
    day TEXT NOT NULL,
    location_id TEXT NOT NULL,
    items TEXT NOT NULL,         -- JSON {"terms": searched, "items": as kroger.sales returns}
    PRIMARY KEY (day, location_id)
);
-- Homework, read from PowerSchool's email reports (homework.py). `student`
-- is the name as PowerSchool writes it ("Sam T."); a kid's Home Base
-- account is matched by first name.
CREATE TABLE IF NOT EXISTS hw_mail (
    message_id TEXT PRIMARY KEY, -- the mail's Message-ID, so each mail is read once
    found TEXT NOT NULL,         -- what was read from it, for the log
    read_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS hw_courses (
    student TEXT NOT NULL COLLATE NOCASE,
    course TEXT NOT NULL COLLATE NOCASE,
    period TEXT,
    teacher TEXT,
    grade TEXT,                  -- the current overall grade: "A", "B+", "" when none
    previous_grade TEXT,         -- what it was before it last changed
    grade_changed_on TEXT,       -- YYYY-MM-DD the report showed the change
    absences INTEGER,
    tardies INTEGER,
    summary_as_of TEXT,          -- YYYY-MM-DD of the summary report it came from
    detail_as_of TEXT,           -- YYYY-MM-DD of the latest per-class report
    PRIMARY KEY (student, course)
);
-- One row per assignment in a per-class report. The latest report for a
-- class replaces its list. status: scored | not_collected | collected |
-- no_score | other
CREATE TABLE IF NOT EXISTS hw_assignments (
    student TEXT NOT NULL COLLATE NOCASE,
    course TEXT NOT NULL COLLATE NOCASE,
    due_on TEXT NOT NULL,        -- YYYY-MM-DD, the date the teacher gave it
    title TEXT NOT NULL,
    status TEXT NOT NULL,
    raw_status TEXT NOT NULL,    -- as the report wrote it
    grade TEXT,                  -- letter grade when scored
    score REAL,
    possible REAL,
    percent REAL,
    counts INTEGER NOT NULL DEFAULT 1,   -- 0: marked * (not in the final grade) or ^ (exempt)
    first_seen TEXT NOT NULL,    -- YYYY-MM-DD of the first report it was in
    status_since TEXT NOT NULL,  -- YYYY-MM-DD the status last changed
    scored_on TEXT,              -- YYYY-MM-DD of the first report with a score
    PRIMARY KEY (student, course, due_on, title)
);
-- How Sidney talks to each kid about homework, set by a parent.
CREATE TABLE IF NOT EXISTS hw_tones (
    name TEXT PRIMARY KEY COLLATE NOCASE,  -- the kid's first name
    tone TEXT NOT NULL,
    set_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_at REAL NOT NULL
);
"""


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def check_password(password, stored):
    _, salt_hex, _ = stored.split("$")
    return hmac.compare_digest(hash_password(password, bytes.fromhex(salt_hex)), stored)


def _token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    def __init__(self, path=None):
        self.path = Path(path or os.environ.get("HOME_BASE_DB") or DEFAULT_DB)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            columns = [r["name"] for r in db.execute("PRAGMA table_info(users)")]
            if "role" not in columns:  # databases made before roles existed
                db.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'kid'")
            columns = [r["name"] for r in db.execute("PRAGMA table_info(grocery_items)")]
            for column in ("meal", "pickup", "store"):  # made before the meal plan / stores
                if column not in columns:
                    db.execute(f"ALTER TABLE grocery_items ADD COLUMN {column} TEXT")
            columns = [r["name"] for r in db.execute("PRAGMA table_info(meal_options)")]
            if "go_to" not in columns:  # databases made before go-to meals
                db.execute("ALTER TABLE meal_options ADD COLUMN go_to TEXT")
            columns = [r["name"] for r in db.execute("PRAGMA table_info(messages)")]
            if "hidden" not in columns:  # databases made before check-ins
                db.execute("ALTER TABLE messages ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0")
            columns = [r["name"] for r in db.execute("PRAGMA table_info(pantry_items)")]
            for column in ("quantity", "location", "last_seen", "updated_at"):
                if column not in columns:  # made when the pantry was only names
                    kind = "REAL" if column == "updated_at" else "TEXT"
                    db.execute(f"ALTER TABLE pantry_items ADD COLUMN {column} {kind}")

    def _db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return _Closing(db)

    # --- users and login sessions ------------------------------------------

    def set_user(self, name, password, role="kid"):
        """Add a user, or reset the password and role of one that exists."""
        if role not in ("parent", "kid"):
            raise ValueError("role must be parent or kid")
        with self._db() as db:
            db.execute(
                "INSERT INTO users (name, password_hash, role, created_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET password_hash = excluded.password_hash, "
                "role = excluded.role",
                (name, hash_password(password), role, time.time()),
            )

    def list_users(self):
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT id, name, role FROM users ORDER BY name")]

    def get_user(self, user_id):
        with self._db() as db:
            row = db.execute("SELECT id, name, role FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def check_login(self, name, password):
        """The user, if the name and password match; otherwise None."""
        with self._db() as db:
            row = db.execute("SELECT * FROM users WHERE name = ?", (name,)).fetchone()
        if row and check_password(password, row["password_hash"]):
            return {"id": row["id"], "name": row["name"], "role": row["role"]}
        if not row:
            hash_password(password)  # same work either way, so timing doesn't reveal names
        return None

    def start_session(self, user_id):
        token = secrets.token_urlsafe(32)
        with self._db() as db:
            db.execute(
                "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                (_token_hash(token), user_id, time.time() + SESSION_DAYS * 86400),
            )
        return token

    def user_for_session(self, token):
        if not token:
            return None
        with self._db() as db:
            row = db.execute(
                "SELECT users.id, users.name, users.role FROM sessions JOIN users ON users.id = sessions.user_id "
                "WHERE token_hash = ? AND expires_at > ?",
                (_token_hash(token), time.time()),
            ).fetchone()
        return dict(row) if row else None

    def end_session(self, token):
        """Sign out. The devices signed in with this session stop getting
        notifications too (the foreign key removes them)."""
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))

    def parents(self):
        with self._db() as db:
            return [dict(r) for r in db.execute(
                "SELECT id, name, role FROM users WHERE role = 'parent' ORDER BY name")]

    # --- devices that get notifications ---------------------------------------------

    def save_device(self, token, session_token, platform, topic, sandbox):
        """Remember a device's push token for whoever is signed in with
        `session_token`. A token already saved moves to this sign-in (a
        shared iPad that someone else signed in to). Returns False if the
        session isn't valid."""
        user = self.user_for_session(session_token)
        if not user:
            return False
        with self._db() as db:
            db.execute(
                "INSERT INTO devices (token, user_id, session_hash, platform, topic, sandbox, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(token) DO UPDATE SET "
                "user_id = excluded.user_id, session_hash = excluded.session_hash, "
                "platform = excluded.platform, topic = excluded.topic, "
                "sandbox = excluded.sandbox, updated_at = excluded.updated_at",
                (token, user["id"], _token_hash(session_token), platform, topic, int(sandbox),
                 time.time()),
            )
        return True

    def remove_device(self, token, user_id=None):
        """Forget a device. With user_id, only if it's that user's."""
        sql, args = "DELETE FROM devices WHERE token = ?", [token]
        if user_id is not None:
            sql += " AND user_id = ?"
            args.append(user_id)
        with self._db() as db:
            return db.execute(sql, args).rowcount > 0

    def devices_for(self, user_id):
        """The user's devices whose sign-in is still good."""
        with self._db() as db:
            rows = db.execute(
                "SELECT devices.* FROM devices JOIN sessions ON sessions.token_hash = "
                "devices.session_hash WHERE devices.user_id = ? AND sessions.expires_at > ? "
                "ORDER BY devices.updated_at", (user_id, time.time()))
            return [{**dict(r), "sandbox": bool(r["sandbox"])} for r in rows]

    # --- scheduled check-ins -------------------------------------------------------

    def add_schedule(self, user_id, name, at, days, prompt, created_by=None):
        with self._db() as db:
            return db.execute(
                "INSERT INTO schedules (user_id, name, at, days, prompt, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, name, at, days, prompt, created_by, time.time()),
            ).lastrowid

    def schedules(self, user_id=None, enabled_only=False):
        """Check-ins with whose they are, by person then time."""
        where, args = [], []
        if user_id is not None:
            where.append("schedules.user_id = ?")
            args.append(user_id)
        if enabled_only:
            where.append("schedules.enabled = 1")
        sql = ("SELECT schedules.*, users.name AS user_name FROM schedules "
               "JOIN users ON users.id = schedules.user_id")
        if where:
            sql += " WHERE " + " AND ".join(where)
        with self._db() as db:
            rows = db.execute(sql + " ORDER BY users.name, schedules.at, schedules.id", args)
            return [{**dict(r), "enabled": bool(r["enabled"])} for r in rows]

    def get_schedule(self, schedule_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        return {**dict(row), "enabled": bool(row["enabled"])} if row else None

    def remove_schedule(self, schedule_id, user_id=None):
        sql, args = "DELETE FROM schedules WHERE id = ?", [schedule_id]
        if user_id is not None:
            sql += " AND user_id = ?"
            args.append(user_id)
        with self._db() as db:
            return db.execute(sql, args).rowcount > 0

    def set_schedule_enabled(self, schedule_id, enabled):
        with self._db() as db:
            return db.execute("UPDATE schedules SET enabled = ? WHERE id = ?",
                              (int(enabled), schedule_id)).rowcount > 0

    def claim_schedule_run(self, schedule_id, day):
        """Mark a check-in as sent for `day` (YYYY-MM-DD). Returns False if
        it already was, so the same check-in never goes out twice a day."""
        with self._db() as db:
            return db.execute(
                "UPDATE schedules SET last_run_on = ? WHERE id = ? "
                "AND (last_run_on IS NULL OR last_run_on != ?)",
                (day, schedule_id, day)).rowcount > 0

    # --- threads and messages ---------------------------------------------------

    def new_thread(self, user_id, title):
        now = time.time()
        with self._db() as db:
            cur = db.execute(
                "INSERT INTO threads (user_id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (user_id, title[:60], now, now),
            )
            return cur.lastrowid

    def get_thread(self, thread_id, user_id=None):
        """The thread; with user_id, only if it belongs to that user."""
        sql, args = "SELECT * FROM threads WHERE id = ?", [thread_id]
        if user_id is not None:
            sql += " AND user_id = ?"
            args.append(user_id)
        with self._db() as db:
            row = db.execute(sql, args).fetchone()
        return dict(row) if row else None

    def list_threads(self, user_id):
        with self._db() as db:
            rows = db.execute(
                "SELECT id, title, updated_at FROM threads WHERE user_id = ? ORDER BY updated_at DESC",
                (user_id,),
            )
            return [dict(r) for r in rows]

    def add_message(self, thread_id, role, content, hidden=False):
        now = time.time()
        with self._db() as db:
            cur = db.execute(
                "INSERT INTO messages (thread_id, role, content, hidden, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (thread_id, role, json.dumps(content), int(hidden), now),
            )
            db.execute("UPDATE threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            return cur.lastrowid

    def messages(self, thread_id):
        """The conversation as the model sees it."""
        with self._db() as db:
            rows = db.execute(
                "SELECT role, content FROM messages WHERE thread_id = ? ORDER BY id", (thread_id,)
            )
            return [{"role": r["role"], "content": json.loads(r["content"])} for r in rows]

    def shown_messages(self, thread_id):
        """The conversation as the person sees it: without hidden messages."""
        with self._db() as db:
            rows = db.execute(
                "SELECT role, content FROM messages WHERE thread_id = ? AND hidden = 0 "
                "ORDER BY id", (thread_id,))
            return [{"role": r["role"], "content": json.loads(r["content"])} for r in rows]

    # --- tool calls -------------------------------------------------------------

    def add_tool_call(self, thread_id, message_id, tool_use_id, name, args, access, status,
                      result=None, is_error=False):
        with self._db() as db:
            cur = db.execute(
                "INSERT INTO tool_calls (thread_id, message_id, tool_use_id, name, input, access, "
                "status, result, is_error, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (thread_id, message_id, tool_use_id, name, json.dumps(args), access, status,
                 result, int(is_error), time.time()),
            )
            return cur.lastrowid

    def finish_tool_call(self, call_id, status, result, is_error=False, decided_by=None):
        with self._db() as db:
            db.execute(
                "UPDATE tool_calls SET status = ?, result = ?, is_error = ?, decided_by = ? "
                "WHERE id = ?",
                (status, result, int(is_error), decided_by, call_id),
            )

    def get_tool_call(self, call_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM tool_calls WHERE id = ?", (call_id,)).fetchone()
        return _call(row) if row else None

    def tool_calls(self, thread_id, status=None):
        sql, args = "SELECT * FROM tool_calls WHERE thread_id = ?", [thread_id]
        if status:
            sql += " AND status = ?"
            args.append(status)
        with self._db() as db:
            return [_call(r) for r in db.execute(sql + " ORDER BY id", args)]

    def kids_waiting(self):
        """Kids' tool calls waiting for a parent, with who asked and where."""
        with self._db() as db:
            rows = db.execute(
                "SELECT tool_calls.*, users.name AS asked_by, threads.title AS thread_title "
                "FROM tool_calls JOIN threads ON threads.id = tool_calls.thread_id "
                "JOIN users ON users.id = threads.user_id "
                "WHERE tool_calls.status = 'pending' AND users.role = 'kid' ORDER BY tool_calls.id"
            )
            return [_call(r) for r in rows]

    def tool_calls_for_message(self, message_id):
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM tool_calls WHERE message_id = ? ORDER BY id", (message_id,)
            )
            return [_call(r) for r in rows]

    # --- routing log -------------------------------------------------------------

    def add_route(self, thread_id, user_id, message, name, model, source, reason):
        with self._db() as db:
            db.execute(
                "INSERT INTO routing_log (thread_id, user_id, message, name, model, source, "
                "reason, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (thread_id, user_id, message[:200], name, model, source, reason, time.time()),
            )

    def last_route(self, thread_id):
        """The model name this thread's latest turn ended up on, or None."""
        with self._db() as db:
            row = db.execute(
                "SELECT name FROM routing_log WHERE thread_id = ? ORDER BY id DESC LIMIT 1",
                (thread_id,),
            ).fetchone()
        return row["name"] if row else None

    def routes(self, limit=50, escalated_only=False):
        """Recent routing rows, newest first, with who sent the message. With
        escalated_only, just the turns that had to move up a model: each move
        plus the pick it moved up from."""
        where = ""
        if escalated_only:
            where = ("WHERE routing_log.source = 'escalation' OR routing_log.id IN ("
                     "SELECT MAX(p.id) FROM routing_log p JOIN routing_log e "
                     "ON e.thread_id = p.thread_id AND e.id > p.id "
                     "WHERE e.source = 'escalation' AND p.source != 'escalation' GROUP BY e.id)")
        with self._db() as db:
            rows = db.execute(
                "SELECT routing_log.*, users.name AS user_name FROM routing_log "
                f"LEFT JOIN users ON users.id = routing_log.user_id {where} "
                "ORDER BY routing_log.id DESC LIMIT ?",
                (limit,),
            )
            return [dict(r) for r in rows]

    # --- grocery list (shared by the family) -----------------------------------

    def save_grocery(self, name, quantity, section, user_id, store=None):
        """Add or update an item. `store` puts it on that store's list (a
        Publix item has no Kroger pickup); None leaves the store as it was.
        Returns True if it was already there."""
        with self._db() as db:
            existed = db.execute("SELECT 1 FROM grocery_items WHERE name = ?", (name,)).fetchone()
            if existed:
                db.execute(
                    "UPDATE grocery_items SET quantity = ?, section = ? WHERE name = ?",
                    (quantity, section, name),
                )
                if store:
                    db.execute("UPDATE grocery_items SET store = ?, pickup = CASE WHEN ? = "
                               "'kroger' THEN pickup END WHERE name = ?", (store, store, name))
            else:
                db.execute(
                    "INSERT INTO grocery_items (name, quantity, section, added_by, position, "
                    "store) VALUES (?, ?, ?, ?, "
                    "(SELECT COALESCE(MAX(position), 0) + 1 FROM grocery_items), ?)",
                    (name, quantity, section, user_id, store),
                )
            return bool(existed)

    def remove_grocery(self, name):
        with self._db() as db:
            return db.execute("DELETE FROM grocery_items WHERE name = ?", (name,)).rowcount > 0

    def list_groceries(self):
        """Every item in the order added. `meal` and `pickup` are only there
        for items the dinner plan added, and `store` for items not on the
        Kroger list."""
        with self._db() as db:
            rows = db.execute(
                "SELECT name, quantity, section, meal, pickup, store FROM grocery_items "
                "ORDER BY position"
            )
            return [{k: v for k, v in dict(r).items() if v is not None} for r in rows]

    def add_meal_ingredient(self, name, quantity, section, meal, pickup, user_id, day_order,
                            store=None):
        """Add an ingredient for a chosen dinner. If it's already on the list
        (same name, any case), add the quantities together in words
        ("1 lb + 2 lb"), note both dinners, and keep the earlier pickup
        (`day_order` ranks days) and the store it's already on. A Publix
        item (`store`) has no Kroger pickup."""
        with self._db() as db:
            row = db.execute("SELECT * FROM grocery_items WHERE name = ?", (name,)).fetchone()
            if not row:
                db.execute(
                    "INSERT INTO grocery_items (name, quantity, section, added_by, position, meal, "
                    "pickup, store) VALUES (?, ?, ?, ?, "
                    "(SELECT COALESCE(MAX(position), 0) + 1 FROM grocery_items), ?, ?, ?)",
                    (name, quantity, section, user_id, meal, None if store else pickup, store),
                )
                return
            if row["store"] and row["store"] != "kroger":
                pickup = None
            meals = [m for m in (row["meal"] or "").split("; ") if m]
            if meal not in meals:
                meals.append(meal)
            quantity = f"{row['quantity']} + {quantity}"
            pickups = [p for p in (row["pickup"], pickup) if p]
            earliest = min(pickups, key=day_order.index) if pickups else None
            db.execute(
                "UPDATE grocery_items SET quantity = ?, meal = ?, pickup = ? WHERE name = ?",
                (quantity, "; ".join(meals), earliest, name),
            )

    def clear_groceries(self):
        with self._db() as db:
            db.execute("DELETE FROM grocery_items")


    # --- photos -------------------------------------------------------------------

    def add_image(self, thread_id, user_id, media_type, data):
        with self._db() as db:
            cur = db.execute(
                "INSERT INTO images (thread_id, user_id, media_type, data, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (thread_id, user_id, media_type, sqlite3.Binary(data), time.time()))
            return cur.lastrowid

    def get_image(self, image_id, user_id=None):
        """{"id", "thread_id", "media_type", "data"}, or None. With user_id,
        only a photo in that user's own conversation."""
        sql = ("SELECT i.id, i.thread_id, i.media_type, i.data FROM images i "
               "JOIN threads t ON t.id = i.thread_id WHERE i.id = ?")
        args = [image_id]
        if user_id is not None:
            sql += " AND t.user_id = ?"
            args.append(user_id)
        with self._db() as db:
            row = db.execute(sql, args).fetchone()
        if not row:
            return None
        image = dict(row)
        image["data"] = bytes(image["data"])
        return image

    # --- pantry (what's already at home) -------------------------------------------

    def add_pantry(self, name, user_id):
        """Returns True if it was already there."""
        return self.save_pantry(name, user_id)

    def save_pantry(self, name, user_id, quantity=None, location=None, seen_on=None):
        """Add an item, or update the one with this name. Quantity, location
        and last-seen date are kept as they were when left out. Returns True
        if it was already there."""
        now = time.time()
        with self._db() as db:
            existed = db.execute("SELECT 1 FROM pantry_items WHERE name = ?",
                                 (name,)).fetchone() is not None
            db.execute(
                "INSERT INTO pantry_items (name, quantity, location, last_seen, added_by, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET "
                "quantity = COALESCE(excluded.quantity, quantity), "
                "location = COALESCE(excluded.location, location), "
                "last_seen = COALESCE(excluded.last_seen, last_seen), "
                "updated_at = excluded.updated_at",
                (name, quantity, location, seen_on, user_id, now, now))
            return existed

    def pantry_items(self, location=None):
        """Everything in the pantry as dicts (name, quantity, location,
        last_seen), by location then name. With location, only that spot."""
        sql = "SELECT name, quantity, location, last_seen FROM pantry_items"
        args = []
        if location is not None:
            sql += " WHERE location = ? COLLATE NOCASE"
            args.append(location)
        sql += " ORDER BY COALESCE(location, ''), name"
        with self._db() as db:
            return [dict(r) for r in db.execute(sql, args)]

    def remove_pantry(self, name):
        with self._db() as db:
            return db.execute("DELETE FROM pantry_items WHERE name = ?", (name,)).rowcount > 0

    def list_pantry(self):
        with self._db() as db:
            return [r["name"] for r in db.execute("SELECT name FROM pantry_items ORDER BY name")]

    # --- go-to meals (the family's favorites) ------------------------------------

    def save_go_to_meal(self, name, user_id, ingredients=None, how_to=None, tags=None,
                        notes=None, rename_to=None):
        """Add a go-to meal, or change the fields given on one that exists
        (same name, any case). A new one needs its ingredients. Returns
        True if it already existed."""
        with self._db() as db:
            row = db.execute("SELECT * FROM go_to_meals WHERE name = ?", (name,)).fetchone()
            if rename_to and not row:
                raise ValueError(f"there's no go-to meal called {name} to rename")
            if rename_to and rename_to.lower() != row["name"].lower():
                taken = db.execute("SELECT 1 FROM go_to_meals WHERE name = ?",
                                   (rename_to,)).fetchone()
                if taken:
                    raise ValueError(f"there's already a go-to meal called {rename_to}")
            if not row:
                if not ingredients:
                    raise ValueError(f"{name} is new: give its ingredients")
                db.execute(
                    "INSERT INTO go_to_meals (name, ingredients, how_to, tags, notes, added_by, "
                    "updated_by, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (name, json.dumps(ingredients), how_to or "",
                     json.dumps(tags or []), notes or "", user_id, user_id, time.time()))
                return False
            fields = {"name": rename_to, "how_to": how_to, "notes": notes,
                      "ingredients": json.dumps(ingredients) if ingredients else None,
                      "tags": json.dumps(tags) if tags is not None else None}
            fields = {k: v for k, v in fields.items() if v is not None}
            fields.update(updated_by=user_id, updated_at=time.time())
            db.execute(f"UPDATE go_to_meals SET {', '.join(f'{k} = ?' for k in fields)} "
                       "WHERE id = ?", (*fields.values(), row["id"]))
            if rename_to:  # keep this week's plan pointing at it
                db.execute("UPDATE meal_options SET go_to = ? WHERE go_to = ?",
                           (rename_to, row["name"]))
            return True

    def go_to_meal(self, name):
        with self._db() as db:
            row = db.execute("SELECT * FROM go_to_meals WHERE name = ?", (name,)).fetchone()
        return _go_to(row) if row else None

    def list_go_to_meals(self):
        with self._db() as db:
            return [_go_to(r) for r in db.execute(
                "SELECT * FROM go_to_meals ORDER BY name COLLATE NOCASE")]

    def remove_go_to_meal(self, name):
        with self._db() as db:
            return db.execute("DELETE FROM go_to_meals WHERE name = ?", (name,)).rowcount > 0

    # --- deals the family found (Publix) --------------------------------------------

    def save_deal(self, store, item, deal, ends_on, user_id, today):
        """Add a deal, or replace the one on the same item. Drops deals that
        ended before `today` (YYYY-MM-DD). Returns True if it replaced one."""
        with self._db() as db:
            db.execute("DELETE FROM store_deals WHERE ends_on < ?", (today,))
            existed = db.execute("SELECT 1 FROM store_deals WHERE store = ? AND item = ?",
                                 (store, item)).fetchone()
            if existed:  # keeps the item as first written
                db.execute("UPDATE store_deals SET deal = ?, ends_on = ?, added_by = ?, "
                           "created_at = ? WHERE store = ? AND item = ?",
                           (deal, ends_on, user_id, time.time(), store, item))
            else:
                db.execute("INSERT INTO store_deals (store, item, deal, ends_on, added_by, "
                           "created_at) VALUES (?, ?, ?, ?, ?, ?)",
                           (store, item, deal, ends_on, user_id, time.time()))
            return bool(existed)

    def deals(self, store, today):
        """The deals still good on `today`, soonest to end first."""
        with self._db() as db:
            return [dict(r) for r in db.execute(
                "SELECT store, item, deal, ends_on FROM store_deals WHERE store = ? AND "
                "ends_on >= ? ORDER BY ends_on, item COLLATE NOCASE", (store, today))]

    def remove_deal(self, store, item):
        with self._db() as db:
            return db.execute("DELETE FROM store_deals WHERE store = ? AND item = ?",
                              (store, item)).rowcount > 0

    # --- weekly dinner plan ------------------------------------------------------

    def new_meal_plan(self, week, dinners, user_id):
        """Open a vote on `dinners` ([{name, sale_items, ingredients, go_to}]) for the
        week starting `week`. Replaces a vote still open that week, votes and
        all; refuses once that week's dinners are chosen."""
        with self._db() as db:
            old = db.execute("SELECT * FROM meal_plans WHERE week = ?", (week,)).fetchone()
            if old and old["status"] == "chosen":
                raise ValueError("this week's dinners are already chosen")
            if old:
                db.execute("DELETE FROM meal_plans WHERE id = ?", (old["id"],))
            plan_id = db.execute(
                "INSERT INTO meal_plans (week, status, proposed_by, created_at) "
                "VALUES (?, 'voting', ?, ?)", (week, user_id, time.time())).lastrowid
            for number, dinner in enumerate(dinners, 1):
                db.execute(
                    "INSERT INTO meal_options (plan_id, number, name, sale_items, ingredients, "
                    "go_to) VALUES (?, ?, ?, ?, ?, ?)",
                    (plan_id, number, dinner["name"], json.dumps(dinner.get("sale_items", [])),
                     json.dumps(dinner["ingredients"]), dinner.get("go_to")),
                )
            return plan_id

    def meal_plan(self, week):
        """The week's plan with its options (and who voted for each), or None."""
        with self._db() as db:
            plan = db.execute("SELECT * FROM meal_plans WHERE week = ?", (week,)).fetchone()
            if not plan:
                return None
            options = []
            for row in db.execute(
                    "SELECT * FROM meal_options WHERE plan_id = ? ORDER BY number", (plan["id"],)):
                option = dict(row)
                option["sale_items"] = json.loads(option["sale_items"])
                option["ingredients"] = json.loads(option["ingredients"])
                option["votes"] = [v["name"] for v in db.execute(
                    "SELECT users.name FROM meal_votes JOIN users ON users.id = meal_votes.user_id "
                    "WHERE option_id = ? ORDER BY users.name", (row["id"],))]
                options.append(option)
        return {"id": plan["id"], "week": plan["week"], "status": plan["status"],
                "options": options}

    def set_votes(self, plan_id, user_id, option_ids):
        """Replace this person's votes on the plan with `option_ids`."""
        with self._db() as db:
            db.execute(
                "DELETE FROM meal_votes WHERE user_id = ? AND option_id IN "
                "(SELECT id FROM meal_options WHERE plan_id = ?)", (user_id, plan_id))
            for option_id in option_ids:
                db.execute("INSERT INTO meal_votes (option_id, user_id) VALUES (?, ?)",
                           (option_id, user_id))

    def choose_meals(self, plan_id, choices, user_id):
        """Lock in the plan: `choices` is [(option_id, day, pickup)]."""
        with self._db() as db:
            for option_id, day, pickup in choices:
                db.execute("UPDATE meal_options SET day = ?, pickup = ? WHERE id = ?",
                           (day, pickup, option_id))
            db.execute("UPDATE meal_plans SET status = 'chosen', chosen_by = ? WHERE id = ?",
                       (user_id, plan_id))
            # Go-to meals picked this week, so the next plans can rotate them.
            db.execute(
                "UPDATE go_to_meals SET last_chosen = (SELECT week FROM meal_plans WHERE id = ?) "
                "WHERE name IN (SELECT go_to FROM meal_options WHERE plan_id = ? AND day IS NOT "
                "NULL AND go_to IS NOT NULL)", (plan_id, plan_id))

    # --- Kroger sales, kept for the day ----------------------------------------------

    def cached_sales(self, day, location_id):
        """{"terms": [...searched...], "items": [...]} for the day, or None."""
        with self._db() as db:
            row = db.execute("SELECT items FROM kroger_sales WHERE day = ? AND location_id = ?",
                             (day, location_id)).fetchone()
        if not row:
            return None
        saved = json.loads(row["items"])
        # Saved before the searched terms were kept: search again.
        return saved if isinstance(saved, dict) else None

    def save_sales(self, day, location_id, terms, items):
        with self._db() as db:
            db.execute("DELETE FROM kroger_sales WHERE day < ?", (day,))
            db.execute("INSERT OR REPLACE INTO kroger_sales (day, location_id, items) "
                       "VALUES (?, ?, ?)",
                       (day, location_id, json.dumps({"terms": terms, "items": items})))

    # --- homework (PowerSchool reports) ---------------------------------------------

    def homework_mail_seen(self, message_id):
        with self._db() as db:
            return db.execute("SELECT 1 FROM hw_mail WHERE message_id = ?",
                              (message_id,)).fetchone() is not None

    def mark_homework_mail(self, message_id, found):
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO hw_mail (message_id, found, read_at) "
                       "VALUES (?, ?, ?)", (message_id, found, time.time()))

    def save_course_summary(self, student, as_of, rows):
        """Courses from a summary report: grade, period, teacher, absences,
        tardies. A report older than the one already saved changes nothing.
        Returns how many courses were saved."""
        saved = 0
        with self._db() as db:
            for row in rows:
                old = db.execute("SELECT * FROM hw_courses WHERE student = ? AND course = ?",
                                 (student, row["course"])).fetchone()
                if old and old["summary_as_of"] and old["summary_as_of"] > as_of:
                    continue
                self._save_course_grade(db, student, row["course"], row["grade"], as_of, old)
                db.execute(
                    "UPDATE hw_courses SET period = ?, teacher = ?, absences = ?, tardies = ?, "
                    "summary_as_of = ? WHERE student = ? AND course = ?",
                    (row["period"], row["teacher"], row["absences"], row["tardies"], as_of,
                     student, row["course"]))
                saved += 1
        return saved

    def save_course_detail(self, student, course, as_of, grade, assignments, period=None,
                           teacher=None):
        """One class's full assignment list from a per-class report. It
        replaces the class's list: assignments no longer in it are dropped.
        Keeps when each was first seen, when its status changed and when it
        first had a score. Returns False if a newer report was already saved."""
        with self._db() as db:
            old_course = db.execute("SELECT * FROM hw_courses WHERE student = ? AND course = ?",
                                    (student, course)).fetchone()
            if old_course and old_course["detail_as_of"] and old_course["detail_as_of"] > as_of:
                return False
            self._save_course_grade(db, student, course, grade, as_of, old_course)
            db.execute("UPDATE hw_courses SET detail_as_of = ?, "
                       "period = COALESCE(period, ?), teacher = COALESCE(teacher, ?) "
                       "WHERE student = ? AND course = ?",
                       (as_of, period, teacher, student, course))
            old = {(r["due_on"], r["title"]): r for r in db.execute(
                "SELECT * FROM hw_assignments WHERE student = ? AND course = ?",
                (student, course))}
            db.execute("DELETE FROM hw_assignments WHERE student = ? AND course = ?",
                       (student, course))
            for a in assignments:
                before = old.get((a["due_on"], a["title"]))
                first_seen = before["first_seen"] if before else as_of
                if before and before["status"] == a["status"] and before["raw_status"] == a["raw_status"]:
                    status_since = before["status_since"]
                else:
                    status_since = as_of
                scored_on = None
                if a["status"] == "scored":
                    scored_on = (before["scored_on"] if before and before["scored_on"]
                                 else as_of)
                db.execute(
                    "INSERT OR REPLACE INTO hw_assignments (student, course, due_on, title, "
                    "status, raw_status, grade, score, possible, percent, counts, first_seen, "
                    "status_since, scored_on) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (student, course, a["due_on"], a["title"], a["status"], a["raw_status"],
                     a.get("grade"), a.get("score"), a.get("possible"), a.get("percent"),
                     int(a.get("counts", True)), first_seen, status_since, scored_on))
        return True

    @staticmethod
    def _save_course_grade(db, student, course, grade, as_of, old):
        if old is None:
            db.execute("INSERT INTO hw_courses (student, course, grade) VALUES (?, ?, ?)",
                       (student, course, grade))
        elif grade is not None and (old["grade"] or "") != grade:
            db.execute("UPDATE hw_courses SET grade = ?, previous_grade = ?, "
                       "grade_changed_on = ? WHERE student = ? AND course = ?",
                       (grade, old["grade"] if old["grade"] else None,
                        as_of if old["grade"] else None, student, course))

    def homework_students(self):
        """Every student name PowerSchool reports have been read for."""
        with self._db() as db:
            return [r["student"] for r in db.execute(
                "SELECT DISTINCT student FROM hw_courses ORDER BY student")]

    def homework_courses(self, student):
        with self._db() as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM hw_courses WHERE student = ? ORDER BY period, course",
                (student,))]

    def homework_assignments(self, student, course=None):
        """A student's assignments, by date then class."""
        sql, args = "SELECT * FROM hw_assignments WHERE student = ?", [student]
        if course:
            sql += " AND course = ?"
            args.append(course)
        with self._db() as db:
            rows = db.execute(sql + " ORDER BY due_on, course, title", args)
            return [{**dict(r), "counts": bool(r["counts"])} for r in rows]

    def set_homework_tone(self, name, tone, user_id):
        with self._db() as db:
            db.execute("INSERT INTO hw_tones (name, tone, set_by, updated_at) VALUES (?, ?, ?, ?) "
                       "ON CONFLICT(name) DO UPDATE SET tone = excluded.tone, "
                       "set_by = excluded.set_by, updated_at = excluded.updated_at",
                       (name, tone, user_id, time.time()))

    def homework_tone(self, name):
        with self._db() as db:
            row = db.execute("SELECT tone FROM hw_tones WHERE name = ?", (name,)).fetchone()
        return row["tone"] if row else None


def _go_to(row):
    meal = {k: row[k] for k in ("name", "how_to", "notes", "last_chosen")}
    meal["ingredients"] = json.loads(row["ingredients"])
    meal["tags"] = json.loads(row["tags"])
    return meal


def _call(row):
    call = dict(row)
    call["input"] = json.loads(call["input"])
    call["is_error"] = bool(call["is_error"])
    return call


class _Closing:
    """`with store._db() as db:` commits on success and always closes."""

    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, exc_type, *_):
        if exc_type is None:
            self.db.commit()
        self.db.close()
