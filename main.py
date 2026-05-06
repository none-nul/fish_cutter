"""
FishCutter 主程序 v2
三攝像頭：側面（魚頭識別）+ 頂部（位置閉環）+ 底部（清洗檢測）
"""

import asyncio
import base64
import cv2
import json
import logging
import threading
import time
import yaml
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
import uvicorn

from modules.camera import USBCamera, MockCamera
from modules.detector import FishHeadDetector
from modules.controller import SerialController
from modules.state import StateMachine, State
from modules.cleanliness import CleanlinessChecker
from modules.position import FishPositionDetector

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S"
)
log = logging.getLogger("main")
CONFIG_PATH = "config.yaml"


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)


class App:
    cfg: dict = None
    cam_side = None
    cam_top = None
    cam_bottom = None
    detector: FishHeadDetector = None
    cleanliness: CleanlinessChecker = None
    position: FishPositionDetector = None
    serial: SerialController = None
    state: StateMachine = None
    worker_thread: threading.Thread = None
    stream_thread: threading.Thread = None
    status_thread: threading.Thread = None
    running: bool = False
    ws_clients: set = set()
    event_loop = None
    latest_frames: dict = {"side": None, "top": None, "bottom": None}
    frames_lock: threading.Lock = threading.Lock()
    rewash_count: int = 0
    last_detections: list = []
    last_det_lock = threading.Lock()


app = App()


def open_camera(device_id: int, cfg_key: dict, name: str):
    cam = USBCamera(
        device=device_id,
        width=cfg_key.get("width", 1280),
        height=cfg_key.get("height", 720),
        fps=cfg_key.get("fps", 15)
    )
    if cam.open():
        log.info(f"[{name}] /dev/video{device_id} 打開成功")
        return cam, True
    log.warning(f"[{name}] 打開失敗，使用 MockCamera")
    mock = MockCamera()
    mock.open()
    return mock, False


