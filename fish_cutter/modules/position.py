"""
顶部摄像头鱼位置检测模块
用途：闭环控制传送带步数
      通过顶部视角检测鱼的实际位置，精确计算需要移动的步数

当前状态：接口已定义，算法待确认后实现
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
    fish_center_x: Optional[int] = None    # 鱼重心 X 像素座标
    fish_center_y: Optional[int] = None    # 鱼重心 Y 像素座标
    fish_bbox: Optional[Tuple] = None      # (x1, y1, x2, y2)
    distance_to_target_px: Optional[int] = None   # 距离目标位置的像素距离
    distance_to_target_mm: Optional[float] = None  # 距离目标位置的实际距离
    steps_required: Optional[int] = None          # 需要的步进电机步数
    confidence: float = 0.0
    message: str = ""


class FishPositionDetector:
    """
    顶部摄像头鱼位置检测
    用于闭环控制：检测鱼到达刀口前的精确位置，
    动态修正传送带步数

    算法待确认，目前返回 detected=False
    """

    def __init__(self, cfg: dict, mm_per_pixel: float = None,
                 mm_per_step: float = 0.01):
        pc = cfg.get("position_control", {})
        self.enabled = pc.get("enabled", False)
        self.conf_threshold = pc.get("fish_detection_conf", 0.5)
        self.mm_per_pixel = mm_per_pixel
        self.mm_per_step = mm_per_step

        # 目标位置：鱼头应该到达的 X 像素座标（需标定）
        # 对应刀口在顶部视角的投影位置
        self.target_x_px: Optional[int] = None

        log.info(f"FishPositionDetector: enabled={self.enabled}")
        if not self.enabled:
            log.info("顶部闭环控制未启用，将使用侧面摄像头计算步数")

    def set_target_x(self, x: int):
        """设置刀口在顶部摄像头视角的 X 像素座标（标定用）"""
        self.target_x_px = x
        log.info(f"顶部摄像头刀口目标 X = {x} px")

    def detect(self, frame: np.ndarray) -> PositionResult:
        """
        检测鱼在顶部视角的位置

        TODO: 实现以下算法（待确认）：
        选项 A：颜色分割（鱼体轮廓）
        选项 B：YOLOv8 检测（需要训练）
        选项 C：背景差分（传送带固定背景）
        选项 D：光流法（追踪移动物体）
        """
        if not self.enabled:
            return PositionResult(
                detected=False,
                message="顶部闭环控制未启用"
            )

        if frame is None:
            return PositionResult(detected=False, message="无画面")

        # =============================================
        # TODO: 在此实现鱼位置检测算法
        # 算法确认后填入，接口保持不变
        # =============================================
        # 临时：返回未检测到
        return PositionResult(
            detected=False,
            confidence=0.0,
            message="算法开发中"
        )

    def calculate_steps(self, result: PositionResult) -> Optional[int]:
        """
        根据位置结果计算需要的步数
        如果检测失败，返回 None（主程序将使用侧面摄像头计算的步数作为 fallback）
        """
        if not result.detected:
            return None
        if result.steps_required is not None:
            return result.steps_required
        return None

    def draw(self, frame: np.ndarray, result: PositionResult) -> np.ndarray:
        """叠加顶部视角检测结果"""
        overlay = frame.copy()
        h, w = overlay.shape[:2]

        # 刀口目标线
        if self.target_x_px is not None:
            cv2.line(overlay, (self.target_x_px, 0),
                     (self.target_x_px, h), (0, 0, 255), 2)
            cv2.putText(overlay, "KNIFE", (self.target_x_px + 5, 30),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)

        # 检测结果
        if result.detected and result.fish_bbox:
            x1, y1, x2, y2 = result.fish_bbox
            cv2.rectangle(overlay, (x1, y1), (x2, y2), (0, 255, 0), 2)
            if result.fish_center_x is not None:
                cv2.circle(overlay, (result.fish_center_x,
                                     result.fish_center_y), 8,
                           (0, 255, 0), -1)

        # 状态文字
        status = result.message if result.message else "等待鱼..."
        cv2.rectangle(overlay, (10, 10), (500, 50), (0, 0, 0), -1)
        cv2.putText(overlay, f"TOP CAM | {status}", (15, 38),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 0), 2)

        if not self.enabled:
            cv2.putText(overlay, "CLOSED-LOOP: DISABLED", (w - 320, 38),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (128, 128, 128), 2)

        return overlay
