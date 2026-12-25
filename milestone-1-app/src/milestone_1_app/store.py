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
        self.events_path = Path(events_path)
        self.events_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA_PATH.read_text())
        self._seq = self._resume_sequence()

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
}
