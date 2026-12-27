"""Derived health — the read side of the trichotomy (MISSION L3, ROADMAP 2.3).

    m3-health --run-dir run                # health doc now, JSON on stdout
    m3-health --run-dir run --t 1766750000 --silence 90

``health_doc(events, t, silence_threshold_s, torn_tail)`` is a **pure
function**: same inputs, same doc, no accumulated state, no wall clock
inside — the same scrub-safe discipline as m2's panels. ``t`` is passed
in explicitly so a viewer can scrub time and re-derive any moment.

The three states are mutually exclusive per source and each is provable
from the log alone:

- ``online``         — observed within the silence threshold, no death
                       declared.
- ``camera_offline`` — either declared (``source_offline`` reason
                       ``silent_camera``) or derived at read time: the
                       transport story is intact but the source has been
                       silent past the threshold. The doc carries the
                       number (``silent_for_s``), not just the verdict.
- ``broker_down``    — declared by the connection side (``source_offline``
                       reason ``broker_disconnect``) and not yet reborn.
                       Only paho's TCP-level callback can produce this
                       record; silence alone never proves the broker is
                       healthy, which is exactly why the declaration
                       carries the reason.
- ``torn``           — the log's tail is torn AND no complete death
                       declaration stands: the decisive record may be in
                       the torn region, so the source's state is honestly
                       unknowable. A complete trailing ``source_offline``
                       still stands (the tear is after it), but the doc
                       flags ``log_torn`` so the reader knows the picture
                       may be incomplete.

Reader discipline: ``read_ingest_log`` reports dirt **as data** — a torn
last line sets ``torn_tail``, a mid-file corrupt line lands in
``corrupt_lines`` and the doc keeps going. That deliberately deviates
from ``store.iter_jsonl``, which *raises* on mid-file corruption: the
write side must not proceed over corruption, but an observer must not
die on it either — a health doc that says "lines 7 and 12 are corrupt"
beats a traceback.

Clock skew (R3 chaos, named not absorbed): the log's LINE ORDER is
arrival order; a wire record stamped earlier than the record before it
means the source's clock lagged. The doc counts those per source
(``clock_skew_records``) so ``silent_for_s`` can be adjudicated against
a known-bad stamp instead of taken on faith.

Exit codes (for scripts): 0 = every source online, 1 = at least one
source not online (offline / down / torn / unknown) or the log is torn
or corrupt.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_SILENCE_THRESHOLD_S = 45.0  # generous: the real camera is idle-silent
LOG_NAME = "ingest.jsonl"

_STATE_ONLINE = "online"
_STATE_CAMERA_OFFLINE = "camera_offline"
_STATE_BROKER_DOWN = "broker_down"
_STATE_TORN = "torn"
_STATE_UNKNOWN = "unknown"

_REASON_SILENT_CAMERA = "silent_camera"
_REASON_BROKER_DISCONNECT = "broker_disconnect"
_REASON_SILENCE_DERIVED = "silence_threshold"


def _epoch(at: str | None) -> float | None:
    """Record 'at' (tz-aware ISO) → epoch seconds. Naive stamps are read
    as UTC — the pipeline always writes tz-aware, this is just a guard."""
    if not at:
        return None
    dt = datetime.fromisoformat(at)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def read_ingest_log(path: str | Path) -> tuple[list[dict], bool, list[int]]:
    """Parse the ingestion log, reporting torn/corrupt lines as data.

    Returns ``(events, torn_tail, corrupt_lines)``. A torn LAST line was
    never committed (mid-write flush) → ``torn_tail=True``, the line is
    dropped. A corrupt line anywhere else is reported in ``corrupt_lines``
    and skipped — the doc says what is dirty instead of dying on it.
    """
    path = Path(path)
    events: list[dict] = []
    torn_tail = False
    corrupt_lines: list[int] = []
    if not path.exists():
        return events, torn_tail, corrupt_lines
    lines = path.read_text(encoding="utf-8").split("\n")
    if lines and lines[-1] == "":
        lines.pop()  # trailing newline — end of file, not a record
    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            if i == len(lines) - 1:
                torn_tail = True  # never committed — mid-write flush
            else:
                corrupt_lines.append(i + 1)
    return events, torn_tail, corrupt_lines


def health_doc(events: list[dict], t: float,
               silence_threshold_s: float = DEFAULT_SILENCE_THRESHOLD_S,
               torn_tail: bool = False) -> dict:
    """Derive the health doc. Pure: no clock, no state, no I/O."""
    # Group by source, preserving first-appearance order (deterministic).
    sources: dict[str, dict] = {}
    order: list[str] = []
    for record in events:
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        sid = payload.get("source_entity_id")
        if not isinstance(sid, str) or not sid:
            continue
        if sid not in sources:
            sources[sid] = {"wire": 0, "lifecycle": 0, "gaps": [],
                            "last_seen_at": None, "last_seen_epoch": None,
                            "last_seq": None, "declared_offline": False,
                            "offline_reason": None, "births": 0,
                            "prev_wire_at": None, "skew": 0}
            order.append(sid)
        s = sources[sid]
        etype = record.get("type")
        at = record.get("at")

        seq = payload.get("seq")
        if isinstance(seq, int) and not isinstance(seq, bool):
            s["wire"] += 1
            s["last_seq"] = seq
            epoch = _epoch(at)
            # Clock skew (R3 chaos, named not absorbed): the log's LINE
            # ORDER is arrival order; a wire record stamped earlier than
            # the one before it arrived means the source's clock lagged.
            # String compare is safe here — the pipeline always writes
            # aware ISO stamps in one dialect (same compare lifecycle.py
            # uses on resume). The count rides the doc so a human can
            # adjudicate silent_for against a known-bad stamp.
            if (at and s["prev_wire_at"] is not None
                    and at < s["prev_wire_at"]):
                s["skew"] += 1
            if at and (s["prev_wire_at"] is None or at >= s["prev_wire_at"]):
                s["prev_wire_at"] = at
            # The log is append-only: later lines are later observations.
            if s["last_seen_epoch"] is None or (epoch or 0) >= s["last_seen_epoch"]:
                s["last_seen_at"] = at
                s["last_seen_epoch"] = epoch
        elif etype in ("source_online", "source_offline", "source_gap"):
            s["lifecycle"] += 1
            if etype == "source_online":
                s["declared_offline"] = False
                s["offline_reason"] = None
                s["births"] += 1
            elif etype == "source_offline":
                s["declared_offline"] = True
                s["offline_reason"] = payload.get("reason")
            else:  # source_gap
                s["gaps"].append({"at": at, "reason": payload.get("reason"),
                                  **{k: v for k, v in payload.items()
                                     if k in ("missing_from", "missing_to",
                                              "gap_start", "gap_end")}})
        # else: a record type this reader does not model — ignored on
        # purpose; health never crashes on a record it does not understand.

    doc_sources: dict[str, dict] = {}
    summary: dict[str, int] = {}
    for sid in order:
        s = sources[sid]
        silent_for = (t - s["last_seen_epoch"]
                      if s["last_seen_epoch"] is not None else None)

        if s["declared_offline"]:
            if s["offline_reason"] == _REASON_BROKER_DISCONNECT:
                state = _STATE_BROKER_DOWN
            else:  # silent_camera (or an unknown declared reason)
                state = _STATE_CAMERA_OFFLINE
            reason = s["offline_reason"]
        elif torn_tail:
            # No complete death declaration stands and the log's tail is
            # torn: the decisive record may be in the torn region.
            state = _STATE_TORN
            reason = None
        elif s["last_seen_epoch"] is None:
            state = _STATE_UNKNOWN
            reason = None
        elif silent_for is not None and silent_for > silence_threshold_s:
            state = _STATE_CAMERA_OFFLINE
            reason = _REASON_SILENCE_DERIVED
        else:
            state = _STATE_ONLINE
            reason = None

        # A blind-window gap with no rebirth after it is still open.
        # Precompute this source's rebirth epochs once; a gap is closed
        # iff a source_online lands at or after it.
        rebirth_epochs = sorted(
            ep for ep in (
                _epoch(r.get("at"))
                for r in events
                if r.get("type") == "source_online"
                and isinstance(r.get("payload"), dict)
                and r["payload"].get("source_entity_id") == sid)
            if ep is not None)
        gaps = s["gaps"]
        open_gaps = 0
        for gap in gaps:
            if gap["reason"] not in ("transport_blind", "camera_silent"):
                continue  # seq_hole gaps are point facts, never "open"
            g_ep = _epoch(gap["at"])
            if g_ep is None or not any(ep >= g_ep for ep in rebirth_epochs):
                open_gaps += 1

        entry = {
            "state": state,
            "reason": reason,
            "last_seen_at": s["last_seen_at"],
            "silent_for_s": round(silent_for, 3) if silent_for is not None else None,
            "last_seq": s["last_seq"],
            "wire_events": s["wire"],
            "lifecycle_events": s["lifecycle"],
            "births": s["births"],
            "gaps": gaps,
            "open_gaps": open_gaps,
            "log_torn": torn_tail,
            "clock_skew_records": s["skew"],
        }
        doc_sources[sid] = entry
        summary[state] = summary.get(state, 0) + 1

    return {
        "t": t,
        "silence_threshold_s": silence_threshold_s,
        "torn_tail": torn_tail,
        "sources": doc_sources,
        "summary": dict(sorted(summary.items())),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m6-health",
        description="Derived health doc for the ingestion log (pure reader).")
    parser.add_argument("--run-dir", default="run",
                        help="run directory holding ingest.jsonl (default: run)")
    parser.add_argument("--t", default="now",
                        help="evaluation time: 'now' or epoch seconds "
                             "(default: now) — pass a fixed t for scrubbing")
    parser.add_argument("--silence", type=float,
                        default=DEFAULT_SILENCE_THRESHOLD_S,
                        help="silence threshold in seconds "
                             "(default: %(default)s)")
    args = parser.parse_args(argv)

    log_path = Path(args.run_dir) / LOG_NAME
    events, torn_tail, corrupt_lines = read_ingest_log(log_path)
    t = time.time() if args.t == "now" else float(args.t)
    doc = health_doc(events, t, args.silence, torn_tail)
    doc["log"] = str(log_path)
    doc["corrupt_lines"] = corrupt_lines
    json.dump(doc, sys.stdout, indent=2, sort_keys=False)
    print()

    healthy = (not torn_tail and not corrupt_lines
               and all(s["state"] == _STATE_ONLINE
                       for s in doc["sources"].values()))
    return 0 if healthy else 1


if __name__ == "__main__":
    sys.exit(main())