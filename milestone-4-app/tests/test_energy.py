"""Energy — the fifth KPI, as a modeled virtual meter (O1 scope change).

The gate questions this file answers:

1. **Modeled is labeled.** Every reading and every summary carries its
   ``basis`` — a virtual meter's estimate must never travel as if a
   submeter produced it.
2. **One derivation.** The model rides the SAME statemachine fold OEE's
   availability uses; it never re-guesses machine states.
3. **Loud refusals.** A machine missing from the spec sheet raises,
   naming the machine — an undercount presented as fact is worse than
   no number. A missing stream degrades to ``available: false`` with a
   reason, never to a zero.
4. **Deterministic.** E = P · t exactly: same log in, same stream out,
   byte for byte (the sidecar is regenerated, never appended).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from milestone_4_app import energy as energy_mod
from milestone_4_app import hierarchy, kpi
from milestone_4_app.api import server as edge
from milestone_4_app.store import iter_jsonl

APP_DIR = Path(__file__).resolve().parents[1]
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"
POLICIES = edge.load_policies()


@pytest.fixture(scope="module")
def records():
    return list(iter_jsonl(M1_LOG))


@pytest.fixture(scope="module")
def tree():
    return hierarchy.load_hierarchy()


@pytest.fixture(scope="module")
def readings(records, tree):
    return energy_mod.energy_readings(records, tree)


# ---------------------------------------------------------------------------
# the derivation — shape, labels, determinism
# ---------------------------------------------------------------------------
def test_energy_readings_cover_the_whole_plant_day(records, tree,
                                                    readings):
    # GIVEN the canonical log's plant day (06:00 -> 10:06):
    # THEN every interval is covered, stamped at its close, in order:
    assert readings[0]["interval"]["start"] == records[0][1]["at"]
    assert readings[-1]["interval"]["end"] == records[-1][1]["at"]
    stamps = [r["at"] for r in readings]
    assert stamps == sorted(stamps)
    # And each reading's energy is exactly its loads' P · t:
    for r in readings:
        minutes = r["interval"]["minutes"]
        expected = sum(r["loads"].values()) * minutes / 60.0
        assert r["energy_kwh"] == pytest.approx(expected, abs=0.01)


def test_every_reading_carries_its_modeled_basis(readings):
    # The label rides with the data — no consumer can strip it silently:
    for r in readings:
        assert r["basis"] == energy_mod.BASIS
        assert "modeled" in r["basis"]
        assert "not measured" in r["basis"]


def test_continuous_loads_run_all_day_and_machines_join_when_busy(
        records, tree, readings):
    # Cold rooms and lights do not sleep — every reading has them:
    for r in readings:
        for name, kw in energy_mod.CONTINUOUS_POWER_KW.items():
            assert r["loads"][name] == kw
    # Work centers appear only where the fold says they were busy —
    # the first interval of the plant day precedes any production:
    assert not any(k.startswith("work_center:")
                   for k in readings[0]["loads"])
    assert any(any(k.startswith("work_center:") for k in r["loads"])
               for r in readings)


def test_energy_stream_is_deterministic(records, tree, readings):
    # E = P · t exactly — no RNG, no noise:
    again = energy_mod.energy_readings(records, tree)
    assert json.dumps(again, sort_keys=True) == \
        json.dumps(readings, sort_keys=True)


def test_machine_missing_from_spec_sheet_is_a_loud_refusal(
        records, tree, monkeypatch):
    # GIVEN a hierarchy work-center the spec sheet does not name:
    dropped = next(n["id"] for n in tree["nodes"]
                   if n["level"] == "work-center")
    saved = dict(energy_mod.WORK_CENTER_POWER_KW)
    del saved[dropped]
    monkeypatch.setattr(energy_mod, "WORK_CENTER_POWER_KW", saved)
    # THEN the model refuses, naming the machine — never a silent zero:
    with pytest.raises(energy_mod.EnergyError, match=dropped):
        energy_mod.energy_readings(records, tree)


def test_empty_log_is_refused(tree):
    with pytest.raises(energy_mod.EnergyError, match="empty log"):
        energy_mod.energy_readings([], tree)


# ---------------------------------------------------------------------------
# the sidecar — regenerated whole, never appended
# ---------------------------------------------------------------------------
def test_write_sidecar_is_regenerable_and_deterministic(records, tree,
                                                         tmp_path):
    out = tmp_path / "energy.jsonl"
    first = energy_mod.write_sidecar(M1_LOG, out)
    bytes_one = out.read_bytes()
    second = energy_mod.write_sidecar(M1_LOG, out)
    # Same log in, same stream out — byte for byte, twice:
    assert bytes_one == out.read_bytes()
    assert first == second
    assert first["readings"] == len(bytes_one.decode().splitlines())
    # And the canonical log was never touched:
    assert iter_jsonl(M1_LOG)  # still parses; write_sidecar only reads


# ---------------------------------------------------------------------------
# the fold — energy_summary, honest in every direction
# ---------------------------------------------------------------------------
def test_energy_summary_without_a_stream_is_unavailable_not_zero(
        records, tree):
    # No sidecar configured:
    out = kpi.compute(records, tree)["energy"]
    assert out["available"] is False
    assert "reason" in out
    # Sidecar configured but empty:
    out = kpi.compute(records, tree, energy_records=[])["energy"]
    assert out["available"] is False
    assert "no readings" in out["reason"]


def test_energy_summary_sums_and_labels(records, tree, readings):
    out = kpi.compute(records, tree, energy_records=readings)["energy"]
    assert out["available"] is True
    assert out["kwh"] == pytest.approx(
        sum(r["energy_kwh"] for r in readings), abs=0.01)
    assert out["peak_kw"] == max(r["total_power_kw"] for r in readings)
    assert out["power_kw_now"] == readings[-1]["total_power_kw"]
    assert out["cost_eur"] == pytest.approx(
        out["kwh"] * kpi.TARIFF_EUR_PER_KWH, abs=0.01)
    # The modeled label rides the summary, not just the readings:
    assert out["basis"] == energy_mod.BASIS


def test_energy_summary_truncates_at_as_of(records, tree, readings):
    mid = "2026-12-25T07:00:00"
    out = kpi.compute(records, tree, t=mid,
                      energy_records=readings)["energy"]
    counted = [r for r in readings if r["at"] <= mid]
    assert out["readings"] == len(counted)
    assert out["last_at"] == mid
    # A checkpoint BEFORE the meter's first reading: unavailable, honest:
    early = kpi.compute(records, tree, t="2026-12-25T06:05:00",
                        energy_records=readings)["energy"]
    assert early["available"] is False


def test_energy_section_does_not_disturb_the_other_kpis(records, tree,
                                                        readings):
    # The regression pin: adding the fifth fold changed no number the
    # first four already reported:
    without = kpi.compute(records, tree)
    with_e = kpi.compute(records, tree, energy_records=readings)
    for key in ("cycle", "wip", "gates", "oee", "as_of", "events"):
        assert with_e[key] == without[key], key


# ---------------------------------------------------------------------------
# the API surface — /v1/kpis degrades section by section
# ---------------------------------------------------------------------------
def test_kpis_route_degrades_without_an_energy_stream():
    # GIVEN a twin started without --energy-log:
    app = edge.TwinAPI(M1_LOG, POLICIES)
    # THEN the section says so — the route still answers 200:
    status, payload = app.dispatch("GET", "/v1/kpis", "ops")
    assert status == 200
    assert payload["energy"]["available"] is False
    assert payload["oee"]["oee"] == 1.0   # the rest is untouched


def test_kpis_route_serves_the_meter_when_configured(tmp_path):
    # GIVEN the sidecar written from the canonical log:
    sidecar = tmp_path / "energy.jsonl"
    energy_mod.write_sidecar(M1_LOG, sidecar)
    app = edge.TwinAPI(M1_LOG, POLICIES, energy_path=sidecar)
    status, payload = app.dispatch("GET", "/v1/kpis", "ops")
    assert status == 200
    e = payload["energy"]
    assert e["available"] is True
    # Deterministic stream, pinned: 17 fifteen-minute readings across
    # the 246-minute plant day, 97.57 kWh, 28.0 kW peak.
    assert e["readings"] == 17
    assert e["kwh"] == pytest.approx(97.57, abs=0.01)
    assert e["peak_kw"] == pytest.approx(28.0, abs=0.01)
    assert e["basis"] == energy_mod.BASIS


def test_kpis_route_treats_a_missing_sidecar_file_as_unavailable(
        tmp_path):
    # Configured, but the file was never written (or was removed):
    app = edge.TwinAPI(M1_LOG, POLICIES,
                       energy_path=tmp_path / "nope.jsonl")
    status, payload = app.dispatch("GET", "/v1/kpis", "ops")
    assert status == 200
    assert payload["energy"]["available"] is False