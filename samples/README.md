# 测试样例说明

> **重要**：本目录下的三个样例是**构造的合成夹具（synthetic fixtures）**，
> 采用 `parse_eprj3.py` 当前支持的**简化记录结构**，**不是嘉立创官方导出的 `.eprj3` 工程**。
>
> 它们的用途是验证**审查逻辑、Diff 逻辑与防幻觉门禁**可复现、可断言。
> 在 S0 阶段完成"记录映射锁定"与"网表一致性交叉核验"之前，
> **不得**把这些样例当作官方格式范例，也**不得**据此判断解析器已对齐真实 `.esch2`。

## 样例清单

| 样例 | 模式 | 构造场景 | 预期结果 |
| --- | --- | --- | --- |
| `c1_mcu_board` | A / review | 官方 DRC = 0 报错，埋入 4 处功能硬伤 | 检出 4 条 `must_fix`，证据校验 100% 通过 |
| `c2_diff/v1` → `v2` | B / diff-review | 修好 CC 与 UART，但误改 FB 分压电阻、误删去耦电容 | 2 条 `issue_resolved` + 2 条 `regression_risk` |
| `c3_incomplete` | A / review | 无 PCB、缺引脚名、含未知记录类型 | `coverage=incomplete`，相关结论降级 `verify_needed` |

## C1：单版功能硬伤审查

**埋入的 4 处硬伤**

| # | 缺陷 | 证据位置 |
| --- | --- | --- |
| 1 | Type-C CC1 / CC2 悬空 | `J1.A5` / `J1.B5` → `NC_UNCONNECTED` |
| 2 | UART TX 直连 TX | 网络 `UART1_TX` = `U1.30`(TX) + `U3.2`(TX) |
| 3 | I2C 整条总线缺上拉 | `I2C_SDA` / `I2C_SCL` 成员中无电阻位号 |
| 4 | LDO EN 使能脚悬空 | `U2.4` → `NC_UNCONNECTED` |

**故意做对的部分**（用于验证不误报）：晶振 `Y1` 配了 `C1`/`C2` 起振电容；
`NRST` 有 `R1` 上拉 + `C6`；`BOOT0` 有 `R2` 下拉；`+3V3` / `+5V` 有去耦电容；
DC-DC `U4` 的 FB 分压由 `R5`/`R6` 构成；原理图与 PCB 位号完全同步。

**一键复现**

```bash
python scripts/parse_eprj3.py --project samples/c1_mcu_board --out /tmp/c1_ir.json
python scripts/render_report.py --ir /tmp/c1_ir.json \
  --findings samples/c1_mcu_board/expected_findings.json \
  --out-md /tmp/c1_report.md --out-html /tmp/c1_report.html --gate-log /tmp/c1_gate.json
```

`expected_findings.json` 是**参考标准答案**，用于 `evals/` 的召回率计算与 pytest 断言。

## C2：改版修复与误伤回归

`v1` 与 `c1_mcu_board` 内容一致。`v2` 的改动：

| 改动 | 类型 | 预期裁决 |
| --- | --- | --- |
| 新增 `R3` / `R4` 两颗独立 5.1kΩ 下拉，CC1 / CC2 分别接入 | 修复 | `issue_resolved` |
| `U3` 的 TX / RX 改为与 `U1` 交叉 | 修复 | `issue_resolved` |
| `R5` 阻值 10k → 1k（DC-DC FB 分压） | 回归 | `regression_risk` |
| 删除主控去耦电容 `C4` | 回归 | `regression_risk` |

**一键复现**

```bash
python scripts/parse_eprj3.py --project samples/c2_diff/v1 --out /tmp/v1.json
python scripts/parse_eprj3.py --project samples/c2_diff/v2 --out /tmp/v2.json
python scripts/diff_ir.py --v1 /tmp/v1.json --v2 /tmp/v2.json --out /tmp/diff.json
```

## C3：工具断连降级与缺项边界

构造三类边界：

1. **无 `.epcb2`** → `coverage.has_pcb = false`，`extra_gaps` 记录同步未验证
2. **`U6` / `U7` 缺少引脚名** → 进入 `missing_pin_name_components`，相关结论禁止盲判
3. **未知记录类型**（`bus_entry` / `design_rule_block`）→ 进入 `unknown_record_types`

**一键复现（含在线断连降级）**

```bash
python scripts/collect_from_cli.py --project samples/c3_incomplete \
  --fallback-offline --out /tmp/c3_ir.json
```

预期：`data_source = offline_eprj3_fallback`，`coverage.status = incomplete`，
报告头部显式标注缺口，**绝不编造引脚功能**。

## 自动化断言

```bash
python -m pytest tests -v
```

覆盖采集协议、IR 解析、Diff、幻觉拦截与三套样例的预期结果。
