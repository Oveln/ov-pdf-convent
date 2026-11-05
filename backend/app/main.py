"""FastAPI 入口：REST + WS + 前端静态托管（构建后单端口部署）。"""
from __future__ import annotations

import asyncio

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from . import settings
from .api.routes import router
from .bus import bus
from .metrics import metrics

app = FastAPI(title="ov-pdf-convert", version="0.1.0")
app.include_router(router)


@app.on_event("startup")
async def _startup() -> None:
    settings.ensure_dirs()
    bus.attach_loop(asyncio.get_running_loop())
    metrics.start()


@app.on_event("shutdown")
async def _shutdown() -> None:
    metrics.stop()


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    q = bus.subscribe()
    try:
        while True:
            evt = await q.get()
            await ws.send_json(evt)
    except (WebSocketDisconnect, Exception):
        pass
    finally:
        bus.unsubscribe(q)


# 前端构建产物存在时，同端口托管（开发期走 Vite 5173 代理）
if settings.FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(html=True, directory=str(settings.FRONTEND_DIST)), name="web")
