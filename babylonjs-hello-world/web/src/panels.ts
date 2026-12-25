// Pure panel derivations (B3) — the order table, throughput scalars and
// cold-store series, all as functions of (events, minute). No DOM here:
// panels.test.ts asserts them headless, and the scrub-safety guarantee
// comes for free (recompute from the whole log at t — never forward-only).

import type { EventRecord } from "./log.ts";
import { parseAtMs } from "./position.ts";

export type OrderState = {
  orderId: string;
  toteId: string;
  sku: string;
  qty: number;
  status: "in flow" | "shipped";
  currentZone: string | null; // zone of the tote's last arrival <= t
};

export type Throughput = {
  shipped: number;
  wip: number; // totes arrived but their order not shipped
  arrivals: number;
};

export type ColdStore = {
  series: number[]; // °C readings at or before t, in log order
  latest: number | null;
  min: number | null;
  max: number | null;
};

// Minutes elapsed since the first logged fact — the same frame
// buildTimeline uses, so panels and scene share one clock.
function minuteOf(ev: EventRecord, t0Ms: number): number {
  return (parseAtMs(ev.at) - t0Ms) / 60_000;
}

export function ordersState(events: EventRecord[], tMin: number, t0Ms: number): OrderState[] {
  const orders = new Map<string, OrderState>();
  for (const ev of events) {
    const at = minuteOf(ev, t0Ms);
    if (at > tMin) continue;
    if (ev.type === "order_placed") {
      orders.set(String(ev.payload.order_id), {
        orderId: String(ev.payload.order_id),
        toteId: String(ev.payload.tote_id),
        sku: String(ev.payload.sku),
        qty: Number(ev.payload.qty),
        status: "in flow",
        currentZone: null,
      });
    } else if (ev.type === "tote_arrived") {
      for (const order of orders.values()) {
        if (order.toteId === String(ev.payload.tote_id)) {
          order.currentZone = String(ev.payload.zone);
        }
      }
    } else if (ev.type === "order_shipped") {
      const order = orders.get(String(ev.payload.order_id));
      if (order) order.status = "shipped";
    }
  }
  // Stable order: by order id, so the table doesn't reshuffle mid-scrub.
  return [...orders.values()].sort((a, b) => a.orderId.localeCompare(b.orderId));
}

export function throughput(events: EventRecord[], tMin: number, t0Ms: number): Throughput {
  let shipped = 0;
  let arrivals = 0;
  const arrivedTotes = new Set<string>();
  const shippedTotes = new Set<string>();
  for (const ev of events) {
    const at = minuteOf(ev, t0Ms);
    if (at > tMin) continue;
    if (ev.type === "tote_arrived") {
      arrivals++;
      arrivedTotes.add(String(ev.payload.tote_id));
    } else if (ev.type === "order_shipped") {
      shipped++;
      shippedTotes.add(String(ev.payload.tote_id));
    }
  }
  let wip = 0;
  for (const toteId of arrivedTotes) {
    if (!shippedTotes.has(toteId)) wip++;
  }
  return { shipped, wip, arrivals };
}

export function coldStore(events: EventRecord[], tMin: number, t0Ms: number): ColdStore {
  const series: number[] = [];
  for (const ev of events) {
    if (ev.type !== "telemetry_read") continue;
    if (String(ev.payload.sensor) !== "cold_store") continue;
    const at = minuteOf(ev, t0Ms);
    if (at > tMin) continue;
    series.push(Number(ev.payload.temp_c));
  }
  if (series.length === 0) return { series, latest: null, min: null, max: null };
  return {
    series,
    latest: series[series.length - 1],
    min: Math.min(...series),
    max: Math.max(...series),
  };
}