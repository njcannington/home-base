"""The web app: the chat page, login, saved threads, and the chat endpoint.

    python3 -m app.server                 # http://127.0.0.1:8000
    python3 -m app.server --host 0.0.0.0  # reachable from other devices

POST /api/chat and POST /api/approvals/{id} stream the reply back as
server-sent events (one JSON object per `data:` line); see agent.py for
the event shapes. A chat message can carry photos:
`"images": [{"media_type": "image/jpeg", "data": "<base64>"}]` (images.py),
and GET /api/images/{id} gives one back to the person whose chat it's in.
It can carry files too (a schedule PDF or CSV):
`"files": [{"name": "Schedule.pdf", "media_type": "application/pdf", "data": "<base64>"}]`
(attachments.py), and GET /api/files/{id} gives one back the same way.

The web page signs in with a cookie. The phone, iPad and watch app sends
`"client": "app"` when it signs in, gets the session token back, and sends
it as `Authorization: Bearer <token>` on every request. Then it registers
its push token at POST /api/devices so Sidney can notify it (push.py).

The check-in scheduler (scheduler.py) runs inside this process, unless
HOME_BASE_SCHEDULER=off.
"""

import argparse
import asyncio
import contextlib
import json
import logging
import os
import re
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import attachments, images
from .agent import Agent, NotAllowed
from .guards import Rejected, can_decide
from .push import Notifier, valid_token, valid_topic
from .router import Router
from .scheduler import Scheduler
from .store import SESSION_DAYS, Store

WEB = Path(__file__).resolve().parent.parent / "web"
COOKIE = "hb_session"


