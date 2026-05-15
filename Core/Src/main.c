/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.c
  * @brief          : FishCutter 主程序 — 串口通讯协议 v3.0
  ******************************************************************************
  * @attention
  *
  * Copyright (c) 2026 STMicroelectronics.
  * All rights reserved.
  *
  * This software is licensed under terms that can be found in the LICENSE file
  * in the root directory of this software component.
  * If no LICENSE file comes with this software, it is provided AS-IS.
  *
  ******************************************************************************
  */
/* USER CODE END Header */
/* Includes ------------------------------------------------------------------*/
#include "main.h"
#include "dma.h"
#include "tim.h"
#include "usart.h"
#include "gpio.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */
#include "stepper.h"
#include "dc_motor.h"
#include "protocol.h"
#include <stdbool.h>
/* USER CODE END Includes */

/* Private typedef -----------------------------------------------------------*/
/* USER CODE BEGIN PTD */

/* USER CODE END PTD */

/* Private define ------------------------------------------------------------*/
/* USER CODE BEGIN PD */
/* 57 切刀电机切割行程步数（可根据刀头行程调整） */
#define KNIFE_CUT_STEPS      80000

/* 86 传送带电机速度 — 行走时 RPM */
#define BELT_SPEED_RPM       60
/* 57 切刀电机速度 — 切割时 RPM */
#define KNIFE_SPEED_RPM      300
/* 直流刀头电机切割转速（百分比 0~100） */
#define DC_KNIFE_SPEED_PCT   5
/* DC2 传送带电机转速 */
#define DC2_SPEED_PCT        5

/* 超时定义（毫秒） */
#define TIMEOUT_CUT_HEAD     30000
#define TIMEOUT_STOP          5000
#define TIMEOUT_EJECT        10000
#define TIMEOUT_CONTINUE     30000
#define TIMEOUT_COMM_IDLE     5000  /* 通信空闲超时：5s 无指令自动停转 */
/* USER CODE END PD */

/* Private macro -------------------------------------------------------------*/
/* USER CODE BEGIN PM */

/* USER CODE END PM */

/* Private variables ---------------------------------------------------------*/

/* USER CODE BEGIN PV */
Stepper_t stepper57;
Stepper_t stepper86;
DCMotor_t dcMotor1;
DCMotor_t dcMotor2;

volatile bool motor_busy = false;

/* FULL_PROCESS 保存的第二段距离（用于 CONTINUE） */
static int32_t saved_knife_steps = 0;
/* USER CODE END PV */

/* Private function prototypes -----------------------------------------------*/
void SystemClock_Config(void);
/* USER CODE BEGIN PFP */
void Motor_Init(void);
void Handle_CutHead(int32_t steps);
void Handle_WashOnly(int32_t steps_to_cam);
void Handle_FullProcess(int32_t cam_steps, int32_t knife_steps);
void Handle_Stop(void);
void Handle_Eject(int32_t steps);
void Handle_Continue(void);
void Handle_QueryStatus(void);
void Handle_SetDC1(int8_t speed);
void Handle_SetDC2(int8_t speed);
void Handle_TestStep57(int32_t steps, uint16_t rpm);
void Handle_TestStep86(int32_t steps, uint16_t rpm);
void Emergency_Stop(void);

/* 辅助 */
static uint8_t get_motor_state(void);
static void knife_cut_and_reset(void);
/* USER CODE END PFP */

/* Private user code ---------------------------------------------------------*/
/* USER CODE BEGIN 0 */

/* USER CODE END 0 */

/**
  * @brief  The application entry point.
  * @retval int
  */
