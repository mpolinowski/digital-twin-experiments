// KPI strip tile values — read straight off the /v1/kpis payload.
//
// The twin computed every number; this module only picks fields and
// formats. No aggregation of any kind: the KPI contract is per-order (the
// fold itself raises on multi-order logs), so each tile shows exactly one
// field the API returned. Nulls render as honest empty states — the shell
// never substitutes a zero for a fold that declined to compute.
// Material fulfillment rides the same discipline (m8 T4): the fold's
// union says either available-with-numbers or unavailable-with-reason,
// and the tile shows exactly the arm that arrived (motion-honest,
// inherited from m2). The modeled energy tile is GONE from the strip —
// Mike's word was "replace" — but the energy fold stays in the payload
// for the m4 sidecar's consumers.

import type { KpisResponse } from "./api/client.ts";
import { fmtMinutes, fmtOee, fmtPct } from "./format.ts";

export interface TileValue {
  /** Formatted main value, or null when the twin has nothing to say. */
  value: string | null;
  /** Sub-line under the value (unit or context). */
  note: string | null;
}

export function oeeTile(k: KpisResponse): TileValue {
  const o = k.oee;
  if (o.oee === null) {
    // The fold says why (e.g. no production window). Show that, verbatim —
    // never a computed guess standing in for a missing fold.
    return { value: null, note: o.reason ?? null };
  }
  return {
    value: fmtOee(o.oee),
    note: `A ${fmtPct(o.availability ?? 0)} · P ${fmtPct(o.performance ?? 0)} · Q ${fmtPct(o.quality ?? 0)}`,
  };
}

export function cycleTile(k: KpisResponse): TileValue {
  // The KPI contract is per-order (the fold raises if the log carries more
  // than one order id), so this is ONE order summary — no aggregation.
  const mins = k.cycle.order.order_minutes;
  if (mins === null) {
    return { value: null, note: null }; // cycle not closed yet — say nothing
  }
  const prod = k.cycle.order.production_minutes;
  return {
    value: fmtMinutes(mins),
    note: prod !== null ? `${fmtMinutes(prod)} production` : "1 order",
  };
}

export function wipAgeTile(k: KpisResponse): TileValue {
  if (k.wip.oldest === null || k.wip.count === 0) {
    return { value: null, note: null };
  }
  return {
    value: fmtMinutes(k.wip.oldest.age_minutes),
    note: `${k.wip.count} in work`,
  };
}

export function gatePassTile(k: KpisResponse): TileValue {
  const g = k.gates.overall;
  if (g.total === 0) {
    return { value: null, note: null };
  }
  return { value: fmtPct(g.rate), note: `${g.passed}/${g.total} gates` };
}

export function fulfillmentTile(k: KpisResponse): TileValue {
  const f = k.fulfillment;
  if (!f.available) {
    // The fold names the missing piece (no boxes received yet — no
    // denominator). Show that verbatim — never a zero standing in for
    // a ratio that was never computed, same discipline as the OEE tile.
    return { value: null, note: f.reason };
  }
  // The tile says what it measures where the eye lands (Q2's basis
  // discipline): the value is the fold's ratio — boxes shipped at the
  // gate over boxes received — and the counts make the units concrete.
  // The fold's full basis string (finished boxes and raw-material boxes
  // are different units; a ratio above 1.0 is possible) rides in the
  // payload for later pages.
  return {
    value: `${f.ratio.toFixed(1)}×`,
    note: `${f.shipped} shipped / ${f.received} received`,
  };
}