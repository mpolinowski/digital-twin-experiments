"""The live feed: the plant stand-in's cycle + the twin's live-lane fold.

Mike's unattended directive (2026-12-29) approved the live feed as
MISSION Next item 6. Two halves, both pinned here:

1. **live.py tells the truth about the band** — nominal/recovery readings
   sit inside the declared cold-chain window, the drift reading is
   outside it ON PURPOSE, and the drift step carries the plant's own
   verdict as a full entity arc (created → failed gate → rejected), so
   the alarm doc's gate-failed rule fires AND the state machine's fold
   stays clean. Values are deterministic: the same step always reports
   the same reading.
2. **The twin folds the lane without lying about it** — live records join
   the canonical records under one contract, line numbers continue, the
   alarm scan sees the present, appends become visible without a
   restart, and dirt in the lane degrades to the last-good snapshot
   instead of taking the surface down.

The canonical log is touched READ-ONLY throughout (its sha is pinned
after every emitter run) — the same discipline the discovery emitter
tests hold.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from milestone_4_app import live, quality
from milestone_4_app.api import server as edge

APP_DIR = Path(__file__).resolve().parents[1]
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"
POLICIES = edge.load_policies()

BASE_STAMP = "2026-12-29T12:00:00+00:00"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _records(path: Path) -> list[dict]:
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ---------------------------------------------------------------------------
# the cycle — the story it tells, and the values that tell it
# ---------------------------------------------------------------------------
def test_cycle_tells_the_truth_about_the_declared_band():
    # GIVEN the declared cold-chain window:
    lo, hi = quality.COLD_CHAIN_MIN_C, quality.COLD_CHAIN_MAX_C
    # THEN every nominal/recovery reading sits inside it and the drift
    # reading sits outside it — a cycle that lied about the band would
    # make the whole failure story fictional:
    for phase, value in live.CYCLE:
        in_band = lo <= value <= hi
        if phase == "drift":
            assert not in_band
        else:
            assert in_band


def test_nominal_step_emits_one_reading_in_the_canonical_shape():
    records, next_id = live.build_step(
        0, stamp=BASE_STAMP, next_event_id=264,
        zone="cold_store", metric="temp_c")
    assert len(records) == 1
    rec = records[0]
    assert rec["type"] == "telemetry_read"
    assert rec["event_id"] == "EV-000264"
    assert rec["at"] == BASE_STAMP
    # The canonical telemetry shape, exactly (payload: metric/ts/value/
    # zone) — the readings lane's contract, byte-compatible with history:
    assert set(rec["payload"]) == {"metric", "ts", "value", "zone"}
    assert rec["payload"]["metric"] == "temp_c"
    assert rec["payload"]["zone"] == "cold_store"
    assert rec["payload"]["ts"] == BASE_STAMP
    assert next_id == 265


def test_drift_step_emits_the_plants_own_verdict_arc():
    # Step 2 of the cycle is DRIFT: the reading is out of band AND the
    # plant records its verdict as a full entity arc — created, failed
    # gate, rejected — in the order the state machine's fold needs. The
    # alarm doc's gate-failed rule fires on the middle record.
    step = [i for i, (phase, _) in enumerate(live.CYCLE)
            if phase == "drift"][0]
    records, next_id = live.build_step(
        step, stamp=BASE_STAMP, next_event_id=300,
        zone="cold_store", metric="temp_c")
    assert len(records) == 4
    reading, created, verdict, rejected = records
    phase, value = live.cycle_step(step)
    assert reading["type"] == "telemetry_read"
    assert reading["payload"]["value"] == value
    assert not (quality.COLD_CHAIN_MIN_C <= value
                <= quality.COLD_CHAIN_MAX_C)
    # The probe entity enters the flow at receiving — the canonical
    # entity_created shape, so the fold can put its work center busy:
    assert created["type"] == "entity_created"
    assert created["event_id"] == "EV-000301"
    assert created["payload"]["kind"] == "box_in"
    assert created["payload"]["step"] == "receiving"
    assert created["payload"]["entity_id"] == f"PROBE-{step:04d}"
    # No order declared on the birth: the KPI contract is per-order (a
    # second order id is a loud KpiError by design), and a verdict probe
    # is not production — it declares no order the ledger never ran.
    # The fold's job_started guard is "always", so the absent job id
    # flows through cleanly (pinned end-to-end by the /v1/kpis test):
    assert "order_id" not in created["payload"]
    # The failed gate — the violation's fuel:
    assert verdict["type"] == "inspection_recorded"
    assert verdict["event_id"] == "EV-000302"
    payload = verdict["payload"]
    assert payload["gate"] == "fail"
    assert payload["entity_id"] == f"PROBE-{step:04d}"
    # The reasons quote the ACTUAL reading and the DECLARED window —
    # evidence a human can check, never a vague "anomaly".
    assert any(str(value) in reason and
               str(quality.COLD_CHAIN_MAX_C) in reason
               for reason in payload["reasons"])
    # The rejection completes the arc: remedial done, center back idle,
    # no machine stranded in a failed state:
    assert rejected["type"] == "entity_rejected"
    assert rejected["event_id"] == "EV-000303"
    assert rejected["payload"]["entity_id"] == f"PROBE-{step:04d}"
    assert next_id == 304


def test_recovery_moves_the_reading_but_closes_nothing():
    # RECOVERY: back in band, and NO verdict record — the log cannot
    # close a violation, only a human decision can (the O4 story).
    recovery_steps = [i for i, (phase, _) in enumerate(live.CYCLE)
                      if phase == "recovery"]
    for step in recovery_steps:
        records, _next = live.build_step(
            step, stamp=BASE_STAMP, next_event_id=400,
            zone="cold_store", metric="temp_c")
        assert len(records) == 1
        assert records[0]["type"] == "telemetry_read"


def test_event_ids_continue_from_seed_and_lane(tmp_path):
    seed = tmp_path / "seed.jsonl"
    seed.write_text(json.dumps({"event_id": "EV-000263", "type": "x",
                                "at": BASE_STAMP}) + "\n", encoding="utf-8")
    lane = tmp_path / "lane.jsonl"
    lane.write_text(json.dumps({"event_id": "EV-000270", "type": "y",
                                "at": BASE_STAMP}) + "\n", encoding="utf-8")
    # The max across seed AND lane wins — collision-free without either
    # writer knowing the other's schedule:
    assert live.next_event_id(seed, lane) == 271
    assert live.next_event_id(lane) == 271
    assert live.next_event_id(tmp_path / "missing.jsonl") == 1


# ---------------------------------------------------------------------------
# the CLI — deterministic mode, refusals, and the untouched canonical log
# ---------------------------------------------------------------------------
def test_steps_mode_is_deterministic_and_spares_the_canonical_log(tmp_path):
    lane_a = tmp_path / "a.jsonl"
    lane_b = tmp_path / "b.jsonl"
    canonical_sha_before = _sha(M1_LOG)
    rc = live.main(["--out", str(lane_a), "--events", str(M1_LOG),
                    "--steps", "5", "--at", BASE_STAMP, "--interval", "10"])
    assert rc == 0
    live.main(["--out", str(lane_b), "--events", str(M1_LOG),
               "--steps", "5", "--at", BASE_STAMP, "--interval", "10"])
    # Same run, same bytes — the emitter has no random source at all:
    assert lane_a.read_bytes() == lane_b.read_bytes()
    # The canonical log is read-only material: its sha never moves:
    assert _sha(M1_LOG) == canonical_sha_before
    records = _records(lane_a)
    # 5 steps = 5 readings + the drift step's 3-record verdict arc:
    assert len(records) == 8
    assert [r["type"] for r in records] == [
        "telemetry_read", "telemetry_read",
        "telemetry_read", "entity_created", "inspection_recorded",
        "entity_rejected", "telemetry_read", "telemetry_read",
    ]
    # Event ids continue from the canonical log's max (EV-000263):
    assert records[0]["event_id"] == "EV-000264"
    assert records[-1]["event_id"] == "EV-000271"
    # Stamps are spaced by the interval from the base — deterministic:
    assert records[1]["at"] == "2026-12-29T12:00:10+00:00"
    assert records[7]["at"] == "2026-12-29T12:00:40+00:00"


def test_refusals_are_named_with_exit_2_and_write_nothing(tmp_path, capsys):
    lane = tmp_path / "lane.jsonl"
    rc = live.main(["--out", str(lane), "--steps", "1", "--at", "yesterday"])
    assert rc == 2
    assert "refused" in capsys.readouterr().err
    assert not lane.exists()
    rc = live.main(["--out", str(lane), "--steps", "-1"])
    assert rc == 2
    assert "refused" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# the twin's fold — one snapshot, continuing line numbers, honest dirt
# ---------------------------------------------------------------------------
@pytest.fixture()
def lane(tmp_path):
    """A live lane holding exactly one full cycle, emitted deterministically."""
    path = tmp_path / "live.jsonl"
    rc = live.main(["--out", str(path), "--events", str(M1_LOG),
                    "--steps", str(len(live.CYCLE)), "--at", BASE_STAMP])
    assert rc == 0
    return path


def test_live_lane_folds_with_continuing_line_numbers(lane):
    app = edge.TwinAPI(M1_LOG, POLICIES, live_path=lane)
    status, payload = app.dispatch("GET", "/v1/events", "ops",
                                   {"limit": ["1000"]})
    assert status == 200
    events = payload["events"]
    # Canonical history first, then the lane — one list, one contract:
    assert events[262]["event_id"] == "EV-000263"   # canonical's last
    live_events = [e for e in events if e["line"] > 263]
    # One cycle = 5 readings + the drift step's 3-record verdict arc:
    assert len(live_events) == len(live.CYCLE) + 3
    # Line numbers CONTINUE from the canonical log's last line (263):
    assert live_events[0]["line"] == 264
    assert live_events[-1]["line"] == 263 + len(live_events)
    assert payload["truncated"] is False


def test_without_a_live_lane_the_surface_is_unchanged():
    app = edge.TwinAPI(M1_LOG, POLICIES)
    status, payload = app.dispatch("GET", "/v1/events", "ops",
                                   {"limit": ["1000"]})
    assert status == 200
    assert len(payload["events"]) == 263
    assert payload["events"][-1]["line"] == 263


def test_a_missing_live_lane_is_the_optional_default(tmp_path):
    # The lane file does not exist yet (emitter has not run) — the twin
    # serves canonical-only, exactly as before. No error, no note lies.
    app = edge.TwinAPI(M1_LOG, POLICIES,
                       live_path=tmp_path / "not-yet.jsonl")
    status, payload = app.dispatch("GET", "/v1/events", "ops",
                                   {"limit": ["1000"]})
    assert status == 200
    assert len(payload["events"]) == 263


def test_appends_become_visible_without_a_restart(tmp_path):
    lane = tmp_path / "live.jsonl"
    app = edge.TwinAPI(M1_LOG, POLICIES, live_path=lane)
    before = app.dispatch("GET", "/v1/events", "ops", {"limit": ["1000"]})
    assert before[1]["events"][-1]["line"] == 263
    # The emitter appends one cycle — the twin's stat fingerprint moves,
    # the next request re-reads, and the present is visible:
    rc = live.main(["--out", str(lane), "--events", str(M1_LOG),
                    "--steps", "2", "--at", BASE_STAMP])
    assert rc == 0
    status, payload = app.dispatch("GET", "/v1/events", "ops",
                                   {"limit": ["1000"]})
    assert status == 200
    assert len(payload["events"]) == 265
    assert payload["events"][-1]["line"] == 265


def test_a_torn_tail_from_a_mid_write_flush_is_dropped(tmp_path):
    # The emitter was SIGKILLed mid-write: a partial last line. The
    # reader's torn-tail discipline drops it loudly — the surface keeps
    # serving, the partial record is never fabricated into existence.
    lane = tmp_path / "live.jsonl"
    live.main(["--out", str(lane), "--events", str(M1_LOG),
               "--steps", "2", "--at", BASE_STAMP])
    with lane.open("a", encoding="utf-8") as fh:
        fh.write('{"at": "2026-12-29T')
    app = edge.TwinAPI(M1_LOG, POLICIES, live_path=lane)
    status, payload = app.dispatch("GET", "/v1/events", "ops",
                                   {"limit": ["1000"]})
    assert status == 200
    assert len(payload["events"]) == 265   # the torn line is not a record


def test_a_corrupt_live_record_keeps_the_last_good_snapshot(tmp_path,
                                                            capsys):
    # Dirt is data, not a takedown: a contract-breaking record in the
    # lane makes the re-read refuse — the last good snapshot stays on
    # duty and the refusal goes to stderr, named.
    lane = tmp_path / "live.jsonl"
    live.main(["--out", str(lane), "--events", str(M1_LOG),
               "--steps", "2", "--at", BASE_STAMP])
    app = edge.TwinAPI(M1_LOG, POLICIES, live_path=lane)
    good = app.dispatch("GET", "/v1/events", "ops", {"limit": ["1000"]})
    assert good[0] == 200
    with lane.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "no_id", "at": BASE_STAMP}) + "\n")
    capsys.readouterr()
    status, payload = app.dispatch("GET", "/v1/events", "ops",
                                   {"limit": ["1000"]})
    assert status == 200
    assert len(payload["events"]) == 265          # last good, unchanged
    err = capsys.readouterr().err
    assert "re-read refused" in err and "event_id" in err


def test_drift_lights_the_bell_through_the_fold(lane):
    # The money test: the folded lane's drift verdict reaches the alarm
    # scan — a real gate_failed violation on the probe entity, with the
    # stable id the audit lane records decisions against — and the
    # verdict arc left no machine stranded (zero fold rejections).
    app = edge.TwinAPI(M1_LOG, POLICIES, live_path=lane)
    status, payload = app.dispatch("GET", "/v1/alarms", "ops")
    assert status == 200
    ours = [v for v in payload["violations"]
            if v["kind"] == "gate_failed"]
    assert len(ours) == 1
    violation = ours[0]
    probe = f"PROBE-{[i for i, (p, _) in enumerate(live.CYCLE) if p == 'drift'][0]:04d}"
    assert violation["subject"] == probe
    assert violation["id"] == f"gate_failed:{probe}#1"
    assert violation["fields"]["gate"] == "fail"
    # The evidence chain points at the lane's own inspection record:
    assert violation["evidence"]["event_ids"][0].startswith("EV-0002")
    # The arc closed cleanly — a stranded machine would show up as a
    # fold_rejection violation, and this fold has none:
    assert not any(v["kind"] == "fold_rejection"
                   for v in payload["violations"])


def test_the_live_lane_does_not_break_the_per_order_kpi_contract(lane):
    # The KPI route folds ONE order per log by design — a second order
    # id anywhere in the records is a loud refusal (kpi._order_ids).
    # The live lane's probe arc must not declare orders the ledger
    # never ran, or /v1/kpis — the app's BOOT route — dies the moment
    # the feed starts appending. This is the regression pin for that
    # exact failure: lane folded in, KPIs still computed.
    app = edge.TwinAPI(M1_LOG, POLICIES, live_path=lane)
    status, payload = app.dispatch("GET", "/v1/kpis", "ops")
    assert status == 200
    assert payload  # a real KPI payload, not an empty shell


def test_the_events_cap_keeps_the_newest_window():
    # Tail retention, pinned: on a growing append-only log the newest
    # window is the useful one (LIVE rides it). A >limit log truncates
    # its OLDER head, and the flag says so.
    app = edge.TwinAPI(M1_LOG, POLICIES)
    status, payload = app.dispatch("GET", "/v1/events", "ops",
                                   {"limit": ["2"]})
    assert status == 200
    lines = [e["line"] for e in payload["events"]]
    assert lines == [262, 263]          # the NEWEST two, not the first two
    assert payload["truncated"] is True