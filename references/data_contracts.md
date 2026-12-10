# 数据契约：circuit_ir.json / circuit_diff.json / findings.json

三份契约构成"确定性数据 → 模型推理 → 确定性校验"的完整闭环。
**模型不得绕过这些结构直接消费原始 API JSON 或 `.esch2` 原文。**

## 1. circuit_ir.json（schema_version 3.0）

两条采集通道产出**完全同构**的该结构。单张 30 器件原理图约 1.2k–1.8k Token。

```json
{
  "schema_version": "3.0",
  "data_source": "official_cli_mcp | offline_eprj3 | offline_eprj3_fallback",
  "project_meta": {
    "name": "esp32_sensor_node",
    "eda_client_version": "4.1.78",
    "official_drc_summary": { "available": true, "error_count": 0, "warning_count": 0 }
  },
  "coverage": {
    "status": "complete | incomplete",
    "sch_sheets": ["Sheet_1.esch2"],
    "has_pcb": true,
    "missing_pin_name_components": [],
    "unknown_record_types": [],
    "extra_gaps": []
  },
  "detected_domains": ["usb_typec", "power_ldo", "mcu_core", "i2c_bus", "uart_bus"],
  "checklists": ["checklist_interfaces.md", "checklist_power.md", "checklist_mcu_core.md"],
  "components": [
    {
      "refdes": "J1",
      "name": "TYPE-C-16P",
      "value": "USB-C",
      "footprint": "USB-C-SMD",
      "pins": [
        { "pin": "A5", "pin_name": "CC1", "net": "NC_UNCONNECTED" },
        { "pin": "B5", "pin_name": "CC2", "net": "NC_UNCONNECTED" },
        { "pin": "A4", "pin_name": "VBUS", "net": "+5V" }
      ]
    }
  ],
  "nets": {
    "I2C_SDA": ["U1.PB7", "U2.SDA"],
    "UART1_TX": ["U1.PA9", "U3.TXD"]
  },
  "sch_pcb_sync_diff": { "only_in_sch": [], "only_in_pcb": [] },
  "notes": ["channel=offline_eprj3"]
}
```

### 关键字段语义

| 字段 | 语义 | 对推理的约束 |
| --- | --- | --- |
| `data_source` | 数据来源通道 | 离线降级时报告头部必须标注 |
| `official_drc_summary` | 官方 ERC / DRC 报错数 | 用于呈现"DRC = 0 但检出 N 处硬伤"的价值对照 |
| `coverage.status` | 覆盖是否完整 | `incomplete` 时必须显式声明缺口并降级相关结论 |
| `coverage.missing_pin_name_components` | 缺引脚名的器件 | 涉及这些器件的结论**严禁盲判**，一律 `verify_needed` |
| `coverage.unknown_record_types` | 未识别的记录类型 | 存在即代表解析有盲区，必须声明 |
| `detected_domains` | 自动路由标签 | 决定加载哪些 `references/checklist_*.md` |
| `checklists` | 建议加载的清单文件 | 由 `detected_domains` 确定性推导 |
| `nets` | 网络 → 成员引脚 | **证据校验的唯一网络真值来源** |
| `NC_UNCONNECTED` | 悬空 / 未连接 | 该网络的引脚不进入 `nets` |

### 域标签与清单映射

| 域标签 | 加载的清单 |
| --- | --- |
| `usb_typec` / `uart_bus` / `i2c_bus` / `spi_bus` | `checklist_interfaces.md` |
| `mcu_core` / `crystal` | `checklist_mcu_core.md` |
| `power_ldo` / `power_dcdc` / `protection_sync` | `checklist_power.md` |

## 2. circuit_diff.json（模式 B）

```json
{
  "schema_version": "3.0",
  "mode": "diff-review",
  "v1": { "project": "...", "data_source": "...", "coverage": "complete" },
  "v2": { "project": "...", "data_source": "...", "coverage": "complete" },
  "added_components":   [ { "refdes": "...", "nets": [], "neighbours": [] } ],
  "removed_components": [ { "refdes": "...", "nets": [], "neighbours": [] } ],
  "modified_attributes":[ { "refdes": "R5", "changes": { "value": { "old": "10k", "new": "1k" } },
                            "nets": [], "neighbours": [] } ],
  "net_topology_changes":[ { "type": "pin_reconnected", "refdes": "...", "pin": "...",
                             "old_net": "...", "new_net": "..." } ],
  "summary": { "added_components": 0, "removed_components": 0,
               "modified_attributes": 0, "net_topology_changes": 0 }
}
```

### net_topology_changes 的 type 取值

| type | 含义 |
| --- | --- |
| `pin_reconnected` | 引脚改接到另一网络 |
| `pin_left_floating` | 引脚从已连接变为悬空 |
| `net_removed` | 网络消失 |
| `net_added` | 新增网络 |
| `net_members_changed` | 网络成员增减（含网络合并 / 断开的可观测形式） |

每项变更自动附带 `neighbours`（共享网络的相邻芯片），使模型无需回查全图即可推理后果。

## 3. findings.json（模型输出，受后置门禁校验）

```json
{
  "findings": [
    {
      "title": "Type-C CC1/CC2 悬空，未接 5.1kΩ 下拉电阻",
      "severity": "must_fix",
      "domain": "usb_typec",
      "refdes": ["J1"],
      "pins": ["J1.CC1", "J1.CC2"],
      "nets": ["NC_UNCONNECTED"],
      "reasoning": "J1 的 CC1 与 CC2 引脚均为 NC_UNCONNECTED，所在网络无任何电阻位号……",
      "suggestion": "为 CC1 与 CC2 各补一颗独立的 5.1kΩ 下拉电阻到 GND"
    }
  ]
}
```

### 必填字段

| 字段 | 要求 |
| --- | --- |
| `severity` | `must_fix` / `verify_needed` / `advisory` 之一 |
| `reasoning` | 非空，从网表线索到功能后果的推理链 |
| `refdes` 或 `nets` | 至少有一项，否则无可校验证据 |
| `verdict` | **仅模式 B 必填**：`regression_risk` / `issue_resolved` / `verify_needed` / `benign_change` |

### 证据校验规则（render_report.py 强制执行）

| 引用类型 | 校验方式 |
| --- | --- |
| `refdes` | 必须存在于 IR 的 `components[].refdes` |
| `pins` 中含 `.` | 必须匹配 `refdes.pin` 或 `refdes.pin_name` |
| `pins` 中不含 `.` | 必须匹配 IR 中出现过的引脚名 |
| `nets` | 必须存在于 IR 的 `nets` 键，或为 `NC_UNCONNECTED` |

任一不满足 → 该条 finding 被标记为 `unverified_hallucination_blocked`，**不进入报告结论区**，
脚本以退出码 3 结束。Agent 可自纠**最多 1 次**。

## 4. 前置契约（SKILL.md 强制指令）

1. 每条 finding 必须包含精确的 `refdes`、`pins`、`nets`、`severity`、`reasoning`。
2. **禁止**基于未提供的 Datasheet 参数做肯定性断言。
3. 遇 `coverage.status == "incomplete"` 或 `missing_pin_name_components` 非空时，
   必须显式降级并声明覆盖缺口。
4. 不得引用 IR 中不存在的位号、引脚或网络——即使"看起来应该存在"。
