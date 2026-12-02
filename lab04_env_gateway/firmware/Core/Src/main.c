/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.c
  * @brief          : Lab 4 - DHT11 + USART1 text protocol + 7-byte time sync
  *
  * Hardware assumed (change the macros in main.h to match the board):
  *   USART1: PA9 (TX, AF7), PA10 (RX, AF7), 115200 8N1
  *   DHT11 : DHT11_Pin / DHT11_GPIO_Port  (default PG9, PLACEHOLDER)
  *   K1/K2 : PE0 / PE1, falling-edge EXTI, +1 minute / +1 hour
  *   TIM6  : 1 ms application tick and software clock
  *
  * Protocol (ASCII lines, CRLF):
  *   ENV,<seq>,<temp_c>,<humi_rh>,<uptime_ms>
  *   ERR,<seq>,<code>,<detail>
  *   ACK,<cmd>,<result>
  *   TIME,<yyyy-mm-dd>,<hh:mm:ss>,<source>
  * Downlink: 8 x 0xFF probe, then 7 bytes:
  *   year-2000, month, day, hour, minute, second, XOR of first six
  *
  * NOTE: LCD / TIM7 digital-tube display are NOT in this project because the
  * original board drivers and pin map were not provided. LocalUI_* are weak
  * hooks; add the previous LCD/TIM7 driver here if you have it.
  ******************************************************************************
  */
/* USER CODE END Header */

#include "main.h"
#include "gpio.h"
#include <stdio.h>
#include <stdarg.h>
#include <string.h>

/* Private define ------------------------------------------------------------*/
#define SAMPLE_PERIOD_MS      2000U
#define BOOT_WAIT_MS          1000U
#define KEY_DEBOUNCE_MS       20U
#define RX_IDLE_MS            20U
#define TIME_PERIOD_MS        10000U
#define PROBE_BYTES           8U
#define TIME_FRAME_LEN        7U

/* Private typedef -----------------------------------------------------------*/
typedef struct
{
  uint16_t year;
  uint8_t  month;
  uint8_t  day;
  uint8_t  hour;
  uint8_t  minute;
  uint8_t  second;
  uint16_t ms;
} SoftTime;

/* Private variables ---------------------------------------------------------*/
static volatile uint32_t s_tick_ms;
static volatile uint32_t s_boot_tick;
static volatile uint32_t s_last_sample;
static volatile uint32_t s_last_time_tx;
static uint16_t s_seq;

static volatile uint8_t  s_rx_buf[TIME_FRAME_LEN];
static volatile uint8_t  s_rx_len;
static volatile uint8_t  s_ff_count;
static volatile uint32_t s_last_rx_tick;
static volatile uint8_t  s_probe_ready;
static volatile uint8_t  s_frame_ready;
static volatile uint8_t  s_frame[TIME_FRAME_LEN];

static volatile uint8_t  s_key1_pending;
static volatile uint32_t s_key1_tick;
static volatile uint8_t  s_key2_pending;
static volatile uint32_t s_key2_tick;

static SoftTime s_time;
static uint8_t  s_temp_c = 0U;
static uint8_t  s_humi_rh = 0U;
static uint8_t  s_have_sample = 0U;
static uint8_t  s_sensor_error = 0U;

/* Private function prototypes -----------------------------------------------*/
void SystemClock_Config(void);
static void DWT_Init(void);
static void Delay_Us(uint32_t us);
static void Uart_Init(void);
static void Uart_SendChar(char c);
static void Uart_SendString(const char *s);
static void Uart_Printf(const char *fmt, ...);
static void DHT_Init(void);
static void DHT_SetMode(uint32_t mode);
static uint8_t DHT_WaitLevel(uint8_t level, uint32_t timeout_us);
static uint8_t DHT_Read(uint8_t *temp_c, uint8_t *humi_rh);
static void Tick_Init(void);
static void Key_Init(void);
static uint8_t Time_IsLeap(uint16_t year);
static uint8_t Time_DaysInMonth(uint16_t year, uint8_t month);
static uint8_t Time_IsValid(uint16_t year, uint8_t month, uint8_t day,
                            uint8_t hour, uint8_t minute, uint8_t second);
