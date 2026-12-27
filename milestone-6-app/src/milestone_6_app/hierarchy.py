"""ISA-95 hierarchy as data — the tree every event resolves against (3.1).

``hierarchy.json`` is the contract (data, not code): the IEC 62264-2
physical asset model — enterprise → site → area → work-center → machine —
plus the placement rules that key the registry's asset kinds onto the
tree. The registry keys asset ids to hierarchy paths; this module is the
only reader of the contract, and it fails closed everywhere: an
unresolved event is a **loud failure**, never a silent drop.

Resolution principles (documented decisions, MISSION verification log):

- **Subject first.** An event's path hangs on the entity whose state it
  changes — the first present of ``entity_id``, ``can_id``, ``box_out_id``,
  ``source_entity_id``, ``parent_id``. ``entity_packed`` names the can
  being packed (subject) and the box it lands in (reference — still
  checked, still must exist).
- **Position = last step.** Flow entities hang at the work-center of
  their last passed step (created step if none) — the process-segment
  view over the equipment skeleton. Material entities are not equipment;
  their hierarchy position is *where they are in the flow*.
- **Machines attach as themselves.** ``camera_source``: the entity id IS
  the node (``CAM-224`` is a declared machine under the cut station).
- **Documents are not equipment.** Orders, invoices, deliveries, the
  emergency pool, the telemetry stream (``cold_store`` readings carry a
  zone but no entity and no step) resolve to the site. Inventing a
  position for them would be fabrication.
- **Count boundaries carry a step and no entity** → the work-center of
  that step (the step→node map is derived from the placements, never
  duplicated as a second table).
- **Floor exits are declared, not guessed.** ``boundary_steps`` (the
  ``shipped`` count: verification happens at the gate, the goods have
  left the floor) resolves to its declared node. An UNdeclared step is
  still a loud failure — the data answers, the code stays strict.
- **Shipments leave one dock.** ``order_shipped``'s ``box_out_ids`` must
  all resolve to the *same* work-center, or the event is unresolved — a
  shipment spanning docks is an anomaly, and anomalies are loud here.
- Every entity reference on every record must be known **at that point
  in the log** (created earlier, or a declared machine). A dangling
  reference breaks the chain of custody and fails loudly — the same
  spirit as the watchdog's lineage checks, enforced at the hierarchy.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

from . import registry
from .store import iter_jsonl
from .zones import STEP_ZONE

HIERARCHY_PATH = Path(__file__).resolve().parent / "hierarchy.json"

# Subject preference: the entity whose state the event changes, most
# specific first. Singular registry reference fields (registry.py
# _ENTITY_REF_FIELDS) + the one list field the log carries.
_SUBJECT_FIELDS = ("entity_id", "can_id", "box_out_id",
                   "source_entity_id", "parent_id")
_LIST_REF_FIELDS = ("box_out_ids",)
_ALL_REF_FIELDS = _SUBJECT_FIELDS + _LIST_REF_FIELDS


class HierarchyError(ValueError):
    """The hierarchy contract is broken, or an event cannot resolve.

    Both are loud by design: a broken contract means the tree and the
    model drifted apart; an unresolvable event means the chain of
    custody is broken. Neither may pass silently.
    """


# ---------------------------------------------------------------------------
# the tree
# ---------------------------------------------------------------------------
def load_hierarchy(path: str | Path | None = None) -> dict:
    """Load and structurally validate the hierarchy contract."""
    path = Path(path) if path else HIERARCHY_PATH
    try:
        tree = json.loads(path.read_text())
    except FileNotFoundError as exc:
        raise HierarchyError(f"hierarchy contract missing: {path}") from exc
    except json.JSONDecodeError as exc:
        raise HierarchyError(f"hierarchy contract is not valid JSON: {exc}") from exc
    _validate_tree(tree, path)
    return tree


def _validate_tree(tree: dict, path: Path) -> None:
    levels = tree.get("levels") or []
    root_level = tree.get("root_level")
    nodes = tree.get("nodes")
    if not levels or not nodes:
        raise HierarchyError(f"{path}: contract needs levels and nodes")
    if root_level not in levels:
        raise HierarchyError(f"{path}: root_level {root_level!r} not in levels")

    by_id: dict[str, dict] = {}
    for node in nodes:
        nid = node.get("id")
        if not nid or nid in by_id:
            raise HierarchyError(f"{path}: duplicate or missing node id {nid!r}")
        if node.get("level") not in levels:
            raise HierarchyError(
                f"{path}: node {nid!r} has undeclared level {node.get('level')!r}")
        by_id[nid] = node

    roots = [n for n in nodes if not n.get("parent")]
    if len(roots) != 1:
        raise HierarchyError(
            f"{path}: exactly one root required, found {len(roots)}")
    if roots[0].get("level") != root_level:
        raise HierarchyError(
            f"{path}: root {roots[0].get('id')!r} is not at root_level "
            f"{root_level!r}")

    # The ISA-95 ladder is strict: a parent sits exactly one level above
    # its child. Skipping levels (machine directly under site) is drift,
    # and drift here means the model and the tree disagree about the floor.
    for node in nodes:
        parent = node.get("parent")
        if parent is None:
            continue
        if parent not in by_id:
            raise HierarchyError(
                f"{path}: node {node['id']!r} cites missing parent {parent!r}")
        p_level = levels.index(by_id[parent]["level"])
        c_level = levels.index(node["level"])
        if p_level != c_level - 1:
            raise HierarchyError(
                f"{path}: node {node['id']!r} ({node['level']}) under "
                f"{parent!r} ({by_id[parent]['level']}) — parent must sit "
                f"exactly one level above (ISA-95 ladder)")


def node_path(tree: dict, node_id: str) -> list[dict]:
    """Ancestor chain from the root down to (and including) node_id."""
    levels = tree["levels"]
    by_id = {n["id"]: n for n in tree["nodes"]}
    chain: list[dict] = []
    seen: set[str] = set()
    cur = by_id.get(node_id)
    if cur is None:
        raise HierarchyError(f"unknown node {node_id!r}")
    while cur is not None:
        if cur["id"] in seen:
            raise HierarchyError(f"cycle at {cur['id']!r}")
        seen.add(cur["id"])
        chain.append(cur)
        cur = by_id.get(cur["parent"]) if cur.get("parent") else None
    chain.reverse()
    _ = levels  # level monotonicity already enforced at load
    return chain


def path_ids(tree: dict, node_id: str) -> list[str]:
    """The ancestor chain as node ids, root first — the resolution report's shape."""
    return [a["id"] for a in node_path(tree, node_id)]


