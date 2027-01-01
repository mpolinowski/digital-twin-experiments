"""The explicit import step, end to end: record -> TimescaleDB,
reconciled row-for-row.

``migrate()`` is the production step the stack runs before the gateway
opens its mirror. These tests drive it the way an operator would —
synthetic seeds, a real corpus sidecar, a real discovery lane — and pin
the claims the step exists to make:

1. the rebuild reconciles (PASS is printed, not assumed);
2. a populated store is refused BY NAME AND COUNT unless the rebuild is
   explicit (``--fresh``), and the rebuild is a replay — the fresh
   store matches the live one field for field;
3. lanes that were never configured stamp as such ("" — honestly
   unconfigured), never as a guess;
4. a deliberately CORRUPTED seed exits 1 with the mismatch named —
   the reconciliation is load-bearing, not decoration;
5. ``--fresh`` drops the store's OWN vocabulary and nothing else — a
   stranger's table in the same database keeps its rows.

The substrate changed (m8's SQLite → m9's TimescaleDB); the oracles,
the corpus, and every assertion are carried over unchanged.
"""
from __future__ import annotations

import json

import psycopg
import pytest

from milestone_4_app.devices import (
    _fold_discovered,
    _fold_writes,
    fold_names,
    fold_placements,
    fold_users,
)
from milestone_9_app.migrate import main, migrate
from milestone_9_app.store import LiveStore, StoreError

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


@pytest.fixture
def dsn(clean_dsn):
    """The clean test DSN — conftest's drop-first discipline, under
    the name this suite's call sites already use."""
    return clean_dsn


