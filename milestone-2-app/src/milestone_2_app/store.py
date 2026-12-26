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
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def iter_jsonl(path: str | Path):
    """Yield ``(line_number, record)`` for every parseable line of a JSONL file.

    Torn-tail discipline: a SIGKILL mid-write can leave a partial LAST line
    behind — that line was never committed, so drop it, say so loudly, and
    keep going. The component that owns the canonical log must survive its
    own crash remnants (the viewers already do); a strict reader turned a
    survivable crash into a dead run directory. Corruption ANYWHERE ELSE in
    the file is a real problem and still raises.
    """
    path = Path(path)
    if not path.exists():
        return
    lines = path.read_text(encoding="utf-8").split("\n")
    if lines and lines[-1] == "":
        lines.pop()  # trailing newline — end of file, not a record
    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        try:
            yield i + 1, json.loads(line)
        except json.JSONDecodeError:
            if i == len(lines) - 1:
                print(f"warning: {path}: dropping torn last line {i + 1} "
                      "(never committed — mid-write flush)", file=sys.stderr)
                return
            raise ValueError(f"{path}: corrupt line {i + 1}: {line[:80]!r}")


def next_sidecar_id(path: str | Path, prefix: str) -> str:
    """The next collision-free sidecar id for ``prefix``: max existing + 1.

    Line counts collide the moment two writers share a prefix across passes
    (the watchdog's numbering skips; report_finding can write FND-W too) —
    and sync_findings would then silently overwrite the earlier finding in
    the store of record. Max-per-prefix is collision-free by construction.
    """
    path = Path(path)
    best = 0
    if path.exists():
        for _, rec in iter_jsonl(path):
            fid = rec.get("finding_id")
            if isinstance(fid, str) and fid.startswith(f"{prefix}-"):
                tail = fid[len(prefix) + 1:]
                if tail.isdigit():
                    best = max(best, int(tail))
    return f"{prefix}-{best + 1:03d}"


def _first_event_above(path: Path, seq: int) -> int:
    """First log event number above ``seq`` — to name a divergence loudly."""
    for _, rec in iter_jsonl(path):
        try:
            s = int(str(rec.get("event_id", "")).split("-")[1])
        except (IndexError, ValueError):
            continue
        if s > seq:
            return s
    return seq


