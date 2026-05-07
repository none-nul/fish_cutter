/**
 ******************************************************************************
 * @file    protocol.c
 * @brief   FishCutter 串口通讯协议 v3.0 实现
 ******************************************************************************
 */

#include "protocol.h"
#include "usart.h"
#include <string.h>

/* ── 全局变量 ── */
volatile bool frame_ready = false;
ParsedFrame_t parsed_frame;
volatile SystemState_t system_state = STATE_IDLE;
volatile uint32_t last_cmd_time = 0;

/* ── 接收状态机变量 ── */
static RxState_t rx_state = RX_WAIT_AA;
static uint8_t rx_cmd = 0;
static uint8_t rx_len = 0;
static uint8_t rx_data[255];
static uint8_t rx_data_idx = 0;
static uint16_t rx_crc = 0;
static uint32_t last_rx_time = 0;

/* ── 业务处理函数声明（定义在 main.c） ── */
extern void Handle_CutHead(int32_t steps);
extern void Handle_WashOnly(int32_t steps_to_cam);
extern void Handle_FullProcess(int32_t cam_steps, int32_t knife_steps);
extern void Handle_Stop(void);
extern void Handle_Eject(int32_t steps);
extern void Handle_Continue(void);
extern void Handle_QueryStatus(void);
extern void Handle_SetDC1(int8_t speed);
extern void Handle_SetDC2(int8_t speed);
extern void Handle_TestStep57(int32_t steps, uint16_t rpm);
extern void Handle_TestStep86(int32_t steps, uint16_t rpm);
extern void Emergency_Stop(void);

/* ── 当前模式/类型跟踪（用于 STATUS_REPORT） ── */
static uint8_t current_mode = MODE_HEAD_ONLY;
static uint8_t current_proc_type = PROC_CUT_HEAD;

/**
 * @brief  CRC16-A001 计算（Modbus）
 * @param  data: 数据指针
 * @param  len: 数据长度
 * @retval CRC16值
 */
uint16_t crc16_a001(const uint8_t *data, uint16_t len)
{
    uint16_t crc = 0xFFFF;
    for (uint16_t i = 0; i < len; i++) {
        crc ^= data[i];
        for (uint8_t j = 0; j < 8; j++) {
            if (crc & 0x0001) {
                crc = (crc >> 1) ^ 0xA001;
            } else {
                crc >>= 1;
            }
        }
    }
    return crc;
}

/**
 * @brief  初始化协议模块
 */
void Protocol_Init(void)
{
    rx_state = RX_WAIT_AA;
    frame_ready = false;
    system_state = STATE_IDLE;
    last_rx_time = HAL_GetTick();
    last_cmd_time = HAL_GetTick();
    current_mode = MODE_HEAD_ONLY;
    current_proc_type = PROC_CUT_HEAD;
}

/**
 * @brief  喂入单字节数据到接收状态机（在 UART IDLE 中断回调中调用）
 * @param  byte: 接收到的字节
 */
void Protocol_FeedByte(uint8_t byte)
{
    last_rx_time = HAL_GetTick();

    switch (rx_state) {
        case RX_WAIT_AA:
            if (byte == 0xAA) {
                rx_state = RX_WAIT_55;
            }
            break;

        case RX_WAIT_55:
            if (byte == 0x55) {
                rx_state = RX_CMD;
            } else {
                rx_state = RX_WAIT_AA;
            }
            break;

        case RX_CMD:
            rx_cmd = byte;
            rx_state = RX_LEN;
            break;

        case RX_LEN:
            rx_len = byte;
            rx_data_idx = 0;
            if (rx_len == 0) {
                rx_state = RX_CRC_L;
            } else {
                rx_state = RX_DATA;
            }
            break;

        case RX_DATA:
            rx_data[rx_data_idx++] = byte;
            if (rx_data_idx >= rx_len) {
                rx_state = RX_CRC_L;
            }
            break;

        case RX_CRC_L:
            rx_crc = byte;
            rx_state = RX_CRC_H;
            break;

        case RX_CRC_H:
            rx_crc |= (byte << 8);
            rx_state = RX_CR;
            break;

        case RX_CR:
            if (byte == 0x0D) {
                rx_state = RX_LF;
            } else {
                rx_state = RX_WAIT_AA;
            }
            break;

        case RX_LF:
            if (byte == 0x0A) {
                uint8_t crc_buf[2 + rx_len];
                crc_buf[0] = rx_cmd;
                crc_buf[1] = rx_len;
                memcpy(&crc_buf[2], rx_data, rx_len);
                uint16_t calc_crc = crc16_a001(crc_buf, 2 + rx_len);

                if (calc_crc == rx_crc) {
                    last_cmd_time = HAL_GetTick();

                    /* 急停命令立即停电机、进锁（不等主循环） */
                    if (rx_cmd == CMD_EMERGENCY) {
                        Emergency_Stop();
                        system_state = STATE_ESTOP;
                    } else {
                        parsed_frame.cmd = rx_cmd;
                        parsed_frame.len = rx_len;
                        memcpy(parsed_frame.data, rx_data, rx_len);
                        frame_ready = true;
                    }
                } else {
                    Protocol_SendErr(ERR_CRC_FAIL);
                }
            }
            rx_state = RX_WAIT_AA;
            break;

        default:
            rx_state = RX_WAIT_AA;
            break;
    }
}

