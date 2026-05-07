/**
 ******************************************************************************
 * @file    stepper.h
 * @brief   步进电机驱动模块（DM542驱动器，脉冲方向型）
 * @note    引脚分配：
 *          57步进(M1): PUL=PA0(TIM2_CH1), DIR=PA1, ENA=PA2
 *          86步进(M2): PUL=PA6(TIM3_CH1), DIR=PA7, ENA=PB0
 *          共阴3.3V接法，GPIO高电平有效
 *          细分：16细分（3200步/圈）
 ******************************************************************************
 */

#ifndef __STEPPER_H
#define __STEPPER_H

#ifdef __cplusplus
extern "C" {
#endif

#include "stm32f1xx_hal.h"
#include <stdint.h>
#include <stdbool.h>

/* 方向定义 */
#define STEPPER_DIR_CW   0  // 顺时针
#define STEPPER_DIR_CCW  1  // 逆时针

/* 步进电机结构体 */
typedef struct {
    TIM_HandleTypeDef *tim;       // 定时器句柄
    uint32_t channel;             // TIM通道
    GPIO_TypeDef *dir_port;       // 方向引脚端口
    uint16_t dir_pin;             // 方向引脚
    GPIO_TypeDef *ena_port;       // 使能引脚端口
    uint16_t ena_pin;             // 使能引脚

    uint16_t microstep;           // 细分数（默认16）
    uint16_t steps_per_rev;       // 每圈步数（200*细分）

    volatile int32_t step_count;  // 当前步数计数
    volatile int32_t step_target; // 目标步数
    volatile bool is_running;     // 运行标志
    uint8_t current_dir;          // 当前方向

    uint32_t arr_final;           // 目标速度对应的 ARR
    uint16_t accel_steps;         // 加减速段步数
} Stepper_t;

/* 函数声明 */
void Stepper_Init(Stepper_t *stepper);
void Stepper_Enable(Stepper_t *stepper);
void Stepper_Disable(Stepper_t *stepper);
void Stepper_SetDir(Stepper_t *stepper, uint8_t dir);
void Stepper_SetSpeed(Stepper_t *stepper, uint32_t rpm);
void Stepper_MoveSteps(Stepper_t *stepper, int32_t steps);
void Stepper_StartMove(Stepper_t *stepper, int32_t steps);
bool Stepper_WaitDone(Stepper_t *stepper, uint32_t timeout_ms);
void Stepper_Start(Stepper_t *stepper);
void Stepper_Stop(Stepper_t *stepper);
bool Stepper_IsRunning(Stepper_t *stepper);
void Stepper_IRQHandler(Stepper_t *stepper);

#ifdef __cplusplus
}
#endif

#endif /* __STEPPER_H */