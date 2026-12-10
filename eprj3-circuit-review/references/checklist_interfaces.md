# 通信与接口审查清单（USB / Type-C、UART、I2C、SPI）

> 加载条件：`detected_domains` 含 `usb_typec`、`uart_bus`、`i2c_bus` 或 `spi_bus`。
> 只判断"连接关系是否成立"，不做信号完整性、阻抗匹配与协议一致性分析。

## 1. USB / Type-C

### 输入线索

Type-C 座子位号及其 `CC1` / `CC2` / `VBUS` / `D+` / `D-` / `SBU1` / `SBU2` / `GND` 引脚所连网络，以及这些网络上的电阻位号与 `value`。

### must_fix 判据

| 编号 | 缺陷 | 判定线索 | 后果 |
| --- | --- | --- | --- |
| U1 | CC1 / CC2 悬空 | CC1 或 CC2 引脚 net 为 `NC_UNCONNECTED` | 供电端不识别为受电设备，VBUS 不供电 |
| U2 | CC1 与 CC2 短接共用单电阻 | CC1 与 CC2 属同一网络，且该网络只有一颗下拉电阻 | 无法正反插识别，插入方向固定 |
| U3 | CC 下拉电阻缺失 | CC1 / CC2 所在网络成员中无电阻位号 | 同 U1 |
| U4 | D+ / D- 悬空 | D+ 或 D- 引脚 net 为 `NC_UNCONNECTED` | USB 数据不通 |
| U5 | D+ / D- 反接 | 主控侧与座子侧的 D+ / D- 交叉连接到对方网络 | 数据链路不通 |

### verify_needed 边界

- 涉及 USB-PD 协议芯片控制 CC 脚时：降级为 `verify_needed`，提示人工核对协议芯片配置。
- 下拉电阻阻值是否精确为 5.1 kΩ：仅当 `value` 明确可读且明显偏离（如 `10k`、`1k`）时报告为 `verify_needed`；`value` 缺失时不判定。
- VBUS 保护器件（TVS / 保险丝）是否齐全：只报告存在与否，不做安规、浪涌等级或 EMC 判定。

## 2. UART

### must_fix 判据

| 编号 | 缺陷 | 判定线索 | 后果 |
| --- | --- | --- | --- |
| T1 | TX 直连 TX | 同一网络上两个引脚的 `pin_name` 均为 TX / TXD | 双方都在发送，无人接收 |
| T2 | RX 直连 RX | 同一网络上两个引脚的 `pin_name` 均为 RX / RXD | 双方都在接收，无人发送 |
| T3 | UART 引脚悬空 | TX 或 RX 引脚 net 为 `NC_UNCONNECTED` | 该方向通信不通 |

正确连接为交叉：一方 TX 接另一方 RX。

### verify_needed 边界

- 引脚名为 `TX` / `RX` 但器件是排针或外部模块：无法确认对端定义时降级为 `verify_needed`。
- 引脚名缺失（仅有引脚号）：不判定方向，一律 `verify_needed`。

## 3. I2C

### must_fix 判据

| 编号 | 缺陷 | 判定线索 | 后果 |
| --- | --- | --- | --- |
| I1 | 整条总线缺上拉 | SDA 与 SCL 所在网络成员中均无电阻位号接到电源轨 | 总线无法拉高，通信完全失效 |
| I2 | SDA 或 SCL 悬空 | 对应引脚 net 为 `NC_UNCONNECTED` | 总线不通 |
| I3 | SDA 与 SCL 短接 | 两者属同一网络 | 总线锁死 |

### verify_needed 边界

- 上拉电阻阻值是否合适：不做定量判断，只报告存在 / 缺失。
- 器件端明确标注"内置上拉"：降级为 `verify_needed`。
- 排针引出至外部母板：降级为 `verify_needed`。

## 4. SPI

### must_fix 判据

| 编号 | 缺陷 | 判定线索 | 后果 |
| --- | --- | --- | --- |
| S1 | 片选悬空 | CS / NSS / CSN 引脚 net 为 `NC_UNCONNECTED` | 片选状态不确定，可能多器件同时响应 |
| S2 | 总线误短接 | MOSI 与 MISO 属同一网络，或 SCK 与数据线属同一网络 | 数据线冲突 |
| S3 | 时钟或数据线悬空 | SCK / MOSI / MISO 引脚 net 为 `NC_UNCONNECTED` | 通信不通 |

### verify_needed 边界

- 多从器件共享总线时片选是否足够：只报告各 CS 网络的连接情况。
- SPI 模式（CPOL / CPHA）：超出范围，不予置评。

## 输出要求

每条 finding 必须给出精确 `refdes`（座子 / 主控 / 上下拉电阻）、`pins`、`nets`、`severity`、`reasoning`。同一缺陷同时涉及多个位号时全部列出。

## 常见误判

- 把 `D+` / `D-` 的网络名当作方向依据：方向由两端引脚名共同决定。
- 把"网络里没有电阻"直接判为缺上拉：先确认该网络确实存在且有成员引脚。
- 缺少引脚名的器件：见 `coverage.missing_pin_name_components`，严禁盲判。
