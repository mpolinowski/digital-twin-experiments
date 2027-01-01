"""T1's load-bearing gate: the store IS the fold, not a paraphrase.

ONE corpus, TWO oracles: m4's folds (fed through a real sidecar, so
``_fold_writes`` stamps ``_line`` exactly like production) and the
store's apply ops (fed through the exact loop ``migrate`` runs). If the
two ever disagree, these tests name WHICH field diverged — the wire
contracts stay byte-identical when storage moves to SQL.

The corpus carries every action, every unapplied case, both injection
probes, an out-of-order version, int points, and a re-place-after-remove
(fresh chain) — a record the store carries differently than the fold
serves, the tests catch.

The substrate changed (m8's SQLite → m9's TimescaleDB); the corpus,
the oracles, and every assertion are carried over unchanged — that is
the point of the carry: the SAME records against the NEW substrate
must produce the SAME documents.
"""
from __future__ import annotations

import json

import psycopg
import pytest

from milestone_4_app.devices import (
    _fold_writes,
    fold_names,
    fold_placements,
    fold_users,
    read_devices,
)

from milestone_9_app.migrate import _drop_store, _project_placement, migrate
from milestone_9_app.store import LiveStore, StoreError

from conftest import CORPUS, GRID, ROOMS

# The corpus's line map (the sidecar is CORPUS + SHAPELESS, one record
# per line): devices occupy lines 1-10, users 11-19, names 20-24, and
# the shapeless record lands on line 25 — counted in sidecar_skipped,
# keyed into nothing.
DEVICE_LINES = list(range(1, 11))
NAME_LINES = list(range(20, 25))


def _fold_corpus(sidecar_path):
    """The oracle side: m4's folds over the sidecar, empty seeds."""
    device_writes, user_writes, name_writes, skipped = \
        _fold_writes(sidecar_path)
    placed = fold_placements({"placements": []}, device_writes, ROOMS, GRID)
    roster, unapplied_users = fold_users({"users": []}, user_writes)
    names, unapplied_names = fold_names({}, name_writes)
    return {
        "placed": placed,
        "roster": roster,
        "unapplied_users": unapplied_users,
        "names": names,
        "unapplied_names": unapplied_names,
        "skipped": skipped,
    }


def _apply_corpus(store, sidecar_path):
    """The store side: the fold's OWN shaped output, through the store's
    ops — the exact loop ``migrate`` runs (same classification, same
    ``_line`` stamps: devices and names carry the fold's stamp, users
    never do)."""
    device_writes, user_writes, name_writes, _ = \
        _fold_writes(sidecar_path)
    for rec in device_writes:
        store.apply_device_write(rec, rec.get("_line"))
    for rec in user_writes:
        store.apply_user_write(rec, None)
    for rec in name_writes:
        store.apply_name_write(rec, rec.get("_line"))


def _journal_rows(store):
    """The journal, straight off the table — the test reads the store's
    own memory the way an auditor would. (m8 rode SQLite's rowid for
    the scan order; m9's writes table carries an explicit identity
    seq — same insertion order, stated instead of assumed.)"""
    conn = psycopg.connect(store.dsn, connect_timeout=5)
    try:
        with conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute(
                "SELECT line, actor, lane, action, version, applied, "
                "reason FROM writes ORDER BY seq")
            return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


@pytest.fixture
def corpus_store(seeded_store, corpus_sidecar):
    """The seeded store with the whole corpus folded in."""
    _apply_corpus(seeded_store, corpus_sidecar)
    return seeded_store


@pytest.fixture
def corpus_fold(corpus_sidecar):
    return _fold_corpus(corpus_sidecar)


# ---------------------------------------------------------------------------
# placements — the fold's records, the store's records, one projection
# ---------------------------------------------------------------------------
def test_placements_match_the_fold_exactly(corpus_store, corpus_fold):
    st = corpus_store.read_state()
    actual = [_project_placement(p) for p in st["placements"]]
    expected = [_project_placement(p) for p in corpus_fold["placed"]]
    assert actual == expected


def test_placements_order_and_shape(corpus_store):
    """Sorted by placement_id (the fold's ``sorted(state)``), and the
    re-placed item carries a FRESH one-entry chain — the removal masked
    its history, the re-place started a new one."""
    st = corpus_store.read_state()
    assert [p["placement_id"] for p in st["placements"]] == [
        "'; DROP TABLE placements; --", "u-1", "u-2"]
    u1 = next(p for p in st["placements"] if p["placement_id"] == "u-1")
    assert u1["inputs_used"] == [{"line": 9, "action": "place",
                                  "version": 9}]
    assert u1["point"] == {"x": 1.0, "y": -0.5}
    assert u1["version"] == 9
    assert u1["config"] is None  # the re-place carried no config


