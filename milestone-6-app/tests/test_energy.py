"""Energy — m6's mirror of the m4 virtual meter (O1 scope change).

The m6 twin carries a standalone copy of the energy module (as it does
for kpi, statemachine, hierarchy). These tests pin the mirror's
contract: the fold works, the modeled basis label is intact, the KPI
route degrades section by section, and the existing KPIs are untouched.
The derivation's full behavior is pinned in m4's test_energy.py —
one derivation, tested once at the source, mirrored here for the edge.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from milestone_6_app import energy as energy_mod
from milestone_6_app import hierarchy, kpi
from milestone_6_app.api import server as twin_server
from milestone_6_app.store import iter_jsonl

APP_DIR = Path(__file__).resolve().parents[1]
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"


@pytest.fixture(scope="module")
def tree():
    return hierarchy.load_hierarchy()


def test_energy_readings_work_and_carry_the_modeled_basis(tree):
    records = list(iter_jsonl(M1_LOG))
    readings = energy_mod.energy_readings(records, tree)
    assert readings, "the canonical log's plant day must meter"
    for r in readings:
        assert r["basis"] == energy_mod.BASIS
        assert "modeled" in r["basis"]


def test_energy_summary_degrades_honestly():
    # No stream configured -> unavailable with a reason, never a zero:
    out = kpi.energy_summary(None)
    assert out["available"] is False
    assert "m6-energy" in out["reason"]
    # Configured but empty:
    out = kpi.energy_summary([])
    assert out["available"] is False


def test_twin_kpis_route_carries_the_energy_section(tmp_path, tree):
    records = list(iter_jsonl(M1_LOG))

    # GIVEN no sidecar configured (the deploy default):
    bare = twin_server.TwinAPI(M1_LOG)
    status, payload = bare.dispatch("GET", "/v1/kpis")
    assert status == 200
    assert payload["energy"]["available"] is False

    # GIVEN the sidecar written from the same log:
    sidecar = tmp_path / "energy.jsonl"
    energy_mod.write_sidecar(M1_LOG, sidecar)
    stream = [json.loads(line) for line in
              sidecar.read_text().splitlines()]
    metered = twin_server.TwinAPI(M1_LOG, energy_path=sidecar)
    status, payload = metered.dispatch("GET", "/v1/kpis")
    assert status == 200
    e = payload["energy"]
    assert e["available"] is True
    assert e["readings"] == len(stream)
    assert e["kwh"] == pytest.approx(
        sum(r["energy_kwh"] for r in stream), abs=0.01)
    assert e["basis"] == energy_mod.BASIS

    # And the regression pin: the other folds report the same numbers
    # with and without the energy section:
    without = kpi.compute(records, tree)
    with_e = kpi.compute(records, tree, energy_records=stream)
    for key in ("cycle", "wip", "gates", "oee"):
        assert with_e[key] == without[key], key