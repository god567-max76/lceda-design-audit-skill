#!/usr/bin/env python3
"""Post-hoc evidence gate + report renderer.

This is the second half of the double-insurance anti-hallucination mechanism.
Before any report is rendered, every ``refdes`` / ``pin`` / ``net`` cited by the
model is checked against the IR. A finding that cites something which does not
exist is **blocked** — it is never printed as a conclusion.

Exit codes
----------
* 0 — report rendered, no blocked findings.
* 3 — at least one finding was blocked; the agent may self-correct **once**.
* 4 — input files missing or malformed.

Usage
-----
    python scripts/render_report.py --ir c1_ir.json --findings findings.json \
        --out-md report.md --out-html report.html
    python scripts/render_report.py --ir v1.json --diff diff.json \
        --findings findings.json --out-md report.md
"""

from __future__ import annotations

import argparse
import html
import os
import sys
from typing import Any, Dict, List, Optional, Sequence

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ir_common import (  # noqa: E402
    SEVERITIES,
    dump_json,
    evidence_index,
    load_json,
    validate_finding,
)

BLOCKED_MARK = "unverified_hallucination_blocked"

SEVERITY_LABEL = {
    "must_fix": "必须修复 (must_fix)",
    "verify_needed": "需人工复核 (verify_needed)",
    "advisory": "建议 (advisory)",
}

VERDICT_LABEL = {
    "regression_risk": "高危回归 (regression_risk)",
    "issue_resolved": "修复确认 (issue_resolved)",
    "verify_needed": "人工复核 (verify_needed)",
    "benign_change": "无风险清理 (benign_change)",
}

VERDICTS = tuple(VERDICT_LABEL)


def _check_structure(findings: List[Dict[str, Any]], mode: str) -> List[str]:
    """Validate the required fields of each finding (pre-render contract)."""
    problems: List[str] = []
    for i, finding in enumerate(findings):
        tag = f"findings[{i}]"
        if not isinstance(finding, dict):
            problems.append(f"{tag}: not an object")
            continue
        for field in ("severity", "reasoning"):
            if not str(finding.get(field) or "").strip():
                problems.append(f"{tag}: missing required field '{field}'")
        severity = str(finding.get("severity") or "")
        if severity and severity not in SEVERITIES:
            problems.append(f"{tag}: severity '{severity}' not in {SEVERITIES}")
        if mode == "diff-review":
            verdict = str(finding.get("verdict") or "")
            if verdict and verdict not in VERDICTS:
                problems.append(f"{tag}: verdict '{verdict}' not in {VERDICTS}")
        if not (finding.get("refdes") or finding.get("nets")):
            problems.append(f"{tag}: no refdes and no nets — nothing to verify")
    return problems


def gate(findings: List[Dict[str, Any]], index: Dict[str, set]) -> Dict[str, Any]:
    """Split findings into verified and blocked, with violation details."""
    verified: List[Dict[str, Any]] = []
    blocked: List[Dict[str, Any]] = []
    for finding in findings:
        if not isinstance(finding, dict):
            blocked.append({"finding": finding, "violations": ["not an object"]})
            continue
        violations = validate_finding(finding, index)
        if violations:
            blocked.append({"finding": finding, "violations": violations})
        else:
            verified.append(finding)
    return {"verified": verified, "blocked": blocked}


def _counts(findings: Sequence[Dict[str, Any]], key: str, labels: Dict[str, str]) -> Dict[str, int]:
    out = {k: 0 for k in labels}
    for finding in findings:
        value = str(finding.get(key) or "")
        if value in out:
            out[value] += 1
    return out


def _evidence_line(finding: Dict[str, Any]) -> str:
    parts: List[str] = []
    if finding.get("refdes"):
        parts.append("位号: " + ", ".join(str(r) for r in finding["refdes"]))
    if finding.get("pins"):
        parts.append("引脚: " + ", ".join(str(p) for p in finding["pins"]))
    if finding.get("nets"):
        parts.append("网络: " + ", ".join(str(n) for n in finding["nets"]))
    return " ｜ ".join(parts) if parts else "（无证据引用）"


