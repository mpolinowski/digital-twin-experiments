"""T2's store gate: the ingestion lane's SQL surface.

T1's test_store.py owns the parity contract (the store IS the fold).
This file owns the lane's OWN tables — the ones the fold never had:
devices carry state/last_seen, readings are latest-wins per
(device, metric), and the lifecycle table is the lane's accounting in
record order.

The rules these tests pin, all fail-closed:

  - a database stamped with a stranger's version is refused BY NAME —
    never opened, never guessed at;
  - a reader never fabricates a projection: unreachable database,
    unstamped database, both named;
  - data alone never invents a device and never revives one that left
    the pool (the birth is the announcement — m3's discipline);
  - a reading value rides as a JSON scalar; a nested shape or NaN is
    refused by name rather than stored as an unqueryable blob;
  - latest-wins: an older reading never rewinds the value, and the
    device's clock only moves FORWARD;
  - a refusal (policy) and malformed wire are SEPARATE events — an
    audit must be able to tell them apart.
"""
from __future__ import annotations

import json

import psycopg
import psycopg.conninfo
import pytest
from psycopg.rows import dict_row

from milestone_9_app.migrate import migrate
from milestone_9_app.store import SCHEMA, LiveStore, StoreError

T1 = "2026-12-31T12:00:01.000+00:00"
T2 = "2026-12-31T12:00:02.000+00:00"
T3 = "2026-12-31T12:00:03.000+00:00"


@pytest.fixture()
def store(clean_dsn, tmp_path):
    lane = tmp_path / "audit.jsonl"
    lane.write_text("", encoding="utf-8")
    return migrate(clean_dsn, audit_path=lane)


def _birth(store, device_id, at=T1, emitter="m9-sim",
           metrics=("temp_c",)):
    store.note_birth({"device_id": device_id, "emitter": emitter,
                      "metrics": list(metrics)}, None, at)


def _lifecycle_rows(store) -> list[dict]:
    with psycopg.connect(store.dsn, row_factory=dict_row) as conn:
        return [dict(row) for row in conn.execute(
            "SELECT seq, at, device_id, event, detail FROM lifecycle "
            "ORDER BY seq")]


# ---------------------------------------------------------------------------
# the stamp — a projection is never fabricated, never guessed
# ---------------------------------------------------------------------------
def test_fresh_store_carries_the_served_stamp(store):
    with psycopg.connect(store.dsn, row_factory=dict_row) as conn:
        row = conn.execute(
            "SELECT value FROM meta WHERE key = %s", ("schema",)
        ).fetchone()
    assert row["value"] == SCHEMA == "timescale/1"
    store.require_built()  # the entry points' check passes on a built store


def test_a_stranger_stamp_is_refused_by_name(store):
    # A database stamped with a version this build has never served:
    # refused BY NAME — both versions in the message, rebuild named as
    # the way out. Never opened, never migrated under the rug.
    with psycopg.connect(store.dsn) as conn:
        conn.execute("UPDATE meta SET value = 'timescale/0' "
                     "WHERE key = 'schema'")

    with pytest.raises(StoreError) as excinfo:
        LiveStore(store.dsn).require_built()
    message = str(excinfo.value)
    assert "timescale/0" in message and "timescale/1" in message
    assert "m9-migrate" in message


def test_a_reader_never_fabricates_a_projection(pg_dsn):
    # An unreachable database (a DSN whose database does not exist):
    # named refusal, never a silently-empty twin from a typo'd DSN.
    params = psycopg.conninfo.conninfo_to_dict(pg_dsn)
    unreachable = psycopg.conninfo.make_conninfo(
        **{**params, "dbname": "twin_no_such_database"})
    with pytest.raises(StoreError) as excinfo:
        LiveStore(unreachable).require_built()
    assert "build it first" in str(excinfo.value)

    # A database that EXISTS but was never built (the maintenance db
    # carries none of the store's vocabulary): also named.
    unstamped = psycopg.conninfo.make_conninfo(**{**params,
                                                  "dbname": "postgres"})
    with pytest.raises(StoreError) as excinfo:
        LiveStore(unstamped).require_built()
    assert "no schema stamp" in str(excinfo.value)


# ---------------------------------------------------------------------------
# devices — discovered AND online, the lifecycle verdict on the row
# ---------------------------------------------------------------------------
def test_birth_makes_a_device_discovered_and_online(store):
    _birth(store, "SIM-CAM", emitter="m9-sim", metrics=["snapshot"])
    row = [d for d in store.read_state()["discovered"]
           if d["device_id"] == "SIM-CAM"][0]
    assert row["state"] == "online"
    assert row["emitter"] == "m9-sim"
    assert row["metrics"] == ["snapshot"]
    assert row["last_seen"] == T1
    assert row["discovered_at"] == T1