class Store:
    """Append-only event log + deterministic SQL projection."""

    def __init__(self, db_path: str | Path, events_path: str | Path):
        self.db_path = Path(db_path)
        self.events_path = Path(events_path)
        self.events_path.parent.mkdir(parents=True, exist_ok=True)
        # Crash remnants first: a torn tail quarantined before anything
        # reads the log, so every tool in the system survives a mid-write
        # SIGKILL (and the next append cannot poison the file mid-line).
        self._heal_torn_tail(self.events_path)
        self._heal_torn_tail(self.findings_path)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA_PATH.read_text())
        self._seq = self._resume_sequence()
        self._reconcile()

    @property
    def findings_path(self) -> Path:
        """The findings sidecar, next to the canonical log.

        The agent's ONLY write path (report_finding) lands here — never in
        events.jsonl, never directly in plant.db. The findings table in the
        projection is the mirror of this file (Store.sync_findings).
        """
        return self.events_path.parent / "findings.jsonl"

    def _heal_torn_tail(self, path: Path) -> None:
        """Quarantine a torn LAST line; committed records are never touched.

        A partial last line was never committed — it is not a record, it is
        crash debris. Left in place it bricks every strict reader AND turns
        the next append into mid-file corruption. So: move the debris to
        ``<name>.torn`` for forensics and truncate the log back to the last
        committed newline. The append-only contract holds — only uncommitted
        bytes move, and the move is announced on stderr.
        """
        if not path.exists():
            return
        data = path.read_bytes()
        if not data:
            return
        last_nl = data.rfind(b"\n")
        committed = data[:last_nl + 1] if last_nl >= 0 else b""
        debris = data[last_nl + 1:]
        if not debris.strip():
            return  # clean ending (or single complete line + newline)
        try:
            json.loads(debris.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            pass  # debris — not a committed record
        else:
            return  # last line is complete JSON without a newline — committed
        torn_path = path.parent / (path.name + ".torn")
        torn_path.write_bytes(data[len(committed):])
        path.write_bytes(committed)
        print(f"warning: {path}: torn tail quarantined -> {torn_path} "
              "(never committed — mid-write flush)", file=sys.stderr)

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
        for _, record in iter_jsonl(path):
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
        # the projection agree on "what happened next". A torn tail is
        # quarantined at open (iter_jsonl tolerates it for read-only
        # consumers) — the sequence resumes after the last committed record.
        if not self.events_path.exists():
            return 0
        seq = 0
        for _, rec in iter_jsonl(self.events_path):
            seq = max(seq, int(str(rec["event_id"]).split("-")[1]))
        return seq

    def _projected_max_seq(self) -> int | None:
        """Highest event sequence stamped anywhere in the projection.

        Every projected row carries the event_id that created it — that is
        what makes this comparison possible. None = the projection is empty.
        NOTE: lifecycle UPDATEs stamp no event_id, so this UNDERCOUNTS a
        store whose last events were updates — it answers "is the projection
        populated at all", never "how far has it come". The horizon (below)
        is the real progress marker.
        """
        best: int | None = None
        for (table,) in self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"):
            cols = {r["name"] for r in
                    self.conn.execute(f"PRAGMA table_info({table})")}
            if "event_id" not in cols:
                continue
            (val,) = self.conn.execute(
                f"SELECT MAX(event_id) FROM {table}").fetchone()
            if val:
                try:
                    seq = int(str(val).split("-")[1])
                except (IndexError, ValueError):
                    continue
                best = seq if best is None else max(best, seq)
        return best

    def _projection_horizon(self) -> int | None:
        """The sequence the projection last committed through (meta row).

        None = no horizon recorded — a database predating the horizon (or a
        fresh one). Divergence detection begins with the first emit.
        """
        row = self.conn.execute(
            "SELECT value FROM meta WHERE key = 'projection_seq'").fetchone()
        return int(row[0]) if row else None

    def _set_horizon(self, seq: int) -> None:
        """Stamp the horizon. Caller commits — same transaction as the rows."""
        self.conn.execute(
            "INSERT INTO meta (key, value) VALUES ('projection_seq', ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(seq),))

    def _reconcile(self) -> None:
        """Close the emit() gap at open time: log first, projection second.

        emit() writes the canonical log BEFORE the projector commits, so a
        projector failure can leave the log carrying events the DB never
        got. The module docstring promises the two tiers "cannot drift apart
        silently" — this is the check that closes the "silently". Divergence
        is loud and self-healing: name the missing events, wipe and rebuild
        the projection from the log (deterministic by contract), and carry
        on. A projection AHEAD of the log — or a populated projection with
        no log at all — means the log itself was truncated or removed: that
        is data loss, and the store refuses to open.
        """
        db_max = self._projected_max_seq()
        if not self.events_path.exists():
            if db_max:
                raise SystemExit(
                    f"{self.db_path}: projection carries events up to "
                    f"EV-{db_max:06d} but the canonical log "
                    f"{self.events_path} is gone — the log is the truth: "
                    "restore it before opening the store."
                )
            return
        log_max = self._seq
        horizon = self._projection_horizon()
        if horizon is None:
            # No horizon recorded: a fresh database (building it via replay
            # is the caller's call) or one predating the horizon. Either way
            # there is nothing to compare against — detection begins with
            # the first emit, which stamps a horizon.
            return
        if horizon == log_max:
            return
        if horizon > log_max:
            raise SystemExit(
                f"{self.db_path}: projection is AHEAD of the canonical log "
                f"(horizon EV-{horizon:06d} > log EV-{log_max:06d}) — the "
                "log was truncated or swapped under us. The log is the "
                "truth: restore it before opening the store."
            )
        first = _first_event_above(self.events_path, horizon)
        print(f"warning: {self.db_path}: projection diverged from the log "
              f"(horizon EV-{horizon:06d}, log at EV-{log_max:06d}; "
              f"missing from EV-{first:06d}) — rebuilding the projection "
              "from the canonical log", file=sys.stderr)
        # Wipe the diverged projection first: replay is insert-first and a
        # stale partial row would collide. FKs reference rows the wipe
        # removes in arbitrary table order, so enforcement goes off for the
        # duration — the schema turns it back on at the next open, and the
        # replay below re-establishes referential integrity from the log.
        # The projection is rebuildable by contract: nothing is lost that
        # the canonical log does not already hold.
        self.conn.commit()  # PRAGMA is a no-op inside a transaction
        self.conn.execute("PRAGMA foreign_keys = OFF")
        try:
            for (table,) in self.conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                    " AND name NOT LIKE 'sqlite_%'"):
                self.conn.execute(f"DELETE FROM {table}")
            self.conn.commit()
        finally:
            self.conn.execute("PRAGMA foreign_keys = ON")
        self.replay()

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
        # Horizon in the SAME transaction as the projection: a crash anywhere
        # in here leaves the horizon behind the log — exactly the divergence
        # _reconcile is built to find and heal.
        self._set_horizon(self._seq)
        self.conn.commit()
        return event_id

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        # Read-only contract: the projection is rebuildable from the log, so
        # a write through here would be lost at the next rebuild — or worse,
        # survive until it silently diverges from the log. Anything that is
        # not a SELECT/WITH is refused; writes belong in emit().
        stmt = sql.strip().lstrip("(").lstrip().lower()
        if not (stmt.startswith("select") or stmt.startswith("with")):
            raise ValueError(
                "query() is read-only — the canonical log is the truth and "
                f"writes belong in emit(): refusing {sql.strip()[:60]!r}"
            )
        return self.conn.execute(sql, params).fetchall()

    def replay(self, events_path: str | Path | None = None) -> None:
        """Apply every event in the log to this (fresh) database.

        Used by tests to prove the projection is deterministic, and as the
        recovery path if the store of record is ever lost — the log is the
        truth, the database is rebuildable. The recovery path must not be
        the one component that dies on a crash remnant: a torn LAST line is
        quarantined by iter_jsonl, but anything else malformed fails loudly
        and names the offending event, because a silent skip here would
        rebuild a store that quietly lacks history.
        """
        path = Path(events_path) if events_path else self.events_path
        last_seq = 0
        for line_no, record in iter_jsonl(path):
            if not isinstance(record, dict):
                raise ValueError(
                    f"{path}: line {line_no} is not a JSON object — "
                    f"cannot rebuild the projection"
                )
            event_id = record.get("event_id", f"<line {line_no}>")
            event_type = record.get("type")
            projector = PROJECTORS.get(event_type)
            if projector is None:
                raise ValueError(
                    f"{path}: {event_id} at line {line_no} has event type "
                    f"{event_type!r} with no projector — cannot rebuild"
                )
            try:
                projector(self.conn, record.get("payload", {}), event_id)
            except sqlite3.IntegrityError as exc:
                # The poisoned-log case (REVIEW.md, the big one): a valid
                # line the projection refuses — a duplicate id, most
                # likely. Name the offender: a bare constraint violation
                # at rebuild time is the one moment you're already having
                # a bad day, and it says nothing about what to fix.
                raise ValueError(
                    f"{path}: {event_id} at line {line_no} ({event_type}) "
                    f"cannot be projected — {exc}. The log carries an "
                    f"event the store of record refuses; this is a "
                    f"poisoned log, and the fix is upstream of replay."
                ) from exc
            try:
                last_seq = max(last_seq, int(str(record["event_id"]).split("-")[1]))
            except (KeyError, IndexError, ValueError):
                pass
        # The rebuilt projection is current through the last applied event —
        # stamp the horizon so the next open reconciles cleanly.
        self._set_horizon(last_seq)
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
    """The canonical log of a run dir, in order. Hard error if absent.

    iter_jsonl: a torn LAST line (mid-write flush) is dropped with a loud
    warning, not a dead viewer; mid-file corruption still raises.
    """
    path = Path(run_dir) / "events.jsonl"
    if not path.exists():
        raise SystemExit(
            f"missing {path} — run the plant first:\n"
            f"  milestone-2-app --run-dir {run_dir}"
        )
    return [rec for _, rec in iter_jsonl(path)]


def read_sidecar(run_dir: str | Path) -> list[dict]:
    """Watchdog findings (findings.jsonl). Empty when the watchdog
    never ran — readers must not require it. Torn-tail tolerant."""
    path = Path(run_dir) / "findings.jsonl"
    if not path.exists():
        return []
    return [rec for _, rec in iter_jsonl(path)]
