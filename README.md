# 嵌入式系统实验仓库

- 姓名：陈俊熹
- 学号：2411020037
- 班级：24 电信 1 班
- 课程：嵌入式系统
- 仓库：`xcc-embed-202401-2411020037`

本仓库按课程要求把实验放在独立子文件夹中，包含**可在 Keil MDK 打开的 STM32F407ZET6
实板工程**、实验报告和现象截图。实验3、实验4的工程都从用户已有的实验2工程复制，
保留 HAL 启动文件和 Keil 配置，替换应用层源码。

## 目录

```text
xcc-embed-202401-2411020037/
├─ README.md
├─ .gitignore
├─ lab03_pwm_breathing/         实验3：TIM10 PWM 调光与按键控制呼吸灯
│  ├─ firmware/                 完整 Keil 工程（Core/Drivers/MDK-ARM）
│  │  └─ MDK-ARM/lab03_pwm_breathing.uvprojx
│  ├─ report/lab03_report.docx
│  └─ screenshots/
└─ lab04_env_gateway/           实验4：USART1 上报、电脑网关与手机网页监测
   ├─ firmware/                 完整 Keil 工程
   │  └─ MDK-ARM/lab04_env_gateway.uvprojx
   ├─ src/                      可选：Python 网关、手机页面、unittest
   ├─ report/lab04_report.docx
   └─ screenshots/
```

## 实验3：PWM 调光与按键控制呼吸灯

- 工程：`lab03_pwm_breathing/firmware/MDK-ARM/lab03_pwm_breathing.uvprojx`
- 引脚：PF6 = TIM10_CH1（AF3，低电平点亮 LED7）；PE0 = K1（EXTI0）。
- 参数：PSC=20，ARR=799，10 kHz；`CCR1` 0—800；呼吸步长 4（约 2 s）。
- 模式：常亮 → 闪烁（500 ms）→ 呼吸（约 2 s）→ 常亮，K1 循环切换。
- 详细说明见 `lab03_pwm_breathing/README.md`。

## 实验4：USART1 上报与手机网页监测

- 工程：`lab04_env_gateway/firmware/MDK-ARM/lab04_env_gateway.uvprojx`
- USART1：PA9/PA10，AF7，115200 8N1。
- 协议：`ENV/ERR/ACK/TIME` 文本行；下行 8×0xFF 探测 + 7 字节日期时间帧。
- 本地：TIM6 1 ms 软件时钟；K1/K2 +1 分钟/+1 小时。
- 电脑端：`lab04_env_gateway/src/` 的 Python 网关和页面（可选）。
- **注意**：DHT11 引脚默认 `PG9` 是占位值，必须按实板原理图修改
  `firmware/Core/Inc/main.h`；LCD/TIM7 因缺少前序驱动和引脚定义未合并，详见
  `lab04_env_gateway/README.md`。

## 打开与编译

1. 安装 Keil MDK 5、ARM Compiler 6、STM32F4xx DFP 2.17.0（或兼容版本）。
2. 双击对应 `.uvprojx`。
3. `Project → Rebuild all target files`，确认 0 Error。
4. 用 CMSIS-DAP/SWD 下载，器件选择 STM32F407ZET6。

本仓库不提交 `.axf/.hex/.elf/Objects/Listings` 等构建产物，首次打开需要自己编译。

## 关于“实板”和“模拟”

- 实验3的工程是实板 PWM 工程，不是网页演示；没有示波器时可用 LED7 亮度判断。
- 实验4的固件已经实现 USART1、DHT11 读取、7 字节校时和软件时钟；但 DHT11 引脚
  未核对、LCD/TIM7 未合并，不能宣称“全部实板验收通过”。
- `lab04_env_gateway/src/` 的 Python 网关和页面有模拟模式，页面会显示“模拟数据”；
  模拟结果不能代替 DHT11、USB 串口桥、热点和断线恢复的实测。
- 报告已把“软件模拟通过”和“待实板复核/未实测”分开标注。

## 本地验证记录

- 2026-12-02：`lab03` 的 `main.c`、`stm32f4xx_it.c` 用 ARM Compiler 6 单文件编译通过
  （`armclang -c`，C99，`USE_HAL_DRIVER`、`STM32F407xx`）。
- 2026-12-02：`lab04` 的 `main.c`、`stm32f4xx_it.c` 同样用 ARM Compiler 6 单文件编译通过。
- 2026-12-02：`lab04/src` 的 9 项 unittest 全部 PASS；`--simulate` 下页面和
  `/api/status` 正常。
- 完整 Keil 链接/下载、DHT11 实测、手机热点和断线恢复仍需在实板上补做。

## 提交到 GitHub

1. 在 GitHub 新建 Public 仓库 `xcc-embed-202401-2411020037`。
2. 把本文件夹内容放到仓库根目录（保留 `lab03_pwm_breathing/`、`lab04_env_gateway/`）。
3. 用 GitHub Desktop 提交并推送：

```text
lab03：完成 TIM10 PWM 呼吸灯实板工程与报告
lab04：完成 USART1/DHT11/校时固件、电脑网关与报告
```
