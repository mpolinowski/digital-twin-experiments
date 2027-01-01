// The devices lane (O7) — the /v1/devices doc's home on the client.
//
// Two responsibilities, both pure:
//
//   1. The mailbox. main.ts is the writer of the FOLD (the load
//      Promise.all and the post-write refetch — whole-doc,
//      authoritative); api/live.ts is the writer of the LIFECYCLE
//      DELTAS (the hub's now — birth/death/reading, lifecycle fields
//      only; see the delta section below). The floor package and the
//      devices pop-ups read through it. One doc, one set of bytes —
//      packages cannot drift from each other because there is nothing
//      to drift from, and the two write paths cannot drift either:
//      the store is the durable truth both converge on. No DOM, no
//      fetching in here; this module is a mailbox, and main.ts's
//      wiring is what puts the writer and the readers on the same
//      singleton.
//
//   2. The nav fold. buildDevicesNav groups the placed lane by the room
//      the BACKEND derived (the placements fold already did the
//      containment math — the sidebar never re-derives it, that would be
//      two sources of truth for one fact). The room ORDER and LABELS
//      come from the layout document; membership comes from the devices
//      doc. A placed device whose room is null — or whose layout failed
//      to load, so no containment answer exists — lands in `unassigned`:
//      named, never hidden. Discovered-but-unplaced devices ride along
//      for the add-device dialogue; they are NOT sidebar rows (a device
//      that is not placed has no position on the floor to point at).
//      Display names (#11) ride the same doc: every surface resolves
//      through roomDisplayName/deviceDisplayName below — override first,
//      fallback second, nothing re-derived.

import type { DevicesResponse, PlacedDevice } from "./api/client.ts";
import {
  templateForId,
  templateForProfile,
  type DeviceTemplate,
} from "./device-templates.ts";

export type DevicesDoc = DevicesResponse["devices"];

/** The template a device renders through — the ONE rule every surface
 * consumes (T5's identity-first discipline): the device's OWN validated
 * binding first (the discovered row's template_id — what NBIRTH
 * claimed, the bridge checked against the registry before the device
 * existed anywhere), the placement's profile as the fallback for
 * devices that never claimed a template (the seeded three). A claimed
 * template the registry does not know answers undefined — never a
 * guess, never a silent fall-through to the profile's vocabulary. */
export function templateForDevice(
  doc: DevicesDoc | null,
  deviceId: string | null,
  profileId: string | null,
): DeviceTemplate | undefined {
  const row = doc !== null && deviceId !== null
    ? doc.discovered.find((d) => d.device_id === deviceId)
    : undefined;
  if (row !== undefined && row.template_id !== null) {
    return templateForId(row.template_id);
  }
  return profileId !== null ? templateForProfile(profileId) : undefined;
}

/** The readout vocabulary a placed device renders (T5) — the ONE rule
 * the P10 popup (and any future readout surface) consumes. A
 * placement's profile answers when it carries one: the seeded devices
 * render byte-identically to pre-T5, because the template covers the
 * profile's metrics (the parity tests pin that). A device that claimed
 * a template but never a placement profile (pressure) renders through
 * its TEMPLATE's metrics — the registry's word on what it is, unit and
 * range and all. A device that claimed neither answers the placement
 * record's own readings — honest, and usually empty, which the caller
 * names as such; nothing is ever fabricated from nothing. */
export function readoutMetricNames(
  doc: DevicesDoc | null,
  device: PlacedDevice,
): string[] {
  const profile = doc !== null && device.profile_id !== null
    ? doc.profiles.find((p) => p.id === device.profile_id)
    : undefined;
  if (profile !== undefined) {
    return profile.readouts.map((r) => r.metric);
  }
  const template = templateForDevice(doc, device.device_id,
                                     device.profile_id);
  if (template !== undefined) {
    return template.metrics.map((m) => m.id);
  }
  return Object.keys(device.readings);
}

/** The sidebar's minimal room shape — id + label, nothing else. The
 * floor package validates the FULL layout for the scene; the nav only
 * needs to name rooms and order them. */
export interface RoomLabel {
  id: string;
  label: string;
}

/** Probe a raw /v1/layout body down to the sidebar's room list. Pure:
 * a malformed body is an honest null (the sidebar says so), never a
 * throw — the floor's own fetch validates the full layout where it
 * matters. Garbage rooms are skipped, not back-filled. */
