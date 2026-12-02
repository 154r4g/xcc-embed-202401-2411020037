/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.c
  * @brief          : Lab 3 - TIM10 PWM breathing / blink / steady on PF6 (LED7)
  *
  * Hardware:
  *   PF6  -> TIM10_CH1, AF3, low-active LED7
  *   PE0  -> K1, pulled-up input, falling edge EXTI0
  *   TIM6 -> 1 ms application tick
  *
  * PWM: APB2 timer clock 168 MHz, PSC=20, ARR=799 -> 10 kHz
  *      CCR1=0   -> LED off (output always high)
  *      CCR1=800 -> LED full brightness (output always low)
  ******************************************************************************
  */
/* USER CODE END Header */

#include "main.h"
#include "gpio.h"

/* Private define ------------------------------------------------------------*/
#define PWM_MAX              800U
#define BREATH_STEP          4U
#define BREATH_UPDATE_MS     5U
#define BLINK_HALF_MS        500U
#define KEY_DEBOUNCE_MS      20U

/* Private typedef -----------------------------------------------------------*/
typedef enum
{
  MODE_STEADY = 0,
  MODE_BLINK  = 1,
  MODE_BREATH = 2
} LedMode;

/* Private variables ---------------------------------------------------------*/
static volatile uint32_t s_tick_ms;
static volatile uint8_t  s_key_pending;
static volatile uint32_t s_key_tick;

static LedMode  s_mode;
static int32_t  s_ccr;
static int8_t   s_dir;
static uint8_t  s_blink_on;
static uint32_t s_blink_acc;
static uint32_t s_breath_acc;

/* Private function prototypes -----------------------------------------------*/
void SystemClock_Config(void);
static void Pwm_Init(void);
static void Key_Init(void);
static void Tick_Init(void);
static void Led_Apply(uint16_t ccr);
static void Mode_Set(LedMode mode);
static void Mode_Next(void);
static void Led_Update(void);

/* Interrupt entry points, called from stm32f4xx_it.c ------------------------*/
void App_OnTick(void)
{
  s_tick_ms++;
}

void App_OnExti(void)
{
  s_key_pending = 1U;
  s_key_tick = s_tick_ms;
}

/* Private user code ---------------------------------------------------------*/
static void Led_Apply(uint16_t ccr)
{
  if (ccr > PWM_MAX)
  {
    ccr = PWM_MAX;
  }
  TIM10->CCR1 = ccr;
}

static void Mode_Set(LedMode mode)
{
  s_mode = mode;
  s_blink_acc = s_tick_ms;
  s_breath_acc = s_tick_ms;

  switch (mode)
  {
    case MODE_STEADY:
      s_ccr = (int32_t)PWM_MAX;
      s_dir = 0;
      break;

    case MODE_BLINK:
      s_blink_on = 1U;
      s_ccr = (int32_t)PWM_MAX;
      s_dir = 0;
      break;

    case MODE_BREATH:
    default:
      s_ccr = 0;
      s_dir = 1;
      break;
  }
  Led_Apply((uint16_t)s_ccr);
}

static void Mode_Next(void)
{
  if (s_mode == MODE_STEADY)
  {
    Mode_Set(MODE_BLINK);
  }
  else if (s_mode == MODE_BLINK)
  {
    Mode_Set(MODE_BREATH);
  }
  else
  {
    Mode_Set(MODE_STEADY);
  }
}

static void Led_Update(void)
{
  if (s_mode == MODE_BLINK)
  {
    if ((uint32_t)(s_tick_ms - s_blink_acc) >= BLINK_HALF_MS)
    {
      s_blink_acc = s_tick_ms;
      s_blink_on = (uint8_t)!s_blink_on;
      s_ccr = s_blink_on ? (int32_t)PWM_MAX : 0;
      Led_Apply((uint16_t)s_ccr);
    }
  }
  else if (s_mode == MODE_BREATH)
  {
    if ((uint32_t)(s_tick_ms - s_breath_acc) >= BREATH_UPDATE_MS)
    {
      s_breath_acc = s_tick_ms;
      s_ccr += (int32_t)s_dir * (int32_t)BREATH_STEP;

      if (s_ccr >= (int32_t)PWM_MAX)
      {
        s_ccr = (int32_t)PWM_MAX;
        s_dir = -1;
      }
      else if (s_ccr <= 0)
      {
        s_ccr = 0;
        s_dir = 1;
      }
      Led_Apply((uint16_t)s_ccr);
    }
  }
}

