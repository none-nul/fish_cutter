/**
 ******************************************************************************
 * @file    dc_motor.c
 * @brief   直流电机驱动模块实现
 ******************************************************************************
 */

#include "dc_motor.h"

/* ARR=999，CCR = pct * 10 等价于 (pct * 1000) / 100 */
static void pwm_set_percent(DCMotor_t *motor, uint8_t pct)
{
    __HAL_TIM_SET_COMPARE(motor->tim, motor->channel, (uint32_t)pct * 10);
}

void DCMotor_Init(DCMotor_t *motor)
{
    motor->last_speed = 0;
    DCMotor_Brake(motor);
}

void DCMotor_Forward(DCMotor_t *motor, uint8_t speed_percent)
{
    if (speed_percent > 100) speed_percent = 100;

    if (motor->last_speed < 0) {
        DCMotor_Brake(motor);
        HAL_Delay(100);
    }

    HAL_GPIO_WritePin(motor->ina_port, motor->ina_pin, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(motor->inb_port, motor->inb_pin, GPIO_PIN_SET);

    HAL_TIM_PWM_Start(motor->tim, motor->channel);

    /* 从停止状态启动时缓升速：DC_RAMP_START_PCT → speed_percent */
    if (motor->last_speed == 0 && speed_percent >= DC_RAMP_START_PCT) {
        for (int s = DC_RAMP_START_PCT; s < (int)speed_percent; s += DC_RAMP_STEP_PCT) {
            pwm_set_percent(motor, (uint8_t)s);
            HAL_Delay(DC_RAMP_DELAY_MS);
        }
    }
    pwm_set_percent(motor, speed_percent);

    motor->last_speed = (int8_t)speed_percent;
}

void DCMotor_Reverse(DCMotor_t *motor, uint8_t speed_percent)
{
    if (speed_percent > 100) speed_percent = 100;

    if (motor->last_speed > 0) {
        DCMotor_Brake(motor);
        HAL_Delay(100);
    }

    HAL_GPIO_WritePin(motor->ina_port, motor->ina_pin, GPIO_PIN_SET);
    HAL_GPIO_WritePin(motor->inb_port, motor->inb_pin, GPIO_PIN_RESET);

    HAL_TIM_PWM_Start(motor->tim, motor->channel);

    /* 从停止状态启动时缓升速：DC_RAMP_START_PCT → speed_percent */
    if (motor->last_speed == 0 && speed_percent >= DC_RAMP_START_PCT) {
        for (int s = DC_RAMP_START_PCT; s < (int)speed_percent; s += DC_RAMP_STEP_PCT) {
            pwm_set_percent(motor, (uint8_t)s);
            HAL_Delay(DC_RAMP_DELAY_MS);
        }
    }
    pwm_set_percent(motor, speed_percent);

    motor->last_speed = -(int8_t)speed_percent;
}

void DCMotor_Brake(DCMotor_t *motor)
{
    /* 运行中制动：缓降速至 DC_RAMP_START_PCT 再停止 */
    if (motor->last_speed != 0) {
        int current = motor->last_speed > 0 ? (int)motor->last_speed : -(int)motor->last_speed;
        for (int s = current; s >= DC_RAMP_START_PCT; s -= DC_RAMP_STEP_PCT) {
            pwm_set_percent(motor, (uint8_t)s);
            HAL_Delay(DC_RAMP_DELAY_MS);
        }
    }
    HAL_TIM_PWM_Stop(motor->tim, motor->channel);
    HAL_GPIO_WritePin(motor->ina_port, motor->ina_pin, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(motor->inb_port, motor->inb_pin, GPIO_PIN_RESET);
    motor->last_speed = 0;
}

/**
 * @brief  直流电机滑行
 * @param  motor: 直流电机结构体指针
 * @retval None
 * @note   INA=H INB=H→滑行
 */
void DCMotor_Coast(DCMotor_t *motor)
{
    HAL_TIM_PWM_Stop(motor->tim, motor->channel);
    HAL_GPIO_WritePin(motor->ina_port, motor->ina_pin, GPIO_PIN_SET);
    HAL_GPIO_WritePin(motor->inb_port, motor->inb_pin, GPIO_PIN_SET);
    motor->last_speed = 0;
}

/**
 * @brief  急停 — 立即切断PWM并制动（无缓降速）
 * @param  motor: 直流电机结构体指针
 * @retval None
 */
void DCMotor_EmergencyStop(DCMotor_t *motor)
{
    HAL_TIM_PWM_Stop(motor->tim, motor->channel);
    HAL_GPIO_WritePin(motor->ina_port, motor->ina_pin, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(motor->inb_port, motor->inb_pin, GPIO_PIN_RESET);
    motor->last_speed = 0;
}

/**
 * @brief  设置直流电机速度（统一接口）
 * @param  motor: 直流电机结构体指针
 * @param  speed: 速度（-65~65，负数反转，0制动）
 * @retval None
 */
void DCMotor_SetSpeed(DCMotor_t *motor, int8_t speed)
{
    if (speed > 65) speed = 65;
    if (speed < -65) speed = -65;

    if (speed > 0) {
        DCMotor_Forward(motor, speed);
    } else if (speed < 0) {
        DCMotor_Reverse(motor, -speed);
    } else {
        DCMotor_Brake(motor);
    }
}
