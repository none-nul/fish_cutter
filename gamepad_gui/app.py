import threading
import time
import os
import glob
import struct
os.environ['SDL_VIDEODRIVER'] = 'dummy'
os.environ['SDL_AUDIODRIVER'] = 'dummy'

import pygame
from flask import Flask
from flask_sock import Sock
import json
import serial

app = Flask(__name__)
sock = Sock(app)

# ── 串口 ──────────────────────────────────────────────
def find_ch340():
    candidates = glob.glob('/dev/ttyUSB*') + glob.glob('/dev/ttyACM*')
    return candidates[0] if candidates else None

ser = None
ser_lock = threading.Lock()

def serial_connect():
    global ser
    port = find_ch340()
    if not port:
        return False
    try:
        with ser_lock:
            ser = serial.Serial(port, 115200, timeout=0.1)
        print(f'[SERIAL] Connected: {port}')
        time.sleep(0.1)
        frame = build_frame(bytes([0x26]) + struct.pack('<f', 0.0))
        with ser_lock:
            ser.write(frame)
        return True
    except Exception as e:
        print(f'[SERIAL] Failed: {e}')
        return False

# ── CRC16-A001 ────────────────────────────────────────
def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc

def build_frame(payload: bytes) -> bytes:
    header = bytes([0x55, 0xAA])
    length = bytes([len(payload)])
    body   = header + length + payload
    crc    = crc16(body)
    tail   = bytes([0x0D, 0x0A])
    return body + struct.pack('<H', crc) + tail

def send_frame(payload: bytes):
    global ser
    frame = build_frame(payload)
    with ser_lock:
        if ser and ser.is_open:
            try:
                ser.write(frame)
                return True
            except Exception as e:
                print(f'[SERIAL] Write error: {e}')
                ser = None
    return False

# ── 常數 ──────────────────────────────────────────────
ARM_MODES      = [0x10, 0x12, 0x14]
ARM_MODE_NAMES = {0x10:'Powerless', 0x11:'Continuous Spin', 0x12:'Normal', 0x14:'Teaching'}

MOTOR_LIMITS = [
    (-2.2,  1.5),
    (-2.0,  1.8),
    (-5.0,  0.0),
    (None,  None),
    (-1.8,  1.9),
]
MOTOR_STEP      = 0.05
MOTOR_STEP_M3   = 0.2 
LIFT_SPEED_MAX  = 1.0
LIFT_POS_MIN    = -12.0
LIFT_POS_MAX    =  0.0
LIFT_LIMIT_ZONE =  0.3

# ── 機械臂狀態 ────────────────────────────────────────
robot_state = {
    'arm_mode_idx': 0,
    'arm_mode': 0x10,
    'lift_enabled': False,
    'lift_pos': 0.0,
    'lift_dir': 1,           # 1=UP, -1=DOWN
    'selected_motor': 1,
    'motor_positions': [0.0]*5,
    'motor_speeds':    [1.0]*5,
    'serial_connected': False,
    'serial_port': '',
    'feedback': {
        'pos':    [0.0]*6,
        'vel':    [0.0]*6,
        'torque': [0.0]*6,
        'mode':   0x10,
        'online': 0,
    }
}
robot_lock = threading.Lock()

# ── 發送指令 ──────────────────────────────────────────
def cmd_arm_mode(mode_byte):
    send_frame(bytes([mode_byte]))

def cmd_arm_positions():
    with robot_lock:
        positions = robot_state['motor_positions'][:]
    payload = b''.join(struct.pack('<f', p) for p in positions)
    send_frame(payload)

def cmd_lift_enable():
    send_frame(bytes([0x21]))

def cmd_lift_disable():
    send_frame(bytes([0x22]))

def cmd_lift_joystick_mode():
    send_frame(bytes([0x25]))

def cmd_lift_speed_joystick(speed_rads):
    speed_rads = max(-1.0, min(1.0, speed_rads))
    if 0 < abs(speed_rads) < 0.25:
        speed_rads = 0.25 * (1 if speed_rads > 0 else -1)
    payload = bytes([0x26]) + struct.pack('<f', speed_rads)
    send_frame(payload)

def cmd_lift_position(pos_rad):
    pos_rad = max(-13.0, min(0.0, pos_rad))
    payload = bytes([0x20]) + struct.pack('<f', pos_rad)
    send_frame(payload)

