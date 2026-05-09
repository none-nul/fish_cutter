# FishCutter 串口通讯协议 v3.0

## 1. 物理层

| 项目 | 规格 |
|---|---|
| 接口 | USB CDC (Virtual COM Port) |
| 波特率 | 115200 bps |
| 数据位 | 8 |
| 停止位 | 1 |
| 校验位 | 无 |
| 流控 | 无 |
| 默认端口 | `/dev/ttyUSB0` 或 `/dev/ttyACM0`（Linux） |

---

## 2. 数据帧格式

```
┌────────┬────────┬────────┬────────┬──────────────────┬───────────────┬────────┐
│ HEAD0  │ HEAD1  │  CMD   │  LEN   │    DATA[0..N]    │ CRC16 (LE)    │ FOOTER │
│ 0xAA   │ 0x55   │ 1 byte │ 1 byte │   0 ~ 255 bytes  │ 2 bytes       │ 0x0D0A │
└────────┴────────┴────────┴────────┴──────────────────┴───────────────┴────────┘
```

| 字段 | 偏移 | 长度 | 说明 |
|---|---|---|---|
| HEAD0 | 0 | 1 | 固定 0xAA |
| HEAD1 | 1 | 1 | 固定 0x55 |
| CMD | 2 | 1 | 命令码 |
| LEN | 3 | 1 | DATA 段字节数 (0 ~ 255) |
| DATA | 4 | LEN | 数据载荷 |
| CRC16 | 4+LEN | 2 | CRC16 校验值，**小端序** |
| FOOTER | 6+LEN | 2 | 固定 0x0D 0x0A |

**最小帧长度**：8 字节（无 DATA 段）

### 2.1 CRC16 算法

- 多项式：**0xA001**（与 Modbus RTU 相同）
- 初始值：0xFFFF
- 校验范围：CMD + LEN + DATA（即 payload）
- 输出：小端序

```c
uint16_t crc16_a001(const uint8_t *data, size_t len) {
    uint16_t crc = 0xFFFF;
    for (size_t i = 0; i < len; i++) {
        crc ^= data[i];
        for (int j = 0; j < 8; j++) {
            if (crc & 0x0001)
                crc = (crc >> 1) ^ 0xA001;
            else
                crc >>= 1;
        }
    }
    return crc;
}
```

---

## 3. 命令码总表

### 3.1 上位机 → STM32（CMD < 0x80）

| CMD | 名称 | DATA | 需要应答 | 超时 |
|---|---|---|---|---|
| **0x01** | CUT_HEAD | 4 bytes (int32 LE) | 是 → ACK_DONE | 30s |
| **0x02** | WASH_ONLY | 4 bytes (int32 LE) | 否（由 STOP 中止） | — |
| **0x03** | EMERGENCY | 无 | 否 | — |
| **0x04** | FULL_PROCESS | 8 bytes (2 × int32 LE) | 否（由 STOP 中止） | — |
| **0x06** | QUERY_STATUS | 无 | 是 → STATUS_REPORT | 500ms |
| **0x07** | PING | 无 | 是 → ACK_PING | 1s |
| **0x08** | STOP | 无 | 是 → ACK_DONE | 5s |
| **0x09** | EJECT | 4 bytes (int32 LE) | 是 → ACK_DONE | 10s |
| **0x0A** | CONTINUE | 无 | 是 → ACK_DONE | 30s |
| **0x0B** | SET_DC1 | 1 byte (speed 0~100) | 是 → ACK_DONE | 1s |
| **0x0C** | SET_DC2 | 1 byte (speed 0~100) | 是 → ACK_DONE | 1s |

### 3.2 STM32 → 上位机（CMD >= 0x80）

| CMD | 名称 | 说明 |
|---|---|---|
| **0x81** | ACK_DONE | 操作完成 |
| **0x83** | ERR | 错误 |
| **0x84** | ACK_PING | PING 应答 |
| **0x86** | STATUS_REPORT | 状态上报 |

---

## 4. 三种加工流程

系统有三种流水线模式，分别使用不同的指令：

