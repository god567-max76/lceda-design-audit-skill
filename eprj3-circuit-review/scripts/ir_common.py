#!/usr/bin/env python3
"""Shared helpers for the eprj3-circuit-review toolchain.

Responsibilities
----------------
* Normalise raw component / pin / net records into the deterministic
  intermediate representation ``circuit_ir.json`` (schema_version 3.0).
* Detect circuit domains (``detected_domains``) so the host agent only loads
  the ``references/checklist_*.md`` files that actually apply.
* Provide the evidence-existence checks used by the post-hoc anti-hallucination
  gate in ``render_report.py``.

Design rules
------------
* Pure functions, no network, no writes to the EDA project.
* Anything the parser cannot prove is recorded as a coverage gap, never guessed.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

SCHEMA_VERSION = "3.0"

NC_NET = "NC_UNCONNECTED"

#: Values that mean "this pin is intentionally / accidentally unconnected".
NC_TOKENS = {
    "", "-", "nc", "n/c", "no-connect", "noconnect", "unconnected",
    "float", "floating", "open", "none", "null",
}

#: Canonical domain tags. The first three groups map onto the review
#: checklists under ``references/``; ``sch_pcb_sync`` has no checklist of its
#: own and is handled by the coverage / sync section of the report.
DOMAIN_CHECKLIST = {
    "usb_typec": "checklist_interfaces.md",
    "uart_bus": "checklist_interfaces.md",
    "i2c_bus": "checklist_interfaces.md",
    "spi_bus": "checklist_interfaces.md",
    "mcu_core": "checklist_mcu_core.md",
    "crystal": "checklist_mcu_core.md",
    "power_ldo": "checklist_power.md",
    "power_dcdc": "checklist_power.md",
    "protection_sync": "checklist_power.md",
}

SEVERITIES = ("must_fix", "verify_needed", "advisory")

# --------------------------------------------------------------------------
# normalisation
# --------------------------------------------------------------------------


def norm_token(value: Any) -> str:
    """Lower-case, strip and collapse a token for keyword matching."""
    if value is None:
        return ""
    return re.sub(r"[\s\-_]+", "_", str(value).strip().lower())


def is_nc_net(net: Any) -> bool:
    """True when a net value means "not connected"."""
    if net is None:
        return True
    token = norm_token(net).replace("_", "")
    return token in {t.replace("_", "").replace("-", "") for t in NC_TOKENS}


def clean_net(net: Any) -> str:
    """Return a canonical net name, or ``NC_UNCONNECTED``."""
    if is_nc_net(net):
        return NC_NET
    return str(net).strip()


def clean_pin_name(pin_name: Any) -> Optional[str]:
    """Return a trimmed pin name, or ``None`` when the source has none."""
    if pin_name is None:
        return None
    text = str(pin_name).strip()
    return text or None


def normalise_component(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Normalise one component record into the IR component shape."""
    refdes = str(raw.get("refdes") or "").strip()
    pins: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, Optional[str]]] = set()
    for pin in raw.get("pins") or []:
        if not isinstance(pin, dict):
            continue
        pin_id = str(pin.get("pin") or pin.get("number") or "").strip()
        pin_name = clean_pin_name(pin.get("pin_name") or pin.get("name"))
        key = (pin_id, pin_name)
        if key in seen:
            continue
        seen.add(key)
        pins.append({
            "pin": pin_id,
            "pin_name": pin_name,
            "net": clean_net(pin.get("net")),
        })
    return {
        "refdes": refdes,
        "name": str(raw.get("name") or "").strip(),
        "value": str(raw.get("value") or "").strip(),
        "footprint": str(raw.get("footprint") or "").strip(),
        "pins": pins,
    }


def build_nets(components: Sequence[Dict[str, Any]]) -> Dict[str, List[str]]:
    """Rebuild the pin->net map as ``{net: ["U1.PB7", ...]}``.

    ``NC_UNCONNECTED`` pins are deliberately excluded: they carry no topology.
    """
    nets: Dict[str, List[str]] = {}
    for comp in components:
        refdes = comp.get("refdes") or "?"
        for pin in comp.get("pins") or []:
            net = pin.get("net")
            if not net or net == NC_NET:
                continue
            pin_id = pin.get("pin") or pin.get("pin_name") or "?"
            nets.setdefault(net, []).append(f"{refdes}.{pin_id}")
    for net in nets:
        nets[net].sort()
    return dict(sorted(nets.items()))


# --------------------------------------------------------------------------
# domain detection
# --------------------------------------------------------------------------

