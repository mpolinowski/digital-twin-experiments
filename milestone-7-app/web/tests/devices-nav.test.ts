// O7 — the devices lane's client home: the nav fold, the layout probe,
// the reading formatter, and the mailbox. All pure; the DOM wiring is
// exercised live in the dev loop (the same convention as the rest of
// the registry).

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  buildDevicesNav,
  deviceDisplayName,
  fmtReadingValue,
  getDevices,
  onDevicesChange,
  roomDisplayName,
  setDevices,
  toRoomLabels,
  type DevicesDoc,
} from "../src/devices.ts";
import type { PlacedDevice } from "../src/api/client.ts";

// --- fixtures ---------------------------------------------------------------------------

// Deterministic, unique item identities — the nav fold only carries them
// through; the UUID shape keeps the fixtures honest about what the edge
// mints (Mike's ruling: identity is the placement, not the device).
let nextItem = 0;

function placed(
  device_id: string,
  room: string | null,
  readings: PlacedDevice["readings"] = {},
): PlacedDevice {
  nextItem += 1;
  return {
    placement_id: `00000000-0000-4000-8000-${String(nextItem).padStart(12, "0")}`,
    device_id,
    point: { x: 1, y: 1 },
    profile_id: null,
    config: null,
    version: 1,
    room,
    grid_aligned: true,
    inputs_used: [],
    readings,
  };
}

function doc(overrides: Partial<DevicesDoc> = {}): DevicesDoc {
  return {
    discovered: [],
    placed: [],
    profiles: [],
    users: [],
    notifications: null,
    levels: ["viewer", "operator", "engineer"],
    bindable_subjects: ["ops"],
    users_version: 1,
    names: { rooms: {}, devices: {} },
    names_version: 1,
    snap_grid_m: 0.25,
    notes: { writes: "w", discovered: "d" },
    ...overrides,
  };
}

const ROOMS = [
  { id: "cold_store", label: "Cold store" },
  { id: "pack", label: "Packing" },
];

// --- buildDevicesNav ---------------------------------------------------------------------

test("placed devices group under their DERIVED room, in layout order", () => {
  const model = buildDevicesNav(
    doc({
      placed: [
        placed("TMP-02", "pack"),
        placed("TMP-01", "cold_store"),
        placed("TMP-03", "cold_store"),
      ],
    }),
    ROOMS,
  );
  // Room order comes from the layout, not from the placements fold:
  assert.deepEqual(
    model.rooms.map((r) => r.roomId),
    ["cold_store", "pack"],
  );
  assert.equal(model.rooms[0]?.label, "Cold store");
  // Sensors sort by device id — a stable tree, not a fold-order accident:
  assert.deepEqual(
    model.rooms[0]?.sensors.map((s) => s.device_id),
    ["TMP-01", "TMP-03"],
  );
  assert.deepEqual(
    model.rooms[1]?.sensors.map((s) => s.device_id),
    ["TMP-02"],
  );
  assert.deepEqual(model.unassigned, []);
});

test("a room with no sensors still renders — an empty room is a fact", () => {
  const model = buildDevicesNav(doc({ placed: [placed("TMP-01", "cold_store")] }), ROOMS);
  assert.equal(model.rooms.length, 2);
  assert.deepEqual(model.rooms[1]?.sensors, []);
});

test("a placed device with no derived room lands in unassigned — named, not hidden", () => {
  const model = buildDevicesNav(
    doc({ placed: [placed("TMP-01", null), placed("TMP-02", "cold_store")] }),
    ROOMS,
  );
  assert.deepEqual(
    model.unassigned.map((s) => s.device_id),
    ["TMP-01"],
  );
  assert.deepEqual(
    model.rooms[0]?.sensors.map((s) => s.device_id),
    ["TMP-02"],
  );
});

test("a device whose room is not in the layout is unassigned — the layout shrank", () => {
  const model = buildDevicesNav(
    doc({ placed: [placed("TMP-01", "gone_room")] }),
    ROOMS,
  );
  assert.deepEqual(
    model.unassigned.map((s) => s.device_id),
    ["TMP-01"],
  );
});

test("no layout at all: every placed device is unassigned, no rooms render", () => {
  const model = buildDevicesNav(
    doc({ placed: [placed("TMP-01", "cold_store"), placed("TMP-02", null)] }),
    null,
  );
  assert.deepEqual(model.rooms, []);
  assert.deepEqual(
    model.unassigned.map((s) => s.device_id),
    ["TMP-01", "TMP-02"],
  );
});

test("discovered devices ride the model for the add-device dialogue", () => {
  const withDiscovery = doc({
    discovered: [
      {
        device_id: "TMP-09",
        discovered_at: "2026-12-29T08:00:00+00:00",
        emitter: "m4-devices",
        metrics: [],
        profile: null,
        unbound: ["temp_c"],
        state: "unknown",
        last_seen: null,
        readings: {},
      },
    ],
  });
  const model = buildDevicesNav(withDiscovery, ROOMS);
  // Discovered devices are NOT sidebar rows — they ride for the
  // dialogue, which inverts them newest-on-top.
  assert.equal(model.discovered.length, 1);
  assert.equal(model.discovered[0]?.device_id, "TMP-09");
  assert.deepEqual(model.rooms[0]?.sensors, []);
});

