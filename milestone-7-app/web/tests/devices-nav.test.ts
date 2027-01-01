// O7 — the devices lane's client home: the nav fold, the layout probe,
// the reading formatter, and the mailbox. All pure; the DOM wiring is
// exercised live in the dev loop (the same convention as the rest of
// the registry).

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  applyLiveDelta,
  buildDevicesNav,
  deviceDisplayName,
  docPlacesProfile,
  fmtReadingValue,
  getDevices,
  onDevicesChange,
  placedDeviceForProfile,
  readoutMetricNames,
  resolvePlacedReading,
  roomDisplayName,
  setDevices,
  templateForDevice,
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
  profile_id: string | null = null,
): PlacedDevice {
  nextItem += 1;
  return {
    placement_id: `00000000-0000-4000-8000-${String(nextItem).padStart(12, "0")}`,
    device_id,
    point: { x: 1, y: 1 },
    profile_id,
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
        template_id: null,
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

test("docPlacesProfile gates the rail's cold tile on placement, not on the lane", () => {
  // The regression (Mike, 2027-01-01): the sim streams cold_store/
  // temp_c whether or not a sensor sits on the floor, and the tile
  // showed a readout with nothing placed. The gate is the placement
  // fold, profile-scoped — a null doc is the boot's honest empty.

  // GIVEN no doc loaded at all:
  assert.equal(docPlacesProfile(null, "cold-store-temp"), false);

  // GIVEN an empty roster doc:
  assert.equal(docPlacesProfile(doc(), "cold-store-temp"), false);

  // GIVEN a placed device of a DIFFERENT profile (the camera, parked
  // in the cold store's room): the tile is about the temperature
  // profile, not the room — still no sensor behind it:
  const camera = doc({
    placed: [placed("SIM-VISION-CAM", "cold_store", {}, "vision-cam")],
  });
  assert.equal(docPlacesProfile(camera, "cold-store-temp"), false);

  // GIVEN a placed device with no profile: named item, no profile —
  // not a cold-store sensor:
  const unprofiled = doc({ placed: [placed("MYSTERY", "cold_store")] });
  assert.equal(docPlacesProfile(unprofiled, "cold-store-temp"), false);

  // GIVEN a placed cold-store sensor (the shape the place write
  // carries — profile_id from the profiles doc): the tile exists:
  const sensor = doc({
    placed: [placed("SIM-COLD-STORE-TEMP", "cold_store", {}, "cold-store-temp")],
  });
  assert.equal(docPlacesProfile(sensor, "cold-store-temp"), true);
});

test("placedDeviceForProfile names the device behind a tile, never guesses one", () => {
  // The tile is profile-scoped; this is the lookup that says WHICH
  // placement's readings it shows. Null doc / no match = null (the
  // honest absence), first placement wins (the dev loop carries one
  // sensor of a kind; the seam for several is named, not guessed).

  assert.equal(placedDeviceForProfile(null, "cold-store-temp"), null);
  assert.equal(placedDeviceForProfile(doc(), "cold-store-temp"), null);

  // GIVEN placements of OTHER profiles (and an unprofiled item):
  const d = doc({
    placed: [
      placed("SIM-VISION-CAM", "cold_store", {}, "vision-cam"),
      placed("MYSTERY", "pack"),
      placed("SIM-WORK-CENTER-VIBRATION", "pack", {}, "work-center-vibration"),
    ],
  });
  assert.equal(placedDeviceForProfile(d, "cold-store-temp"), null);
  assert.equal(placedDeviceForProfile(d, "vision-cam")?.device_id, "SIM-VISION-CAM");

  // GIVEN two placements of ONE profile: the first placement wins —
  // deterministic, stated once here so the tile never wobbles.
  const two = doc({
    placed: [
      placed("SIM-WORK-CENTER-VIBRATION", "pack", {}, "work-center-vibration"),
      placed("SIM-WORK-CENTER-VIBRATION", "cold_store", {}, "work-center-vibration"),
    ],
  });
  assert.equal(
    placedDeviceForProfile(two, "work-center-vibration"),
    two.placed[0],
  );
});

// --- resolvePlacedReading: ONE readout resolution for every surface ------------------------

/** A discovered row — the pool's shape, minimal: the resolver reads
 * device_id and readings, nothing else. ``template_id`` (T5) defaults
 * to the honest null — a claimed template is the test's to say. */
function discovered(
  device_id: string,
  readings: Record<string, { value: unknown; ts: string }> = {},
  template_id: string | null = null,
): DevicesDoc["discovered"][number] {
  return {
    device_id,
    discovered_at: null,
    emitter: "sim-01",
    metrics: [],
    profile: null,
    unbound: [],
    template_id,
    state: "online",
    last_seen: null,
    readings,
  };
}

test("resolvePlacedReading prefers the discovered row — the store's latest", () => {
  // GIVEN a placement whose fold carries an OLD reading and a discovered
  // row whose lane carries a NEWER one:
  const sensor = placed(
    "SIM-VIB-01",
    "pack",
    { vib_ms: { value: 1.0, ts: "2027-01-01T12:00:00Z", inputs_used: [{ line: 42 }] } },
    "work-center-vibration",
  );
  const d = doc({
    placed: [sensor],
    discovered: [
      discovered("SIM-VIB-01", { vib_ms: { value: 4.2, ts: "2027-01-01T12:00:02Z" } }),
    ],
  });

  // THEN the lane's reading wins — and it states NO citation (the hub's
  // deltas carry no inputs_used vocabulary; the clock alone tells):
  assert.deepEqual(resolvePlacedReading(d, sensor, "vib_ms"), {
    value: 4.2,
    ts: "2027-01-01T12:00:02Z",
    inputs_used: [],
  });
});

test("resolvePlacedReading falls back to the fold when the lane is silent", () => {
  // GIVEN a placement whose fold carries a reading, and NO discovered row:
  const sensor = placed(
    "TMP-01",
    "cold_store",
    { temp_c: { value: 3.5, ts: "2027-01-01T12:00:00Z", inputs_used: [{ line: 7 }] } },
    "cold-store-temp",
  );
  const d = doc({ placed: [sensor], discovered: [] });

  // THEN the fold's reading rides — WITH its canonical-line citation:
  assert.deepEqual(resolvePlacedReading(d, sensor, "temp_c"), {
    value: 3.5,
    ts: "2027-01-01T12:00:00Z",
    inputs_used: [{ line: 7 }],
  });
});

test("resolvePlacedReading is undefined when no lane ever carried the metric", () => {
  // GIVEN a placement with no readings and no discovered row:
  const sensor = placed("TMP-01", "cold_store", {}, "cold-store-temp");
  const d = doc({ placed: [sensor] });

  // THEN the resolver says undefined — a missing reading is NOT a zero:
  assert.equal(resolvePlacedReading(d, sensor, "temp_c"), undefined);
});

test("a delta landing in the mailbox is what the resolver then shows", () => {
  // The regression proof for the device-details gap (2027-01-01): the
  // fold NEVER carries a vibration reading (the event lane does not
  // carry that metric), and the details modal used to read the fold
  // alone — "no reading yet" while the sim streamed. The resolver reads
  // the mailbox, and the mailbox is where the hub's deltas land.
  setDevices(null);
  try {
    const sensor = placed(
      "SIM-VIB-01",
      "pack",
      {},
      "work-center-vibration",
    );
    setDevices(doc({ placed: [sensor], discovered: [discovered("SIM-VIB-01")] }));
    const device = getDevices()!.placed[0]!;

    // GIVEN the device online and observed by no lane yet:
    assert.equal(
      resolvePlacedReading(getDevices()!, device, "vib_ms"),
      undefined,
    );

    // WHEN the hub's reading delta lands:
    applyLiveDelta({
      kind: "reading",
      device_id: "SIM-VIB-01",
      metric: "vib_ms",
      value: 4.2,
      ts: "2027-01-01T12:00:02Z",
    });

    // THEN the very next resolution carries it — no refetch needed:
    assert.deepEqual(resolvePlacedReading(getDevices()!, device, "vib_ms"), {
      value: 4.2,
      ts: "2027-01-01T12:00:02Z",
      inputs_used: [],
    });
  } finally {
    setDevices(null);
  }
});

// --- T5: the template resolution rule (templateForDevice) -------------------
// ONE rule, every surface (the rail tile, the details modal): the
// device's OWN validated binding first — the discovered row's
// template_id, checked against the registry before the device existed
// anywhere — the placement's profile as the fallback. Identity is its
// template; a change is a human decision, and the surface never makes
// one on a wire message's authority.

test("a bound device renders through its OWN template — profile second", () => {
  // GIVEN a device whose NBIRTH claimed the pressure template, placed
  // under a profile the registry ALSO knows (cold-store-temp):
  const bound = doc({
    discovered: [discovered("SIM-PRESSURE-HEADER", {}, "pressure")],
  });

  // WHEN the surface resolves its template — with a profile on offer:
  const template = templateForDevice(bound, "SIM-PRESSURE-HEADER",
                                     "cold-store-temp");

  // THEN the device's own binding answers (the pressure template —
  // gauge, bar), NOT the profile's temperature template: identity is
  // its template, and the profile never outvotes what the device said
  // it is.
  assert.equal(template?.template_id, "pressure");
  assert.equal(template?.readout, "gauge");
  assert.equal(template?.metrics[0]?.unit, "bar");
});

test("a hintless device falls through to the profile's template", () => {
  // GIVEN a device born without a template hint (template_id null) —
  // the seeded three's shape:
  const hintless = doc({
    discovered: [discovered("SIM-COLD-STORE-TEMP")],
  });

  // WHEN the surface resolves its template through its profile:
  const template = templateForDevice(hintless, "SIM-COLD-STORE-TEMP",
                                     "cold-store-temp");

  // THEN the profile's template answers — byte-identical to the
  // pre-T5 resolution (the seeded devices never claimed a template).
  assert.equal(template?.template_id, "temperature");
});

test("a claimed template the registry does not know is undefined — never a guess", () => {
  // GIVEN a device whose row carries a template_id the registry has
  // never heard of (impossible through the wire — the bridge validates
  // the hint before onboarding — but the surface stays honest about
  // what it cannot resolve):
  const bogus = doc({
    discovered: [discovered("SIM-GHOST", {}, "pressure-2")],
  });

  // WHEN the surface resolves its template — with a profile on offer
  // that WOULD resolve:
  const template = templateForDevice(bogus, "SIM-GHOST",
                                     "cold-store-temp");

  // THEN the answer is undefined — the claimed template's absence
  // names itself, and the profile's vocabulary is never a silent
  // stand-in for an identity the device claimed and the registry
  // refused to confirm.
  assert.equal(template, undefined);
});

test("no doc, or an unknown device, still answers through the profile", () => {
  // The registry is static — a profile's template resolves with or
  // without a doc (the rail tile resolves it before any device is
  // placed). An unknown device id behaves the same way: the profile
  // is the only word on offer.
  assert.equal(templateForDevice(null, "SIM-X", "cold-store-temp")
                 ?.template_id, "temperature");
  assert.equal(templateForDevice(doc(), "SIM-NOWHERE", "cold-store-temp")
                 ?.template_id, "temperature");
  assert.equal(templateForDevice(doc(), "SIM-X", null), undefined);
  assert.equal(templateForDevice(doc(), null, null), undefined);
});

// --- T5: the readout vocabulary (readoutMetricNames) ---------------------------
// The popup's metric list, through the ONE rule: the profile's readouts
// when the placement carries one, the device's TEMPLATE's metrics when
// it claimed a template but no profile (pressure), the placement's own
// readings otherwise. The pre-T5 fallback — the placement's readings —
// is EMPTY for a profile-less device (no profile → no telemetry join),
// so without the template branch the surface would name "no metrics"
// for a device the registry fully describes.

test("a template-bound device with no profile renders its template's metrics", () => {
  // GIVEN a pressure header — NBIRTH claimed the template, the
  // placement carries NO profile (pressure has none), so the fold's
  // placed record carries no readings to answer for:
  const header = placed("SIM-PRESSURE-HEADER", "cut", {}, null);
  const bound = doc({
    discovered: [discovered("SIM-PRESSURE-HEADER", {}, "pressure")],
    placed: [header],
  });

  // WHEN the readout vocabulary resolves:
  const metrics = readoutMetricNames(bound, header);

  // THEN the template's metrics answer — the registry's word on what
  // the device is, unit and all:
  assert.deepEqual(metrics, ["pressure"]);
});

test("a profiled placement's vocabulary stays profile-driven even when the device claimed another template", () => {
  // GIVEN a pressure header placed under the cold-store-temp profile
  // (the registry knows both — the placement's profile is a human's
  // binding choice, and it stays the vocabulary):
  const header = placed("SIM-PRESSURE-HEADER", "cut", {},
                        "cold-store-temp");
  const dual = doc({
    discovered: [discovered("SIM-PRESSURE-HEADER", {}, "pressure")],
    placed: [header],
    profiles: [{
      id: "cold-store-temp",
      name: "Cold store temperature",
      readouts: [{ metric: "temp_c", primitive: "sparkline", unit: "°C" }],
      controls: [],
    }],
  });

  // WHEN the vocabulary resolves:
  const metrics = readoutMetricNames(dual, header);

  // THEN the PROFILE's readouts answer — NOT the device's own
  // template's metrics. The seeded devices render byte-identically to
  // pre-T5, and a placement's profile is never outvoted by the
  // registry's identity of the device.
  assert.deepEqual(metrics, ["temp_c"]);
});

test("a template-less device with no profile answers its own readings — never a guess", () => {
  // GIVEN a generic device: no profile, no template claim (the honest
  // null), and a reading on its own placement record:
  const orphan = placed(
    "SIM-GENERIC", "pack",
    { generic_flow: { value: 3, ts: "2027-01-01T12:00:00Z",
                      inputs_used: [{ line: 42 }] } },
    null);
  const bare = doc({
    discovered: [discovered("SIM-GENERIC")],
    placed: [orphan],
  });

  // THEN the placement's own readings are the vocabulary — the only
  // word on offer. An empty record answers empty: the caller names it
  // as such, and nothing is fabricated from nothing.
  assert.deepEqual(readoutMetricNames(bare, orphan), ["generic_flow"]);
  assert.deepEqual(
    readoutMetricNames(bare, placed("SIM-VOID", "pack", {}, null)), []);
});