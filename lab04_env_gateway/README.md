# 实验4：USART1 串口上报与手机网页监测

## 1. 这是什么

这是一个**完整的 Keil MDK 工程**，由实验3的工程复制而来，已加入：

- USART1：PA9/PA10，115200 8N1，`ENV/ERR/ACK/TIME` 文本协议；
- 7 字节无帧头时间帧接收：8 个 `0xFF` 探测恢复组包边界；
- DHT11 单总线读取（GPIO 位操作 + DWT 微秒延时）；
- TIM6 1 ms 软件时钟，支持 `TIME,...,BOOT/PERIODIC/SYNC`；
- K1/K2 本地调时（+1 分钟 / +1 小时）；
- 电脑端 Python 网关和手机页面（`src/`，可选，用于实验4的 HTTP 部分）。

工程文件：`firmware/MDK-ARM/lab04_env_gateway.uvprojx`。

## 2. 必须改的地方：DHT11 引脚

现有课程资料没有给出“星火 STM32F407ZET6”板载 DHT11 的引脚，工程里默认写成：

```c
#define DHT11_Pin       GPIO_PIN_9
#define DHT11_GPIO_Port GPIOG
```

**这是占位值，不是已确认的实板引脚。** 请按你的开发板原理图/前序实验代码修改
`firmware/Core/Inc/main.h` 中的这两个宏。DHT11 数据线需要 4.7k—10k 上拉电阻
（多数板载 DHT11 已有）。

## 3. 硬件连接

| 功能 | 引脚 | 配置 |
|---|---|---|
| USART1 TX | PA9 | AF7，115200 8N1 |
| USART1 RX | PA10 | AF7，上拉 |
| DHT11 DATA | 默认 PG9 | 开漏输出/上拉输入切换，需按实板修改 |
| K1 | PE0 | 上拉输入，EXTI0，+1 分钟 |
| K2 | PE1 | 上拉输入，EXTI1，+1 小时 |
| 软件时钟 | TIM6 | 1 ms 更新中断 |

## 4. 串口协议

每行以 `\r\n` 结束，字段用英文逗号分隔：

```text
ENV,0042,24,48,128450
ERR,0043,DHT_TIMEOUT,no_response
ACK,PROBE,READY
ACK,TIME,ACCEPTED
ACK,TIME,REJECTED_CHECKSUM
ACK,TIME,REJECTED_RANGE
TIME,2026-12-02,15:21:05,BOOT
TIME,2026-12-02,15:21:05,PERIODIC
TIME,2026-12-02,15:21:05,SYNC
```

- `ENV`：一次有效采样；`seq` 0000—9999 循环；温度/湿度是 DHT11 的整数分辨率。
- `ERR`：失败只报错，不产生 ENV，不覆盖上一组有效值。
- `ACK`：只表示“收到并处理到某一步”，不是最终成功。
- `TIME`：设备当前日期时间回读；只有 `source=SYNC` 且与电脑请求匹配才算校时成功。

下行 7 字节（无帧头、无长度、无序号）：

```text
年-2000, 月, 日, 时, 分, 秒, XOR(前 6 字节)
2026-12-02 15:21:05 -> 1A 0C 02 0F 15 05 0B
```

校时流程：

1. 上位机连续发 8 个 `0xFF`；
2. 设备在帧边界连续收到 8 个 `0xFF`，清空接收缓冲，回 `ACK,PROBE,READY`；
3. 上位机发 7 字节；
4. 设备校验长度/异或/日期范围；非法回 `ACK,TIME,REJECTED_*` 且不改时钟；
5. 合法则写入软件时钟，回 `ACK,TIME,ACCEPTED`，再回 `TIME,...,SYNC`。

## 5. 编译与下载

1. 双击 `firmware/MDK-ARM/lab04_env_gateway.uvprojx`。
2. `Project → Rebuild all target files`，确认 0 Error。
3. 下载后打开串口助手：115200、8N1、无流控，勾选“加时间戳/自动换行”。
4. 上电约 1 s 后应看到 `TIME,...,BOOT`，之后每 2 s 一条 `ENV` 或 `ERR`。

## 6. 电脑端网关（可选）

`src/` 里是实验4的 Python 网关、手机页面和 unittest，用于把串口数据变成 HTTP：

```bat
cd lab04_env_gateway
pip install -r requirements.txt
python src\exp4_gateway.py --port COM5 --baud 115200 --host 0.0.0.0 --http-port 8765
```

没有开发板时可用模拟模式看页面：

```bat
python src\exp4_gateway.py --simulate --seed-history --http-port 8765
```

然后浏览器打开 `http://127.0.0.1:8765`。手机访问时用电脑局域网 IP:8765，
并确保手机和电脑在同一热点、Windows 防火墙放行 8765（仅专用网络）。

## 7. 已知边界（必须如实说明）

1. **DHT11 引脚是占位值**，未在实板核对；不改宏就下载，`ENV` 很可能一直是 `ERR`。
2. **LCD 日期时间、TIM7 数码管扫描没有合并进本工程**：用户提供的前序工程只有
   实验1/2，没有 LCD/TIM7 的驱动和引脚定义。`main.c` 中保留了 `LocalUI_Init()` /
   `LocalUI_Update()` 两个弱函数钩子，有前序驱动时可在这里接入。
3. 没有 RTC：复位后日期回到 2026-01-01，日期不自动跨日、断电不保持，这是任务书
   允许的基础版边界。
4. 本工程的 `main.c` / `stm32f4xx_it.c` 已用 ARM Compiler 6 做过单文件语法编译；
   完整 Keil 工程的链接/下载请在装有 Keil 和 STM32F4 设备包的电脑上完成。
5. 报告中的实板验收项（T1、T2、T4、T7、T8、T9、T10）仍应逐项补做，不能拿
   模拟结果代替。
6. 未附 `.ioc`：USART1、DHT11、TIM6、EXTI 的配置都在 `main.c` 里用寄存器/HAL
   直接完成；原有 `.ioc` 是实验2的矩阵键盘配置，保留会误导。