def render_markdown(
    ir: Dict[str, Any],
    verified: Sequence[Dict[str, Any]],
    blocked: Sequence[Dict[str, Any]],
    diff: Optional[Dict[str, Any]] = None,
) -> str:
    meta = ir.get("project_meta") or {}
    cov = ir.get("coverage") or {}
    drc = meta.get("official_drc_summary") or {}
    mode = "diff-review" if diff else "review"

    lines: List[str] = []
    lines.append(f"# 电路语义审查报告 · {meta.get('name', 'unknown')}")
    lines.append("")
    lines.append(f"- 模式: `{mode}`")
    lines.append(f"- 数据来源: `{ir.get('data_source', '')}`")
    lines.append(f"- 覆盖状态: **{cov.get('status', 'unknown')}**")
    if drc.get("available"):
        lines.append(
            f"- 官方 DRC 摘要: {drc.get('error_count')} 报错 / "
            f"{drc.get('warning_count')} 警告"
        )
    else:
        lines.append("- 官方 DRC 摘要: 不可用（离线通道）")
    lines.append(f"- 检出电路域: {', '.join(ir.get('detected_domains') or []) or '-'}")
    lines.append("")

    if cov.get("status") == "incomplete":
        lines.append("## ⚠ 覆盖缺口声明")
        lines.append("")
        if cov.get("missing_pin_name_components"):
            lines.append(
                "- 缺少引脚名称的器件: "
                + ", ".join(cov["missing_pin_name_components"])
            )
        if cov.get("unknown_record_types"):
            lines.append("- 未识别的记录类型: " + ", ".join(cov["unknown_record_types"]))
        for gap in cov.get("extra_gaps") or []:
            lines.append(f"- {gap}")
        lines.append("")
        lines.append("> 涉及上述器件的结论已强制降级为 `verify_needed`，不得给出肯定性断言。")
        lines.append("")

    if mode == "review" and drc.get("available") and drc.get("error_count") == 0:
        must_fix = sum(1 for f in verified if f.get("severity") == "must_fix")
        if must_fix:
            lines.append(
                f"> **核心价值对照**：官方 DRC = 0 报错，但本 Skill 检出 "
                f"**{must_fix} 处致命功能硬伤**。"
            )
            lines.append("")

    if diff:
        lines.append("## 变更概览")
        lines.append("")
        summary = diff.get("summary") or {}
        lines.append("| 变更类型 | 数量 |")
        lines.append("| --- | --- |")
        lines.append(f"| 新增器件 | {summary.get('added_components', 0)} |")
        lines.append(f"| 删除器件 | {summary.get('removed_components', 0)} |")
        lines.append(f"| 属性修改 | {summary.get('modified_attributes', 0)} |")
        lines.append(f"| 网络拓扑变化 | {summary.get('net_topology_changes', 0)} |")
        lines.append("")

    lines.append("## 审查结论")
    lines.append("")
    if not verified:
        lines.append("（无通过证据校验的结论）")
        lines.append("")
    else:
        sev_counts = _counts(verified, "severity", SEVERITY_LABEL)
        lines.append(
            "统计: " + " ｜ ".join(f"{SEVERITY_LABEL[k]} {v}" for k, v in sev_counts.items())
        )
        lines.append("")
        for i, finding in enumerate(verified, 1):
            title = finding.get("title") or finding.get("summary") or f"问题 {i}"
            lines.append(f"### {i}. {title}")
            lines.append("")
            lines.append(f"- 等级: `{finding.get('severity', '')}`")
            if finding.get("verdict"):
                lines.append(f"- 裁决: `{finding.get('verdict')}`")
            if finding.get("domain"):
                lines.append(f"- 电路域: `{finding.get('domain')}`")
            lines.append(f"- 证据: {_evidence_line(finding)}")
            lines.append(f"- 推理: {finding.get('reasoning', '')}")
            if finding.get("suggestion"):
                lines.append(f"- 建议: {finding.get('suggestion')}")
            lines.append("")

    if blocked:
        lines.append("## 被拦截的幻觉引用")
        lines.append("")
        lines.append(f"以下 {len(blocked)} 条结论引用了 IR 中不存在的证据，已标记为 `{BLOCKED_MARK}`：")
        lines.append("")
        for i, item in enumerate(blocked, 1):
            finding = item.get("finding") or {}
            title = finding.get("title") if isinstance(finding, dict) else None
            lines.append(f"- **{i}.** {title or '（无标题）'} — " + "; ".join(item["violations"]))
        lines.append("")

    lines.append("## 边界声明")
    lines.append("")
    lines.append("- 本 Skill 不做 SPICE / 热 / 电磁仿真。")
    lines.append("- 不调用任何 BETA 几何 API，不做 PCB 走线拓扑计算。")
    lines.append("- 不涉及安规、浪涌等级或 EMC 认证判定。")
    lines.append("- 不含电商计价、优惠券或外部料号库比价逻辑。")
    lines.append("")
    return "\n".join(lines)