| 模式 | 指令 | 86 传送电机 | 57 切刀电机 | 清洗 |
|---|---|---|---|---|
| **只切魚頭** | 0x01 | 直達刀口 → 停住（不復位） | 下刀切割（78600步） | 不做 |
| **只清洗** | 0x02 → 0x08 → 0x09 | 走到攝像頭停住 → 送出 | **不動作** | 做 |
| **全流程** | 0x04 → 0x08 → 0x0A | 先到攝像頭 → 再到刀口 | 下刀切割 | 做 |

---

## 5. 各命令详解

### 5.1 CUT_HEAD（0x01）— 只切魚頭

傳送帶直達刀口，57 電機下刀切割。切割完成後 86 傳送帶不復位，保持向前。
57 步進電機一個完整切割行程 = **78600 步**（下刀 + 抬刀）。

**上位机 → STM32：**

```
CMD  = 0x01
LEN  = 0x04
DATA = [step0 step1 step2 step3]    // int32 LE, 86 電機步數（檢測點 → 刀口）
```

**STM32 动作：**
```
1. 86 傳送電機移動 steps 步到刀口位置
2. 57 切刀電機執行切割動作（78600 步，一個行程）
3. 57 電機復位
4. 回傳 ACK_DONE (0x81)
```

> **注意：** 切割完成後 86 傳送電機不復位（不反轉），直接停在刀口位置，等待下一條魚。

**应答：** ACK_DONE (0x81) 或 ERR (0x83)
**超时：** 30 秒

---

### 5.2 WASH_ONLY（0x02）— 只清洗（不做切割）

86 電機開始移動，上位機通過底部攝像頭判斷魚到位後發 STOP，清洗完成後發 EJECT 送出。**57 切刀電機全程不動作。**

**上位机 → STM32：**

```
CMD  = 0x02
LEN  = 0x04
DATA = [step0 step1 step2 step3]    // int32 LE, 86 電機步數（檢測點 → 攝像頭位置）
```

**STM32 动作：**
```
1. 收到指令後啟動 86 傳送電機開始移動
2. 移動過程中持續監聽上位機指令
3. 收到 STOP (0x08) → 立即停止 86 電機 → 回傳 ACK_DONE
4. 等待上位機發送 EJECT (0x09)
5. 收到 EJECT → 86 電機移動指定步數送出魚 → 回傳 ACK_DONE
```

> **注意：** WASH_ONLY 發送後不回應 ACK。上位機通過 STOP 中止移動，STM32 在收到 STOP 時才回傳 ACK_DONE。

**对应的上位机流程（参考）：**
```
上位機發送 0x02 [steps]

上位機監控底部攝像頭...

上位機檢測到魚 → 發送 STOP (0x08)
上位機等待 ACK_DONE（STM32 確認停止）

上位機執行清洗檢測...
上位機發送 EJECT (0x09) [eject_steps]
上位機等待 ACK_DONE（STM32 確認送出完成）
```

---

### 5.3 EMERGENCY（0x03）— 急停

立即停止所有電機。不等待應答。

```
CMD  = 0x03
LEN  = 0x00
```

**STM32 动作：**
```
1. 立即停止 86 和 57 所有電機
2. 關閉電機使能
3. 進入急停鎖定狀態
4. 在鎖定狀態下拒絕 CUT_HEAD / FULL_PROCESS（回復 ERR）
```

---

### 5.4 FULL_PROCESS（0x04）— 全流程（清洗 + 切割）

一次發送兩段距離。STM32 先走第一段到攝像頭，上位機確認清洗完成後發 CONTINUE 觸發第二段走到刀口並下刀。

**上位机 → STM32：**

```
CMD  = 0x04
LEN  = 0x08
DATA = [cam0 cam1 cam2 cam3 knife0 knife1 knife2 knife3]
       ├── cam_steps (int32 LE) ──┤├── knife_steps (int32 LE) ──┤
       ↑ 檢測點 → 攝像頭位置         ↑ 攝像頭位置 → 刀口
```

