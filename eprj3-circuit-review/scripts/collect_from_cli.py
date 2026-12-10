#!/usr/bin/env python3
"""Channel 1 — read-only collection through the official lceda-pro CLI.

Verified against **JLCEDA Pro 4.1.126** on 2026-12-09. Every command and API
signature used here was confirmed with ``lceda-pro --help`` and
``lceda-pro doc api``; see ``references/cli_for_ai.md`` for the full contract.

Collection rules enforced
-------------------------
1. **Probe before collecting** — ``doctor`` + ``mode query`` + ``session list``
   must all pass before any ``invoke``.
2. **Never guess an API signature** — only the endpoints registered in
   ``ENDPOINTS`` are callable, and each carries the ``doc api`` evidence that
   justifies it.
3. **Dual-layer return validation** — ``ok:true`` only means *the code ran*, not
   that the operation succeeded. Business validation therefore happens inside
   the invoked source, which throws on failure; the wrapper additionally checks
   the envelope and the returned value.
4. **Strictly read-only and session-safe** — no project writes, no session
   close/abort, no MCP endpoint bound outside 127.0.0.1.

On any failure the collector returns a structured error code and, with
``--fallback-offline``, degrades to ``parse_eprj3.py`` while marking
``data_source = offline_eprj3_fallback``.

Usage
-----
    python scripts/collect_from_cli.py --out ir.json
    python scripts/collect_from_cli.py --project samples/c3_incomplete --fallback-offline
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ir_common import build_ir, dump_json  # noqa: E402

CLI = "lceda-pro"
DEFAULT_TIMEOUT_S = 60

MIN_CLIENT_VERSION = "4.1.70"
MIN_BRIDGE_VERSION = "4.1.78"

#: Structured error codes. Part of the contract with the host agent: the agent
#: must not retry blindly on a non-zero exit.
ERR_CLI_MISSING = "cli_not_found"
ERR_DOCTOR_FAILED = "doctor_failed"
ERR_VERSION_TOO_LOW = "version_too_low"
ERR_NOT_CONNECTED = "session_not_connected"
ERR_MODE_UNSUPPORTED = "mode_unsupported"
ERR_NO_SESSION = "no_open_session"
ERR_INVOKE_FAILED = "invoke_failed"
ERR_ENVELOPE_NOT_OK = "envelope_not_ok"
ERR_VALUE_MISSING = "value_missing"
ERR_BUSINESS_FAILED = "business_failed"
ERR_TIMEOUT = "timeout"
ERR_FALLBACK_FAILED = "fallback_failed"

#: Read-only endpoints, each with the ``doc api`` evidence that justifies it.
#: ``beta`` endpoints are never called unless explicitly opted in.
ENDPOINTS: Dict[str, Dict[str, Any]] = {
    "board_info": {
        "call": "eda.dmt_Board.getCurrentBoardInfo()",
        "visibility": "public",
        "evidence": "doc api --class-name DMT_Board -> getCurrentBoardInfo (public)",
    },
    "netlist": {
        "call": "eda.sch_Netlist.getNetlist({ type: 'JLCEDA' })",
        "visibility": "public",
        "deprecated": True,
        "evidence": (
            "doc api --class-name SCH_Netlist --method-name getNetlist; "
            "JLCEDA format returns JSON whose connectivity lives in components[].pins "
            "with no top-level nets field. Marked deprecated in favour of "
            "SCH_ManufactureData.getNetlistFile, which is BETA and therefore not used."
        ),
    },
    "drc_summary": {
        "call": "eda.sch_Drc.check(true, false, true)",
        "visibility": "beta",
        "evidence": "doc api --class-name SCH_Drc --method-name check (visibility: beta)",
    },
}

#: JS source snippets. Each must validate its own business result and throw,
#: because ``ok:true`` from the CLI only means the code ran.
JS_SOURCES: Dict[str, str] = {
    "board_info": """
const info = await eda.dmt_Board.getCurrentBoardInfo();
if (!info) { throw new Error('getCurrentBoardInfo returned nothing'); }
return { name: info.name || '', projectPath: info.projectPath || info.path || '' };
""",
    "netlist": """