def _wait_for_fish_at_camera(app, cfg, st, timeout: float = 8.0):
    """等待底部攝像頭看到魚，返回 True/False"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not app.running or st.is_paused():
            return False
        frame = app.cam_bottom.read()
        if frame is not None:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            # 判斷畫面中是否有明顯物體（非空背景）
            mean_val = float(cv2.mean(gray)[0])
            if mean_val < 200:  # 有物體遮擋攝像頭
                return True
        time.sleep(0.08)
    st.log_event("warn", f"等待魚到達攝像頭超時 ({timeout}s)")
    return False


def _do_cleanliness_check(app, cfg, st, cln, rewash: bool = False):
    """執行清洗檢測。rewash=True 時啟用重洗邏輯"""
    if not cfg["cleanliness"].get("enabled", True):
        return
    max_rewash = cfg["cleanliness"].get("max_rewash_attempts", 3)
    st.set_state(State.WASHING_CHECK)
    time.sleep(0.5)
    for attempt in range(max_rewash + 1):
        frame = app.cam_bottom.read()
        if frame is None:
            time.sleep(0.3)
            continue
        clean_result = cln.check(frame)
        st.update_cleanliness(clean_result)
        if clean_result.is_clean:
            st.log_event("info",
                f"清洗通過 ({clean_result.dirty_ratio*100:.1f}%)")
            return
        else:
            if rewash and attempt < max_rewash:
                app.rewash_count = attempt + 1
                st.log_event("warn",
                    f"清洗不合格，重洗 ({attempt+1}/{max_rewash})")
                st.set_state(State.REWASHING)
                time.sleep(2.0)
                st.set_state(State.WASHING_CHECK)
            else:
                st.log_event("error",
                    f"清洗{'重洗'+str(max_rewash)+'次仍' if rewash else ''}不合格")
                return


def worker_loop():
    cfg = app.cfg
    st = app.state
    det = app.detector
    ser = app.serial
    pos = app.position
    cln = app.cleanliness

    detection_interval = 1.0 / cfg["runtime"]["detection_fps"]
    last_det_time = 0
    st.set_state(State.DETECTING)

    while app.running:
        try:
            if st.is_paused():
                time.sleep(0.2)
                continue

            now = time.time()
            if now - last_det_time < detection_interval:
                time.sleep(0.02)
                continue
            last_det_time = now

            if st.status.state != State.DETECTING:
                time.sleep(0.05)
                continue

            # 側面：魚頭識別
            frame_side = app.cam_side.read()
            if frame_side is None:
                time.sleep(0.1)
                continue

            detections = det.detect(frame_side)
            with app.last_det_lock:
                app.last_detections = detections
            if not detections:
                continue

            fish = max(detections, key=lambda d: d.conf)

            if not st.status.calibrated:
                st.log_event("warn", "未完成標定，無法計算距離")
                continue

            # 計算步數（頂部閉環優先，fallback 側面計算）
            steps = None
            if cfg["position_control"].get("enabled", False):
                frame_top = app.cam_top.read()
                if frame_top is not None:
                    pos_result = pos.detect(frame_top)
                    steps = pos.calculate_steps(pos_result)
                    if steps:
                        st.log_event("info", f"頂部閉環步數: {steps}")

            if steps is None:
                cut_x, cut_y = fish.cut_point
                frame_w = frame_side.shape[1]
                mm_per_pixel = cfg["calibration"]["mm_per_pixel"]
                cam2knife = cfg["calibration"]["camera_to_knife_mm"]
                mm_per_step = cfg["motor"]["mm_per_step"]
                offset_mm = cfg["motor"]["cut_offset_mm"]
                px_to_right = frame_w - cut_x
                distance_mm = (px_to_right * mm_per_pixel
                               + cam2knife + offset_mm)
                steps = int(round(distance_mm / mm_per_step))
                st.update_detection(
                    cut_point=(int(cut_x), int(cut_y)),
                    distance_mm=round(distance_mm, 2),
                    steps=steps,
                    conf=round(fish.conf, 3)
                )

            st.log_event("info",
                f"偵測到魚: conf={fish.conf:.2f}, 步數={steps}")

            # ── 傳送 + 切魚 / 清洗（依 pipeline_mode 分流）──
            st.set_state(State.TRANSPORT)
            if not ser.is_connected():
                st.log_event("error", "串口未連接")
                st.set_state(State.ERROR)
                time.sleep(2)
                st.set_state(State.DETECTING)
                continue

            pipeline_mode = st.status.pipeline_mode
            steps_to_knife = steps
            cam_to_knife = cfg["motor"].get("camera_to_knife_steps", 2000)
            steps_to_camera = max(0, steps_to_knife - cam_to_knife)
            eject_steps = cam_to_knife + cfg["motor"].get("eject_extra_steps", 500)

            if pipeline_mode == "head_only":
                # ── 只切魚頭：0x01 ──
                st.log_event("info", f"發送 CUT_HEAD steps={steps_to_knife}")
                success = ser.cut_head(steps_to_knife,
                    timeout=cfg["serial"]["timeout"])
                if not success:
                    st.log_event("error", "切魚失敗或超時")
                    st.set_state(State.ERROR)
                    time.sleep(2)
                    st.set_state(State.DETECTING)
                    continue
                app.rewash_count = 0

            elif pipeline_mode == "head_and_wash":
                # ── 只清洗：0x02 → STOP(0x08) → 清洗 → EJECT(0x09) ──
                st.log_event("info",
                    f"發送 WASH_ONLY steps={steps_to_camera}")
                if not ser.wash_only(steps_to_camera):
                    st.log_event("error", "WASH_ONLY 發送失敗")
                    st.set_state(State.ERROR)
                    time.sleep(2)
                    st.set_state(State.DETECTING)
                    continue

                # 等待底部攝像頭看到魚 → 發 STOP
                st.set_state(State.WASHING_CHECK)
                fish_seen = _wait_for_fish_at_camera(app, cfg, st)
                if fish_seen:
                    ser.stop()
                    st.log_event("info", "底部攝像頭偵測到魚，發送 STOP")
                    if not ser.wait_for_ack(timeout=5.0):
                        st.log_event("warn", "STM32 未確認停止")

                # 清洗檢測
                app.rewash_count = 0
                _do_cleanliness_check(app, cfg, st, cln, rewash=False)

                # 送出（57 電機不動作）
                st.log_event("info", f"發送 EJECT steps={eject_steps}")
                success = ser.eject(eject_steps, timeout=10.0)
                if not success:
                    st.log_event("error", "EJECT 失敗")

            elif pipeline_mode == "full":
                # ── 全流程：0x04 → STOP(0x08) → 清洗 → CONTINUE(0x0A) ──
                steps_cam_to_knife = cam_to_knife
                st.log_event("info",
                    f"發送 FULL_PROCESS cam={steps_to_camera} "
                    f"knife={steps_cam_to_knife}")
                if not ser.full_process(steps_to_camera, steps_cam_to_knife):
                    st.log_event("error", "FULL_PROCESS 發送失敗")
                    st.set_state(State.ERROR)
                    time.sleep(2)
                    st.set_state(State.DETECTING)
                    continue

                # 等待底部攝像頭看到魚 → 發 STOP
                st.set_state(State.WASHING_CHECK)
                fish_seen = _wait_for_fish_at_camera(app, cfg, st)
                if fish_seen:
                    ser.stop()
                    st.log_event("info", "底部攝像頭偵測到魚，發送 STOP")
                    if not ser.wait_for_ack(timeout=5.0):
                        st.log_event("warn", "STM32 未確認停止")

                # 清洗檢測（含重洗）
                app.rewash_count = 0
                _do_cleanliness_check(app, cfg, st, cln, rewash=True)

                # 繼續走到刀口並切割
                st.log_event("info", "發送 CONTINUE（繼續到刀口 + 下刀）")
                st.set_state(State.TRANSPORT)
                success = ser.continue_cut(timeout=cfg["serial"]["timeout"])
                if not success:
                    st.log_event("error", "CONTINUE 切魚失敗或超時")
                    st.set_state(State.ERROR)
                    time.sleep(2)
                    st.set_state(State.DETECTING)
                    continue

            else:
                st.log_event("warn", f"未知 pipeline_mode: {pipeline_mode}")

            n = st.increment_processed()
            st.log_event("info", f"✓ 完成 #{n}")
            if not st.is_paused():
                st.set_state(State.DETECTING)

        except Exception as e:
            log.exception("worker error")
            st.log_event("error", f"異常: {e}")
            time.sleep(1)


def stream_loop():
    cfg = app.cfg
    det = app.detector
    cln = app.cleanliness
    pos = app.position
    interval = 1.0 / cfg["runtime"]["stream_fps"]
    quality = cfg["runtime"]["stream_quality"]
    last_side_dets = []
    last_det_time = 0

    while app.running:
        t0 = time.time()

        # 側面
        frame_side = app.cam_side.read()
        if frame_side is not None:
            with app.last_det_lock:
                last_side_dets = list(app.last_detections)
            frame_side = det.draw(frame_side, last_side_dets)
            h, w = frame_side.shape[:2]
            cv2.line(frame_side, (w-2, 0), (w-2, h), (80, 80, 80), 1)

        # 頂部
        frame_top = app.cam_top.read()
        if frame_top is not None:
            pos_result = pos.detect(frame_top)
            frame_top = pos.draw(frame_top, pos_result)

        # 底部
        frame_bottom = app.cam_bottom.read()
        if frame_bottom is not None:
            clean_result = cln.check(frame_bottom)
            frame_bottom = cln.draw(frame_bottom, clean_result)

        with app.frames_lock:
            app.latest_frames["side"] = frame_side
            app.latest_frames["top"] = frame_top
            app.latest_frames["bottom"] = frame_bottom

        frames_b64 = {}
        for key, frame in app.latest_frames.items():
            if frame is None:
                frames_b64[key] = None
                continue
            ok, buf = cv2.imencode(".jpg", frame,
                                   [cv2.IMWRITE_JPEG_QUALITY, quality])
            if ok:
                frames_b64[key] = base64.b64encode(
                    buf.tobytes()).decode("ascii")

        broadcast(json.dumps({
            "type": "frames",
            "data": frames_b64,
            "timestamp": time.time()
        }))

        elapsed = time.time() - t0
        if elapsed < interval:
            time.sleep(interval - elapsed)


def status_broadcast_loop():
    while app.running:
        try:
            status = app.state.get_status()
            status["machine_name"] = app.cfg["machine"]["name"]
            status["machine_id"] = app.cfg["machine"]["id"]
            status["rewash_count"] = app.rewash_count
            status["position_loop_enabled"] = \
                app.cfg["position_control"].get("enabled", False)
            broadcast(json.dumps({"type": "status", "data": status}))
        except Exception as e:
            log.error(f"status broadcast: {e}")
        time.sleep(0.5)


def broadcast(message: str):
    if not app.event_loop or not app.ws_clients:
        return
    asyncio.run_coroutine_threadsafe(
        _broadcast_async(message), app.event_loop)


async def _broadcast_async(message: str):
    dead = set()
    for ws in list(app.ws_clients):
        try:
            await ws.send_text(message)
        except Exception:
            dead.add(ws)
    for ws in dead:
        app.ws_clients.discard(ws)


def init_hardware():
    cfg = app.cfg
    cams = cfg["cameras"]
    app.cam_side, side_ok = open_camera(
        cams["side"]["device_id"], cams["side"], "SIDE")
    app.cam_top, top_ok = open_camera(
        cams["top"]["device_id"], cams["top"], "TOP")
    app.cam_bottom, bottom_ok = open_camera(
        cams["bottom"]["device_id"], cams["bottom"], "BOTTOM")
    app.state.set_camera_ok(side_ok)

    app.detector = FishHeadDetector(
        model_path=cfg["model"]["path"],
        conf=cfg["model"]["conf_threshold"],
        imgsz=cfg["model"]["imgsz"],
        num_threads=cfg["model"]["num_threads"]
    )
    app.cleanliness = CleanlinessChecker(cfg)
    app.position = FishPositionDetector(
        cfg=cfg,
        mm_per_pixel=cfg["calibration"].get("mm_per_pixel"),
        mm_per_step=cfg["motor"]["mm_per_step"]
    )

    app.serial = SerialController(
        port=cfg["serial"]["port"],
        baudrate=cfg["serial"]["baudrate"],
        timeout=cfg["serial"]["timeout"]
    )
    ser_ok = app.serial.connect()
    app.state.set_serial_ok(ser_ok)
    if not ser_ok:
        app.state.log_event("warn",
            f"串口連接失敗: {cfg['serial']['port']}")

    def on_stm32_status(cmd, data):
        if len(data) >= 3:
            mode_map = {0x00: "head_only", 0x01: "head_and_wash", 0x02: "full"}
            mode = mode_map.get(data[0], "full")
            fish_type_map = {0x01: "bass", 0x02: "grass_carp",
                             0x03: "catfish", 0x04: "crucian_carp"}
            fish_type_id = fish_type_map.get(data[1], "bass")
            motor_states = {0x00: "idle", 0x01: "running",
                            0x02: "error", 0x03: "estop"}
            motor = motor_states.get(data[2], "unknown")
            log.info(f"STM32 status: mode={mode}, fish={fish_type_id}, motor={motor}")
            app.state.set_pipeline_mode(mode)
            types = cfg.get("processing", {}).get("fish_types", [])
            match = next((t for t in types if t["id"] == fish_type_id), None)
            if match:
                app.state.set_fish_type(match["id"], match["name"])
    app.serial.on_status = on_stm32_status

    calibrated = bool(cfg["calibration"].get("calibrated"))
    app.state.set_calibrated(calibrated)
    if not calibrated:
        app.state.log_event("warn", "未完成標定")

    default_type = cfg.get("processing", {}).get("default_fish_type", "bass")
    types = cfg.get("processing", {}).get("fish_types", [])
    default_match = next((t for t in types if t["id"] == default_type), None)
    if default_match:
        app.state.set_fish_type(default_match["id"], default_match["name"])
    else:
        app.state.set_fish_type("bass", "鱸魚")

    pipeline_mode = cfg.get("processing", {}).get("pipeline_mode", "full")
    app.state.set_pipeline_mode(pipeline_mode)

    with app.state._lock:
        for t in types:
            app.state.status.fish_type_counts.setdefault(t["id"], 0)


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI):
    app.event_loop = asyncio.get_event_loop()
    app.cfg = load_config()
    app.state = StateMachine()
    app.state.log_event("info",
        f"系統啟動: {app.cfg['machine']['name']}")
    init_hardware()
    app.running = True

    if app.cfg["runtime"]["auto_start"]:
        app.worker_thread = threading.Thread(
            target=worker_loop, daemon=True)
        app.worker_thread.start()

    app.stream_thread = threading.Thread(
        target=stream_loop, daemon=True)
    app.stream_thread.start()
    app.status_thread = threading.Thread(
        target=status_broadcast_loop, daemon=True)
    app.status_thread.start()

    yield

    app.running = False
    for cam in [app.cam_side, app.cam_top, app.cam_bottom]:
        if cam:
            try:
                cam.close()
            except Exception:
                pass
    if app.serial:
        app.serial.disconnect()
    log.info("Shutdown complete")


fastapi_app = FastAPI(lifespan=lifespan)


@fastapi_app.get("/")
async def index():
    return FileResponse("web/static/index.html")


@fastapi_app.get("/api/status")
async def api_status():
    st = app.state.get_status()
    st["machine_name"] = app.cfg["machine"]["name"]
    st["machine_id"] = app.cfg["machine"]["id"]
    st["position_loop_enabled"] = \
        app.cfg["position_control"].get("enabled", False)
    return st


@fastapi_app.post("/api/start")
async def api_start():
    if app.state.is_paused():
        app.state.set_paused(False)
        app.state.log_event("info", "系統已恢復運行")
        return {"ok": True}
    if app.worker_thread and app.worker_thread.is_alive():
        return {"ok": False, "msg": "已在運行"}
    app.state.set_paused(False)
    app.worker_thread = threading.Thread(
        target=worker_loop, daemon=True)
    app.worker_thread.start()
    app.state.log_event("info", "系統啟動運行")
    return {"ok": True}


@fastapi_app.post("/api/pause")
async def api_pause():
    app.state.set_paused(True)
    return {"ok": True}


@fastapi_app.post("/api/emergency_stop")
async def api_emergency():
    if app.serial and app.serial.is_connected():
        app.serial.emergency_stop()
    app.state.set_paused(True)
    app.state.log_event("error", "🛑 急停觸發")
    return {"ok": True}


@fastapi_app.post("/api/reset_counter")
async def api_reset():
    app.state.reset_counter()
    return {"ok": True}


@fastapi_app.post("/api/set_offset")
async def api_set_offset(payload: dict):
    offset = float(payload.get("offset_mm", 0))
    app.cfg["motor"]["cut_offset_mm"] = offset
    save_config(app.cfg)
    app.state.log_event("info", f"下刀偏移量: {offset} mm")
    return {"ok": True, "offset_mm": offset}


@fastapi_app.post("/api/cleanliness/threshold")
async def api_set_threshold(payload: dict):
    threshold = float(payload.get("threshold", 0.05))
    app.cfg["cleanliness"]["dirty_ratio_threshold"] = threshold
    app.cleanliness = CleanlinessChecker(app.cfg)
    save_config(app.cfg)
    app.state.log_event("info", f"清潔度閾值: {threshold*100:.1f}%")
    return {"ok": True}


@fastapi_app.post("/api/position/toggle")
async def api_toggle_position():
    current = app.cfg["position_control"].get("enabled", False)
    app.cfg["position_control"]["enabled"] = not current
    app.position.enabled = not current
    save_config(app.cfg)
    app.state.log_event("info",
        f"頂部閉環控制已{'啟用' if not current else '停用'}")
    return {"ok": True, "enabled": not current}


@fastapi_app.get("/api/fish_types")
async def api_get_fish_types():
    types = app.cfg.get("processing", {}).get("fish_types", [])
    current = app.state.status.fish_type
    return {"ok": True, "types": types, "current": current}


@fastapi_app.post("/api/pipeline_mode")
async def api_set_pipeline_mode(payload: dict):
    mode = payload.get("mode", "")
    if mode not in ("head_only", "head_and_wash", "full"):
        return {"ok": False, "msg": f"無效模式: {mode}"}
    app.cfg["processing"]["pipeline_mode"] = mode
    save_config(app.cfg)
    app.state.set_pipeline_mode(mode)
    return {"ok": True, "mode": mode}


@fastapi_app.post("/api/dc_speed")
async def api_set_dc_speed(payload: dict):
    motor_id = int(payload.get("motor", 1))
    speed = int(payload.get("speed", 0))
    if motor_id not in (1, 2):
        return {"ok": False, "msg": f"無效電機 id: {motor_id}"}
    speed = max(-100, min(100, speed))
    if app.serial and app.serial.is_connected():
        ok = app.serial.set_dc_speed(motor_id, speed)
        if ok:
            app.state.log_event("info", f"DC{motor_id} 調速: {speed}%")
            return {"ok": True, "motor": motor_id, "speed": speed}
        return {"ok": False, "msg": "發送失敗"}
    return {"ok": False, "msg": "串口未連接"}


@fastapi_app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    app.ws_clients.add(ws)
    log.info(f"WS connected. Total: {len(app.ws_clients)}")
    try:
        status = app.state.get_status()
        status["machine_name"] = app.cfg["machine"]["name"]
        status["machine_id"] = app.cfg["machine"]["id"]
        status["position_loop_enabled"] = \
            app.cfg["position_control"].get("enabled", False)
        await ws.send_text(json.dumps({"type": "status", "data": status}))
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        app.ws_clients.discard(ws)
        log.info(f"WS disconnected. Total: {len(app.ws_clients)}")


fastapi_app.mount("/static", StaticFiles(directory="web/static"),
                  name="static")

if __name__ == "__main__":
    cfg = load_config()
    uvicorn.run(
        fastapi_app,
        host=cfg["web"]["host"],
        port=cfg["web"]["port"],
        log_level="info"
    )