// --- toRoomLabels -------------------------------------------------------------------------

test("toRoomLabels probes a layout body down to id + label", () => {
  const raw = {
    zones: [],
    floor: {
      rooms: [
        { id: "cold_store", label: "Cold store", x0: 0, y0: 0, x1: 1, y1: 1 },
        { id: "pack", label: "Packing" },
      ],
    },
  };
  assert.deepEqual(toRoomLabels(raw), ROOMS);
});

test("toRoomLabels is honest about garbage — null, never a throw", () => {
  assert.equal(toRoomLabels(null), null);
  assert.equal(toRoomLabels({}), null);
  assert.equal(toRoomLabels({ floor: {} }), null);
  assert.equal(toRoomLabels({ floor: { rooms: "nope" } }), null);
  // Malformed rooms are skipped, not back-filled:
  assert.deepEqual(
    toRoomLabels({
      floor: {
        rooms: [
          { id: "ok", label: "Ok" },
          { id: 42, label: "bad id" },
          { id: "no-label" },
          "a string",
        ],
      },
    }),
    [{ id: "ok", label: "Ok" }],
  );
});

// --- fmtReadingValue ------------------------------------------------------------------------

test("fmtReadingValue trims numbers and rides strings and booleans as-is", () => {
  assert.equal(fmtReadingValue(42), "42");
  assert.equal(fmtReadingValue(4.25), "4.25");
  assert.equal(fmtReadingValue(4.2567), "4.26");
  assert.equal(fmtReadingValue("running"), "running");
  assert.equal(fmtReadingValue(true), "true");
  assert.equal(fmtReadingValue(false), "false");
});

test("fmtReadingValue's dash is honest — missing, unrenderable, never zero", () => {
  assert.equal(fmtReadingValue(null), "–");
  assert.equal(fmtReadingValue(undefined), "–");
  assert.equal(fmtReadingValue(""), "–");
  assert.equal(fmtReadingValue(Number.NaN), "–");
  assert.equal(fmtReadingValue(Number.POSITIVE_INFINITY), "–");
  assert.equal(fmtReadingValue({ bytes: [1, 2] }), "–");
});

// --- the mailbox ------------------------------------------------------------------------------

test("the mailbox installs, reads, and notifies — one writer, many readers", () => {
  setDevices(null);
  assert.equal(getDevices(), null);
  const seen: (DevicesDoc | null)[] = [];
  const off = onDevicesChange(() => seen.push(getDevices()));
  try {
    const d = doc();
    setDevices(d);
    assert.equal(getDevices(), d);
    assert.equal(seen.length, 1);
    setDevices(null); // the boot's error path: quiet, never stale
    assert.equal(getDevices(), null);
    assert.equal(seen.length, 2);
  } finally {
    off();
    setDevices(null);
  }
  assert.equal(seen.length, 2); // unsubscribed: the teardown is real
});

// --- display names (O7 #11): the override-first chain -------------------------------------

test("roomDisplayName prefers the override over the layout label", () => {
  const d = doc({
    names: { rooms: { r1: "Lab" }, devices: {} },
    names_version: 2,
  });
  assert.equal(roomDisplayName(d, "r1", "Room One"), "Lab");
});

test("roomDisplayName falls back to the layout label when nothing is named", () => {
  assert.equal(roomDisplayName(doc(), "r1", "Room One"), "Room One");
});

test("deviceDisplayName prefers the override over the announced id", () => {
  const p = placed("TEMP-01", "r1");
  const d = doc({
    names: { rooms: {}, devices: { [p.placement_id]: "Oven probe" } },
    names_version: 3,
  });
  assert.equal(deviceDisplayName(d, p), "Oven probe");
});

test("deviceDisplayName keys by placement UUID — two placements of one device carry separate names", () => {
  // Mike's ruling: the floor item is the placement. A name dies with
  // its item; re-placing the same device mints a NEW item, and the old
  // name never follows.
  const a = placed("TEMP-01", "r1");
  const b = placed("TEMP-01", "r2");
  const d = doc({
    names: { rooms: {}, devices: { [a.placement_id]: "Named one" } },
    names_version: 4,
  });
  assert.equal(deviceDisplayName(d, a), "Named one");
  assert.equal(deviceDisplayName(d, b), "TEMP-01");
});

test("an empty override is no override — the resolver does not take the edge's validation on faith", () => {
  const p = placed("TEMP-01", "r1");
  const d = doc({
    names: { rooms: {}, devices: { [p.placement_id]: "" } },
    names_version: 5,
  });
  assert.equal(deviceDisplayName(d, p), "TEMP-01");
  const r = doc({
    names: { rooms: { r1: "" }, devices: {} },
    names_version: 6,
  });
  assert.equal(roomDisplayName(r, "r1", "Room One"), "Room One");
});