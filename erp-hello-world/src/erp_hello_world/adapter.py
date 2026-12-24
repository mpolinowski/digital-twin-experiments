"""Normalize the raw ERP export into the canonical event log.

Reads the ERP file drop (pipe-delimited lines), appends canonical JSONL
events to ``run/events.jsonl``, and keeps a byte-offset cursor so
re-running against an unchanged export adds nothing (idempotent
replay — the contract the twin's state projection relies on).

Unknown or malformed lines become ``alert.raised`` events with the raw
line in ``meta`` — never dropped silently, never crash the adapter.
"""

from __future__ import annotations

import argparse
import json
import pathlib
from datetime import datetime

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
EXPORT_PATH = REPO_ROOT / "run" / "erp-export.txt"
EVENTS_PATH = REPO_ROOT / "run" / "events.jsonl"
CURSOR_PATH = REPO_ROOT / "run" / "cursor.json"

# Raw ERP type -> canonical event name (the small vocabulary from
# references/erp-events.md; extend deliberately).
TYPE_MAP = {
    "ORDER": "order.received",
    "INTAKE": "material.intake",
    "STAGE_IN": "unit.stage.enter",
    "STAGE_OUT": "unit.stage.exit",
    "PACKED": "order.packed",
    "SHIPPED": "order.shipped",
    "ALARM": "alert.raised",
}

# Events whose positional field is the ORDER id (all others: unit id).
ORDER_LEVEL = {"order.received", "order.shipped"}


def _parse_ts(raw: str) -> datetime:
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


class LineError(ValueError):
    """A raw line that cannot be normalized.

    ``reason`` is ``"unknown_type"`` or ``"malformed"``; ``ts`` is the
    timestamp in canonical ISO form when the line carried a parseable
    one (so alerts stay on the timeline and match canonical ts format).
    """

    def __init__(self, reason: str, ts: str | None = None) -> None:
        super().__init__(f"{reason}: {ts}")
        self.reason = reason
        self.ts = _canonical_ts(ts)


def _canonical_ts(ts: str | None) -> str | None:
    if ts is None:
        return None
    try:
        return _parse_ts(ts).isoformat()
    except ValueError:
        return ts


def _split_line(line: str) -> tuple[str, str, list[str]]:
    fields = [f.strip() for f in line.split("|")]
    if len(fields) < 3 or not fields[0] or not fields[1]:
        raise LineError("malformed")
    try:
        _parse_ts(fields[0])
    except ValueError:
        raise LineError("malformed") from None
    return fields[0], fields[1].upper(), fields[2:]


def _positional_and_kv(rest: list[str]) -> tuple[str | None, dict[str, str]]:
    positional = None
    kv: dict[str, str] = {}
    for field in rest:
        if "=" in field:
            key, _, value = field.partition("=")
            kv[key.strip()] = value.strip()
        elif positional is None:
            positional = field
    return positional, kv


def normalize_line(line: str) -> dict:
    """One raw ERP line -> one canonical event dict (or LineError)."""
    ts, raw_type, rest = _split_line(line)
    event = TYPE_MAP.get(raw_type)
    if event is None:
        raise LineError("unknown_type", ts)

    positional, kv = _positional_and_kv(rest)
    iso = _parse_ts(ts).isoformat()

    if event in ORDER_LEVEL:
        if not positional:
            raise LineError("malformed", ts)
        return {"ts": iso, "event": event, "order_id": positional,
                "meta": dict(kv)}

    if event == "alert.raised":
        # Raw ALARM records carry no unit id — the zone is the anchor.
        zone = kv.get("zone")
        if not zone:
            raise LineError("malformed", ts)
        return {"ts": iso, "event": event, "zone": zone,
                "meta": {k: v for k, v in kv.items() if k != "zone"}}

    # Unit-bound events: positional = unit id, order from ``order=``.
    unit_id = positional
    order_id = kv.get("order")
    if not unit_id or not order_id:
        raise LineError("malformed", ts)

    if event == "material.intake":
        return {"ts": iso, "event": event, "unit_id": unit_id,
                "order_id": order_id, "zone": kv.get("zone", "receiving"),
                "sku": kv.get("sku"), "meta": {}}

    if event in ("unit.stage.enter", "unit.stage.exit"):
        zone = kv.get("zone")
        if not zone:
            raise LineError("malformed", ts)
        return {"ts": iso, "event": event, "unit_id": unit_id,
                "order_id": order_id, "zone": zone,
                "station": kv.get("station"), "meta": {}}

    # order.packed
    return {"ts": iso, "event": event, "unit_id": unit_id,
            "order_id": order_id, "zone": "pack", "meta": {}}


def alert_event(reason: str, raw: str, ts: str | None = None) -> dict:
    """Wrap an unparseable/unrecognized line as an alert event."""
    return {"ts": ts or "1970-01-01T00:00:00+00:00",
            "event": "alert.raised",
            "meta": {"reason": reason, "raw": raw}}


def run_adapter(export_path: pathlib.Path, events_path: pathlib.Path,
                cursor_path: pathlib.Path, fresh: bool = False) -> dict:
    """Process new raw lines into the event log. Returns counts."""
    if fresh:
        events_path.write_text("", encoding="utf-8")
        offset = 0
    elif cursor_path.exists():
        offset = json.loads(cursor_path.read_text())["offset"]
    else:
        offset = 0

    size = export_path.stat().st_size
    if size < offset:
        raise SystemExit(
            f"{export_path} shrank since the last run (cursor={offset}, "
            f"file={size}) — the export was replaced. Re-run with --fresh."
        )

    data = export_path.read_bytes()[offset:].decode("utf-8")
    events: list[dict] = []
    last_ts: str | None = None
    alerts = 0
    for line in data.splitlines():
        if not line.strip():
            continue
        try:
            event = normalize_line(line)
            last_ts = event["ts"]
        except LineError as err:
            event = alert_event(err.reason, line, ts=err.ts or last_ts)
            alerts += 1
        events.append(event)

    with events_path.open("a", encoding="utf-8") as f:
        for event in events:
            f.write(json.dumps(event) + "\n")

    cursor_path.parent.mkdir(parents=True, exist_ok=True)
    cursor_path.write_text(json.dumps({"offset": size}))

    return {"added": len(events), "alerts": alerts}


def read_events(events_path: pathlib.Path) -> list[dict]:
    """The canonical log as a list of event dicts (blank lines skipped)."""
    if not events_path.exists():
        return []
    return [json.loads(line)
            for line in events_path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=pathlib.Path, default=EXPORT_PATH)
    parser.add_argument("--events", type=pathlib.Path, default=EVENTS_PATH)
    parser.add_argument("--cursor", type=pathlib.Path, default=CURSOR_PATH)
    parser.add_argument("--fresh", action="store_true",
                        help="truncate the event log and rescan from 0")
    args = parser.parse_args(argv)

    if not args.export.exists():
        raise SystemExit(f"missing {args.export} — run: uv run erp-fake")

    counts = run_adapter(args.export, args.events, args.cursor,
                         fresh=args.fresh)
    print(f"[adapter] added={counts['added']} alerts={counts['alerts']} "
          f"-> {args.events}")


if __name__ == "__main__":
    main()