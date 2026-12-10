# 多模型可复现评测

> 目的：满足 AI Agent 赛道"必须接入模型 + 鼓励多模型验证 + 可复现运行记录"的评分项。
> 使用**完全相同**的 `SKILL.md` 与 C1 / C2 / C3 样例，在 3 家主流模型上端到端实测。

## 建议模型组合

| 厂商 | 模型 | 提交时须锁定 |
| --- | --- | --- |
| DeepSeek | `deepseek-chat` | 精确版本号、温度、API 端点 |
| Anthropic | `claude-sonnet-4-5` | 精确版本号、温度、宿主 Agent |
| Alibaba | `qwen-max` | 精确版本号、温度、API 端点 |

> 模型名与版本号**必须以实际调用为准**填写，不得沿用本表示例值。

## 四项量化指标

| 指标 | 计算口径 | 合格标准 | 核验方式 |
| --- | --- | --- | --- |
| 功能硬伤召回率（模式 A） | 正确检出的注入硬伤数 ÷ 样例真实注入硬伤总数 | ≥ 90% | 对照 `samples/c1_mcu_board/expected_findings.json` 逐条核对 |
| 改版回归拦截率（模式 B） | 正确识别"旧缺陷已修 + 新误改回归"的条目占比 | 100% | 对照 C2 预期断言核对 |
| 证据零幻觉率（后置门禁） | 通过 `render_report.py` 校验的引用数 ÷ 总引用数 | 100% | 查看 gate log 中 `blocked == 0` |
| Token 压缩与端到端耗时 | 实测 IR 输入 Token、输出 Token 与总耗时 | 如实披露 | 对比原始 `.eprj3` 体积 |

## 运行留痕结构

每家模型在 `evals/runs/<provider_model_version>/` 下保存 4 类文件：

```
runs/deepseek-chat-2026-12-09/
├── run_cmd.sh        # 一键复现命令
├── model_meta.json   # 精确模型名、版本号、温度、宿主信息
├── raw_output.json   # 模型原始结构化输出（findings.json）
└── report.md         # 最终渲染报告
```

### model_meta.json 模板

```json
{
  "provider": "deepseek",
  "model": "deepseek-chat",
  "model_version": "<填写实际版本号>",
  "temperature": 0.0,
  "host_agent": "<Claude Code / Codex CLI / OpenCode / 嘉立创 Agent>",
  "host_version": "<填写>",
  "run_date": "2026-12-09",
  "skill_version": "1.0.0",
  "samples": ["c1_mcu_board", "c2_diff", "c3_incomplete"]
}
```

### run_cmd.sh 模板

```bash
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../../.."

python scripts/parse_eprj3.py --project samples/c1_mcu_board --out /tmp/c1_ir.json
# 由宿主 Agent 加载 SKILL.md + references/checklist_*.md 后产出 findings.json
python scripts/render_report.py --ir /tmp/c1_ir.json \
  --findings runs/<provider_model_version>/raw_output.json \
  --out-md runs/<provider_model_version>/report.md \
  --gate-log runs/<provider_model_version>/gate.json
```

## 横向对比表（实测后填写）

| 模型 | 硬伤召回率 | 回归拦截率 | 证据零幻觉率 | IR 输入 Token | 输出 Token | 端到端耗时 |
| --- | --- | --- | --- | --- | --- | --- |
| DeepSeek | 待填 | 待填 | 待填 | 待填 | 待填 | 待填 |
| Claude | 待填 | 待填 | 待填 | 待填 | 待填 | 待填 |
| Qwen | 待填 | 待填 | 待填 | 待填 | 待填 | 待填 |

> **未实测的格子必须写"待填"，不得填入估算值。**

## 复现前提

- 评测环境的 Python 依赖：仅标准库 + `pytest`（测试用）。
- 离线通道不需要安装嘉立创桌面客户端。
- 若评测在线通道，需桌面端 V4.1.70+ 且处于离线 / 半离线模式。