def create_app(store=None, model=None, routing=None, notifier=None, run_scheduler=False):
    """`notifier`: a push.Notifier (made from .env when None). With
    run_scheduler, check-ins go out while the app runs; main() turns it on,
    tests leave it off and drive the Scheduler themselves."""
    # Settings are read here, not at import, so main() can load .env first.
    # HOME_BASE_SECURE_COOKIE=1 once the app is served over https.
    secure_cookie = os.environ.get("HOME_BASE_SECURE_COOKIE") == "1"
    bundle_id = os.environ.get("APNS_BUNDLE_ID", "").strip() or None
    if routing is None:
        # HOME_BASE_ROUTING=off runs every turn on the `default` model in models.toml.
        routing = os.environ.get("HOME_BASE_ROUTING", "on") != "off"
    store = store or Store()
    if model is None:
        from .model import Models

        model = Models()
    agent = Agent(store, model, router=Router(model) if routing else None)
    notifier = notifier or Notifier.from_env(store)
    scheduler = Scheduler(store, agent, notifier)

    def session_token(request):
        """The app's bearer token, or the web page's cookie."""
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return request.cookies.get(COOKIE)

    def current_user(request):
        return store.user_for_session(session_token(request))

    async def read_json(request):
        # JSON only: a plain cross-site form can't send this content type,
        # which (with the SameSite cookie) keeps other sites from posting here.
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            return None
        try:
            body = await request.json()
        except ValueError:
            return None
        return body if isinstance(body, dict) else None

    def signed_in(handler):
        async def wrapped(request):
            user = await run_in_threadpool(current_user, request)
            if not user:
                return JSONResponse({"error": "Sign in first."}, status_code=401)
            return await handler(request, user)
        return wrapped

    async def index(request):
        return Response(page_html(), media_type="text/html", headers=FRESH)

    async def login(request):
        body = await read_json(request)
        if body is None:
            return JSONResponse({"error": "Bad request."}, status_code=400)
        user = await run_in_threadpool(
            store.check_login, str(body.get("name", "")), str(body.get("password", "")))
        if not user:
            await asyncio.sleep(1)  # slow down guessing
            return JSONResponse({"error": "That name and password don't match."}, status_code=401)
        token = await run_in_threadpool(store.start_session, user["id"])
        if body.get("client") == "app":
            # The app keeps the token in the Keychain and sends it as a bearer token.
            return JSONResponse({**user, "token": token})
        response = JSONResponse(user)
        response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True,
                            samesite="strict", secure=secure_cookie)
        return response

    async def logout(request):
        token = session_token(request)
        if token:
            await run_in_threadpool(store.end_session, token)
        response = JSONResponse({"ok": True})
        response.delete_cookie(COOKIE)
        return response

    @signed_in
    async def me(request, user):
        return JSONResponse(user)

    @signed_in
    async def threads(request, user):
        return JSONResponse(await run_in_threadpool(store.list_threads, user["id"]))

    @signed_in
    async def thread(request, user):
        thread_id = request.path_params["thread_id"]
        found = await run_in_threadpool(store.get_thread, thread_id, user["id"])
        if not found:
            return JSONResponse({"error": "No such conversation."}, status_code=404)
        items = await run_in_threadpool(thread_view, store, thread_id, user)
        return JSONResponse({"id": thread_id, "title": found["title"], "items": items})

    @signed_in
    async def waiting(request, user):
        """Kids' calls waiting for a parent. Empty for kids."""
        if user["role"] != "parent":
            return JSONResponse([])
        calls = await run_in_threadpool(store.kids_waiting)
        return JSONResponse([
            {"call_id": c["id"], "name": c["name"], "input": c["input"],
             "asked_by": c["asked_by"], "thread_title": c["thread_title"]}
            for c in calls
        ])

    @signed_in
    async def chat(request, user):
        body = await read_json(request)
        if body is None:
            return JSONResponse({"error": "Bad request."}, status_code=400)
        thread_id = body.get("thread_id")
        if thread_id is not None and not isinstance(thread_id, int):
            return JSONResponse({"error": "Bad request."}, status_code=400)
        try:
            photos = images.decode(body.get("images"))
        except images.BadImage as err:
            return JSONResponse({"error": str(err)}, status_code=400)
        try:
            files = await run_in_threadpool(attachments.decode, body.get("files"))
        except attachments.BadFile as err:
            return JSONResponse({"error": str(err)}, status_code=400)
        events = agent.send(user, thread_id, str(body.get("text", "")), photos, files)
        return await stream(tell_parents(events, user))

    @signed_in
    async def image(request, user):
        """A photo from one of the user's own conversations."""
        found = await run_in_threadpool(store.get_image, request.path_params["image_id"],
                                        user["id"])
        if not found:
            return JSONResponse({"error": "No such photo."}, status_code=404)
        return Response(found["data"], media_type=found["media_type"],
                        headers={"Cache-Control": "private, max-age=86400",
                                 "X-Content-Type-Options": "nosniff"})

    @signed_in
    async def file(request, user):
        """A file from one of the user's own conversations, as a download."""
        found = await run_in_threadpool(store.get_file, request.path_params["file_id"],
                                        user["id"])
        if not found:
            return JSONResponse({"error": "No such file."}, status_code=404)
        name = found["name"].replace('"', "'").encode("ascii", "replace").decode()
        return Response(found["data"], media_type=found["media_type"],
                        headers={"Cache-Control": "private, max-age=86400",
                                 "X-Content-Type-Options": "nosniff",
                                 "Content-Disposition": f'attachment; filename="{name}"'})

    def tell_parents(events, user):
        """Pass events through; when a kid's request stops for a yes, notify
        the parents, with Approve and Decline right on the notification."""
        for event in events:
            yield event
            if event["type"] == "approval" and user["role"] == "kid":
                ask = f"{user['name']} asked to {event['name'].replace('_', ' ')}."
                for parent in store.parents():
                    notifier.notify(parent["id"], ask, title="Needs your OK",
                                    data={"call_id": event["call_id"]}, category="APPROVAL")

    @signed_in
    async def approval(request, user):
        body = await read_json(request)
        if body is None or not isinstance(body.get("approve"), bool):
            return JSONResponse({"error": "Send approve: true or false."}, status_code=400)
        call_id = request.path_params["call_id"]
        events = agent.decide(user, call_id, body["approve"])
        return await stream(tell_owner(events, user, call_id))

    def tell_owner(events, user, call_id):
        """When a parent decides a kid's request, notify the kid with
        Sidney's answer once the turn is done."""
        call = store.get_tool_call(call_id)
        thread = call and store.get_thread(call["thread_id"])
        for event in events:
            yield event
            if event["type"] == "done" and thread and thread["user_id"] != user["id"]:
                notifier.notify(thread["user_id"], event["text"] or "Done.",
                                data={"thread_id": thread["id"]})

    @signed_in
    async def add_device(request, user):
        """The app's push token, for whoever is signed in. Signing out (or the
        sign-in running out) stops notifications to it."""
        body = await read_json(request)
        if (body is None or not valid_token(body.get("token"))
                or body.get("platform") not in ("iphone", "ipad", "watch")
                or not valid_topic(body.get("topic"), bundle_id)
                or not isinstance(body.get("sandbox", False), bool)):
            return JSONResponse({"error": "Send token, platform, topic and sandbox."},
                                status_code=400)
        saved = await run_in_threadpool(
            store.save_device, body["token"].lower(), session_token(request), body["platform"],
            body["topic"], body.get("sandbox", False))
        if not saved:
            return JSONResponse({"error": "Sign in first."}, status_code=401)
        return JSONResponse({"ok": True})

    @signed_in
    async def remove_device(request, user):
        token = request.path_params["token"].lower()
        await run_in_threadpool(store.remove_device, token, user["id"])
        return JSONResponse({"ok": True})

    @contextlib.asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(scheduler.run_forever()) if run_scheduler else None
        try:
            yield
        finally:
            if task:
                task.cancel()

    app = Starlette(lifespan=lifespan, routes=[
        Route("/", index),
        Route("/api/login", login, methods=["POST"]),
        Route("/api/logout", logout, methods=["POST"]),
        Route("/api/me", me),
        Route("/api/threads", threads),
        Route("/api/threads/{thread_id:int}", thread),
        Route("/api/chat", chat, methods=["POST"]),
        Route("/api/images/{image_id:int}", image),
        Route("/api/files/{file_id:int}", file),
        Route("/api/approvals", waiting),
        Route("/api/approvals/{call_id:int}", approval, methods=["POST"]),
        Route("/api/devices", add_device, methods=["POST"]),
        Route("/api/devices/{token}", remove_device, methods=["DELETE"]),
        Mount("/static", FreshStaticFiles(directory=WEB), name="static"),
    ])
    app.state.scheduler = scheduler
    return app