# ---------------------------------------------------------------------------
# entity index — the fold that knows who exists and where they stand
# ---------------------------------------------------------------------------
@dataclass
class EntityRow:
    entity_id: str
    kind: str
    step: str | None        # last step (created step, then each passed)
    created_line: int
    ended: bool = False     # rejected/disposed: position frozen, still known
    order_id: str | None = None   # lineage: which order this unit serves


class EntityIndex:
    """Incremental fold of entity lifecycle events, in log order.

    Log order IS causal order (append-only discipline), so "known at
    this point" is a fold prefix — no timestamps needed, no drift
    possible between the index and the log.
    """

    def __init__(self) -> None:
        self.entities: dict[str, EntityRow] = {}

    def ingest(self, record: dict, line_number: int) -> None:
        etype = record.get("type")
        payload = record.get("payload") or {}
        if etype == "entity_created":
            entity_id = payload.get("entity_id") or ""
            kind = payload.get("kind") or ""
            if entity_id and kind in registry.KINDS:
                self.entities[entity_id] = EntityRow(
                    entity_id=entity_id, kind=kind,
                    step=payload.get("step"), created_line=line_number,
                    order_id=payload.get("order_id"))
        elif etype == "entity_step_passed":
            row = self.entities.get(payload.get("entity_id") or "")
            if row is not None and payload.get("step"):
                row.step = payload["step"]
        elif etype in ("entity_rejected", "entity_disposed"):
            row = self.entities.get(payload.get("entity_id") or "")
            if row is not None:
                row.ended = True
        # source_online births camera_source instances, but self-attach
        # kinds resolve against declared tree nodes — no index needed.