int main(void)
{

  /* USER CODE BEGIN 1 */

  /* USER CODE END 1 */

  /* MCU Configuration--------------------------------------------------------*/

  HAL_Init();

  /* USER CODE BEGIN Init */

  /* USER CODE END Init */

  SystemClock_Config();

  /* USER CODE BEGIN SysInit */

  /* USER CODE END SysInit */

  MX_GPIO_Init();
  MX_DMA_Init();
  MX_TIM2_Init();
  MX_TIM3_Init();
  MX_TIM4_Init();
  MX_USART1_UART_Init();
  /* USER CODE BEGIN 2 */

  Motor_Init();
  Protocol_Init();
  UART_StartReceive();

  /* USER CODE END 2 */

  /* Infinite loop */
  /* USER CODE BEGIN WHILE */
  while (1)
  {
    /* USER CODE END WHILE */

    /* USER CODE BEGIN 3 */
    Protocol_Process();

    /* ── 非阻塞模式监控 ── */
    if (system_state == STATE_WASHING && !Stepper_IsRunning(&stepper86)) {
        DCMotor_SetSpeed(&dcMotor2, 0);
        system_state = STATE_IDLE;
        Protocol_SendAckDone();
    }
    if (system_state == STATE_FULL_RUNNING && !Stepper_IsRunning(&stepper86)) {
        DCMotor_SetSpeed(&dcMotor2, 0);
        system_state = STATE_IDLE;
        Protocol_SendAckDone();
    }

    /* ── 通信空闲超时保护（仅非阻塞等待状态；5s 无指令自动停转） ── */
    do {
        uint32_t idle_ticks = HAL_GetTick() - last_cmd_time;
        if (idle_ticks > TIMEOUT_COMM_IDLE) {
            if (system_state == STATE_WASHING || system_state == STATE_FULL_RUNNING) {
                if (Stepper_IsRunning(&stepper86)) {
                    Emergency_Stop();
                }
            }
        }
    } while (0);

    HAL_Delay(1);
  }
  /* USER CODE END 3 */
}

/**
  * @brief System Clock Configuration
  * @retval None
  */
void SystemClock_Config(void)
{
  RCC_OscInitTypeDef RCC_OscInitStruct = {0};
  RCC_ClkInitTypeDef RCC_ClkInitStruct = {0};

  RCC_OscInitStruct.OscillatorType = RCC_OSCILLATORTYPE_HSE;
  RCC_OscInitStruct.HSEState = RCC_HSE_ON;
  RCC_OscInitStruct.HSEPredivValue = RCC_HSE_PREDIV_DIV1;
  RCC_OscInitStruct.HSIState = RCC_HSI_ON;
  RCC_OscInitStruct.PLL.PLLState = RCC_PLL_ON;
  RCC_OscInitStruct.PLL.PLLSource = RCC_PLLSOURCE_HSE;
  RCC_OscInitStruct.PLL.PLLMUL = RCC_PLL_MUL9;
  if (HAL_RCC_OscConfig(&RCC_OscInitStruct) != HAL_OK)
  {
    Error_Handler();
  }

  RCC_ClkInitStruct.ClockType = RCC_CLOCKTYPE_HCLK|RCC_CLOCKTYPE_SYSCLK
                              |RCC_CLOCKTYPE_PCLK1|RCC_CLOCKTYPE_PCLK2;
  RCC_ClkInitStruct.SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK;
  RCC_ClkInitStruct.AHBCLKDivider = RCC_SYSCLK_DIV1;
  RCC_ClkInitStruct.APB1CLKDivider = RCC_HCLK_DIV2;
  RCC_ClkInitStruct.APB2CLKDivider = RCC_HCLK_DIV1;

  if (HAL_RCC_ClockConfig(&RCC_ClkInitStruct, FLASH_LATENCY_2) != HAL_OK)
  {
    Error_Handler();
  }
}

/* USER CODE BEGIN 4 */

/* ────────────────────────────────────────────────────────────────────────
 * 电机初始化
 * ──────────────────────────────────────────────────────────────────────── */