def test_death_takes_the_device_offline_keeping_its_history(store):
    _birth(store, "SIM-CAM")
    store.note_death("SIM-CAM", T2, "sim_shutdown")
    row = [d for d in store.read_state()["discovered"]
           if d["device_id"] == "SIM-CAM"][0]
    assert row["state"] == "offline"
    # The device spoke its own death — its last observation stands.
    assert row["last_seen"] == T1


def test_a_never_observed_device_says_unknown_never_guesses_offline(store):
    # A historical import (the fold's devices, never seen live) carries
    # NULL state — the wire says "unknown", never a guessed "offline".
    # The rescan must not declare what it never observed.
    with psycopg.connect(store.dsn) as conn:
        conn.execute(
            "INSERT INTO devices (device_id, discovered_at, emitter, "
            "metrics, source_line, state, last_seen) "
            "VALUES (%s, %s, %s, %s, %s, NULL, NULL)",
            ("HIST-1", T1, "fold-import", "[]", 3))

    row = [d for d in store.read_state()["discovered"]
           if d["device_id"] == "HIST-1"][0]
    assert row["state"] is None
    # ...and it is NOT stale-online: the rescan's list is for devices
    # the store CLAIMS are online, not for the never-observed.
    assert [s["device_id"] for s in store.stale_online_devices()] == []


# ---------------------------------------------------------------------------
# readings — fail-closed, latest-wins, scalar-only
# ---------------------------------------------------------------------------
def test_reading_for_an_unknown_device_is_refused_by_name(store):
    with pytest.raises(StoreError) as excinfo:
        store.note_reading("SIM-GHOST", "temp_c", 3.5, T1)
    assert "unknown device" in str(excinfo.value)
    assert "BIRTH" in str(excinfo.value)


def test_reading_from_an_offline_device_is_refused_by_name(store):
    _birth(store, "SIM-CAM")
    store.note_death("SIM-CAM", T2, "sim_shutdown")
    with pytest.raises(StoreError) as excinfo:
        store.note_reading("SIM-CAM", "temp_c", 3.5, T3)
    assert "not online" in str(excinfo.value)
    assert "rebirth" in str(excinfo.value).lower() or "NBIRTH" in str(excinfo.value)


def test_reading_value_must_be_a_json_scalar(store):
    _birth(store, "SIM-CAM")
    with pytest.raises(StoreError) as excinfo:
        store.note_reading("SIM-CAM", "pos", {"x": 1}, T1)
    assert "not a JSON scalar" in str(excinfo.value)

    # NaN is not a reading either (allow_nan=False) — a ValueError from
    # the serializer, not a stored blob.
    with pytest.raises(ValueError):
        store.note_reading("SIM-CAM", "temp_c", float("nan"), T1)


def test_booleans_are_scalars(store):
    # bool is an int subclass in Python — the lane must accept it
    # explicitly, or a device reporting True loses its reading.
    _birth(store, "SIM-CAM")
    store.note_reading("SIM-CAM", "alarm", True, T1)
    assert store.read_state()["readings"]["SIM-CAM"]["alarm"]["value"] is True


def test_readings_are_latest_wins_and_the_clock_never_rewinds(store):
    _birth(store, "SIM-CAM")
    store.note_reading("SIM-CAM", "temp_c", 3.5, T1)
    store.note_reading("SIM-CAM", "temp_c", 9.9, T2)
    # A late-arriving OLDER reading: the value stands, the clock stands.
    store.note_reading("SIM-CAM", "temp_c", 0.1, "2026-12-31T11:59:00.000+00:00")

    readings = store.read_state()["readings"]["SIM-CAM"]
    assert readings["temp_c"] == {"value": 9.9, "ts": T2}
    row = [d for d in store.read_state()["discovered"]
           if d["device_id"] == "SIM-CAM"][0]
    assert row["last_seen"] == T2  # only FORWARD


