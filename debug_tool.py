#!/usr/bin/env python3
"""
FishCutter 调试工具 — 串口通讯协议 v3.0
协议格式: [0xAA 0x55][CMD][LEN][DATA][CRC16_L CRC16_H][0x0D 0x0A]
CRC16-A001 (Modbus), 初始值 0xFFFF
物理层: 115200-8-N-1
"""
#111
import serial
import serial.tools.list_ports
import struct
import time
import threading
import sys

# ── 协议常量 v3.0 ──────────────────────────────────────────────────────────────
# PC → STM32
CMD_CUT_HEAD     = 0x01
CMD_WASH_ONLY    = 0x02
CMD_EMERGENCY    = 0x03
CMD_FULL_PROCESS = 0x04
CMD_QUERY_STATUS = 0x06
CMD_PING         = 0x07
CMD_STOP         = 0x08
CMD_EJECT        = 0x09
CMD_CONTINUE     = 0x0A
CMD_SET_DC1      = 0x0B
CMD_SET_DC2      = 0x0C
CMD_TEST_STEP57  = 0x0D
CMD_TEST_STEP86  = 0x0E

# STM32 → PC
CMD_ACK_DONE     = 0x81
CMD_ERR          = 0x83
CMD_ACK_PING     = 0x84
CMD_STATUS_REPORT = 0x86

TX_CMD_NAMES = {
    CMD_CUT_HEAD:     "CUT_HEAD",
    CMD_WASH_ONLY:    "WASH_ONLY",
    CMD_EMERGENCY:    "EMERGENCY",
    CMD_FULL_PROCESS: "FULL_PROCESS",
    CMD_QUERY_STATUS: "QUERY_STATUS",
    CMD_PING:         "PING",
    CMD_STOP:         "STOP",
    CMD_EJECT:        "EJECT",
    CMD_CONTINUE:     "CONTINUE",
    CMD_SET_DC1:      "SET_DC1",
    CMD_SET_DC2:      "SET_DC2",
    CMD_TEST_STEP57:  "TEST_STEP57",
    CMD_TEST_STEP86:  "TEST_STEP86",
}

RX_CMD_NAMES = {
    CMD_ACK_DONE:      "ACK_DONE",
    CMD_ERR:           "ERR",
    CMD_ACK_PING:      "ACK_PING",
    CMD_STATUS_REPORT: "STATUS_REPORT",
}

ERR_CODES = {
    0x01: "电机忙 (MOTOR_BUSY)",
    0x02: "86电机超时 (MOTOR86_TIMEOUT)",
    0x03: "57电机超时 (MOTOR57_TIMEOUT)",
    0x04: "CRC校验失败 (CRC_FAIL)",
    0x05: "未知命令 (UNKNOWN_CMD)",
    0x06: "急停锁定中 (ESTOP_LOCKED)",
}

MODE_NAMES = {
    0x00: "只切鱼头 (head_only)",
    0x01: "只清洗 (head_and_wash)",
    0x02: "全流程 (full)",
}

MOTOR_STATE_NAMES = {
    0x00: "空闲 (idle)",
    0x01: "运行中 (running)",
    0x02: "故障 (error)",
    0x03: "急停 (estop)",
}

PROC_TYPE_NAMES = {
    0x01: "切鱼头",
    0x02: "清理腹部",
    0x03: "去内脏",
    0x04: "切片",
}

# ── CRC16-A001 ─────────────────────────────────────────────────────────────────
def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if (crc & 1) else crc >> 1
    return crc

# ── 帧构建 ─────────────────────────────────────────────────────────────────────
def build_frame(cmd: int, data: bytes = b'') -> bytes:
    payload = bytes([cmd, len(data)]) + data
    crc = crc16(payload)
    return b'\xAA\x55' + payload + struct.pack('<H', crc) + b'\x0D\x0A'