def _html_row(cells: Sequence[str]) -> str:
    return "<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in cells) + "</tr>"


def render_html(
    ir: Dict[str, Any],
    verified: Sequence[Dict[str, Any]],
    blocked: Sequence[Dict[str, Any]],
    diff: Optional[Dict[str, Any]] = None,
) -> str:
    meta = ir.get("project_meta") or {}
    cov = ir.get("coverage") or {}
    drc = meta.get("official_drc_summary") or {}
    mode = "diff-review" if diff else "review"

    rows = []
    for finding in verified:
        rows.append(_html_row([
            finding.get("severity", ""),
            finding.get("verdict", "") or "—",
            finding.get("title") or finding.get("summary") or "",
            _evidence_line(finding),
            finding.get("reasoning", ""),
        ]))

    blocked_items = "".join(
        "<li><strong>"
        + html.escape(str((item.get("finding") or {}).get("title", "（无标题）")))
        + "</strong> — "
        + html.escape("; ".join(item["violations"]))
        + "</li>"
        for item in blocked
    )

    coverage_banner = ""
    if cov.get("status") == "incomplete":
        gaps = list(cov.get("missing_pin_name_components") or [])
        gaps += list(cov.get("unknown_record_types") or [])
        gaps += list(cov.get("extra_gaps") or [])
        coverage_banner = (
            '<div class="warn"><strong>覆盖缺口：incomplete</strong><ul>'
            + "".join(f"<li>{html.escape(str(g))}</li>" for g in gaps)
            + "</ul><p>涉及上述对象的结论已降级为 verify_needed。</p></div>"
        )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>电路语义审查报告 · {html.escape(str(meta.get('name', 'unknown')))}</title>
