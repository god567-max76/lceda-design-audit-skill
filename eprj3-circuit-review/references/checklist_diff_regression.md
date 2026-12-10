# 双版本改版回归风险分级与判定指南（模式 B / diff-review）

> 加载条件：仅在模式 B（`diff-review`）下加载。
> 输入为 `circuit_diff.json` 的四个标准区块，输出为带 `verdict` 的 finding。

## 裁决等级

| verdict | 判定标准 | Agent 下一步动作 |
| --- | --- | --- |
| `regression_risk` | 改动触及关键电路节点并疑似引入新功能失效 | 立即阻断并高亮标红，给出回滚或精确修正建议 |
| `issue_resolved` | 对比旧版问题，确认新拓扑已完整补齐缺失连接 | 标记旧问题闭环销项 |
| `verify_needed` | 变更涉及阻容 / 型号调整，但缺乏完整设计指标无法断定好坏 | 列出变更前后参数与受影响网络，提请工程师确认 |
| `benign_change` | 仅改丝印 / 注释 / 位号，网络拓扑与电气参数零变化 | 折叠展示，保持报告简洁 |

## 判定流程

1. **先看 `net_topology_changes`**，再看 `removed_components`，最后看 `modified_attributes`。
   拓扑变化引入功能失效的概率最高。
2. 对每条变更，结合 `neighbours` 判断它是否落在关键节点上：
   电源反馈网络、复位 / 启动网络、时钟网络、总线网络、CC / VBUS 网络均属关键节点。
3. 对每条 `regression_risk`，必须写清"改了什么 → 影响哪条网络 → 导致什么功能后果"三段式推理。
4. 对每条 `issue_resolved`，必须指明它对应旧版的哪一类缺陷（如 CC 下拉、UART 交叉）。
5. 无法从网表线索断定好坏的，一律 `verify_needed`，**不得给肯定性断言**。

## 典型回归模式

| 变更线索 | 建议裁决 | 推理要点 |
| --- | --- | --- |
| 反馈分压电阻阻值改动（如 10k→1k） | `regression_risk` | 分压比变化直接改变输出电压，可能成倍偏移 |
| 删除主控唯一去耦电容 | `regression_risk` | 电源域失去去耦，运行稳定性下降 |
| 网络改名导致原连接断路 | `regression_risk` | 原网络消失且成员未迁移，等于开路 |
| 引脚从某网络变为 `NC_UNCONNECTED` | `regression_risk` | 该引脚失去原有连接 |
| 补齐缺失的上下拉电阻 | `issue_resolved` | 旧版缺陷已闭环 |
| TX-TX 改为 TX-RX 交叉 | `issue_resolved` | 旧版方向错误已修正 |
| 限流电阻阻值调整 | `verify_needed` | 缺少设计指标，不判定好坏 |
| 同封装不同型号 LDO 替换 | `verify_needed` | 型号变更，需人工确认电气参数 |
| 仅位号 / 丝印 / 注释变化 | `benign_change` | 拓扑与电气参数零变化 |

## 与模式 A 的关系

模式 B **不重复**模式 A 的全量审查。diff-review 的职责是：

- 确认旧版已知问题是否已修复（`issue_resolved`）
- 拦截改版引入的新问题（`regression_risk`）

若用户同时要求全量审查，先跑模式 A 生成旧版 finding 清单，再跑模式 B 逐条比对销项。

## 输出要求

每条 finding 必须包含 `verdict`、`refdes`、`nets`、`severity`、`reasoning`。

- `regression_risk` 对应 `severity: must_fix`
- `issue_resolved` 对应 `severity: advisory`
- `verify_needed` 对应 `severity: verify_needed`
- `benign_change` 对应 `severity: advisory`

## 常见误判

- 把"器件被删除"一律判为回归：先看它原本接在哪些网络、是否属于关键节点。
- 把"新增器件"一律判为修复：新增也可能是误加，需看它接在哪里。
- 阻值变化的量级判断：只做定性（如"分压比显著变化"），不做精确电压计算——缺少完整设计指标。
