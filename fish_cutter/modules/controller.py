"""
USB CDC 串口通讯模块 v3
封包格式: [0xAA][0x55][CMD][LEN][DATA...][CRC16_L][CRC16_H][0x0D][0x0A]
CRC16 使用 A001 多项式（与 Modbus 相同）

指令集 v3:
  上位机 → STM32:
    0x01 CUT_HEAD     - 只切鱼头  DATA: steps(int32 LE)  57行程=78600步，86不复位
    0x02 WASH_ONLY    - 只清洗    DATA: steps(int32 LE)
    0x03 EMERGENCY    - 急停      DATA: 无
    0x04 FULL_PROCESS - 全流程    DATA: cam_steps(int32) + knife_steps(int32)
    0x07 PING         - 心跳      DATA: 无
    0x08 STOP         - 传送带停  DATA: 无
    0x09 EJECT        - 送出鱼    DATA: steps(int32 LE)
    0x0A CONTINUE     - 继续切割  DATA: 无

  STM32 → 上位机:
    0x81 ACK_DONE     - 操作完成
    0x83 ERR          - 错误
    0x84 ACK_PING     - PING 应答
    0x86 STATUS_REPORT - 状态上报
"""

import serial
import struct
import threading
import time
from enum import IntEnum
from typing import Optional, Callable
import logging

log = logging.getLogger(__name__)


class CMD(IntEnum):
    # 上位机 → STM32
    CUT_HEAD     = 0x01
    WASH_ONLY    = 0x02
    EMERGENCY    = 0x03
    FULL_PROCESS = 0x04
    QUERY_STATUS = 0x06
    PING         = 0x07
    STOP         = 0x08
    EJECT        = 0x09
    CONTINUE     = 0x0A
    DC1_SPEED    = 0x0B  # DC1 调速
    DC2_SPEED    = 0x0C  # DC2 调速

    # STM32 → 上位机
    ACK_DONE     = 0x81
    ERR          = 0x83
    ACK_PING     = 0x84
    STATUS_REPORT = 0x86


