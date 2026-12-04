"""FastAPI 入口：REST + WS + 前端静态托管（构建后单端口部署）。"""
from __future__ import annotations

import asyncio
import logging
import uuid

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import settings
from .api.routes import router
from .bus import bus
from .metrics import metrics
from .version import APP_VERSION
from .desktop_security import DesktopSessionMiddleware

app = FastAPI(title="ov-pdf-convert", version=APP_VERSION)
app.include_router(router)
app.add_middleware(DesktopSessionMiddleware)

logger = logging.getLogger("app")

# 参数校验错误码 → 中文提示（FastAPI/pydantic 默认是英文，直接给小白看等于没提示）
_VALIDATION_HINTS = {
    "missing": "缺少必填项",
    "json_invalid": "请求体不是合法的 JSON",
    "json_type": "请求体格式不正确",
    "string_type": "应为文本",
    "str_type": "应为文本",
    "int_type": "应为整数",
    "int_parsing": "应为整数",
    "float_type": "应为数字",
    "float_parsing": "应为数字",
    "bool_type": "应为 true/false",
    "bool_parsing": "应为 true/false",
    "list_type": "应为列表",
    "dict_type": "应为对象",
}


def _field_label(loc: tuple) -> str:
    """把 pydantic 的 loc（如 ('body', 'items', 0, 'path')）翻成用户能看懂的字段名。"""
    parts = [str(p) for p in loc if p not in ("body", "query", "path", "header")]
    if not parts or all(p.isdigit() for p in parts):
        return "请求体" if loc and loc[0] == "body" else "请求参数"
    return ".".join(parts)


@app.exception_handler(RequestValidationError)
async def _validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """把 422 的英文原文换成中文可操作提示（字段名保留，便于用户对照界面）。"""
    items = [
        f"{_field_label(err.get('loc', ()))}（{_VALIDATION_HINTS.get(str(err.get('type', '')), '格式不正确')}）"
        for err in exc.errors()
    ]
    detail = "请求参数不正确：" + "；".join(items[:3])
    if len(items) > 3:
        detail += f" 等 {len(items)} 处"
    detail += "。请检查后重试。"
    logger.warning("参数校验失败 %s %s：%s", request.method, request.url.path, "；".join(items))
    return JSONResponse(status_code=422, content={"detail": detail})


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """未捕获异常的兜底：英文 "Internal Server Error" 对用户毫无意义。

    返回中文提示 + 错误编号，同时把带同一编号的完整堆栈写进 logs/app.log，
    用户报障时只要报编号 / 发日志即可定位。HTTPException 走 FastAPI 自己的处理器，不受影响。
    """
    error_id = uuid.uuid4().hex[:8]
    logger.exception("未处理异常 [错误编号 %s] %s %s", error_id, request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "detail": (
                "程序处理失败：本次操作没有完成。"
                "请重试；若反复出现，请把 logs\\app.log 发给技术支持"
                f"（错误编号 {error_id}）。"
            ),
            "error_id": error_id,
        },
    )


@app.on_event("startup")
async def _startup() -> None:
    settings.ensure_dirs()
    bus.attach_loop(asyncio.get_running_loop())
    metrics.start()


@app.on_event("shutdown")
async def _shutdown() -> None:
    metrics.stop()
    # 释放 worker 池与全部线程引擎实例（每个并行线程一个，可能是子进程引擎）；
    # 不做这一步就只能指望进程退出时回收，热重载/测试里会留下孤儿进程
    try:
        from .pipeline import pipeline as _pipeline

        _pipeline.shutdown()
    except Exception:  # noqa: BLE001 - 退出路径不允许再抛
        pass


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
