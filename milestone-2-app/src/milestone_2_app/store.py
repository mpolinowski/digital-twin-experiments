"""Single write path: canonical events.jsonl + SQL projection (plant.db).

Every business fact is an event; every event is projected into SQL. Every SQL
row carries the `event_id` that created it, so the two tiers cannot drift
apart silently. The projection is deterministic: replaying events.jsonl into a
fresh database reproduces the store of record — that is what makes the event
log the canonical source and the database a rebuildable projection.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class Store:
    """Append-only event log + deterministic SQL projection."""

    def __init__(self, db_path: str | Path, events_path: str | Path):
        self.db_path = Path(db_path)
        self.events_path = Path(events_path)
        self.events_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA_PATH.read_text())
        self._seq = self._resume_sequence()

    @property
    def findings_path(self) -> Path:
        """The findings sidecar, next to the canonical log.

        The agent's ONLY write path (report_finding) lands here — never in
        events.jsonl, never directly in plant.db. The findings table in the
        projection is the mirror of this file (Store.sync_findings).
        """
        return self.events_path.parent / "findings.jsonl"

    def sync_findings(self, sidecar_path: str | Path | None = None) -> int:
        """Mirror the findings sidecar into the findings table.

        The sidecar (findings.jsonl) is append-only and written by the
        watchdog and by report_finding — the agent's only write path. This
        sync is the store mirroring its own sidecar, exactly like events are
        mirrored into SQL; the agent never writes plant.db itself. Sidecar
        rows carry event_id NULL and cite their evidence events inside
        evidence_json. Returns the number of rows mirrored.
        """
        path = Path(sidecar_path) if sidecar_path else self.findings_path
        if not path.exists():
            return 0
        count = 0
        with path.open() as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                record = json.loads(line)
                # ON CONFLICT (not REPLACE): a finding resolved through the
                # log must survive a later re-sync — the event-backed state
                # wins over the append-only sidecar's "open".
                self.conn.execute(
                    "INSERT INTO findings (finding_id, source,"
                    " sentence, evidence_json, reported_at, status, event_id)"
                    " VALUES (?, ?, ?, ?, ?, ?, NULL)"
                    " ON CONFLICT(finding_id) DO UPDATE SET"
                    " sentence = excluded.sentence,"
                    " evidence_json = excluded.evidence_json,"
                    " reported_at = excluded.reported_at,"
                    " status = CASE WHEN findings.status = 'resolved'"
                    " THEN 'resolved' ELSE excluded.status END",
                    (record["finding_id"], record["source"],
                     record["sentence"],
                     json.dumps(record.get("evidence", {}), sort_keys=True),
                     record["reported_at"], record.get("status", "open")),
                )
                count += 1
        self.conn.commit()
        return count

    def _resume_sequence(self) -> int:
        # Keep event ids monotonic across appends and replays so the log and
        # the projection agree on "what happened next".
        if not self.events_path.exists():
            return 0
        seq = 0
        with self.events_path.open() as fh:
            for line in fh:
                line = line.strip()
                if line:
                    seq = max(seq, int(json.loads(line)["event_id"].split("-")[1]))
        return seq

    def emit(self, event_type: str, payload: dict, *, at: str | None = None) -> str:
        # Validate the projector BEFORE touching the log, so an unknown event
        # type can never pollute the canonical record.
        projector = PROJECTORS.get(event_type)
        if projector is None:
            raise ValueError(f"no projector for event type {event_type!r}")
        self._seq += 1
        event_id = f"EV-{self._seq:06d}"
        record = {
            "event_id": event_id,
            "type": event_type,
            "at": at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "payload": payload,
        }
        with self.events_path.open("a") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
        projector(self.conn, payload, event_id)
        self.conn.commit()
        return event_id

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()

    def replay(self, events_path: str | Path | None = None) -> None:
        """Apply every event in the log to this (fresh) database.

        Used by tests to prove the projection is deterministic, and as the
        recovery path if the store of record is ever lost — the log is the
        truth, the database is rebuildable.
        """
        path = Path(events_path) if events_path else self.events_path
        with path.open() as fh:
            for line in fh:
                line = line.strip()
                if line:
                    record = json.loads(line)
                    projector = PROJECTORS.get(record["type"])
                    if projector is None:
                        raise ValueError(f"no projector for event type {record['type']!r}")
                    projector(self.conn, record["payload"], record["event_id"])
        self.conn.commit()
        # M3: the findings sidecar is part of the store of record's shape —
        # mirror it last so a rebuilt database matches the live one row for
        # row, sidecar-mirrored findings and their resolutions included.
        self.sync_findings()

    def close(self) -> None:
        self.conn.close()


# --- projectors -----------------------------------------------------------
# One per event type. Inserts create rows and stamp the creating event_id;
# lifecycle updates mutate status columns without erasing history.

def _order_placed(conn, p, event_id):
    conn.execute(
        "INSERT INTO orders (order_id, customer, product, qty_cans, qty_boxes,"
        " placed_at, status, event_id) VALUES (?, ?, ?, ?, ?, ?, 'open', ?)",
        (p["order_id"], p["customer"], p["product"], p["qty_cans"],
         p["qty_boxes"], p["placed_at"], event_id),
    )


def _invoice_issued(conn, p, event_id):
    conn.execute(
        "INSERT INTO invoices (invoice_id, kind, ref_id, amount_cents, issued_at,"
        " status, event_id) VALUES (?, ?, ?, ?, ?, 'issued', ?)",
        (p["invoice_id"], p["kind"], p["ref_id"], p["amount_cents"],
         p["issued_at"], event_id),
    )


def _po_placed(conn, p, event_id):
    conn.execute(
        "INSERT INTO purchase_orders (po_id, order_id, farm, qty_boxes,"
        " qty_pineapples, placed_at, status, event_id)"
        " VALUES (?, ?, ?, ?, ?, ?, 'open', ?)",
        (p["po_id"], p["order_id"], p["farm"], p["qty_boxes"],
         p["qty_pineapples"], p["placed_at"], event_id),
    )


def _delivery_arrived(conn, p, event_id):
    conn.execute(
        "INSERT INTO deliveries (delivery_id, po_id, truck_plate, driver_name,"
        " driver_photo_ref, arrived_at, status, event_id)"
        " VALUES (?, ?, ?, ?, ?, ?, 'arrived', ?)",
        (p["delivery_id"], p["po_id"], p["truck_plate"], p["driver_name"],
         p["driver_photo_ref"], p["arrived_at"], event_id),
    )


def _delivery_verified(conn, p, event_id):
    conn.execute(
        "UPDATE deliveries SET verified_at = ?, status = 'verified'"
        " WHERE delivery_id = ?",
        (p["verified_at"], p["delivery_id"]),
    )


def _ocr_completed(conn, p, event_id):
    conn.execute(
        "UPDATE invoices SET ocr_source = ?, status = 'ocr_done'"
        " WHERE invoice_id = ?",
        (p["ocr_source"], p["invoice_id"]),
    )


def _three_way_match(conn, p, event_id):
    conn.execute(
        "UPDATE invoices SET verified_at = ?, status = 'verified'"
        " WHERE invoice_id = ?",
        (p["matched_at"], p["invoice_id"]),
    )


def _entity_created(conn, p, event_id):
    conn.execute(
        "INSERT INTO entities (entity_id, kind, order_id, parent_id, packed_into,"
        " origin, current_step, status, created_at, event_id)"
        " VALUES (?, ?, ?, ?, NULL, ?, ?, 'in_progress', ?, ?)",
        (p["entity_id"], p["kind"], p["order_id"], p.get("parent_id"),
         p.get("origin", "initial"), p.get("step", "receiving"),
         p["created_at"], event_id),
    )


def _entity_packed(conn, p, event_id):
    conn.execute(
        "UPDATE entities SET packed_into = ? WHERE entity_id = ?",
        (p["box_out_id"], p["can_id"]),
    )


def _entity_step_passed(conn, p, event_id):
    conn.execute(
        "UPDATE entities SET current_step = ?, status = 'passed'"
        " WHERE entity_id = ?",
        (p["step"], p["entity_id"]),
    )


def _order_shipped(conn, p, event_id):
    for box_id in p["box_out_ids"]:
        conn.execute("UPDATE entities SET status = 'shipped' WHERE entity_id = ?",
                     (box_id,))
    conn.execute("UPDATE orders SET status = 'shipped' WHERE order_id = ?",
                 (p["order_id"],))


def _inspection_recorded(conn, p, event_id):
    conn.execute(
        "INSERT INTO inspections (inspection_id, entity_id, step, model,"
        " scores_json, score_total, gate, decision, reason_codes_json,"
        " inspected_at, event_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (p["inspection_id"], p["entity_id"], p["step"], p["model"],
         json.dumps(p.get("scores", {}), sort_keys=True), p.get("score_total"),
         p.get("gate"), p.get("decision"),
         json.dumps(p.get("reasons", [])), p["inspected_at"], event_id),
    )


def _count_checked(conn, p, event_id):
    conn.execute(
        "INSERT OR REPLACE INTO counts (step, order_id, expected, counted, delta,"
        " checked_at, event_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (p["step"], p["order_id"], p["expected"], p["counted"],
         p["counted"] - p["expected"], p["checked_at"], event_id),
    )


def _telemetry_read(conn, p, event_id):
    conn.execute(
        "INSERT INTO telemetry (ts, zone, metric, value, event_id)"
        " VALUES (?, ?, ?, ?, ?)",
        (p["ts"], p["zone"], p["metric"], p["value"], event_id),
    )


def _payment_settled(conn, p, event_id):
    conn.execute(
        "INSERT INTO payments (payment_id, direction, ref_id, amount_cents,"
        " due_at, settled_at, matched, event_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (p["payment_id"], p["direction"], p["ref_id"], p["amount_cents"],
         p.get("due_at"), p["settled_at"], p["matched"], event_id),
    )


def _cycle_closed(conn, p, event_id):
    conn.execute("UPDATE orders SET status = 'closed' WHERE order_id = ?",
                 (p["order_id"],))


# --- M2 exception projectors ------------------------------------------------
# Escalations, disposals, entity lifecycle, and the emergency-storage pool.
# The pool is a quantity ledger: draw -1, return +1, reorder_in +1. Garbage is
# a disposal of a caught LINE item, never a pool movement (see quality.pool_identity).

def _escalation_opened(conn, p, event_id):
    conn.execute(
        "INSERT INTO escalations (escalation_id, entity_id, step, severity,"
        " opened_at, status, finding_id, event_id)"
        " VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
        (p["escalation_id"], p.get("entity_id"), p.get("step"),
         p["severity"], p["opened_at"], p.get("finding_id"), event_id),
    )


def _escalation_resolved(conn, p, event_id):
    conn.execute(
        "UPDATE escalations SET status = 'resolved', resolution = ?,"
        " resolved_by = ?, resolved_at = ? WHERE escalation_id = ?",
        (p["resolution"], p.get("resolved_by"), p["resolved_at"],
         p["escalation_id"]),
    )


def _disposal_recorded(conn, p, event_id):
    conn.execute(
        "INSERT INTO disposals (disposal_id, entity_id, reason, disposition,"
        " recorded_at, event_id) VALUES (?, ?, ?, ?, ?, ?)",
        (p["disposal_id"], p["entity_id"], p["reason"], p["disposition"],
         p["recorded_at"], event_id),
    )


def _entity_rejected(conn, p, event_id):
    conn.execute("UPDATE entities SET status = 'rejected' WHERE entity_id = ?",
                 (p["entity_id"],))


def _entity_disposed(conn, p, event_id):
    conn.execute("UPDATE entities SET status = 'disposed' WHERE entity_id = ?",
                 (p["entity_id"],))


def _entity_reinstated(conn, p, event_id):
    # False detection: a human adjudication showed the gate was wrong, so the
    # rejected unit goes back on the line. The failed inspection stays in the
    # log as history; only the lifecycle status flips.
    conn.execute("UPDATE entities SET status = 'in_progress' WHERE entity_id = ?",
                 (p["entity_id"],))


def _emergency_stock_set(conn, p, event_id):
    conn.execute(
        "INSERT INTO emergency_stock (stage, qty, certified_at, event_id)"
        " VALUES (?, ?, ?, ?)"
        " ON CONFLICT(stage) DO UPDATE SET qty = excluded.qty,"
        " certified_at = excluded.certified_at, event_id = excluded.event_id",
        (p["stage"], p["qty"], p.get("certified_at"), event_id),
    )


def _emergency_draw(conn, p, event_id):
    # Draw decrements the pool and records the spare that keeps the line running.
    conn.execute(
        "UPDATE emergency_stock SET qty = qty - ?, event_id = ? WHERE stage = ?",
        (p.get("qty", 1), event_id, p["stage"]),
    )
    conn.execute(
        "INSERT INTO emergency_movements (movement_id, stage, kind, qty, order_id,"
        " entity_id, moved_at, event_id)"
        " VALUES (?, ?, 'draw', ?, ?, ?, ?, ?)",
        (p["movement_id"], p["stage"], p.get("qty", 1), p.get("order_id"),
         p.get("entity_id"), p["moved_at"], event_id),
    )


def _emergency_return(conn, p, event_id):
    # False detection: the spare goes back to the pool; the original unit is
    # separately reinstated by entity_reinstated (its failed inspection stays
    # in the log as history, and the finding is flagged false_positive).
    conn.execute(
        "UPDATE emergency_stock SET qty = qty + ?, event_id = ? WHERE stage = ?",
        (p.get("qty", 1), event_id, p["stage"]),
    )
    conn.execute(
        "INSERT INTO emergency_movements (movement_id, stage, kind, qty, order_id,"
        " entity_id, moved_at, event_id)"
        " VALUES (?, ?, 'return', ?, ?, ?, ?, ?)",
        (p["movement_id"], p["stage"], p.get("qty", 1), p.get("order_id"),
         p.get("entity_id"), p["moved_at"], event_id),
    )
    if p.get("entity_id"):
        conn.execute(
            "UPDATE entities SET status = 'returned_to_pool'"
            " WHERE entity_id = ?", (p["entity_id"],))


def _emergency_reorder_in(conn, p, event_id):
    conn.execute(
        "UPDATE emergency_stock SET qty = qty + ?, event_id = ? WHERE stage = ?",
        (p.get("qty", 1), event_id, p["stage"]),
    )
    conn.execute(
        "INSERT INTO emergency_movements (movement_id, stage, kind, qty, order_id,"
        " entity_id, moved_at, event_id)"
        " VALUES (?, ?, 'reorder_in', ?, ?, ?, ?, ?)",
        (p["movement_id"], p["stage"], p.get("qty", 1), p.get("order_id"),
         p.get("entity_id"), p["moved_at"], event_id),
    )


def _finding_reported(conn, p, event_id):
    conn.execute(
        "INSERT INTO findings (finding_id, source, sentence, evidence_json,"
        " reported_at, status, event_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (p["finding_id"], p["source"], p["sentence"],
         # sort_keys: the projection must be canonical — a replayed log
         # carries the same dict in sorted order, and the rows have to match.
         json.dumps(p.get("evidence", {}), sort_keys=True),
         p["reported_at"], p.get("status", "open"), event_id),
    )


def _finding_resolved(conn, p, event_id):
    # Upsert. When the finding row already exists (a process finding created
    # by finding_reported, or a sidecar row mirrored by sync_findings), stamp
    # the resolution onto it. When it does not exist — replaying a log into a
    # database whose sidecar was never mirrored — rebuild the row from the
    # payload so a replay still reproduces the store of record row for row.
    # event_id stays NULL: the row is sidecar-mirrored, and the resolving
    # event lives in the log, never stamped onto the finding itself.
    conn.execute(
        "INSERT INTO findings (finding_id, source, sentence, evidence_json,"
        " reported_at, status, resolution, resolved_by, resolved_at, event_id)"
        " VALUES (?, ?, ?, ?, ?, 'resolved', ?, ?, ?, NULL)"
        " ON CONFLICT(finding_id) DO UPDATE SET"
        " status = 'resolved', resolution = excluded.resolution,"
        " resolved_by = excluded.resolved_by,"
        " resolved_at = excluded.resolved_at",
        (p["finding_id"], p.get("source", "watchdog"), p.get("sentence", ""),
         json.dumps(p.get("evidence", {}), sort_keys=True),
         p.get("reported_at", ""), p["resolution"],
         p.get("resolved_by"), p.get("resolved_at", "")),
    )


PROJECTORS = {
    "order_placed": _order_placed,
    "invoice_issued": _invoice_issued,
    "po_placed": _po_placed,
    "delivery_arrived": _delivery_arrived,
    "delivery_verified": _delivery_verified,
    "ocr_completed": _ocr_completed,
    "three_way_match": _three_way_match,
    "entity_created": _entity_created,
    "entity_packed": _entity_packed,
    "entity_step_passed": _entity_step_passed,
    "order_shipped": _order_shipped,
    "inspection_recorded": _inspection_recorded,
    "count_checked": _count_checked,
    "telemetry_read": _telemetry_read,
    "payment_settled": _payment_settled,
    "cycle_closed": _cycle_closed,
    # M2 exception model
    "escalation_opened": _escalation_opened,
    "escalation_resolved": _escalation_resolved,
    "disposal_recorded": _disposal_recorded,
    "entity_rejected": _entity_rejected,
    "entity_disposed": _entity_disposed,
    "entity_reinstated": _entity_reinstated,
    "emergency_stock_set": _emergency_stock_set,
    "emergency_draw": _emergency_draw,
    "emergency_return": _emergency_return,
    "emergency_reorder_in": _emergency_reorder_in,
    "finding_reported": _finding_reported,
    # M3: findings lifecycle (sidecar-mirrored rows close through the log)
    "finding_resolved": _finding_resolved,
}


# ---------------------------------------------------------------------------
# Canonical-log readers (moved from milestone-1-app's viewer.py, N1 port note)
# ---------------------------------------------------------------------------
# viewer.py itself is NOT ported — it is the Rerun projection. These two
# helpers are pure JSONL file reads with no Rerun dependency, and the
# ported motion tests + the web viewer entry need them. The store module
# owns events.jsonl, so the readers live here.


def read_events(run_dir: str | Path) -> list[dict]:
    """The canonical log of a run dir, in order. Hard error if absent."""
    path = Path(run_dir) / "events.jsonl"
    if not path.exists():
        raise SystemExit(
            f"missing {path} — run the plant first:\n"
            f"  milestone-2-app --run-dir {run_dir}"
        )
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def read_sidecar(run_dir: str | Path) -> list[dict]:
    """Watchdog findings (findings.jsonl). Empty when the watchdog
    never ran — readers must not require it."""
    path = Path(run_dir) / "findings.jsonl"
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
