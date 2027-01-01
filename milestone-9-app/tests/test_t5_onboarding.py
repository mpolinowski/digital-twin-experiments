"""T5's dynamic onboarding gate: the bridge's template-hint door.

The pure ingest seam again (no broker — the security order's wire half
lives in test_t5_broker_security.py, against the REAL credentialed
broker). What is pinned HERE, per the T5 spec:

  - a known template hint (template_id + schema_version, both against
    the REAL seed registry) lands the device in the pool BOUND to its
    template — no hand-registration anywhere;
  - an unknown template, an unknown schema_version, or a partial pair
    earns the NAMED quarantine record (device id, the hint it claimed,
    why) — and a device the lane has never seen exists NOWHERE: no
    pool row, no hub state, never silently dropped, never guessed;
  - a missing hint is templateless onboarding, NAMED as such (an
    honest "unknown device", not a failure) — and a hintless rebirth
    NEVER nulls an established binding;
  - a rebirth claiming a DIFFERENT template is refused BY NAME (the
    old binding stays until a human re-places; the device lands online
    under it) — a silent identity swap is not a wire message's
    authority;
  - no registry configured: hinted births fail CLOSED (quarantined BY
    NAME), hintless births still work.

The registry here is the REAL seed registry (load_template_registry) —
the same vocabulary the stack's doors validate, not a test fake.
"""
from __future__ import annotations

import itertools
import json
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from milestone_9_app.bridge import TOPIC_ROOT, MqttBridge
from milestone_9_app.config import MqttConfig
from milestone_9_app.live import LiveHub
from milestone_9_app.migrate import migrate
from milestone_9_app.template_registry import load_template_registry

# The drill's protagonist and the quarantine's victim — SIM- ids, the
# wire's own vocabulary.
PRESSURE_DEV = "SIM-PRESSURE-HEADER"
GHOST_DEV = "SIM-UNKNOWN-01"

# The REAL registry — the same seed files the stack's two doors
# validate (the loader is ALL or NOTHING: a drifting seed fails here
# too, by name).
REGISTRY = load_template_registry()


def _clock():
    """Deterministic stamps: monotonic milliseconds, ISO — the T2
    harness's discipline (lexicographic order matches real order)."""
    base = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)
    ticks = itertools.count()

    def tick() -> str:
        return (base + timedelta(milliseconds=next(ticks) * 1000)
                ).isoformat(timespec="milliseconds")

    return tick


def _build(clean_dsn, tmp_path, registry):
    lane = tmp_path / "audit.jsonl"
    lane.write_text("", encoding="utf-8")
    store = migrate(clean_dsn, audit_path=lane)
    hub = LiveHub()
    cfg = MqttConfig(broker="127.0.0.1", port=18883)
    return MqttBridge(cfg, store, hub, registry=registry, clock=_clock()), \
        store, hub


@pytest.fixture()
def t5_bridge(clean_dsn, tmp_path):
    """A bridge over a fresh store WITH the seed registry."""
    return _build(clean_dsn, tmp_path, REGISTRY)


@pytest.fixture()
def no_registry_bridge(clean_dsn, tmp_path):
    """A bridge over a fresh store with NO registry — the fail-closed
    configuration (a stack that never loaded the vocabulary)."""
    return _build(clean_dsn, tmp_path, None)


def _birth(dev: str, metrics=("pressure",), **hint):
    payload = {"emitter": "m9-sim", "metrics": list(metrics)}
    payload.update(hint)
    return json.dumps(payload)


PRESSURE_HINT = {"template_id": "pressure", "schema_version": "templates/1"}


def _lifecycle(dsn):
    """The lane's accounting, in record order — read straight from SQL
    (the audit view; the store opens its own connection per op)."""
    from psycopg.rows import dict_row
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        return [dict(row) for row in conn.execute(
            "SELECT seq, at, device_id, event, detail FROM lifecycle "
            "ORDER BY seq")]


