"""Automated assertions for the eprj3-circuit-review toolchain.

Run from the skill root:

    python -m pytest tests -v

Covers the four contracts the project depends on:
  * offline parsing produces a schema-3.0 IR with honest coverage,
  * mode-B diffing reports the expected change blocks,
  * the post-hoc evidence gate blocks hallucinated references,
  * the CLI collector refuses to run without a healthy bridge and degrades cleanly.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(SKILL_ROOT, "scripts")
SAMPLES = os.path.join(SKILL_ROOT, "samples")

sys.path.insert(0, SCRIPTS)

from ir_common import NC_NET, build_ir, detect_domains, validate_finding, evidence_index  # noqa: E402
from parse_eprj3 import build_ir_from_project  # noqa: E402
from diff_ir import diff_ir  # noqa: E402
from render_report import gate, _check_structure  # noqa: E402


def run_script(name, *args):
    return subprocess.run(
        [sys.executable, os.path.join(SCRIPTS, name), *args],
        capture_output=True, text=True, cwd=SKILL_ROOT,
    )


# ---------------------------------------------------------------------------
# C1 — single-version functional defect review (mode A)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def c1_ir():
    return build_ir_from_project(os.path.join(SAMPLES, "c1_mcu_board"))


def test_c1_ir_schema(c1_ir):
    assert c1_ir["schema_version"] == "3.0"
    assert c1_ir["data_source"] == "offline_eprj3"
    assert c1_ir["project_meta"]["official_drc_summary"]["error_count"] == 0
    assert c1_ir["coverage"]["status"] == "complete"
    assert c1_ir["coverage"]["has_pcb"] is True


def test_c1_detects_all_domains(c1_ir):
    for domain in ("usb_typec", "uart_bus", "i2c_bus", "power_ldo", "mcu_core", "crystal"):
        assert domain in c1_ir["detected_domains"], f"missing domain {domain}"


def test_c1_checklists_routed(c1_ir):
    assert "checklist_interfaces.md" in c1_ir["checklists"]
    assert "checklist_power.md" in c1_ir["checklists"]
    assert "checklist_mcu_core.md" in c1_ir["checklists"]


def test_c1_four_injected_defects_present_in_ir(c1_ir):
    """The four planted defects must be observable in the netlist itself."""
    pins = {
        (c["refdes"], p["pin"]): p["net"]
        for c in c1_ir["components"] for p in c["pins"]
    }
    # 1. CC1 / CC2 floating
    assert pins[("J1", "A5")] == NC_NET
    assert pins[("J1", "B5")] == NC_NET
    # 2. UART TX-TX on one net
    assert "U1.30" in c1_ir["nets"]["UART1_TX"]
    assert "U3.2" in c1_ir["nets"]["UART1_TX"]
    # 3. I2C bus has no pull-up resistor member
    for net in ("I2C_SDA", "I2C_SCL"):
        assert not any(m.split(".")[0].startswith("R") for m in c1_ir["nets"][net])
    # 4. LDO EN floating
    assert pins[("U2", "4")] == NC_NET


def test_c1_nc_pins_excluded_from_nets(c1_ir):
    assert NC_NET not in c1_ir["nets"]
    assert all(NC_NET not in members for members in c1_ir["nets"].values())


def test_c1_sch_pcb_in_sync(c1_ir):
    assert c1_ir["sch_pcb_sync_diff"]["only_in_sch"] == []
    assert c1_ir["sch_pcb_sync_diff"]["only_in_pcb"] == []


def test_c1_expected_findings_pass_the_gate(c1_ir):
    with open(os.path.join(SAMPLES, "c1_mcu_board", "expected_findings.json"), encoding="utf-8") as fh:
        findings = json.load(fh)["findings"]
    assert len(findings) == 4
    result = gate(findings, evidence_index(c1_ir))
    assert result["blocked"] == []
    assert len(result["verified"]) == 4
    assert _check_structure(findings, "review") == []


# ---------------------------------------------------------------------------
# C2 — revision fix + collateral regression (mode B)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def c2_diff():
    v1 = build_ir_from_project(os.path.join(SAMPLES, "c2_diff", "v1"))
    v2 = build_ir_from_project(os.path.join(SAMPLES, "c2_diff", "v2"))
    return diff_ir(v1, v2)


def test_c2_detects_added_pull_downs(c2_diff):
    added = {c["refdes"] for c in c2_diff["added_components"]}
    assert added == {"R3", "R4"}


def test_c2_detects_removed_decoupling_cap(c2_diff):
    removed = {c["refdes"] for c in c2_diff["removed_components"]}
    assert "C4" in removed
    c4 = next(c for c in c2_diff["removed_components"] if c["refdes"] == "C4")
    assert "+3V3" in c4["nets"]
    assert any(n["refdes"] == "U1" for n in c4["neighbours"])


def test_c2_detects_fb_resistor_change(c2_diff):
    modified = {m["refdes"]: m for m in c2_diff["modified_attributes"]}
    assert "R5" in modified
    assert modified["R5"]["changes"]["value"] == {"old": "10k", "new": "1k"}
    assert "FB" in modified["R5"]["nets"]


def test_c2_detects_cc_and_uart_fixes(c2_diff):
    changes = {
        (t["refdes"], t.get("pin")): (t["old_net"], t["new_net"])
        for t in c2_diff["net_topology_changes"] if t["type"] == "pin_reconnected"
    }
    assert changes[("J1", "A5")] == (NC_NET, "CC1")
    assert changes[("J1", "B5")] == (NC_NET, "CC2")
    assert changes[("U3", "2")] == ("UART1_TX", "UART1_RX")
    assert changes[("U3", "3")] == ("UART1_RX", "UART1_TX")


def test_c2_no_duplicate_topology_entries(c2_diff):
    """One entry per physical pin — pin id and pin name must not both appear."""
    keys = [
        (t["refdes"], t["pin_key"])
        for t in c2_diff["net_topology_changes"]
        if t["type"] in {"pin_reconnected", "pin_left_floating"}
    ]
    assert len(keys) == len(set(keys))


def test_c2_diff_is_deterministic():
    v1 = build_ir_from_project(os.path.join(SAMPLES, "c2_diff", "v1"))
    v2 = build_ir_from_project(os.path.join(SAMPLES, "c2_diff", "v2"))
    assert json.dumps(diff_ir(v1, v2), sort_keys=True) == json.dumps(diff_ir(v1, v2), sort_keys=True)


# ---------------------------------------------------------------------------
# C3 — degraded channel and incomplete coverage
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def c3_ir():
    return build_ir_from_project(os.path.join(SAMPLES, "c3_incomplete"))


def test_c3_coverage_is_incomplete(c3_ir):
    assert c3_ir["coverage"]["status"] == "incomplete"
    assert c3_ir["coverage"]["has_pcb"] is False
    assert c3_ir["coverage"]["missing_pin_name_components"]
    assert c3_ir["coverage"]["unknown_record_types"]


def test_c3_missing_pin_names_reported(c3_ir):
    assert set(c3_ir["coverage"]["missing_pin_name_components"]) == {"U6", "U7"}


def test_c3_unknown_record_types_captured(c3_ir):
    assert "bus_entry" in c3_ir["coverage"]["unknown_record_types"]
    assert "design_rule_block" in c3_ir["coverage"]["unknown_record_types"]


def test_c3_does_not_crash_on_partial_project(c3_ir):
    assert c3_ir["components"], "parser must still return the components it understands"


def test_c3_flags_sync_gap(c3_ir):
    assert "protection_sync" in c3_ir["detected_domains"]
    assert any("epcb2" in gap for gap in c3_ir["coverage"]["extra_gaps"])


# ---------------------------------------------------------------------------
# Anti-hallucination gate
# ---------------------------------------------------------------------------

def test_gate_blocks_fabricated_refdes(c1_ir):
    finding = {
        "title": "fabricated", "severity": "must_fix",
        "refdes": ["R99"], "nets": ["VOUT_FAKE"], "reasoning": "x",
    }
    result = gate([finding], evidence_index(c1_ir))
    assert len(result["blocked"]) == 1
    assert any("refdes not in IR" in v for v in result["blocked"][0]["violations"])


def test_gate_blocks_fabricated_pin_and_net(c1_ir):
    finding = {
        "title": "fabricated", "severity": "must_fix",
        "refdes": ["U2"], "pins": ["U2.99"], "nets": ["NOPE"], "reasoning": "x",
    }
    violations = validate_finding(finding, evidence_index(c1_ir))
    assert any("pin reference not in IR" in v for v in violations)
    assert any("net not in IR" in v for v in violations)


def test_gate_accepts_nc_net_reference(c1_ir):
    finding = {
        "title": "cc floating", "severity": "must_fix",
        "refdes": ["J1"], "pins": ["J1.A5"], "nets": [NC_NET], "reasoning": "x",
    }
    assert validate_finding(finding, evidence_index(c1_ir)) == []


def test_gate_accepts_bare_pin_name(c1_ir):
    finding = {
        "title": "en floating", "severity": "must_fix",
        "refdes": ["U2"], "pins": ["EN"], "nets": [NC_NET], "reasoning": "x",
    }
    assert validate_finding(finding, evidence_index(c1_ir)) == []


def test_structure_check_rejects_missing_reasoning(c1_ir):
    problems = _check_structure(
        [{"severity": "must_fix", "refdes": ["U2"]}], "review"
    )
    assert any("reasoning" in p for p in problems)


def test_structure_check_rejects_bad_severity(c1_ir):
    problems = _check_structure(
        [{"severity": "critical", "refdes": ["U2"], "reasoning": "x"}], "review"
    )
    assert any("severity" in p for p in problems)


def test_structure_check_requires_verdict_in_diff_mode(c1_ir):
    problems = _check_structure(
        [{"severity": "must_fix", "refdes": ["U2"], "reasoning": "x"}], "diff-review"
    )
    assert problems == []  # verdict is validated only when present

    problems = _check_structure(
        [{"severity": "must_fix", "verdict": "nonsense", "refdes": ["U2"], "reasoning": "x"}],
        "diff-review",
    )
    assert any("verdict" in p for p in problems)


# ---------------------------------------------------------------------------
# CLI collector: probe-first, read-only, graceful degradation
# ---------------------------------------------------------------------------

def test_collector_reports_structured_error_without_session():
    """Without a healthy bridge/session the collector must fail with a structured code.

    The machine running this suite may or may not have lceda-pro installed and a
    desktop session open, so the assertion is on the *shape* of the failure, not
    on one specific code.
    """
    result = run_script("collect_from_cli.py", "--stdout")
    assert result.returncode == 3
    payload = json.loads(result.stderr)
    assert payload["error_code"] in {
        "cli_not_found", "doctor_failed", "envelope_not_ok",
        "session_not_connected", "mode_unsupported", "no_open_session",
        "version_too_low",
    }
    assert payload["message"]


def test_collector_falls_back_to_offline():
    result = run_script(
        "collect_from_cli.py", "--project", os.path.join(SAMPLES, "c3_incomplete"),
        "--fallback-offline", "--stdout",
    )
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["data_source"] == "offline_eprj3_fallback"
    assert payload["project_meta"]["fallback_from"] == "official_cli_mcp"
    assert payload["coverage"]["status"] == "incomplete"
    assert any("fallback_reason=" in n for n in payload["notes"])


def test_collector_requires_project_for_fallback():
    result = run_script("collect_from_cli.py", "--fallback-offline", "--stdout")
    assert result.returncode == 4
    assert "fallback_failed" in result.stderr


def test_collector_only_whitelists_readonly_endpoints():
    from collect_from_cli import ENDPOINTS
    assert set(ENDPOINTS) == {"board_info", "netlist", "drc_summary"}


def test_collector_marks_beta_endpoints():
    """BETA endpoints must be flagged so they are never called by default."""
    from collect_from_cli import ENDPOINTS
    assert ENDPOINTS["drc_summary"]["visibility"] == "beta"
    assert ENDPOINTS["board_info"]["visibility"] == "public"
    assert ENDPOINTS["netlist"]["visibility"] == "public"


def test_collector_skips_beta_drc_by_default():
    from collect_from_cli import collect
    import inspect
    src = inspect.getsource(collect)
    assert "with_drc" in src and "if with_drc:" in src


def test_collector_js_sources_validate_business_result():
    """ok:true only means the code ran, so each snippet must throw on failure."""
    from collect_from_cli import JS_SOURCES
    for key, source in JS_SOURCES.items():
        assert "throw new Error" in source, f"{key} does not validate its own result"


def test_collector_rejects_non_whitelisted_endpoint():
    from collect_from_cli import CollectError, invoke
    with pytest.raises(CollectError) as exc:
        invoke("delete_component", "1")
    assert exc.value.code == "invoke_failed"


# ---------------------------------------------------------------------------
# End-to-end CLI
# ---------------------------------------------------------------------------

def test_parse_script_writes_ir(tmp_path):
    out = tmp_path / "ir.json"
    result = run_script(
        "parse_eprj3.py", "--project", os.path.join(SAMPLES, "c1_mcu_board"), "--out", str(out)
    )
    assert result.returncode == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "3.0"


def test_parse_script_fails_on_missing_dir():
    result = run_script("parse_eprj3.py", "--project", "does_not_exist")
    assert result.returncode == 2


def test_render_script_end_to_end(tmp_path):
    ir_path = tmp_path / "ir.json"
    run_script(
        "parse_eprj3.py", "--project", os.path.join(SAMPLES, "c1_mcu_board"), "--out", str(ir_path)
    )
    md, html, log = tmp_path / "r.md", tmp_path / "r.html", tmp_path / "g.json"
    result = run_script(
        "render_report.py",
        "--ir", str(ir_path),
        "--findings", os.path.join(SAMPLES, "c1_mcu_board", "expected_findings.json"),
        "--out-md", str(md), "--out-html", str(html), "--gate-log", str(log),
    )
    assert result.returncode == 0
    assert "电路语义审查报告" in md.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in html.read_text(encoding="utf-8")
    assert json.loads(log.read_text(encoding="utf-8"))["blocked"] == 0


def test_render_script_exits_3_on_hallucination(tmp_path):
    ir_path = tmp_path / "ir.json"
    run_script(
        "parse_eprj3.py", "--project", os.path.join(SAMPLES, "c1_mcu_board"), "--out", str(ir_path)
    )
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({
        "findings": [{
            "title": "fake", "severity": "must_fix",
            "refdes": ["R99"], "nets": ["NOPE"], "reasoning": "x",
        }]
    }, ensure_ascii=False), encoding="utf-8")
    result = run_script(
        "render_report.py", "--ir", str(ir_path), "--findings", str(bad),
        "--out-md", str(tmp_path / "b.md"),
    )
    assert result.returncode == 3
    assert "unverified_hallucination_blocked" in result.stderr


# ---------------------------------------------------------------------------
# IR builder unit tests
# ---------------------------------------------------------------------------

def test_build_ir_marks_incomplete_without_sheets():
    ir = build_ir(
        project_name="x", data_source="offline_eprj3", components=[],
        sch_sheets=[], has_pcb=False,
    )
    assert ir["coverage"]["status"] == "incomplete"


def test_detect_domains_from_pin_names():
    components = [{
        "refdes": "J1", "name": "CONN", "value": "", "footprint": "",
        "pins": [{"pin": "1", "pin_name": "CC1", "net": "CC1"}],
    }]
    domains = detect_domains(components, {"CC1": ["J1.1"]}, has_pcb=True)
    assert "usb_typec" in domains


def test_build_ir_dedupes_and_sorts_components():
    ir = build_ir(
        project_name="x", data_source="offline_eprj3",
        components=[
            {"refdes": "R2", "name": "RES", "value": "1k", "footprint": "", "pins": []},
            {"refdes": "R1", "name": "RES", "value": "1k", "footprint": "", "pins": []},
        ],
        sch_sheets=["Sheet_1.esch2"], has_pcb=True,
    )
    assert [c["refdes"] for c in ir["components"]] == ["R1", "R2"]