# ── 串口接收反饋 ──────────────────────────────────────
def serial_recv_loop():
    buf = b''
    while True:
        with ser_lock:
            s = ser
        if s is None or not s.is_open:
            time.sleep(0.5)
            continue
        try:
            chunk = s.read(128)
            if chunk:
                buf += chunk
                while len(buf) >= 82:
                    idx = buf.find(b'\x55\xaa')
                    if idx == -1:
                        buf = b''
                        break
                    if idx > 0:
                        buf = buf[idx:]
                    if len(buf) < 82:
                        break
                    frame   = buf[:82]
                    buf     = buf[82:]
                    length  = frame[2]
                    if length != 75:
                        continue
                    payload = frame[3:3+75]
                    if payload[0] != 0x02:
                        continue
                    off    = 1
                    pos    = [struct.unpack_from('<f', payload, off+i*4)[0] for i in range(6)]; off+=24
                    vel    = [struct.unpack_from('<f', payload, off+i*4)[0] for i in range(6)]; off+=24
                    torque = [struct.unpack_from('<f', payload, off+i*4)[0] for i in range(6)]; off+=24
                    mode   = payload[off]; off+=1
                    online = payload[off]
                    with robot_lock:
                        robot_state['feedback'] = {
                            'pos': pos, 'vel': vel,
                            'torque': torque,
                            'mode': mode, 'online': online
                        }
        except Exception as e:
            print(f'[RECV] {e}')
            time.sleep(0.1)

# ── 手柄狀態 ──────────────────────────────────────────
gamepad_state = {
    'connected': False,
    'axes': [0.0]*6,
    'buttons': [0]*11,
    'hats': [[0,0]],
    'name': ''
}
state_lock   = threading.Lock()
clients      = set()
clients_lock = threading.Lock()

def broadcast(data):
    msg = json.dumps(data)
    with clients_lock:
        dead = set()
        for c in clients:
            try:
                c.send(msg)
            except Exception:
                dead.add(c)
        clients.difference_update(dead)

# ── 按鍵狀態 ──────────────────────────────────────────
btn_prev         = [0]*11
hat_prev         = (0, 0)
dpad_timer       = 0.0
lift_last_active = False

DPAD_INTERVAL = 0.05

def process_gamepad(axes, buttons, hats):
    global btn_prev, hat_prev, dpad_timer, lift_last_active

    hat = tuple(hats[0]) if hats else (0, 0)
    now = time.time()

    # ── RB (idx=5): 循環切換機械臂模式 ──
    if buttons[5] and not btn_prev[5]:
        with robot_lock:
            idx = (robot_state['arm_mode_idx'] + 1) % len(ARM_MODES)
            robot_state['arm_mode_idx'] = idx
            robot_state['arm_mode']     = ARM_MODES[idx]
            mode = robot_state['arm_mode']
        cmd_arm_mode(mode)
        print(f'[ARM] Mode → {ARM_MODE_NAMES[mode]}')

    # ── LB (idx=4): 升降使能/失能 ──
    if buttons[4] and not btn_prev[4]:
        with robot_lock:
            enabled = not robot_state['lift_enabled']
            robot_state['lift_enabled'] = enabled
        if enabled:
            cmd_lift_enable()
            time.sleep(0.1)
            cmd_lift_joystick_mode()
            print('[LIFT] Enabled → Speed Mode')
        else:
            cmd_lift_speed_joystick(0.0)
            cmd_lift_disable()
            print('[LIFT] Disabled')

    # ── X (idx=2): 切換升降方向 ──
    if buttons[2] and not btn_prev[2]:
        with robot_lock:
            robot_state['lift_dir'] *= -1
            d = robot_state['lift_dir']
        print(f'[LIFT] Dir → {"UP" if d==1 else "DOWN"}')

    # ── LT (axis 2): 升降控制，方向由 X 鍵決定 ──
    lt_val    = (axes[2] + 1) / 2
    lt_active = lt_val > 0.05

    with robot_lock:
        enabled = robot_state['lift_enabled']
        d       = robot_state['lift_dir']
        fb_pos  = robot_state['feedback']['pos'][5]

    if enabled:

        if lt_active:
            # 計算速度，帶限位保護
            raw_speed = lt_val * LIFT_SPEED_MAX * d * -1  # d=1 UP→負, d=-1 DOWN→正
            # 接近限位線性減速
            if raw_speed < 0:  # 往上
                margin = fb_pos - LIFT_POS_MIN
                if margin < LIFT_LIMIT_ZONE:
                    raw_speed *= max(0.0, margin / LIFT_LIMIT_ZONE)
                if fb_pos <= LIFT_POS_MIN + 0.05:
                    raw_speed = 0.0
            else:              # 往下
                margin = LIFT_POS_MAX - fb_pos
                if margin < LIFT_LIMIT_ZONE:
                    raw_speed *= max(0.0, margin / LIFT_LIMIT_ZONE)
                if fb_pos >= LIFT_POS_MAX - 0.05:
                    raw_speed = 0.0
            cmd_lift_speed_joystick(raw_speed)
            with robot_lock:
                robot_state['lift_pos'] = fb_pos

        elif lift_last_active and not lt_active:
            # 鬆開：速度清零
            cmd_lift_speed_joystick(0.0)

    lift_last_active = lt_active

    # ── D-pad 上下: 切換電機編號 ──
    if hat[1] != hat_prev[1]:
        if hat[1] == 1:
            with robot_lock:
                robot_state['selected_motor'] = max(1, robot_state['selected_motor'] - 1)
        elif hat[1] == -1:
            with robot_lock:
                robot_state['selected_motor'] = min(5, robot_state['selected_motor'] + 1)

    # ── D-pad 左右: 按住持續旋轉選中電機 ──
    if hat[0] != 0:
        if now - dpad_timer > DPAD_INTERVAL:
            dpad_timer = now
            with robot_lock:
                m   = robot_state['selected_motor'] - 1
                lim = MOTOR_LIMITS[m]
                pos = robot_state['motor_positions'][m]
                step = MOTOR_STEP_M3 if m == 2 else MOTOR_STEP
                pos += step * hat[0]
                if lim[0] is not None: pos = max(lim[0], pos)
                if lim[1] is not None: pos = min(lim[1], pos)
                robot_state['motor_positions'][m] = pos
            cmd_arm_positions()

    hat_prev = hat
    btn_prev = buttons[:]

