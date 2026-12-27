"""Chaos scenarios (R3 / ROADMAP 5.4): four named injections, each with
its expected twin behavior documented AND asserted.

The contract per scenario (the gate's words): **named gap, no silent
data loss, clean recovery.** Every scenario asserts all three, plus the
verdicts that make the scenario honest:

- ``network_partition`` — the transport drops mid-stream (the paho
  callback seam MqttSource uses). Expected: the connection side declares
  ``broker_disconnect``, the blind window is recorded as a
  ``transport_blind`` gap naming its real bounds (never an invented
  count), rebirth on the first message after heal, and the health doc
  recovers to ``online`` with the gap closed.
- ``broker_restart`` — the broker dies and comes back; the writer
  process restarts onto the same log (the REAL resume path:
  ``_resume_from_log`` + ``_resume_scan``). Expected: seq and event ids
  continue from the log (no renumbering, collision-free), gap accounting
  is not duplicated across the restart, and the window is rebuilt from
  the log.
- ``torn_tail`` — a partial record appended mid-flush (m3's torn fixture
  shape). Expected: the reader sees the tear and never parses the
  fragment; the writer's restart truncates the UNCOMMITTED tail (WAL
  recovery — the chaos suite caught the old behavior fusing the fragment
  and the next record into one corrupt line the reader drops: silent
  data loss on the recovery path); committed bytes are never touched.
- ``clock_skew`` — one feed's source clock lags 100s (m3's ts_desync
  shape: backdated stamps, real seqs, arrival order intact). Expected:
  the skew is NAMED (``clock_skew_records`` on the doc — the reader
  hardening this suite forced), last-seen never regresses, the source is
  not falsely declared dead, and no alert pages a human for a live
  source.

Determinism: all randomness flows through the seeded rng and the sim
clock; the same seed produces byte-identical logs (tests assert it).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Callable

from .. import health, lifecycle, observability


@dataclass(frozen=True)
class Scenario:
    name: str
    expected: str   # the named expected twin behavior — asserted, not vibes
    run: Callable   # inject -> observe -> assert, against the Harness


# ---------------------------------------------------------------------------
def _wire_seqs(events: list[dict], sid: str) -> list[int]:
    return [r["payload"]["seq"] for r in events
            if (r.get("payload") or {}).get("source_entity_id") == sid
            and isinstance(r["payload"].get("seq"), int)]


def _network_partition(h) -> None:
    sid = h.pipeline.source_entity_id
    wires = h.feed(3)                       # birth + 2 more
    prefix = h.log_bytes()

    h.partition("chaos: network partition — transport dropped")
    mid_doc, _, _ = h.doc(t=h.clock.epoch() + 1.0)
    h.mark("observe", "mid-outage health doc",
           f"state={mid_doc['sources'][sid]['state']}")
    h.clock.advance(30)                     # the blind window
    h.heal()
    after = h.feed(1)                       # rebirth: gap + source_online

    events, _, _ = h.records()
    offline = [r for r in events if r["type"] == "source_offline"]
    gaps = [r for r in events if r["type"] == "source_gap"]
    rebirths = [r for r in events if r["type"] == "source_online"
                and r["payload"].get("reason") == lifecycle.REASON_REBIRTH]
    final_doc, _, _ = h.doc()
    src = final_doc["sources"][sid]

    h.check("declared_death_with_reason",
            len(offline) == 1
            and offline[0]["payload"].get("reason")
            == lifecycle.REASON_BROKER_DISCONNECT,
            "transport loss is declared by the connection side, with the reason")
    h.check("named_gap_with_real_bounds",
            len(gaps) == 1
            and gaps[0]["payload"].get("reason") == lifecycle.GAP_TRANSPORT_BLIND
            and gaps[0]["payload"].get("gap_start") == wires[-1]["at"]
            and gaps[0]["payload"].get("gap_end") == after[0]["at"]
            and "unmeasurable" in str(gaps[0]["payload"].get("missed", "")),
            "the blind window names its real bounds; the missed count is "
            "never invented")
    h.check("rebirth_recorded", len(rebirths) == 1,
            "the first message after heal announces the rebirth")
    h.check("no_silent_data_loss",
            h.log_bytes().startswith(prefix)
            and _wire_seqs(events, sid) == [1, 2, 3, 4],
            "append-only: pre-partition bytes untouched, every wire present, "
            "seq contiguous")
    h.check("mid_outage_broker_down",
            mid_doc["sources"][sid]["state"] == "broker_down",
            "during the outage the doc says broker_down, not a guess")
    h.check("clean_recovery",
            src["state"] == "online" and src["open_gaps"] == 0,
            "after heal: online, gap closed by the rebirth")
    h.check("no_false_pagination",
            observability.evaluate_alerts(final_doc) == [],
            "a recovered source pages nobody")


def _broker_restart(h) -> None:
    sid = h.pipeline.source_entity_id
    wires = h.feed(3)
    prefix = h.log_bytes()
    last_seq = wires[-1]["payload"]["seq"]

    h.partition("chaos: broker killed")
    h.clock.advance(20)                     # outage window
    h.mark("inject", "broker restart",
           "new pipeline + monitor over the same log (the resume path)")
    h.restart()                             # the REAL resume code runs
    after = h.feed(1)

    events, _, _ = h.records()
    gaps = [r for r in events if r["type"] == "source_gap"]
    holes = [g for g in gaps
             if g["payload"].get("reason") == lifecycle.GAP_SEQ_HOLE]
    ids = [r["event_id"] for r in events]
    final_doc, _, _ = h.doc()
    src = final_doc["sources"][sid]

    h.check("resume_accounting_not_duplicated", len(gaps) == 1,
            f"{len(gaps)} gap records total — the restart re-reads the log, "
            "it does not re-write history")
    h.check("gap_window_rebuilt_from_log",
            gaps and gaps[0]["payload"].get("reason")
            == lifecycle.GAP_TRANSPORT_BLIND
            and gaps[0]["payload"].get("gap_start") == wires[-1]["at"],
            "the blind-window start survives the restart (rebuilt from the "
            "log, not lost with the process)")
    h.check("seq_continues_from_log",
            after[0]["payload"]["seq"] == last_seq + 1
            and _wire_seqs(events, sid) == sorted(set(_wire_seqs(events, sid)))
            and len(_wire_seqs(events, sid)) == 4,
            "seq continues from the log — a restart never renumbers")
    h.check("event_ids_collision_free", len(set(ids)) == len(ids),
            "ING- ids continue from the log's counter — no collision")
    h.check("no_phantom_seq_holes", not holes,
            "the resume scan names nothing that did not happen")
    h.check("no_silent_data_loss", h.log_bytes().startswith(prefix),
            "append-only: pre-restart bytes untouched")
    h.check("clean_recovery",
            src["state"] == "online" and src["open_gaps"] == 0,
            "after the broker comes back: online, window closed")


def _torn_tail(h) -> None:
    sid = h.pipeline.source_entity_id
    wires = h.feed(2)
    committed = h.log_bytes()
    fragment = '{"event_id": "ING-000099", "type": "heart'  # mid-flush death

    h.mark("inject", "torn tail",
           "partial record appended, no trailing newline — writer died mid-flush")
    h.append_raw(fragment)

    events, torn, corrupt = h.records()
    h.check("reader_sees_tear", torn is True and not corrupt,
            "the reader names the tear; the fragment is never parsed as an event")
    mid_doc, _, _ = h.doc()
    h.check("doc_flags_torn",
            mid_doc["torn_tail"] is True
            and all(s["state"] == health._STATE_TORN
                    for s in mid_doc["sources"].values()),
            "no death stands over a torn tail — state is honestly unknowable")
    h.check("no_silent_data_loss", h.log_bytes().startswith(committed),
            "the tear sits AFTER the committed bytes; nothing before it moved")

    h.mark("recover", "writer restart",
           "resume truncates the uncommitted tail (WAL recovery)")
    h.restart()
    after = h.feed(1)

    text = h.log_path.read_text(encoding="utf-8")
    ids = [r["event_id"] for r in events]
    h.check("uncommitted_tail_truncated",
            "ING-000099" not in text and text.endswith("\n"),
            "the fragment was never committed — truncating it is WAL "
            "recovery, not rewriting data")
    h.check("no_fused_line",
            all(_parses(line) for line in text.splitlines())
            and len(text.splitlines()) == 4,
            "the old behavior fused fragment + next record into one corrupt "
            "line the reader drops — silent loss; now every line stands "
            "alone (birth + 2 wires before the tear, 1 wire after)")
    h.check("committed_prefix_intact", h.log_bytes().startswith(committed),
            "truncation removed only the uncommitted tail")
    h.check("seq_and_ids_continue",
            after[0]["payload"]["seq"] == 3
            and len(set(ids + [after[0]["event_id"]]))
            == len(ids) + 1,
            "seq and event ids continue from the log after recovery")
    final_doc, _, _ = h.doc()
    h.check("clean_recovery", final_doc["sources"][sid]["state"] == "online",
            "after the writer comes back: the source is online again")


def _clock_skew(h) -> None:
    sid = h.pipeline.source_entity_id
    h.feed(2)                               # stamps at T0, T0+1
    h.mark("inject", "clock skew",
           "one feed's source clock lags 100s — backdated stamps, real seqs")
    skewed = h.feed(1, skew_s=-100.0)       # stamped 100s in the past
    fresh = h.feed(1)                       # the true clock resumes

    events, _, _ = h.records()
    doc, _, _ = h.doc()
    src = doc["sources"][sid]
    wire_ats = [r["at"] for r in events
                if isinstance((r.get("payload") or {}).get("seq"), int)]

    h.check("skew_named_not_absorbed", src["clock_skew_records"] >= 1,
            f"clock_skew_records={src['clock_skew_records']} — the doc names "
            "the skew so silent_for can be adjudicated against a known-bad stamp")
    h.check("last_seen_never_regresses",
            src["last_seen_at"] == fresh[0]["at"],
            "arrival order wins: the fresh record holds last-seen")
    h.check("no_false_death",
            src["state"] == "online" and src["silent_for_s"] is not None
            and src["silent_for_s"] < 45.0,
            "a backdated stamp does not fabricate a dead source")
    h.check("timeline_intact",
            wire_ats[2] < wire_ats[1]        # the skew is VISIBLE in arrival order
            and _wire_seqs(events, sid) == [1, 2, 3, 4],
            "the skewed record keeps its arrival position; the log's line "
            "order stays the timeline")
    h.check("no_false_pagination",
            observability.evaluate_alerts(doc) == [],
            "a live source with a lagging clock pages nobody")


def _parses(line: str) -> bool:
    try:
        json.loads(line)
        return True
    except json.JSONDecodeError:
        return False


SCENARIOS = [
    Scenario(name="network_partition",
             expected="named blind-window gap, declared broker_disconnect, "
                      "rebirth on heal, clean recovery to online",
             run=_network_partition),
    Scenario(name="broker_restart",
             expected="seq/ids continue from the log, gap accounting not "
                      "duplicated, window rebuilt, clean recovery",
             run=_broker_restart),
    Scenario(name="torn_tail",
             expected="reader sees the tear, writer truncates the uncommitted "
                      "tail, no fused lines, committed bytes intact, clean "
                      "recovery",
             run=_torn_tail),
    Scenario(name="clock_skew",
             expected="skew named on the doc, last-seen never regresses, no "
                      "false death, no false pagination, timeline intact",
             run=_clock_skew),
]

SCENARIOS_BY_NAME = {s.name: s for s in SCENARIOS}