# FishCutter 🐟

基於 YOLOv8-seg 的自動化魚頭檢測與切割系統，樹莓派 5 + STM32 部署方案。

## 架構

```
┌─────────────────┐  USB  ┌──────────────┐  USB CDC  ┌──────────┐
│   USB 攝像頭    │──────>│   樹莓派 5    │──────────>│  STM32   │
└─────────────────┘       │              │           │          │
                          │ YOLOv8n-seg  │           │ 86步進   │
                          │ NCNN 推論    │           │ 57步進   │
                          │ FastAPI+WS   │           └──────────┘
                          └──────┬───────┘
                                 │ HTTP/WS
                          ┌──────▼───────┐
                          │  Web 監控    │
                          │ 單機/多機     │
                          └──────────────┘
```

## 目錄結構

```
fish_cutter/
├── config.yaml              # 配置文件
├── calibration.py           # 可視化標定腳本
├── main.py                  # 主程序入口
├── modules/
│   ├── detector.py          # NCNN 推論 + 下刀點計算
│   ├── controller.py        # USB CDC 通訊 + CRC16-A001
│   ├── camera.py            # USB 攝像頭捕獲
│   └── state.py             # 狀態機
├── web/
│   └── static/
│       ├── index.html
│       ├── style.css
│       └── app.js
└── best_ncnn_model/         # NCNN 模型文件
```

## 部署步驟

### 1. 安裝依賴

```bash
sudo apt update
sudo apt install -y libgl1 libglib2.0-0 python3-pip
pip install -r requirements.txt
```

### 2. 放置模型

將訓練好的 NCNN 模型文件夾 `best_ncnn_model/` 放在專案根目錄下。

### 3. 編輯配置

```bash
vim config.yaml
```

**必須修改的配置**:
- `machine.name`: 本機顯示名稱（多機模式下區分機器）
- `machine.id`: 唯一 ID
- `camera.device_id`: USB 攝像頭設備號
- `serial.port`: STM32 虛擬串口路徑（通常是 `/dev/ttyACM0`）
- `motor.mm_per_step`: 86 步進電機每步對應的 mm 數（需實測）

### 4. 執行標定

將機器放好，把一把尺放在傳送帶上：

```bash
python3 calibration.py
```

- 在畫面中點擊尺子兩端的兩個點
- 按 Enter 確認
- 輸入兩點的實際長度（mm）
- 再輸入畫面右邊緣到刀口的距離（mm）
- 自動寫入 `config.yaml`

### 5. 啟動服務

```bash
python3 main.py
```

瀏覽器訪問 `http://<樹莓派IP>:8000`

## USB CDC 協議（給 STM32 實現用）

### 封包格式

```
[0xAA][0x55][CMD][LEN][DATA...][CRC16_L][CRC16_H][0x0D][0x0A]
 幀頭       命令  長度   數據     校驗(小端)       幀尾
```

- **CRC16 多項式**: `0xA001`（Modbus 標準，初值 0xFFFF）
- **CRC 範圍**: 從 `CMD` 到 `DATA` 末尾

### 命令定義

| CMD  | 名稱          | 方向  | DATA 格式            | 說明                          |
|------|---------------|-------|----------------------|-------------------------------|
| 0x01 | CUT_HEAD      | PC→MCU| `int32` 步數 (4B 小端) | 傳送帶移動指定步數並切魚（57行程78600步，86不復位）|
| 0x02 | MANUAL_CUT    | PC→MCU| 空                   | 直接切（不移動）              |
| 0x03 | EMERGENCY     | PC→MCU| 空                   | 急停                          |
| 0x04 | PING          | PC→MCU| 空                   | 心跳                          |
| 0x81 | ACK_DONE      | MCU→PC| 空                   | 流程完成                      |
| 0x83 | ERR           | MCU→PC| `uint8` 錯誤碼        | 錯誤                          |
| 0x84 | ACK_PING      | MCU→PC| 空                   | 心跳回覆                      |

### STM32 端範例流程

```
1. 收到 0x01 (MOVE_AND_CUT, steps=12345)
2. 驅動 86 電機前進 12345 步
3. 等待穩定後驅動 57 電機執行切割
4. 完成後回覆 0x81 (ACK_DONE)
```

## Web 介面

### 單機模式
- 直接訪問該機器 IP:8000 查看
- 實時畫面 + 偵測疊加
- 狀態 / 處理量 / 24 小時統計
- 控制按鈕：開始 / 暫停 / 急停 / 偏移量調整 / 重置計數

### 多機模式
- 任意一台機器的網頁都可切換到多機模式
- 手動添加其他機器地址（`http://192.168.x.x:8000`）
- 地址存在瀏覽器 localStorage，下次自動加載
- 摘要：總機器數、在線/離線、總處理量
- 網格卡片展示每台機器的實時畫面和狀態
- 可遠程控制任何一台機器

## 系統服務（開機自啟）

創建 `/etc/systemd/system/fishcutter.service`:

```ini
[Unit]
Description=FishCutter Service
After=network.target

[Service]
Type=simple
User=none
WorkingDirectory=/home/none/fish_cutter
ExecStart=/usr/bin/python3 /home/none/fish_cutter/main.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

啟用:
```bash
sudo systemctl enable fishcutter
sudo systemctl start fishcutter
```

## TODO

- [ ] 標定 `mm_per_step`（等機械裝配完成）
- [ ] 標定 `mm_per_pixel` 和 `camera_to_knife_mm`
- [ ] STM32 固件實現 CDC 協議
- [ ] 實測調整 `conf_threshold`