def _discovered_by_id(store):
    return {d["device_id"]: d for d in store.read_state()["discovered"]}


# ---------------------------------------------------------------------------
# the known hint — the drill's own path, at the seam
# ---------------------------------------------------------------------------
def test_a_known_hint_lands_the_device_bound_to_its_template(t5_bridge):
    b, store, hub = t5_bridge

    # WHEN a birth claims a template the registry knows:
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{PRESSURE_DEV}",
             _birth(PRESSURE_DEV, **PRESSURE_HINT))

    # THEN the device is discovered AND online, BOUND to its template —
    # no hand-registration anywhere (the pool took it from the wire):
    assert hub.status()["devices"][0]["device_id"] == PRESSURE_DEV
    assert _discovered_by_id(store)[PRESSURE_DEV]["template_id"] == "pressure"
    assert [r["event"] for r in _lifecycle(store.dsn)] == ["birth"]
    assert b.summary()["births"] == 1
    assert b.summary()["quarantined"] == 0


def test_a_rebirth_with_the_same_hint_reaffirms_the_binding(t5_bridge):
    b, store, _ = t5_bridge
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{PRESSURE_DEV}",
             _birth(PRESSURE_DEV, **PRESSURE_HINT))

    # WHEN the same device rebirths with the SAME hint:
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{PRESSURE_DEV}",
             _birth(PRESSURE_DEV, **PRESSURE_HINT))

    # THEN the binding is reaffirmed — two births, no refusal record,
    # the row never duplicated (latest-wins):
    assert b.summary()["births"] == 2
    assert _discovered_by_id(store)[PRESSURE_DEV]["template_id"] == "pressure"
    events = [r["event"] for r in _lifecycle(store.dsn)]
    assert events == ["birth", "birth"]


# ---------------------------------------------------------------------------
# the quarantine — named, never a silent drop, never a guess
# ---------------------------------------------------------------------------
def test_an_unknown_template_quarantines_by_name_and_the_device_exists_nowhere(
        t5_bridge):
    b, store, hub = t5_bridge

    # WHEN a birth claims a template the registry has never heard of:
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{GHOST_DEV}",
             _birth(GHOST_DEV, template_id="flux-capacitor",
                    schema_version="templates/1"))

    # THEN the NAMED quarantine record carries the device id, the hint
    # it claimed, and why — and the device exists NOWHERE: no pool row,
    # no hub state, no birth. The record IS the whole accounting.
    rows = _lifecycle(store.dsn)
    assert [r["event"] for r in rows] == ["quarantined"]
    assert rows[0]["device_id"] == GHOST_DEV
    detail = json.loads(rows[0]["detail"])
    assert detail["template_id"] == "flux-capacitor"
    assert detail["schema_version"] == "templates/1"
    assert "unknown template" in detail["why"]
    assert hub.status()["devices"] == []
    assert store.read_state()["discovered"] == []
    assert b.summary()["births"] == 0
    assert b.summary()["quarantined"] == 1


def test_a_partial_hint_pair_is_quarantined_by_name(t5_bridge):
    b, store, _ = t5_bridge

    # WHEN a birth claims an identity in one hand only — template_id
    # without schema_version (and the non-string variant):
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{GHOST_DEV}",
             _birth(GHOST_DEV, template_id="pressure"))
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{GHOST_DEV}",
             _birth(GHOST_DEV, template_id=7, schema_version="templates/1"))

    # THEN both are quarantined BY NAME — the pair rule stated, the
    # device still nowhere (a bad claim never binds, never erases):
    rows = [r for r in _lifecycle(store.dsn)
            if r["event"] == "quarantined"]
    assert len(rows) == 2
    for row in rows:
        assert "pair" in json.loads(row["detail"])["why"]
    assert store.read_state()["discovered"] == []
    assert b.summary()["births"] == 0


