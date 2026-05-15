/**
 ******************************************************************************
 * @file    dc_motor.h
 * @brief   直流电机驱动模块（H桥驱动器，PWM+INA/INB）
 * @note    引脚分配：
 *          直流电机1(DC1): PWM=PB6(TIM4_CH1), INA=PB8, INB=PB9
 *          直流电机2(DC2): PWM=PB7(TIM4_CH2), INA=PB10, INB=PB11
 *          运行逻辑：INA=L INB=H PWM→正转；INA=H INB=L PWM→反转
 *                    INA=L INB=L→制动；INA=H INB=H→滑行
 *          PWM频率：10kHz（ARR=999，PSC=6）
 ******************************************************************************
 */

#ifndef __DC_MOTOR_H
#define __DC_MOTOR_H

#ifdef __cplusplus
extern "C" {
#endif

#include "stm32f1xx_hal.h"
#include <stdint.h>

/* 缓启/缓停参数（按需调整） */
#define DC_RAMP_START_PCT   10   /* 缓启动初始速度（%） */
#define DC_RAMP_STEP_PCT    5    /* 每步变化量（%） */
#define DC_RAMP_DELAY_MS    20   /* 每步延时（ms） */

/* 直流电机结构体 */
typedef struct {
    TIM_HandleTypeDef *tim;       // 定时器句柄
    uint32_t channel;             // TIM通道
    GPIO_TypeDef *ina_port;       // INA引脚端口
    uint16_t ina_pin;             // INA引脚
    GPIO_TypeDef *inb_port;       // INB引脚端口
    uint16_t inb_pin;             // INB引脚
    int8_t last_speed;            // 上次速度（用于换向检测）
} DCMotor_t;

/* 函数声明 */
void DCMotor_Init(DCMotor_t *motor);
void DCMotor_Forward(DCMotor_t *motor, uint8_t speed_percent);
void DCMotor_Reverse(DCMotor_t *motor, uint8_t speed_percent);
void DCMotor_Brake(DCMotor_t *motor);
void DCMotor_Coast(DCMotor_t *motor);
void DCMotor_SetSpeed(DCMotor_t *motor, int8_t speed);
void DCMotor_EmergencyStop(DCMotor_t *motor);

#ifdef __cplusplus
}
#endif

#endif /* __DC_MOTOR_H */
