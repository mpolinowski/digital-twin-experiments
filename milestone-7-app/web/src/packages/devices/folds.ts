// The devices package's pure folds (O7) — data in, data out, no DOM, no
// i18n, no fetching. Everything here is testable without a browser, and
// every surface decision that is NOT a fold lives in index.ts where the
// DOM needs it.
//
// The config skeleton is the one shape decision worth pinning here: the
// device config is flat JSON in the alarm-condition shape the rule doc
// already uses (alarm_rules.json — ranges, schedule, severity tiers,
// duration debounce, notify list). No rule engine consumes it yet — that
// is the point ("alarms as data, no rule engine"): the doc declares what
// the device would be held to, and the edge folds it over the profile's
// seed range. The skeleton PRE-FILLS from the profile's alarm blocks so
// the operator tightens data that already exists instead of typing it.

import type {
  DeviceProfile,
  DiscoveredDevice,
  PlacedDevice,
} from "../../api/client.ts";

// --- the add-device dialogue's pool ---------------------------------------------------

/** The doc sorts discovered devices by (discovered_at, device_id)
 * ascending; the dialogue shows NEWEST ON TOP — the most recent birth is
 * the one the operator is waiting for. A copy, never a mutation: the
 * mailbox's doc is shared. */
export function newestFirst(
  discovered: DiscoveredDevice[],
): DiscoveredDevice[] {
  return [...discovered].reverse();
}

/** Room co-membership (O7): the sensors that share this device's DERIVED
 * room — "temp sensor reads odd, check its siblings in the same room" is
 * a fold over placements, never a second store. Identity is the ITEM's
 * UUID (Mike's ruling, 2026-12-29): the exclusion is by placement_id, so
 * a second item announcing the same device is a sibling of the first,
 * never itself. A device with no room has no co-members: the honest
 * empty. Sorted by device id: a stable list, not a fold-order accident. */
export function siblingsOf(
  device: PlacedDevice,
  all: PlacedDevice[],
): PlacedDevice[] {
  if (device.room === null) return [];
  return all
    .filter((p) => p.room === device.room && p.placement_id !== device.placement_id)
    .sort((a, b) =>
      a.device_id < b.device_id ? -1 : a.device_id > b.device_id ? 1 : 0,
    );
}

// --- the config pop-up's skeleton ------------------------------------------------------

/** One condition per profile readout that carries a range (the alarm
 * block wins; the readout's min/max is the fallback; neither present =
 * null — no range is declared, and the skeleton says null rather than
 * inventing one). Severity/schedule/debounce/notify ship the rule doc's
 * own defaults: medium, "always", 0, [] — schedule "always" is the ONLY
 * schedule the scan honors today (declared-but-inert windows live in the
 * rule doc's schedule_note), notify is DEACTIVATED (no notifier). */
export function buildConfigSkeleton(
  profile: DeviceProfile | null,
  existing: Record<string, unknown> | null,
): string {
  // The device's own config wins outright — it IS the override of the
  // profile's seed range; showing the profile's skeleton over a saved
  // config would hide the device's own decisions.
  if (existing !== null) {
    return JSON.stringify(existing, null, 2);
  }
  const conditions = (profile?.readouts ?? []).map((r) => ({
    metric: r.metric,
    min: r.alarm?.min ?? r.min ?? null,
    max: r.alarm?.max ?? r.max ?? null,
    severity: "medium",
    schedule: "always",
    debounce_seconds: 0,
    notify: [] as string[],
  }));
  return JSON.stringify({ conditions }, null, 2);
}

/** The textarea's honest parse: JSON, or the parse's own words. The
 * gateway requires config to be an object when present — an array or a
 * scalar is not a config, so it is rejected here with words, before the
 * edge is asked. */
export function parseConfigJson(
  text: string,
):
  | { ok: true; value: Record<string, unknown> }
  | { ok: false; error: string } {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch (err) {
    return {
      ok: false,
      error: err instanceof Error ? err.message : String(err),
    };
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    return { ok: false, error: "config must be a JSON object" };
  }
  return { ok: true, value: parsed as Record<string, unknown> };
}

/** The recipient picker's edit (O7 flag #12 tail — Mike's 2026-12-30
 * ruling: build the rule doc's dropdown from the users roster; the
 * notifier engine stays out of scope). Adds one recipient to EVERY
 * condition's notify list — de-duplicated — and re-serializes; the
 * textarea stays the source of truth, the picker is a helper for the
 * tedious part. A condition without a notify key gets one created (the
 * alarm-condition shape carries it); malformed JSON comes back as the
 * parse's own words, never a silent fix. */
export function addRecipient(
  text: string,
  recipient: string,
):
  | { ok: true; text: string; conditions: number }
  | { ok: false; error: string } {
  const parsed = parseConfigJson(text);
  if (!parsed.ok) return { ok: false, error: parsed.error };
  const conditions = parsed.value["conditions"];
  if (!Array.isArray(conditions)) {
    return {
      ok: false,
      error: "config has no 'conditions' list — nothing to notify",
    };
  }
  let added = 0;
  const next = conditions.map((c) => {
    if (typeof c !== "object" || c === null || Array.isArray(c)) return c;
    const cond = c as Record<string, unknown>;
    const notify = Array.isArray(cond["notify"]) ? cond["notify"] : [];
    if (notify.includes(recipient)) return c; // already hears it — de-duped
    added += 1;
    return { ...cond, notify: [...notify, recipient] };
  });
  if (added === 0) {
    return {
      ok: false,
      error: `${recipient} is already a recipient of every condition`,
    };
  }
  return {
    ok: true,
    text: JSON.stringify({ ...parsed.value, conditions: next }, null, 2),
    conditions: added,
  };
}

// --- the placement snap raster ---------------------------------------------------------------

/** Snap a plan point to the doc's raster (O7: placements land on the
 * grid, never between pixels). 0.25 is exact in binary floating point,
 * so the rounded result sits on the raster by construction — the
 * backend's float-dust tolerance has nothing to forgive. A non-positive
 * grid is not a raster; the point rides through unchanged rather than
 * dividing by it. */
export function snapToGrid(
  x: number,
  y: number,
  grid: number,
): { x: number; y: number } {
  if (!(grid > 0)) return { x, y };
  // The `+ 0` normalizes -0 to +0: Math.round(-0.44) is -0, and neither
  // the test comparison nor the wire body should carry a signed zero.
  return {
    x: Math.round(x / grid) * grid + 0,
    y: Math.round(y / grid) * grid + 0,
  };
}

// --- the users menu's validation ---------------------------------------------------------

/** The add form's own bar: a name, a level, a subject — all non-empty.
 * Membership (is this level/subject real?) is the EDGE's decision: the
 * client validates shape, the gateway validates policy, and a refusal
 * renders the edge's own words. */
export function userAddFormValid(
  username: string,
  level: string | null,
  subject: string | null,
): boolean {
  return (
    username.trim() !== "" && level !== null && level !== "" && subject !== null && subject !== ""
  );
}