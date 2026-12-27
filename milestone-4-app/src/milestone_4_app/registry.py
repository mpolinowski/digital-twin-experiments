"""Formal asset model — the schema everything else keys off (ROADMAP 2.1).

Declared once, validated everywhere. The registry carries the four things
ROADMAP 2.1 names:

- **entity types** with the Ditto attributes/telemetry split: *attributes*
  are static per instance (kind, lineage, origin — what an asset IS),
  *telemetry* is the dynamic observation dimensions it accumulates (what
  an asset's sensors SAY about it over time);
- **hierarchy constraints**: which parent kinds an entity may hang from,
  and the id prefix that encodes it on the wire;
- **control-vs-input classification** (NIST AMS 300-1 convention):
  ``control`` = invariant per run (recipe, setpoints — changing it changes
  what the plant is *asked* to do); ``input`` = per-instance observation
  (lot id, sensor sample, detection — changing it changes what the plant
  *is doing*). Documented here as the convention; applied per adapter
  field in ``mapping.json`` (L2) once the adapter exists.

The versioning key is ``REGISTRY_VERSION``: every consumer (migration
test, health doc, retention snapshot) stamps the model version it was
built against, so a model change is never silent.

This module declares and validates; it never emits. The canonical log
stays the source of truth — the registry is the contract events are
validated against, not a second store.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

# --- versioning key ---------------------------------------------------------
# Bump policy: MAJOR = breaking model change (existing logs stop validating),
# MINOR = new entity kind / event class, PATCH = classification or doc fix.
#
# 3.1.0 (L2): model finalized against the locked source interface spec —
# `detection` is camera_source *telemetry*, not an entity kind (a detection
# has no lifecycle and no lineage of its own; correlation is a read-side
# concern, so `detection_observed` carries family=camera_source). No
# committed log contains ingestion events, so nothing stops validating.
# `snapshot_captured` declared for the L2 adapter; entity-reference
# validation hardened (every *_id field must resolve to a declared kind).
REGISTRY_VERSION = "3.1.0"

# Control-vs-input roles (NIST AMS 300-1 convention, applied in mapping.json).
CONTROL = "control"
INPUT = "input"

# Provenance phases: "plant" = ported from milestone-1-app (verified there),
# "ingestion" = m3-native sources (declared now so the schema keys off them;
# their events arrive with the L2 adapter and L3 lifecycle).
PHASE_PLANT = "plant"
PHASE_INGESTION = "ingestion"


@dataclass(frozen=True)
class EntityKind:
    """One declared asset type on the floor (or, for ingestion kinds, on
    the wire)."""

    name: str
    id_prefix: str                    # wire encoding of lineage (PIN-xxx)
    created_by: tuple[str, ...]       # event classes that birth an instance
    attributes: tuple[str, ...]       # static per instance (Ditto attributes)
    telemetry: tuple[str, ...]        # dynamic observation dimensions
    parent_kinds: tuple[str, ...]     # allowed parent kinds; () = root
    ends: tuple[str, ...]             # event classes that retire the instance


@dataclass(frozen=True)
class EventClass:
    """One declared event type."""

    name: str
    family: str        # entity kind it describes; "*" = plant-level document
    role: str          # CONTROL | INPUT
    phase: str         # PHASE_PLANT | PHASE_INGESTION


# --- entity kinds -------------------------------------------------------------
# Plant floor entities (ported from m1 — the lineage the migration test
# replays). Spare units (PIN-SPARE-nnn, CAN-SPARE-nnn) share their stage's
# prefix family and inherit the failed unit's parent lot, so the hierarchy
# constraints cover them unchanged.
KINDS: dict[str, EntityKind] = {
    k.name: k
    for k in (
        EntityKind(
            name="box_in", id_prefix="BOXIN",
            created_by=("entity_created",),
            attributes=("kind", "order_id", "origin", "step"),
            telemetry=(),
            parent_kinds=(),
            ends=(),
        ),
        EntityKind(
            name="pineapple", id_prefix="PIN",
            created_by=("entity_created",),
            attributes=("kind", "order_id", "parent_id", "origin", "step"),
            telemetry=("size", "colour", "damage", "defects",
                       "discolouration", "cut_ok"),
            parent_kinds=("box_in",),
            ends=("entity_rejected", "entity_disposed"),
        ),
        EntityKind(
            name="can", id_prefix="CAN",
            created_by=("entity_created",),
            attributes=("kind", "order_id", "parent_id", "origin", "step"),
            telemetry=("seal", "label", "dents", "fill", "contents"),
            parent_kinds=("pineapple",),
            ends=("entity_rejected", "entity_disposed"),
        ),
        EntityKind(
            name="box_out", id_prefix="BOXOUT",
            created_by=("entity_created",),
            attributes=("kind", "order_id", "origin", "step"),
            telemetry=("weight_g", "label_match", "exterior_defects"),
            parent_kinds=(),
            ends=(),
        ),
        # Ingestion-side assets — declared so the schema keys off them from
        # day one; the id scheme is provisional until L2 fixes it on the wire.
        EntityKind(
            name="camera_source", id_prefix="CAM",
            created_by=("source_online",),
            attributes=("mqtt_id", "ip", "model"),
            telemetry=("detections", "last_seen"),
            parent_kinds=(),
            ends=("source_offline",),
        ),
    )
}

# --- event classes -------------------------------------------------------------
# The 17 plant classes are exactly the vocabulary of m1's committed log
# (migration-tested); the exception-machinery classes are exercised by the
# seeded injections. The ingestion classes are declared ahead of L2/L3.
#
# Role convention (AMS 300-1): CONTROL directs or adjudicates the run
# (documents, setpoints, human decisions); INPUT reports what the plant
# did or observed (lifecycle, sensor samples, documents' verification).
_CLASSES = (
    # commercial documents (family = document, no floor lineage)
    EventClass("order_placed", "*", CONTROL, PHASE_PLANT),
    EventClass("po_placed", "*", CONTROL, PHASE_PLANT),
    EventClass("invoice_issued", "*", CONTROL, PHASE_PLANT),
    EventClass("delivery_arrived", "*", INPUT, PHASE_PLANT),
    EventClass("delivery_verified", "*", INPUT, PHASE_PLANT),
    EventClass("ocr_completed", "*", INPUT, PHASE_PLANT),
    EventClass("three_way_match", "*", INPUT, PHASE_PLANT),
    EventClass("payment_settled", "*", INPUT, PHASE_PLANT),
    EventClass("order_shipped", "box_out", INPUT, PHASE_PLANT),
    # floor entities and their lifecycle
    EventClass("entity_created", "*", INPUT, PHASE_PLANT),
    EventClass("entity_step_passed", "*", INPUT, PHASE_PLANT),
    EventClass("entity_packed", "*", INPUT, PHASE_PLANT),
    EventClass("entity_rejected", "*", INPUT, PHASE_PLANT),
    EventClass("entity_disposed", "*", INPUT, PHASE_PLANT),
    EventClass("entity_reinstated", "*", INPUT, PHASE_PLANT),
    # observations
    EventClass("inspection_recorded", "*", INPUT, PHASE_PLANT),
    EventClass("count_checked", "*", INPUT, PHASE_PLANT),
    EventClass("telemetry_read", "*", INPUT, PHASE_PLANT),
    # exception machinery
    EventClass("escalation_opened", "*", INPUT, PHASE_PLANT),
    EventClass("escalation_resolved", "*", CONTROL, PHASE_PLANT),
    EventClass("disposal_recorded", "*", CONTROL, PHASE_PLANT),
    EventClass("finding_reported", "*", INPUT, PHASE_PLANT),
    EventClass("finding_resolved", "*", CONTROL, PHASE_PLANT),
    # emergency pool ledger
    EventClass("emergency_stock_set", "*", CONTROL, PHASE_PLANT),
    EventClass("emergency_draw", "*", CONTROL, PHASE_PLANT),
    EventClass("emergency_return", "*", CONTROL, PHASE_PLANT),
    EventClass("emergency_reorder_in", "*", CONTROL, PHASE_PLANT),
    # cycle
    EventClass("cycle_closed", "*", CONTROL, PHASE_PLANT),
    # ingestion lifecycle (L2/L3) — declared, not yet emitted
    EventClass("source_online", "camera_source", CONTROL, PHASE_INGESTION),
    EventClass("source_offline", "camera_source", INPUT, PHASE_INGESTION),
    EventClass("source_gap", "camera_source", INPUT, PHASE_INGESTION),
    EventClass("heartbeat", "camera_source", INPUT, PHASE_INGESTION),
    EventClass("detection_observed", "camera_source", INPUT, PHASE_INGESTION),
    EventClass("snapshot_captured", "camera_source", INPUT, PHASE_INGESTION),
)
CLASSES: dict[str, EventClass] = {c.name: c for c in _CLASSES}

# Payload fields that carry entity references — every string value must
# resolve to a declared kind prefix (lineage is encoded in the id itself).
_ENTITY_REF_FIELDS = ("entity_id", "parent_id", "box_out_id", "can_id",
                      "source_entity_id")


# --- validation ----------------------------------------------------------------
def _prefix_matches(entity_id: str, kind: EntityKind) -> bool:
    return (entity_id == kind.id_prefix
            or entity_id.startswith(kind.id_prefix + "-"))


def _kind_of_prefix(entity_id: str) -> EntityKind | None:
    for kind in KINDS.values():
        if _prefix_matches(entity_id, kind):
            return kind
    return None


def validate_record(record: dict) -> list[str]:
    """Violations found in one ``(at, event_id, type, payload)`` record."""
    problems: list[str] = []
    etype = record.get("type")
    payload = record.get("payload") or {}
    if etype not in CLASSES:
        problems.append(f"undeclared event type {etype!r}")
        return problems  # nothing else about this record is checkable

    # Every entity reference on every record resolves to a declared kind.
    for field_name in _ENTITY_REF_FIELDS:
        value = payload.get(field_name)
        if isinstance(value, str) and value and not _kind_of_prefix(value):
            problems.append(
                f"{field_name} {value!r} does not match any declared "
                f"entity kind prefix")

    if etype == "entity_created":
        kind_name = payload.get("kind")
        kind = KINDS.get(kind_name or "")
        if kind is None:
            problems.append(f"entity_created with undeclared kind "
                            f"{kind_name!r}")
            return problems
        entity_id = payload.get("entity_id") or ""
        if not _prefix_matches(entity_id, kind):
            problems.append(
                f"entity_id {entity_id!r} does not match kind {kind.name!r} "
                f"(expected prefix {kind.id_prefix!r})")
        parent_id = payload.get("parent_id")
        if parent_id:
            parent_kind = _kind_of_prefix(parent_id)
            if parent_kind is None:
                problems.append(
                    f"entity_id {entity_id!r} parent {parent_id!r} matches "
                    f"no declared kind")
            elif parent_kind.name not in kind.parent_kinds:
                problems.append(
                    f"entity_id {entity_id!r} parent {parent_id!r} violates "
                    f"hierarchy (allowed: {sorted(kind.parent_kinds)})")
        elif kind.parent_kinds:
            problems.append(
                f"entity_id {entity_id!r} of kind {kind.name!r} requires a "
                f"parent (allowed: {sorted(kind.parent_kinds)})")
    return problems


def validate_log(path: str | Path) -> dict:
    """Validate every record of a canonical log against the declared model.

    Uses the ported store's ``iter_jsonl`` — same torn-tail discipline as
    every other consumer, so a log with crash debris validates exactly what
    a replay would see.
    """
    from .store import iter_jsonl  # ported module; import kept local so the
    # registry stays importable without a store on disk.

    violations: list[str] = []
    by_type: dict[str, int] = {}
    events = 0
    for line_number, record in iter_jsonl(path):
        events += 1
        by_type[record.get("type", "?")] = (
            by_type.get(record.get("type", "?"), 0) + 1)
        for problem in validate_record(record):
            violations.append(f"line {line_number}: {problem}")
    undeclared = sorted(set(by_type) - set(CLASSES))
    return {
        "registry_version": REGISTRY_VERSION,
        "path": str(path),
        "events": events,
        "by_type": dict(sorted(by_type.items())),
        "undeclared_types": undeclared,
        "violations": violations,
    }


def dump() -> dict:
    """The full model as JSON-serializable data (gate evidence)."""
    return {
        "registry_version": REGISTRY_VERSION,
        "conventions": {
            "control_vs_input": {
                CONTROL: "invariant per run (recipe, setpoints)",
                INPUT: "per-instance observation (lot id, sample, detection)",
            },
            "attributes_vs_telemetry": {
                "attributes": "static per instance (Ditto attributes)",
                "telemetry": "dynamic observation dimensions (Ditto features)",
            },
        },
        "entity_kinds": [
            {
                "name": k.name,
                "id_prefix": k.id_prefix,
                "created_by": list(k.created_by),
                "attributes": list(k.attributes),
                "telemetry": list(k.telemetry),
                "parent_kinds": list(k.parent_kinds),
                "ends": list(k.ends),
            }
            for k in KINDS.values()
        ],
        "event_classes": [
            {"name": c.name, "family": c.family, "role": c.role,
             "phase": c.phase}
            for c in CLASSES.values()
        ],
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="m4-registry",
        description="Dump the declared asset model, or validate a canonical "
                    "log against it.")
    parser.add_argument("--dump", action="store_true",
                        help="print the declared asset model as JSON "
                             "(default when --validate is absent)")
    parser.add_argument("--validate", metavar="EVENTS_JSONL", default=None,
                        help="validate a canonical log; exits 1 on violations")
    args = parser.parse_args(argv)

    if args.validate:
        report = validate_log(args.validate)
        print(json.dumps(report, indent=2, sort_keys=True))
        if report["violations"] or report["undeclared_types"]:
            raise SystemExit(1)
        return
    print(json.dumps(dump(), indent=2, sort_keys=True))


__all__ = [
    "REGISTRY_VERSION", "CONTROL", "INPUT", "KINDS", "CLASSES",
    "EntityKind", "EventClass", "validate_record", "validate_log", "dump",
    "main",
]