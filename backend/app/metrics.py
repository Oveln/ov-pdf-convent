"""性能指标：吞吐（滚动 10s）、分阶段平均耗时、CPU/内存采样，1s 一跳广播。"""
import collections
import threading
import time

import psutil

from .bus import bus

STAGES = ("decode", "ocr", "assemble", "render")


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._window: collections.deque = collections.deque()  # (ts, pages)
        self._stage: dict[str, list] = {k: [0, 0.0] for k in STAGES}  # [count, total_ms]
        self.total_pages = 0
        self.queue_depth = 0
        self.engine = "-"
        self.device = "-"
        self._cpu = 0.0
        self._mem = 0.0
        self.cpu_series: collections.deque = collections.deque(maxlen=180)
        self.tput_series: collections.deque = collections.deque(maxlen=180)
        self._stop = threading.Event()

    # ---- 记录 ----
    def add_pages(self, n: int, stage: str, ms_per_page: float) -> None:
        with self._lock:
            self._window.append((time.time(), n))
            self.total_pages += n
            slot = self._stage.get(stage)
            if slot is not None:
                slot[0] += n
                slot[1] += ms_per_page * n

    def stage_avg(self, stage: str) -> float:
        s = self._stage.get(stage)
        if not s or s[0] == 0:
            return 0.0
        return round(s[1] / s[0], 1)

    def throughput(self) -> float:
        with self._lock:
            now = time.time()
            while self._window and now - self._window[0][0] > 10:
                self._window.popleft()
            pages = sum(p for _, p in self._window)
        return round(pages / 10.0, 2)

    # ---- 快照 ----
    def snapshot(self) -> dict:
        return {
            "pages_per_sec": self.throughput(),
            "total_pages": self.total_pages,
            "queue_depth": self.queue_depth,
            "cpu_percent": round(self._cpu, 1),
            "mem_percent": round(self._mem, 1),
            "engine": self.engine,
            "device": self.device,
            "stage_avg_ms": {k: self.stage_avg(k) for k in STAGES},
            "series": {
                "cpu": list(self.cpu_series),
                "tput": list(self.tput_series),
            },
        }

    # ---- 后台采样线程 ----
    def _sampler(self) -> None:
        psutil.cpu_percent(interval=None)  # 预热
        while not self._stop.is_set():
            self._cpu = psutil.cpu_percent(interval=1.0)
            self._mem = psutil.virtual_memory().percent
            snap = self.snapshot()
            self.cpu_series.append(snap["cpu_percent"])
            self.tput_series.append(snap["pages_per_sec"])
            bus.publish("metrics_tick", snap)

    def start(self) -> None:
        threading.Thread(target=self._sampler, daemon=True, name="metrics").start()

    def stop(self) -> None:
        self._stop.set()


metrics = Metrics()