/**
 * @brief  协议处理函数（在 main loop 中调用）
 */
void Protocol_Process(void)
{
    /* 半帧超时保护：500ms 未收完一个完整帧则重置状态机 */
    if (rx_state != RX_WAIT_AA && (HAL_GetTick() - last_rx_time) > 500) {
        rx_state = RX_WAIT_AA;
    }

    if (!frame_ready) return;

    uint8_t cmd = parsed_frame.cmd;
    uint8_t len = parsed_frame.len;
    uint8_t *data = parsed_frame.data;

    frame_ready = false;

    /* ── 急停锁定：仅拒绝 CUT_HEAD 和 FULL_PROCESS，其余命令正常处理并清除锁定 ── */
    if (system_state == STATE_ESTOP) {
        if (cmd == CMD_CUT_HEAD || cmd == CMD_FULL_PROCESS) {
            Protocol_SendErr(ERR_ESTOP_LOCKED);
            return;
        }
        /* 收到任何其他命令清除急停锁定 */
        system_state = STATE_IDLE;
    }

    switch (cmd) {

        /* ─── 0x01 CUT_HEAD ─── */
        case CMD_CUT_HEAD:
            if (len != 4) {
                Protocol_SendErr(ERR_UNKNOWN_CMD);
                return;
            }
            if (system_state != STATE_IDLE) {
                Protocol_SendErr(ERR_MOTOR_BUSY);
                return;
            }
            current_mode = MODE_HEAD_ONLY;
            current_proc_type = PROC_CUT_HEAD;
            system_state = STATE_CUTTING;
            {
                int32_t steps = *(int32_t*)data;
                Handle_CutHead(steps);
            }
            /* 仅当未被 ISR 中的 EMERGENCY 打断时才恢复 IDLE */
            if (system_state == STATE_CUTTING) {
                system_state = STATE_IDLE;
            }
            break;

        /* ─── 0x02 WASH_ONLY ─── */
        case CMD_WASH_ONLY:
            if (len != 4) {
                Protocol_SendErr(ERR_UNKNOWN_CMD);
                return;
            }
            if (system_state != STATE_IDLE) {
                Protocol_SendErr(ERR_MOTOR_BUSY);
                return;
            }
            current_mode = MODE_HEAD_AND_WASH;
            current_proc_type = PROC_CLEAN_BELLY;
            {
                int32_t steps_to_cam = *(int32_t*)data;
                Handle_WashOnly(steps_to_cam);
            }
            system_state = STATE_WASHING;
            break;

        /* ─── 0x03 EMERGENCY ─── */
        case CMD_EMERGENCY:
            Emergency_Stop();
            system_state = STATE_ESTOP;
            break;

        /* ─── 0x04 FULL_PROCESS ─── */
        case CMD_FULL_PROCESS:
            if (len != 8) {
                Protocol_SendErr(ERR_UNKNOWN_CMD);
                return;
            }
            if (system_state != STATE_IDLE) {
                Protocol_SendErr(ERR_MOTOR_BUSY);
                return;
            }
            current_mode = MODE_FULL;
            current_proc_type = PROC_CUT_HEAD;
            {
                int32_t cam_steps   = *(int32_t*)&data[0];
                int32_t knife_steps = *(int32_t*)&data[4];
                Handle_FullProcess(cam_steps, knife_steps);
            }
            system_state = STATE_FULL_RUNNING;
            break;

        /* ─── 0x06 QUERY_STATUS ─── */
        case CMD_QUERY_STATUS:
            Handle_QueryStatus();
            break;

        /* ─── 0x07 PING ─── */
        case CMD_PING:
            Protocol_SendAckPing();
            break;

        /* ─── 0x08 STOP ─── */
        case CMD_STOP:
            Handle_Stop();
            break;

        /* ─── 0x09 EJECT ─── */
        case CMD_EJECT:
            if (len != 4) {
                Protocol_SendErr(ERR_UNKNOWN_CMD);
                return;
            }
            if (system_state == STATE_WASH_STOPPED) {
                system_state = STATE_EJECTING;
                {
                    int32_t steps = *(int32_t*)data;
                    Handle_Eject(steps);
                }
                if (system_state == STATE_EJECTING) {
                    system_state = STATE_IDLE;
                }
            } else if (system_state == STATE_IDLE) {
                system_state = STATE_EJECTING;
                {
                    int32_t steps = *(int32_t*)data;
                    Handle_Eject(steps);
                }
                if (system_state == STATE_EJECTING) {
                    system_state = STATE_IDLE;
                }
            } else {
                Protocol_SendErr(ERR_MOTOR_BUSY);
            }
            break;

        /* ─── 0x0A CONTINUE ─── */
        case CMD_CONTINUE:
            if (system_state == STATE_FULL_STOPPED) {
                system_state = STATE_CUTTING;
                Handle_Continue();
                if (system_state == STATE_CUTTING) {
                    system_state = STATE_IDLE;
                }
            } else {
                Protocol_SendErr(ERR_MOTOR_BUSY);
            }
            break;

        /* ─── 0x0B SET_DC1 ─── */
        case CMD_SET_DC1:
            if (len != 1) {
                Protocol_SendErr(ERR_UNKNOWN_CMD);
                return;
            }
            Handle_SetDC1((int8_t)data[0]);
            break;

        /* ─── 0x0C SET_DC2 ─── */
        case CMD_SET_DC2:
            if (len != 1) {
                Protocol_SendErr(ERR_UNKNOWN_CMD);
                return;
            }
            Handle_SetDC2((int8_t)data[0]);
            break;

        /* ─── 0x0D TEST_STEP57 ─── */
        case CMD_TEST_STEP57:
            if (len != 6) {
                Protocol_SendErr(ERR_UNKNOWN_CMD);
                return;
            }
            {
                int32_t steps = *(int32_t*)data;
                uint16_t rpm  = *(uint16_t*)&data[4];
                Handle_TestStep57(steps, rpm);
            }
            break;

        /* ─── 0x0E TEST_STEP86 ─── */
        case CMD_TEST_STEP86:
            if (len != 6) {
                Protocol_SendErr(ERR_UNKNOWN_CMD);
                return;
            }
            {
                int32_t steps = *(int32_t*)data;
                uint16_t rpm  = *(uint16_t*)&data[4];
                Handle_TestStep86(steps, rpm);
            }
            break;

        default:
            Protocol_SendErr(ERR_UNKNOWN_CMD);
            break;
    }
}

