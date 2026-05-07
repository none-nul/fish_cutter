# STM32F103ZET6 多电机驱动项目 (FishCutter)

## 项目概述
基于 STM32F103ZET6（72MHz，HAL库，CubeMX生成初始化代码），实现多电机驱动和 USB CDC 通信控制。

## 硬件配置

### 步进电机（DM542驱动器，共阳5V接法）
| 信号       | 57步进(丝杆+刀具) | 86步进(传送带) |
|------------|-------------|---------------|
| PUL-（脉冲）| PA0 TIM2_CH1 | PA6 TIM3_CH1 |
| DIR-（方向）| PA1 GPIO     | PA7 GPIO     |
| ENA-（使能）| PA2 GPIO     | PB0 GPIO     |

- 细分设置：16细分（3200步/圈）
- 57电机额定电流：2.84A
- 86电机额定电流：4.20A
- 接法：5V接PUL+/DIR+/ENA+，GPIO低电平有效

### 直流电机（H桥驱动器）
| 信号  | 直流电机1(道具转速) | 直流电机2 |
|-------|----------|----------|
| PWM   | PB6 TIM4_CH1 | PB7 TIM4_CH2 |
| INA   | PB8 GPIO | PB10 GPIO |
| INB   | PB9 GPIO | PB11 GPIO |

- PWM频率：10kHz

## USB CDC 通信协议

### 封包格式
```
[0xAA 0x55][CMD][LEN][DATA][CRC_L CRC_H][0x0D 0x0A]
```

### 命令定义

**PC → STM32：**
- `0x01` MOVE_AND_CUT - 切鱼：传送带前进+丝杆走行程（DATA: int32 86步数 + int32 57步数，57方向自动交替）
- `0x02` MANUAL_CUT - 仅切割（无DATA）
- `0x03` EMERGENCY - 急停（无DATA）
- `0x04` PING - 心跳（无DATA）
- `0x05` TEST_STEP57 - 测试57步进（DATA: int32 steps + uint16 rpm）
- `0x06` TEST_STEP86 - 测试86步进（DATA: int32 steps + uint16 rpm）
- `0x07` TEST_DC1 - 测试直流电机1（DATA: int8 speed）
- `0x08` TEST_DC2 - 测试直流电机2（DATA: int8 speed）
- `0x09` SET_TOOL_SPEED - 设置道具转速/DC1（DATA: int8 speed，正反转，0停止）

**STM32 → PC：**
- `0x81` ACK_DONE - 完成应答
- `0x83` ERR - 错误应答（DATA: 错误码）
- `0x84` ACK_PING - 心跳应答

### 错误码
- `0x01` - 电机忙
- `0x02` - 86电机超时
- `0x03` - 57电机超时
- `0x04` - CRC校验失败
- `0x05` - 未知命令

## 代码结构

```
Core/
├── Inc/
│   ├── stepper.h       # 步进电机驱动头文件
│   ├── dc_motor.h      # 直流电机驱动头文件
│   └── protocol.h      # USB CDC协议头文件
└── Src/
    ├── stepper.c       # 步进电机驱动实现
    ├── dc_motor.c      # 直流电机驱动实现
    ├── protocol.c      # USB CDC协议实现
    ├── main.c          # 主程序
    └── stm32f1xx_it.c  # 中断处理
```

## 编译和烧录

使用 CMake 构建：
```bash
cd build
cmake ..
make
```

或使用 STM32CubeIDE 直接打开项目。

## 使用说明

1. 连接 USB 线到 PC
2. PC 端会识别为虚拟串口设备
3. 通过协议发送命令控制电机
4. 急停命令（0x03）会立即停止所有电机

## 注意事项

- 正反转切换前会自动制动 100ms
- 切鱼流程：86传送带前进 → 稳定200ms → 57丝杆走行程(方向交替)，道具(DC1)持续运行
- 57丝杆方向每次切鱼操作自动反转（正向→反向→正向...）
- 道具转速通过 `0x09` 独立控制，切鱼过程中不自动停止
- 电机忙时会拒绝新指令并返回错误码
- 急停命令不回复任何包，直接停止所有电机