static void Pwm_Init(void)
{
  /* PF6 -> AF3 (TIM10_CH1).  MX_GPIO_Init() configured it as an output first;
     re-program MODER/AFR here, after that call. */
  GPIOF->AFR[0] &= ~(0xFU << 24);
  GPIOF->AFR[0] |=  (0x3U << 24);
  GPIOF->MODER &= ~(0x3U << 12);
  GPIOF->MODER |=  (0x2U << 12);
  GPIOF->OSPEEDR |= (0x3U << 12);

  __HAL_RCC_TIM10_CLK_ENABLE();

  TIM10->PSC   = 20U;                 /* 168 MHz / 21 = 8 MHz  */
  TIM10->ARR   = PWM_MAX - 1U;        /* 8 MHz / 800 = 10 kHz  */
  TIM10->CCR1  = PWM_MAX;

  /* PWM mode 1, preload enable */
  TIM10->CCMR1 = (6U << 4) | (1U << 3);
  /* Channel 1 enable, active low (LED is connected to 3V3 through the LED) */
  TIM10->CCER  = TIM_CCER_CC1E | TIM_CCER_CC1P;
  TIM10->EGR   = TIM_EGR_UG;
  TIM10->CR1   = TIM_CR1_ARPE | TIM_CR1_CEN;
}

static void Key_Init(void)
{
  /* PE0 is already pulled-up input from MX_GPIO_Init(). Add EXTI0. */
  __HAL_RCC_SYSCFG_CLK_ENABLE();

  SYSCFG->EXTICR[0] &= ~0x0FU;
  SYSCFG->EXTICR[0] |=  0x04U;        /* EXTI0 -> port E */

  EXTI->IMR  |= 0x00000001U;
  EXTI->FTSR |= 0x00000001U;          /* falling edge */
  EXTI->RTSR &= ~0x00000001U;
  EXTI->PR    = 0x00000001U;

  HAL_NVIC_SetPriority(EXTI0_IRQn, 2U, 0U);
  HAL_NVIC_EnableIRQ(EXTI0_IRQn);
}

static void Tick_Init(void)
{
  __HAL_RCC_TIM6_CLK_ENABLE();

  TIM6->PSC  = 83U;                   /* 84 MHz / 84 = 1 MHz */
  TIM6->ARR  = 999U;                  /* 1 MHz / 1000 = 1 kHz */
  TIM6->EGR  = TIM_EGR_UG;
  TIM6->SR   = 0U;
  TIM6->DIER = TIM_DIER_UIE;
  TIM6->CR1  = TIM_CR1_CEN;

  HAL_NVIC_SetPriority(TIM6_DAC_IRQn, 1U, 0U);
  HAL_NVIC_EnableIRQ(TIM6_DAC_IRQn);
}

int main(void)
{
  HAL_Init();
  SystemClock_Config();
  MX_GPIO_Init();

  Pwm_Init();
  Key_Init();
  Tick_Init();

  Mode_Set(MODE_STEADY);

  while (1)
  {
    /* 20 ms software debounce after the falling edge. The EXTI only marks
       the edge; the level is confirmed here after the debounce time. */
    if (s_key_pending != 0U &&
        (uint32_t)(s_tick_ms - s_key_tick) >= KEY_DEBOUNCE_MS)
    {
      s_key_pending = 0U;
      if ((GPIOE->IDR & 0x0001U) == 0U)
      {
        Mode_Next();
      }
    }

    Led_Update();
  }
}

/**
  * @brief System Clock Configuration
  * @retval None
  */
void SystemClock_Config(void)
{
  RCC_OscInitTypeDef RCC_OscInitStruct = {0};
  RCC_ClkInitTypeDef RCC_ClkInitStruct = {0};

  __HAL_RCC_PWR_CLK_ENABLE();
  __HAL_PWR_VOLTAGESCALING_CONFIG(PWR_REGULATOR_VOLTAGE_SCALE1);

  RCC_OscInitStruct.OscillatorType = RCC_OSCILLATORTYPE_HSE;
  RCC_OscInitStruct.HSEState = RCC_HSE_ON;
  RCC_OscInitStruct.PLL.PLLState = RCC_PLL_ON;
  RCC_OscInitStruct.PLL.PLLSource = RCC_PLLSOURCE_HSE;
  RCC_OscInitStruct.PLL.PLLM = 4;
  RCC_OscInitStruct.PLL.PLLN = 168;
  RCC_OscInitStruct.PLL.PLLP = RCC_PLLP_DIV2;
  RCC_OscInitStruct.PLL.PLLQ = 4;
  if (HAL_RCC_OscConfig(&RCC_OscInitStruct) != HAL_OK)
  {
    Error_Handler();
  }

  RCC_ClkInitStruct.ClockType = RCC_CLOCKTYPE_HCLK|RCC_CLOCKTYPE_SYSCLK
                              |RCC_CLOCKTYPE_PCLK1|RCC_CLOCKTYPE_PCLK2;
  RCC_ClkInitStruct.SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK;
  RCC_ClkInitStruct.AHBCLKDivider = RCC_SYSCLK_DIV1;
  RCC_ClkInitStruct.APB1CLKDivider = RCC_HCLK_DIV4;
  RCC_ClkInitStruct.APB2CLKDivider = RCC_HCLK_DIV2;

  if (HAL_RCC_ClockConfig(&RCC_ClkInitStruct, FLASH_LATENCY_5) != HAL_OK)
  {
    Error_Handler();
  }
}

void Error_Handler(void)
{
  __disable_irq();
  while (1)
  {
  }
}