# ---------------------------------------------------------------------------
# users — roster order, carried fields, max() counters, named unapplied
# ---------------------------------------------------------------------------
def test_users_match_the_fold_exactly(corpus_store, corpus_fold):
    st = corpus_store.read_state()
    actual = [{"username": u["username"], "level": u["level"],
               "subject": u["subject"]} for u in st["users"]]
    expected = [{"username": u["username"], "level": u["level"],
                 "subject": u["subject"]} for u in corpus_fold["roster"]]
    assert actual == expected
    # The rename carried level/subject to the end of the roster, and
    # the out-of-order version (3 after 8) never moved the counter back.
    assert st["users_version"] == 8


def test_users_unapplied_strings_are_byte_identical(corpus_store,
                                                     corpus_fold):
    st = corpus_store.read_state()
    assert st["unapplied_users"] == corpus_fold["unapplied_users"]
    # Four: the duplicate add, the stranger rename, the rename onto a
    # taken name, the stranger remove — each named, none applied blind.
    assert len(st["unapplied_users"]) == 4


# ---------------------------------------------------------------------------
# names — both buckets, the KEY ORDER the wire bytes depend on, the
# ONE counter over the whole doc
# ---------------------------------------------------------------------------
def test_names_match_the_fold_exactly(corpus_store, corpus_fold):
    st = corpus_store.read_state()
    assert st["names"] == corpus_fold["names"]
    assert st["names"] == {
        "rooms": {"dock": "Receiving", "cut": "Cutting"},
        "devices": {"dev-1": "'; DROP TABLE names; --"}}
    # The fold strips on set; the wire serves the strip.
    assert st["names_version"] == 5
    # Insertion order IS wire order: the fold's dict keeps first-insert
    # position on overwrite, the store's explicit seq does the same —
    # pin both (m8 rode SQLite's rowid; PG has no rowid, so the order
    # is a column — the test pins the CONTRACT, not the mechanism).
    assert list(st["names"]["rooms"]) == list(corpus_fold["names"]["rooms"])
    assert list(st["names"]["devices"]) == \
        list(corpus_fold["names"]["devices"])


def test_names_unapplied_strings_are_byte_identical(corpus_store,
                                                     corpus_fold):
    st = corpus_store.read_state()
    assert st["unapplied_names"] == corpus_fold["unapplied_names"]
    # Two: the set with no usable name, the clear of a never-named room.
    assert len(st["unapplied_names"]) == 2


# ---------------------------------------------------------------------------
# the journal — every shaped record lands, provenance stated honestly
# ---------------------------------------------------------------------------
def test_every_shaped_record_is_journaled(corpus_store, corpus_fold):
    rows = _journal_rows(corpus_store)
    # CORPUS only: the shapeless record never reaches an apply op —
    # the fold's shape filter drops it, and the store's journal counts
    # what the fold counted.
    assert len(rows) == len(CORPUS)
    lanes = {}
    for row in rows:
        lanes[row["lane"]] = lanes.get(row["lane"], 0) + 1
    assert lanes == {"devices": 10, "users": 9, "names": 5}
    # The unapplied rows carry their reason; the applied ones carry
    # nothing — the journal never invents a reason for a landed record.
    unapplied = [r for r in rows if not r["applied"]]
    assert all(r["reason"] for r in unapplied)
    assert all(r["reason"] is None for r in rows if r["applied"])
    # Provenance discipline: devices and names carry the fold's _line
    # stamp; the users lane NEVER stamps one (the fold's own discipline)
    # — the journal states None rather than fabricating a line.
    for row in rows:
        if row["lane"] == "devices":
            assert row["line"] in DEVICE_LINES
        elif row["lane"] == "names":
            assert row["line"] in NAME_LINES
        else:
            assert row["line"] is None


def test_shapeless_record_never_enters_the_store(corpus_store,
                                                   corpus_fold):
    """The shapeless record (a place with no placement_id) is counted
    in the fold's skipped bucket and NEVER keyed into an item: the
    store's journal holds exactly the CORPUS records and nothing else.
    (The skipped COUNT is a build-time memory migrate stamps — pinned
    in test_migrate. The apply ops never see the record, so they cannot
    stamp a count for something they never saw; an unstamped store
    states an empty count rather than guessing one.)"""
    assert corpus_fold["skipped"]["placements"] == 1
    rows = _journal_rows(corpus_store)
    assert len(rows) == len(CORPUS)
    assert all("dev-x" not in json.dumps(r) for r in rows)
    assert corpus_store.read_state()["sidecar_skipped"] == {}


