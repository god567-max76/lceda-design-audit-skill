#!/usr/bin/env python3
"""Mode B comparator — v1_ir vs v2_ir -> circuit_diff.json.

Performs deterministic set and graph comparison over two ``circuit_ir.json``
payloads and emits four standard blocks. Every change carries the affected nets
and the neighbouring chips, so the model can reason about consequences without
re-reading the whole schematic.

Blocks
------
* ``added_components`` / ``removed_components`` — with the nets they touch and
  the chips they sit next to.
* ``modified_attributes`` — same refdes, different value / name / footprint.
* ``net_topology_changes`` — pin re-connections, vanished nets, merged nets and
  newly floating pins.

Usage
-----
    python scripts/diff_ir.py --v1 v1_ir.json --v2 v2_ir.json --out diff.json
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any, Dict, List, Optional, Sequence, Set

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ir_common import NC_NET, dump_json, load_json  # noqa: E402

SCHEMA_VERSION = "3.0"
MAX_NEIGHBOURS = 6


def _index_components(ir: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {c["refdes"]: c for c in ir.get("components") or [] if c.get("refdes")}


def _pin_label(key: str) -> str:
    """Human-readable pin identifier from a canonical or alias key."""
    return key.split(":", 1)[1] if key.startswith("name:") else key


def _pin_map(comp: Dict[str, Any]) -> Dict[str, str]:
    """Map each physical pin to its net, one entry per pin.

    The pin id is the canonical key; the pin name is only used as a fallback for
    pins that carry no id. This keeps a single topology entry per physical pin
    instead of one per alias.
    """
    out: Dict[str, str] = {}
    for pin in comp.get("pins") or []:
        net = pin.get("net") or NC_NET
        pin_id = str(pin.get("pin") or "").strip()
        pin_name = str(pin.get("pin_name") or "").strip()
        key = pin_id or pin_name
        if not key:
            continue
        out[key] = net
        if pin_name:
            out.setdefault(f"name:{pin_name}", net)
    # Drop name aliases that duplicate an id-keyed entry for the same pin.
    ids = {k for k in out if not k.startswith("name:")}
    names_by_id = {
        str(p.get("pin") or "").strip(): str(p.get("pin_name") or "").strip()
        for p in comp.get("pins") or []
    }
    used_names = {names_by_id.get(i, "") for i in ids}
    return {k: v for k, v in out.items() if not k.startswith("name:") or k[5:] not in used_names}


def _nets_of(comp: Dict[str, Any]) -> List[str]:
    return sorted({
        pin.get("net") for pin in comp.get("pins") or []
        if pin.get("net") and pin.get("net") != NC_NET
    })


def _neighbours(ir: Dict[str, Any], refdes: str) -> List[Dict[str, str]]:
    """Components sharing at least one net with ``refdes``."""
    comp = _index_components(ir).get(refdes)
    if not comp:
        return []
    nets = set(_nets_of(comp))
    out: List[Dict[str, str]] = []
    for other in ir.get("components") or []:
        if other.get("refdes") == refdes:
            continue
        shared = nets & set(_nets_of(other))
        if shared:
            out.append({
                "refdes": other.get("refdes", ""),
                "name": other.get("name", ""),
                "shared_nets": sorted(shared),
            })
    out.sort(key=lambda n: (-len(n["shared_nets"]), n["refdes"]))
    return out[:MAX_NEIGHBOURS]


def _component_summary(comp: Dict[str, Any], ir: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "refdes": comp.get("refdes", ""),
        "name": comp.get("name", ""),
        "value": comp.get("value", ""),
        "footprint": comp.get("footprint", ""),
        "nets": _nets_of(comp),
        "neighbours": _neighbours(ir, comp.get("refdes", "")),
    }


def _net_members(ir: Dict[str, Any]) -> Dict[str, List[str]]:
    return {net: list(members) for net, members in (ir.get("nets") or {}).items()}


def diff_ir(v1: Dict[str, Any], v2: Dict[str, Any]) -> Dict[str, Any]:
    c1 = _index_components(v1)
    c2 = _index_components(v2)

    added = [_component_summary(c2[r], v2) for r in sorted(set(c2) - set(c1))]
    removed = [_component_summary(c1[r], v1) for r in sorted(set(c1) - set(c2))]

    modified: List[Dict[str, Any]] = []
    for refdes in sorted(set(c1) & set(c2)):
        old, new = c1[refdes], c2[refdes]
        changes = {
            field: {"old": old.get(field, ""), "new": new.get(field, "")}
            for field in ("value", "name", "footprint")
            if (old.get(field, "") or "") != (new.get(field, "") or "")
        }
        if changes:
            modified.append({
                "refdes": refdes,
                "changes": changes,
                "nets": sorted(set(_nets_of(old)) | set(_nets_of(new))),
                "neighbours": _neighbours(v1, refdes) or _neighbours(v2, refdes),
            })

    topology: List[Dict[str, Any]] = []

    # pin-level re-connections on components present in both versions
    for refdes in sorted(set(c1) & set(c2)):
        old_pins, new_pins = _pin_map(c1[refdes]), _pin_map(c2[refdes])
        for key in sorted(set(old_pins) & set(new_pins)):
            if old_pins[key] != new_pins[key]:
                topology.append({
                    "type": "pin_reconnected",
                    "refdes": refdes,
                    "pin": _pin_label(key),
                    "pin_key": key,
                    "old_net": old_pins[key],
                    "new_net": new_pins[key],
                    "neighbours": _neighbours(v1, refdes) or _neighbours(v2, refdes),
                })

    # newly floating pins (were connected, now NC)
    for refdes in sorted(set(c1) & set(c2)):
        old_pins, new_pins = _pin_map(c1[refdes]), _pin_map(c2[refdes])
        for key in sorted(set(old_pins) & set(new_pins)):
            if old_pins[key] != NC_NET and new_pins[key] == NC_NET:
                topology.append({
                    "type": "pin_left_floating",
                    "refdes": refdes,
                    "pin": _pin_label(key),
                    "pin_key": key,
                    "old_net": old_pins[key],
                    "new_net": NC_NET,
                })

    n1, n2 = _net_members(v1), _net_members(v2)
    for net in sorted(set(n1) - set(n2)):
        topology.append({
            "type": "net_removed",
            "net": net,
            "old_members": n1[net],
        })
    for net in sorted(set(n2) - set(n1)):
        topology.append({
            "type": "net_added",
            "net": net,
            "new_members": n2[net],
        })
    for net in sorted(set(n1) & set(n2)):
        if sorted(n1[net]) != sorted(n2[net]):
            topology.append({
                "type": "net_members_changed",
                "net": net,
                "old_members": sorted(n1[net]),
                "new_members": sorted(n2[net]),
                "added_members": sorted(set(n2[net]) - set(n1[net])),
                "removed_members": sorted(set(n1[net]) - set(n2[net])),
            })

    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "diff-review",
        "v1": {
            "project": (v1.get("project_meta") or {}).get("name", ""),
            "data_source": v1.get("data_source", ""),
            "coverage": (v1.get("coverage") or {}).get("status", ""),
        },
        "v2": {
            "project": (v2.get("project_meta") or {}).get("name", ""),
            "data_source": v2.get("data_source", ""),
            "coverage": (v2.get("coverage") or {}).get("status", ""),
        },
        "added_components": added,
        "removed_components": removed,
        "modified_attributes": modified,
        "net_topology_changes": topology,
        "summary": {
            "added_components": len(added),
            "removed_components": len(removed),
            "modified_attributes": len(modified),
            "net_topology_changes": len(topology),
        },
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Diff two circuit_ir.json payloads.")
    parser.add_argument("--v1", required=True, help="baseline IR JSON")
    parser.add_argument("--v2", required=True, help="revised IR JSON")
    parser.add_argument("--out", help="write circuit_diff.json here")
    parser.add_argument("--stdout", action="store_true", help="print diff JSON to stdout")
    args = parser.parse_args(argv)

    try:
        v1 = load_json(args.v1)
        v2 = load_json(args.v2)
    except (OSError, ValueError) as exc:
        print(f"[diff_ir] ERROR: {exc}", file=sys.stderr)
        return 2

    payload = diff_ir(v1, v2)
    text = dump_json(payload, args.out)
    if args.stdout or not args.out:
        print(text)
    print(f"[diff_ir] summary={payload['summary']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
