"""State projection of the canonical ERP event log.

Extracted from viewer.py in P2.5 so the snapshot builder and the
viewer share one projection: orders, units in flight, throughput,
alerts. Pure data — no Rerun, no I/O. ERP stays the system of record;
this is a read-only projection of it.
"""

from __future__ import annotations

from collections import defaultdict


class State:
    """Projection of the event log: orders, units in flight, throughput.

    Pure data — the viewer logs it, tests assert on it. ERP stays the
    system of record; this is a read-only projection.
    """

    def __init__(self) -> None:
        self.orders: dict[str, dict] = {}   # order_id -> row
        self.units: dict[str, dict] = {}    # unit_id -> {"zone", "order"}
        self.throughput: dict[str, int] = defaultdict(int)  # zone -> exits
        self.alerts: list[dict] = []

    def apply(self, ev: dict) -> None:
        event = ev.get("event")
        meta = ev.get("meta") or {}

        if event == "order.received":
            self.orders[ev["order_id"]] = {
                "status": "received",
                "units": set(),
                "packed": set(),
                "due": meta.get("due", "-"),
                "customer": meta.get("customer", "-"),
            }
            return

        if event == "material.intake":
            row = self.orders.setdefault(
                ev["order_id"],
                {"status": "received", "units": set(), "packed": set(),
                 "due": "-", "customer": "-"},
            )
            row["units"].add(ev["unit_id"])
            row["status"] = "in production"
            self.units[ev["unit_id"]] = {"zone": ev["zone"],
                                         "order": ev["order_id"]}
            return

        if event == "unit.stage.enter":
            if ev["unit_id"] in self.units:
                self.units[ev["unit_id"]]["zone"] = ev["zone"]
            return

        if event == "unit.stage.exit":
            self.throughput[ev["zone"]] += 1
            return

        if event == "order.packed":
            row = self.orders.get(ev["order_id"])
            if row is not None:
                row["packed"].add(ev["unit_id"])
                if row["units"] and row["packed"] >= row["units"]:
                    row["status"] = "packed"
            self.units[ev["unit_id"]] = {"zone": "pack",
                                         "order": ev["order_id"]}
            return

        if event == "order.shipped":
            row = self.orders.get(ev["order_id"])
            if row is not None:
                row["status"] = "shipped"
                for unit_id in row["units"]:
                    self.units.pop(unit_id, None)
            return

        if event == "alert.raised":
            self.alerts.append(ev)
            return
        # Unknown canonical events: ignored by the projection (the
        # adapter already turned raw junk into alerts).

    def wip(self) -> dict[str, int]:
        counts: dict[str, int] = defaultdict(int)
        for info in self.units.values():
            counts[info["zone"]] += 1
        return dict(counts)