# ---------------------------------------------------------------------------
# resolution
# ---------------------------------------------------------------------------
@dataclass
class Resolution:
    path: list[str]          # node ids, root first (position node included)
    basis: str               # entity | entity-list | step | document | machine
    subject: str | None      # the entity the path hangs on (if any)


class Unresolved:
    def __init__(self, reason: str) -> None:
        self.reason = reason


def _kind_of(entity_id: str) -> str | None:
    for kind in registry.KINDS.values():
        if (entity_id == kind.id_prefix
                or entity_id.startswith(kind.id_prefix + "-")):
            return kind.name
    return None


def step_center_map(tree: dict) -> dict[str, str]:
    """step → work-center node, derived from the placements (never a second table).

    Public API: statemachine.py folds machine state off the same map —
    one derivation, two consumers, no drift between them.
    """
    union: dict[str, str] = {}
    for kind, placement in (tree.get("placements") or {}).items():
        for step, node in (placement.get("steps") or {}).items():
            if step in union and union[step] != node:
                raise HierarchyError(
                    f"step {step!r} maps to {union[step]!r} and {node!r} "
                    f"across placements — ambiguous position")
            union[step] = node
    return union


def resolve_record(record: dict, index: EntityIndex, tree: dict,
                   line_number: int = 0) -> Resolution | Unresolved:
    """Resolve one event to a hierarchy path — or say why it cannot."""
    payload = record.get("payload") or {}
    placements = tree.get("placements") or {}
    by_id = {n["id"]: n for n in tree["nodes"]}

    def entity_position(entity_id: str) -> tuple[str, str] | Unresolved:
        """(node_id, basis) for a known entity — placement rules apply."""
        kind = _kind_of(entity_id)
        if kind is None:
            return Unresolved(f"entity {entity_id!r} matches no declared kind")
        placement = placements.get(kind)
        if placement is None:
            return Unresolved(
                f"entity kind {kind!r} (of {entity_id!r}) has no placement")
        if placement.get("attach") == "self":
            node = by_id.get(entity_id)
            if node is None or node.get("kind") != kind:
                return Unresolved(
                    f"self-attach kind {kind!r}: {entity_id!r} is not a "
                    f"declared machine node of that kind")
            return entity_id, "machine"
        row = index.entities.get(entity_id)
        if row is None:
            return Unresolved(
                f"entity {entity_id!r} referenced but never created at "
                f"line {line_number}")
        step = row.step
        if not step:
            return Unresolved(
                f"entity {entity_id!r} ({kind}) has no step position")
        node = (placement.get("steps") or {}).get(step)
        if node is None:
            return Unresolved(
                f"entity {entity_id!r} ({kind}) at step {step!r} which is "
                f"not in its placement map")
        return node, "entity"

    # 1. every reference must be known — the chain of custody check runs
    #    over ALL reference fields, not just the subject.
    for field in _ALL_REF_FIELDS:
        value = payload.get(field)
        values = value if isinstance(value, list) else [value] if value else []
        for v in values:
            if not isinstance(v, str) or not v:
                continue
            pos = entity_position(v)
            if isinstance(pos, Unresolved):
                return pos

    # 2. the subject: first present reference field, most specific first.
    for field in _SUBJECT_FIELDS:
        value = payload.get(field)
        if isinstance(value, str) and value:
            node, basis = entity_position(value)
            if isinstance(node, Unresolved):
                return node
            return Resolution(path=path_ids(tree, node), basis=basis,
                              subject=value)

    # 3. list references (order_shipped): all must share one node.
    for field in _LIST_REF_FIELDS:
        value = payload.get(field)
        if isinstance(value, list) and value:
            nodes = set()
            for v in value:
                node, _basis = entity_position(v)
                if isinstance(node, Unresolved):
                    return node
                nodes.add(node)
            if len(nodes) > 1:
                return Unresolved(
                    f"shipment spans work-centers {sorted(nodes)} — a "
                    f"shipment leaves one dock")
            node = nodes.pop()
            return Resolution(path=path_ids(tree, node),
                              basis="entity-list", subject=None)

    # 4. step-only events (count boundaries): the step's work-center.
    step = payload.get("step")
    if isinstance(step, str) and step:
        node = step_center_map(tree).get(step)
        if node is not None:
            return Resolution(path=path_ids(tree, node), basis="step",
                              subject=None)
        # Declared boundary steps (post-floor, e.g. the shipped count)
        # answer through the contract — an UNdeclared step still fails loud.
        boundary = (tree.get("boundary_steps") or {}).get(step)
        if boundary and boundary.get("node") in by_id:
            return Resolution(path=path_ids(tree, boundary["node"]),
                              basis="boundary", subject=None)
        return Unresolved(f"step {step!r} maps to no work-center and is "
                          f"not a declared boundary step")

    # 5. plant-level documents resolve to the site — not fabrication.
    doc = (tree.get("document_events") or {}).get("node")
    if doc is None or doc not in by_id:
        return Unresolved("document_events node missing from tree")
    return Resolution(path=path_ids(tree, doc), basis="document",
                      subject=None)


