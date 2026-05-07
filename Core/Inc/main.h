/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.h
  * @brief          : Header for main.c file.
  *                   This file contains the common defines of the application.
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

/* Define to prevent recursive inclusion -------------------------------------*/
#ifndef __MAIN_H
#define __MAIN_H

#ifdef __cplusplus
extern "C" {
#endif

/* Includes ------------------------------------------------------------------*/
#include "stm32f1xx_hal.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */

/* USER CODE END Includes */

/* Exported types ------------------------------------------------------------*/
/* USER CODE BEGIN ET */

/* USER CODE END ET */

/* Exported constants --------------------------------------------------------*/
/* USER CODE BEGIN EC */

/* USER CODE END EC */

/* Exported macro ------------------------------------------------------------*/
/* USER CODE BEGIN EM */

/* USER CODE END EM */

/* Exported functions prototypes ---------------------------------------------*/
void Error_Handler(void);

/* USER CODE BEGIN EFP */

/* USER CODE END EFP */

/* Private defines -----------------------------------------------------------*/
#define motor57_Pin GPIO_PIN_0
#define motor57_GPIO_Port GPIOA
#define step1_dir_Pin GPIO_PIN_1
#define step1_dir_GPIO_Port GPIOA
#define STEP1_ENA_Pin GPIO_PIN_2
#define STEP1_ENA_GPIO_Port GPIOA
#define motor86_Pin GPIO_PIN_6
#define motor86_GPIO_Port GPIOA
#define STEP2_DIR_Pin GPIO_PIN_7
#define STEP2_DIR_GPIO_Port GPIOA
#define STEP2_ENA_Pin GPIO_PIN_0
#define STEP2_ENA_GPIO_Port GPIOB
#define DC2_INA_Pin GPIO_PIN_10
#define DC2_INA_GPIO_Port GPIOB
#define DC2_INB_Pin GPIO_PIN_11
#define DC2_INB_GPIO_Port GPIOB
#define motor_Dc1_Pin GPIO_PIN_12
#define motor_Dc1_GPIO_Port GPIOD
#define Dc2_Pin GPIO_PIN_13
#define Dc2_GPIO_Port GPIOD
#define DC1_INA_Pin GPIO_PIN_8
#define DC1_INA_GPIO_Port GPIOB
#define DC2_INBB9_Pin GPIO_PIN_9
#define DC2_INBB9_GPIO_Port GPIOB

/* USER CODE BEGIN Private defines */

/* USER CODE END Private defines */

#ifdef __cplusplus
}
#endif

#endif /* __MAIN_H */