# ── 手柄輪詢 ──────────────────────────────────────────
def gamepad_loop():
    pygame.init()
    pygame.joystick.init()
    joystick = None

    while True:
        pygame.joystick.quit()
        pygame.joystick.init()
        count = pygame.joystick.get_count()

        if count == 0:
            if joystick is not None:
                joystick = None
                with state_lock:
                    gamepad_state['connected'] = False
                broadcast({**gamepad_state, **get_robot_ui()})
            time.sleep(1)
            continue

        if joystick is None:
            try:
                joystick = pygame.joystick.Joystick(0)
                joystick.init()
                with state_lock:
                    gamepad_state['connected'] = True
                    gamepad_state['name']      = joystick.get_name()
            except pygame.error as e:
                print(f'[JOY] Init error: {e}')
                joystick = None
                time.sleep(1)
                continue

        for event in pygame.event.get():
            pass

        try:
            axes    = [round(joystick.get_axis(i), 3) for i in range(joystick.get_numaxes())]
            buttons = [joystick.get_button(i)         for i in range(joystick.get_numbuttons())]
            hats    = [list(joystick.get_hat(i))      for i in range(joystick.get_numhats())]
        except pygame.error:
            joystick = None
            continue

        with state_lock:
            gamepad_state['axes']    = axes
            gamepad_state['buttons'] = buttons
            gamepad_state['hats']    = hats

        process_gamepad(axes, buttons, hats)
        broadcast({**gamepad_state, **get_robot_ui()})
        time.sleep(0.05)

def get_robot_ui():
    with robot_lock:
        s  = robot_state
        fb = s['feedback']
        return {
            'robot': {
                'arm_mode':        ARM_MODE_NAMES.get(s['arm_mode'], '?'),
                'lift_enabled':    s['lift_enabled'],
                'lift_dir':        'UP' if s['lift_dir'] == 1 else 'DOWN',
                'lift_pos':        round(s['lift_pos'], 3),
                'selected_motor':  s['selected_motor'],
                'motor_positions': [round(p, 3) for p in s['motor_positions']],
                'serial':          s['serial_connected'],
                'serial_port':     s['serial_port'],
                'feedback':        fb,
            }
        }

# ── Flask ─────────────────────────────────────────────
INDEX_HTML = open(os.path.join(os.path.dirname(__file__), 'index.html')).read()

@app.route('/')
def index():
    from flask import render_template_string
    return render_template_string(INDEX_HTML)

@sock.route('/ws')
def ws(ws_conn):
    with clients_lock:
        clients.add(ws_conn)
    try:
        ws_conn.send(json.dumps({**gamepad_state, **get_robot_ui()}))
    except Exception:
        pass
    try:
        while True:
            try:
                ws_conn.receive(timeout=1)
            except Exception:
                pass
            if not ws_conn.connected:
                break
    finally:
        with clients_lock:
            clients.discard(ws_conn)

# ── 串口狀態監控 ──────────────────────────────────────
def serial_monitor():
    while True:
        with ser_lock:
            connected = ser is not None and ser.is_open
        with robot_lock:
            robot_state['serial_connected'] = connected
            if connected and ser:
                robot_state['serial_port'] = ser.port
            else:
                robot_state['serial_port'] = ''
        if not connected:
            serial_connect()
        time.sleep(2)

# ── 啟動 ──────────────────────────────────────────────
if __name__ == '__main__':
    threading.Thread(target=gamepad_loop,     daemon=True).start()
    threading.Thread(target=serial_monitor,   daemon=True).start()
    threading.Thread(target=serial_recv_loop, daemon=True).start()
    app.run(host='0.0.0.0', port=5000, debug=False)