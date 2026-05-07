/**
 ******************************************************************************
 * @file    stepper.c
 * @brief   步进电机驱动模块实现
 ******************************************************************************
 */

#include "stepper.h"

/* 加减速起始 ARR：对应约 500 Hz（约 9.4 RPM @3200步/圈），实测电机可靠启动阈值 */
#define ACCEL_START_ARR  1999U
/* 默认加减速步数（可根据负载调整） */
#define ACCEL_STEPS_DEFAULT  400U

/**
 * @brief  初始化步进电机
 * @param  stepper: 步进电机结构体指针
 * @retval None
 */
void Stepper_Init(Stepper_t *stepper)
{
    stepper->step_count = 0;
    stepper->step_target = 0;
    stepper->is_running = false;
    stepper->current_dir = STEPPER_DIR_CW;

    // 默认禁用电机（共阴接法，GPIO高电平时ENA+有效=脱机）
    Stepper_Disable(stepper);

    // 设置默认方向
    Stepper_SetDir(stepper, STEPPER_DIR_CW);
}

/**
 * @brief  使能步进电机
 * @param  stepper: 步进电机结构体指针
 * @retval None
 * @note   共阳5V接法，GPIO低电平有效
 */
void Stepper_Enable(Stepper_t *stepper)
{
    HAL_GPIO_WritePin(stepper->ena_port, stepper->ena_pin, GPIO_PIN_SET);
}

/**
 * @brief  禁用步进电机
 * @param  stepper: 步进电机结构体指针
 * @retval None
 */
void Stepper_Disable(Stepper_t *stepper)
{
    HAL_GPIO_WritePin(stepper->ena_port, stepper->ena_pin, GPIO_PIN_RESET);
}

/**
 * @brief  设置步进电机方向
 * @param  stepper: 步进电机结构体指针
 * @param  dir: 方向（0=CW, 1=CCW）
 * @retval None
 */
void Stepper_SetDir(Stepper_t *stepper, uint8_t dir)
{
    stepper->current_dir = dir;
    // 共阳接法，低电平有效
    if (dir == STEPPER_DIR_CW) {
        HAL_GPIO_WritePin(stepper->dir_port, stepper->dir_pin, GPIO_PIN_SET);
    } else {
        HAL_GPIO_WritePin(stepper->dir_port, stepper->dir_pin, GPIO_PIN_RESET);
    }
}

/**
 * @brief  设置步进电机速度
 * @param  stepper: 步进电机结构体指针
 * @param  rpm: 转速（转/分钟）
 * @retval None
 * @note   速度计算公式：
 *         freq = rpm * steps_per_rev / 60
 *         TIM tick = 1MHz（PSC=71），ARR = 1000000/freq - 1
 *         CCR = ARR / 2（50%占空比）
 */
void Stepper_SetSpeed(Stepper_t *stepper, uint32_t rpm)
{
    if (rpm == 0) {
        Stepper_Stop(stepper);
        return;
    }

    // 计算脉冲频率（Hz）
    uint32_t freq = (rpm * stepper->steps_per_rev) / 60;

    // TIM时钟频率1MHz，计算ARR值
    uint32_t arr = (1000000 / freq) - 1;
    uint32_t ccr = arr / 2;  // 50%占空比

    stepper->arr_final = arr;

    __HAL_TIM_SET_AUTORELOAD(stepper->tim, arr);
    __HAL_TIM_SET_COMPARE(stepper->tim, stepper->channel, ccr);
}

/**
 * @brief  启动步进电机移动指定步数（非阻塞，立即返回）
 * @param  stepper: 步进电机结构体指针
 * @param  steps: 步数（正数=CW方向，负数=CCW方向）
 * @retval None
 * @note   调用后需用 Stepper_IsRunning() 轮询或 Stepper_WaitDone() 等待完成
 *         可通过 Stepper_Stop() 提前中止
 */
void Stepper_StartMove(Stepper_t *stepper, int32_t steps)
{
    if (steps == 0) return;

    if (steps < 0) {
        Stepper_SetDir(stepper, STEPPER_DIR_CCW);
        steps = -steps;
    } else {
        Stepper_SetDir(stepper, STEPPER_DIR_CW);
    }

    stepper->step_count = 0;
    stepper->step_target = steps;
    stepper->is_running = true;

    stepper->accel_steps = (steps > (int32_t)(ACCEL_STEPS_DEFAULT * 2))
                           ? ACCEL_STEPS_DEFAULT : (uint16_t)(steps / 4);

    if (stepper->accel_steps > 0 && stepper->arr_final < ACCEL_START_ARR) {
        __HAL_TIM_SET_AUTORELOAD(stepper->tim, ACCEL_START_ARR);
        __HAL_TIM_SET_COMPARE(stepper->tim, stepper->channel, ACCEL_START_ARR / 2);
    }

    Stepper_Enable(stepper);
    HAL_TIM_PWM_Start_IT(stepper->tim, stepper->channel);
}

