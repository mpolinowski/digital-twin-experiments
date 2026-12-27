"""Connection lifecycle — birth, death, gaps (MISSION L3, ROADMAP 2.3).

The adapter hears two things: the **transport** (paho connect/disconnect
callbacks) and the **wire** (every message). This module turns those facts
into canonical lifecycle records — ``source_online`` / ``source_offline`` /
``source_gap`` — written to the SAME ingestion log through the pipeline's
append path (``emit_lifecycle``: shared ``ING-`` ids, no ``seq`` — those
stay a wire-message discipline).

The registry needs no new classes: the trichotomy rides on ``reason``.

- ``source_offline`` reason ``broker_disconnect`` — the transport dropped;
  every observed source is declared unobservable until it speaks again.
- ``source_offline`` reason ``silent_camera`` — the transport is up but the
  source has been silent past the threshold. Only the connection side can
  tell these apart from the log: silence alone never proves the broker is
  healthy, so the declaration must carry the reason.
- ``source_gap`` reason ``transport_blind`` — the window between the last
  observation before a transport loss and the first message after the
  rebirth. The wire carries **no sequence numbers**, so missed messages
  are unmeasurable; the window itself is the evidence. Never invent a
  count.
- ``source_gap`` reason ``camera_silent`` — the same window after a
  ``silent_camera`` declaration: the transport was healthy, the camera
  went quiet and spoke again. Still unmeasurable, still recorded.
- ``source_gap`` reason ``seq_hole`` — the log's seq stream has a
  discontinuity (out-of-band append, log surgery, a writer that died
  mid-stream). Name the missing range. Defense in depth: a single writer
  should never skip, but the check is cheap and the seq discipline is only
  real if something enforces it.

Fail-closed (ingestion-standards.md): on reconnect the monitor emits the
gap record + rebirth, never backfills. A restart re-scans the log and
names any seq holes it finds — gaps already recorded are not re-written
(deduped by range), so restarting never duplicates the accounting.

Known limit, documented: an adapter that dies *silently* (SIGKILL) leaves
no disconnect record, and from the log alone that looks exactly like a
silent camera. That is why the broker-kill exit test runs a real broker
against the real adapter process — the paho layer hears the drop and
writes the reason — and why ``health.py`` reports ``silent_for`` as a
number, not just a verdict.
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Callable

from .store import iter_jsonl

# Reason vocabulary — stable strings the read side (health.py) keys on.
REASON_BIRTH = "birth"
REASON_REBIRTH = "rebirth"
REASON_BROKER_DISCONNECT = "broker_disconnect"
REASON_SILENT_CAMERA = "silent_camera"

GAP_TRANSPORT_BLIND = "transport_blind"
GAP_CAMERA_SILENT = "camera_silent"
GAP_SEQ_HOLE = "seq_hole"

_MISSED_NOTE = ("unmeasurable: the wire carries no sequence, the blind "
                "window itself is the evidence")


def _ranges(missing: list[int]) -> list[tuple[int, int]]:
    """Contiguous runs of missing seq numbers as (from, to) pairs."""
    out: list[tuple[int, int]] = []
    for n in missing:
        if out and n == out[-1][1] + 1:
            out[-1] = (out[-1][0], n)
        else:
            out.append((n, n))
    return out


class LifecycleMonitor:
    """The connection-side writer. Stateful by nature (it knows the
    transport), but it writes every fact down — the log stays the truth,
    and ``health.py`` can re-derive any verdict from records alone."""

    def __init__(self, pipeline, clock: Callable[[], float] = time.time,
                 ) -> None:
        self._pipeline = pipeline
        self._clock = clock
        self.source_entity_id = pipeline.source_entity_id
        self._last_seen_t: dict[str, float] = {}   # float clock, wire events
        self._last_seen_at: dict[str, str] = {}    # record 'at' stamp
        self._last_seq: dict[str, int] = {}
        self._declared_offline: dict[str, bool] = {}
        self._offline_reason: dict[str, str | None] = {}
        self._loss_last_seen: dict[str, str | None] = {}
        self._transport_up = False
        self._seen_before = False
        self._resume_scan()

    # -- restart: re-scan, name holes, rebuild state -------------------------
    def _resume_scan(self) -> None:
        """A restart re-reads the log and names what it finds — gaps
        included. Already-recorded holes are not re-written (deduped by
        range): restarting never duplicates the accounting."""
        seqs: set[int] = set()
        recorded_holes: set[tuple[int, int]] = set()
        path = self._pipeline.log_path
        if path.exists():
            for _, record in iter_jsonl(path):
                payload = record.get("payload") or {}
                if payload.get("source_entity_id") != self.source_entity_id:
                    continue
                etype = record.get("type")
                at = record.get("at")
                seq = payload.get("seq")
                is_wire = isinstance(seq, int) and not isinstance(seq, bool)
                # Only wire records count as observations of the source;
                # lifecycle records (birth/death/gap) carry no seq and
                # must not shift the last-seen or the blind-window start.
                if is_wire and at and at > self._last_seen_at.get(
                        self.source_entity_id, ""):
                    self._last_seen_at[self.source_entity_id] = at
                if is_wire:
                    seqs.add(seq)
                if etype == "source_offline":
                    self._declared_offline[self.source_entity_id] = True
                    self._offline_reason[self.source_entity_id] = (
                        payload.get("reason"))
                elif etype == "source_online":
                    self._declared_offline[self.source_entity_id] = False
                    self._offline_reason[self.source_entity_id] = None
                elif etype == "source_gap":
                    lo, hi = payload.get("missing_from"), payload.get("missing_to")
                    if isinstance(lo, int) and isinstance(hi, int):
                        recorded_holes.add((lo, hi))
        self._seen_before = bool(seqs) or self._declared_offline.get(
            self.source_entity_id, False)
        # A restart rebuilds the blind-window start from the log: the
        # declared death's window began at the last wire observation
        # before it — the same definition transport_lost and check_silence
        # use. Without this, a post-restart rebirth would record a gap
        # with gap_start null: a window the log CAN name, left unnamed.
        if self._declared_offline.get(self.source_entity_id):
            self._loss_last_seen[self.source_entity_id] = \
                self._last_seen_at.get(self.source_entity_id)
        if seqs:
            self._last_seq[self.source_entity_id] = max(seqs)
            missing = [n for n in range(min(seqs), max(seqs) + 1)
                       if n not in seqs]
            for lo, hi in _ranges(missing):
                # Overlap-based dedup: a hole already named (and possibly
                # partially backfilled since) must not be re-written.
                if not any(rlo <= hi and lo <= rhi
                           for rlo, rhi in recorded_holes):
                    self._emit_gap(reason=GAP_SEQ_HOLE,
                                   missing_from=lo, missing_to=hi)

    # -- transport side (paho callbacks, via MqttSource) ---------------------
    def transport_connected(self) -> None:
        """Connection is not observation: no records here. Birth waits for
        the first wire message (Sparkplug discipline — the device
        announces itself by speaking, not by the transport coming up)."""
        self._transport_up = True

    def transport_lost(self, detail: str = "") -> None:
        """The transport dropped: every observed, still-online source is
        declared unobservable, with the reason in the record."""
        self._transport_up = False
        sid = self.source_entity_id
        if self._declared_offline.get(sid) or not self._seen_before:
            return  # already declared, or never observed — nothing to retire
        self._loss_last_seen[sid] = self._last_seen_at.get(sid)
        payload = {"reason": REASON_BROKER_DISCONNECT}
        if detail:
            payload["detail"] = detail
        self._pipeline.emit_lifecycle("source_offline", payload)
        self._declared_offline[sid] = True
        self._offline_reason[sid] = REASON_BROKER_DISCONNECT

    def check_silence(self, threshold_s: float) -> None:
        """Declare a silent camera offline — only when the transport is up
        (during an outage, ``transport_lost`` already told the story) and
        the source is not already declared. The read side derives the same
        verdict from (events, t); this makes it explicit in the log while
        the writer is alive."""
        sid = self.source_entity_id
        if not self._transport_up or self._declared_offline.get(sid):
            return
        last = self._last_seen_epoch(sid)
        if last is not None and (self._clock() - last) > threshold_s:
            # The blind window for a silent camera starts at its last wire
            # observation — that is when it went quiet.
            self._loss_last_seen[sid] = self._last_seen_at.get(sid)
            self._pipeline.emit_lifecycle(
                "source_offline", {"reason": REASON_SILENT_CAMERA})
            self._declared_offline[sid] = True
            self._offline_reason[sid] = REASON_SILENT_CAMERA

    def _last_seen_epoch(self, sid: str) -> float | None:
        """Float clock when available; after a restart, the record's own
        timestamp is the fallback (the log is the truth)."""
        if sid in self._last_seen_t:
            return self._last_seen_t[sid]
        at = self._last_seen_at.get(sid)
        if at is None:
            return None
        return datetime.fromisoformat(at).timestamp()

    # -- wire side ------------------------------------------------------------
    def ingest(self, topic: str, payload_str: str):
        """Feed one wire message through the pipeline, then account: seq
        continuity, rebirth, last-seen. Returns the canonical record."""
        record = self._pipeline.ingest(topic, payload_str)
        if record is None:
            return None
        sid = self.source_entity_id
        seq = record["payload"]["seq"]
        now = self._clock()

        # 1. seq continuity — defense in depth (a single writer should
        # never skip; if the log says otherwise, name the hole). The log
        # is the truth: an out-of-band append may have filled part of the
        # gap we did not see, so rescan before naming the range.
        last = self._last_seq.get(sid)
        if last is not None and seq != last + 1:
            self._name_seq_hole(last, seq)

        # 2. rebirth: first wire message after a declared death closes the
        # blind window — gap record first (the accounting), then the
        # rebirth. Never backfill, never invent the missed count. The gap
        # reason reflects the declared cause: transport loss vs silence.
        if self._declared_offline.get(sid):
            gap_reason = (GAP_TRANSPORT_BLIND
                          if self._offline_reason.get(sid)
                          == REASON_BROKER_DISCONNECT
                          else GAP_CAMERA_SILENT)
            self._emit_gap(reason=gap_reason,
                           gap_start=self._loss_last_seen.get(sid),
                           gap_end=record["at"],
                           missed=_MISSED_NOTE)
            self._pipeline.emit_lifecycle(
                "source_online", {"reason": REASON_REBIRTH})
            self._declared_offline[sid] = False
            self._offline_reason[sid] = None
        elif not self._seen_before:
            self._pipeline.emit_lifecycle(
                "source_online", {"reason": REASON_BIRTH})
            self._seen_before = True

        self._last_seq[sid] = seq
        self._last_seen_t[sid] = now
        self._last_seen_at[sid] = record["at"]
        return record

    # -- emit helpers ----------------------------------------------------------
    def _emit_gap(self, **fields) -> dict:
        return self._pipeline.emit_lifecycle("source_gap", fields)

    def _log_wire_seqs(self) -> set[int]:
        """Every wire seq this source has in the log, right now. The log is
        the truth: an out-of-band writer may have appended seqs we never saw
        in-process, so a discontinuity is named against the log, not against
        our stale in-memory counter."""
        seqs: set[int] = set()
        path = self._pipeline.log_path
        if path.exists():
            for _, record in iter_jsonl(path):
                payload = record.get("payload") or {}
                if payload.get("source_entity_id") != self.source_entity_id:
                    continue
                seq = payload.get("seq")
                if isinstance(seq, int) and not isinstance(seq, bool):
                    seqs.add(seq)
        return seqs

    def _name_seq_hole(self, last: int, seq: int) -> None:
        """Name the missing range between the last seq we saw and the one
        that just arrived, minus anything the log shows was appended
        out-of-band. ``last < seq`` is the normal skip-forward case."""
        if seq <= last + 1:
            return  # not actually a hole (out-of-order/backfill guard)
        present = self._log_wire_seqs()
        missing = [n for n in range(last + 1, seq) if n not in present]
        for lo, hi in _ranges(missing):
            self._emit_gap(reason=GAP_SEQ_HOLE,
                           missing_from=lo, missing_to=hi)


__all__ = [
    "LifecycleMonitor", "REASON_BIRTH", "REASON_REBIRTH",
    "REASON_BROKER_DISCONNECT", "REASON_SILENT_CAMERA",
    "GAP_TRANSPORT_BLIND", "GAP_CAMERA_SILENT", "GAP_SEQ_HOLE",
]