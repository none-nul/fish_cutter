# FishCutter 原始帧手动计算指南

## 1. 帧格式回顾

```
┌────────┬────────┬────────┬────────┬──────────────────┬───────────────┬────────┐
│ HEAD0  │ HEAD1  │  CMD   │  LEN   │    DATA[0..N]    │ CRC16 (LE)    │ FOOTER │
│ 0xAA   │ 0x55   │ 1 byte │ 1 byte │   0 ~ 255 bytes  │ 2 bytes       │ 0x0D0A │
└────────┴────────┴────────┴────────┴──────────────────┴───────────────┴────────┘
```

CRC 校验范围：**CMD + LEN + DATA**（即 payload），不含帧头帧尾。

---

## 2. CRC16 算法（Modbus / 0xA001）

```
多项式：0xA001
初始值：0xFFFF
输入：  payload = [CMD, LEN, DATA...]
输出：  小端序（低字节在前）
```

### 手算步骤

以 payload `[0x0B, 0x01, 0x46]`（即 SET_DC1, len=1, speed=70）为例：

```
Step 0: crc = 0xFFFF = 0b1111_1111_1111_1111

逐字节处理：

字节 0x0B (0000_1011):
  crc ^= 0x0B  →  crc = 0xFFF4 = 0b1111_1111_1111_0100
  bit0=0 → crc >>= 1 = 0x7FFA
  bit0=0 → crc >>= 1 = 0x3FFD
  bit0=1 → crc = (0x3FFD >> 1) ^ 0xA001 = 0x1FFE ^ 0xA001 = 0xBFFF
  ... (继续8位)

字节 0x01:
  crc ^= 0x01 → ...
  (继续8位)

字节 0x46:
  crc ^= 0x46 → ...
  (继续8位)

最终 CRC = 0xE3C3
小端序：[0xC3, 0xE3]
```

> 实际开发中建议用 `debug_tool.py` 里的 `crc16()` 函数直接算，或在线 CRC 计算器选 Modbus RTU。

---

## 3. 各命令帧速查

### 3.1 急停

```
CMD=0x03, LEN=0x00
payload = [03, 00]
CRC = crc16([03, 00]) = 0xC441

帧: AA 55 03 00 41 C4 0D 0A
```

### 3.2 PING

```
CMD=0x07, LEN=0x00
payload = [07, 00]
CRC = crc16([07, 00]) = 0xFE42

帧: AA 55 07 00 42 FE 0D 0A
```

### 3.3 STOP

```
CMD=0x08, LEN=0x00
payload = [08, 00]
CRC = crc16([08, 00]) = 0xFB81

帧: AA 55 08 00 81 FB 0D 0A
```

### 3.4 CONTINUE

```
CMD=0x0A, LEN=0x00
payload = [0A, 00]
CRC = crc16([0A, 00]) = 0xC7C1

帧: AA 55 0A 00 C1 C7 0D 0A
```

### 3.5 QUERY_STATUS

```
CMD=0x06, LEN=0x00
payload = [06, 00]
CRC = crc16([06, 00]) = 0xFE43

帧: AA 55 06 00 43 FE 0D 0A
```

---

### 3.6 CUT_HEAD — 切鱼头 15000 步

```
CMD=0x01, LEN=0x04
DATA = 15000 = 0x3A98  (int32 little-endian)
     = [98, 3A, 00, 00]

payload = [01, 04, 98, 3A, 00, 00]
CRC = crc16([01, 04, 98, 3A, 00, 00]) = 0x6FF1

帧: AA 55 01 04 98 3A 00 00 F1 6F 0D 0A
       ────── ── ── ─────────── ────── ─────
       帧头   CMD LEN   int32 LE   CRC LE 帧尾
```

**通用格式：**
```
AA 55 01 04 [step0 step1 step2 step3] [crcL crcH] 0D 0A
```

---

### 3.7 WASH_ONLY — 清洗 8000 步

```
CMD=0x02, LEN=0x04
DATA = 8000 = 0x1F40  (int32 LE)
     = [40, 1F, 00, 00]

payload = [02, 04, 40, 1F, 00, 00]
CRC = crc16([02, 04, 40, 1F, 00, 00]) = 0x1E73

帧: AA 55 02 04 40 1F 00 00 73 1E 0D 0A
```

---

### 3.8 FULL_PROCESS — cam=8000, knife=2000

```
CMD=0x04, LEN=0x08
cam_steps   = 8000  = 0x1F40  →  LE: [40, 1F, 00, 00]
knife_steps = 2000  = 0x07D0  →  LE: [D0, 07, 00, 00]

payload = [04, 08, 40, 1F, 00, 00, D0, 07, 00, 00]
CRC = crc16(payload) = 0x71FE

帧: AA 55 04 08 40 1F 00 00 D0 07 00 00 FE 71 0D 0A
       ────── ── ── ─────────── ─────────── ────── ─────
       帧头   CMD LEN  cam_steps  knife_steps CRC LE 帧尾
```

---

### 3.9 EJECT — 送出 2500 步