**STM32 动作：**
```
1. 收到指令後啟動 86 電機開始移動第一段（cam_steps）
2. 移動過程中持續監聽上位機指令
3. 收到 STOP (0x08) → 立即停止 86 電機 → 回傳 ACK_DONE
4. 等待上位機發送 CONTINUE (0x0A)
5. 收到 CONTINUE → 86 電機移動第二段（knife_steps）到刀口
6. 57 切刀電機執行切割動作
7. 57 電機復位，86 電機復位
8. 回傳 ACK_DONE (0x81)
```

> **注意：** FULL_PROCESS 發送後不回應 ACK。上位機通過 STOP 中止第一段，清洗完畢後發 CONTINUE 觸發第二段。STM32 在 CONTINUE 完成後才回傳最終 ACK_DONE。

**上位机流程（参考）：**
```
上位機發送 0x04 [cam_steps, knife_steps]

上位機監控底部攝像頭...

上位機檢測到魚 → 發送 STOP (0x08)
上位機等待 ACK_DONE（STM32 確認停在攝像頭位置）

上位機執行清洗檢測（可能重洗）...

上位機發送 CONTINUE (0x0A)
上位機等待 ACK_DONE（STM32 切割完成）
```

**距離計算：**
```
steps_to_knife    = 側面攝像頭檢測計算的總步數（檢測點 → 刀口）
cam_to_knife      = 底部攝像頭到刀口的固定步數（由硬體安裝位置決定，寫在 config）
cam_steps         = steps_to_knife - cam_to_knife  （檢測點 → 攝像頭）
knife_steps       = cam_to_knife                    （攝像頭 → 刀口）
```

---

### 5.5 PING（0x07）— 心跳

```
CMD  = 0x07
LEN  = 0x00
```

**应答：** ACK_PING (0x84)
**超时：** 1 秒

---

### 5.6 STOP（0x08）— 停止傳送帶

在上位機通過底部攝像頭偵測到魚到達目標位置時發送。

```
CMD  = 0x08
LEN  = 0x00
```

**STM32 动作：**
```
1. 立即停止 86 傳送電機
2. 回傳 ACK_DONE (0x81)
```

**超时：** 5 秒

---

### 5.7 EJECT（0x09）— 送出魚（不做切割）

用於只清洗模式。86 電機走指定步數送出魚，57 電機不動作。

```
CMD  = 0x09
LEN  = 0x04
DATA = [step0 step1 step2 step3]    // int32 LE
```

**STM32 动作：**
```
1. 86 電機移動 steps 步（送出魚）
2. 57 電機不動作
3. 回傳 ACK_DONE (0x81)
```

**超时：** 10 秒

---

### 5.8 CONTINUE（0x0A）— 繼續到刀口並切割

用於全流程模式，在清洗完成後觸發 STM32 執行第二段（從攝像頭位置到刀口 + 下刀）。

```
CMD  = 0x0A
LEN  = 0x00
```

**STM32 动作：**
```
1. 86 電機移動 knife_steps 步（FULL_PROCESS 幀中的第二段距離）
2. 57 切刀電機執行切割動作
3. 57 電機復位，86 電機復位
4. 回傳 ACK_DONE (0x81)
```

**超时：** 30 秒

---

### 5.11 SET_DC1（0x0B）/ SET_DC2（0x0C）— 直流電機調速

分別控制兩路直流電機的 PWM 佔空比（0~100%）。回應 ACK_DONE。

```
CMD  = 0x0B (DC1) 或 0x0C (DC2)
LEN  = 0x01
DATA = [speed_pct]    // 0x00 ~ 0x64 (0~100%)
```

**STM32 动作：**
```
1. 設定對應 DC 電機的 PWM 佔空比
2. 回傳 ACK_DONE (0x81)
```

**示例：DC1 設為 70%**
```
AA 55 0B 01 46 80 60 0D 0A
```

**示例：DC1 設為 60%**
```
AA 55 0B 01 3C 01 83 0D 0A
```

---

### 5.9 QUERY_STATUS（0x06）— 查詢狀態