<style>
  :root {{ color-scheme: light; }}
  body {{ font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
         margin: 0; padding: 32px; background: #f6f7f9; color: #1c1e21; }}
  main {{ max-width: 1080px; margin: 0 auto; background: #fff; padding: 32px;
          border: 1px solid #dfe1e5; border-radius: 8px; }}
  h1 {{ font-size: 22px; margin: 0 0 8px; }}
  h2 {{ font-size: 17px; margin: 28px 0 12px; border-bottom: 1px solid #e3e5e8;
        padding-bottom: 6px; }}
  .meta {{ color: #5a6068; font-size: 13px; margin-bottom: 16px; }}
  .meta code {{ background: #eef0f3; padding: 1px 5px; border-radius: 3px; }}
  .warn {{ border: 1px solid #b58105; background: #fff8e6; padding: 12px 16px;
           border-radius: 6px; margin: 16px 0; }}
  .warn ul {{ margin: 8px 0; padding-left: 20px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ border: 1px solid #dfe1e5; padding: 8px 10px; text-align: left;
            vertical-align: top; }}
  th {{ background: #f2f3f5; font-weight: 600; }}
  .blocked {{ border: 1px solid #a8071a; background: #fff1f0; padding: 12px 16px;
              border-radius: 6px; }}
  .empty {{ color: #6b7178; font-style: italic; }}
  footer {{ margin-top: 28px; color: #6b7178; font-size: 12px;
            border-top: 1px solid #e3e5e8; padding-top: 12px; }}
</style>
</head>
<body>
<main>
  <h1>电路语义审查报告 · {html.escape(str(meta.get('name', 'unknown')))}</h1>
  <p class="meta">
    模式 <code>{mode}</code> ·
    数据来源 <code>{html.escape(str(ir.get('data_source', '')))}</code> ·
    覆盖 <code>{html.escape(str(cov.get('status', 'unknown')))}</code> ·
    官方 DRC <code>{html.escape(str(drc.get('error_count')) if drc.get('available') else 'n/a')}</code> 报错
  </p>
  {coverage_banner}
  <h2>审查结论（{len(verified)} 条通过证据校验）</h2>
  {"<p class='empty'>无通过证据校验的结论。</p>" if not verified else f'''
  <table>
    <thead><tr><th>等级</th><th>裁决</th><th>问题</th><th>证据</th><th>推理</th></tr></thead>
    <tbody>{"".join(rows)}</tbody>
  </table>'''}
  {f'<h2>被拦截的幻觉引用（{len(blocked)} 条）</h2><div class="blocked"><ul>{blocked_items}</ul></div>' if blocked else ''}
  <footer>
    边界：不做 SPICE / 热 / 电磁仿真；不调用 BETA 几何 API；不做 PCB 走线拓扑计算；
    不涉及安规、浪涌或 EMC 认证判定；不含电商计价与外部料号库比价逻辑。
  </footer>
</main>
</body>
</html>
"""


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate model findings against the IR and render the report."
    )
    parser.add_argument("--ir", required=True, help="circuit_ir.json used as evidence source")
    parser.add_argument("--findings", required=True, help="model-produced findings JSON")
    parser.add_argument("--diff", help="circuit_diff.json (mode B)")
    parser.add_argument("--out-md", help="write Markdown report here")
    parser.add_argument("--out-html", help="write single-file HTML report here")
    parser.add_argument("--gate-log", help="write the validation log JSON here")
    args = parser.parse_args(argv)

    try:
        ir = load_json(args.ir)
        raw = load_json(args.findings)
        diff = load_json(args.diff) if args.diff else None
    except (OSError, ValueError) as exc:
        print(f"[render_report] ERROR: {exc}", file=sys.stderr)
        return 4

    findings = raw.get("findings") if isinstance(raw, dict) else raw
    if not isinstance(findings, list):
        print("[render_report] ERROR: findings JSON must be a list or {'findings': [...]}",
              file=sys.stderr)
        return 4

    mode = "diff-review" if diff else "review"
    structural = _check_structure(findings, mode)
    index = evidence_index(ir)
    result = gate(findings, index)

    log = {
        "mode": mode,
        "total_findings": len(findings),
        "verified": len(result["verified"]),
        "blocked": len(result["blocked"]),
        "structural_problems": structural,
        "blocked_detail": result["blocked"],
        "evidence_zero_hallucination_rate": (
            1.0 if not result["blocked"] else
            round(len(result["verified"]) / max(len(findings), 1), 4)
        ),
    }
    if args.gate_log:
        dump_json(log, args.gate_log)

    if args.out_md:
        with open(args.out_md, "w", encoding="utf-8") as handle:
            handle.write(render_markdown(ir, result["verified"], result["blocked"], diff))
    if args.out_html:
        with open(args.out_html, "w", encoding="utf-8") as handle:
            handle.write(render_html(ir, result["verified"], result["blocked"], diff))

    for problem in structural:
        print(f"[render_report] STRUCTURE: {problem}", file=sys.stderr)
    for item in result["blocked"]:
        title = (item.get("finding") or {}).get("title", "（无标题）")
        print(
            f"[render_report] {BLOCKED_MARK}: {title} — " + "; ".join(item["violations"]),
            file=sys.stderr,
        )

    print(
        f"[render_report] verified={len(result['verified'])} "
        f"blocked={len(result['blocked'])} structural={len(structural)}",
        file=sys.stderr,
    )
    if result["blocked"]:
        print(
            "[render_report] evidence gate FAILED — correct the findings JSON and retry "
            "at most once.",
            file=sys.stderr,
        )
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
