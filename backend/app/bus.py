"""事件总线：worker 线程发布，WebSocket 订阅者消费（线程安全）。"""
import asyncio
import threading
from typing import Any


class EventBus:
    def __init__(self) -> None:
        self._subs: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=2000)
        with self._lock:
            self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._subs.discard(q)

    def publish(self, type_: str, data: Any) -> None:
        evt = {"type": type_, "data": data}
        loop = self._loop
        if loop is None:
            return

        def _put() -> None:
            for q in list(self._subs):
                try:
                    q.put_nowait(evt)
                except asyncio.QueueFull:
                    pass  # 慢消费者丢事件，UI 依赖 REST 快照兜底

        loop.call_soon_threadsafe(_put)


bus = EventBus()