void Motor_Init(void)
{
    stepper57.tim = &htim2;
    stepper57.channel = TIM_CHANNEL_1;
    stepper57.dir_port = GPIOA;
    stepper57.dir_pin = GPIO_PIN_1;
    stepper57.ena_port = GPIOA;
    stepper57.ena_pin = GPIO_PIN_2;
    stepper57.microstep = 16;
    stepper57.steps_per_rev = 200 * 16;
    Stepper_Init(&stepper57);

    stepper86.tim = &htim3;
    stepper86.channel = TIM_CHANNEL_1;
    stepper86.dir_port = GPIOA;
    stepper86.dir_pin = GPIO_PIN_7;
    stepper86.ena_port = GPIOB;
    stepper86.ena_pin = GPIO_PIN_0;
    stepper86.microstep = 16;
    stepper86.steps_per_rev = 200 * 16;
    Stepper_Init(&stepper86);

    dcMotor1.tim = &htim4;
    dcMotor1.channel = TIM_CHANNEL_1;
    dcMotor1.ina_port = GPIOB;
    dcMotor1.ina_pin = GPIO_PIN_8;
    dcMotor1.inb_port = GPIOB;
    dcMotor1.inb_pin = GPIO_PIN_9;
    DCMotor_Init(&dcMotor1);

    dcMotor2.tim = &htim4;
    dcMotor2.channel = TIM_CHANNEL_2;
    dcMotor2.ina_port = GPIOB;
    dcMotor2.ina_pin = GPIO_PIN_10;
    dcMotor2.inb_port = GPIOB;
    dcMotor2.inb_pin = GPIO_PIN_11;
    DCMotor_Init(&dcMotor2);

    Stepper_SetSpeed(&stepper57, KNIFE_SPEED_RPM);
    Stepper_SetSpeed(&stepper86, BELT_SPEED_RPM);
}

/* ────────────────────────────────────────────────────────────────────────
 * 57 切刀：下刀切割 → 复位
 *   切割期间 DC1 运行（DC2 由上层启停）
 * ──────────────────────────────────────────────────────────────────────── */
static void knife_cut_and_reset(void)
{
    int32_t half = KNIFE_CUT_STEPS / 2;

    /* DC1 正转，57 下刀前半段 */
    DCMotor_SetSpeed(&dcMotor1, DC_KNIFE_SPEED_PCT);
    Stepper_MoveSteps(&stepper57, half);

    /* DC1 反转，57 下刀后半段 */
    DCMotor_SetSpeed(&dcMotor1, -DC_KNIFE_SPEED_PCT);
    Stepper_MoveSteps(&stepper57, half);

    HAL_Delay(100);
    /* 抬刀复位 */
    Stepper_MoveSteps(&stepper57, -KNIFE_CUT_STEPS);

    DCMotor_SetSpeed(&dcMotor1, 0);
}

/* ────────────────────────────────────────────────────────────────────────
 * 0x01 CUT_HEAD — 只切魚頭
 *   86 直達刀口 → 57 下刀切割 → 57 復位 → ACK_DONE
 * ──────────────────────────────────────────────────────────────────────── */
void Handle_CutHead(int32_t steps)
{
    /* DC2 先启动，再 86 走刀口 */
    DCMotor_SetSpeed(&dcMotor2, DC2_SPEED_PCT);
    Stepper_StartMove(&stepper86, steps);
    if (!Stepper_WaitDone(&stepper86, TIMEOUT_CUT_HEAD)) {
        DCMotor_SetSpeed(&dcMotor2, 0);
        Protocol_SendErr(ERR_MOTOR86_TIMEOUT);
        return;
    }
    DCMotor_SetSpeed(&dcMotor2, 0);

    /* 57 下刀 + 复位（内部 DC1 启停） */
    knife_cut_and_reset();

    Protocol_SendAckDone();
}

/* ────────────────────────────────────────────────────────────────────────
 * 0x02 WASH_ONLY — 只清洗
 *   86 開始走第一段 → 等待 STOP → 等待 EJECT → 送出
 *   （非阻塞启动，STOP 和 EJECT 由协议层分派）
 * ──────────────────────────────────────────────────────────────────────── */
void Handle_WashOnly(int32_t steps_to_cam)
{
    /* DC2 先启动，再 86 走第一段（非阻塞，等待 STOP 中止） */
    DCMotor_SetSpeed(&dcMotor2, DC2_SPEED_PCT);
    Stepper_StartMove(&stepper86, steps_to_cam);
    /* 不回复 ACK，等待 STOP 中止 */
}