def test_migrate_reconciles_and_passes(dsn, seeds, lanes, capsys):
    """The production step, end to end: PASS is printed, the state
    matches the fold oracle on every lane, and the lanes' sources are
    stamped as the store's memory."""
    audit, discovery = lanes
    store = migrate(dsn,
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
    device_writes, user_writes, name_writes, skipped = \
        _fold_writes(audit)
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


def test_migrate_refuses_populated_store_by_count(dsn, seeds, lanes):
    """A store that holds state is refused BY NAME AND COUNT — the
    rebuild is explicit, never a side effect of pointing at an old
    database."""
    audit, discovery = lanes
    first = migrate(dsn, placements_path=seeds["placements"],
                    users_path=seeds["users"], names_path=seeds["names"],
                    audit_path=audit, discovery_path=discovery)
    rows = sum(first.counts().values())
    assert rows > 0
    # The refusal states the row count and the way out, by name.
    with pytest.raises(StoreError, match=r"already holds \d+ row"):
        migrate(dsn, placements_path=seeds["placements"],
                users_path=seeds["users"], names_path=seeds["names"],
                audit_path=audit, discovery_path=discovery)


def test_fresh_rebuild_is_a_replay(dsn, seeds, lanes):
    """--fresh removes the store and rebuilds: the fresh state equals
    the live state field for field — the projection is regenerable, the
    record lives elsewhere. Source stamps excepted: the live side is
    hand-built here (no stamps), the rebuild stamps what it was built
    from."""
    audit, discovery = lanes
    first = migrate(dsn, placements_path=seeds["placements"],
                    users_path=seeds["users"], names_path=seeds["names"],
                    audit_path=audit, discovery_path=discovery)
    live = first.read_state()

    second = migrate(dsn, placements_path=seeds["placements"],
                     users_path=seeds["users"], names_path=seeds["names"],
                     audit_path=audit, discovery_path=discovery, fresh=True)
    rebuilt = second.read_state()

    def strip_sources(state):
        return {k: v for k, v in state.items()
                if not k.startswith("source_")}

    assert strip_sources(live) == strip_sources(rebuilt)


def test_fresh_drops_the_vocabulary_and_nothing_else(dsn, seeds, lanes):
    """m8's --fresh unlinked the SQLite file and its WAL siblings. The
    PG analogue: --fresh drops the store's OWN table vocabulary — and a
    stranger's table in the same database keeps its rows. The projection
    is regenerable; nothing else in the database is the projection's to
    drop."""
    audit, discovery = lanes
    migrate(dsn, placements_path=seeds["placements"],
            users_path=seeds["users"], names_path=seeds["names"],
            audit_path=audit, discovery_path=discovery)
    # A stranger's table, in the database, with a row. (Dropped first:
    # the store's own vocabulary never touches it, so a PREVIOUS run of
    # this test would have left it standing — the discipline is the
    # same one the store follows: own what you drop.)
    conn = psycopg.connect(dsn, autocommit=True, connect_timeout=5)
    try:
        with conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS stranger_notes")
            cur.execute("CREATE TABLE stranger_notes (note TEXT)")
            cur.execute("INSERT INTO stranger_notes VALUES ('keep me')")
    finally:
        conn.close()

    second = migrate(dsn, placements_path=seeds["placements"],
                     users_path=seeds["users"], names_path=seeds["names"],
                     audit_path=audit, discovery_path=discovery, fresh=True)
    # The store rebuilt — the stranger's table survived.
    assert second.read_state()["placements"] is not None
    conn = psycopg.connect(dsn, autocommit=True, connect_timeout=5)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT note FROM stranger_notes")
            assert cur.fetchall() == [("keep me",)]
            cur.execute("DROP TABLE stranger_notes")  # leave no residue
    finally:
        conn.close()


def test_unconfigured_lanes_stamp_honestly(dsn, seeds, capsys):
    """No lanes configured: the store builds empty, the versions hold
    their defaults, and the sources stamp "" — 'never configured at
    build time', not a guess and not an absence."""
    store = migrate(dsn, placements_path=seeds["placements"],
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


# ---------------------------------------------------------------------------
# the corrupted seed — the gate catches the divergence, by name, exit 1
# ---------------------------------------------------------------------------
def test_corrupted_seed_exits_1_with_mismatch_named(dsn, tmp_path,
                                                     lanes, capsys):
    """A deliberately corrupted seed: a DUPLICATE username straddling
    another seed user — every shape legal, the identity doubled. The
    two oracles resolve it differently, honestly:

    - the fold builds a dict — a repeated key OVERWRITES the value but
      keeps the FIRST insertion position: roster order [zed, yan];
    - the store's explicit seq is last-position-wins (m8's carry:
      ``ON CONFLICT ... DO UPDATE seq = excluded.seq``): the store
      serves [yan, zed].

    The divergence is real and the reconciliation NAMES it — the users
    lane's order check fails, the verdict is FAIL, exit 1. This is the
    criterion's 'deliberately corrupted seed': the oracle is
    load-bearing, the mismatch is named, and a divergent projection
    never gets served.

    (The duplicate must STRADDLE a surviving user — [zed, yan, zed] —
    and survive every write in the lane: a duplicate whose last
    occurrence precedes all others orders the same in both oracles,
    and a duplicated user the writes later remove hides the divergence
    entirely. Both are honest resolutions of the same seed; the gate
    only catches the one that diverges.)"""
    audit, discovery = lanes
    users = {"schema": "users/1",
             "levels": ["viewer", "operator", "engineer"],
             "users": [
                 {"username": "zed", "level": "engineer",
                  "subject": "spBv1.0/zed"},
                 {"username": "yan", "level": "operator",
                  "subject": "spBv1.0/yan"},
                 # the corruption: zed, again — the fold's dict takes
                 # the value and KEEPS position 0; the store's seq
                 # takes the value and takes position 2 too.
                 {"username": "zed", "level": "viewer",
                  "subject": "spBv1.0/zed"},
             ]}
    users_path = tmp_path / "users.json"
    users_path.write_text(json.dumps(users), encoding="utf-8")
    # The seed docs the CLI expects (placements/names empty).
    (tmp_path / "placements.json").write_text(json.dumps(
        {"schema": "placements/1", "rooms": ROOMS, "snap_grid_m": GRID,
         "placements": []}), encoding="utf-8")
    (tmp_path / "names.json").write_text(json.dumps(
        {"schema": "names/1", "names": {"rooms": {}, "devices": {}}}),
        encoding="utf-8")

    argv = ["--dsn", dsn,
            "--placements", str(tmp_path / "placements.json"),
            "--users", str(users_path),
            "--names", str(tmp_path / "names.json"),
            "--audit-log", str(audit),
            "--discovery-log", str(discovery)]
    assert main(argv) == 1
    report = capsys.readouterr().out
    # The mismatch is NAMED: the users lane, the order divergence, the
    # FAIL verdict — never a silent pass on a divergent store.
    assert "users(order+fields)" in report
    assert "MISMATCH" in report
    assert "FAIL" in report


def test_seed_the_store_cannot_carry_exits_1(dsn, tmp_path, capsys):
    """The other corruption road: a seed item carrying a key the store
    cannot carry (``wibble``). The store REFUSES to build a projection
    that would silently drop it — the refusal names the item and the
    key, and the CLI exits 1. A divergent projection is never served,
    by refusal before the build, not only by reconciliation after."""
    placements = {"schema": "placements/1", "rooms": ROOMS,
                  "snap_grid_m": GRID,
                  "placements": [
                      {"placement_id": "p1", "device_id": "d1",
                       "point": {"x": 0.0, "y": 0.0},
                       "profile_id": "cold-store-temp",
                       "config": None, "wibble": 1}]}
    p_path = tmp_path / "placements.json"
    p_path.write_text(json.dumps(placements), encoding="utf-8")
    u_path = tmp_path / "users.json"
    u_path.write_text(json.dumps(
        {"schema": "users/1", "levels": ["viewer"], "users": []}),
        encoding="utf-8")
    n_path = tmp_path / "names.json"
    n_path.write_text(json.dumps(
        {"schema": "names/1", "names": {"rooms": {}, "devices": {}}}),
        encoding="utf-8")

    argv = ["--dsn", dsn,
            "--placements", str(p_path), "--users", str(u_path),
            "--names", str(n_path)]
    assert main(argv) == 1
    err = capsys.readouterr().err
    assert "wibble" in err
    assert "p1" in err


# ---------------------------------------------------------------------------
# the step is a step: the scripts' contract, not a library's
# ---------------------------------------------------------------------------
def test_cli_exit_codes(dsn, seeds, lanes, capsys):
    """0 on a reconciled build, 1 on a refusal — the scripts'
    contract, not a library's."""
    audit, discovery = lanes
    argv = ["--dsn", dsn,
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