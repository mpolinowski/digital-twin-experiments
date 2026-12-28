// The orders package — O2's second landing: the Orders doorway's pop-up
// (status cards + the batches-in-work table, DESIGN §3.4–3.5) and the
// P8 traceability pop-up (lot cards + Step/In/Out/Details trace, §4).
//
// WHAT THIS PACKAGE READS AND NOTHING ELSE FETCHES:
//   - the replay store (floor/state.ts) is the ONE fact source: orders,
//     genealogy, and every trace time are pure folds over (events, t) —
//     the same discipline as the floor panels. No second /v1/events
//     fetcher, no second clock: scrub back and the cards, the table and
//     the trace all show what the log said at that minute, because they
//     ARE that fold.
//   - the badge counter and the watch hook keep the doorway honest: the
//     shell recomputes badges whenever the store mutates.
//
// MOTION HONESTY: "Ready at" is the shipped_at the log states — never an
// ETA the twin did not predict. Done% counts entity_packed events the log
// actually carries. Where shows the zones positionAt says entities occupy
// — empty means "not on the floor", rendered as "—". A trace row whose
// exit the log never states stays open ("—"), same convention as the §5
// now-marker rule, applied to rows.

import { t } from "../../i18n/index.ts";
import { fmtHhmm, fmtMinutes } from "../../format.ts";
import type { Package, PopupOpener } from "../../registry/registry.ts";

import { replay, type ReplayState } from "../floor/state.ts";
import { ordersAt } from "../floor/panels.ts";
import { parseAtMs, positionAt, zoneAt } from "../floor/position.ts";
import type { EventRecord } from "../floor/log.ts";

export function ordersPackage(): Package {
  return {
    id: "orders",
    popups: [
      { id: "orders-list", titleKey: "orders.title", icon: "▤" },
      { id: "P8", titleKey: "orders.p8.title", icon: "⌖" },
    ],
    openers: {
      "orders-list": ordersListOpener,
      P8: traceOpener,
    },
    badges: () => {
      const st = replay.get();
      const tMs = replay.tMs();
      if (!st.ready || tMs === null) return {};
      const open = ordersAt(st.events, tMs).filter((o) => o.status === "placed").length;
      const badges: Record<string, string> = {};
      if (open > 0) badges["orders"] = String(open);
      return badges;
    },
    // The store mutates on every poll that carried new facts — the badge
    // must follow, or the doorway lies between shell renders.
    watch: (recompute) => {
      const unsubscribe = replay.onChange(recompute);
      return () => {
        unsubscribe();
      };
    },
  };
}

// --- DOM helpers --------------------------------------------------------------------

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className !== undefined) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function hhmm(ms: number | null): string {
  return fmtHhmm(ms);
}

function argString(args: Record<string, unknown>, key: string): string | null {
  const v = args[key];
  return typeof v === "string" && v !== "" ? v : null;
}

// --- genealogy fold (pure over events, gated at t) ------------------------------------

type Genealogy = {
  kindOf: Map<string, string>;
  orderOf: Map<string, string>;
  childrenOf: Map<string, string[]>; // parent -> children (entity_created.parent_id)
  packedIntoOf: Map<string, string[]>; // box_out -> cans packed into it
  roots: string[]; // created entities with no parent — the lot heads
};

// The twin's own genealogy (m4 read_lineage's fold), rebuilt here from the
// SAME events the store holds — not fetched from /v1/lineage: that route is
// a now-only projection, and P8 must scrub with the clock like every other
// surface. parent_id chains (box_in -> pineapples -> cans) plus entity_packed
// containment (can -> box_out) are the whole relation set the log carries.
function genealogyOf(events: EventRecord[], tMs: number): Genealogy {
  const kindOf = new Map<string, string>();
  const orderOf = new Map<string, string>();
  const childrenOf = new Map<string, string[]>();
  const packedIntoOf = new Map<string, string[]>();
  const roots: string[] = [];
  for (const ev of events) {
    if (parseAtMs(ev.at) > tMs) continue;
    const p = ev.payload;
    if (ev.type === "entity_created") {
      const id = p["entity_id"] as string;
      kindOf.set(id, (p["kind"] as string) ?? "?");
      const order = p["order_id"];
      if (typeof order === "string") orderOf.set(id, order);
      const parent = p["parent_id"];
      if (typeof parent === "string" && parent !== "") {
        const sibs = childrenOf.get(parent);
        if (sibs) sibs.push(id);
        else childrenOf.set(parent, [id]);
      } else {
        roots.push(id);
      }
    } else if (ev.type === "entity_packed") {
      const box = p["box_out_id"] as string;
      const can = p["can_id"] as string;
      const cans = packedIntoOf.get(box);
      if (cans) cans.push(can);
      else packedIntoOf.set(box, [can]);
    }
  }
  return { kindOf, orderOf, childrenOf, packedIntoOf, roots };
}