/* ────────────────────────────────────────────────────────────────────────
 * 0x04 FULL_PROCESS — 全流程
 *   保存两段距离 → 86 走第一段 → 等待 STOP → 等待 CONTINUE → 走第二段+切割
 *   （非阻塞启动第一段）
 * ──────────────────────────────────────────────────────────────────────── */
void Handle_FullProcess(int32_t cam_steps, int32_t knife_steps)
{
    saved_knife_steps = knife_steps;
    /* DC2 先启动，再 86 走第一段（非阻塞） */
    DCMotor_SetSpeed(&dcMotor2, DC2_SPEED_PCT);
    Stepper_StartMove(&stepper86, cam_steps);
    /* 不回复 ACK，等待 STOP 中止 */
}

/* ────────────────────────────────────────────────────────────────────────
 * 0x08 STOP — 停止传送带
 *   立即停止 86 电机 → ACK_DONE
 *   WASHING → WASH_STOPPED / FULL_RUNNING → FULL_STOPPED
 * ──────────────────────────────────────────────────────────────────────── */
void Handle_Stop(void)
{
    if (system_state == STATE_WASHING) {
        Stepper_Stop(&stepper86);
        DCMotor_SetSpeed(&dcMotor2, 0);
        system_state = STATE_WASH_STOPPED;
        Protocol_SendAckDone();
    } else if (system_state == STATE_FULL_RUNNING) {
        Stepper_Stop(&stepper86);
        DCMotor_SetSpeed(&dcMotor2, 0);
        system_state = STATE_FULL_STOPPED;
        Protocol_SendAckDone();
    } else if (Stepper_IsRunning(&stepper86)) {
        Stepper_Stop(&stepper86);
        DCMotor_SetSpeed(&dcMotor2, 0);
        Protocol_SendAckDone();
    } else {
        Protocol_SendAckDone();
    }
}

/* ────────────────────────────────────────────────────────────────────────
 * 0x09 EJECT — 送出魚
 *   86 走 eject_steps 步 → ACK_DONE（57 不動作）
 *   （WASH_STOPPED → IDLE）
 * ──────────────────────────────────────────────────────────────────────── */
void Handle_Eject(int32_t steps)
{
    /* DC2 先启动，再 86 走送出距离 */
    DCMotor_SetSpeed(&dcMotor2, DC2_SPEED_PCT);
    Stepper_StartMove(&stepper86, steps);
    if (!Stepper_WaitDone(&stepper86, TIMEOUT_EJECT)) {
        DCMotor_SetSpeed(&dcMotor2, 0);
        Protocol_SendErr(ERR_MOTOR86_TIMEOUT);
        return;
    }
    DCMotor_SetSpeed(&dcMotor2, 0);
    Protocol_SendAckDone();
}

/* ────────────────────────────────────────────────────────────────────────
 * 0x0A CONTINUE — 继续到刀口并切割
 *   86 走第二段(knife_steps) → 57 下刀 → 57 復位 → ACK_DONE
 *   （FULL_STOPPED → IDLE）
 * ──────────────────────────────────────────────────────────────────────── */
void Handle_Continue(void)
{
    /* DC2 先启动，再 86 走第二段到刀口 */
    DCMotor_SetSpeed(&dcMotor2, DC2_SPEED_PCT);
    Stepper_StartMove(&stepper86, saved_knife_steps);
    if (!Stepper_WaitDone(&stepper86, TIMEOUT_CONTINUE)) {
        DCMotor_SetSpeed(&dcMotor2, 0);
        Protocol_SendErr(ERR_MOTOR86_TIMEOUT);
        return;
    }
    DCMotor_SetSpeed(&dcMotor2, 0);

    /* 57 下刀 + 复位（内部 DC1 启停） */
    knife_cut_and_reset();

    Protocol_SendAckDone();
}