/**
 * @brief  发送协议帧
 * @param  cmd: 命令字
 * @param  data: 数据指针（可为NULL）
 * @param  len: 数据长度
 */
void Protocol_Send(uint8_t cmd, const uint8_t *data, uint8_t len)
{
    static uint8_t frame[263];
    uint8_t idx = 0;

    frame[idx++] = 0xAA;
    frame[idx++] = 0x55;
    frame[idx++] = cmd;
    frame[idx++] = len;

    if (len > 0 && data != NULL) {
        memcpy(&frame[idx], data, len);
        idx += len;
    }

    uint16_t crc = crc16_a001(&frame[2], 2 + len);
    frame[idx++] = crc & 0xFF;
    frame[idx++] = (crc >> 8) & 0xFF;
    frame[idx++] = 0x0D;
    frame[idx++] = 0x0A;

    UART_SendDMA(frame, idx);
}

void Protocol_SendAckDone(void)
{
    Protocol_Send(CMD_ACK_DONE, NULL, 0);
}

void Protocol_SendErr(uint8_t err_code)
{
    Protocol_Send(CMD_ERR, &err_code, 1);
}

void Protocol_SendAckPing(void)
{
    Protocol_Send(CMD_ACK_PING, NULL, 0);
}

/**
 * @brief  发送状态上报
 * @param  mode: 流程模式（MODE_HEAD_ONLY / MODE_HEAD_AND_WASH / MODE_FULL）
 * @param  proc_type: 处理类型
 * @param  motor_state: 电机状态（MOTOR_IDLE / MOTOR_RUNNING / MOTOR_ERROR / MOTOR_ESTOP）
 */
void Protocol_SendStatusReport(uint8_t mode, uint8_t proc_type, uint8_t motor_state)
{
    uint8_t status_data[4];
    status_data[0] = mode;
    status_data[1] = proc_type;
    status_data[2] = motor_state;
    status_data[3] = 0x00;  // reserved
    Protocol_Send(CMD_STATUS_REPORT, status_data, 4);
}
