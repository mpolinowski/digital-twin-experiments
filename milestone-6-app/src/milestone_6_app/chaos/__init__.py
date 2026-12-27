"""Chaos suite (R3 / ROADMAP 5.4): inject → observe → assert.

Four named scenarios — network partition, broker restart, torn tail,
clock skew — each extending an existing artifact rather than inventing
one:

- partition / broker restart ride the REAL pipeline + lifecycle monitor
  at the seam paho itself uses (``transport_lost``/``transport_connected``
  are the callbacks MqttSource fires on TCP drop/reconnect — the monitor
  code under test is the production code; the injection plays the
  transport, nothing else). The broker-kill exit test's seed: m3 ran a
  real broker against a real adapter for exactly this; here the transport
  fact is injected deterministically and the accounting is asserted from
  the real log.
- torn tail extends m3's reader corpus (``read_ingest_log`` torn/corrupt
  discipline) — and forced a writer hardening of its own: the pipeline
  now truncates an uncommitted tail on resume (WAL recovery), because
  appending after a torn fragment fuses records into one corrupt line
  the reader drops — silent data loss on the recovery path.
- clock skew extends m3's ``ts_desync`` injection (a source's clock
  lags; the timeline must not corrupt) — and forced a reader hardening:
  the health doc now names per-source ``clock_skew_records`` instead of
  silently absorbing backdated stamps.

Determinism: every injection flows through a seeded ``random.Random``
and a simulated clock (collision-free ID derivation is the seed —
``ING-`` ids come from the pipeline's log-resumed counter, never from
the clock). Same seed → byte-identical logs. Wall-clock latency is the
one measured exception: n=10 samples, recorded, never extrapolated
(ingestion-standards.md: "measure your own latency").

Run it:  m6-chaos run [--run-dir run/chaos] [--seed 7] [--latency-n 10]
"""
from __future__ import annotations

from .runner import (Harness, ScenarioFailure, measure_latency,
                     run_all, run_scenario)
from .scenarios import SCENARIOS, Scenario

__all__ = [
    "SCENARIOS", "Scenario", "Harness", "ScenarioFailure",
    "measure_latency", "run_all", "run_scenario",
]