# ── 帧解析状态机 ───────────────────────────────────────────────────────────────
class FrameParser:
    def __init__(self):
        self._reset()

    def _reset(self):
        self._state = 0
        self._cmd = 0
        self._len = 0
        self._data = bytearray()
        self._crc = 0

    def feed(self, raw: bytes):
        frames = []
        for b in raw:
            f = self._step(b)
            if f is not None:
                frames.append(f)
        return frames

    def _step(self, b):
        s = self._state
        if s == 0:
            if b == 0xAA: self._state = 1
        elif s == 1:
            self._state = 2 if b == 0x55 else 0
        elif s == 2:
            self._cmd = b; self._state = 3
        elif s == 3:
            self._len = b; self._data = bytearray(); self._state = 4 if b else 5
        elif s == 4:
            self._data.append(b)
            if len(self._data) >= self._len: self._state = 5
        elif s == 5:
            self._crc = b; self._state = 6
        elif s == 6:
            self._crc |= b << 8; self._state = 7
        elif s == 7:
            self._state = 8 if b == 0x0D else 0
        elif s == 8:
            result = None
            if b == 0x0A:
                calc = crc16(bytes([self._cmd, self._len]) + self._data)
                if calc == self._crc:
                    result = {'cmd': self._cmd, 'data': bytes(self._data)}
                else:
                    result = {'cmd': None, 'crc_error': True,
                              'expected': self._crc, 'got': calc}
            self._reset()
            return result
        return None

# ── 接收线程 ───────────────────────────────────────────────────────────────────
class Receiver(threading.Thread):
    def __init__(self, ser):
        super().__init__(daemon=True)
        self.ser = ser
        self.parser = FrameParser()
        self.running = True

    def run(self):
        while self.running:
            try:
                raw = self.ser.read(64)
                if raw:
                    for frame in self.parser.feed(raw):
                        self._print_frame(frame)
            except Exception:
                break

    def _print_frame(self, f):
        ts = _ts()
        if f.get('crc_error'):
            _rx_print(f"[{ts}] {_r('CRC错误')}  期望=0x{f['expected']:04X}  实际=0x{f['got']:04X}")
            return

        cmd  = f['cmd']
        data = f['data']
        name = RX_CMD_NAMES.get(cmd, f"0x{cmd:02X}")

        if cmd == CMD_ACK_DONE:
            _rx_print(f"[{ts}] {_g('← ACK_DONE')}")
        elif cmd == CMD_ACK_PING:
            _rx_print(f"[{ts}] {_g('← ACK_PING')}")
        elif cmd == CMD_ERR:
            err = data[0] if data else 0xFF
            desc = ERR_CODES.get(err, f"未知错误码 0x{err:02X}")
            _rx_print(f"[{ts}] {_r('← ERR')} 0x{err:02X} — {desc}")
        elif cmd == CMD_STATUS_REPORT and len(data) >= 4:
            mode = MODE_NAMES.get(data[0], f"0x{data[0]:02X}")
            ptype = PROC_TYPE_NAMES.get(data[1], f"0x{data[1]:02X}")
            mstate = MOTOR_STATE_NAMES.get(data[2], f"0x{data[2]:02X}")
            _rx_print(f"[{ts}] ← STATUS_REPORT  模式={mode}  类型={ptype}  电机={mstate}")
        else:
            _rx_print(f"[{ts}] ← {name}  data=[{data.hex(' ')}]" if data else f"[{ts}] ← {name}")

# ── ANSI 颜色 ──────────────────────────────────────────────────────────────────
def _g(s): return f"\033[92m{s}\033[0m"
def _r(s): return f"\033[91m{s}\033[0m"
def _y(s): return f"\033[93m{s}\033[0m"
def _ts(): return time.strftime('%H:%M:%S')

def _rx_print(msg):
    print(f"\r{msg}")
    print("> ", end="", flush=True)

