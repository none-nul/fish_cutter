"""
魚腹清洗檢測模塊
算法：HSV 顏色閾值檢測
- 乾淨：畫面以白色/淡粉色為主（低飽和度）
- 髒：存在深紅色/暗紅色區域（殘留內臟血水）

後續可替換為分類模型，接口不變。
"""

import cv2
import numpy as np
import logging
from dataclasses import dataclass
from typing import Optional, Tuple

log = logging.getLogger(__name__)


@dataclass
class CleanlinessResult:
    is_clean: bool
    dirty_ratio: float          # 髒污面積佔比 0.0~1.0
    confidence: float           # 判斷置信度
    dirty_mask: Optional[np.ndarray] = None   # 髒污區域 mask（可視化用）
    message: str = ""


class CleanlinessChecker:
    """
    HSV 顏色閾值法檢測魚腹清潔度
    """

    def __init__(self, cfg: dict):
        c = cfg.get("cleanliness", {})
        self.enabled = c.get("enabled", True)
        self.threshold = c.get("dirty_ratio_threshold", 0.05)
        self.max_rewash = c.get("max_rewash_attempts", 3)

        # 紅色 HSV 範圍（兩段，因為紅色在色環首尾）
        self.dirty_lower1 = np.array([
            c.get("dirty_h_low1", 0),
            c.get("dirty_s_low", 60),
            c.get("dirty_v_low", 40)
        ])
        self.dirty_upper1 = np.array([
            c.get("dirty_h_high1", 15),
            c.get("dirty_s_high", 255),
            c.get("dirty_v_high", 255)
        ])
        self.dirty_lower2 = np.array([
            c.get("dirty_h_low2", 165),
            c.get("dirty_s_low", 60),
            c.get("dirty_v_low", 40)
        ])
        self.dirty_upper2 = np.array([
            c.get("dirty_h_high2", 180),
            c.get("dirty_s_high", 255),
            c.get("dirty_v_high", 255)
        ])

    def check(self, frame: np.ndarray) -> CleanlinessResult:
        """
        對底部攝像頭畫面進行清潔度檢測
        frame: BGR 格式 numpy array
        """
        if not self.enabled:
            return CleanlinessResult(
                is_clean=True, dirty_ratio=0.0,
                confidence=1.0, message="檢測未啟用"
            )

        if frame is None:
            return CleanlinessResult(
                is_clean=False, dirty_ratio=0.0,
                confidence=0.0, message="無畫面"
            )

        # 高斯模糊去噪
        blurred = cv2.GaussianBlur(frame, (5, 5), 0)

        # 轉 HSV
        hsv = cv2.cvtColor(blurred, cv2.COLOR_BGR2HSV)

        # 紅色區域 mask（兩段）
        mask1 = cv2.inRange(hsv, self.dirty_lower1, self.dirty_upper1)
        mask2 = cv2.inRange(hsv, self.dirty_lower2, self.dirty_upper2)
        dirty_mask = cv2.bitwise_or(mask1, mask2)

        # 形態學去除小噪點
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
        dirty_mask = cv2.morphologyEx(dirty_mask, cv2.MORPH_OPEN, kernel)
        dirty_mask = cv2.morphologyEx(dirty_mask, cv2.MORPH_CLOSE, kernel)

        # 計算髒污面積比
        total_pixels = frame.shape[0] * frame.shape[1]
        dirty_pixels = np.count_nonzero(dirty_mask)
        dirty_ratio = dirty_pixels / total_pixels

        is_clean = dirty_ratio < self.threshold

        # 置信度：離閾值越遠，置信度越高
        margin = abs(dirty_ratio - self.threshold)
        confidence = min(1.0, margin / self.threshold + 0.5)

        if is_clean:
            msg = f"清潔 ({dirty_ratio*100:.1f}% < {self.threshold*100:.1f}%)"
        else:
            msg = f"未清潔 ({dirty_ratio*100:.1f}% ≥ {self.threshold*100:.1f}%)"

        return CleanlinessResult(
            is_clean=is_clean,
            dirty_ratio=round(dirty_ratio, 4),
            confidence=round(confidence, 3),
            dirty_mask=dirty_mask,
            message=msg
        )

    def draw(self, frame: np.ndarray, result: CleanlinessResult) -> np.ndarray:
        """在底部攝像頭畫面上疊加檢測結果"""
        overlay = frame.copy()

        if result.dirty_mask is not None:
            # 紅色高亮顯示髒污區域
            color_mask = np.zeros_like(frame)
            color_mask[result.dirty_mask > 0] = (0, 0, 255)
            overlay = cv2.addWeighted(overlay, 1.0, color_mask, 0.5, 0)

        # 狀態框
        color = (0, 200, 0) if result.is_clean else (0, 0, 255)
        label = "✓ CLEAN" if result.is_clean else "✗ DIRTY"
        cv2.rectangle(overlay, (10, 10), (400, 80), (0, 0, 0), -1)
        cv2.rectangle(overlay, (10, 10), (400, 80), color, 2)
        cv2.putText(overlay, label, (20, 50),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.2, color, 3)
        cv2.putText(overlay, result.message, (20, 72),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 200, 200), 1)

        return overlay


class AlgorithmPlaceholder:
    """
    預留接口：後續替換為分類模型
    接口與 CleanlinessChecker 完全相同
    """

    def check(self, frame: np.ndarray) -> CleanlinessResult:
        # TODO: 替換為 MobileNetV3 / EfficientNet 分類模型
        return CleanlinessResult(
            is_clean=True,
            dirty_ratio=0.0,
            confidence=0.0,
            message="算法開發中"
        )

    def draw(self, frame: np.ndarray, result: CleanlinessResult) -> np.ndarray:
        overlay = frame.copy()
        cv2.putText(overlay, "CLEANLINESS: DEV", (20, 50),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.0, (128, 128, 128), 2)
        return overlay