def resolve_log(events_path: str | Path,
                hierarchy_path: str | Path | None = None) -> dict:
    """Resolve every event of a canonical log — loud on any failure.

    One pass: the entity index folds as the scan proceeds, so a
    reference is checked against the log state *at that line* — the
    append-only discipline applied to the hierarchy.
    """
    tree = load_hierarchy(hierarchy_path)
    index = EntityIndex()
    unresolved: list[dict] = []
    by_basis: dict[str, int] = {}
    by_path: dict[str, int] = {}
    events = 0
    for line_number, record in iter_jsonl(events_path):
        events += 1
        index.ingest(record, line_number)
        result = resolve_record(record, index, tree, line_number)
        if isinstance(result, Unresolved):
            unresolved.append({
                "line": line_number,
                "event_id": record.get("event_id"),
                "type": record.get("type"),
                "reason": result.reason,
            })
        else:
            by_basis[result.basis] = by_basis.get(result.basis, 0) + 1
            key = "/".join(result.path)
            by_path[key] = by_path.get(key, 0) + 1
    return {
        "hierarchy_version": tree.get("hierarchy_version"),
        "registry_version": registry.REGISTRY_VERSION,
        "path": str(events_path),
        "events": events,
        "resolved": events - len(unresolved),
        "unresolved": unresolved,
        "by_basis": dict(sorted(by_basis.items())),
        "by_path": dict(sorted(by_path.items())),
    }