# ── 发送辅助 ───────────────────────────────────────────────────────────────────
def send(ser, cmd, data=b''):
    frame = build_frame(cmd, data)
    ser.write(frame)
    name = TX_CMD_NAMES.get(cmd, f"0x{cmd:02X}")
    print(f"[{_ts()}] {_y('→ ' + name)}  [{frame.hex(' ')}]")

# ── 端口选择 ───────────────────────────────────────────────────────────────────
def choose_port():
    ports = list(serial.tools.list_ports.comports())
    if not ports:
        print("未找到任何串口设备")
        return None
    print("可用串口:")
    for i, p in enumerate(ports):
        print(f"  [{i}] {p.device:<12} {p.description}")
    if len(ports) == 1:
        print(f"自动选择: {ports[0].device}")
        return ports[0].device
    try:
        idx = int(input("输入串口编号: ").strip())
        return ports[idx].device
    except (ValueError, IndexError, KeyboardInterrupt):
        return None

# ── 帮助文本 ───────────────────────────────────────────────────────────────────
HELP = """
┌──────────────────────────────────────────────────────────────────────┐
│  命令                           说明                                │
├──────────────────────────────────────────────────────────────────────┤
│  ── 通讯测试 ──                                                     │
│  p                              PING 心跳                           │
│  s                              查询状态 (QUERY_STATUS)             │
│  ── 基本操作 ──                                                     │
│  cut <步数>                     CUT_HEAD — 只切鱼头                 │
│  wash <cam步数>                 WASH_ONLY — 只清洗                  │
│  full <cam步数> <knife步数>     FULL_PROCESS — 全流程               │
│  stop                           STOP — 停止传送带                   │
│  eject <步数>                   EJECT — 送出鱼                      │
│  cont                           CONTINUE — 继续到刀口并切割         │
│  e                              急停                                │
│  ── 单电机测试 ──                                                   │
│  s57 <步数> [rpm]              测试57步进电机                       │
│  s86 <步数> [rpm]              测试86步进电机                       │
│  dc1 <-100..100>               直流刀头电机1   0=制动              │
│  dc2 <-100..100>               直流刀头电机2   0=制动              │
│  ── 其他 ──                                                        │
│  raw <hex...>                  发送原始十六进制帧                   │
│  h / q                         帮助 / 退出                          │
└──────────────────────────────────────────────────────────────────────┘
示例:
  p                 → PING 测试
  s                 → 查询状态
  cut 15000         → 切鱼头: 86走15000步到刀口, 57切割, 复位
  wash 8000         → 只清洗: 86走8000步到摄像头位, 等待stop
  full 8000 2000    → 全流程: cam=8000, knife=2000
  stop              → 停止传送带 (清洗/全流程模式中)
  eject 2500        → 送出鱼2500步
  cont              → 继续切割 (全流程模式中)
  s57 3200 300      → 57步进转1圈 300rpm
  s86 6400 60       → 86步进转2圈 60rpm
  dc1 70            → DC1正转70%
  dc1 -50           → DC1反转50%
  dc1 0             → DC1制动
  dc2 80            → DC2正转80%
"""

