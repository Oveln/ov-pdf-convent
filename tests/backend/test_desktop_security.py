"""Exercise HTTP and websocket ASGI behavior without optional TestClient packages."""
import asyncio
import importlib
import json

import pytest
from fastapi import FastAPI, WebSocket

TOKEN = "a" * 64


def client(token=TOKEN):
    module = importlib.import_module("app.desktop_security")
    app = FastAPI()
    app.add_middleware(module.DesktopSessionMiddleware, token=token)

    @app.get("/api/tasks")
    def tasks():
        return []

    @app.websocket("/ws")
    async def ws(socket: WebSocket):
        await socket.accept()
        await socket.send_json({"ready": True})
        await socket.close()

    return app


def request(app, path="/api/tasks", headers=None, websocket=False):
    sent = []
    queryless, _, query = path.partition("?")
    values = {"host": "127.0.0.1:43129", **{k.lower(): v for k, v in (headers or {}).items()}}
    scope = {"type": "websocket" if websocket else "http", "asgi": {"version": "3.0"}, "scheme": "ws" if websocket else "http", "http_version": "1.1", "method": "GET", "path": queryless, "raw_path": queryless.encode(), "query_string": query.encode(), "root_path": "", "headers": [(k.encode(), v.encode()) for k, v in values.items()], "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 43129), "subprotocols": []}

    async def receive():
        return {"type": "websocket.connect"} if websocket else {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return sent


@pytest.mark.parametrize("headers", [{}, {"X-OV-Desktop-Token": "wrong"}, {"Authorization": TOKEN}])
def test_desktop_http_rejects_missing_or_incorrect_token(headers):
    assert request(client(), headers=headers)[0]["status"] == 403


def test_desktop_http_accepts_only_session_header_and_exact_local_host():
    app = client()
    headers = {"X-OV-Desktop-Token": TOKEN}
    assert request(app, headers=headers)[0]["status"] == 200
    assert request(app, headers={**headers, "Host": "evil.test"})[0]["status"] == 403
    assert request(app, headers={**headers, "Origin": "https://evil.test"})[0]["status"] == 403
    assert request(app, headers={**headers, "Origin": "http://127.0.0.1:43129"})[0]["status"] == 200


def test_desktop_ws_authentication_and_origin_are_enforced_before_accept():
    app = client()
    for headers in [{}, {"X-OV-Desktop-Token": "wrong"}, {"X-OV-Desktop-Token": TOKEN, "Origin": "https://evil.test"}]:
        assert request(app, "/ws", headers, websocket=True) == [{"type": "websocket.close", "code": 1008}]
    messages = request(app, "/ws", {"X-OV-Desktop-Token": TOKEN, "Origin": "http://127.0.0.1:43129"}, websocket=True)
    assert messages[0]["type"] == "websocket.accept"
    assert json.loads(messages[1]["text"]) == {"ready": True}


def test_browser_mode_without_token_preserves_http_and_ws():
    app = client("")
    assert request(app)[0]["status"] == 200
    assert request(app, "/ws", websocket=True)[0]["type"] == "websocket.accept"


def test_token_in_query_never_authenticates_desktop_requests():
    assert request(client(), "/api/tasks?token=" + TOKEN)[0]["status"] == 403