```
CMD  = 0x06
LEN  = 0x00
```

**应答：** STATUS_REPORT (0x86)，DATA 格式见 §6

---

### 5.10 STATUS_REPORT（0x86）— STM32 狀態上報

```
CMD  = 0x86
LEN  = 0x04
DATA = [mode, proc_type, motor_state, reserved]
```

| byte | 含义 | 取值 |
|---|---|---|
| 0 | 流程模式 | 0x00=head_only, 0x01=head_and_wash, 0x02=full |
| 1 | 處理類型 | 0x01=切魚頭, 0x02=清理腹部, 0x03=去內臟, 0x04=切片 |
| 2 | 電機狀態 | 0x00=idle, 0x01=running, 0x02=error, 0x03=estop |
| 3 | 保留 | 0x00 |

---

## 7. 时序图

### 7.1 只切魚頭（head_only）

```
上位機                                    STM32
  │                                         │
  │── CUT_HEAD (0x01) [steps_to_knife] ──→ │
  │                                         │ 86 走到刀口
  │                                         │ 57 下刀切割 (78600步)
  │                                         │ 57 復位（86 不復位）
  │←── ACK_DONE (0x81) ───────────────── │
  │  (完成，傳送帶停在刀口，不反轉)            │
```

### 7.2 只清洗（head_and_wash）

```
上位機                                    STM32
  │                                         │
  │── WASH_ONLY (0x02) [steps_to_cam] ──→ │ 86 開始移動
  │                                         │
  │  ... 監控底部攝像頭 ...                   │
  │                                         │
  │  偵測到魚！                               │
  │── STOP (0x08) ──────────────────────→ │ 86 立即停止
  │←── ACK_DONE (0x81) ───────────────── │
  │                                         │
  │  ... 清洗檢測 ...                        │
  │                                         │
  │── EJECT (0x09) [eject_steps] ───────→ │ 86 送出魚
  │←── ACK_DONE (0x81) ───────────────── │
  │  (完成)                                  │
```

### 7.3 全流程（full）

```
上位機                                    STM32
  │                                         │
  │── FULL_PROCESS (0x04)                 │
  │     [cam_steps, knife_steps] ────────→ │ 86 開始走第一段
  │                                         │
  │  ... 監控底部攝像頭 ...                   │
  │                                         │
  │  偵測到魚！                               │
  │── STOP (0x08) ──────────────────────→ │ 86 立即停止
  │←── ACK_DONE (0x81) ───────────────── │
  │                                         │
  │  ... 清洗檢測（可能重洗）...              │
  │                                         │
  │── CONTINUE (0x0A) ──────────────────→ │ 86 走第二段到刀口
  │                                         │ 57 下刀切割
  │                                         │ 復位
  │←── ACK_DONE (0x81) ───────────────── │
  │  (完成)                                  │
```

---

## 8. 帧示例

### CUT_HEAD — 切魚頭 15000 步

```
steps = 15000 = 0x00003A98 (LE: 98 3A 00 00)
CRC  = 0x67FF (LE: FF 67)

完整帧: AA 55 01 04 98 3A 00 00 FF 67 0D 0A
```

### WASH_ONLY — 清洗 8000 步

```
steps = 8000 = 0x00001F40 (LE: 40 1F 00 00)
CRC  = 0x3FD4 (LE: D4 3F)

完整帧: AA 55 02 04 40 1F 00 00 D4 3F 0D 0A
```

### FULL_PROCESS — cam=8000, knife=2000

```
cam_steps   = 8000  → 40 1F 00 00
knife_steps = 2000  → D0 07 00 00
CRC         = 0xE235 (LE: 35 E2)

完整帧: AA 55 04 08 40 1F 00 00 D0 07 00 00 35 E2 0D 0A
```

### STOP

```
CRC = 0x7006 (LE: 06 70)

完整帧: AA 55 08 00 06 70 0D 0A
```

### EJECT — 送出 2500 步

