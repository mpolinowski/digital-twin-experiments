"""The gateway's mirror seam (T1): the lane takes the record, the
store folds exactly what the lane took.

gateway.py is standalone BY DISCIPLINE — its AST gate (m6's test_r1)
forbids ANY internal or third-party import, anywhere in the tree. The
store arrives by INJECTION (``serve(store=...)``, wired in the stack
entry), duck-typed: the handler only ever calls ``apply_*``. These
tests drive the handler's record path WITHOUT sockets — ``_record_decision``
and ``_mirror_to_store`` are plain methods, so a stand-in handler is
enough — and pin the three claims:

1. classification is ``_fold_writes``' shape chain, verbatim (a record
   belongs to a lane by its SHAPE, never by its action alone —
   'remove' lives in two lanes);
2. a mirror failure never fails the decision: the record is on the lane
   (the truth), the failure is named on stderr, the projection is
   rebuildable (m9-migrate);
3. no store configured -> the lane lands the record and nothing else —
   the existing behavior, untouched.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from milestone_6_app.deploy.gateway import gateway

from milestone_9_app.store import LiveStore

LANE_REC = {"at": "2026-12-31T10:00:00Z", "actor": "ops",
            "action": "place", "placement_id": "u-1", "device_id": "dev-1",
            "point": {"x": 1.0, "y": 0.5}, "profile_id": "p1",
            "config": None, "version": 1}

USER_REC = {"at": "2026-12-31T11:00:00Z", "actor": "ops", "action": "add",
            "username": "ana", "level": "operator",
            "subject": "spBv1.0/ana", "version": 1}

NAME_REC = {"at": "2026-12-31T12:00:00Z", "actor": "ops", "action": "set",
            "target": {"kind": "room", "id": "dock"}, "name": "Receiving",
            "version": 1}

# An alarm decision (O4): the lane takes it, no lane's shape — the
# store holds nothing for it.
ALARM_REC = {"at": "2026-12-31T09:00:00Z", "actor": "ops",
             "action": "ack", "alarm_id": "a-1", "version": 1}


class _RecordingStore:
    """The duck-typed store the handler talks to — records the calls."""

    def __init__(self):
        self.calls = []

    def apply_device_write(self, rec, line):
        self.calls.append(("device", rec, line))

    def apply_user_write(self, rec, line):
        self.calls.append(("user", rec, line))

    def apply_name_write(self, rec, line):
        self.calls.append(("name", rec, line))


def _fake_self(audit_path, store):
    """The handler stand-in, done honestly: the two methods bound to a
    namespace that carries only what they read."""
    ns = SimpleNamespace(audit_path=audit_path, store=store)
    ns._mirror_to_store = (lambda record, line:
                           gateway._GatewayHandler._mirror_to_store(
                               ns, record, line))
    return ns


# ---------------------------------------------------------------------------
# classification — the fold's shape chain, verbatim
# ---------------------------------------------------------------------------
def test_device_record_mirrors_to_the_device_lane(tmp_path):
    audit = tmp_path / "audit.jsonl"
    store = _RecordingStore()
    status, payload = gateway._GatewayHandler._record_decision(
        _fake_self(audit, store), LANE_REC)
    assert status == 201
    assert payload == LANE_REC
    assert json.loads(audit.read_text(encoding="utf-8").splitlines()[0]) \
        == LANE_REC
    assert store.calls == [("device", LANE_REC, 1)]


def test_user_record_mirrors_to_the_users_lane(tmp_path):
    audit = tmp_path / "audit.jsonl"
    store = _RecordingStore()
    status, _ = gateway._GatewayHandler._record_decision(
        _fake_self(audit, store), USER_REC)
    assert status == 201
    assert store.calls == [("user", USER_REC, 1)]


def test_name_record_mirrors_to_the_names_lane(tmp_path):
    audit = tmp_path / "audit.jsonl"
    store = _RecordingStore()
    status, _ = gateway._GatewayHandler._record_decision(
        _fake_self(audit, store), NAME_REC)
    assert status == 201
    assert store.calls == [("name", NAME_REC, 1)]


def test_alarm_decision_mirrors_nothing(tmp_path):
    """The ack/resolve lane (O4) has no store lane: the record lands on
    the audit lane, the store holds nothing for it — silently, by
    design (the shape says there is nothing to fold)."""
    audit = tmp_path / "audit.jsonl"
    store = _RecordingStore()
    status, _ = gateway._GatewayHandler._record_decision(
        _fake_self(audit, store), ALARM_REC)
    assert status == 201
    assert store.calls == []


def test_remove_lands_by_shape_not_by_action(tmp_path):
    """'remove' lives in TWO lanes — the chain's shape decides: a
    username removes from the users lane, a placement_id from the
    devices lane. The mirror holds the same chain, never a private
    opinion."""
    audit = tmp_path / "audit.jsonl"
    store = _RecordingStore()
    self = _fake_self(audit, store)
    gateway._GatewayHandler._record_decision(
        self, {"at": "x", "actor": "ops", "action": "remove",
               "username": "ana", "version": 2})
    gateway._GatewayHandler._record_decision(
        self, {"at": "x", "actor": "ops", "action": "remove",
               "placement_id": "u-1", "device_id": "dev-1", "version": 3})
    assert [c[0] for c in store.calls] == ["user", "device"]


# ---------------------------------------------------------------------------
# the line the journal states — the lane's own position, counted at
# append time
# ---------------------------------------------------------------------------
def test_mirror_states_the_lanes_line(tmp_path):
    """The second record mirrors at line 2 — the journal states the
    position the record OCCUPIES, counted before the append that
    creates it."""
    audit = tmp_path / "audit.jsonl"
    store = _RecordingStore()
    self = _fake_self(audit, store)
    gateway._GatewayHandler._record_decision(self, LANE_REC)
    gateway._GatewayHandler._record_decision(self, LANE_REC)
    assert [c[2] for c in store.calls] == [1, 2]


# ---------------------------------------------------------------------------
# failure discipline — the decision outlives the projection
# ---------------------------------------------------------------------------
def test_mirror_failure_never_fails_the_decision(tmp_path, capsys):
    """The store refuses (a broken projection): the record is still on
    the lane (the truth), the response is still 201, and the refusal
    is NAMED on stderr — a projection that silently stopped mirroring
    is a lie waiting to happen."""
    audit = tmp_path / "audit.jsonl"

    class _BrokenStore:
        def apply_device_write(self, rec, line):
            raise RuntimeError("disk on fire")

    status, payload = gateway._GatewayHandler._record_decision(
        _fake_self(audit, _BrokenStore()), LANE_REC)
    assert status == 201
    assert payload == LANE_REC
    assert json.loads(audit.read_text(encoding="utf-8").splitlines()[0]) \
        == LANE_REC
    err = capsys.readouterr().err
    assert "mirror refused" in err
    # The recovery is NAMED, not implied. The name is the gateway's own
    # frozen text (m6's source, shared and pinned by m8's suite — it
    # names the migration tool of the build that froze it); what this
    # gate pins is that a named recovery exists, never a silent one.
    assert "migrate" in err


def test_no_store_configured_lands_and_nothing_else(tmp_path):
    """The existing behavior, untouched: store None -> the record lands
    on the lane, 201, and no mirror is even attempted."""
    audit = tmp_path / "audit.jsonl"
    status, payload = gateway._GatewayHandler._record_decision(
        _fake_self(audit, None), LANE_REC)
    assert status == 201
    assert payload == LANE_REC
    assert audit.read_text(encoding="utf-8").count("\n") == 1


def test_no_audit_lane_refuses_to_record(tmp_path):
    """No lane configured -> 503: a decision that did not land is not
    a decision (the edge's existing discipline, unchanged by the
    mirror)."""
    status, payload = gateway._GatewayHandler._record_decision(
        _fake_self(None, _RecordingStore()), LANE_REC)
    assert status == 503
    assert "audit lane" in payload["detail"]


# ---------------------------------------------------------------------------
# the real store, end to end — the seam joined, not mocked
# ---------------------------------------------------------------------------
def test_records_land_in_a_real_store(tmp_path, clean_dsn):
    """Three records, three lanes, one real LiveStore: after the
    handler's record path, the projection holds the state — the seam
    works with the object it was built for, not just a stand-in."""
    audit = tmp_path / "audit.jsonl"
    store = LiveStore(clean_dsn)
    store.init_schema()
    store.import_layout({"dock": [-5.2, -1.5, -1.5, 1.5]}, 0.25)
    store.import_vocab(["viewer"], ["spBv1.0/%"], {"on_ack": True})
    store.import_seed_placements([])
    store.import_seed_users([])
    store.import_seed_names({})
    self = _fake_self(audit, store)
    gateway._GatewayHandler._record_decision(self, LANE_REC)
    gateway._GatewayHandler._record_decision(self, USER_REC)
    gateway._GatewayHandler._record_decision(self, NAME_REC)

    st = store.read_state()
    assert [p["placement_id"] for p in st["placements"]] == ["u-1"]
    assert [u["username"] for u in st["users"]] == ["ana"]
    assert st["names"]["rooms"] == {"dock": "Receiving"}
    assert st["users_version"] == 1
    assert st["names_version"] == 1