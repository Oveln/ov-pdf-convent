"""Opt-in desktop-only ASGI session guard; unset token preserves browser launchers."""
from __future__ import annotations

import os
import re
import secrets

from starlette.responses import JSONResponse


class DesktopSessionMiddleware:
    def __init__(self, app, token: str | None = None):
        self.app = app
        self.token = os.environ.get("OV_DESKTOP_TOKEN", "") if token is None else token

    async def __call__(self, scope, receive, send):
        if not self.token or scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = scope.get("headers", [])
        tokens = [v for k, v in headers if k.lower() == b"x-ov-desktop-token"]
        hosts = [v.decode("latin-1") for k, v in headers if k.lower() == b"host"]
        origins = [v.decode("latin-1") for k, v in headers if k.lower() == b"origin"]
        host = hosts[0] if len(hosts) == 1 else ""
        local = re.fullmatch(r"127\.0\.0\.1:[1-9][0-9]{0,4}", host) is not None
        correct_origin = not origins or origins == ["http://" + host]
        authorized = len(tokens) == 1 and secrets.compare_digest(tokens[0], self.token.encode("utf-8"))
        if not (authorized and local and correct_origin):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            else:
                await JSONResponse({"detail": "桌面会话未授权，请从 Electron 窗口访问。"}, status_code=403)(scope, receive, send)
            return
        await self.app(scope, receive, send)