# ---------------------------------------------------------------------------
# consistency: contract ↔ registry ↔ floor vocabulary
# ---------------------------------------------------------------------------
def check_consistency() -> dict:
    """The contract cannot drift from the model or the floor, silently."""
    problems: list[str] = []
    tree = load_hierarchy()
    levels = tree["levels"]
    by_id = {n["id"]: n for n in tree["nodes"]}
    placements = tree.get("placements") or {}

    if tree.get("registry_version") != registry.REGISTRY_VERSION:
        problems.append(
            f"contract pins registry {tree.get('registry_version')!r}, "
            f"model is {registry.REGISTRY_VERSION!r}")

    for kind_name in registry.KINDS:
        if kind_name not in placements:
            problems.append(f"registry kind {kind_name!r} has no placement")

    for kind_name, placement in placements.items():
        if kind_name not in registry.KINDS:
            problems.append(f"placement for undeclared kind {kind_name!r}")
            continue
        if placement.get("attach") == "step":
            for step, node in (placement.get("steps") or {}).items():
                if node not in by_id:
                    problems.append(
                        f"{kind_name} step {step!r} → unknown node {node!r}")
                elif by_id[node]["level"] != "work-center":
                    problems.append(
                        f"{kind_name} step {step!r} → {node!r} is not a "
                        f"work-center")
        elif placement.get("attach") == "self":
            machines = [n for n in tree["nodes"]
                        if n.get("kind") == kind_name]
            if not machines:
                problems.append(
                    f"self-attach kind {kind_name!r} declares no machine "
                    f"nodes")

    doc = (tree.get("document_events") or {}).get("node")
    if doc not in by_id:
        problems.append(f"document_events node {doc!r} not in tree")

    # The step vocabulary is the ported floor's: every declared placement
    # step must be a physical zone step, and every zone step must have a
    # placement. Drift in either direction is caught here.
    union = step_center_map(tree)
    zone_steps = set(STEP_ZONE)
    for step in set(union) - zone_steps:
        problems.append(f"placement step {step!r} is not a floor step")
    for step in zone_steps - set(union):
        problems.append(f"floor step {step!r} has no placement")

    # Declared boundary steps must point at a real node and must not
    # collide with the placement union (ambiguity = drift).
    for step, boundary in (tree.get("boundary_steps") or {}).items():
        if boundary.get("node") not in by_id:
            problems.append(
                f"boundary step {step!r} → unknown node "
                f"{boundary.get('node')!r}")
        if step in union:
            problems.append(
                f"boundary step {step!r} also maps to a work-center via "
                f"placements — ambiguous position")

    level_counts: dict[str, int] = {}
    for node in tree["nodes"]:
        level_counts[node["level"]] = level_counts.get(node["level"], 0) + 1
    return {
        "consistent": not problems,
        "problems": problems,
        "hierarchy_version": tree.get("hierarchy_version"),
        "registry_version": registry.REGISTRY_VERSION,
        "nodes": len(tree["nodes"]),
        "levels": dict(sorted(level_counts.items())),
        "placements": len(placements),
        "step_union": dict(sorted(union.items())),
    }


def dump() -> dict:
    """The tree + placements as JSON-serializable data (gate evidence)."""
    tree = load_hierarchy()
    return {
        "hierarchy_version": tree.get("hierarchy_version"),
        "registry_version": registry.REGISTRY_VERSION,
        "levels": tree["levels"],
        "nodes": [
            {**n, "path": [a["id"] for a in node_path(tree, n["id"])]}
            for n in tree["nodes"]
        ],
        "placements": tree.get("placements"),
        "document_events": tree.get("document_events"),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m6-hierarchy",
        description="ISA-95 hierarchy as data: dump the tree, resolve a "
                    "canonical log against it, or check contract "
                    "consistency.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("dump", help="print the tree + placements as JSON")
    p_resolve = sub.add_parser("resolve", help="resolve a log's events")
    p_resolve.add_argument("--events", required=True)
    p_check = sub.add_parser("check", help="contract ↔ registry ↔ floor "
                                           "consistency report")
    args = parser.parse_args(argv)

    try:
        if args.command == "dump":
            print(json.dumps(dump(), indent=2, sort_keys=True))
            return 0
        if args.command == "resolve":
            report = resolve_log(args.events)
            print(json.dumps(report, indent=2, sort_keys=True))
            return 1 if report["unresolved"] else 0
        report = check_consistency()
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["consistent"] else 1
    except HierarchyError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

__all__ = [
    "HierarchyError", "EntityIndex", "EntityRow", "Resolution", "Unresolved",
    "load_hierarchy", "node_path", "path_ids", "step_center_map",
    "resolve_record", "resolve_log",
    "check_consistency", "dump", "main",
]