/** Every entity in a lot's story: the root, its parent_id descendants, and
 * the cans packed into any box it contains. Deterministic: sorted ids. */
function lotMembers(root: string, gen: Genealogy): string[] {
  const members = new Set<string>([root]);
  const stack: string[] = [root];
  while (stack.length > 0) {
    const cur = stack.pop()!;
    for (const child of gen.childrenOf.get(cur) ?? []) {
      if (!members.has(child)) {
        members.add(child);
        stack.push(child);
      }
    }
    for (const can of gen.packedIntoOf.get(cur) ?? []) {
      if (!members.has(can)) {
        members.add(can);
        stack.push(can);
      }
    }
  }
  return [...members].sort();
}

function mentionsEntity(ev: EventRecord, id: string): boolean {
  const p = ev.payload;
  return (
    p["entity_id"] === id || p["can_id"] === id || p["box_out_id"] === id
  );
}

// --- the trace (Step · In · Out · Details, per DESIGN §4 P8) ---------------------------

type TraceRow = {
  entityId: string;
  kind: string;
  step: string; // the twin's own vocabulary: the step, or "packed"/"shipped"
  inAt: number | null;
  outAt: number | null; // null = the log states no exit — rendered "—", never guessed
  details: string[];
};

/**
 * One entity's process trace as of tMs: the log's mentions of it, folded in
 * log order (append-only = causal). A step row opens at the event that
 * starts the step and closes at the event that ends it — a later step, a
 * pack, a ship, a reject. Still open at t -> out is null, and the table
 * says "—": elapsed vs in-progress is never ambiguous.
 */
function traceFor(
  id: string,
  events: EventRecord[],
  tMs: number,
  gen: Genealogy,
): TraceRow[] {
  const rows: TraceRow[] = [];
  const open = new Map<string, TraceRow>(); // step -> row still open
  const kind = gen.kindOf.get(id) ?? "?";

  const closeAll = (at: number): void => {
    for (const row of open.values()) row.outAt = at;
    open.clear();
  };
  const openRow = (step: string, at: number): TraceRow => {
    const existing = open.get(step);
    if (existing !== undefined) return existing;
    const row: TraceRow = { entityId: id, kind, step, inAt: at, outAt: null, details: [] };
    open.set(step, row);
    rows.push(row);
    return row;
  };

  for (const ev of events) {
    const at = parseAtMs(ev.at);
    if (at > tMs) continue;
    const p = ev.payload;

    // order_shipped names the boxes in a LIST, not in entity_id — the
    // generic mention check would never fire for it.
    const pertains =
      ev.type === "order_shipped"
        ? Array.isArray(p["box_out_ids"]) &&
          (p["box_out_ids"] as unknown[]).some((b) => String(b) === id)
        : mentionsEntity(ev, id);
    if (!pertains) continue;

    switch (ev.type) {
      case "entity_created":
        openRow((p["step"] as string) ?? "?", at);
        break;
      case "entity_step_passed": {
        const step = (p["step"] as string) ?? "?";
        // Every OTHER open step finished when this one started.
        for (const [openStep, row] of open) {
          if (openStep !== step) row.outAt = at;
        }
        openRow(step, at);
        break;
      }
      case "entity_packed": {
        const can = p["can_id"];
        const box = p["box_out_id"];
        if (typeof can === "string" && can === id) {
          // The can's process ended; it is now packed into a box_out.
          closeAll(at);
          const row = openRow("packed", at);
          row.details.push(`→ ${String(box ?? "?")}`);
        } else if (typeof box === "string" && box === id) {
          // The box itself: its packing completes (no self-referencing detail).
          closeAll(at);
          openRow("packed", at);
        }
        break;
      }
      case "order_shipped": {
        closeAll(at);
        const shippedAt =
          p["shipped_at"] !== undefined ? parseAtMs(p["shipped_at"] as string) : at;
        openRow("shipped", shippedAt);
        break;
      }
      case "entity_rejected":
      case "entity_disposed": {
        closeAll(at);
        openRow(ev.type === "entity_rejected" ? "rejected" : "disposed", at);
        break;
      }
      case "entity_reinstated":
        closeAll(at);
        openRow("reinstated", at);
        break;
      case "inspection_recorded": {
        // QC rides the step row it inspected (the payload names the step);
        // measured values + verdict only — no spec band the log never gave.
        const step = (p["step"] as string) ?? "?";
        const gate = String(p["gate"] ?? "?");
        const score = String(p["score_total"] ?? "?");
        const row = open.get(step) ?? openRow(step, at);
        row.details.push(`QC ${gate} · ${score}`);
        break;
      }
      default:
        break;
    }
  }
  return rows;
}