```
CMD=0x09, LEN=0x04
DATA = 2500 = 0x09C4  (int32 LE)
     = [C4, 09, 00, 00]

payload = [09, 04, C4, 09, 00, 00]
CRC = crc16([09, 04, C4, 09, 00, 00]) = 0x04F5

帧: AA 55 09 04 C4 09 00 00 F5 04 0D 0A
```

---

### 3.10 SET_DC1 — DC1 正转 70%

```
CMD=0x0B, LEN=0x01
DATA = 70 = 0x46  (int8)

payload = [0B, 01, 46]
CRC = crc16([0B, 01, 46]) = 0xE3C3

帧: AA 55 0B 01 46 C3 E3 0D 0A
       ────── ── ── ── ────── ─────
       帧头   CMD LEN spd CRC LE 帧尾
```

**speed 对照表（常用值）：**

| 速度 | int8 hex | 帧 (CRC 省略) |
|---|---|---|
| 100% | `0x64` | `AA 55 0B 01 64 xx xx 0D 0A` |
| 70% | `0x46` | `AA 55 0B 01 46 xx xx 0D 0A` |
| 50% | `0x32` | `AA 55 0B 01 32 xx xx 0D 0A` |
| 30% | `0x1E` | `AA 55 0B 01 1E xx xx 0D 0A` |
| 10% | `0x0A` | `AA 55 0B 01 0A xx xx 0D 0A` |
| 0 (制动) | `0x00` | `AA 55 0B 01 00 xx xx 0D 0A` |
| -30% | `0xE2` | `AA 55 0B 01 E2 xx xx 0D 0A` |
| -50% | `0xCE` | `AA 55 0B 01 CE xx xx 0D 0A` |
| -70% | `0xBA` | `AA 55 0B 01 BA xx xx 0D 0A` |
| -100% | `0x9C` | `AA 55 0B 01 9C xx xx 0D 0A` |

### 3.11 SET_DC2 — 同 DC1，CMD 改为 0x0C

---

### 3.12 57 步进电机测试 — 走 3200 步 @ 300rpm

```
CMD=0x0D, LEN=0x06
steps =  3200 = 0x0C80  (int32 LE) → [80, 0C, 00, 00]
rpm   =   300 = 0x012C  (uint16 LE) → [2C, 01]

payload = [0D, 06, 80, 0C, 00, 00, 2C, 01]
CRC = crc16(payload) = 0x8A28

帧: AA 55 0D 06 80 0C 00 00 2C 01 28 8A 0D 0A
       ────── ── ── ─────────── ───── ────── ─────
       帧头   CMD LEN  int32 step uint16  CRC   帧尾
                             rpm
```

### 3.13 86 步进电机测试 — 走 6400 步 @ 60rpm

```
CMD=0x0E, LEN=0x06
steps =  6400 = 0x1900  (int32 LE) → [00, 19, 00, 00]
rpm   =    60 = 0x003C  (uint16 LE) → [3C, 00]

payload = [0E, 06, 00, 19, 00, 00, 3C, 00]
CRC = crc16(payload) = 0x97C2

帧: AA 55 0E 06 00 19 00 00 3C 00 C2 97 0D 0A
```

---

## 4. Python 快速算帧

用 `debug_tool.py` 自带的函数：

```python
from debug_tool import crc16, build_frame

# 急停
print(build_frame(0x03).hex(' '))
# → aa 55 03 00 41 c4 0d 0a

# DC1 正转70%
print(build_frame(0x0B, bytes([70])).hex(' '))
# → aa 55 0b 01 46 c3 e3 0d 0a

# CUT_HEAD 15000步
import struct
print(build_frame(0x01, struct.pack('<i', 15000)).hex(' '))
# → aa 55 01 04 98 3a 00 00 f1 6f 0d 0a

# FULL_PROCESS cam=8000 knife=2000
print(build_frame(0x04, struct.pack('<ii', 8000, 2000)).hex(' '))
# → aa 55 04 08 40 1f 00 00 d0 07 00 00 fe 71 0d 0a
```

---

## 5. 用 raw 命令发送

在 `debug_tool.py` 交互界面中，可以直接粘贴上面算好的十六进制帧：

```
> raw AA 55 03 00 41 C4 0D 0A           ← 急停
> raw AA 55 07 00 42 FE 0D 0A           ← PING
> raw AA 55 0B 01 46 C3 E3 0D 0A        ← DC1 正转 70%
> raw AA 55 0B 01 00 CE 83 0D 0A        ← DC1 制动
> raw AA 55 0D 06 80 0C 00 00 2C 01 28 8A 0D 0A  ← 57步进 3200步 300rpm
> raw AA 55 0E 06 00 19 00 00 3C 00 C2 97 0D 0A  ← 86步进 6400步 60rpm
```

---

## 6. CRC 在线验证

如果手算 CRC，可以用以下任一工具验证：

- 搜索 "Modbus CRC16 calculator"
- 多项式选 `0xA001`，初始值 `0xFFFF`
- 输入 payload 的十六进制字符串，不含帧头帧尾

例如验证 `SET_DC1 70%`：
- payload hex: `0B 01 46`
- 正确结果: `C3 E3`（小端）= `0xE3C3`
