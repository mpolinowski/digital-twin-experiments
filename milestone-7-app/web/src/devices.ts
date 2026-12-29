// The devices lane (O7) — the /v1/devices doc's home on the client.
//
// Two responsibilities, both pure:
//
//   1. The mailbox. main.ts is the ONE writer (the load Promise.all and
//      the post-write refetch); the floor package and the devices
//      pop-ups read through it. Same discipline as the replay store:
//      one fetcher, one set of bytes — packages cannot drift from each
//      other because there is nothing to drift from. No DOM, no fetching
//      in here; this module is a mailbox, and main.ts's wiring is what
//      puts the writer and the readers on the same singleton.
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

export type DevicesDoc = DevicesResponse["devices"];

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

/** The ONE write path (main.ts): install a freshly folded doc and
 * notify. A null install is the boot's error path — the mailbox goes
 * quiet rather than keeping a stale doc alive. */
export function setDevices(doc: DevicesDoc | null): void {
  current = doc;
  // Snapshot: a listener may unsubscribe while being notified.
  for (const fn of [...listeners]) fn();
}

export function onDevicesChange(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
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