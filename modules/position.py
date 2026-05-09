"""
頂部攝像頭魚位置檢測模塊
用途：閉環控制傳送帶步數
      通過頂部視角檢測魚的實際位置，精確計算需要移動的步數

當前狀態：接口已定義，算法待確認後實現
"""

import cv2
import numpy as np
import logging
from dataclasses import dataclass
from typing import Optional, Tuple

log = logging.getLogger(__name__)


@dataclass
class PositionResult:
    detected: bool
    fish_center_x: Optional[int] = None    # 魚重心 X 像素座標
    fish_center_y: Optional[int] = None    # 魚重心 Y 像素座標
    fish_bbox: Optional[Tuple] = None      # (x1, y1, x2, y2)
    distance_to_target_px: Optional[int] = None   # 距離目標位置的像素距離
    distance_to_target_mm: Optional[float] = None  # 距離目標位置的實際距離
    steps_required: Optional[int] = None          # 需要的步進電機步數
    confidence: float = 0.0
    message: str = ""


class FishPositionDetector:
    """
    頂部攝像頭魚位置檢測
    用於閉環控制：檢測魚到達刀口前的精確位置，
    動態修正傳送帶步數

    算法待確認，目前返回 detected=False
    """

    def __init__(self, cfg: dict, mm_per_pixel: float = None,
                 mm_per_step: float = 0.01):
        pc = cfg.get("position_control", {})
        self.enabled = pc.get("enabled", False)
        self.conf_threshold = pc.get("fish_detection_conf", 0.5)
        self.mm_per_pixel = mm_per_pixel
        self.mm_per_step = mm_per_step

        # 目標位置：魚頭應該到達的 X 像素座標（需標定）
        # 對應刀口在頂部視角的投影位置
        self.target_x_px: Optional[int] = None

        log.info(f"FishPositionDetector: enabled={self.enabled}")
        if not self.enabled:
            log.info("頂部閉環控制未啟用，將使用側面攝像頭計算步數")

    def set_target_x(self, x: int):
        """設置刀口在頂部攝像頭視角的 X 像素座標（標定用）"""
        self.target_x_px = x
        log.info(f"頂部攝像頭刀口目標 X = {x} px")

    def detect(self, frame: np.ndarray) -> PositionResult:
        """
        檢測魚在頂部視角的位置

        TODO: 實現以下算法（待確認）：
        選項 A：顏色分割（魚體輪廓）
        選項 B：YOLOv8 檢測（需要訓練）
        選項 C：背景差分（傳送帶固定背景）
        選項 D：光流法（追蹤移動物體）
        """
        if not self.enabled:
            return PositionResult(
                detected=False,
                message="頂部閉環控制未啟用"
            )

        if frame is None:
            return PositionResult(detected=False, message="無畫面")

        # =============================================
        # TODO: 在此實現魚位置檢測算法
        # 算法確認後填入，接口保持不變
        # =============================================
        # 臨時：返回未檢測到
        return PositionResult(
            detected=False,
            confidence=0.0,
            message="算法開發中"
        )

    def calculate_steps(self, result: PositionResult) -> Optional[int]:
        """
        根據位置結果計算需要的步數
        如果檢測失敗，返回 None（主程序將使用側面攝像頭計算的步數作為 fallback）
        """
        if not result.detected:
            return None
        if result.steps_required is not None:
            return result.steps_required
        return None

    def draw(self, frame: np.ndarray, result: PositionResult) -> np.ndarray:
        """疊加頂部視角檢測結果"""
        overlay = frame.copy()
        h, w = overlay.shape[:2]

        # 刀口目標線
        if self.target_x_px is not None:
            cv2.line(overlay, (self.target_x_px, 0),
                     (self.target_x_px, h), (0, 0, 255), 2)
            cv2.putText(overlay, "KNIFE", (self.target_x_px + 5, 30),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)

        # 檢測結果
        if result.detected and result.fish_bbox:
            x1, y1, x2, y2 = result.fish_bbox
            cv2.rectangle(overlay, (x1, y1), (x2, y2), (0, 255, 0), 2)
            if result.fish_center_x is not None:
                cv2.circle(overlay, (result.fish_center_x,
                                     result.fish_center_y), 8,
                           (0, 255, 0), -1)

        # 狀態文字
        status = result.message if result.message else "等待魚..."
        cv2.rectangle(overlay, (10, 10), (500, 50), (0, 0, 0), -1)
        cv2.putText(overlay, f"TOP CAM | {status}", (15, 38),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 0), 2)

        if not self.enabled:
            cv2.putText(overlay, "CLOSED-LOOP: DISABLED", (w - 320, 38),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (128, 128, 128), 2)

        return overlay
