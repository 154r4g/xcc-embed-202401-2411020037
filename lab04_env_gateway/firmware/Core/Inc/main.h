/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.h
  * @brief          : Header for main.c file.
  ******************************************************************************
  */
/* USER CODE END Header */

#ifndef __MAIN_H
#define __MAIN_H

#ifdef __cplusplus
extern "C" {
#endif

#include "stm32f4xx_hal.h"

/* Exported functions prototypes ---------------------------------------------*/
void Error_Handler(void);

/* USER CODE BEGIN EFP */
void App_OnTick(void);
void App_OnKey1(void);
void App_OnKey2(void);
void App_OnUsart1(void);
/* USER CODE END EFP */

/* Private defines -----------------------------------------------------------*/
#define K3_Pin GPIO_PIN_2
#define K3_GPIO_Port GPIOE
#define K4_Pin GPIO_PIN_3
#define K4_GPIO_Port GPIOE
#define K5_Pin GPIO_PIN_4
#define K5_GPIO_Port GPIOE
#define K6_Pin GPIO_PIN_5
#define K6_GPIO_Port GPIOE
#define K7_Pin GPIO_PIN_6
#define K7_GPIO_Port GPIOE
#define LED1_Pin GPIO_PIN_0
#define LED1_GPIO_Port GPIOF
#define LED2_Pin GPIO_PIN_1
#define LED2_GPIO_Port GPIOF
#define LED3_Pin GPIO_PIN_2
#define LED3_GPIO_Port GPIOF
#define LED4_Pin GPIO_PIN_3
#define LED4_GPIO_Port GPIOF
#define LED5_Pin GPIO_PIN_4
#define LED5_GPIO_Port GPIOF
#define LED6_Pin GPIO_PIN_5
#define LED6_GPIO_Port GPIOF
#define LED7_Pin GPIO_PIN_6
#define LED7_GPIO_Port GPIOF
#define LED8_Pin GPIO_PIN_7
#define LED8_GPIO_Port GPIOF
#define K1_Pin GPIO_PIN_0
#define K1_GPIO_Port GPIOE
#define K2_Pin GPIO_PIN_1
#define K2_GPIO_Port GPIOE

/* DHT11 data line. CHANGE these two macros to the real board pin.
   Default PG9 is only a placeholder; the 星火 F407 board pin is not documented
   in the course files available here. */
#define DHT11_Pin       GPIO_PIN_9
#define DHT11_GPIO_Port GPIOG

#ifdef __cplusplus
}
#endif

#endif /* __MAIN_H */