/* ────────────────────────────────────────────────────────────────────────
 * 0x06 QUERY_STATUS — 查询状态 → STATUS_REPORT (0x86)
 * ──────────────────────────────────────────────────────────────────────── */
void Handle_QueryStatus(void)
{
    uint8_t mode = MODE_HEAD_ONLY;
    uint8_t motor_st = get_motor_state();

    /* 根据系统状态反推当前模式 */
    switch (system_state) {
        case STATE_WASHING:
        case STATE_WASH_STOPPED:
        case STATE_EJECTING:  /* EJECT 也是 wash 的一部分 */
            mode = MODE_HEAD_AND_WASH;
            break;
        case STATE_FULL_RUNNING:
        case STATE_FULL_STOPPED:
        case STATE_CUTTING:   /* CUTTING 可能来自 FULL 的 CONTINUE */
            mode = MODE_FULL;
            break;
        case STATE_ESTOP:
            motor_st = MOTOR_ESTOP;
            break;
        default:
            break;
    }

    Protocol_SendStatusReport(mode, PROC_CUT_HEAD, motor_st);
}

/* ────────────────────────────────────────────────────────────────────────
 * 获取电机状态
 * ──────────────────────────────────────────────────────────────────────── */
static uint8_t get_motor_state(void)
{
    if (system_state == STATE_ESTOP)  return MOTOR_ESTOP;
    if (Stepper_IsRunning(&stepper57) || Stepper_IsRunning(&stepper86))
        return MOTOR_RUNNING;
    return MOTOR_IDLE;
}

/* ────────────────────────────────────────────────────────────────────────
 * 急停
 *   立即停止所有电机，关闭使能，进入锁止
 * ──────────────────────────────────────────────────────────────────────── */
void Emergency_Stop(void)
{
    Stepper_Stop(&stepper57);
    Stepper_Stop(&stepper86);
    DCMotor_EmergencyStop(&dcMotor1);
    DCMotor_EmergencyStop(&dcMotor2);

    motor_busy = false;
    system_state = STATE_ESTOP;
}

/* ────────────────────────────────────────────────────────────────────────
 * 0x0B SET_DC1 — 调试：设置直流电机1转速
 * ──────────────────────────────────────────────────────────────────────── */
void Handle_SetDC1(int8_t speed)
{
    DCMotor_SetSpeed(&dcMotor1, speed);
    Protocol_SendAckDone();
}

/* ────────────────────────────────────────────────────────────────────────
 * 0x0C SET_DC2 — 调试：设置直流电机2转速
 * ──────────────────────────────────────────────────────────────────────── */
void Handle_SetDC2(int8_t speed)
{
    DCMotor_SetSpeed(&dcMotor2, speed);
    Protocol_SendAckDone();
}

/* ────────────────────────────────────────────────────────────────────────
 * 0x0D TEST_STEP57 — 调试：57 步进电机
 * ──────────────────────────────────────────────────────────────────────── */
void Handle_TestStep57(int32_t steps, uint16_t rpm)
{
    Stepper_SetSpeed(&stepper57, rpm ? rpm : 60);
    Stepper_StartMove(&stepper57, steps);
    Stepper_WaitDone(&stepper57, 120000);
    Protocol_SendAckDone();
}

/* ────────────────────────────────────────────────────────────────────────
 * 0x0E TEST_STEP86 — 调试：86 步进电机
 * ──────────────────────────────────────────────────────────────────────── */
void Handle_TestStep86(int32_t steps, uint16_t rpm)
{
    Stepper_SetSpeed(&stepper86, rpm ? rpm : 60);
    Stepper_StartMove(&stepper86, steps);
    Stepper_WaitDone(&stepper86, 120000);
    Protocol_SendAckDone();
}

/* USER CODE END 4 */

/**
  * @brief  This function is executed in case of error occurrence.
  * @retval None
  */
void Error_Handler(void)
{
  __disable_irq();
  while (1)
  {
  }
}
#ifdef USE_FULL_ASSERT
void assert_failed(uint8_t *file, uint32_t line)
{
}
#endif /* USE_FULL_ASSERT */
