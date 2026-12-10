[README.md](https://github.com/user-attachments/files/36143502/README.md)
# eprj3-circuit-review

**嘉立创 EDA 专业版 · AI 电路意图与改版审查 Skill**

挂在 AI Agent 身上的**电路语义审查官**。专抓"官方 DRC 零报错、但上电必然翻车"的功能硬伤，
以及改版时"修一处、坏一处"的新增回归。

`#嘉立创EDA AI生态热身赛`

---

## 目标用户与痛点

在 AI 驱动硬件开发的真实工作流中，宿主 AI Agent 通过官方工具链生成或修改电路后，
普遍面临一个死穴：**官方 DRC 显示 0 报错就以为大功告成，但电路上电根本不能工作。**

典型翻车场景：

- Type-C CC 脚漏接 5.1kΩ 下拉 → 插上不供电
- UART TX 直连 TX → 串口不通
- I2C 整条总线漏上拉 → 通信完全失效
- LDO EN 脚悬空 → 电源不启动
- 无源晶振缺起振电容 → 系统无时钟
- 二次改版时顺手改坏电源反馈电阻或删掉关键去耦电容

本 Skill 不给人类做一套繁琐的独立软件，而是**作为挂在 AI Agent 身上的专业审查 Skill**，
支撑 `Review → Fix → Diff-Review` 的自主闭环。

## 核心能力

| 能力 | 说明 |
| --- | --- |
| 数据来源官方化 | 优先经官方 `lceda-pro` CLI / MCP 只读采集运行中工程；无客户端时无缝切换 `.eprj3` 离线解析 |
| 模式 A（review） | 单工程原理图功能意图审查，专抓 DRC 不检的 6 大电路域硬伤 |
| 模式 B（diff-review） | 双版本语义 Diff 回归审查，验证旧缺陷已修 + 拦截新增回归 |
| 双保险防幻觉 | 前置输出契约 + 后置代码级证据校验，证据零幻觉率锁死 100% |
| 渐进式上下文 | `SKILL.md` < 150 行，只按 `detected_domains` 加载命中的审查清单 |

## 明确边界（零跑题）

- **不做** SPICE / 热 / 电磁仿真
- **不调用**任何 BETA 几何 API；默认不调用任何 BETA 接口
- **不做**复杂 PCB 走线拓扑计算
- **不做**安规、浪涌等级或 EMC 认证判定
- **不掺杂**任何电商计价 / 优惠券 / 外部料号库比价逻辑

## 目录结构

```
eprj3-circuit-review/
├── SKILL.md                       # Agent 编排协议（<150 行）
├── README.md                      # 本文件
├── LICENSE                        # MIT
├── scripts/
│   ├── ir_common.py               # IR 构建 / 域检测 / 证据索引（共享库）
│   ├── collect_from_cli.py        # 通道一：官方 lceda-pro CLI 只读采集
│   ├── parse_eprj3.py             # 通道二：.eprj3 离线解析（记录映射待 S0 锁定）
│   ├── diff_ir.py                 # 模式 B 对比器
│   └── render_report.py           # 后置证据校验 + Markdown / HTML 报告
├── references/
│   ├── cli_for_ai.md              # 官方 CLI 采集铁律（实机核验）
│   ├── data_contracts.md          # 三份数据契约
│   ├── checklist_power.md         # 电源（LDO / DC-DC）
│   ├── checklist_mcu_core.md      # MCU 最小系统 + 晶振
│   ├── checklist_interfaces.md    # USB/Type-C、UART、I2C、SPI
│   └── checklist_diff_regression.md  # 改版回归风险分级
├── samples/                       # C1 / C2 / C3 三个可复现样例
├── tests/                         # pytest 自动化断言套件
└── evals/                         # 多模型可复现运行记录
```

## 安装与运行

### 依赖

- Python 3.8+（脚本仅用标准库）
- `pytest`（仅测试需要）
- 嘉立创 EDA 专业版 V4.1.70+（**仅在线通道需要**，离线通道不需要）

### 一键跑通（离线，无需客户端）

```bash
# 模式 A：单工程审查
python scripts/parse_eprj3.py --project samples/c1_mcu_board --out /tmp/c1_ir.json
python scripts/render_report.py --ir /tmp/c1_ir.json \
  --findings samples/c1_mcu_board/expected_findings.json \
  --out-md /tmp/c1_report.md --out-html /tmp/c1_report.html

# 模式 B：双版本回归
python scripts/parse_eprj3.py --project samples/c2_diff/v1 --out /tmp/v1.json
python scripts/parse_eprj3.py --project samples/c2_diff/v2 --out /tmp/v2.json
python scripts/diff_ir.py --v1 /tmp/v1.json --v2 /tmp/v2.json --out /tmp/diff.json

# 自动化断言
python -m pytest tests -v
```

### 在线通道

```bash
lceda-pro doctor          # 探活
lceda-pro mode query      # 须为 offline / half_offline
lceda-pro session list    # 须有已打开的工程会话

python scripts/collect_from_cli.py --out ir.json --project <dir> --fallback-offline
```

> **PowerShell 无法捕获 `lceda-pro` 的 stdout**，请用 Git Bash / cmd / Python `subprocess` 调用。

## 目标验收表

| 官方提交与评审要求 | 本项目对应交付物 | 评委核验方式 |
| --- | --- | --- |
| GitHub 公开仓库 + 开源代码 | 本仓库（MIT 协议，标准 Skill 目录） | 访问仓库核验源码与 `SKILL.md` |
| 中文 README + 目标验收表 | 本文件 | 逐条对照 README 核验 |
| 真实连续 Commit / PR 记录 | S0–S3 按周持续迭代提交 | 核查 GitHub Commit 时间线 |
| ≥ 3 个可运行测试案例与预期结果 | `samples/` 内置 C1 / C2 / C3 + `tests/` pytest 套件 | 执行 `pytest` 与单样例一键命令 |
| 模型接入与多模型可复现记录 | `evals/model_benchmark.md` 与 `evals/runs/` | 核验评测记录与原始日志 |
| 项目演示视频（含异常与边界） | 3 分钟实录：在线采集、A+B 闭环、断连降级、incomplete 处理 | 观看视频并对照实测记录 |
| 统一活动话题标签 | README 与视频简介均保留 `#嘉立创EDA AI生态热身赛` | 页面文字与截图核验 |

## 当前状态与已知限制

| 项 | 状态 |
| --- | --- |
| IR 构建 / 域检测 / 证据门禁 | ✅ 已实现，40 项 pytest 全绿 |
| 模式 A / 模式 B 脚本链路 | ✅ 已跑通（C1 / C2 / C3） |
| 官方 CLI 采集契约 | ✅ 已在 JLCEDA Pro 4.1.126 上实机核验 |
| **`.eprj3` 记录映射** | ⚠️ **PROVISIONAL** — 样例为简化结构，须在 S0 对照真实 `.esch2` 逐字段锁定 |
| **网表一致性交叉核验** | ⬜ **未完成** — 未对齐前不得信任拓扑级结论 |
| 多模型实测 | ⬜ 未开始 |
| 演示视频 | ⬜ 未开始 |

### 必须如实说明的技术风险

1. **`SCH_Netlist.getNetlist` 已被官方标记 deprecated**，其推荐替代品
   `SCH_ManufactureData.getNetlistFile` 标记为 **beta**。本项目选择"deprecated 但非 beta"的前者，
   稳定优先。S0 需向官方确认存续期。
2. **`SCH_Drc.check` 为 beta**，因此"官方 DRC = 0 报错"对照锚点默认不采集，
   需 `--with-drc` 显式开启。
3. **`TNet` 记录不描述连接关系**，只承载网络级附加设置；连接关系须从 `TSchAttr`（`ATTR`）
   与 `TPadNetWire`（`PAD_NET`）重建。
4. 样例为**合成夹具**，不是官方导出工程。

## 许可

MIT，见 [LICENSE](LICENSE)。

未经安全审查的第三方脚本不应直接纳入本仓库。
