#!/usr/bin/env python3
"""Channel 2 — offline read-only extraction from an .eprj3 project directory.

Parses the plain-text ``.esch2`` / ``.epcb2`` records of an official 嘉立创 EDA
professional-edition project and emits a ``circuit_ir.json`` that is structurally
identical to the one produced by ``collect_from_cli.py``.

.. warning::
   **PROVISIONAL RECORD MAPPING — S0 MUST LOCK THIS DOWN.**

   Verified against JLCEDA Pro 4.1.126: real eprj3 files are *line-oriented
   records*, one per line, discriminated by a ``type`` field (``META`` /
   ``ATTR`` / ``TEXT`` / ``COMPONENT`` / ``NET`` / ``PAD_NET``). Connectivity is
   **not** carried by ``TNet`` — that record only holds network-level settings
   such as colour and differential-pair membership. Schematic attributes
   (refdes, net name, pin name/number) live in ``TSchAttr`` rows linked by
   ``parentId``.

   This parser currently consumes a *simplified* component shape
   (``{type, refdes, name, value, footprint, pins:[{pin, pin_name, net}]}``)
   and **must be re-mapped against real ``.esch2`` line records before any
   topology-level finding is trusted**. The samples under ``samples/`` are
   synthetic fixtures in that simplified shape, not official exports.

   Lock-down procedure: see ``references/cli_for_ai.md`` §"网表一致性交叉核验".
   Until it passes with zero missing connections, treat every ``nets`` entry as
   unverified.

Guarantees
----------
* Read-only: the project directory is never modified.
* No guessing: record types that are not understood are collected into
  ``coverage.unknown_record_types`` and force ``coverage.status = incomplete``.
* Deterministic: same input directory -> byte-identical IR.

Usage
-----
    python scripts/parse_eprj3.py --project samples/c1_mcu_board --out /tmp/c1_ir.json
    python scripts/parse_eprj3.py --project <dir> --stdout
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ir_common import build_ir, dump_json  # noqa: E402

SCH_EXT = (".esch2",)
PCB_EXT = (".epcb2",)
PROJECT_EXT = (".eprj3",)

# Record ``type`` values understood by this parser. Anything else is reported as
# an unknown record type rather than silently dropped.
KNOWN_SCH_TYPES = {
    "component", "comp", "device", "part", "symbol",
    "pin", "net", "netlabel", "wire", "junction", "text", "note",
}
KNOWN_PCB_TYPES = {"component", "comp", "footprint", "pad", "net", "track", "via", "text"}

REFDES_RE = re.compile(r"^[A-Z]{1,4}\d{1,4}[A-Z]?$")


def _read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return handle.read()


def _iter_json_documents(text: str) -> List[Any]:
    """Parse a file that is either one JSON document or JSON Lines."""
    stripped = text.strip()
    if not stripped:
        return []
    try:
        return [json.loads(stripped)]
    except json.JSONDecodeError:
        pass
    docs: List[Any] = []
    for line in stripped.splitlines():
        line = line.strip().rstrip(",")
        if not line or line in {"[", "]"}:
            continue
        try:
            docs.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return docs


def _walk_records(node: Any) -> List[Dict[str, Any]]:
    """Flatten every dict that carries a ``type`` field."""
    out: List[Dict[str, Any]] = []

    def visit(item: Any) -> None:
        if isinstance(item, dict):
            if isinstance(item.get("type"), str):
                out.append(item)
            for value in item.values():
                visit(value)
        elif isinstance(item, list):
            for value in item:
                visit(value)

    visit(node)
    return out


def _as_list(value: Any) -> List[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


class ProjectParseResult:
    def __init__(self) -> None:
        self.components: List[Dict[str, Any]] = []
        self.sch_sheets: List[str] = []
        self.pcb_files: List[str] = []
        self.unknown_types: List[str] = []
        self.gaps: List[str] = []
        self.project_name: str = ""
        self.client_version: str = ""
        self.drc_summary: Optional[Dict[str, Any]] = None
        self.pcb_refdes: List[str] = []


def _extract_pins(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    pins: List[Dict[str, Any]] = []
    for raw in _as_list(record.get("pins")):
        if not isinstance(raw, dict):
            continue
        pins.append({
            "pin": raw.get("pin") or raw.get("number") or raw.get("id") or "",
            "pin_name": raw.get("pin_name") or raw.get("name") or raw.get("label"),
            "net": raw.get("net") or raw.get("net_name") or raw.get("connection"),
        })
    return pins


def _component_from_record(record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    refdes = str(
        record.get("refdes")
        or record.get("designator")
        or record.get("ref")
        or record.get("id")
        or ""
    ).strip()
    if not refdes or not REFDES_RE.match(refdes.upper()):
        return None
    return {
        "refdes": refdes.upper(),
        "name": record.get("name") or record.get("device") or record.get("part") or "",
        "value": record.get("value") or record.get("comment") or "",
        "footprint": record.get("footprint") or record.get("package") or "",
        "pins": _extract_pins(record),
    }


def parse_project(project_dir: str) -> ProjectParseResult:
    """Parse an .eprj3 project directory into raw structures."""
    result = ProjectParseResult()
    if not os.path.isdir(project_dir):
        raise FileNotFoundError(f"project directory not found: {project_dir}")

    result.project_name = os.path.basename(os.path.normpath(project_dir))

    for root, _dirs, files in os.walk(project_dir):
        for fname in sorted(files):
            path = os.path.join(root, fname)
            lower = fname.lower()
            if lower.endswith(PROJECT_EXT):
                for doc in _iter_json_documents(_read_text(path)):
                    if isinstance(doc, dict):
                        result.project_name = str(
                            doc.get("name") or doc.get("project") or result.project_name
                        )
                        result.client_version = str(
                            doc.get("client_version")
                            or doc.get("eda_client_version")
                            or result.client_version
                        )
                        drc = doc.get("drc_summary") or doc.get("official_drc_summary")
                        if isinstance(drc, dict):
                            result.drc_summary = {
                                "available": bool(drc.get("available", True)),
                                "error_count": drc.get("error_count"),
                                "warning_count": drc.get("warning_count"),
                            }
                continue

            if lower.endswith(SCH_EXT):
                result.sch_sheets.append(os.path.relpath(path, project_dir))
                for doc in _iter_json_documents(_read_text(path)):
                    for record in _walk_records(doc):
                        rtype = str(record.get("type", "")).lower()
                        if rtype not in KNOWN_SCH_TYPES:
                            result.unknown_types.append(rtype or "<missing-type>")
                            continue
                        if rtype in {"component", "comp", "device", "part", "symbol"}:
                            comp = _component_from_record(record)
                            if comp:
                                result.components.append(comp)
                continue

            if lower.endswith(PCB_EXT):
                result.pcb_files.append(os.path.relpath(path, project_dir))
                for doc in _iter_json_documents(_read_text(path)):
                    for record in _walk_records(doc):
                        rtype = str(record.get("type", "")).lower()
                        if rtype not in KNOWN_PCB_TYPES:
                            result.unknown_types.append(f"pcb:{rtype or '<missing-type>'}")
                            continue
                        if rtype in {"component", "comp", "footprint"}:
                            comp = _component_from_record(record)
                            if comp:
                                result.pcb_refdes.append(comp["refdes"])
                continue

    if not result.sch_sheets:
        result.gaps.append("no .esch2 schematic sheet found in project directory")
    return result


def _merge_duplicate_components(components: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Merge multi-unit / multi-sheet records that share a refdes."""
    merged: Dict[str, Dict[str, Any]] = {}
    for comp in components:
        refdes = comp["refdes"]
        if refdes not in merged:
            merged[refdes] = {**comp, "pins": list(comp.get("pins") or [])}
            continue
        target = merged[refdes]
        for key in ("name", "value", "footprint"):
            if not target.get(key) and comp.get(key):
                target[key] = comp[key]
        known = {(p.get("pin"), p.get("pin_name")) for p in target["pins"]}
        for pin in comp.get("pins") or []:
            if (pin.get("pin"), pin.get("pin_name")) not in known:
                target["pins"].append(pin)
                known.add((pin.get("pin"), pin.get("pin_name")))
    return [merged[k] for k in sorted(merged)]