def test_an_unparseable_stamp_is_refused_and_never_pins_a_metric(store):
    # GIVEN a born device with one honest reading:
    _birth(store, "SIM-CAM")
    store.note_reading("SIM-CAM", "temp_c", 3.5, T1)

    # WHEN a stamp that cannot be parsed arrives:
    with pytest.raises(StoreError, match="zzz"):
        store.note_reading("SIM-CAM", "temp_c", 9.9, "zzz")

    # THEN the metric is NOT pinned — the clock has not moved, and the
    # next honest reading still lands. ("zzz" outranks every honest
    # stamp in a string comparison, forever; instants cannot be
    # poisoned that way.)
    row = [d for d in store.read_state()["discovered"]
           if d["device_id"] == "SIM-CAM"][0]
    assert row["last_seen"] == T1
    store.note_reading("SIM-CAM", "temp_c", 1.1, T2)
    assert store.read_state()["readings"]["SIM-CAM"]["temp_c"] == \
        {"value": 1.1, "ts": T2}


def test_stamps_compare_as_instants_not_strings(store):
    # GIVEN a reading at 12:00:00Z (the birth precedes it, so the
    # first reading DOES move the device's clock):
    _birth(store, "SIM-CAM", at="2026-12-31T11:00:00.000+00:00")
    store.note_reading("SIM-CAM", "temp_c", 3.5,
                       "2026-12-31T12:00:00.000+00:00")

    # WHEN the SAME instant arrives spelled with an offset — 13:00+01:00
    # IS 12:00Z:
    store.note_reading("SIM-CAM", "temp_c", 9.9,
                       "2026-12-31T13:00:00.000+01:00")
    # THEN it ties — no rewrite, no rewind (the string sorts HIGHER;
    # the instant does not):
    assert store.read_state()["readings"]["SIM-CAM"]["temp_c"] == \
        {"value": 3.5, "ts": "2026-12-31T12:00:00.000+00:00"}

    # WHEN an OLDER instant arrives whose string sorts higher —
    # 12:59:59+01:00 is 11:59:59Z, older than 12:00Z:
    store.note_reading("SIM-CAM", "temp_c", 7.7,
                       "2026-12-31T12:59:59.000+01:00")
    # THEN the metric stands — a string comparison would have rewound
    # it ("…T12:59…" > "…T12:00…"):
    assert store.read_state()["readings"]["SIM-CAM"]["temp_c"] == \
        {"value": 3.5, "ts": "2026-12-31T12:00:00.000+00:00"}
    row = [d for d in store.read_state()["discovered"]
           if d["device_id"] == "SIM-CAM"][0]
    assert row["last_seen"] == "2026-12-31T12:00:00.000+00:00"


# ---------------------------------------------------------------------------
# the lifecycle table — the lane's accounting, in record order
# ---------------------------------------------------------------------------
def test_gap_is_a_named_window_with_its_ends(store):
    store.note_gap(T2, T1, T2, "broker_disconnect", device_id="SIM-CAM")
    rows = [r for r in _lifecycle_rows(store) if r["event"] == "gap"]
    assert len(rows) == 1
    assert rows[0]["device_id"] == "SIM-CAM"
    detail = json.loads(rows[0]["detail"])
    assert detail == {"from": T1, "to": T2, "reason": "broker_disconnect",
                      "device_id": "SIM-CAM"}


def test_refused_and_malformed_are_separable_events(store):
    # The audit question these two events answer: was the message
    # garbage (malformed), or was it fine but the device earned no
    # write (refused)? One table, two events, never merged.
    store.note_refused(T1, "spBv1.0/twin-poc/NDATA/SIM-X",
                       "reading from 'SIM-X' while it is not online")
    store.note_malformed_live(T2, "spBv1.0/twin-poc/NDATA/SIM-X",
                              "payload is not JSON")
    events = [r["event"] for r in _lifecycle_rows(store)]
    assert events == ["refused", "malformed"]
    refused = json.loads(_lifecycle_rows(store)[0]["detail"])
    assert "not online" in refused["detail"]


def test_transport_events_have_a_closed_vocabulary(store):
    store.note_transport("transport_up", T1)
    store.note_transport("transport_down", T2, detail="connection reset")
    rows = [r for r in _lifecycle_rows(store)
            if r["event"].startswith("transport")]
    assert [r["event"] for r in rows] == ["transport_up", "transport_down"]
    assert json.loads(rows[1]["detail"])["detail"] == "connection reset"

    with pytest.raises(StoreError) as excinfo:
        store.note_transport("transport_flappy", T3)
    assert "unknown transport event" in str(excinfo.value)


def test_lifecycle_is_record_order_with_the_wire_stamp(store):
    _birth(store, "SIM-CAM", at=T1)
    store.note_death("SIM-CAM", T2, "sim_shutdown")
    rows = _lifecycle_rows(store)
    assert [r["event"] for r in rows] == ["birth", "death"]
    assert rows[0]["at"] == T1  # the wire's word, not the store's clock
    assert rows[1]["at"] == T2
    assert rows[0]["seq"] < rows[1]["seq"]