_PIN_RULES: List[Tuple[str, Tuple[str, ...]]] = [
    ("usb_typec", ("cc1", "cc2", "vbus", "dp", "dm", "d+", "d-", "sbu1", "sbu2")),
    ("uart_bus", ("tx", "rx", "txd", "rxd", "uart_tx", "uart_rx")),
    ("i2c_bus", ("sda", "scl", "i2c_sda", "i2c_scl")),
    ("spi_bus", ("mosi", "miso", "sck", "sclk", "spi_cs", "nss", "csn")),
    ("mcu_core", ("nrst", "rst", "reset", "boot", "boot0", "boot1", "en",
                  "vdd", "vdda", "vbat", "vref", "xtal_in", "xtal_out")),
    ("power_ldo", ("vin", "vout", "adj", "en", "gnd", "tab")),
    ("power_dcdc", ("fb", "sw", "boot", "bst", "comp", "ss", "pg", "sense")),
]

_NAME_RULES: List[Tuple[str, Tuple[str, ...]]] = [
    ("usb_typec", ("type-c", "typec", "usb-c", "usbc", "usb_c")),
    ("power_ldo", ("ldo", "ams1117", "78m05", "7805", "xc6206", "tlv755", "mcp1700")),
    ("power_dcdc", ("mp1584", "mp2315", "tps54", "tps62", "lm2596", "xl4015",
                    "buck", "boost", "dc-dc", "dcdc")),
    ("mcu_core", ("stm32", "esp32", "esp8266", "gd32", "atmega", "at89", "pic1",
                  "rp2040", "nrf52", "msp430", "ch32", "mcu")),
    ("crystal", ("xtal", "crystal", "晶振", "hc-49", "smd-3225", "smd3225")),
    ("protection_sync", ("tvs", "esd", "smaj", "smd1206", "ptc", "fuse", "保险丝",
                         "ppesd", "usbLC6", "lc6")),
]

_NET_RULES: List[Tuple[str, Tuple[str, ...]]] = [
    ("usb_typec", ("vbus", "usb_dp", "usb_dm", "usb_d+", "usb_d-", "cc1", "cc2")),
    ("uart_bus", ("uart", "tx", "rx")),
    ("i2c_bus", ("i2c", "sda", "scl")),
    ("spi_bus", ("spi", "mosi", "miso", "sck", "sclk")),
    ("power_ldo", ("+3v3", "3v3", "+5v", "5v", "vcc", "vdd", "vin", "vout")),
    ("power_dcdc", ("sw", "fb", "bst", "boot")),
]


def detect_domains(
    components: Sequence[Dict[str, Any]],
    nets: Dict[str, List[str]],
    has_pcb: bool = False,
    sync_gap: bool = False,
) -> List[str]:
    """Return the sorted list of circuit domains present in the project."""
    found: Set[str] = set()

    pin_names: Set[str] = set()
    for comp in components:
        for pin in comp.get("pins") or []:
            name = pin.get("pin_name")
            if name:
                pin_names.add(norm_token(name))

    blob = " ".join(
        norm_token(f"{c.get('name', '')} {c.get('value', '')} {c.get('footprint', '')}")
        for c in components
    )

    for domain, keys in _PIN_RULES:
        if any(k in pin_names for k in keys):
            found.add(domain)
    for domain, keys in _NAME_RULES:
        if any(k in blob for k in keys):
            found.add(domain)
    for domain, keys in _NET_RULES:
        for net in nets:
            token = norm_token(net)
            if any(token == k or token.startswith(k + "_") or token.endswith("_" + k)
                   for k in keys):
                found.add(domain)

    # A bare crystal is recognised by its refdes prefix (Y / X) plus 2 pins.
    for comp in components:
        refdes = (comp.get("refdes") or "").upper()
        if refdes[:1] in {"Y", "X"} and len(comp.get("pins") or []) == 2:
            found.add("crystal")

    # Crystal implies an MCU core context only when a clock pin exists; keep the
    # two tags independent so the agent loads the right checklist either way.
    if sync_gap or not has_pcb:
        found.add("protection_sync")

    return sorted(found)


def checklists_for(domains: Iterable[str]) -> List[str]:
    """Map domain tags onto the reference checklist filenames to load."""
    files: List[str] = []
    for domain in domains:
        name = DOMAIN_CHECKLIST.get(domain)
        if name and name not in files:
            files.append(name)
    return files


# --------------------------------------------------------------------------
# coverage
# --------------------------------------------------------------------------


def missing_pin_name_components(components: Sequence[Dict[str, Any]]) -> List[str]:
    """Refdes of components that have at least one pin without a pin name."""
    out: List[str] = []
    for comp in components:
        pins = comp.get("pins") or []
        if not pins:
            continue
        if any(not pin.get("pin_name") for pin in pins):
            out.append(comp.get("refdes") or "?")
    return sorted(out)