# ---------------------------------------------------------------------------
# the injection probes — stored inert, served verbatim
# ---------------------------------------------------------------------------
def test_injection_probes_survive_inert(corpus_store):
    """The SQL in the ids never reached the SQL in the tables: every
    probe round-trips byte-for-byte, and every table is still there."""
    st = corpus_store.read_state()
    assert "'; DROP TABLE placements; --" in [
        p["placement_id"] for p in st["placements"]]
    assert "'; DROP TABLE users; --" in [
        u["username"] for u in st["users"]]
    assert st["names"]["devices"]["dev-1"] == "'; DROP TABLE names; --"
    # And the tables themselves: every lane still reads, every probe is
    # a VALUE — parameterized queries, never string-built SQL.
    conn = psycopg.connect(corpus_store.dsn, connect_timeout=5)
    try:
        with conn.cursor() as cur:
            for table in ("placements", "users", "names", "writes"):
                cur.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# point fidelity — int stays int, float stays float (the JSON-blob
# discipline: a numeric affinity would serve {"x": 0} back as 0.0, and
# the fold serves the record's values byte-for-byte — m8's SQLite
# trap, re-pinned on PG's typed columns by riding the blob as TEXT)
# ---------------------------------------------------------------------------
def test_point_carries_int_and_float_exactly(seeded_store):
    seeded_store.apply_device_write(
        {"action": "place", "placement_id": "p-int", "device_id": "d1",
         "point": {"x": 0, "y": 2}, "version": 1}, 1)
    seeded_store.apply_device_write(
        {"action": "place", "placement_id": "p-float", "device_id": "d2",
         "point": {"x": 2.5, "y": -0.5}, "version": 1}, 2)
    seeded_store.apply_device_write(
        {"action": "move", "placement_id": "p-int", "device_id": "d1",
         "point": {"x": 1, "y": 0}, "version": 2}, 3)
    st = seeded_store.read_state()
    by_id = {p["placement_id"]: p for p in st["placements"]}
    assert by_id["p-int"]["point"] == {"x": 1, "y": 0}
    assert all(isinstance(v, int) and not isinstance(v, bool)
               for v in by_id["p-int"]["point"].values())
    assert by_id["p-float"]["point"] == {"x": 2.5, "y": -0.5}
    assert all(isinstance(v, float)
               for v in by_id["p-float"]["point"].values())


# ---------------------------------------------------------------------------
# the seeds — refused by name when the fold would carry more than the
# store can (divergence must be loud, never silent)
# ---------------------------------------------------------------------------
def test_seed_placements_with_extra_keys_refused_by_name(seeded_store):
    with pytest.raises(StoreError, match="carries keys"):
        seeded_store.import_seed_placements(
            [{"placement_id": "p1", "device_id": "d1",
              "point": {"x": 0, "y": 0}, "profile_id": "p",
              "config": None, "wibble": 1}])


def test_seed_users_with_extra_fields_refused_by_name(seeded_store):
    with pytest.raises(StoreError, match="carries keys"):
        seeded_store.import_seed_users(
            [{"username": "mp", "level": "engineer",
              "subject": "spBv1.0/mp", "extra": True}])


def test_seed_names_filter_mirrors_the_fold(seeded_store):
    """A seed label the fold drops (not a non-empty stripped string),
    the store drops too — byte-identity with the oracle outranks a
    second opinion here. (The store takes the names BLOCK — the same
    slice migrate passes; the fold takes the whole doc.)"""
    seed_names = {"rooms": {"dock": "   ", "cut": "Cutting"}, "devices": {}}
    seeded_store.import_seed_names(seed_names)
    expected, _ = fold_names({"names": seed_names}, [])
    assert seeded_store.read_state()["names"] == expected
    assert seeded_store.read_state()["names"]["rooms"] == {"cut": "Cutting"}


# ---------------------------------------------------------------------------
# schema discipline — a stranger's stamp is named, never opened
# ---------------------------------------------------------------------------
def test_stranger_schema_refused_by_name(pg_dsn):
    """A database stamped with a version this build does not serve is
    refused BY NAME at BOTH doors — every read AND startup
    (``require_built``). ``timescale/0`` is the mission's named
    stranger; any unknown stamp takes the same road."""
    store = LiveStore(pg_dsn)
    store.init_schema()
    conn = psycopg.connect(pg_dsn, autocommit=True, connect_timeout=5)
    try:
        conn.execute(
            "UPDATE meta SET value = %s WHERE key = %s",
            ("timescale/0", "schema"))
    finally:
        conn.close()
    stranger = LiveStore(pg_dsn)
    with pytest.raises(StoreError, match="timescale/0"):
        stranger.read_state()
    with pytest.raises(StoreError, match="timescale/0"):
        stranger.require_built()