static void Time_Set(uint16_t year, uint8_t month, uint8_t day,
                     uint8_t hour, uint8_t minute, uint8_t second);
static void Time_Add1ms(void);
static void Time_Adjust(int32_t minutes);
static void Time_Format(char *buf, size_t len);
static void SendTime(const char *source);
static void HandleTimeFrame(const uint8_t *f);
void LocalUI_Init(void);
void LocalUI_Update(void);

/* Interrupt entry points, called from stm32f4xx_it.c ------------------------*/
void App_OnTick(void)
{
  s_tick_ms++;
  Time_Add1ms();
}

void App_OnKey1(void)
{
  s_key1_pending = 1U;
  s_key1_tick = s_tick_ms;
}

void App_OnKey2(void)
{
  s_key2_pending = 1U;
  s_key2_tick = s_tick_ms;
}

void App_OnUsart1(void)
{
  uint8_t b;

  if ((USART1->SR & USART_SR_RXNE) == 0U)
  {
    return;
  }

  b = (uint8_t)(USART1->DR & 0xFFU);
  s_last_rx_tick = s_tick_ms;

  /* 0xFF is not a legal first byte (year-2000 is 0..99). Only a run of 8
     0xFF bytes at a frame boundary is treated as a probe. */
  if (b == 0xFFU && s_rx_len == 0U)
  {
    if (s_ff_count < 0xFFU)
    {
      s_ff_count++;
    }
    if (s_ff_count >= PROBE_BYTES)
    {
      s_ff_count = 0U;
      s_probe_ready = 1U;
    }
    return;
  }

  s_ff_count = 0U;

  if (s_rx_len < TIME_FRAME_LEN)
  {
    s_rx_buf[s_rx_len] = b;
    s_rx_len++;

    if (s_rx_len == TIME_FRAME_LEN)
    {
      uint8_t i;
      for (i = 0U; i < TIME_FRAME_LEN; i++)
      {
        s_frame[i] = s_rx_buf[i];
      }
      s_rx_len = 0U;
      s_frame_ready = 1U;
    }
  }
}

/* Private user code ---------------------------------------------------------*/
__weak void LocalUI_Init(void)
{
}

__weak void LocalUI_Update(void)
{
}

static void DWT_Init(void)
{
  CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
  DWT->CYCCNT = 0U;
  DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
}

static void Delay_Us(uint32_t us)
{
  uint32_t start = DWT->CYCCNT;
  uint32_t ticks = us * (SystemCoreClock / 1000000U);

  while ((uint32_t)(DWT->CYCCNT - start) < ticks)
  {
  }
}

static void Uart_SendChar(char c)
{
  while ((USART1->SR & USART_SR_TXE) == 0U)
  {
  }
  USART1->DR = (uint32_t)(uint8_t)c;
}

static void Uart_SendString(const char *s)
{
  while (*s != '\0')
  {
    Uart_SendChar(*s);
    s++;
  }
}

static void Uart_Printf(const char *fmt, ...)
{
  char buf[128];
  va_list ap;

  va_start(ap, fmt);
  (void)vsnprintf(buf, sizeof(buf), fmt, ap);
  va_end(ap);
  Uart_SendString(buf);
}

static void Uart_Init(void)
{
  GPIO_InitTypeDef gpio = {0};

  __HAL_RCC_GPIOA_CLK_ENABLE();
  __HAL_RCC_USART1_CLK_ENABLE();

  /* PA9 = TX, PA10 = RX, both AF7 */
  gpio.Pin = GPIO_PIN_9 | GPIO_PIN_10;
  gpio.Mode = GPIO_MODE_AF_PP;
  gpio.Pull = GPIO_PULLUP;
  gpio.Speed = GPIO_SPEED_FREQ_VERY_HIGH;
  gpio.Alternate = GPIO_AF7_USART1;
  HAL_GPIO_Init(GPIOA, &gpio);

  /* 84 MHz APB2 / 115200 = 729.17 -> BRR 729 (0.02 % error) */
  USART1->BRR = 729U;
  USART1->CR1 = USART_CR1_UE | USART_CR1_TE | USART_CR1_RE | USART_CR1_RXNEIE;
  USART1->CR2 = 0U;
  USART1->CR3 = 0U;

  HAL_NVIC_SetPriority(USART1_IRQn, 2U, 0U);
  HAL_NVIC_EnableIRQ(USART1_IRQn);
}