// --- per-order folds (status cards + batches table) -------------------------------------

function orderEntities(orderId: string, gen: Genealogy): string[] {
  const ids: string[] = [];
  for (const [id, order] of gen.orderOf) {
    if (order === orderId) ids.push(id);
  }
  return ids.sort();
}

/** Where the order sits at tMs: zones its on-floor entities occupy, with
 * counts, most-populated first. Empty floor -> "—" (honest, not zero). */
function whereOf(orderId: string, gen: Genealogy, st: ReplayState, tMs: number): string {
  const sim = st.sim;
  if (sim === null) return "—";
  const counts = new Map<string, number>();
  for (const [id, path] of sim.paths) {
    if (gen.orderOf.get(id) !== orderId) continue;
    const zone = zoneAt(path, tMs, sim.ctx);
    if (zone === null) continue;
    counts.set(zone, (counts.get(zone) ?? 0) + 1);
  }
  if (counts.size === 0) return "—";
  return [...counts.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([zone, n]) => `${zone} ${n}`)
    .join(" · ");
}

/** Done fraction: the cans the log actually packed, over the order's qty.
 * null when the log promises no cans (a boxes-only order) — the bar says
 * "—", never 0%. */
function doneOf(
  orderId: string,
  gen: Genealogy,
  events: EventRecord[],
  tMs: number,
  qtyCans: number,
): number | null {
  if (qtyCans <= 0) return null;
  let packed = 0;
  for (const ev of events) {
    if (ev.type !== "entity_packed") continue;
    if (parseAtMs(ev.at) > tMs) continue;
    const can = ev.payload["can_id"];
    if (typeof can !== "string") continue;
    if (gen.orderOf.get(can) === orderId) packed += 1;
  }
  return Math.min(1, packed / qtyCans);
}

/** The WIP-age fold (DESIGN §3.5's second source): the order's oldest unit
 * still on the floor at tMs — entity id + age. null when nothing of the
 * order is on the floor (shipped, or not born yet). */
function oldestWipOf(
  orderId: string,
  gen: Genealogy,
  st: ReplayState,
  tMs: number,
): { entityId: string; ageMs: number } | null {
  const sim = st.sim;
  if (sim === null) return null;
  let best: { entityId: string; ageMs: number } | null = null;
  for (const id of orderEntities(orderId, gen)) {
    const path = sim.paths.get(id);
    if (path === undefined || path.stops.length === 0) continue;
    if (positionAt(path, tMs, sim.ctx) === null) continue; // not on the floor
    const ageMs = tMs - path.stops[0].atMs;
    if (best === null || ageMs > best.ageMs) best = { entityId: id, ageMs };
  }
  return best;
}

// --- the Orders pop-up: status cards + batches-in-work table ------------------------------

