/**
 ******************************************************************************
 * @file    protocol.h
 * @brief   FishCutter 串口通讯协议模块 v3.0
 * @note    帧格式：[0xAA 0x55][CMD][LEN][DATA 0..N][CRC_L CRC_H][0x0D 0x0A]
 *          CRC16-A001（Modbus），初始值0xFFFF，多项式0xA001
 *          物理层：USART1 115200-8-N-1
 ******************************************************************************
 */

#ifndef __PROTOCOL_H
#define __PROTOCOL_H

#ifdef __cplusplus
extern "C" {
#endif

#include "stm32f1xx_hal.h"
#include <stdint.h>
#include <stdbool.h>

/* ── 命令定义：上位机 → STM32（CMD < 0x80） ── */
#define CMD_CUT_HEAD        0x01  // 只切魚頭 [int32 LE: 86电机步数 检测点→刀口]
#define CMD_WASH_ONLY       0x02  // 只清洗 [int32 LE: 86电机步数 检测点→摄像头]
#define CMD_EMERGENCY       0x03  // 急停
#define CMD_FULL_PROCESS    0x04  // 全流程 [int32 LE cam_steps][int32 LE knife_steps]
#define CMD_QUERY_STATUS    0x06  // 查询状态
#define CMD_PING            0x07  // 心跳
#define CMD_STOP            0x08  // 停止传送带
#define CMD_EJECT           0x09  // 送出鱼 [int32 LE: 86电机步数]
#define CMD_CONTINUE        0x0A  // 继续到刀口并切割
#define CMD_SET_DC1         0x0B  // 调试：设置DC1转速 [int8 speed -100..100, 0=制动]
#define CMD_SET_DC2         0x0C  // 调试：设置DC2转速 [int8 speed -100..100, 0=制动]
#define CMD_TEST_STEP57     0x0D  // 调试：57步进测试 [int32 steps][uint16 rpm]
#define CMD_TEST_STEP86     0x0E  // 调试：86步进测试 [int32 steps][uint16 rpm]

/* ── 命令定义：STM32 → 上位机（CMD >= 0x80） ── */
#define CMD_ACK_DONE        0x81  // 操作完成
#define CMD_ERR             0x83  // 错误
#define CMD_ACK_PING        0x84  // PING 应答
#define CMD_STATUS_REPORT   0x86  // 状态上报

/* ── 错误码定义 ── */
#define ERR_MOTOR_BUSY      0x01  // 电机忙
#define ERR_MOTOR86_TIMEOUT 0x02  // 86电机超时
#define ERR_MOTOR57_TIMEOUT 0x03  // 57电机超时
#define ERR_CRC_FAIL        0x04  // CRC校验失败
#define ERR_UNKNOWN_CMD     0x05  // 未知命令
#define ERR_ESTOP_LOCKED    0x06  // 急停锁定中，拒绝操作

/* ── 系统状态枚举 ── */
typedef enum {
    STATE_IDLE,           // 空闲，可接受新命令
    STATE_WASHING,        // WASH_ONLY 进行中：86移动中，等待 STOP
    STATE_WASH_STOPPED,   // WASH_ONLY：已停到摄像头位，等待 EJECT
    STATE_FULL_RUNNING,   // FULL_PROCESS 第一段进行中：86移动中，等待 STOP
    STATE_FULL_STOPPED,   // FULL_PROCESS：已停到摄像头位，等待 CONTINUE
    STATE_CUTTING,        // CUT_HEAD / CONTINUE 切割序列执行中（阻塞）
    STATE_EJECTING,       // EJECT 执行中（阻塞）
    STATE_ESTOP           // 急停锁定
} SystemState_t;

/* ── STATUS_REPORT 字段 ── */
#define MODE_HEAD_ONLY      0x00  // 只切魚頭模式
#define MODE_HEAD_AND_WASH  0x01  // 只清洗模式
#define MODE_FULL           0x02  // 全流程模式

#define PROC_CUT_HEAD       0x01  // 切魚頭
#define PROC_CLEAN_BELLY    0x02  // 清理腹部
#define PROC_EVISCERATE     0x03  // 去內臟
#define PROC_SLICE          0x04  // 切片

#define MOTOR_IDLE          0x00  // 电机空闲
#define MOTOR_RUNNING       0x01  // 电机运行中
#define MOTOR_ERROR         0x02  // 电机故障
#define MOTOR_ESTOP         0x03  // 急停

/* ── 接收状态机 ── */
typedef enum {
    RX_WAIT_AA,
    RX_WAIT_55,
    RX_CMD,
    RX_LEN,
    RX_DATA,
    RX_CRC_L,
    RX_CRC_H,
    RX_CR,
    RX_LF
} RxState_t;

/* 解析结果结构体 */
typedef struct {
    uint8_t cmd;
    uint8_t len;
    uint8_t data[255];
} ParsedFrame_t;

/* ── 全局变量声明 ── */
extern volatile bool frame_ready;
extern ParsedFrame_t parsed_frame;
extern volatile SystemState_t system_state;
extern volatile uint32_t last_cmd_time;

/* ── 函数声明 ── */
uint16_t crc16_a001(const uint8_t *data, uint16_t len);
void Protocol_Init(void);
void Protocol_FeedByte(uint8_t byte);
void Protocol_Process(void);
void Protocol_Send(uint8_t cmd, const uint8_t *data, uint8_t len);
void Protocol_SendAckDone(void);
void Protocol_SendErr(uint8_t err_code);
void Protocol_SendAckPing(void);
void Protocol_SendStatusReport(uint8_t mode, uint8_t proc_type, uint8_t motor_state);

#ifdef __cplusplus
}
#endif

#endif /* __PROTOCOL_H */