def test_an_unknown_schema_version_is_quarantined_by_name(t5_bridge):
    b, store, _ = t5_bridge

    # WHEN the template is known but the schema_version is not:
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{GHOST_DEV}",
             _birth(GHOST_DEV, template_id="pressure",
                    schema_version="sparkplug/b2"))

    rows = [r for r in _lifecycle(store.dsn)
            if r["event"] == "quarantined"]
    assert len(rows) == 1
    assert rows[0]["device_id"] == GHOST_DEV
    assert "schema_version" in json.loads(rows[0]["detail"])["why"]
    assert store.read_state()["discovered"] == []


# ---------------------------------------------------------------------------
# the missing hint — honest "unknown device", NAMED
# ---------------------------------------------------------------------------
def test_a_missing_hint_onboards_templateless_and_is_named(t5_bridge):
    b, store, hub = t5_bridge

    # WHEN a birth carries NO template hint:
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{GHOST_DEV}", _birth(GHOST_DEV))

    # THEN it lands — templateless (generic pool), NAMED as such: the
    # record precedes the birth, the row carries the honest null, and
    # the count says so. Not a failure — an honest unknown.
    assert [r["event"] for r in _lifecycle(store.dsn)] == \
        ["templateless", "birth"]
    assert _discovered_by_id(store)[GHOST_DEV]["template_id"] is None
    assert hub.status()["devices"][0]["device_id"] == GHOST_DEV
    assert b.summary()["templateless"] == 1
    assert b.summary()["births"] == 1
    assert b.summary()["quarantined"] == 0


def test_a_hintless_rebirth_never_unbinds(t5_bridge):
    b, store, _ = t5_bridge
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{PRESSURE_DEV}",
             _birth(PRESSURE_DEV, **PRESSURE_HINT))

    # WHEN the bound device rebirths WITHOUT a hint (the wire went
    # quiet about what it is — absence is not a retraction):
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{PRESSURE_DEV}", _birth(PRESSURE_DEV))

    # THEN the templateless record is written (the birth spoke without
    # claiming) AND the established binding stands — the store's
    # COALESCE, proven at the seam:
    events = [r["event"] for r in _lifecycle(store.dsn)]
    assert events == ["birth", "templateless", "birth"]
    assert _discovered_by_id(store)[PRESSURE_DEV]["template_id"] == "pressure"
    assert b.summary()["templateless"] == 1


# ---------------------------------------------------------------------------
# the rebirth that claims a different identity — refused BY NAME
# ---------------------------------------------------------------------------
def test_a_rebirth_claiming_a_different_template_is_refused_by_name(
        t5_bridge):
    b, store, _ = t5_bridge
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{PRESSURE_DEV}",
             _birth(PRESSURE_DEV, **PRESSURE_HINT))

    # WHEN a rebirth claims a DIFFERENT (but valid) template:
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{PRESSURE_DEV}",
             _birth(PRESSURE_DEV, template_id="humidity",
                    schema_version="templates/1"))

    # THEN the silent swap is refused BY NAME — bound vs claimed on the
    # record, the OLD binding stays (identity is its template; a change
    # is a human decision), and the device lands online under it:
    rows = _lifecycle(store.dsn)
    assert [r["event"] for r in rows] == ["birth", "template_change_refused",
                                          "birth"]
    detail = json.loads(rows[1]["detail"])
    assert detail["bound"] == "pressure"
    assert detail["claimed"] == "humidity"
    assert rows[1]["device_id"] == PRESSURE_DEV
    assert _discovered_by_id(store)[PRESSURE_DEV]["template_id"] == "pressure"
    assert b.summary()["template_change_refused"] == 1
    assert b.summary()["births"] == 2