const raw = await eda.sch_Netlist.getNetlist({ type: 'JLCEDA' });
if (typeof raw !== 'string' || !raw.trim()) {
  throw new Error('getNetlist returned an empty netlist');
}
let parsed;
try { parsed = JSON.parse(raw); }
catch (e) { throw new Error('netlist is not valid JSON: ' + e.message); }
if (!parsed || !Array.isArray(parsed.components)) {
  throw new Error('netlist JSON has no components array');
}
return parsed;
""",
    "drc_summary": """
const errors = await eda.sch_Drc.check(true, false, true);
if (!Array.isArray(errors)) {
  throw new Error('DRC check did not return a verbose error array');
}
const count = (t) => errors.filter((e) => e && e.type === t).length;
return {
  error_count: count('fatalError') + count('error'),
  warning_count: count('warn'),
};
""",
}


class CollectError(Exception):
    def __init__(self, code: str, message: str, detail: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


def _run(cmd: Sequence[str], timeout: int = DEFAULT_TIMEOUT_S) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            list(cmd), capture_output=True, text=True, timeout=timeout, check=False
        )
    except FileNotFoundError as exc:
        raise CollectError(ERR_CLI_MISSING, f"{CLI} not found on PATH: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise CollectError(
            ERR_TIMEOUT, f"command timed out after {timeout}s: {' '.join(cmd)}"
        ) from exc
    return proc.returncode, proc.stdout, proc.stderr


def _parse_json(text: str) -> Optional[Any]:
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        for line in reversed(text.splitlines()):
            line = line.strip()
            if line.startswith("{") or line.startswith("["):
                try:
                    return json.loads(line)
                except json.JSONDecodeError:
                    continue
    return None


def _version_tuple(value: str) -> Tuple[int, ...]:
    parts: List[int] = []
    for chunk in str(value).replace("v", "").split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts or [0])


def _envelope(cmd: Sequence[str], timeout: int = DEFAULT_TIMEOUT_S) -> Any:
    """Run a CLI command and validate the ``{ok, value}`` envelope."""
    code, out, err = _run(cmd, timeout=timeout)
    payload = _parse_json(out) or _parse_json(err)
    if payload is None:
        raise CollectError(
            ERR_INVOKE_FAILED,
            f"no parsable JSON from {' '.join(cmd[:2])} (exit {code})",
            {"stdout": out[-2000:], "stderr": err[-2000:]},
        )
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise CollectError(
            ERR_ENVELOPE_NOT_OK,
            f"envelope ok != true for {' '.join(cmd[:2])}",
            {"payload": payload},
        )
    if "value" not in payload:
        raise CollectError(ERR_VALUE_MISSING, f"no value field from {' '.join(cmd[:2])}")
    return payload["value"]


def doctor() -> Dict[str, Any]:
    """``lceda-pro doctor`` — bridge identity and connectivity."""
    if shutil.which(CLI) is None:
        raise CollectError(ERR_CLI_MISSING, f"{CLI} executable not found on PATH")

    value = _envelope([CLI, "doctor"])
    if not isinstance(value, dict):
        raise CollectError(ERR_VALUE_MISSING, "doctor value is not an object")

    if value.get("connected") is False:
        raise CollectError(
            ERR_NOT_CONNECTED,
            "EDA client bridge reports connected: false — start the desktop client",
            {"doctor": value},
        )
    bridge = str(value.get("bridgeVersion") or "")
    if bridge and _version_tuple(bridge) < _version_tuple(MIN_BRIDGE_VERSION):
        raise CollectError(
            ERR_VERSION_TOO_LOW,
            f"bridge {bridge} < required {MIN_BRIDGE_VERSION}",
            {"doctor": value},
        )
    return value


def run_mode() -> str:
    """``lceda-pro mode query`` — must be offline or half-offline."""
    value = _envelope([CLI, "mode", "query"])
    mode = str((value or {}).get("mode") or "").upper() if isinstance(value, dict) else ""
    if mode not in {"OFFLINE", "HALF_OFFLINE"}:
        raise CollectError(
            ERR_MODE_UNSUPPORTED,
            f"run mode '{mode or 'unknown'}' is not offline/half-offline",
            {"mode": value},
        )
    return mode


def pick_session() -> str:
    """``lceda-pro session list`` — choose a session without touching it."""
    value = _envelope([CLI, "session", "list"])
    sessions = value if isinstance(value, list) else []
    if not sessions:
        raise CollectError(
            ERR_NO_SESSION,
            "no open editor session — open the project in the desktop client first",
        )
    # Prefer a user-opened window so an agent never disturbs a CLI-owned one.
    user_sessions = [s for s in sessions if isinstance(s, dict) and s.get("origin") == "user"]
    chosen = (user_sessions or sessions)[0]
    session_id = chosen.get("id") or chosen.get("sessionId")
    if session_id is None:
        raise CollectError(
            ERR_NO_SESSION, "session entry has no id", {"session": chosen}
        )
    return str(session_id)


def invoke(endpoint_key: str, session_id: str, timeout_ms: int = 60000) -> Any:
    """Invoke one whitelisted read-only endpoint and validate both layers."""
    spec = ENDPOINTS.get(endpoint_key)
    if spec is None:
        raise CollectError(
            ERR_INVOKE_FAILED, f"endpoint '{endpoint_key}' is not on the read-only whitelist"
        )
    source = JS_SOURCES[endpoint_key]
    cmd = [
        CLI, "invoke",
        "--session", session_id,
        "--code", source,
        "--timeout", str(timeout_ms),
    ]
    code, out, err = _run(cmd, timeout=max(DEFAULT_TIMEOUT_S, timeout_ms // 1000 + 10))
    payload = _parse_json(out) or _parse_json(err)
    if payload is None:
        raise CollectError(
            ERR_INVOKE_FAILED,
            f"{endpoint_key}: no parsable JSON (exit {code})",
            {"stdout": out[-2000:], "stderr": err[-2000:]},
        )
    # Layer 1 — the envelope.
    if payload.get("ok") is not True:
        raise CollectError(
            ERR_ENVELOPE_NOT_OK, f"{endpoint_key}: envelope ok != true", {"payload": payload}
        )
    # Layer 2 — the business result. The source already throws on failure, so a
    # non-ok envelope with an error object means the operation itself failed.
    if "value" not in payload:
        raise CollectError(ERR_VALUE_MISSING, f"{endpoint_key}: no value field")
    value = payload["value"]
    if value is None:
        raise CollectError(ERR_VALUE_MISSING, f"{endpoint_key}: value is null")
    if isinstance(value, dict) and value.get("connected") is False:
        raise CollectError(
            ERR_NOT_CONNECTED, f"{endpoint_key}: reported connected: false", {"value": value}
        )
    return value


def _components_from_netlist(value: Any) -> List[Dict[str, Any]]:
    """Map a JLCEDA-format netlist onto the IR component shape."""
    items = value.get("components") if isinstance(value, dict) else []
    out: List[Dict[str, Any]] = []
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        pins: List[Dict[str, Any]] = []
        for pin in raw.get("pins") or []:
            if not isinstance(pin, dict):
                continue
            pins.append({
                "pin": pin.get("pin") or pin.get("number") or pin.get("id") or "",
                "pin_name": pin.get("pin_name") or pin.get("name") or pin.get("label"),
                "net": pin.get("net") or pin.get("net_name") or pin.get("connection"),
            })
        out.append({
            "refdes": raw.get("refdes") or raw.get("designator") or raw.get("ref") or "",
            "name": raw.get("name") or raw.get("device") or raw.get("part") or "",
            "value": raw.get("value") or raw.get("comment") or "",
            "footprint": raw.get("footprint") or raw.get("package") or "",
            "pins": pins,
        })
    return out


def collect(with_drc: bool = False) -> Dict[str, Any]:
    """Collect the live project into an IR payload. Raises CollectError."""
    health = doctor()
    mode = run_mode()
    session_id = pick_session()

    notes = [
        "channel=official_cli_mcp",
        f"cli_mode={mode}",
        "read-only collection; project files and editor session untouched",
    ]

    try:
        board = invoke("board_info", session_id)
        project_name = str((board or {}).get("name") or "") if isinstance(board, dict) else ""
    except CollectError as exc:
        notes.append(f"board_info_unavailable={exc.code}")
        project_name = ""

    netlist = invoke("netlist", session_id)
    components = _components_from_netlist(netlist)
    if not components:
        raise CollectError(
            ERR_BUSINESS_FAILED, "netlist contained no components", {"netlist_keys": list(netlist)[:10]}
        )

    drc = {"available": False, "error_count": None, "warning_count": None}
    if with_drc:
        try:
            raw = invoke("drc_summary", session_id)
            drc = {
                "available": True,
                "error_count": raw.get("error_count"),
                "warning_count": raw.get("warning_count"),
            }
            notes.append("drc_summary_source=beta_api_opt_in")
        except CollectError as exc:
            notes.append(f"drc_summary_unavailable={exc.code}")
    else:
        notes.append("drc_summary_skipped=beta_api_not_called_by_default")

    return build_ir(
        project_name=project_name or "live_project",
        data_source="official_cli_mcp",
        components=components,
        sch_sheets=[str(s) for s in (netlist.get("sheets") or ["Sheet_1"])],
        has_pcb=bool((health or {}).get("has_pcb", True)),
        unknown_record_types=[],
        eda_client_version=str((health or {}).get("bridgeVersion") or ""),
        drc_summary=drc,
        notes=notes,
    )


def _fallback(project: Optional[str], reason: CollectError) -> Dict[str, Any]:
    if not project:
        raise CollectError(
            ERR_FALLBACK_FAILED,
            "offline fallback requested but no --project directory was supplied",
            {"cause": reason.code},
        )
    from parse_eprj3 import build_ir_from_project

    ir = build_ir_from_project(project, data_source="offline_eprj3_fallback")
    ir["notes"].append(f"fallback_reason={reason.code}: {reason.message}")
    ir["project_meta"]["fallback_from"] = "official_cli_mcp"
    return ir


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Collect circuit data through the official lceda-pro CLI (read-only)."
    )
    parser.add_argument("--out", help="write IR JSON to this path")
    parser.add_argument("--stdout", action="store_true", help="print IR JSON to stdout")
    parser.add_argument("--project", help="project directory used for offline fallback")
    parser.add_argument(
        "--fallback-offline",
        action="store_true",
        help="degrade to .eprj3 offline parsing when the CLI path fails",
    )
    parser.add_argument(
        "--with-drc",
        action="store_true",
        help="also call the BETA schematic DRC API (off by default)",
    )
    args = parser.parse_args(argv)

    ir: Optional[Dict[str, Any]] = None
    try:
        ir = collect(with_drc=args.with_drc)
        print("[collect_from_cli] online collection OK", file=sys.stderr)
    except CollectError as exc:
        print(
            json.dumps(
                {"error_code": exc.code, "message": exc.message, "detail": exc.detail},
                ensure_ascii=False, indent=2,
            ),
            file=sys.stderr,
        )
        if not args.fallback_offline:
            return 3
        try:
            ir = _fallback(args.project, exc)
        except CollectError as inner:
            print(
                json.dumps(
                    {"error_code": inner.code, "message": inner.message, "detail": inner.detail},
                    ensure_ascii=False, indent=2,
                ),
                file=sys.stderr,
            )
            return 4
        print(f"[collect_from_cli] degraded to offline_eprj3_fallback ({exc.code})",
              file=sys.stderr)

    text = dump_json(ir, args.out)
    if args.stdout or not args.out:
        print(text)
    cov = ir["coverage"]
    print(
        f"[collect_from_cli] data_source={ir['data_source']} "
        f"components={len(ir['components'])} coverage={cov['status']}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
