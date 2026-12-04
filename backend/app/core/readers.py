"""HDD 单读者有界供帧。

设计见 ``docs/设计/按卷惰性数页与机械盘优化.md`` §2.3：机械盘同一时刻只允许
一个源读者按「文件顺序 × 帧顺序」读帧；读者线程只保留少量帧，队列满时阻塞
生产者（背压），避免把整卷像素读进内存。

帧队列默认 2 帧、64 MiB（先到者生效）；单个超大帧允许单独在途，禁止再追加，
否则一张超大扫描图会永久卡住队列。消费者是件级 writer，取走一帧后才会释放
字节配额。
"""
from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path

from PIL import Image

from . import raster

DEFAULT_MAX_FRAMES_INFLIGHT = 2
DEFAULT_MAX_BYTES = 64 * 1024 * 1024


def _frame_bytes(frame: Image.Image) -> int:
    """按像素/通道估算一帧驻留内存；不调用 tobytes()，避免额外拷贝。"""
    return max(1, int(frame.width) * int(frame.height) * len(frame.getbands()))


class BoundedFrameReader:
    """单读者线程 + 有界队列，按文件/帧顺序产出 ``(path, index, frame)``。

    用法::

        with BoundedFrameReader(paths, dpi=300) as reader:
            for path, index, frame in reader:
                ...

    读者线程在 ``__iter__``/``__enter__`` 时启动；``close()`` 会停止读取并关闭
    所有文件句柄。生产者的异常会暂存，由消费者在队列耗尽后重新抛出。
    """

    def __init__(
        self,
        paths: list[Path],
        *,
        dpi: int = 300,
        exif: bool = True,
        max_frames_inflight: int = DEFAULT_MAX_FRAMES_INFLIGHT,
        max_bytes: int = DEFAULT_MAX_BYTES,
        cancel_event: threading.Event | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        if max_frames_inflight < 1:
            raise ValueError("帧队列上限至少为 1 帧")
        if max_bytes < 1:
            raise ValueError("帧队列字节上限必须大于 0")
        self.paths = [Path(p) for p in paths]
        self.dpi = int(dpi)
        self.exif = bool(exif)
        self.max_frames_inflight = int(max_frames_inflight)
        self.max_bytes = int(max_bytes)
        self._cancel_event = cancel_event
        self._cancel_check = cancel_check
        self._cond = threading.Condition()
        self._items: deque[tuple[Path, int, Image.Image, int]] = deque()
        self._bytes = 0
        self._closed = False
        self._done = False
        self._error: BaseException | None = None
        self._started = False
        self._thread: threading.Thread | None = None
        self._reader_name = "frame-reader"

    # ---- 状态 ----
    def _cancelled(self) -> bool:
        if self._closed:
            return True
        if self._cancel_event is not None and self._cancel_event.is_set():
            return True
        return bool(self._cancel_check and self._cancel_check())

    @property
    def inflight_frames(self) -> int:
        with self._cond:
            return len(self._items)

    @property
    def inflight_bytes(self) -> int:
        with self._cond:
            return self._bytes

    # ---- 生命周期 ----
    def start(self) -> "BoundedFrameReader":
        with self._cond:
            if self._started:
                return self
            self._started = True
            self._thread = threading.Thread(
                target=self._produce, name=self._reader_name, daemon=True,
            )
            self._thread.start()
        return self

    def __enter__(self) -> "BoundedFrameReader":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=10.0)
        with self._cond:
            items = list(self._items)
            self._items.clear()
            self._bytes = 0
            self._cond.notify_all()
        for _path, _index, frame, _n in items:
            try:
                frame.close()
            except Exception:  # noqa: BLE001 - 关帧失败不阻断清理
                pass

    # ---- 生产 ----
    def _produce(self) -> None:
        try:
            for path in self.paths:
                for index, frame in enumerate(
                    raster.open_frames_lazy(path, exif=self.exif, dpi=self.dpi)
                ):
                    if self._cancelled():
                        return
                    nbytes = _frame_bytes(frame)
                    with self._cond:
                        # 队列满、或字节配额会超且已有帧在途时阻塞（背压）。
                        # 空队列允许放行单个超大帧，避免永久等待。
                        while not self._closed and not self._cancelled() and (
                            len(self._items) >= self.max_frames_inflight
                            or (self._bytes + nbytes > self.max_bytes and self._items)
                        ):
                            self._cond.wait(timeout=0.1)
                        if self._closed or self._cancelled():
                            return
                        self._items.append((path, index, frame, nbytes))
                        self._bytes += nbytes
                        self._cond.notify_all()
        except BaseException as exc:  # noqa: BLE001 - 交给消费者重抛
            with self._cond:
                self._error = exc
        finally:
            with self._cond:
                self._done = True
                self._cond.notify_all()

    # ---- 消费 ----
    def __iter__(self) -> Iterator[tuple[Path, int, Image.Image]]:
        self.start()
        while True:
            item = None
            with self._cond:
                while not self._items and not self._done and not self._closed:
                    self._cond.wait(timeout=0.2)
                if self._items:
                    path, index, frame, nbytes = self._items.popleft()
                    self._bytes = max(0, self._bytes - nbytes)
                    self._cond.notify_all()
                    item = (path, index, frame)
            if item is not None:
                # 不能在持锁时 yield：生成器被 close()/GeneratorExit 打断时
                # 会走到 with 的 __exit__，对未持有的锁抛
                # `RuntimeError: cannot release un-acquired lock`。
                yield item
                continue
            with self._cond:
                if self._error is not None:
                    exc = self._error
                    self._error = None
                    raise RuntimeError(f"读取源页失败：{exc}") from exc
                return