static void DHT_Init(void)
{
  __HAL_RCC_GPIOG_CLK_ENABLE();
  DHT_SetMode(GPIO_MODE_INPUT);
}

static void DHT_SetMode(uint32_t mode)
{
  GPIO_InitTypeDef gpio = {0};

  gpio.Pin = DHT11_Pin;
  gpio.Mode = mode;
  gpio.Pull = GPIO_PULLUP;
  gpio.Speed = GPIO_SPEED_FREQ_HIGH;
  HAL_GPIO_Init(DHT11_GPIO_Port, &gpio);
}

static uint8_t DHT_WaitLevel(uint8_t level, uint32_t timeout_us)
{
  uint32_t start = DWT->CYCCNT;
  uint32_t limit = timeout_us * (SystemCoreClock / 1000000U);

  while ((uint8_t)HAL_GPIO_ReadPin(DHT11_GPIO_Port, DHT11_Pin) == level)
  {
    if ((uint32_t)(DWT->CYCCNT - start) > limit)
    {
      return 1U;  /* timeout */
    }
  }
  return 0U;
}

static uint8_t DHT_Read(uint8_t *temp_c, uint8_t *humi_rh)
{
  uint8_t data[5] = {0};
  uint8_t i;

  /* MCU start signal: low >= 18 ms, then release and wait 20-40 us. */
  DHT_SetMode(GPIO_MODE_OUTPUT_OD);
  HAL_GPIO_WritePin(DHT11_GPIO_Port, DHT11_Pin, GPIO_PIN_RESET);
  HAL_Delay(18U);
  HAL_GPIO_WritePin(DHT11_GPIO_Port, DHT11_Pin, GPIO_PIN_SET);
  Delay_Us(30U);
  DHT_SetMode(GPIO_MODE_INPUT);

  /* DHT11 response: 80 us low, 80 us high. */
  if (DHT_WaitLevel(0U, 100U) != 0U)
  {
    return 0U;
  }
  if (DHT_WaitLevel(1U, 100U) != 0U)
  {
    return 0U;
  }

  for (i = 0U; i < 40U; i++)
  {
    uint32_t t0;
    uint32_t width;

    if (DHT_WaitLevel(0U, 80U) != 0U)
    {
      return 0U;
    }

    t0 = DWT->CYCCNT;
    if (DHT_WaitLevel(1U, 120U) != 0U)
    {
      return 0U;
    }
    width = (uint32_t)(DWT->CYCCNT - t0);

    data[i / 8U] <<= 1;
    /* 26-28 us high = 0, 70 us high = 1; threshold 50 us. */
    if (width > (50U * (SystemCoreClock / 1000000U)))
    {
      data[i / 8U] |= 1U;
    }
  }

  if ((uint8_t)(data[0] + data[1] + data[2] + data[3]) != data[4])
  {
    return 0U;
  }

  *humi_rh = data[0];
  *temp_c = data[2];
  return 1U;
}

static void Tick_Init(void)
{
  __HAL_RCC_TIM6_CLK_ENABLE();

  TIM6->PSC = 83U;                 /* 84 MHz / 84 = 1 MHz */
  TIM6->ARR = 999U;                /* 1 kHz -> 1 ms */
  TIM6->EGR = TIM_EGR_UG;
  TIM6->SR = 0U;
  TIM6->DIER = TIM_DIER_UIE;
  TIM6->CR1 = TIM_CR1_CEN;

  HAL_NVIC_SetPriority(TIM6_DAC_IRQn, 1U, 0U);
  HAL_NVIC_EnableIRQ(TIM6_DAC_IRQn);
}

