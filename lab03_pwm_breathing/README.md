# 实验3：TIM10 PWM 调光与按键控制呼吸灯

## 1. 这是什么

这是一个**完整的 Keil MDK 工程**，不是网页演示。工程由用户已有的 `0602_MatrixKey`
工程复制而来，保留了 STM32F407ZET6 的 HAL 启动文件、时钟树和工程配置，只替换了
`Core/Src/main.c`、`Core/Inc/main.h`、`Core/Src/stm32f4xx_it.c`。

- 开发板：星火 STM32F407ZET6
- 编译环境：Keil MDK 5（ARM Compiler 6 / C99）
- 工程文件：`firmware/MDK-ARM/lab03_pwm_breathing.uvprojx`
- 下载：CMSIS-DAP / SWD，下载前确认器件为 STM32F407ZET6

## 2. 硬件连接

| 功能 | 引脚 | 配置 |
|---|---|---|
| LED7 / PWM 输出 | PF6 | TIM10_CH1，AF3，低电平点亮 |
| 按键 K1 | PE0 | 上拉输入，下降沿 EXTI0 |
| 1 ms 节拍 | TIM6 | 内部时钟，无引脚 |

> PF6 同时是板载 LED7。工程里 `gpio.c` 先把它配成普通输出，`main.c` 的
> `Pwm_Init()` 随后把它重配为 AF3；上电后由 TIM10 硬件输出 PWM。

## 3. 关键配置

- 系统时钟：HSE 8 MHz，PLLM=4、PLLN=168、PLLP=2 → 168 MHz；
  APB1=42 MHz，APB2=84 MHz，定时器时钟 APB2=168 MHz。
- TIM10：`PSC=20`，`ARR=799` → 168 MHz / 21 / 800 = **10 kHz**。
- PWM 模式 1，通道 1 低极性；`CCR1=0` 全高（灯灭），`CCR1=800` 全低（最亮）。
- TIM6：`PSC=83`，`ARR=999` → 1 kHz 更新中断，作为 1 ms 应用节拍。
- K1：EXTI0 下降沿置位，主循环延时 20 ms 再确认 PE0 仍为低，完成软件消抖。

## 4. 三个模式

| 模式 | 行为 |
|---|---|
| 0 常亮 | CCR1 固定 800 |
| 1 闪烁 | 每 500 ms 在 800 / 0 之间切换 |
| 2 呼吸 | 每 5 ms 更新一次 CCR1，步长 4；0→800 约 1 s，完整周期约 2 s |

按一次 K1 循环切换“常亮 → 闪烁 → 呼吸 → 常亮”。按住不放不会连续切换。

把 `main.c` 里的 `BREATH_STEP` 从 `4U` 改成 `2U`，呼吸周期约 4 s，可用于对比。

## 5. 编译与下载

1. 双击 `firmware/MDK-ARM/lab03_pwm_breathing.uvprojx`。
2. `Project → Rebuild all target files`。
3. 确认 0 Error；下载到开发板，退出调试后再观察 LED7。
4. 现象：上电常亮；按 K1 进入 500 ms 闪烁；再按进入呼吸；再按回常亮。

## 6. 验收要点

- 示波器/逻辑分析仪测 PF6：频率应为 10 kHz；呼吸时低电平占空比连续变化。
- 万用表或肉眼观察 LED7：常亮、闪烁、呼吸三种状态可区分。
- 按键响应无明显抖动，长按不连发。
- 若 LED 亮度变化方向相反，检查 `TIM10->CCER` 的 `TIM_CCER_CC1P` 极性位。

## 7. 已知边界

- 本工程只控制 LED7/PF6，不实现实验4的 DHT11、USART1、LCD 和数码管。
- 若你的板子 LED7 不是 PF6，请同时修改 `main.h` 的 `LED7_Pin` 和
  `main.c` 的 `Pwm_Init()` 中的 GPIO/AF 配置。
- 工程未包含 `.axf/.hex/Objects/Listings` 等构建产物，首次打开需要自己编译。
- 未附 `.ioc`：PF6/TIM10/EXTI0/TIM6 的配置都在 `main.c` 里用寄存器完成，
  原有 `.ioc` 是实验2的矩阵键盘配置，保留会误导，所以不放进本工程。
