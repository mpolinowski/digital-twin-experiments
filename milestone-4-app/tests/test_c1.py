"""C1 — ISA-95 hierarchy as data.

No mocks, no network: the positive proofs run over the REAL committed
logs (m1's canonical event log, m3's committed ingestion log) — a
hierarchy that only resolves synthetic data proves nothing. The
negative proofs are synthetic by necessity: you cannot fabricate a
broken chain of custody out of honest data, and the whole point of the
gate is that a broken chain fails LOUD instead of passing silently.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from milestone_4_app import hierarchy, registry
from milestone_4_app.zones import STEP_ZONE

APP_DIR = Path(__file__).resolve().parents[1]
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"
M3_INGEST_LOG = APP_DIR.parent / "milestone-3-app" / "run" / "ingest.jsonl"

SITE_PATH = ["ENT-1", "SITE-1"]


def _entity_created(entity_id: str, kind: str, step: str, **extra) -> dict:
    return {
        "at": "2026-12-25T06:00:00",
        "event_id": "EV-TEST",
        "type": "entity_created",
        "payload": {"entity_id": entity_id, "kind": kind, "step": step,
                    **extra},
    }


def _step_passed(entity_id: str, step: str) -> dict:
    return {
        "at": "2026-12-25T07:00:00",
        "event_id": "EV-TEST",
        "type": "entity_step_passed",
        "payload": {"entity_id": entity_id, "step": step},
    }


# ---------------------------------------------------------------------------
# the contract itself — data, not code
# ---------------------------------------------------------------------------
def test_hierarchy_contract_loads_with_strict_isa95_ladder():
    # GIVEN the shipped contract:
    tree = hierarchy.load_hierarchy()

    # THEN it declares the formal levels, one root, and no skipped rungs:
    assert tree["levels"] == ["enterprise", "site", "area", "work-center",
                              "machine"]
    assert tree["root_level"] == "enterprise"
    roots = [n for n in tree["nodes"] if not n.get("parent")]
    assert len(roots) == 1
    assert roots[0]["id"] == "ENT-1"
    by_id = {n["id"]: n for n in tree["nodes"]}
    levels = tree["levels"]
    for node in tree["nodes"]:
        parent = node.get("parent")
        if parent is None:
            continue
        assert levels.index(by_id[parent]["level"]) == \
            levels.index(node["level"]) - 1


def test_hierarchy_dump_covers_every_node_with_a_root_first_path():
    dump = hierarchy.dump()

    assert len(dump["nodes"]) == 12
    for node in dump["nodes"]:
        assert node["path"][0] == "ENT-1"          # every path roots at the enterprise
        assert node["path"][-1] == node["id"]      # and terminates at the node
    cam = next(n for n in dump["nodes"] if n["id"] == "CAM-224")
    assert cam["level"] == "machine"
    assert cam["path"] == SITE_PATH + ["AREA-PROC", "WC-CUT", "CAM-224"]


def test_contract_is_consistent_with_registry_and_floor():
    report = hierarchy.check_consistency()

    assert report["consistent"], report["problems"]
    # The step union is derived from placements and covers exactly the
    # ported floor's step vocabulary — drift in either direction fails
    # the check. (Values differ by design: union → work-center nodes,
    # STEP_ZONE → floor zones; the invariant is the vocabulary.)
    assert set(report["step_union"]) == set(STEP_ZONE)
    # Every registry kind has a placement; the contract pins the model version.
    assert report["registry_version"] == registry.REGISTRY_VERSION == \
        "3.1.0"


# ---------------------------------------------------------------------------
# resolution over the real committed logs — the gate's headline test
# ---------------------------------------------------------------------------
def test_every_event_of_committed_m1_log_resolves():
    report = hierarchy.resolve_log(M1_LOG)

    assert report["events"] == 263
    assert report["resolved"] == 263
    assert report["unresolved"] == []
    # All five resolution bases actually fire on honest data.
    assert report["by_basis"] == {"boundary": 1, "document": 17,
                                  "entity": 238, "entity-list": 1,
                                  "step": 6}
    # Every resolved path is a real ladder from the enterprise down.
    for path in report["by_path"]:
        assert path.split("/")[0] == "ENT-1"


def test_every_event_of_committed_m3_ingest_log_resolves():
    report = hierarchy.resolve_log(M3_INGEST_LOG)

    assert report["events"] == 11
    assert report["unresolved"] == []
    # Ingestion events carry the camera, and the camera attaches as itself.
    assert report["by_basis"] == {"machine": 11}
    assert list(report["by_path"]) == \
        ["ENT-1/SITE-1/AREA-PROC/WC-CUT/CAM-224"]


# ---------------------------------------------------------------------------
# the fold is causal — position is the LAST passed step, references are
# checked against the log state at that line
# ---------------------------------------------------------------------------
def test_entity_position_tracks_last_passed_step():
    tree = hierarchy.load_hierarchy()
    index = hierarchy.EntityIndex()
    index.ingest(_entity_created("PIN-001", "pineapple", "quality"), 1)

    # At creation the pineapple hangs at the quality station:
    res = hierarchy.resolve_record(
        _entity_created("PIN-001", "pineapple", "quality"), index, tree, 1)
    assert not isinstance(res, hierarchy.Unresolved)
    assert res.path == SITE_PATH + ["AREA-PROC", "WC-QUAL"]
    assert res.subject == "PIN-001"

    # After the cut step passes, the same entity hangs at the cut station:
    index.ingest(_step_passed("PIN-001", "cut"), 2)
    res = hierarchy.resolve_record(
        _step_passed("PIN-001", "cut"), index, tree, 2)
    assert res.path == SITE_PATH + ["AREA-PROC", "WC-CUT"]


# ---------------------------------------------------------------------------
# loud failures — unresolved events never pass silently
# ---------------------------------------------------------------------------
def test_reference_to_never_created_entity_is_unresolved():
    tree = hierarchy.load_hierarchy()
    index = hierarchy.EntityIndex()

    record = {"type": "entity_step_passed",
              "payload": {"entity_id": "PIN-001", "step": "quality"}}
    res = hierarchy.resolve_record(record, index, tree, 1)

    assert isinstance(res, hierarchy.Unresolved)
    assert "never created" in res.reason


def test_reference_to_entity_created_later_is_unresolved():
    # The index folds in log order: at line 1, PIN-001 does not exist
    # yet, and a reference to it breaks the chain of custody — even
    # though a later line creates it. Causality, not global knowledge.
    tree = hierarchy.load_hierarchy()
    index = hierarchy.EntityIndex()

    record = {"type": "entity_step_passed",
              "payload": {"entity_id": "PIN-001", "step": "quality"}}
    res = hierarchy.resolve_record(record, index, tree, 1)
    assert isinstance(res, hierarchy.Unresolved)

    index.ingest(_entity_created("PIN-001", "pineapple", "quality"), 2)
    res = hierarchy.resolve_record(record, index, tree, 2)
    assert not isinstance(res, hierarchy.Unresolved)


def test_unknown_step_is_unresolved():
    tree = hierarchy.load_hierarchy()
    index = hierarchy.EntityIndex()

    record = {"type": "count_checked",
              "payload": {"step": "grilling", "counted": 3, "expected": 3}}
    res = hierarchy.resolve_record(record, index, tree, 1)

    assert isinstance(res, hierarchy.Unresolved)
    assert "grilling" in res.reason


def test_shipment_spanning_two_docks_is_unresolved():
    # A shipment is one truck out of one dock. Two box_outs parked at
    # different work-centers is an anomaly — anomalies are loud here.
    tree = hierarchy.load_hierarchy()
    index = hierarchy.EntityIndex()
    index.ingest(_entity_created("BOXOUT-1", "box_out", "packing"), 1)
    index.ingest(_entity_created("BOXOUT-2", "box_out", "packing"), 2)
    index.ingest(_step_passed("BOXOUT-2", "loading"), 3)

    record = {"type": "order_shipped",
              "payload": {"order_id": "ORD-X",
                          "box_out_ids": ["BOXOUT-1", "BOXOUT-2"],
                          "shipped_at": "2026-12-25T09:50:00"}}
    res = hierarchy.resolve_record(record, index, tree, 4)

    assert isinstance(res, hierarchy.Unresolved)
    assert "shipment spans work-centers" in res.reason


def test_broken_contract_raises_loud():
    good = json.loads(hierarchy.HIERARCHY_PATH.read_text())

    def expect_error(mutate, needle):
        broken = json.loads(json.dumps(good))
        mutate(broken)
        path = Path("/tmp/opencode/m4-c1-tests") / "broken.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(broken))
        with pytest.raises(hierarchy.HierarchyError, match=needle):
            hierarchy.load_hierarchy(path)

    def skip_rung(tree):
        # WC-CUT is a work-center; hanging it directly under the site
        # skips the area rung — the ISA-95 ladder forbids it.
        node = next(n for n in tree["nodes"] if n["id"] == "WC-CUT")
        node["parent"] = "SITE-1"

    expect_error(lambda t: t["nodes"].append(
        {"id": "ENT-1", "level": "enterprise", "name": "dup", "parent": None}),
        "duplicate or missing node id")
    expect_error(skip_rung, "exactly one level above")
    expect_error(lambda t: t["nodes"].pop(0), "exactly one root")


# ---------------------------------------------------------------------------
# the tool boundary — CLI exits non-zero on unresolved, zero when clean
# ---------------------------------------------------------------------------
def test_cli_resolve_exits_nonzero_on_unresolved(tmp_path, capsys):
    events = tmp_path / "events.jsonl"
    events.write_text(
        json.dumps({"at": "2026-12-25T06:00:00", "event_id": "EV-1",
                    "type": "entity_step_passed",
                    "payload": {"entity_id": "PIN-001", "step": "quality"}})
        + "\n")

    assert hierarchy.main(["resolve", "--events", str(events)]) == 1
    out = capsys.readouterr().out
    report = json.loads(out)
    assert report["resolved"] == 0
    assert len(report["unresolved"]) == 1

    # The same tool over the real committed log exits clean:
    assert hierarchy.main(["resolve", "--events", str(M1_LOG)]) == 0


# --- adapter resume integrity (torn-tail backport, m6 discipline) -----------
def test_adapter_resume_truncates_uncommitted_torn_tail(tmp_path):
    """This app's adapter copy must heal a torn tail on resume: a writer
    that appends after a fragment fuses the next record onto it and the
    reader drops both — silent data loss on the recovery path. The
    ported adapters are byte-identical across milestones; this pins
    THIS copy."""
    from milestone_4_app.adapter import IngestPipeline

    # GIVEN a log with one committed record and a torn fragment after it:
    log = tmp_path / "ingest.jsonl"
    seeded = {"event_id": "ING-000001", "type": "heartbeat",
               "at": "2026-01-01T00:00:00+00:00",
               "payload": {"source_entity_id": "CAM-224", "seq": 1}}
    log.write_text(json.dumps(seeded, sort_keys=True)
                   + "\n" + '{"event_id":"ING-000002","typ',
                   encoding="utf-8")

    # WHEN a pipeline resumes from it and ingests one wire message:
    pipe = IngestPipeline(tmp_path, "224")
    rec = pipe.ingest("cameras/224/mute/state/motion",
                      json.dumps({"val": "0"}))

    # THEN the fragment is gone and the new record joins as a complete,
    # parseable line — not fused debris:
    assert rec is not None
    assert rec["event_id"] == "ING-000002"   # ids continued from the log
    lines = log.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert all(json.loads(line) for line in lines)