async def stream(events):
    """Turn agent events into a server-sent event response.

    The first event is pulled before answering, so a rejected message or a
    thread that isn't yours comes back as a plain error instead of a stream.
    """
    try:
        first = await run_in_threadpool(next, events, None)
    except Rejected as err:
        return JSONResponse({"error": str(err)}, status_code=400)
    except NotAllowed as err:
        return JSONResponse({"error": str(err)}, status_code=404)
    except Exception as err:
        return JSONResponse({"error": f"Couldn't reach the model: {err}"}, status_code=502)

    def lines():
        if first is not None:
            yield _sse(first)
        try:
            for event in events:
                yield _sse(event)
        except Exception as err:  # e.g. the model API is down mid-turn
            yield _sse({"type": "error", "message": f"Couldn't reach the model: {err}"})

    return StreamingResponse(iterate_in_threadpool(lines()), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache"})


# The page and its scripts are checked with the server on every load (a quick
# "not modified" when nothing changed), so a phone never mixes a new page
# with an old script after an update.
FRESH = {"Cache-Control": "no-cache"}


def page_html():
    """index.html with each /static/ file's address tagged by when it last
    changed, so after an update the page asks for the new script, not a
    copy the phone kept."""
    html = (WEB / "index.html").read_text()

    def tagged(match):
        path = WEB / match.group(1)
        version = int(path.stat().st_mtime) if path.is_file() else 0
        return f'"/static/{match.group(1)}?v={version}"'

    return re.sub(r'"/static/([\w.-]+)"', tagged, html)


class FreshStaticFiles(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers.update(FRESH)
        return response


def _sse(event):
    return f"data: {json.dumps(event)}\n\n"


def thread_view(store, thread_id, user):
    """A saved thread (the user's own) as the page shows it: text bubbles and
    tool calls, not the raw tool results."""
    calls = {c["tool_use_id"]: c for c in store.tool_calls(thread_id)}
    items = []
    for message in store.shown_messages(thread_id):
        content = message["content"]
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        for block in content:
            if block.get("type") == "text" and block["text"].strip():
                items.append({"role": message["role"], "text": block["text"]})
            elif block.get("type") == "image" and "image_id" in block:
                items.append({"role": message["role"], "image_id": block["image_id"]})
            elif block.get("type") == "file" and "file_id" in block:
                items.append({"role": message["role"], "file_id": block["file_id"],
                              "file_name": block.get("name") or "file"})
            elif block.get("type") == "tool_use" and block["id"] in calls:
                call = calls[block["id"]]
                items.append({"role": "tool", "call_id": call["id"], "name": call["name"],
                              "input": call["input"], "status": call["status"],
                              "can_decide": can_decide(user, user)})
    return items


def main():
    parser = argparse.ArgumentParser(description="Run the Home Base web app.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    import uvicorn

    from . import config

    config.load_env()  # keys and settings from the repo's .env, if there is one
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    try:
        app = create_app(run_scheduler=os.environ.get("HOME_BASE_SCHEDULER", "on") != "off")
    except config.ConfigError as err:
        raise SystemExit(f"Home Base can't start: {err}")
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