const ordersListOpener: PopupOpener = (_args, ctx) => {
  const body = ctx.handle.body();
  body.replaceChildren();

  const st = replay.get();
  if (!st.ready) {
    body.appendChild(el("p", "panel-note", t("orders.notReady")));
    return;
  }
  const tMs = replay.tMs() ?? 0;
  const gen = genealogyOf(st.events, tMs);
  const orders = ordersAt(st.events, tMs);

  if (orders.length === 0) {
    body.appendChild(el("p", "panel-note", t("orders.noOrders")));
    return;
  }

  // --- status cards (§3.4): one per order, click -> its P8 trace.
  body.appendChild(el("div", "popup-section-title", t("orders.cardsTitle")));
  const cards = el("div", "order-cards");
  for (const o of orders) {
    const card = el("button", "order-card");
    card.type = "button";
    const head = el("div", "order-card-head");
    head.appendChild(el("span", `status-badge ${o.status}`, o.status));
    head.appendChild(el("span", "order-card-id", o.order_id));
    card.appendChild(head);
    card.appendChild(el("div", "order-card-row", `${o.customer} · ${o.product}`));
    card.appendChild(
      el(
        "div",
        "order-card-row",
        `${o.qty_cans} ${t("orders.unitCans")} / ${o.qty_boxes} ${t("orders.unitBoxes")}`,
      ),
    );
    card.appendChild(
      el(
        "div",
        "order-card-row order-card-times",
        `${t("orders.placed")} ${hhmm(o.placed_at)} · ${t("orders.shipped")} ${hhmm(o.shipped_at)} · ${t("orders.closed")} ${hhmm(o.closed_at)}`,
      ),
    );
    // The WIP row only while the order is in progress: a shipped order's
    // story is its timestamps, and "oldest WIP" next to "shipped" is noise.
    if (o.status === "placed") {
      const wip = oldestWipOf(o.order_id, gen, st, tMs);
      if (wip !== null) {
        card.appendChild(
          el(
            "div",
            "order-card-row order-card-wip",
            `${t("orders.oldestWip")}: ${wip.entityId} · ${fmtMinutes(wip.ageMs / 60_000)}`,
          ),
        );
      }
    }
    card.title = t("orders.cardTraceHint");
    card.addEventListener("click", () => ctx.openPopup("P8", { orderId: o.order_id }));
    cards.appendChild(card);
  }
  body.appendChild(cards);

  // --- batches-in-work table (§3.5): Batch · Part · Qty · Where · Done · Ready at.
  body.appendChild(el("div", "popup-section-title", t("orders.batchesTitle")));
  const table = el("table", "batches-table");
  const thead = el("thead");
  const hr = el("tr");
  for (const key of [
    "orders.thBatch",
    "orders.thPart",
    "orders.thQty",
    "orders.thWhere",
    "orders.thDone",
    "orders.thReady",
  ]) {
    hr.appendChild(el("th", undefined, t(key)));
  }
  thead.appendChild(hr);
  table.appendChild(thead);

  const tbody = el("tbody");
  for (const o of orders) {
    const tr = el("tr");
    tr.title = o.order_id;
    tr.appendChild(el("td", "batch-id", o.order_id));
    tr.appendChild(el("td", undefined, o.product));
    tr.appendChild(
      el(
        "td",
        undefined,
        `${o.qty_cans} ${t("orders.unitCans")} / ${o.qty_boxes} ${t("orders.unitBoxes")}`,
      ),
    );
    tr.appendChild(el("td", undefined, whereOf(o.order_id, gen, st, tMs)));

    const done = doneOf(o.order_id, gen, st.events, tMs, o.qty_cans);
    const doneCell = el("td", "done-cell");
    if (done === null) {
      doneCell.appendChild(el("span", "done-pct", "—"));
    } else {
      const bar = el("div", "done-bar");
      const fill = el("div", "done-fill");
      fill.style.width = `${Math.round(done * 100)}%`;
      bar.appendChild(fill);
      doneCell.append(bar, el("span", "done-pct", `${Math.round(done * 100)}%`));
    }
    tr.appendChild(doneCell);

    // "Ready at" is the shipped_at the log states — never a predicted ETA.
    tr.appendChild(el("td", undefined, hhmm(o.shipped_at)));
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  body.appendChild(table);
};

// --- P8: traceability (lot cards left, Step/In/Out/Details trace right) ---------------------

const traceOpener: PopupOpener = (args, ctx) => {
  const orderId = argString(args, "orderId");
  const body = ctx.handle.body();
  body.replaceChildren();

  const st = replay.get();
  if (!st.ready) {
    body.appendChild(el("p", "panel-note", t("orders.notReady")));
    return;
  }
  const tMs = replay.tMs() ?? 0;
  const gen = genealogyOf(st.events, tMs);

  let lots = gen.roots;
  if (orderId !== null) {
    lots = lots.filter((id) => gen.orderOf.get(id) === orderId);
    // The title names the order — data, not a label invented here. The
    // icon glyph is already rendered by the pop-up header; don't repeat it.
    const titleEl = ctx.handle.el.querySelector(".popup-title");
    if (titleEl !== null) titleEl.textContent = orderId;
  }

  if (lots.length === 0) {
    body.appendChild(
      el(
        "p",
        "panel-note",
        orderId !== null ? t("orders.p8.noLotsForOrder") : t("orders.p8.noLots"),
      ),
    );
    return;
  }

  const panes = el("div", "p8-panes");
  const lotCol = el("div", "p8-lots");
  const traceCol = el("div", "p8-trace");
  panes.append(lotCol, traceCol);
  body.appendChild(panes);

  // --- left pane: lot cards (scrollable; selected = highlighted) ---
  lotCol.appendChild(el("div", "popup-section-title", t("orders.p8.lotCards")));
  const cardEls = new Map<string, HTMLElement>();

  const renderTrace = (lotId: string): void => {
    for (const [id, card] of cardEls) card.classList.toggle("selected", id === lotId);
    traceCol.replaceChildren();
    traceCol.appendChild(
      el("div", "popup-section-title", `${t("orders.p8.traceTitle")} · ${lotId}`),
    );

    const members = lotMembers(lotId, gen);
    const table = el("table", "trace-table");
    const thead = el("thead");
    const hr = el("tr");
    for (const key of [
      "orders.p8.thStep",
      "orders.p8.thIn",
      "orders.p8.thOut",
      "orders.p8.thDetails",
    ]) {
      hr.appendChild(el("th", undefined, t(key)));
    }
    thead.appendChild(hr);
    table.appendChild(thead);

    const tbody = el("tbody");
    for (const memberId of members) {
      // Entity header row: the id, the kind, the order — ids, never labels.
      const group = el("tr", "trace-group");
      const kind = gen.kindOf.get(memberId) ?? "?";
      const order = gen.orderOf.get(memberId) ?? "—";
      const td = el("td", undefined, `${memberId} · ${kind} · ${order}`);
      td.colSpan = 4;
      group.appendChild(td);
      tbody.appendChild(group);

      for (const row of traceFor(memberId, st.events, tMs, gen)) {
        const tr = el("tr");
        tr.appendChild(el("td", "trace-step", row.step));
        tr.appendChild(el("td", undefined, hhmm(row.inAt)));
        // null outAt = the log states no exit — the em-dash IS the honest answer.
        tr.appendChild(el("td", undefined, hhmm(row.outAt)));
        tr.appendChild(el("td", "trace-details", row.details.join(" · ") || "—"));
        tbody.appendChild(tr);
      }
    }
    table.appendChild(tbody);
    traceCol.appendChild(table);
  };

  for (const lotId of lots) {
    const members = lotMembers(lotId, gen);
    const card = el("button", "lot-card");
    card.type = "button";
    card.appendChild(el("span", "lot-card-id", lotId));
    card.appendChild(
      el(
        "span",
        "lot-card-sub",
        `${gen.kindOf.get(lotId) ?? "?"} · ${members.length} ${t("orders.p8.units")}`,
      ),
    );
    card.addEventListener("click", () => renderTrace(lotId));
    cardEls.set(lotId, card);
    lotCol.appendChild(card);
  }

  renderTrace(lots[0]);
};