# ---------------------------------------------------------------------------
# the rescan's input — stale claims, listed by the store
# ---------------------------------------------------------------------------
def test_stale_online_devices_lists_only_online_ones(store):
    _birth(store, "SIM-B")
    _birth(store, "SIM-A", at=T1)
    store.note_death("SIM-B", T2, "sim_shutdown")
    stale = store.stale_online_devices()
    # A new process observed NOTHING: every prior 'online' claim is
    # stale. The store lists; it never declares on its own.
    assert [s["device_id"] for s in stale] == ["SIM-A"]
    assert stale[0]["last_seen"] == T1


# ---------------------------------------------------------------------------
# T5's binding column — the round trip, the COALESCE, and the volume
# that predates it (the upgraded stack's old volume: stamp intact,
# column absent — the reader serves, the writers name the rebuild)
# ---------------------------------------------------------------------------
def _birth_with_template(store, device_id, template_id, at=T1):
    store.note_birth({"device_id": device_id, "emitter": "m9-sim",
                      "metrics": ["pressure"], "template_id": template_id},
                     None, at)


def _discovered_row(store, device_id) -> dict:
    for row in store.read_state()["discovered"]:
        if row["device_id"] == device_id:
            return row
    raise AssertionError(f"{device_id} was never discovered")


def _strip_template_column(store) -> None:
    """The pre-T5 volume's shape: everything T1–T4 built, minus the
    column T5 added. The stamp still matches — a reader opens the
    volume; only the doors that NAME the column refuse."""
    with psycopg.connect(store.dsn, autocommit=True) as conn:
        conn.execute("ALTER TABLE devices DROP COLUMN template_id")


def test_a_bound_birth_carries_its_template_through_the_row(store):
    _birth_with_template(store, "SIM-PRESSURE-HEADER", "pressure")
    assert (_discovered_row(store, "SIM-PRESSURE-HEADER")["template_id"]
            == "pressure")


def test_a_hintless_rebirth_never_unbinds(store):
    # GIVEN a bound device:
    _birth_with_template(store, "SIM-PRESSURE-HEADER", "pressure")

    # WHEN it rebirths WITHOUT a hint (the wire went quiet about what
    # it is — absence is not a retraction):
    _birth(store, "SIM-PRESSURE-HEADER", at=T2)

    # THEN the established binding stands — COALESCE at the store's own
    # door, not only at the bridge's seam:
    assert (_discovered_row(store, "SIM-PRESSURE-HEADER")["template_id"]
            == "pressure")

    # AND a rebirth carrying the SAME template reaffirms it (the
    # upsert never duplicates, the binding never flips):
    _birth_with_template(store, "SIM-PRESSURE-HEADER", "pressure", at=T3)
    assert (_discovered_row(store, "SIM-PRESSURE-HEADER")["template_id"]
            == "pressure")


def test_a_pre_t5_volume_is_served_absent_never_guessed(store):
    _birth(store, "SIM-OLD")
    _strip_template_column(store)

    # THEN the whole projection still serves — the missing column is
    # the honest null, never a KeyError, never a guessed template:
    row = _discovered_row(store, "SIM-OLD")
    assert row["template_id"] is None
    assert row["state"] == "online"

    # AND every door that NAMES the column refuses by name, with the
    # rebuild as the way out — a half-answer is worse than a refusal:
    with pytest.raises(StoreError, match="predates T5"):
        store.device_binding("SIM-OLD")
    with pytest.raises(StoreError, match="predates T5"):
        store.note_birth({"device_id": "SIM-NEW", "emitter": "m9-sim",
                          "metrics": ["pressure"]}, None, T2)


def test_init_schema_adds_the_binding_column_and_keeps_the_row(store):
    _birth(store, "SIM-OLD")
    _strip_template_column(store)

    # WHEN the build re-runs its schema (m9-migrate's init_schema —
    # idempotent by design: IF NOT EXISTS everywhere, the stamp
    # re-stamped with the SAME word):
    store.init_schema()

    # THEN the column is back, the pre-T5 row survives with the honest
    # null binding (it never announced a template — the rebuild never
    # fabricates one), and the stamp is untouched:
    assert store.device_binding("SIM-OLD") == {"template_id": None}
    assert _discovered_row(store, "SIM-OLD")["state"] == "online"
    with psycopg.connect(store.dsn) as conn:
        stamp = conn.execute(
            "SELECT value FROM meta WHERE key = 'schema'").fetchone()[0]
    assert stamp == SCHEMA