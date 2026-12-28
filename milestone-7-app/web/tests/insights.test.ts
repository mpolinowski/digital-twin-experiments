// O5 — the insights package's pure model: the ADVISORY recs fold (the
// live log's emergency_stock_set signals in, m5-shaped recs out) and the
// scope mailbox (the floor's pick seam writes, the AI panel reads).
//
// The ask wire itself (POST /v1/ask, grounding, citation validation) is
// the GATEWAY's contract — pinned in milestone-6-app/tests/test_o5.py.
// This file pins what the web surface contributes on top of it.

import { test } from "node:test";
import assert from "node:assert/strict";

import type { EventRecord } from "../src/packages/floor/log.ts";
import { buildRecs } from "../src/packages/insights/recs.ts";
import {
  clearScope,
  getScope,
  onScopeChange,
  setScope,
} from "../src/scope.ts";

// --- fixtures -----------------------------------------------------------------

function stockSet(
  eventId: string,
  stage: string,
  qty: unknown = 6,
  certifiedAt: unknown = "2026-12-24T22:00:00",
): EventRecord {
  return {
    at: "2026-12-25T06:00:00",
    event_id: eventId,
    type: "emergency_stock_set",
    payload: { stage, qty, certified_at: certifiedAt },
  };
}

// --- the recs fold ---------------------------------------------------------------

test("buildRecs turns each stock signal into an ADVISORY rec with its evidence", () => {
  const events = [
    stockSet("EV-000001", "pineapple"),
    stockSet("EV-000002", "can"),
  ];

  const recs = buildRecs(events);

  assert.equal(recs.length, 2);
  assert.equal(recs[0]!.recommendation_id, "ADV-000001"); // m5's id vocabulary
  assert.equal(recs[1]!.recommendation_id, "ADV-000002");
  assert.equal(recs[0]!.status, "ADVISORY"); // advice, never an order
  assert.equal(recs[0]!.rule, "emergency_stock_set"); // the seed rule, as data
  assert.equal(recs[0]!.subject, "pineapple");
  assert.equal(recs[0]!.qty, 6);
  assert.equal(recs[0]!.certified_at, "2026-12-24T22:00:00");
  assert.deepEqual(recs[0]!.evidence, ["EV-000001"]); // the exact event ids
});

test("buildRecs ignores events that are not stock signals", () => {
  const events: EventRecord[] = [
    {
      at: "2026-12-25T08:00:00",
      event_id: "EV-000001",
      type: "inspection_recorded",
      payload: { model: "cv_quality", gate: "pass" },
    },
    stockSet("EV-000002", "can"),
  ];

  const recs = buildRecs(events);

  assert.equal(recs.length, 1);
  assert.equal(recs[0]!.recommendation_id, "ADV-000001"); // ids stay dense
});

test("buildRecs skips a signal without a stage — no guess, no advice", () => {
  const events = [stockSet("EV-000001", "")];

  assert.deepEqual(buildRecs(events), []);
});

test("buildRecs passes holes through as null, never as zeros", () => {
  const events = [stockSet("EV-000001", "can", null, null)];

  const rec = buildRecs(events)[0]!;

  assert.equal(rec.qty, null);
  assert.equal(rec.certified_at, null);
});

// --- the scope mailbox ------------------------------------------------------------

test("the scope mailbox notifies readers on change and not on no-ops", () => {
  clearScope();
  const seen: Array<string | null> = [];
  const unsub = onScopeChange((id) => seen.push(id));

  setScope("PIN-001");
  setScope("PIN-001"); // the same id: a no-op click notifies nobody
  setScope("CAN-001");

  unsub();
  setScope(null); // unsubscribed: the writer moves, this reader does not

  assert.deepEqual(seen, ["PIN-001", "CAN-001"]);
  assert.equal(getScope(), null);
  clearScope();
});

test("the scope starts empty — nothing is scoped before the first pick", () => {
  clearScope();
  assert.equal(getScope(), null);
});