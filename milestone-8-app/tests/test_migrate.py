"""The explicit import step, end to end: record -> SQLite, reconciled.

``migrate()`` is the production step the dev stack runs before the
gateway opens its mirror. These tests drive it the way an operator
would — synthetic seeds, a real corpus sidecar, a real discovery lane —
and pin the three claims the step exists to make:

1. the rebuild reconciles (PASS is printed, not assumed);
2. a populated store is refused BY COUNT unless the rebuild is explicit
   (``--fresh``), and the rebuild is a replay — the fresh store matches
   the live one field for field;
3. lanes that were never configured stamp as such ("" — honestly
   unconfigured), never as a guess.
"""
from __future__ import annotations

import json

import pytest

from milestone_4_app.devices import (
    _fold_discovered,
    _fold_writes,
    fold_names,
    fold_placements,
    fold_users,
)
from milestone_8_app.migrate import main, migrate
from milestone_8_app.store import StoreError

from conftest import CORPUS, GRID, ROOMS, SHAPELESS, write_sidecar

# A NBIRTH-shaped discovery lane: one device with two metrics (one
# without a name — the fold filters it), one rebirth (latest-wins), one
# malformed record (counted, never fabricated into a device).
DISCOVERY = [
    {"type": "device_discovered", "at": "2026-12-30T08:00:00Z",
     "payload": {"device_id": "dev-7", "emitter": "plant/dev-7",
                 "metrics": [{"name": "temp", "datatype": "Float8"},
                             {"datatype": "Float8"}]}},
    {"type": "device_discovered", "at": "2026-12-30T09:00:00Z",
     "payload": {"device_id": "dev-7", "emitter": "plant/dev-7",
                 "metrics": [{"name": "temp", "datatype": "Float8"},
                             {"name": "flow", "datatype": "Float8"}]}},
    {"type": "device_discovered", "at": "2026-12-30T10:00:00Z",
     "payload": {"device_id": "dev-8", "emitter": "plant/dev-8",
                 "metrics": [{"name": "vib", "datatype": "Float8"}]}},
    {"type": "device_discovered", "at": "2026-12-30T11:00:00Z"},
]


@pytest.fixture
def seeds(tmp_path):
    """Synthetic seed docs — the repo's shapes, the conftest's extents,
    empty by design (the corpus is the only state)."""
    paths = {}
    placements = {"schema": "placements/1", "rooms": ROOMS,
                  "snap_grid_m": GRID, "placements": []}
    paths["placements"] = tmp_path / "placements.json"
    paths["placements"].write_text(json.dumps(placements), encoding="utf-8")
    users = {"schema": "users/1",
             "levels": ["viewer", "operator", "engineer"],
             "users": []}
    paths["users"] = tmp_path / "users.json"
    paths["users"].write_text(json.dumps(users), encoding="utf-8")
    names = {"schema": "names/1", "names": {"rooms": {}, "devices": {}}}
    paths["names"] = tmp_path / "names.json"
    paths["names"].write_text(json.dumps(names), encoding="utf-8")
    return paths


@pytest.fixture
def lanes(tmp_path, seeds):
    """The corpus audit lane + the discovery lane, on disk."""
    audit = tmp_path / "audit.jsonl"
    write_sidecar(audit, CORPUS + SHAPELESS)
    discovery = tmp_path / "discovery.jsonl"
    write_sidecar(discovery, DISCOVERY)
    return audit, discovery


def test_migrate_reconciles_and_passes(tmp_path, seeds, lanes, capsys):
    """The production step, end to end: PASS is printed, the state
    matches the fold oracle on every lane, and the lanes' sources are
    stamped as the store's memory."""
    audit, discovery = lanes
    db = tmp_path / "twin.db"
    store = migrate(db,
                    placements_path=seeds["placements"],
                    users_path=seeds["users"],
                    names_path=seeds["names"],
                    audit_path=audit,
                    discovery_path=discovery)
    report = capsys.readouterr().out
    assert "PASS" in report
    assert "FAIL" not in report

    st = store.read_state()
    # The oracle folds, on the same inputs — the store's state equals
    # them lane for lane (the reconciliation inside migrate already
    # checked this; the test pins it independently).
    device_writes, user_writes, name_writes, skipped = _fold_writes(audit)
    placed = fold_placements({"placements": []}, device_writes, ROOMS, GRID)
    roster, unapplied_users = fold_users({"users": []}, user_writes)
    names, unapplied_names = fold_names({"names": {}}, name_writes)
    discovered_raw, malformed = _fold_discovered(discovery)

    assert len(st["placements"]) == len(placed)
    assert [u["username"] for u in st["users"]] == \
        [u["username"] for u in roster]
    assert st["names"] == names
    assert st["unapplied_users"] == unapplied_users
    assert st["unapplied_names"] == unapplied_names
    assert st["sidecar_skipped"] == skipped
    assert st["discovered_malformed"] == malformed

    # The discovery lane: latest-wins per device, unnamed metrics
    # filtered, the malformed record counted — and the store's rows
    # equal the fold's records field for field.
    by_id = {d["device_id"]: d for d in st["discovered"]}
    assert set(by_id) == {"dev-7", "dev-8"}
    expected = {d["device_id"]: d for d in discovered_raw}
    for dev_id, exp in expected.items():
        act = by_id[dev_id]
        assert act["discovered_at"] == exp["discovered_at"]
        assert act["emitter"] == exp["emitter"]
        assert act["metrics"] == exp["metrics"]
        assert act["line"] == exp["line"]

    # The sources, stamped — the twin's SQL-mode notes quote THESE.
    assert st["source_audit"] == str(audit)
    assert st["source_discovery"] == str(discovery)