export function toRoomLabels(raw: unknown): RoomLabel[] | null {
  if (typeof raw !== "object" || raw === null) return null;
  const floor = (raw as { floor?: unknown }).floor;
  if (typeof floor !== "object" || floor === null) return null;
  const rooms = (floor as { rooms?: unknown }).rooms;
  if (!Array.isArray(rooms)) return null;
  const out: RoomLabel[] = [];
  for (const r of rooms as unknown[]) {
    if (typeof r !== "object" || r === null) continue;
    const id = (r as { id?: unknown }).id;
    const label = (r as { label?: unknown }).label;
    if (typeof id !== "string" || typeof label !== "string") continue;
    out.push({ id, label });
  }
  return out;
}

// --- display helpers ------------------------------------------------------------------

/** One reading's display value — honest about the type it carries.
 * Numbers trim (42 not 42.00; 4.25 stays 4.25), strings ride as-is
 * (state words are data), booleans ride as-is. Anything else — null,
 * objects, arrays — is the dash: a missing or unrenderable reading is
 * NOT a zero. Snapshot bytes are the caller's problem (they arrive as
 * strings; the sidebar checks the primitive before calling in). */
export function fmtReadingValue(value: unknown): string {
  if (value === null || value === undefined) return "–";
  if (typeof value === "number") {
    if (!Number.isFinite(value)) return "–";
    return String(Math.round(value * 100) / 100);
  }
  if (typeof value === "string") return value === "" ? "–" : value;
  if (typeof value === "boolean") return value ? "true" : "false";
  return "–";
}

// --- the mailbox --------------------------------------------------------------------

let current: DevicesDoc | null = null;
const listeners = new Set<() => void>();

/** The current doc, or null before the first successful load. Readers
 * that open before the first fold renders an honest empty, never a
 * guess. */
export function getDevices(): DevicesDoc | null {
  return current;
}

/** The fold write path (main.ts): install a freshly folded doc and
 * notify. A null install is the boot's error path — the mailbox goes
 * quiet rather than keeping a stale doc alive. */
export function setDevices(doc: DevicesDoc | null): void {
  current = doc;
  notify();
}