def crc16_a001(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc & 0xFFFF


def build_frame(cmd: int, data: bytes = b"") -> bytes:
    if len(data) > 255:
        raise ValueError("data too long")
    payload = bytes([cmd, len(data)]) + data
    crc = crc16_a001(payload)
    return b"\xAA\x55" + payload + struct.pack("<H", crc) + b"\x0D\x0A"


def parse_frame(buffer: bytearray):
    while len(buffer) >= 2:
        if buffer[0] == 0xAA and buffer[1] == 0x55:
            break
        buffer.pop(0)
    if len(buffer) < 8:
        return None, None, buffer
    cmd = buffer[2]
    length = buffer[3]
    total_len = 2 + 2 + length + 2 + 2
    if len(buffer) < total_len:
        return None, None, buffer
    if buffer[total_len - 2] != 0x0D or buffer[total_len - 1] != 0x0A:
        buffer.pop(0)
        return None, None, buffer
    payload = bytes(buffer[2:4 + length])
    recv_crc = struct.unpack("<H", bytes(buffer[4 + length:4 + length + 2]))[0]
    calc_crc = crc16_a001(payload)
    if recv_crc != calc_crc:
        log.warning(f"CRC mismatch: got {recv_crc:04X}, expected {calc_crc:04X}")
        buffer.pop(0)
        return None, None, buffer
    data = bytes(buffer[4:4 + length])
    del buffer[:total_len]
    return cmd, data, buffer


class SerialController:
    """v3 串口控制器 — 支援三种加工模式的独立指令"""

    def __init__(self, port: str, baudrate: int = 115200, timeout: float = 5.0):
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.ser: Optional[serial.Serial] = None
        self._recv_buffer = bytearray()
        self._lock = threading.Lock()
        self._rx_thread: Optional[threading.Thread] = None
        self._running = False
        self._ack_event = threading.Event()
        self._last_response: Optional[tuple] = None
        self.on_event: Optional[Callable] = None
        self.on_status: Optional[Callable] = None

    # ── 连接 ────────────────────────────────────────

    def connect(self) -> bool:
        try:
            self.ser = serial.Serial(self.port, self.baudrate, timeout=0.1)
            self._running = True
            self._rx_thread = threading.Thread(target=self._rx_loop, daemon=True)
            self._rx_thread.start()
            log.info(f"Serial connected: {self.port} @ {self.baudrate}")
            return True
        except Exception as e:
            log.error(f"Failed to open serial: {e}")
            return False

    def disconnect(self):
        self._running = False
        if self.ser and self.ser.is_open:
            self.ser.close()

    def is_connected(self) -> bool:
        return self.ser is not None and self.ser.is_open

    # ── 接收 ────────────────────────────────────────

    def _rx_loop(self):
        while self._running:
            try:
                if self.ser and self.ser.in_waiting:
                    chunk = self.ser.read(self.ser.in_waiting)
                    self._recv_buffer.extend(chunk)
                    while True:
                        cmd, data, self._recv_buffer = parse_frame(self._recv_buffer)
                        if cmd is None:
                            break
                        self._handle_frame(cmd, data)
                else:
                    time.sleep(0.01)
            except Exception as e:
                log.error(f"RX error: {e}")
                time.sleep(0.1)

    def _handle_frame(self, cmd: int, data: bytes):
        log.debug(f"RX: cmd=0x{cmd:02X}, data={data.hex()}")
        self._last_response = (cmd, data)
        if cmd in (CMD.ACK_DONE, CMD.ACK_PING, CMD.ERR):
            self._ack_event.set()
        if cmd == CMD.STATUS_REPORT and self.on_status:
            try:
                self.on_status(cmd, data)
            except Exception as e:
                log.error(f"on_status error: {e}")
        if self.on_event:
            try:
                self.on_event(cmd, data)
            except Exception as e:
                log.error(f"on_event error: {e}")

    # ── 发送底层 ────────────────────────────────────

    def _send(self, cmd: int, data: bytes = b"") -> bool:
        if not self.is_connected():
            log.error("Serial not connected")
            return False
        frame = build_frame(cmd, data)
        with self._lock:
            try:
                self.ser.write(frame)
                log.debug(f"TX: cmd=0x{cmd:02X}, data={data.hex()}")
                return True
            except Exception as e:
                log.error(f"TX error: {e}")
                return False

    def send_and_wait(self, cmd: int, data: bytes = b"",
                      timeout: Optional[float] = None) -> tuple:
        """发送并等待 ACK_DONE / ERR / ACK_PING"""
        self._ack_event.clear()
        self._last_response = None
        if not self._send(cmd, data):
            return False, 0, b""
        wait_time = timeout if timeout is not None else self.timeout
        if self._ack_event.wait(wait_time):
            rcmd, rdata = self._last_response
            return (rcmd != CMD.ERR), rcmd, rdata
        else:
            log.warning(f"Timeout waiting for ACK (cmd=0x{cmd:02X})")
            return False, 0, b""

    # ── 业务指令 ────────────────────────────────────

    def cut_head(self, steps: int, timeout: float = 30.0) -> bool:
        """0x01 只切鱼头：传送带走到刀口 → 57 电机下刀 → ACK_DONE"""
        data = struct.pack("<i", steps)
        success, _, _ = self.send_and_wait(CMD.CUT_HEAD, data, timeout)
        return success

    def wash_only(self, steps: int) -> bool:
        """0x02 只清洗：发送距离后立即返回（不等待应答）。
        STM32 开始移动，上位机通过底部摄像头判断何时发 STOP。"""
        data = struct.pack("<i", steps)
        return self._send(CMD.WASH_ONLY, data)

    def full_process(self, cam_steps: int, knife_steps: int) -> bool:
        """0x04 全流程：发送两段距离后立即返回（不等待应答）。
        STM32 先走第一段到摄像头位置，上位机通过底部摄像头确认后发 STOP，
        清洗完毕后发 CONTINUE 触发第二段走到刀口并下刀。"""
        data = struct.pack("<ii", cam_steps, knife_steps)
        return self._send(CMD.FULL_PROCESS, data)

    def stop(self) -> bool:
        """0x08 传送带立即停止（不应答）"""
        return self._send(CMD.STOP)

    def eject(self, steps: int, timeout: float = 10.0) -> bool:
        """0x09 送出鱼（传送带走 steps，57 电机不动作）→ ACK_DONE"""
        data = struct.pack("<i", steps)
        success, _, _ = self.send_and_wait(CMD.EJECT, data, timeout)
        return success

    def continue_cut(self, timeout: float = 30.0) -> bool:
        """0x0A 继续切割：STM32 收到后从摄像头位置走到刀口并下刀 → ACK_DONE"""
        success, _, _ = self.send_and_wait(CMD.CONTINUE, b"", timeout)
        return success

    def emergency_stop(self) -> bool:
        """0x03 急停（不应答）"""
        return self._send(CMD.EMERGENCY)

    def set_dc_speed(self, motor_id: int, speed_pct: int) -> bool:
        """DC 调速：0x0B=DC1, 0x0C=DC2, speed_pct=-100~100 (负=反转), 等待 ACK_DONE"""
        speed_pct = max(-100, min(100, speed_pct))
        # signed int8: 0~100 → forward, -100~-1 → reverse (0x9C~0xFF)
        byte_val = speed_pct & 0xFF
        cmd = CMD.DC1_SPEED if motor_id == 1 else CMD.DC2_SPEED
        data = bytes([byte_val])
        success, _, _ = self.send_and_wait(cmd, data, timeout=1.0)
        return success

    def ping(self, timeout: float = 1.0) -> bool:
        """0x07 心跳"""
        success, cmd, _ = self.send_and_wait(CMD.PING, b"", timeout)
        return success and cmd == CMD.ACK_PING

    def query_status(self) -> bool:
        """0x06 查询状态"""
        return self._send(CMD.QUERY_STATUS)

    def set_process(self, process_byte: int) -> bool:
        """已弃用，保留相容。新协议用 cut_head / wash_only / full_process"""
        return self._send(0x05, bytes([process_byte & 0xFF]))

    def wait_for_ack(self, timeout: float = 30.0) -> bool:
        """单独等待一次 ACK_DONE（用于全流程第二段切割完成）"""
        self._ack_event.clear()
        if self._ack_event.wait(timeout):
            rcmd, _ = self._last_response
            return rcmd != CMD.ERR
        log.warning("Timeout waiting for ACK")
        return False
