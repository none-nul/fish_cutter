"""
标定脚本：可视化引导
1. mm_per_pixel:       点击已知长度物体的两端，输入实际长度
2. camera_to_knife_mm: 手动量测后输入

用法:
    python calibration.py
"""

import cv2
import yaml
import sys
import numpy as np
from modules.camera import USBCamera


CONFIG_PATH = "config.yaml"


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)


# ---------------- 标定主流程 ----------------

class Calibrator:
    def __init__(self, cam: USBCamera):
        self.cam = cam
        self.points = []
        self.current_frame = None

    def mouse_callback(self, event, x, y, flags, param):
        if event == cv2.EVENT_LBUTTONDOWN:
            if len(self.points) < 2:
                self.points.append((x, y))
                print(f"  点 {len(self.points)}: ({x}, {y})")

    def calibrate_mm_per_pixel(self):
        print("\n" + "="*60)
        print("步骤 1/2: 标定 mm_per_pixel")
        print("="*60)
        print("1. 放一把尺子（或已知长度物体）在传送带上")
        print("2. 在画面中点击两端（共两点）")
        print("3. 按 R 重置 / 按 Enter 确认 / 按 ESC 退出\n")

        cv2.namedWindow("Calibrate mm/pixel", cv2.WINDOW_NORMAL)
        cv2.setMouseCallback("Calibrate mm/pixel", self.mouse_callback)

        while True:
            frame = self.cam.read()
            if frame is None:
                continue
            display = frame.copy()

            # 画已选点
            for i, p in enumerate(self.points):
                cv2.circle(display, p, 8, (0, 255, 0), -1)
                cv2.putText(display, f"P{i+1}", (p[0]+12, p[1]-8),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)

            if len(self.points) == 2:
                cv2.line(display, self.points[0], self.points[1],
                         (0, 255, 0), 2)
                pix_dist = np.hypot(
                    self.points[0][0] - self.points[1][0],
                    self.points[0][1] - self.points[1][1]
                )
                text = f"pixel distance: {pix_dist:.1f}"
                cv2.putText(display, text, (10, 30),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)

            # 操作提示
            cv2.putText(display, "LMB: select  R: reset  Enter: confirm  ESC: exit",
                        (10, display.shape[0] - 15),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)

            cv2.imshow("Calibrate mm/pixel", display)
            key = cv2.waitKey(1) & 0xFF
            if key == 27:           # ESC
                cv2.destroyAllWindows()
                return None
            elif key == ord('r'):
                self.points = []
                print("  已重置")
            elif key == 13 or key == 10:  # Enter
                if len(self.points) != 2:
                    print("  请先点击两个点")
                    continue
                pix_dist = np.hypot(
                    self.points[0][0] - self.points[1][0],
                    self.points[0][1] - self.points[1][1]
                )
                try:
                    real_mm = float(input(f"\n  两点像素距离 = {pix_dist:.1f}\n  请输入实际长度 (mm): "))
                except ValueError:
                    print("  无效输入")
                    continue
                mm_per_pixel = real_mm / pix_dist
                print(f"\n  ✓ mm_per_pixel = {mm_per_pixel:.5f}")
                cv2.destroyAllWindows()
                return mm_per_pixel

    def input_camera_to_knife(self):
        print("\n" + "="*60)
        print("步骤 2/2: 输入摄像头画面右边缘 → 刀口的实际距离")
        print("="*60)
        print("请用尺量测画面右边缘到刀口的距离（沿传送带方向）")
        while True:
            try:
                val = float(input("  距离 (mm): "))
                if val < 0:
                    print("  必须为正数")
                    continue
                return val
            except ValueError:
                print("  无效输入")


def main():
    cfg = load_config()

    cam = USBCamera(
        device=cfg["cameras"]["side"]["device_id"],
        width=cfg["cameras"]["side"]["width"],
        height=cfg["cameras"]["side"]["height"],
        fps=cfg["cameras"]["side"]["fps"]
    )

    if not cam.open():
        print("无法打开摄像头")
        sys.exit(1)

    import time
    time.sleep(1.0)  # 等摄像头稳定

    try:
        calibrator = Calibrator(cam)
        mm_per_pixel = calibrator.calibrate_mm_per_pixel()
        if mm_per_pixel is None:
            print("已取消")
            return

        cam2knife = calibrator.input_camera_to_knife()

        # 写回 config
        cfg["calibration"]["mm_per_pixel"] = float(mm_per_pixel)
        cfg["calibration"]["camera_to_knife_mm"] = float(cam2knife)
        cfg["calibration"]["calibrated"] = True
        save_config(cfg)

        print("\n" + "="*60)
        print("✓ 标定完成！")
        print(f"  mm_per_pixel       = {mm_per_pixel:.5f}")
        print(f"  camera_to_knife_mm = {cam2knife}")
        print(f"  已写入 {CONFIG_PATH}")
        print("="*60)

    finally:
        cam.close()


if __name__ == "__main__":
    main()