export function onDevicesChange(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function notify(): void {
  // Snapshot: a listener may unsubscribe while being notified.
  for (const fn of [...listeners]) fn();
}

// --- the live lane's lifecycle deltas (m8 T2) ---------------------------------
//
// The mailbox's second write path — and the reason it is still ONE
// source of truth: main.ts's refetches install the FOLD (authoritative,
// whole-doc), the live lane installs DELTAS (the hub's now, lifecycle
// fields only). Both converge on the same doc, and they cannot drift:
// the store is the durable truth the hub mirrors (the bridge writes the
// store BEFORE publishing), so a refetch landing after a delta carries
// the delta's fact in the fold anyway.
//
// What deltas NEVER touch: placements, profiles, users, names, the
// versions — those are fold/config facts the hub does not know. The
// discovered row's ``metrics`` stay the fold's bound metrics (the
// hub's birth carries metric NAMES; binding is the fold's derivation,
// never re-derived here). A delta for a device the doc does not carry
// is a no-op: the next refetch converges (the store is the durable
// truth — the doc is its projection, and the projection never guesses
// a row into existence).

/** One lifecycle delta off the lane — the hub's device_birth /
 * device_death / reading events, mapped to the fields the doc owns. */
export type LiveDeviceDelta =
  | {
      kind: "birth";
      device_id: string;
      at: string;
      emitter: string | null;
      metrics: string[];
    }
  | { kind: "death"; device_id: string; at: string; reason: string }
  | {
      kind: "reading";
      device_id: string;
      metric: string;
      value: unknown;
      ts: string;
    };

/** Apply one lifecycle delta to the current doc and notify. Pure
 * mailbox work: no fetching, no DOM — api/live.ts is the only caller
 * (the ONE writer of the lane side of this mailbox). */
export function applyLiveDelta(delta: LiveDeviceDelta): void {
  const doc = current;
  if (doc === null) return; // no doc yet — the load's fold carries it
  const row = doc.discovered.find((d) => d.device_id === delta.device_id);
  if (row === undefined) return; // not in the pool — the refetch converges

  if (delta.kind === "birth") {
    // NBIRTH: the device spoke. Online, and its last_seen is the
    // birth's own timestamp (the hub's rule, mirrored — a birth IS an
    // observation).
    row.state = "online";
    row.last_seen = delta.at;
  } else if (delta.kind === "death") {
    // NDEATH: the device said goodbye. Offline — but last_seen keeps
    // the LAST OBSERVATION, never the death's timestamp: the death is
    // an announcement, not a reading. Never back-filled.
    row.state = "offline";
  } else {
    // A reading: latest-wins by ts — a late-arriving older reading
    // never rewinds the readout (the store enforces the same rule,
    // and so does the hub; this is the third copy of one discipline,
    // stated once here so the doc agrees with both).
    const existing = row.readings[delta.metric];
    if (existing !== undefined && existing.ts >= delta.ts) return;
    row.readings[delta.metric] = { value: delta.value, ts: delta.ts };
    if (row.last_seen === null || delta.ts > row.last_seen) {
      row.last_seen = delta.ts;
    }
  }
  notify();
}

// --- pending placement (O7) -------------------------------------------------------------
//
// The seam between the add-device dialogue (P12) and the floor's
// placement mode: P12 arms a placement ("place TMP-01 at the next spot
// I click"), the floor consumes it on the next pick and clears it. One
// arming at a time — two armed placements would be two sources of
// intent for one click, and the floor would have to guess.

export interface PendingPlacement {
  device_id: string;
  /** The ITEM's UUID (Mike's ruling, 2026-12-29) — a move NAMES the
   * item it moves; absent on place, because the edge MINTS the
   * identity of a new item and ignores anything the client invents. */
  placement_id?: string;
  /** The optimistic-concurrency token the place/move POST carries: 0
   * for a first placement, the item's current version for a move. */
  base_version: number;
  mode: "place" | "move";
  /** The profile the placement carries — ONLY a place write takes one
   * (the gateway records profile_id on place; a move keeps the profile
   * the placement already has). Absent for moves. */
  profile_id?: string;
}

let pending: PendingPlacement | null = null;
const pendingListeners = new Set<() => void>();

/** The armed placement, or null — nothing is armed, the floor ignores
 * picks of the placement kind. */
export function getPendingPlacement(): PendingPlacement | null {
  return pending;
}

/** The ONE arm/disarm path. Arming replaces (one at a time, by design);
 * disarming (null) is what the floor does after a pick — or after the
 * operator cancels. */
export function setPendingPlacement(
  next: PendingPlacement | null,
): void {
  pending = next;
  for (const fn of [...pendingListeners]) fn();
}

export function onPendingPlacementChange(fn: () => void): () => void {
  pendingListeners.add(fn);
  return () => pendingListeners.delete(fn);
}

// --- display names (O7 #11) ---------------------------------------------------------------
//
// A name is an OVERRIDE, never a rename (Mike's ruling): the names doc
// holds overrides keyed by room id / placement UUID, and every surface
// resolves `override ?? fallback` — the layout's room label for rooms,
// the device's announced id for items. Clearing an override restores
// the fallback; nothing else re-derives anything.

/** The override-first label for one floor ITEM: the names doc's override
 * wins; without one (or with an empty one — the edge refuses empty
 * names, the resolver does not take that on faith), the fallback: the
 * device's announced id. Keyed by the ITEM's placement UUID, so two
 * placements of one device carry separate names and a removed item's
 * name dies with it (a re-place mints a new UUID). */
export function deviceDisplayName(
  doc: DevicesDoc,
  placed: PlacedDevice,
): string {
  const override = doc.names.devices[placed.placement_id];
  return override === undefined || override === ""
    ? placed.device_id
    : override;
}

/** The override-first label for one room: the names doc's override wins;
 * without one, the layout's label. Rooms the layout cannot list never
 * reach a surface, so no third fallback exists. */
export function roomDisplayName(
  doc: DevicesDoc,
  roomId: string,
  layoutLabel: string,
): string {
  const override = doc.names.rooms[roomId];
  return override === undefined || override === ""
    ? layoutLabel
    : override;
}

// --- the nav fold ---------------------------------------------------------------------

export interface DevicesRoomNode {
  roomId: string;
  label: string;
  /** Placed devices whose DERIVED room is this room, sorted by device
   * id — a stable tree, not a fold-order accident. */
  sensors: PlacedDevice[];
}

export interface DevicesNavModel {
  /** Layout order. A room with no sensors still renders: an empty room
   * is a fact, not a gap. */
  rooms: DevicesRoomNode[];
  /** Placed devices with no derived room (or no layout to derive
   * against) — named, never hidden. */
  unassigned: PlacedDevice[];
  /** Discovered devices, newest-last as the doc sorts them — the
   * add-device dialogue's pool, newest on top when it inverts. */
  discovered: DevicesDoc["discovered"];
}

function byDeviceId(a: PlacedDevice, b: PlacedDevice): number {
  return a.device_id < b.device_id ? -1 : a.device_id > b.device_id ? 1 : 0;
}

export function buildDevicesNav(
  devices: DevicesDoc,
  rooms: RoomLabel[] | null,
): DevicesNavModel {
  const known = rooms === null ? null : new Set(rooms.map((r) => r.id));
  const grouped = new Map<string, PlacedDevice[]>();
  const unassigned: PlacedDevice[] = [];
  for (const placed of devices.placed) {
    // The room is the backend's derived fact — but grouping only exists
    // when a layout exists to group INTO. With no rooms list, every
    // placed device is unassigned: the surface says so, it does not
    // drop them into a map nobody renders.
    if (
      rooms !== null &&
      placed.room !== null &&
      known !== null &&
      known.has(placed.room)
    ) {
      const bucket = grouped.get(placed.room);
      if (bucket === undefined) {
        grouped.set(placed.room, [placed]);
      } else {
        bucket.push(placed);
      }
    } else {
      unassigned.push(placed);
    }
  }
  const roomNodes: DevicesRoomNode[] =
    rooms === null
      ? []
      : rooms.map((r) => ({
          roomId: r.id,
          label: r.label,
          sensors: [...(grouped.get(r.id) ?? [])].sort(byDeviceId),
        }));
  unassigned.sort(byDeviceId);
  return { rooms: roomNodes, unassigned, discovered: devices.discovered };
}

/** Does the doc place at least one device of this profile? The rail's
 * cold-store tile gates on this: the sim streams cold_store/temp_c
 * whether or not a sensor sits on the floor, and a readout with no
 * sensor placed is a phantom (Mike, 2027-01-01). Profile-scoped, not
 * zone-scoped — the profile is the unit the placement write carries
 * and the profiles doc declares; a null doc is the boot's honest
 * "nothing placed yet", never a guess. */
export function docPlacesProfile(
  doc: DevicesDoc | null,
  profileId: string,
): boolean {
  if (doc === null) return false;
  return doc.placed.some((p) => p.profile_id === profileId);
}

/** The doc's first placement of this profile, or null when nothing of
 * the profile sits on the floor. The rail's sensor tiles are
 * profile-scoped readouts — with ONE sensor of a kind on the floor
 * (the dev loop's shape) the first placement IS the device whose
 * readings the tile shows. Several placements of one profile would
 * need a per-device tile; that seam is named, not guessed. */
export function placedDeviceForProfile(
  doc: DevicesDoc | null,
  profileId: string,
): PlacedDevice | null {
  if (doc === null) return null;
  return doc.placed.find((p) => p.profile_id === profileId) ?? null;
}

/** One metric's readout for a placed sensor, resolved across BOTH of
 * the doc's reading sources: the discovered row first (the mailbox keeps
 * it fresh off the hub's deltas — it IS the store's latest), the
 * placement's fold-time join as the fallback. ONE rule for every surface
 * (the rail's sensor tiles, the device-details modal) so no surface ever
 * renders a second opinion of the same fact.
 *
 * A live-lane reading carries no inputs_used — the fold's citation
 * vocabulary does not exist on the hub's deltas — so the resolved reading
 * states an empty list and the caller drops the citation: the clock alone
 * tells the truth. A metric no lane has ever carried is undefined, never
 * a zero. */
export interface ResolvedReading {
  value: unknown;
  ts: string;
  inputs_used: { line: number }[];
}

export function resolvePlacedReading(
  doc: DevicesDoc,
  device: PlacedDevice,
  metric: string,
): ResolvedReading | undefined {
  const discovered = doc.discovered.find(
    (d) => d.device_id === device.device_id,
  );
  const live = discovered?.readings[metric];
  if (live !== undefined) {
    return { value: live.value, ts: live.ts, inputs_used: [] };
  }
  return device.readings[metric];
}