def coverage_status(
    missing_pin_names: Sequence[str],
    unknown_record_types: Sequence[str],
    sch_sheets: Sequence[str],
    extra_gaps: Sequence[str] = (),
) -> str:
    """``complete`` only when nothing that affects judgement is missing."""
    if not sch_sheets:
        return "incomplete"
    if missing_pin_names or unknown_record_types or extra_gaps:
        return "incomplete"
    return "complete"


# --------------------------------------------------------------------------
# IR assembly
# --------------------------------------------------------------------------


def build_ir(
    *,
    project_name: str,
    data_source: str,
    components: Sequence[Dict[str, Any]],
    sch_sheets: Sequence[str],
    has_pcb: bool,
    unknown_record_types: Sequence[str] = (),
    eda_client_version: str = "",
    drc_summary: Optional[Dict[str, Any]] = None,
    sch_pcb_sync_diff: Optional[Dict[str, List[str]]] = None,
    extra_gaps: Sequence[str] = (),
    notes: Sequence[str] = (),
) -> Dict[str, Any]:
    """Assemble a schema-3.0 ``circuit_ir.json`` payload."""
    norm_components = [normalise_component(c) for c in components]
    norm_components.sort(key=lambda c: c.get("refdes") or "")
    nets = build_nets(norm_components)
    sync = sch_pcb_sync_diff or {"only_in_sch": [], "only_in_pcb": []}
    sync_gap = bool(sync.get("only_in_sch") or sync.get("only_in_pcb"))
    domains = detect_domains(norm_components, nets, has_pcb=has_pcb, sync_gap=sync_gap)
    missing = missing_pin_name_components(norm_components)
    status = coverage_status(missing, unknown_record_types, sch_sheets, extra_gaps)

    return {
        "schema_version": SCHEMA_VERSION,
        "data_source": data_source,
        "project_meta": {
            "name": project_name,
            "eda_client_version": eda_client_version,
            "official_drc_summary": drc_summary or {
                "available": False, "error_count": None, "warning_count": None,
            },
        },
        "coverage": {
            "status": status,
            "sch_sheets": list(sch_sheets),
            "has_pcb": bool(has_pcb),
            "missing_pin_name_components": missing,
            "unknown_record_types": sorted(set(unknown_record_types)),
            "extra_gaps": list(extra_gaps),
        },
        "detected_domains": domains,
        "checklists": checklists_for(domains),
        "components": norm_components,
        "nets": nets,
        "sch_pcb_sync_diff": {
            "only_in_sch": sorted(sync.get("only_in_sch") or []),
            "only_in_pcb": sorted(sync.get("only_in_pcb") or []),
        },
        "notes": list(notes),
    }


# --------------------------------------------------------------------------
# evidence gate (used by render_report.py)
# --------------------------------------------------------------------------


def evidence_index(ir: Dict[str, Any]) -> Dict[str, Set[str]]:
    """Build the lookup sets the anti-hallucination gate validates against."""
    refdes: Set[str] = set()
    pin_refs: Set[str] = set()
    pin_names: Set[str] = set()
    for comp in ir.get("components") or []:
        rd = comp.get("refdes") or ""
        if rd:
            refdes.add(rd)
        for pin in comp.get("pins") or []:
            if pin.get("pin"):
                pin_refs.add(f"{rd}.{pin['pin']}")
            if pin.get("pin_name"):
                pin_names.add(pin["pin_name"])
                pin_refs.add(f"{rd}.{pin['pin_name']}")
    nets = set((ir.get("nets") or {}).keys())
    nets.add(NC_NET)
    return {
        "refdes": refdes,
        "pin_refs": pin_refs,
        "pin_names": pin_names,
        "nets": nets,
    }


def validate_finding(finding: Dict[str, Any], index: Dict[str, Set[str]]) -> List[str]:
    """Return a list of evidence violations for one finding (empty == clean)."""
    problems: List[str] = []
    for refdes in finding.get("refdes") or []:
        if str(refdes) not in index["refdes"]:
            problems.append(f"refdes not in IR: {refdes}")
    for pin_ref in finding.get("pins") or []:
        text = str(pin_ref)
        if "." in text:
            if text not in index["pin_refs"]:
                problems.append(f"pin reference not in IR: {text}")
        elif text not in index["pin_names"]:
            problems.append(f"pin name not in IR: {text}")
    for net in finding.get("nets") or []:
        if str(net) not in index["nets"]:
            problems.append(f"net not in IR: {net}")
    return problems


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def dump_json(payload: Any, path: Optional[str] = None) -> str:
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False)
    if path:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    return text