def test_require_built_names_every_way_out(pg_dsn):
    """Three ways a store can be 'not ready', each named: an
    unreachable server (the DSN is wrong, not the store), a database
    that was never built (no schema stamp), and a built store (which
    passes — no exception)."""
    # An unreachable server: nothing listens on the dead port. The
    # refusal names the reach, not a guess about the store's state.
    dead = psycopg.conninfo.make_conninfo(
        **{**psycopg.conninfo.conninfo_to_dict(pg_dsn), "port": "1"})
    with pytest.raises(StoreError, match="cannot reach"):
        LiveStore(dead).require_built()
    # A database that exists but was never built: the maintenance
    # database carries no store tables and no stamp — 'never built',
    # by name (an empty database is not a store).
    params = psycopg.conninfo.conninfo_to_dict(pg_dsn)
    maint = psycopg.conninfo.make_conninfo(**{**params,
                                              "dbname": "postgres"})
    with pytest.raises(StoreError, match="never built"):
        LiveStore(maint).require_built()
    # A built store passes — no exception. (Fresh first: the test must
    # prove the PASS on a store THIS test built, not one an earlier
    # test left standing.)
    _drop_store(pg_dsn)
    store = LiveStore(pg_dsn)
    store.init_schema()
    store.require_built()


def test_layout_and_vocab_ride_read_state(seeded_store):
    """The config the projection carries back: rooms extents, snap
    grid, and the user-menu vocabulary the twin's doc serves."""
    st = seeded_store.read_state()
    assert st["rooms"] == ROOMS
    assert st["snap_grid_m"] == GRID
    assert st["levels"] == ["viewer", "operator", "engineer"]
    assert st["bindable_subjects"] == ["spBv1.0/%"]
    assert st["notifications"] == {"on_ack": True}


# ---------------------------------------------------------------------------
# THE claim: the twin's wire doc is identical in both modes — field
# for field AND byte for byte (the fold path and the SQL path, same
# inputs, one doc)
# ---------------------------------------------------------------------------
def test_wire_doc_identical_in_fold_and_sql_modes(pg_dsn, corpus_sidecar):
    """The O7 wire contract, re-run against SQL: build the store from
    the repo seeds + the corpus lane (``migrate``, the production
    step), then read the SAME doc both ways. Fold mode folds the
    sidecars; SQL mode reads the projection. The docs must be equal —
    and serialize identically, key order included."""
    audit = corpus_sidecar
    store = migrate(pg_dsn, audit_path=audit, fresh=True)
    folded = read_devices([], {}, discovery_path=None, audit_path=audit)
    sql = read_devices([], {}, store=store, discovery_path=None,
                       audit_path=audit)
    assert folded == sql
    # Byte identity: same serialization, key order and all. Dict ==
    # alone would pass on reordered keys; dumps equality does not.
    assert json.dumps(folded) == json.dumps(sql)


def test_store_mode_binds_name_metrics_from_live_births(seeded_store):
    """T2 regression: the bridge's NBIRTH lands metric NAMES in the
    store (the hub's dialect — the sim's wire shape, normalized by the
    bridge), while the discovery fold holds OBJECTS. The doc must bind
    BOTH dialects identically — before the seam normalization this
    folded names into ``metric["name"]`` and crashed the whole
    /v1/devices route on the first live birth (found in the T2 drill,
    the store's first real corpus)."""
    at = "2026-12-31T12:00:00.000+00:00"
    seeded_store.note_birth(
        {"device_id": "SIM-COLD-STORE-TEMP", "emitter": "m9-sim",
         "metrics": ["temp_c"]}, None, at)
    doc = read_devices([], {}, store=seeded_store, discovery_path=None,
                       audit_path=None)
    discovered = doc["devices"]["discovered"]
    assert len(discovered) == 1
    device = discovered[0]
    assert device["device_id"] == "SIM-COLD-STORE-TEMP"
    # The name bound to the profile that declares it — the binding is
    # the proof the seam normalized; an unbound fold would name it.
    assert device["profile"] == "cold-store-temp"
    assert device["unbound"] == []
    # The lifecycle verdict rides the same row (T2's wire contract).
    assert device["state"] == "online"
    assert device["last_seen"] == at
    assert device["readings"] == {}