def build_ir_from_project(project_dir: str, data_source: str = "offline_eprj3") -> Dict[str, Any]:
    parsed = parse_project(project_dir)
    components = _merge_duplicate_components(parsed.components)
    sch_refdes = {c["refdes"] for c in components}
    pcb_refdes = set(parsed.pcb_refdes)

    sync: Dict[str, List[str]] = {"only_in_sch": [], "only_in_pcb": []}
    if parsed.pcb_files:
        sync["only_in_sch"] = sorted(sch_refdes - pcb_refdes)
        sync["only_in_pcb"] = sorted(pcb_refdes - sch_refdes)

    gaps = list(parsed.gaps)
    if not parsed.pcb_files:
        gaps.append("no .epcb2 board file found; schematic/PCB sync not verified")

    return build_ir(
        project_name=parsed.project_name,
        data_source=data_source,
        components=components,
        sch_sheets=parsed.sch_sheets,
        has_pcb=bool(parsed.pcb_files),
        unknown_record_types=parsed.unknown_types,
        eda_client_version=parsed.client_version,
        drc_summary=parsed.drc_summary,
        sch_pcb_sync_diff=sync,
        extra_gaps=gaps,
        notes=[
            "channel=offline_eprj3",
            "record_mapping=PROVISIONAL — simplified component shape, not yet "
            "locked against real .esch2 ATTR/COMPONENT/PAD_NET line records",
            "netlist rebuilt from pin records; cross-check against the official "
            "netlist export before trusting topology-level findings",
        ],
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Parse an .eprj3 project directory into circuit_ir.json (read-only)."
    )
    parser.add_argument("--project", required=True, help="path to the .eprj3 project directory")
    parser.add_argument("--out", help="write IR JSON to this path")
    parser.add_argument("--stdout", action="store_true", help="print IR JSON to stdout")
    parser.add_argument(
        "--data-source",
        default="offline_eprj3",
        choices=["offline_eprj3", "offline_eprj3_fallback"],
        help="value recorded in IR data_source",
    )
    args = parser.parse_args(argv)

    try:
        ir = build_ir_from_project(args.project, data_source=args.data_source)
    except FileNotFoundError as exc:
        print(f"[parse_eprj3] ERROR: {exc}", file=sys.stderr)
        return 2

    text = dump_json(ir, args.out)
    if args.stdout or not args.out:
        print(text)

    cov = ir["coverage"]
    print(
        f"[parse_eprj3] components={len(ir['components'])} nets={len(ir['nets'])} "
        f"domains={','.join(ir['detected_domains']) or '-'} coverage={cov['status']}",
        file=sys.stderr,
    )
    for gap in cov["extra_gaps"]:
        print(f"[parse_eprj3] GAP: {gap}", file=sys.stderr)
    if cov["unknown_record_types"]:
        print(
            "[parse_eprj3] UNKNOWN RECORD TYPES: "
            + ", ".join(cov["unknown_record_types"]),
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
