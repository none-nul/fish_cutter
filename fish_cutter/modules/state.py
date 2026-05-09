import time
import threading
import logging
from enum import Enum
from dataclasses import dataclass, field
from typing import Optional, Callable
from datetime import datetime

log = logging.getLogger(__name__)


class State(str, Enum):
    IDLE          = "idle"
    DETECTING     = "detecting"
    TRANSPORT     = "transport"
    ERROR         = "error"
    PAUSED        = "paused"
    WASHING_CHECK = "washing_check"
    REWASHING     = "rewashing"


@dataclass
class SystemStatus:
    state: str = State.IDLE
    total_processed: int = 0
    uptime_sec: float = 0
    start_time: float = 0
    last_cut_point_px: Optional[tuple] = None
    last_distance_mm: Optional[float] = None
    last_steps: Optional[int] = None
    last_conf: Optional[float] = None
    camera_ok: bool = False
    serial_ok: bool = False
    calibrated: bool = False
    last_clean: Optional[bool] = None
    last_dirty_ratio: Optional[float] = None
    last_clean_msg: str = ""
    fish_type: str = "bass"
    fish_type_name: str = "鲈鱼"
    pipeline_mode: str = "full"
    fish_type_counts: dict = field(default_factory=dict)
    events: list = field(default_factory=list)
    hourly_counts: list = field(default_factory=lambda: [0] * 24)


class StateMachine:
    def __init__(self):
        self.status = SystemStatus()
        self.status.start_time = time.time()
        self._lock = threading.Lock()
        self._paused = False

    def set_state(self, state: State):
        with self._lock:
            if self.status.state != state:
                log.info(f"State: {self.status.state} → {state}")
                self.status.state = state

    def get_status(self) -> dict:
        with self._lock:
            self.status.uptime_sec = time.time() - self.status.start_time
            return {
                "state": self.status.state,
                "total_processed": self.status.total_processed,
                "uptime_sec": self.status.uptime_sec,
                "last_cut_point_px": self.status.last_cut_point_px,
                "last_distance_mm": self.status.last_distance_mm,
                "last_steps": self.status.last_steps,
                "last_conf": self.status.last_conf,
                "camera_ok": self.status.camera_ok,
                "serial_ok": self.status.serial_ok,
                "calibrated": self.status.calibrated,
                "last_clean": self.status.last_clean,
                "last_dirty_ratio": self.status.last_dirty_ratio,
                "last_clean_msg": self.status.last_clean_msg,
                "fish_type": self.status.fish_type,
                "fish_type_name": self.status.fish_type_name,
                "pipeline_mode": self.status.pipeline_mode,
                "fish_type_counts": dict(self.status.fish_type_counts),
                "events": list(self.status.events[-50:]),
                "hourly_counts": list(self.status.hourly_counts),
            }

    def set_camera_ok(self, ok: bool):
        with self._lock:
            self.status.camera_ok = ok

    def set_serial_ok(self, ok: bool):
        with self._lock:
            self.status.serial_ok = ok

    def set_calibrated(self, ok: bool):
        with self._lock:
            self.status.calibrated = ok

    def update_detection(self, cut_point, distance_mm, steps, conf):
        with self._lock:
            self.status.last_cut_point_px = cut_point
            self.status.last_distance_mm = distance_mm
            self.status.last_steps = steps
            self.status.last_conf = conf

    def update_cleanliness(self, result):
        with self._lock:
            self.status.last_clean = getattr(result, "is_clean", None)
            self.status.last_dirty_ratio = getattr(result, "dirty_ratio", None)
            self.status.last_clean_msg = getattr(result, "message", "")

    def increment_processed(self):
        with self._lock:
            self.status.total_processed += 1
            self.status.hourly_counts[datetime.now().hour] += 1
            ft = self.status.fish_type
            self.status.fish_type_counts[ft] = \
                self.status.fish_type_counts.get(ft, 0) + 1
            return self.status.total_processed

    def reset_counter(self):
        with self._lock:
            self.status.total_processed = 0
            self.status.hourly_counts = [0] * 24
            self.status.fish_type_counts = {}
        self.log_event("info", "处理计数已重置")

    def set_paused(self, paused: bool):
        with self._lock:
            self._paused = paused
        if paused:
            self.set_state(State.PAUSED)
            self.log_event("warn", "系统已暂停")
        else:
            self.set_state(State.DETECTING)
            self.log_event("info", "系统已恢复")

    def set_fish_type(self, type_id: str, type_name: str):
        with self._lock:
            self.status.fish_type = type_id
            self.status.fish_type_name = type_name

    def set_pipeline_mode(self, mode: str):
        with self._lock:
            self.status.pipeline_mode = mode
        labels = {"head_only": "只切鱼头", "head_and_wash": "只清洗", "full": "全部流程"}
        self.log_event("info", f"流程模式切换: {labels.get(mode, mode)}")

    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    def log_event(self, level: str, message: str):
        ev = {
            "timestamp": datetime.now().strftime("%H:%M:%S"),
            "level": level,
            "message": message
        }
        with self._lock:
            self.status.events.append(ev)
            if len(self.status.events) > 200:
                self.status.events = self.status.events[-200:]
        log.info(f"[{level}] {message}")
