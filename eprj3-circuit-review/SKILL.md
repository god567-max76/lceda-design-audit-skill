---
name: eprj3-circuit-review
display_name: 嘉立创 EDA 电路意图与改版审查
display_name_en: JLC EDA Circuit Intent & Revision Review
description: "审查嘉立创 EDA 专业版（.eprj3）工程的电路功能意图与双版本改版回归。当用户要求检查原理图功能缺陷、审查 DRC 零报错但功能必翻车的硬伤（Type-C CC 漏下拉、UART TX-TX 直连、I2C 漏上拉、LDO EN 悬空、晶振缺起振电容）、对比 V1/V2 改版差异、或需要电路语义审查报告时使用。不适用于 SPICE/热/电磁仿真、PCB 走线拓扑计算、安规与 EMC 认证判定、器件选型比价。"
description_zh: "审查嘉立创 EDA 专业版（.eprj3）工程的电路功能意图与双版本改版回归。覆盖 DRC 零报错但功能必翻车的 6 大电路域硬伤检出，以及 V1→V2 改版的修复确认与误伤回归拦截。不做仿真、不做 PCB 走线拓扑计算、不做安规与 EMC 判定、不含器件比价。"
description_en: "Reviews JLC EDA professional-edition (.eprj3) projects for circuit functional intent and two-version revision regressions. Covers detection of six categories of functional defects that DRC never reports, plus fix confirmation and regression interception for V1 to V2 revisions. Excludes SPICE, thermal and EMC simulation, PCB routing topology, safety certification, and part pricing."
examples_zh:
  - "审查这个 .eprj3 工程的电路功能硬伤"
  - "对比 v1 和 v2 两个版本，拦截改版引入的回归"
  - "官方 DRC 零报错，帮我看看板子为什么上电不工作"
examples_en:
  - "Review this .eprj3 project for functional circuit defects"
  - "Diff v1 against v2 and intercept revision regressions"
  - "DRC reports zero errors but the board does not power up, find out why"
version: 1.0.0
author: "项目研发决策组"
agent_created: true
license: MIT
---

# eprj3-circuit-review

挂在 AI Agent 身上的**电路语义审查官**。专抓"官方 DRC 零报错、但上电必然翻车"的功能硬伤，
以及改版时"修一处、坏一处"的新增回归。

## 何时使用

- 审查单个 `.eprj3` 工程的电路功能意图（模式 A / `review`）
- 对比 V1 与 V2 两个版本，验证旧缺陷是否修复、拦截新增回归（模式 B / `diff-review`）
- 用户说"DRC 全绿但板子不工作""帮我看看原理图有没有功能问题""改版后会不会改坏"

## 何时不要使用

- 要求 SPICE / 热 / 电磁仿真 → 超出范围，明确拒绝
- 要求 PCB 走线拓扑计算、阻抗匹配、EMC / 安规 / 浪涌等级判定 → 超出范围
- 要求器件选型、料号比价、优惠券 → 超出范围
- 只有 PCB 没有原理图 → 无法重建网表，报告 `incomplete`

## 执行步骤

### 1. 锁定模式与数据通道

| 情况 | 模式 | 通道 |
| --- | --- | --- |
| 单个工程、桌面客户端在运行 | `review` | 通道一（官方 CLI / MCP） |
| 单个工程、无客户端 / CI | `review` | 通道二（`.eprj3` 离线解析） |
| 两个版本对比 | `diff-review` | 通道二（各解析一次） |

### 2. 采集 → `circuit_ir.json`

```bash
# 通道一（在线优先，失败自动降级）
python scripts/collect_from_cli.py --out ir.json --project <dir> --fallback-offline

# 通道二（离线 / Diff / CI）
python scripts/parse_eprj3.py --project <dir> --out ir.json
```

采集铁律见 `references/cli_for_ai.md`。**只读不写**，不关闭编辑器会话，不调用任何 BETA 几何 API。

模式 B 额外执行：

```bash
python scripts/diff_ir.py --v1 v1_ir.json --v2 v2_ir.json --out diff.json
```

### 3. 按需加载清单

读 `ir.detected_domains`，只加载命中的清单（映射见 `references/data_contracts.md`）：

- `usb_typec` / `uart_bus` / `i2c_bus` / `spi_bus` → `references/checklist_interfaces.md`
- `mcu_core` / `crystal` → `references/checklist_mcu_core.md`
- `power_ldo` / `power_dcdc` / `protection_sync` → `references/checklist_power.md`
- 模式 B 必加 → `references/checklist_diff_regression.md`

### 4. 推理并输出 `findings.json`

逐条按清单判据推理，每条 finding 必须包含精确 `refdes`、`pins`、`nets`、`severity`、`reasoning`
（模式 B 另加 `verdict`）。字段契约见 `references/data_contracts.md`。

### 5. 过证据门禁并渲染

```bash
python scripts/render_report.py --ir ir.json --findings findings.json \
  --out-md report.md --out-html report.html --gate-log gate.json
```

退出码 3 表示有幻觉引用被拦截：修正 `findings.json` 后**最多重试 1 次**。

## 关键判据与坑

**必须降级为 `verify_needed` 的情形**

- 器件缺少引脚名（`coverage.missing_pin_name_components` 非空）→ **严禁盲判功能**
- `coverage.status == "incomplete"` → 必须显式声明缺口
- 器件端标注"内置上拉"、排针引出至外部母板
- USB-PD 协议芯片控制 CC 脚
- 阻值 / 型号变更但缺少完整设计指标

**禁止**

- 基于未提供的 Datasheet 参数做肯定性断言
- 引用 IR 中不存在的位号、引脚或网络（后置门禁会拦截）
- 把"网络里没有电阻"直接判为缺上拉——先确认该网络确实有成员引脚

**边界（零跑题）**

不做 SPICE / 热 / 电磁仿真；不调用 BETA 几何 API；不做 PCB 走线拓扑计算；
不做安规、浪涌等级或 EMC 认证判定；不掺杂电商计价与外部料号库比价。

## 验收

- `ir.json` 的 `coverage.status` 与 `data_source` 已如实标注
- 每条 finding 通过 `render_report.py` 证据校验，退出码为 0
- 报告中每条结论都能追溯到具体位号 / 引脚 / 网络
- 模式 B 的每条变更都有明确 `verdict`

## 目录

```
scripts/     collect_from_cli.py · parse_eprj3.py · diff_ir.py · render_report.py · ir_common.py
references/  cli_for_ai.md · data_contracts.md · checklist_{power,mcu_core,interfaces,diff_regression}.md
samples/     c1_mcu_board · c2_diff/{v1,v2} · c3_incomplete
tests/       pytest 自动化断言套件
evals/       多模型可复现运行记录与横向对比
```