static void Key_Init(void)
{
  __HAL_RCC_SYSCFG_CLK_ENABLE();

  /* PE0 -> EXTI0, PE1 -> EXTI1 */
  SYSCFG->EXTICR[0] &= ~0x00FFU;
  SYSCFG->EXTICR[0] |= 0x0044U;

  EXTI->IMR |= 0x00000003U;
  EXTI->FTSR |= 0x00000003U;
  EXTI->RTSR &= ~0x00000003U;
  EXTI->PR = 0x00000003U;

  HAL_NVIC_SetPriority(EXTI0_IRQn, 2U, 0U);
  HAL_NVIC_EnableIRQ(EXTI0_IRQn);
  HAL_NVIC_SetPriority(EXTI1_IRQn, 2U, 0U);
  HAL_NVIC_EnableIRQ(EXTI1_IRQn);
}

static uint8_t Time_IsLeap(uint16_t year)
{
  return (uint8_t)(((year % 4U) == 0U && (year % 100U) != 0U) ||
                   ((year % 400U) == 0U));
}

static uint8_t Time_DaysInMonth(uint16_t year, uint8_t month)
{
  static const uint8_t days[12] =
      {31U, 28U, 31U, 30U, 31U, 30U, 31U, 31U, 30U, 31U, 30U, 31U};

  if (month < 1U || month > 12U)
  {
    return 0U;
  }
  if (month == 2U && Time_IsLeap(year) != 0U)
  {
    return 29U;
  }
  return days[month - 1U];
}

static uint8_t Time_IsValid(uint16_t year, uint8_t month, uint8_t day,
                            uint8_t hour, uint8_t minute, uint8_t second)
{
  if (year < 2000U || year > 2099U) return 0U;
  if (month < 1U || month > 12U) return 0U;
  if (day < 1U || day > Time_DaysInMonth(year, month)) return 0U;
  if (hour > 23U || minute > 59U || second > 59U) return 0U;
  return 1U;
}

static void Time_Set(uint16_t year, uint8_t month, uint8_t day,
                     uint8_t hour, uint8_t minute, uint8_t second)
{
  s_time.year = year;
  s_time.month = month;
  s_time.day = day;
  s_time.hour = hour;
  s_time.minute = minute;
  s_time.second = second;
  s_time.ms = 0U;
}

static void Time_Add1ms(void)
{
  s_time.ms++;
  if (s_time.ms < 1000U)
  {
    return;
  }
  s_time.ms = 0U;
  s_time.second++;
  if (s_time.second < 60U)
  {
    return;
  }
  s_time.second = 0U;
  s_time.minute++;
  if (s_time.minute < 60U)
  {
    return;
  }
  s_time.minute = 0U;
  s_time.hour++;
  if (s_time.hour < 24U)
  {
    return;
  }
  s_time.hour = 0U;
  s_time.day++;
  if (s_time.day <= Time_DaysInMonth(s_time.year, s_time.month))
  {
    return;
  }
  s_time.day = 1U;
  s_time.month++;
  if (s_time.month <= 12U)
  {
    return;
  }
  s_time.month = 1U;
  s_time.year++;
}

static void Time_Adjust(int32_t minutes)
{
  int32_t total = (int32_t)s_time.hour * 60 + (int32_t)s_time.minute + minutes;

  while (total < 0)
  {
    total += 1440;
  }
  total %= 1440;
  s_time.hour = (uint8_t)(total / 60);
  s_time.minute = (uint8_t)(total % 60);
  s_time.second = 0U;
  s_time.ms = 0U;
}

static void Time_Format(char *buf, size_t len)
{
  (void)snprintf(buf, len, "%04u-%02u-%02u,%02u:%02u:%02u",
                 (unsigned)s_time.year, (unsigned)s_time.month,
                 (unsigned)s_time.day, (unsigned)s_time.hour,
                 (unsigned)s_time.minute, (unsigned)s_time.second);
}

static void SendTime(const char *source)
{
  char t[32];

  Time_Format(t, sizeof(t));
  Uart_Printf("TIME,%s,%s\r\n", t, source);
}

