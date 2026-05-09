"""
USB 摄像头捕获（独立线程，固定 FPS）
"""

import cv2
import threading
import time
import logging
import numpy as np

log = logging.getLogger(__name__)


class USBCamera:
    def __init__(self, device: int = 0, width: int = 1280, height: int = 720,
                 fps: int = 15):
        self.device = device
        self.width = width
        self.height = height
        self.fps = fps

        self.cap = None
        self._latest_frame = None
        self._lock = threading.Lock()
        self._stop_flag = threading.Event()
        self._thread = None
        self.opened = False

    def open(self) -> bool:
        self.cap = cv2.VideoCapture(self.device, cv2.CAP_V4L2)
        if not self.cap.isOpened():
            # 尝试默认后端
            self.cap = cv2.VideoCapture(self.device)

        if not self.cap.isOpened():
            log.error(f"无法打开摄像头: /dev/video{self.device}")
            return False

        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        self.cap.set(cv2.CAP_PROP_FPS, self.fps)
        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        self.opened = True
        self._stop_flag.clear()
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()
        log.info(f"摄像头已打开: /dev/video{self.device} @ {self.width}x{self.height} {self.fps}fps")
        return True

    def _capture_loop(self):
        while not self._stop_flag.is_set():
            ok, frame = self.cap.read()
            if not ok:
                time.sleep(0.05)
                continue
            with self._lock:
                self._latest_frame = frame

    def read(self):
        """返回最新一帧（非阻塞），无帧时返回 None"""
        with self._lock:
            return None if self._latest_frame is None else self._latest_frame.copy()

    def close(self):
        self._stop_flag.set()
        if self._thread:
            self._thread.join(timeout=1.0)
        if self.cap:
            self.cap.release()
        self.opened = False


class MockCamera:
    """无摄像头时的模拟源，返回渐变彩色图"""

    def __init__(self, *args, **kwargs):
        self.width = kwargs.get("width", 1280)
        self.height = kwargs.get("height", 720)
        self.opened = False
        self._count = 0

    def open(self):
        self.opened = True
        log.info("[MOCK] 模拟摄像头已打开")
        return True

    def read(self):
        if not self.opened:
            return None
        self._count += 1
        # 生成测试图：渐变 + 移动的圆
        img = np.zeros((self.height, self.width, 3), dtype=np.uint8)
        for y in range(self.height):
            img[y, :] = (30, min(255, 40 + y // 4), min(255, 60 + y // 3))
        cx = (self._count * 3) % self.width
        cv2.circle(img, (cx, self.height // 2), 40, (200, 200, 200), -1)
        cv2.putText(img, f"MOCK frame {self._count}", (20, 40),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
        return img

    def close(self):
        self.opened = False