# ── 主循环 ─────────────────────────────────────────────────────────────────────
def main():
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.kernel32.SetConsoleMode(
            ctypes.windll.kernel32.GetStdHandle(-11), 7)

    port_name = choose_port()
    if not port_name:
        sys.exit(1)

    try:
        ser = serial.Serial(port_name, baudrate=115200, timeout=0.05)
    except serial.SerialException as ex:
        print(f"打开串口失败: {ex}")
        sys.exit(1)

    print(f"\n已连接 {port_name}  115200bps\n")
    print(HELP)

    rx = Receiver(ser)
    rx.start()

    try:
        while True:
            try:
                line = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not line:
                continue

            parts = line.split()
            cmd = parts[0].lower()

            # ── 通讯测试 ──
            if cmd == 'q':
                break
            elif cmd == 'h':
                print(HELP)
            elif cmd == 'p':
                send(ser, CMD_PING)
            elif cmd == 's':
                send(ser, CMD_QUERY_STATUS)
            elif cmd == 'e':
                send(ser, CMD_EMERGENCY)

            # ── v3.0 操作指令 ──
            elif cmd == 'cut':
                if len(parts) < 2:
                    print("用法: cut <步数>  例: cut 15000")
                    continue
                try:
                    steps = int(parts[1])
                except ValueError:
                    print("步数必须是整数")
                    continue
                send(ser, CMD_CUT_HEAD, struct.pack('<i', steps))

            elif cmd == 'wash':
                if len(parts) < 2:
                    print("用法: wash <cam步数>  例: wash 8000")
                    continue
                try:
                    cam_steps = int(parts[1])
                except ValueError:
                    print("步数必须是整数")
                    continue
                send(ser, CMD_WASH_ONLY, struct.pack('<i', cam_steps))

            elif cmd == 'full':
                if len(parts) < 3:
                    print("用法: full <cam步数> <knife步数>  例: full 8000 2000")
                    continue
                try:
                    cam_steps   = int(parts[1])
                    knife_steps = int(parts[2])
                except ValueError:
                    print("步数必须是整数")
                    continue
                send(ser, CMD_FULL_PROCESS, struct.pack('<ii', cam_steps, knife_steps))

            elif cmd == 'stop':
                send(ser, CMD_STOP)

            elif cmd == 'eject':
                if len(parts) < 2:
                    print("用法: eject <步数>  例: eject 2500")
                    continue
                try:
                    steps = int(parts[1])
                except ValueError:
                    print("步数必须是整数")
                    continue
                send(ser, CMD_EJECT, struct.pack('<i', steps))

            elif cmd == 'cont':
                send(ser, CMD_CONTINUE)

            # ── 直流电机测试 ──
            elif cmd == 'dc1':
                if len(parts) < 2:
                    print("用法: dc1 <-100..100>  例: dc1 70")
                    continue
                try:
                    speed = max(-100, min(100, int(parts[1])))
                except ValueError:
                    print("速度必须是整数 -100..100")
                    continue
                send(ser, CMD_SET_DC1, struct.pack('b', speed))

            elif cmd == 'dc2':
                if len(parts) < 2:
                    print("用法: dc2 <-100..100>  例: dc2 -50")
                    continue
                try:
                    speed = max(-100, min(100, int(parts[1])))
                except ValueError:
                    print("速度必须是整数 -100..100")
                    continue
                send(ser, CMD_SET_DC2, struct.pack('b', speed))

            # ── 单电机测试（兼容旧版测试命令） ──
            elif cmd in ('s57', 's86'):
                if len(parts) < 2:
                    print(f"用法: {cmd} <步数> [rpm]  例: {cmd} 3200 60")
                    continue
                try:
                    steps = int(parts[1])
                    rpm   = int(parts[2]) if len(parts) >= 3 else 60
                    rpm   = max(1, min(1000, rpm))
                except ValueError:
                    print("参数必须是整数")
                    continue
                # 使用 raw 模式发送（测试命令不在 v3.0 中，仅用于本地调试）
                c = CMD_TEST_STEP57 if cmd == 's57' else CMD_TEST_STEP86
                send(ser, c, struct.pack('<iH', steps, rpm))

            elif cmd == 'raw':
                if len(parts) < 2:
                    print("用法: raw <hex>  例: raw AA 55 07 00 XX XX 0D 0A")
                    continue
                try:
                    raw = bytes(int(x, 16) for x in parts[1:])
                    ser.write(raw)
                    print(f"[{_ts()}] → RAW  [{raw.hex(' ')}]")
                except ValueError:
                    print("无效十六进制数据")

            else:
                print(f"未知命令 '{cmd}'，输入 h 查看帮助")
    finally:
        rx.running = False
        ser.close()
        print("已断开连接")

if __name__ == '__main__':
    main()
