"""
USB 攝像頭捕獲（獨立線程，固定 FPS）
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
            # 嘗試默認後端
            self.cap = cv2.VideoCapture(self.device)

        if not self.cap.isOpened():
            log.error(f"無法打開攝像頭: /dev/video{self.device}")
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
        log.info(f"攝像頭已打開: /dev/video{self.device} @ {self.width}x{self.height} {self.fps}fps")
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
        """返回最新一幀（非阻塞），無幀時返回 None"""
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
    """無攝像頭時的模擬源，返回漸變彩色圖"""

    def __init__(self, *args, **kwargs):
        self.width = kwargs.get("width", 1280)
        self.height = kwargs.get("height", 720)
        self.opened = False
        self._count = 0

    def open(self):
        self.opened = True
        log.info("[MOCK] 模擬攝像頭已打開")
        return True

    def read(self):
        if not self.opened:
            return None
        self._count += 1
        # 生成測試圖：漸變 + 移動的圓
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