/**
 * @brief  等待步进电机运动完成（带超时）
 * @param  stepper: 步进电机结构体指针
 * @param  timeout_ms: 超时时间（毫秒）
 * @retval true=正常完成, false=超时（已强制停止电机）
 */
bool Stepper_WaitDone(Stepper_t *stepper, uint32_t timeout_ms)
{
    uint32_t deadline = HAL_GetTick() + timeout_ms;
    while (stepper->is_running) {
        if (HAL_GetTick() > deadline) {
            Stepper_Stop(stepper);
            return false;
        }
        HAL_Delay(1);
    }
    return true;
}

/**
 * @brief  步进电机移动指定步数（阻塞）
 * @param  stepper: 步进电机结构体指针
 * @param  steps: 步数（正数=CW方向，负数=CCW方向）
 * @retval None
 */
void Stepper_MoveSteps(Stepper_t *stepper, int32_t steps)
{
    Stepper_StartMove(stepper, steps);
    Stepper_WaitDone(stepper, 120000);
}

/**
 * @brief  启动步进电机连续转动
 * @param  stepper: 步进电机结构体指针
 * @retval None
 */
void Stepper_Start(Stepper_t *stepper)
{
    stepper->step_count = 0;
    stepper->step_target = -1;  // -1表示连续转动
    stepper->is_running = true;

    Stepper_Enable(stepper);
    HAL_TIM_PWM_Start(stepper->tim, stepper->channel);
}

/**
 * @brief  停止步进电机
 * @param  stepper: 步进电机结构体指针
 * @retval None
 */
void Stepper_Stop(Stepper_t *stepper)
{
    HAL_TIM_PWM_Stop_IT(stepper->tim, stepper->channel);
    HAL_TIM_PWM_Stop(stepper->tim, stepper->channel);
    stepper->is_running = false;
    Stepper_Disable(stepper);
}

/**
 * @brief  检查步进电机是否正在运行
 * @param  stepper: 步进电机结构体指针
 * @retval true=运行中, false=已停止
 */
bool Stepper_IsRunning(Stepper_t *stepper)
{
    return stepper->is_running;
}

/**
 * @brief  步进电机中断处理函数（在TIM PWM Pulse Finished回调中调用）
 * @param  stepper: 步进电机结构体指针
 * @retval None
 * @note   每个脉冲完成时调用，用于计步和判断是否到达目标
 */
void Stepper_IRQHandler(Stepper_t *stepper)
{
    if (!stepper->is_running) return;

    stepper->step_count++;

    /* 加减速斜坡：仅在有加速段且目标速度高于启动速度时生效 */
    if (stepper->accel_steps > 0 && stepper->arr_final < ACCEL_START_ARR) {
        uint32_t accel = stepper->accel_steps;
        uint32_t cnt   = (uint32_t)stepper->step_count;
        uint32_t tgt   = (uint32_t)stepper->step_target;
        uint32_t arr;

        if (cnt < accel) {
            /* 加速段：ARR 从 ACCEL_START_ARR 线性减小到 arr_final */
            arr = ACCEL_START_ARR
                  - ((ACCEL_START_ARR - stepper->arr_final) * cnt) / accel;
        } else if (tgt > 0 && cnt < tgt && (tgt - cnt) < accel) {
            /* 减速段：ARR 从 arr_final 线性增大到 ACCEL_START_ARR */
            uint32_t remaining = tgt - cnt;
            arr = stepper->arr_final
                  + ((ACCEL_START_ARR - stepper->arr_final) * (accel - remaining)) / accel;
        } else {
            arr = stepper->arr_final;
        }

        __HAL_TIM_SET_AUTORELOAD(stepper->tim, arr);
        __HAL_TIM_SET_COMPARE(stepper->tim, stepper->channel, arr >> 1);
    }

    /* 连续模式不计终止 */
    if (stepper->step_target == -1) return;

    if (stepper->step_count >= stepper->step_target) {
        Stepper_Stop(stepper);
    }
}

