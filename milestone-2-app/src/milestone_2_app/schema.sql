-- milestone-2-app schema — Food Processing Plant digital shadow.
--
-- SQL is the store of record; events.jsonl is the canonical replay source.
-- Every business row carries `event_id`: the event that created it, so the
-- two tiers can never drift apart silently (motion honesty, applied to data).
-- Lifecycle status columns (orders.status, invoices.verified_at, ...) track
-- state but never erase history — the log does that.
--
-- Timestamps: TEXT holding ISO 8601. Committed logs predate the tz-aware
-- shift clock and carry NAIVE stamps; the convention is naive = UTC, never
-- local time. New logs are tz-aware UTC (+00:00) throughout — process,
-- watchdog and MCP alike. Every consumer (motion.parse_ts, the TS viewers)
-- normalizes both to one naive-UTC clock; do not compare raw strings.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS orders (
    order_id    TEXT PRIMARY KEY,
    customer    TEXT NOT NULL,
    product     TEXT NOT NULL,
    qty_cans    INTEGER NOT NULL,
    qty_boxes   INTEGER NOT NULL,
    placed_at   TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open',
    event_id    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS purchase_orders (
    po_id          TEXT PRIMARY KEY,
    order_id       TEXT NOT NULL REFERENCES orders(order_id),
    farm           TEXT NOT NULL,
    qty_boxes      INTEGER NOT NULL,
    qty_pineapples INTEGER NOT NULL,
    placed_at      TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'open',
    event_id       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invoices (
    invoice_id   TEXT PRIMARY KEY,
    kind         TEXT NOT NULL,             -- purchase | sales | farm_bill
    ref_id       TEXT NOT NULL,             -- po_id | order_id
    amount_cents INTEGER NOT NULL,
    issued_at    TEXT NOT NULL,
    ocr_source   TEXT,                      -- synthetic document ref (demo)
    verified_at  TEXT,
    status       TEXT NOT NULL DEFAULT 'issued',
    event_id     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deliveries (
    delivery_id      TEXT PRIMARY KEY,
    po_id            TEXT NOT NULL REFERENCES purchase_orders(po_id),
    truck_plate      TEXT NOT NULL,
    driver_name      TEXT NOT NULL,
    driver_photo_ref TEXT,                  -- synthetic photo ref
    arrived_at       TEXT NOT NULL,
    verified_at      TEXT,
    status           TEXT NOT NULL DEFAULT 'in_transit',
    event_id         TEXT NOT NULL
);

-- Lineage tree. box_in -> pineapple -> can -> box_out. Every row carries the
-- order it belongs to. `origin` distinguishes the initial lot from spares
-- pulled from emergency storage (M2). `packed_into` links a can to its box.
CREATE TABLE IF NOT EXISTS entities (
    entity_id    TEXT PRIMARY KEY,
    kind         TEXT NOT NULL,             -- box_in | pineapple | can | box_out
    order_id     TEXT NOT NULL REFERENCES orders(order_id),
    parent_id    TEXT,                      -- upward lineage
    packed_into  TEXT,                      -- can -> box_out, set at packing
    origin       TEXT NOT NULL DEFAULT 'initial',   -- initial | emergency_draw
    current_step TEXT,
    status       TEXT NOT NULL DEFAULT 'in_progress',  -- in_progress | passed | rejected | shipped | disposed
    created_at   TEXT NOT NULL,
    event_id     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inspections (
    inspection_id    TEXT PRIMARY KEY,
    entity_id        TEXT NOT NULL REFERENCES entities(entity_id),
    step             TEXT NOT NULL,
    model            TEXT NOT NULL,         -- cv_quality | cv_cut | cv_label | cv_box | ocr | weight | plate | face
    scores_json      TEXT,
    score_total      REAL,
    gate             TEXT,                  -- pass | conditional | fail
    decision         TEXT,                  -- auto | human | override
    reason_codes_json TEXT,
    inspected_at     TEXT NOT NULL,
    event_id         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS counts (
    step       TEXT NOT NULL,
    order_id   TEXT NOT NULL,
    expected   INTEGER NOT NULL,
    counted    INTEGER NOT NULL,
    delta      INTEGER NOT NULL,
    checked_at TEXT NOT NULL,
    event_id   TEXT NOT NULL,
    PRIMARY KEY (step, order_id)
);

CREATE TABLE IF NOT EXISTS disposals (
    disposal_id  TEXT PRIMARY KEY,
    entity_id    TEXT NOT NULL REFERENCES entities(entity_id),
    reason       TEXT NOT NULL,
    disposition  TEXT NOT NULL,             -- garbage | rework | quarantine | emergency_return
    recorded_at  TEXT NOT NULL,
    event_id     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS escalations (
    escalation_id TEXT PRIMARY KEY,
    entity_id     TEXT,
    step          TEXT,
    severity      TEXT NOT NULL,
    opened_at     TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'open',   -- open | investigating | resolved
    resolution    TEXT,
    resolved_by   TEXT,                          -- agent | human
    resolved_at   TEXT,
    -- Watchdog escalations link the sidecar finding they report (M3), so a
    -- human resolution closes both rows together; process escalations keep
    -- NULL (their evidence lives in the log).
    finding_id    TEXT,
    event_id      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS telemetry (
    ts       TEXT NOT NULL,
    zone     TEXT NOT NULL,
    metric   TEXT NOT NULL,                 -- temp_c | humidity
    value    REAL NOT NULL,
    event_id TEXT NOT NULL
);

-- Pre-certified spare pool (M2). `emergency_stock` holds the current quantity
-- per stage; `emergency_movements` is the audit trail of every draw, return
-- and reorder. Pool identity must hold at all times:
--   qty = seeded_stock - draw + return + reorder_in
-- A garbage adjudication disposes of a caught LINE item — it is never a pool
-- movement, so it deliberately does not appear in this identity (the pool
-- already paid out at draw time). See quality.pool_identity.
CREATE TABLE IF NOT EXISTS emergency_stock (
    stage        TEXT PRIMARY KEY,          -- pineapple | can | box
    qty          INTEGER NOT NULL DEFAULT 0,
    certified_at TEXT,
    event_id     TEXT
);

CREATE TABLE IF NOT EXISTS emergency_movements (
    movement_id TEXT PRIMARY KEY,
    stage       TEXT NOT NULL,
    kind        TEXT NOT NULL,              -- draw | return | reorder_in
    qty         INTEGER NOT NULL DEFAULT 1, -- ledger amount for this movement
    order_id    TEXT,
    entity_id   TEXT,
    moved_at    TEXT NOT NULL,
    event_id    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payments (
    payment_id   TEXT PRIMARY KEY,
    direction    TEXT NOT NULL,             -- pay_farm | receive_customer
    ref_id       TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    due_at       TEXT,
    settled_at   TEXT,
    matched      INTEGER NOT NULL DEFAULT 0,
    event_id     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS findings (
    finding_id    TEXT PRIMARY KEY,
    source        TEXT NOT NULL,            -- process | watchdog | agent | injection
    sentence      TEXT NOT NULL,            -- prepared sentence for the agent
    evidence_json TEXT,
    reported_at   TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'open',   -- open | resolved
    -- Resolution lifecycle (M3): a finding closes via the finding_resolved
    -- event path (human decision through resolve_escalation), so who/when
    -- live in SQL while the log keeps the history.
    resolution    TEXT,
    resolved_by   TEXT,                          -- agent | human
    resolved_at   TEXT,
    -- The event that created this finding. Process findings cite their
    -- finding_reported event; watchdog/agent findings are mirrored from the
    -- findings sidecar (findings.jsonl) and cite their evidence events in
    -- evidence_json instead -- the sidecar is the agent's only write path,
    -- it never appends to the canonical log. NULL = sidecar-mirrored row.
    event_id      TEXT
);

-- Projection horizon: the last event sequence the projection has committed.
-- emit() stamps it in the SAME transaction as the projector, so it advances
-- on EVERY event — including lifecycle UPDATEs (escalation_resolved,
-- entity_step_passed, cycle_closed, ...) that stamp no event_id on any row,
-- which is why MAX(event_id) across tables cannot measure the horizon.
-- Store._reconcile compares it against the canonical log's max on open:
-- behind = a crash between log write and projection commit (rebuild loudly);
-- ahead  = the log was truncated or swapped (refuse to open). A database
-- predating this table simply has no horizon row; divergence detection
-- begins with its first emit, which stamps one.
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