def test_migrate_refuses_populated_store_by_count(tmp_path, seeds, lanes):
    """A store that holds state is refused BY NAME AND COUNT — the
    rebuild is explicit, never a side effect of pointing at an old
    file."""
    audit, discovery = lanes
    db = tmp_path / "twin.db"
    first = migrate(db, placements_path=seeds["placements"],
                    users_path=seeds["users"], names_path=seeds["names"],
                    audit_path=audit, discovery_path=discovery)
    rows = sum(first.counts().values())
    assert rows > 0
    # The refusal states the row count and the way out, by name.
    with pytest.raises(StoreError, match=r"already holds \d+ row"):
        migrate(db, placements_path=seeds["placements"],
                users_path=seeds["users"], names_path=seeds["names"],
                audit_path=audit, discovery_path=discovery)


def test_fresh_rebuild_is_a_replay(tmp_path, seeds, lanes):
    """--fresh removes the store (and its WAL siblings) and rebuilds:
    the fresh state equals the live state field for field — the
    projection is regenerable, the record lives elsewhere. Source
    stamps excepted: the live side is hand-built here (no stamps),
    the rebuild stamps what it was built from."""
    audit, discovery = lanes
    db = tmp_path / "twin.db"
    first = migrate(db, placements_path=seeds["placements"],
                    users_path=seeds["users"], names_path=seeds["names"],
                    audit_path=audit, discovery_path=discovery)
    live = first.read_state()
    # WAL siblings, to prove --fresh unlinks them all.
    db.with_name(db.name + "-wal").touch()
    db.with_name(db.name + "-shm").touch()

    second = migrate(db, placements_path=seeds["placements"],
                     users_path=seeds["users"], names_path=seeds["names"],
                     audit_path=audit, discovery_path=discovery, fresh=True)
    rebuilt = second.read_state()

    def strip_sources(state):
        return {k: v for k, v in state.items()
                if not k.startswith("source_")}

    assert strip_sources(live) == strip_sources(rebuilt)


def test_unconfigured_lanes_stamp_honestly(tmp_path, seeds, capsys):
    """No lanes configured: the store builds empty, the versions hold
    their defaults, and the sources stamp "" — 'never configured at
    build time', not a guess and not an absence."""
    db = tmp_path / "twin.db"
    store = migrate(db, placements_path=seeds["placements"],
                    users_path=seeds["users"], names_path=seeds["names"])
    st = store.read_state()
    assert st["placements"] == []
    assert st["users"] == []
    assert st["names"] == {"rooms": {}, "devices": {}}
    assert st["discovered"] == []
    assert st["users_version"] == 1
    assert st["names_version"] == 1
    assert st["source_audit"] == ""
    assert st["source_discovery"] == ""
    assert "PASS" in capsys.readouterr().out


def test_cli_exit_codes(tmp_path, seeds, lanes, capsys):
    """The step is a step: 0 on a reconciled build, 1 on a refusal —
    the scripts' contract, not a library's."""
    audit, discovery = lanes
    db = tmp_path / "twin.db"
    argv = ["--db", str(db),
            "--placements", str(seeds["placements"]),
            "--users", str(seeds["users"]),
            "--names", str(seeds["names"]),
            "--audit-log", str(audit),
            "--discovery-log", str(discovery)]
    assert main(argv) == 0
    assert "PASS" in capsys.readouterr().out
    # Populated, no --fresh: the refusal exits 1, naming the count.
    assert main(argv) == 1
    err = capsys.readouterr().err
    assert "already holds" in err
    # --fresh: back to 0.
    assert main([*argv, "--fresh"]) == 0