```
steps = 2500 = 0x000009C4 (LE: C4 09 00 00)
CRC  = 0x701C (LE: 1C 70)

完整帧: AA 55 09 04 C4 09 00 00 1C 70 0D 0A
```

### CONTINUE

```
CRC = 0x1007 (LE: 07 10)

完整帧: AA 55 0A 00 07 10 0D 0A
```

### 急停

```
CRC = 0x4001 (LE: 01 40)

完整帧: AA 55 03 00 01 40 0D 0A
```

### ACK_DONE

```
CRC = 0xE061 (LE: 61 E0)

完整帧: AA 55 81 00 61 E0 0D 0A
```

### ACK_PING

```
CRC = 0xB062 (LE: 62 B0)

完整帧: AA 55 84 00 62 B0 0D 0A
```

### ERR

```
CRC = 0x8060 (LE: 60 80)

完整帧: AA 55 83 00 60 80 0D 0A
```

### PING

```
CRC = 0x8003 (LE: 03 80)

完整帧: AA 55 07 00 03 80 0D 0A
```

### SET_DC1 — DC1 設為 70%

```
speed = 70 = 0x46
CRC = 0x6080 (LE: 80 60)

完整帧: AA 55 0B 01 46 80 60 0D 0A
```

### SET_DC1 — DC1 設為 60%

```
speed = 60 = 0x3C
CRC = 0x8301 (LE: 01 83)

完整帧: AA 55 0B 01 3C 01 83 0D 0A
```

### SET_DC2 — DC2 設為 50%

```
speed = 50 = 0x32
CRC = 0x8631 (LE: 31 86)

完整帧: AA 55 0C 01 32 31 86 0D 0A
```

---

## 9. STM32 实现要点

### 接收端

- [ ] UART RX 中斷接收，寫入環形緩衝區
- [ ] 主循環搜索 0xAA 0x55 幀頭
- [ ] CRC16 校驗（0xA001，初始 0xFFFF）
- [ ] 0x0D 0x0A 幀尾驗證

### 命令處理

- [ ] **0x01 CUT_HEAD**：解析 int32 步數 → 86 走到刀口 → 57 下刀切割（78600 步）→ 57 復位 → ACK_DONE（86 不復位，傳送帶停在刀口）
- [ ] **0x02 WASH_ONLY**：解析 int32 步數 → 86 開始移動 → 收到 STOP 立即停止 → ACK_DONE → 等 EJECT → 86 送出 → ACK_DONE
- [ ] **0x03 EMERGENCY**：立即停止所有電機，關閉使能，進入鎖定
- [ ] **0x04 FULL_PROCESS**：解析兩段 int32 步數 → 86 走第一段 → 收到 STOP 停止 → ACK_DONE → 等 CONTINUE → 86 走第二段 → 57 下刀 → 復位 → ACK_DONE
- [ ] **0x07 PING**：回復 ACK_PING
- [ ] **0x08 STOP**：立即停止 86 電機 → ACK_DONE
- [ ] **0x09 EJECT**：解析 int32 步數 → 86 走 steps → ACK_DONE（57 不動作）
- [ ] **0x0A CONTINUE**：86 走第二段 → 57 下刀 → 復位 → ACK_DONE
- [ ] **0x0B SET_DC1**：解析 speed_pct → 設定 DC1 PWM → ACK_DONE
- [ ] **0x0C SET_DC2**：解析 speed_pct → 設定 DC2 PWM → ACK_DONE

### 電機控制

- [ ] 86 步進電機：傳送帶（脈衝+方向），負責移動魚
- [ ] 57 步進電機：切刀（脈衝+方向），負責下刀/抬刀
- [ ] 限位開關（防止超程）
- [ ] 加減速曲線

### 安全

- [ ] 物理急停按鈕 + 上位機指令雙路冗餘
- [ ] 上電時 57 電機必須在抬刀位置（上限位）
- [ ] 86 電機復位時歸零限位
- [ ] 通信超時保護（5 秒無指令自動停轉）
- [ ] 急停鎖定狀態下拒絕 CUT_HEAD / FULL_PROCESS（回復 ERR）