def test_a_known_device_rebirthing_with_a_bad_hint_keeps_its_binding(
        t5_bridge):
    b, store, hub = t5_bridge
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{PRESSURE_DEV}",
             _birth(PRESSURE_DEV, **PRESSURE_HINT))

    # WHEN the known device rebirths with a hint the registry refuses:
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{PRESSURE_DEV}",
             _birth(PRESSURE_DEV, template_id="flux-capacitor",
                    schema_version="templates/1"))

    # THEN the quarantine record names the refusal AND the device
    # onboards under its ESTABLISHED binding — a bad hint never binds,
    # never erases, and never keeps the device out of the pool it
    # already belongs to:
    events = [r["event"] for r in _lifecycle(store.dsn)]
    assert events == ["birth", "quarantined", "birth"]
    assert _discovered_by_id(store)[PRESSURE_DEV]["template_id"] == "pressure"
    assert hub.status()["devices"][0]["state"] == "online"
    assert b.summary()["quarantined"] == 1
    assert b.summary()["births"] == 2


# ---------------------------------------------------------------------------
# no registry — fail closed, BY NAME
# ---------------------------------------------------------------------------
def test_a_hinted_birth_without_a_registry_fails_closed(no_registry_bridge):
    b, store, hub = no_registry_bridge

    # WHEN a birth claims a template but the stack never loaded the
    # registry (the lane has no vocabulary to check it against):
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{GHOST_DEV}",
             _birth(GHOST_DEV, **PRESSURE_HINT))

    # THEN the birth is quarantined BY NAME — the lane never guesses a
    # template it cannot validate — and the device exists nowhere:
    rows = _lifecycle(store.dsn)
    assert [r["event"] for r in rows] == ["quarantined"]
    assert "registry" in json.loads(rows[0]["detail"])["why"]
    assert hub.status()["devices"] == []
    assert b.summary()["births"] == 0


def test_a_hintless_birth_works_without_a_registry(no_registry_bridge):
    b, store, _ = no_registry_bridge

    # WHEN a birth carries no hint — the vocabulary it never claims is
    # the vocabulary it never needs:
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{GHOST_DEV}", _birth(GHOST_DEV))

    # THEN it onboards templateless, named as such:
    assert [r["event"] for r in _lifecycle(store.dsn)] == \
        ["templateless", "birth"]
    assert b.summary()["templateless"] == 1
    assert b.summary()["births"] == 1


# ---------------------------------------------------------------------------
# the pre-T5 volume — refused BY NAME per message, the lane SURVIVES
# ---------------------------------------------------------------------------
def test_a_pre_t5_volume_refuses_births_by_name_and_the_lane_survives(
        t5_bridge):
    b, store, hub = t5_bridge

    # GIVEN a volume predating T5 — the binding column dropped out from
    # under the lane (the upgraded stack's old volume: the stamp still
    # matches, so every reader opens it; only the binding column is
    # missing):
    with psycopg.connect(store.dsn, autocommit=True) as conn:
        conn.execute("ALTER TABLE devices DROP COLUMN template_id")

    # WHEN a hintless birth arrives — the seeded three's shape, the
    # most common message on any live wire:
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{GHOST_DEV}", _birth(GHOST_DEV))

    # THEN nothing escapes ingest — the store's named pre-T5 StoreError
    # (note_birth's INSERT names the column) is caught at the lane's
    # door. paho re-raises callback errors on the network thread: an
    # unwrapped one kills the lane SILENTLY while the gateway keeps
    # serving. The refusal is named on the record, the device exists
    # nowhere, the hub is untouched:
    assert b.summary()["refused"] == 1
    assert b.summary()["births"] == 0
    assert hub.status()["devices"] == []
    rows = _lifecycle(store.dsn)
    assert [r["event"] for r in rows] == ["templateless", "refused"]
    assert "predates T5" in json.loads(rows[1]["detail"])["detail"]

    # WHEN the next birth arrives — the lane must live to refuse the
    # next one the same honest way, until the store is rebuilt:
    b.ingest(f"{TOPIC_ROOT}/NBIRTH/{GHOST_DEV}", _birth(GHOST_DEV))

    assert b.summary()["refused"] == 2
    assert b.summary()["births"] == 0
    # AND the projection still serves — the reader never crashes on the
    # missing column (the honest null, not a KeyError):
    assert store.read_state()["discovered"] == []