static void HandleTimeFrame(const uint8_t *f)
{
  uint8_t x = 0U;
  uint8_t i;
  uint16_t year;
  uint8_t month, day, hour, minute, second;

  for (i = 0U; i < 6U; i++)
  {
    x ^= f[i];
  }

  if (x != f[6])
  {
    Uart_SendString("ACK,TIME,REJECTED_CHECKSUM\r\n");
    return;
  }

  year = (uint16_t)(2000U + f[0]);
  month = f[1];
  day = f[2];
  hour = f[3];
  minute = f[4];
  second = f[5];

  if (Time_IsValid(year, month, day, hour, minute, second) == 0U)
  {
    Uart_SendString("ACK,TIME,REJECTED_RANGE\r\n");
    return;
  }

  Time_Set(year, month, day, hour, minute, second);
  Uart_SendString("ACK,TIME,ACCEPTED\r\n");
  SendTime("SYNC");
}

int main(void)
{
  HAL_Init();
  SystemClock_Config();
  MX_GPIO_Init();

  DWT_Init();
  Uart_Init();
  DHT_Init();
  Tick_Init();
  Key_Init();
  LocalUI_Init();

  Time_Set(2026U, 1U, 1U, 0U, 0U, 0U);
  s_boot_tick = s_tick_ms;
  s_last_sample = s_tick_ms;
  s_last_time_tx = s_tick_ms;

  SendTime("BOOT");

  while (1)
  {
    uint32_t now;

    now = s_tick_ms;
    LocalUI_Update();

    /* Drop a half frame after 20 ms of line idle. */
    if (s_rx_len != 0U && (uint32_t)(now - s_last_rx_tick) > RX_IDLE_MS)
    {
      s_rx_len = 0U;
      s_ff_count = 0U;
    }

    if (s_probe_ready != 0U)
    {
      s_probe_ready = 0U;
      Uart_SendString("ACK,PROBE,READY\r\n");
    }

    if (s_frame_ready != 0U)
    {
      uint8_t f[TIME_FRAME_LEN];
      uint8_t i;

      __disable_irq();
      for (i = 0U; i < TIME_FRAME_LEN; i++)
      {
        f[i] = s_frame[i];
      }
      s_frame_ready = 0U;
      __enable_irq();

      HandleTimeFrame(f);
    }

    /* K1: +1 minute, K2: +1 hour, 20 ms level confirmation. */
    if (s_key1_pending != 0U &&
        (uint32_t)(now - s_key1_tick) >= KEY_DEBOUNCE_MS)
    {
      s_key1_pending = 0U;
      if ((GPIOE->IDR & 0x0001U) == 0U)
      {
        Time_Adjust(1);
      }
    }
    if (s_key2_pending != 0U &&
        (uint32_t)(now - s_key2_tick) >= KEY_DEBOUNCE_MS)
    {
      s_key2_pending = 0U;
      if ((GPIOE->IDR & 0x0002U) == 0U)
      {
        Time_Adjust(60);
      }
    }

    if ((uint32_t)(now - s_boot_tick) >= BOOT_WAIT_MS &&
        (uint32_t)(now - s_last_sample) >= SAMPLE_PERIOD_MS)
    {
      uint8_t t = 0U;
      uint8_t h = 0U;

      s_last_sample = now;
      s_seq = (uint16_t)((s_seq + 1U) % 10000U);

      if (DHT_Read(&t, &h) != 0U)
      {
        s_temp_c = t;
        s_humi_rh = h;
        s_have_sample = 1U;
        s_sensor_error = 0U;
        Uart_Printf("ENV,%04u,%u,%u,%lu\r\n",
                    (unsigned)s_seq, (unsigned)s_temp_c,
                    (unsigned)s_humi_rh, (unsigned long)now);
      }
      else
      {
        s_sensor_error = 1U;
        Uart_Printf("ERR,%04u,DHT_TIMEOUT,no_response\r\n",
                    (unsigned)s_seq);
      }
    }

    if ((uint32_t)(now - s_last_time_tx) >= TIME_PERIOD_MS)
    {
      s_last_time_tx = now;
      SendTime("PERIODIC");
    }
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
