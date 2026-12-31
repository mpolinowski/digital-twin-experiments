// The shell (DESIGN §2): header, sidebar nav, KPI strip, doorway tab row,
// registry-mounted panels, and the pop-up path. This module owns NO domain
// knowledge — every plant-shaped thing it renders arrives from /v1/, from
// the registry, or from locales/en.json.
//
// The tab row is DOORWAYS chrome (src/doorways.ts): a label key and a
// pop-up id per doorway, rendered in the reviewed order. A doorway whose
// pop-up has no registered opener renders INERT (present, titled, does
// nothing) — "registered but empty" until the gate that fills it lands.
// The shell never learns what a package contains; it only knows
// register() -> packages() -> mount/badges/watch.
//
// Re-render lifecycle: every renderShell call tears the previous render
// down first (panel destroy(), watcher unsubs, pop-up close), then
// rebuilds. The floor panel survives this cheaply — it resumes from the
// replay store instead of refetching (resumeFromStore), so the ↻ button
// refreshes the KPI strip and health panel without restarting the floor.
//
// Placeholders that are inert ON PURPOSE (wired in later gates):
//   (none — the lane badge went live at O6: the header pill toggles the
//    lane mailbox, src/lane.ts, and the edge decides what each lane serves)
//
// The alert bell is LIVE (O4): it renders the registry's bell() hook —
// packages say what they know (a count, a severity word, an error flag);
// the shell merges and renders, never learns WHAT is alarming. The bell
// opens the notifications pop-up (P9), owned by the alarms package.
// The sidebar's Logs item opens the audit-lane surface ("logs" popup),
// same inert-until-registered discipline as the doorways.
//
// The identity chip is LIVE (m8 T3): it replaced the O3 role switcher —
// the role scope now arrives WITH the signed-in session (the edge's own
// level, mapped fail-closed at sign-in), and the chip shows who is at
// the screen. The edge (policies.json) still makes the real decisions.

import { t } from "../i18n/index.ts";
import {
  buildDevicesNav,
  deviceDisplayName,
  fmtReadingValue,
  roomDisplayName,
  type DevicesDoc,
  type DevicesRoomNode,
  type RoomLabel,
} from "../devices.ts";
import { cycleTile, fulfillmentTile, gatePassTile, oeeTile, wipAgeTile, type TileValue } from "../kpi.ts";
import { throughputPanel } from "../charts/throughput.ts";
import { perceptionRows, schemaLine, summaryLine } from "../perception.ts";
import { fmtClock } from "../format.ts";
import { DOORWAYS } from "../doorways.ts";
import {
  findPopup,
  packages,
  type PanelCtx,
  type PanelHandle,
  type PopupCtx,
} from "../registry/registry.ts";
import {
  ROLE_RUNG,
  RUNG_TONE,
  can,
  currentRole,
  roleFromLevel,
  type Role,
} from "../registry/roles.ts";
import { currentSession } from "../session.ts";
import { getFeedState, onFeedChange } from "../feed.ts";
import { getLane, getScenario, setLane, onLaneChange } from "../lane.ts";
import { openPopup as openPopupPrimitive, type PopupHandle } from "./popup.ts";
import { mergeBell, mountBell, type BellHandle } from "./bell.ts";
import type {
  HealthResponse,
  HierarchyResponse,
  KpisResponse,
  NameWriteBody,
  PerceptionLoad,
  PlacedDevice,
} from "../api/client.ts";

export interface ShellData {
  kpis: KpisResponse;
  hierarchy: HierarchyResponse;
  health: HealthResponse;
  perception: PerceptionLoad;
  /** The devices lane's fold (O7) — hard-fail on load: /v1/devices
   * always answers (honest empties via notes), so a failure here means
   * a broken surface, and the error state says so plainly. */
  devices: DevicesDoc;
  /** The sidebar's room list — layout order + labels, nothing else.
   * Null is the honest gap (layout unreachable): the devices section
   * says so and every placed device lands in unassigned. */
  rooms: RoomLabel[] | null;
}

export interface ShellCallbacks {
  onRefresh(): void;
  /** Refetch the devices doc and re-render (O7). A successful write
   * calls this; teardown closes the writing pop-up — acceptable for
   * rare writes — and the surface comes back carrying the new fold,
   * never a stale one pretending to be current. Rejects when the
   * refetch itself fails; the caller renders THAT honestly (the write
   * landed, the surface did not refresh — ↻ is one click away). */
  onDevicesRefresh(): Promise<void>;
  /** Refetch the devices doc WITHOUT re-rendering (O7's 409 arm). The
   * mailbox carries the fresh fold; the rendered surface stays exactly
   * as it is — for banners that must survive the refusal they report. */
  onDevicesMailboxRefresh(): Promise<void>;
  /** The display-name write (O7 #11): main.ts owns the transport and
   * the post-write refetch; the shell owns the wording. Resolves —
   * never rejects: a refusal comes back as the edge's words verbatim
   * (409 names the current names version) and the row stays in edit
   * mode so the operator can fix and retry. */
  onNameWrite(body: NameWriteBody): Promise<NameWriteResult>;
  /** Sign out (m8 T3): main.ts owns the transport (api/auth.ts) and the
   * session store; the shell owns the chip. Resolves — never rejects:
   * a refusal comes back as the edge's words verbatim and renders
   * inline on the chip, the same discipline as onNameWrite. */
  onLogout(): Promise<LogoutResult>;
}

/** The outcome of a sign-out (m8 T3) — two honest arms. ``signedOut``:
 * the token is dead at the edge and cleared locally; the session
 * listener swaps the login view onto the screen, so the chip has
 * nothing left to render. ``refused``: the edge (or the network) said
 * no — the token may still be live, and pretending otherwise would be
 * a lie with a button. */
export type LogoutResult =
  | { status: "signedOut" }
  | { status: "refused"; detail: string };

/** The outcome of a display-name write (O7 #11) — three honest arms,
 * because "it worked" and "it worked but the surface did not refresh"
 * are different facts. ``saved`` re-renders the shell carrying the new
 * name (the editing row is gone with it); ``savedRefreshFailed`` says
 * so and leaves ↻ as the recovery; ``refused`` is the edge's refusal,
 * verbatim. */
export type NameWriteResult =
  | { status: "saved" }
  | { status: "savedRefreshFailed" }
  | { status: "refused"; detail: string };

/** Locale keys for the role labels — chrome strings, never data. */
const ROLE_LABEL_KEY: Record<Role, string> = {
  viewer: "roleViewer",
  operator: "roleOperator",
  engineer: "roleEngineer",
};

// --- per-render registry state (the app has exactly one shell) --------------------------
//
// Held here, not on main.ts: the teardown of a render is the shell's job,
// and a second shell would be a second lifetime to babysit. There is not
// and will not be one.

let panelHandles: PanelHandle[] = [];
let badgeUnsubscribers: (() => void)[] = [];
let badgeSpans = new Map<string, HTMLElement>(); // doorway id -> badge span
let activePopup: PopupHandle | null = null;
let popupHost: HTMLElement | null = null;
let bellHandle: BellHandle | null = null;
// Lane mailbox subscriptions (O6): the header pill repaints itself on a
// lane/scenario change. Torn down with the render, like the badge watchers.
let laneUnsubscribers: (() => void)[] = [];
// Live-feed badge subscriptions (m8 T2): the header badge repaints on a
// feed-state change. Same home and same teardown as the lane watchers —
// the badge is chrome, and chrome tears down with the render.
let feedUnsubscribers: (() => void)[] = [];
// The current render's callbacks (O7): the pop-up and panel ctxs carry
// reloadDevices, and the ctxs are built by module-level helpers — they
// reach the callbacks the same way they reach popupHost, through render
// state, not through arguments.
let shellCallbacks: ShellCallbacks | null = null;
// Which rooms the operator has open (O7): UI state, like the role — it
// survives re-renders (a device write re-renders the shell; losing the
// open room on every write would be the surface fighting the operator).
// It is NOT per-render state: destroyShell does not clear it.
const expandedRooms = new Set<string>();

/** Tear the previous render down: panels, watchers, pop-ups. Safe to call
 * when nothing is mounted (boot failure path). */
export function destroyShell(): void {
  for (const handle of panelHandles) handle.destroy();
  panelHandles = [];
  for (const unsub of badgeUnsubscribers) unsub();
  badgeUnsubscribers = [];
  for (const unsub of laneUnsubscribers) unsub();
  laneUnsubscribers = [];
  for (const unsub of feedUnsubscribers) unsub();
  feedUnsubscribers = [];
  badgeSpans = new Map();
  activePopup?.close();
  activePopup = null;
  popupHost = null;
  bellHandle = null;
  shellCallbacks = null;
}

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

// --- pop-up path ------------------------------------------------------------------------

/** The devices refetch the ctxs carry (O7). No shell rendered = no
 * surface to refresh: the write landed and the error state (or the
 * loading state) already tells the truth — resolve quietly. */
function reloadDevices(): Promise<void> {
  const cb = shellCallbacks;
  return cb === null ? Promise.resolve() : cb.onDevicesRefresh();
}

/** The mailbox-only refetch (O7's 409 arm) — same quiet resolve when
 * no shell is rendered. */
function reloadDevicesMailbox(): Promise<void> {
  const cb = shellCallbacks;
  return cb === null
    ? Promise.resolve()
    : cb.onDevicesMailboxRefresh();
}

/** Open a registered pop-up. One at a time: the primitive's contract, and
 * an operator surface that stacks dialogs is how alarms get missed. */
function openRegisteredPopup(popupId: string, args: Record<string, unknown> = {}): void {
  const found = findPopup(popupId);
  if (found === null) {
    // A typo'd popup id is a build-time mistake, not a silent no-op.
    throw new Error(`shell: pop-up "${popupId}" is not registered`);
  }
  if (found.opener === null) {
    throw new Error(`shell: pop-up "${popupId}" is registered but has no opener`);
  }
  if (popupHost === null) {
    throw new Error("shell: pop-up requested before the shell rendered");
  }

  activePopup?.close();
  const handle = openPopupPrimitive(
    {
      title: t(found.spec.titleKey),
      ...(found.spec.icon !== undefined ? { icon: found.spec.icon } : {}),
      // map(t) would hand the tab's INDEX into t's params slot — explicit
      // callback, because t() grew a second parameter.
      ...(found.spec.tabs !== undefined
        ? { tabs: found.spec.tabs.map((key) => t(key)) }
        : {}),
    },
    popupHost,
  );
  activePopup = handle;

  const ctx: PopupCtx = {
    t,
    handle,
    openPopup: (id, popupArgs) => openRegisteredPopup(id, popupArgs),
    // The cheap refresh path: doorway badges follow the store. A full data
    // refetch is the ↻ button's job, never a panel's.
    refresh: recomputeBadges,
    // The devices refetch (O7): after a successful write, the surface
    // comes back carrying the new fold. This pop-up does NOT survive it
    // — teardown closes it; the caller must not touch ctx.handle after.
    reloadDevices,
  };
  found.opener(args, ctx);
}

/** Doorway badges: each package's badges() keyed by doorway id. Data only
 * (counts as strings); a package with nothing to say says nothing.
 * The bell rides the same recompute: every render and every live
 * invalidation re-merges the packages' bell() voices into one state —
 * the bell and the badges are the same pulse, never two. */
function recomputeBadges(): void {
  for (const [doorwayId, span] of badgeSpans) {
    let text = "";
    for (const pkg of packages()) {
      const badges = pkg.badges?.() ?? {};
      const value = badges[doorwayId];
      if (value !== undefined && value !== "") {
        text = value;
        break;
      }
    }
    span.textContent = text;
    span.hidden = text === "";
  }
  if (bellHandle !== null) {
    bellHandle.update(mergeBell(packages().map((p) => p.bell?.() ?? null)));
  }
}

// --- dashboard -------------------------------------------------------------------------

function tabRow(): HTMLElement {
  const row = el("div", "tab-row");
  // The overview is the dashboard itself — always the active tab.
  row.appendChild(el("span", "tab active", t("nav.overview")));
  for (const doorway of DOORWAYS) {
    const found = doorway.popupId !== null ? findPopup(doorway.popupId) : null;
    const live = found !== null && found.opener !== null;
    const tab = live ? el("button", "tab") : el("span", "tab");
    tab.appendChild(document.createTextNode(t(doorway.labelKey)));
    const badge = el("span", "tab-badge");
    badge.hidden = true;
    tab.appendChild(badge);
    badgeSpans.set(doorway.id, badge);
    if (tab instanceof HTMLButtonElement) {
      const popupId = doorway.popupId!;
      tab.type = "button";
      tab.addEventListener("click", () => openRegisteredPopup(popupId));
    } else {
      // Registered-but-empty: present, labeled, inert — and honest about it.
      tab.classList.add("inert");
      tab.title = t("doorway.inert");
    }
    row.appendChild(tab);
  }
  return row;
}

function healthPanel(perception: PerceptionLoad): HTMLElement {
  // Perception health — the trichotomy panel (O1 scope change: the doc
  // now has a /v1/ route). The panel renders the doc's states verbatim;
  // when the twin cannot say (no ingest log wired), it says THAT instead
  // of hiding the gap or faking a doc.
  const panel = el("section", "panel panel-health");
  panel.appendChild(el("h2", "panel-title", t("health.title")));
  if (!perception.ok) {
    panel.appendChild(
      el("p", "panel-warning", t("health.unavailableNote")),
    );
    panel.appendChild(
      el("p", "panel-detail", perception.detail),
    );
    return panel;
  }
  const doc = perception.doc;
  if (doc.torn_tail) {
    panel.appendChild(
      el("p", "panel-warning", t("health.tornTail")),
    );
  }
  if (doc.corrupt_lines.length > 0) {
    panel.appendChild(
      el("p", "panel-warning",
         `${t("health.corruptLines")}: ${doc.corrupt_lines.join(", ")}`),
    );
  }
  const summary = summaryLine(doc);
  panel.appendChild(
    el("p", "panel-note", summary ?? t("health.noSources")),
  );
  for (const row of perceptionRows(doc)) {
    const line = el("div", "src-row");
    line.dataset.state = row.state;
    line.appendChild(el("span", "src-id", row.id));
    line.appendChild(el("span", "src-state", row.state));
    const facts: string[] = [];
    if (row.lastSeenAt !== null) {
      facts.push(`${t("health.lastSeenLabel")} ${fmtClock(row.lastSeenAt)}`);
    }
    if (row.silentForS !== null) {
      facts.push(`${t("health.silentForLabel")} ${Math.round(row.silentForS)}s`);
    }
    if (row.lastSeq !== null) facts.push(`seq ${row.lastSeq}`);
    if (row.openGaps > 0) {
      facts.push(`${t("health.openGapsLabel")} ${row.openGaps}`);
    }
    if (facts.length > 0) {
      line.appendChild(el("span", "src-facts", facts.join(" · ")));
    }
    if (row.reason !== null) {
      line.appendChild(el("span", "src-reason", row.reason));
    }
    panel.appendChild(line);
  }
  // Provenance, visible: which stream, which schema era.
  panel.appendChild(
    el("p", "panel-detail", `${schemaLine(doc.schema)} · ${doc.log}`),
  );
  if (doc.schema.stale) {
    panel.appendChild(
      el("p", "panel-warning", t("health.schemaStale")),
    );
  }
  return panel;
}

function tile(label: string, tv: TileValue, emptyLabel: string): HTMLElement {
  const card = el("div", "kpi-tile");
  card.appendChild(el("div", "kpi-label", label));
  if (tv.value !== null) {
    card.appendChild(el("div", "kpi-value", tv.value));
    if (tv.note !== null) card.appendChild(el("div", "kpi-note", tv.note));
  } else {
    card.appendChild(el("div", "kpi-value kpi-no-data", emptyLabel));
    // The fold's reason still renders — "why nothing" is data too, and
    // dropping it here made oeeTile's verbatim-reason promise a lie.
    if (tv.note !== null) card.appendChild(el("div", "kpi-note", tv.note));
  }
  return card;
}

function kpiStrip(k: KpisResponse): HTMLElement {
  const strip = el("div", "kpi-strip");
  strip.appendChild(tile(t("kpi.oee"), oeeTile(k), t("kpi.unavailable")));
  strip.appendChild(tile(t("kpi.cycle"), cycleTile(k), t("kpi.unavailable")));
  strip.appendChild(tile(t("kpi.wipAge"), wipAgeTile(k), t("kpi.unavailable")));
  strip.appendChild(tile(t("kpi.gatePass"), gatePassTile(k), t("kpi.unavailable")));
  // Material fulfillment (m8 T4 — Mike's metric, "replace" the modeled
  // Energy Today tile): the fold's union decides — the ratio with its
  // counts, or the reason it cannot answer. The tile renders whichever
  // arm arrived. The energy fold stays in the payload (m4 consumers),
  // but the strip measures the material, not the modeled meter.
  strip.appendChild(tile(t("kpi.fulfillment"), fulfillmentTile(k), t("kpi.fulfillmentNoData")));
  return strip;
}

// --- devices section (O7) ---------------------------------------------------------------
//
// The rooms-folded sensor tree: room order and labels from the layout,
// membership from the backend's DERIVED room (the placements fold did
// the containment math — the shell never re-derives it), readouts from
// the doc's readings lane. Every row is data; every label is a key.

/** The dash of "no reading" — a missing reading is NOT a zero, and the
 * row says so with the same glyph the fold's empties use. */
const NO_READING = "–";

/** One reading's display text: metric, value, unit. A snapshot is a
 * FRAME — its base64 bytes never render in chrome, the row says "frame"
 * and the read-out pop-up shows the image or nothing. */
function sensorReadings(placed: PlacedDevice, devices: DevicesDoc): string | null {
  const profile = devices.profiles.find((p) => p.id === placed.profile_id);
  const readouts = profile?.readouts ?? null;
  // The profile's metric vocabulary orders the row; with no profile,
  // the readings' own keys are the only honest list.
  const metricNames =
    readouts !== null ? readouts.map((r) => r.metric) : Object.keys(placed.readings);
  if (metricNames.length === 0) return null;
  const parts: string[] = [];
  for (const metric of metricNames) {
    const reading = placed.readings[metric];
    const readout = readouts?.find((r) => r.metric === metric);
    if (reading === undefined) {
      parts.push(`${metric} ${NO_READING}`);
      continue;
    }
    if (readout?.primitive === "snapshot") {
      const present = reading.value !== null && reading.value !== undefined;
      parts.push(`${metric} ${present ? t("nav.snapshotFrame") : NO_READING}`);
      continue;
    }
    const value = fmtReadingValue(reading.value);
    parts.push(
      readout?.unit !== undefined
        ? `${metric} ${value} ${readout.unit}`
        : `${metric} ${value}`,
    );
  }
  return parts.join(" · ");
}

// --- display names in the tree (O7 #11) ------------------------------------------------
//
// The pencil and the inline override form. Gating: the capability the
// role ladder grants (absent, never greyed — DESIGN #4); the edge still
// decides FOR REAL (write:names). A name is an override, never a
// rename: the form edits the override, Clear restores the fallback, and
// the row always renders through the resolver in devices.ts.

/** What the pencil points at: the write target plus the two facts the
 * form needs — the override that exists (null = nothing named) and the
 * fallback that shows again when the override is cleared (the layout's
 * room label, or the device's announced id). */
interface RenameTarget {
  kind: "room" | "device";
  id: string;
  current: string | null;
  fallback: string;
}

/** The inline override form: input + Save/Cancel (+ Clear, only when an
 * override exists). Submit posts through the callback; a refusal renders
 * the edge's words verbatim and the form STAYS (fix and retry); a save
 * re-renders the shell — the row comes back carrying the new name. An
 * empty input is not pre-validated: the edge's own words on the empty
 * override ARE the explanation. Escape cancels. */
function renameForm(
  target: RenameTarget,
  devices: DevicesDoc,
  cb: ShellCallbacks,
  onClose: () => void,
): HTMLElement {
  const form = el("form", "nav-rename-form");
  const input = el("input");
  input.type = "text";
  input.value = target.current ?? "";
  // The placeholder IS the fallback — what shows again when the input
  // is empty and the override is cleared. Data (layout label / device
  // id), not chrome: it arrives from the doc, not from en.json.
  input.placeholder = target.fallback;
  input.spellcheck = false;
  input.setAttribute("aria-label", t("nav.rename"));

  const save = el("button", "nav-rename-save", t("nav.renameSave"));
  save.type = "submit";
  const cancel = el("button", "nav-rename-cancel", t("nav.renameCancel"));
  cancel.type = "button";
  const buttons: HTMLButtonElement[] = [save, cancel];
  let clearBtn: HTMLButtonElement | null = null;
  if (target.current !== null) {
    const clear = el("button", "nav-rename-clear", t("nav.renameClear"));
    clear.type = "button";
    clear.title = t("nav.renameClearHint");
    buttons.push(clear);
    clearBtn = clear;
    clear.addEventListener("click", () => {
      void submitName({
        action: "clear",
        target: { kind: target.kind, id: target.id },
        base_version: devices.names_version,
      });
    });
  }
  const error = el("div", "nav-rename-error");
  error.hidden = true;

  async function submitName(body: NameWriteBody): Promise<void> {
    for (const b of buttons) b.disabled = true;
    error.hidden = true;
    const result = await cb.onNameWrite(body);
    if (result.status === "saved") {
      // The refetch re-rendered the shell: this row — and this form —
      // are gone, carrying the new name. Nothing left to do.
      return;
    }
    error.textContent =
      result.status === "savedRefreshFailed"
        ? t("nav.renameSavedRefreshFailed")
        : result.detail;
    error.hidden = false;
    if (result.status === "savedRefreshFailed") {
      // The write landed; a retry would apply it a second time. The
      // ↻ button is the honest recovery — keep the form closed to saves.
      return;
    }
    // Refused: the edge's words verbatim, the form stays — fix and retry.
    for (const b of buttons) b.disabled = false;
    input.focus();
  }

  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    void submitName({
      action: "set",
      target: { kind: target.kind, id: target.id },
      name: input.value,
      base_version: devices.names_version,
    });
  });
  cancel.addEventListener("click", onClose);
  input.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") onClose();
  });
  // The form never reaches the row's own click path — a sensor row's
  // click opens P10; renaming must not.
  form.addEventListener("click", (ev) => ev.stopPropagation());

  form.appendChild(input);
  form.appendChild(save);
  form.appendChild(cancel);
  if (clearBtn !== null) form.appendChild(clearBtn);
  form.appendChild(error);
  return form;
}

/** The pencil (O7 #11): the entry to the inline form on one row. Its
 * click never reaches the row's own click path. The form opens under
 * the row's label; the pencil steps aside until it closes. */
function pencilButton(
  row: HTMLElement,
  target: RenameTarget,
  devices: DevicesDoc,
  cb: ShellCallbacks,
): HTMLElement {
  const btn = el("button", "nav-rename");
  btn.type = "button";
  btn.textContent = "✎";
  btn.title = t("nav.rename");
  btn.setAttribute("aria-label", t("nav.rename"));
  btn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const form = renameForm(target, devices, cb, () => {
      row.classList.remove("nav-renaming");
      btn.hidden = false;
      form.remove();
    });
    row.classList.add("nav-renaming");
    btn.hidden = true;
    row.appendChild(form);
    form.querySelector("input")?.focus();
  });
  return btn;
}

/** The override the row would edit, or null — nothing named yet. */
function currentOverride(
  overrides: Record<string, string>,
  id: string,
): string | null {
  return overrides[id] ?? null;
}

function sensorItem(
  placed: PlacedDevice,
  devices: DevicesDoc,
  cb: ShellCallbacks,
): HTMLElement {
  const item = el("li", "nav-item nav-sensor");
  item.dataset.deviceId = placed.device_id;
  // The row shows the OVERRIDE-first name (#11) — the announced id
  // stays in dataset + title, so provenance survives the override.
  item.appendChild(el("span", "sensor-id", deviceDisplayName(devices, placed)));
  const readings = sensorReadings(placed, devices);
  if (readings !== null) {
    item.appendChild(el("span", "sensor-readings", readings));
  }
  if (can(currentRole(), "name:write")) {
    item.appendChild(
      pencilButton(
        item,
        {
          kind: "device",
          id: placed.placement_id,
          current: currentOverride(devices.names.devices, placed.placement_id),
          fallback: placed.device_id,
        },
        devices,
        cb,
      ),
    );
  }
  // The click path opens P10's read-out visualization — registered?
  // then live; unregistered = present, labeled, inert (the discipline
  // Logs/Ask/Sim set, applied to the tree's own rows).
  const found = findPopup("P10");
  if (found !== null && found.opener !== null) {
    const deviceId = placed.device_id;
    item.classList.add("live");
    item.title = `${placed.device_id} · ${t("nav.sensorOpenHint")}`;
    item.addEventListener("click", () => openRegisteredPopup("P10", { deviceId }));
  } else {
    item.title = placed.device_id;
  }
  return item;
}

function sensorList(
  sensors: PlacedDevice[],
  devices: DevicesDoc,
  cb: ShellCallbacks,
): HTMLElement {
  const ul = el("ul", "nav-sensors");
  for (const placed of sensors) {
    ul.appendChild(sensorItem(placed, devices, cb));
  }
  return ul;
}

/** A room row: collapsed by default (or as the operator left it — the
 * open set survives re-renders, like the role), click toggles. An empty
 * room renders as an empty room: a fact, not a gap. The label is the
 * OVERRIDE-first name (#11); the pencil (engineer-only) edits the
 * override beside it. */
function roomItem(
  room: DevicesRoomNode,
  devices: DevicesDoc,
  cb: ShellCallbacks,
): HTMLElement {
  const li = el("li", "nav-room");
  const head = el("div", "nav-room-head");
  const toggle = el("button", "nav-room-toggle");
  toggle.type = "button";
  const label = `${roomDisplayName(devices, room.roomId, room.label)} (${room.sensors.length})`;
  const paint = (expanded: boolean): void => {
    toggle.textContent = `${expanded ? "▾" : "▸"} ${label}`;
    toggle.setAttribute("aria-expanded", expanded ? "true" : "false");
  };
  // The operator's open/closed state is the source of truth; .hidden
  // merely reflects it. (TS 7's DOM lib types hidden as string|boolean —
  // reading it back as a boolean is not a trustworthy source, so the
  // state lives here and the DOM follows it.)
  let open = expandedRooms.has(room.roomId);
  paint(open);
  const sensors = sensorList(room.sensors, devices, cb);
  sensors.hidden = !open;
  toggle.addEventListener("click", () => {
    open = !open;
    sensors.hidden = !open;
    paint(open);
    if (open) expandedRooms.add(room.roomId);
    else expandedRooms.delete(room.roomId);
  });
  toggle.title = room.roomId;
  head.appendChild(toggle);
  if (can(currentRole(), "name:write")) {
    head.appendChild(
      pencilButton(
        li,
        {
          kind: "room",
          id: room.roomId,
          current: currentOverride(devices.names.rooms, room.roomId),
          fallback: room.label,
        },
        devices,
        cb,
      ),
    );
  }
  li.appendChild(head);
  li.appendChild(sensors);
  return li;
}

/** Placed devices the layout cannot place — their derived room is null,
 * or the layout failed to load so no containment answer exists. Named,
 * never hidden; always expanded (hiding placed devices is worse than an
 * ungrouped row). The bucket itself is not nameable — it has no room id
 * to name; the devices inside it carry their own overrides. */
function unassignedItem(
  sensors: PlacedDevice[],
  devices: DevicesDoc,
  cb: ShellCallbacks,
): HTMLElement {
  const li = el("li", "nav-room nav-unassigned");
  li.appendChild(el("div", "nav-room-static", `${t("nav.unassigned")} (${sensors.length})`));
  li.appendChild(sensorList(sensors, devices, cb));
  return li;
}

function sidebar(hierarchy: HierarchyResponse, devices: DevicesDoc, rooms: RoomLabel[] | null, cb: ShellCallbacks): HTMLElement {
  const aside = el("aside", "sidebar");

  // No top-level chrome here: the old "Navigation" heading, the inert
  // "Overview" item, and the raw /v1/hierarchy node list were display-only
  // duplicates of what the devices tree below shows — every one of those
  // <li> had no click path. Removed per the UI_REVIEW roll-in (Mike,
  // 2026-12-30). The hierarchy doc is still fetched and still earns its
  // keep in the footer version badge below.
  const list = el("ul", "nav-list");

  // Devices (O7): the rooms-folded sensor tree, data-driven throughout —
  // room order/labels from the layout, membership from the doc's derived
  // rooms, readouts from the doc's readings lane. Unregistered P10/P12/
  // P13 render inert (the discipline Logs/Ask/Sim set); the engineer-
  // gated items are ABSENT for roles without the capability, never
  // greyed (DESIGN #4 — the edge still decides FOR REAL).
  const model = buildDevicesNav(devices, rooms);
  list.appendChild(el("li", "nav-item nav-section-heading", t("nav.devices")));
  if (rooms === null) {
    list.appendChild(el("li", "nav-note", t("nav.devicesNoLayout")));
  }
  for (const room of model.rooms) {
    list.appendChild(roomItem(room, devices, cb));
  }
  if (model.unassigned.length > 0) {
    list.appendChild(unassignedItem(model.unassigned, devices, cb));
  }

  if (can(currentRole(), "device:write")) {
    const found = findPopup("P12");
    const live = found !== null && found.opener !== null;
    const item = live
      ? el("li", "nav-item nav-manage-devices")
      : el("li", "nav-item nav-manage-devices inert");
    item.appendChild(document.createTextNode(t("nav.manageDevices")));
    if (live) {
      item.title = t("nav.manageDevicesHint");
      item.addEventListener("click", () => openRegisteredPopup("P12"));
    } else {
      item.title = t("nav.manageDevicesInert");
    }
    list.appendChild(item);
  }

  if (can(currentRole(), "user:write")) {
    const found = findPopup("P13");
    const live = found !== null && found.opener !== null;
    const item = live
      ? el("li", "nav-item nav-users")
      : el("li", "nav-item nav-users inert");
    item.appendChild(document.createTextNode(t("nav.users")));
    if (live) {
      item.title = t("nav.usersHint");
      item.addEventListener("click", () => openRegisteredPopup("P13"));
    } else {
      item.title = t("nav.usersInert");
    }
    list.appendChild(item);
  }

  // Logs (O4): opens the audit-lane pop-up. Same inert-until-registered
  // discipline as the doorways — the shell knows the item; the alarms
  // package owns the surface. Unregistered = present, labeled, inert.
  const logsFound = findPopup("logs");
  const logsLive = logsFound !== null && logsFound.opener !== null;
  const logsItem = logsLive ? el("li", "nav-item nav-logs") : el("li", "nav-item nav-logs inert");
  logsItem.appendChild(document.createTextNode(t("nav.logs")));
  if (logsLive) {
    logsItem.title = t("nav.logsHint");
    logsItem.addEventListener("click", () => openRegisteredPopup("logs"));
  } else {
    logsItem.title = t("nav.logsInert");
  }
  list.appendChild(logsItem);

  // Ask (O5): opens the ask surface — the insights package owns it, the
  // shell only knows the item. Same discipline: unregistered = inert.
  const askFound = findPopup("ask");
  const askLive = askFound !== null && askFound.opener !== null;
  const askItem = askLive ? el("li", "nav-item nav-ask") : el("li", "nav-item nav-ask inert");
  askItem.appendChild(document.createTextNode(t("nav.ask")));
  if (askLive) {
    askItem.title = t("nav.askHint");
    askItem.addEventListener("click", () => openRegisteredPopup("ask"));
  } else {
    askItem.title = t("nav.askInert");
  }
  list.appendChild(askItem);

  // Simulator (O6): the sim lane's scenario menu — the simulator package
  // owns the surface, the shell only knows the item. ENGINEER-GATED: the
  // rung carries "sim:run" (CAPABILITY_RUNG), and a capability the
  // current role does not carry is ABSENT, never greyed (DESIGN #4). The
  // edge still decides FOR REAL (read:sim in policies.json); this gate
  // keeps the offered surface honest. Same inert-until-registered
  // discipline as Logs and Ask.
  if (can(currentRole(), "sim:run")) {
    const simFound = findPopup("sim");
    const simLive = simFound !== null && simFound.opener !== null;
    const simItem = simLive
      ? el("li", "nav-item nav-sim")
      : el("li", "nav-item nav-sim inert");
    simItem.appendChild(document.createTextNode(t("nav.sim")));
    if (simLive) {
      simItem.title = t("nav.simHint");
      simItem.addEventListener("click", () => openRegisteredPopup("sim"));
    } else {
      simItem.title = t("nav.simInert");
    }
    list.appendChild(simItem);
  }

  aside.appendChild(list);

  // Version badges — data, named not guessed (m6 R5 discipline). The
  // hierarchy payload declares its own versions; the shell just shows them.
  const versions = el("div", "nav-versions");
  const hv = hierarchy.hierarchy_version;
  const rv = hierarchy.registry_version;
  versions.textContent =
    hv !== null && rv !== null
      ? `hierarchy v${hv} · registry v${rv}`
      : t("state.empty");
  aside.appendChild(versions);
  return aside;
}

function header(data: ShellData, cb: ShellCallbacks): HTMLElement {
  const head = el("header", "topbar");

  // Brand block: placeholder logo + the locale title/subtitle. The logo is
  // a public/ asset (Mike, 2026-12-30): customize = replace the file, no
  // code change. It is a placeholder, NOT the plant's logo — it never
  // touches the naming guard. Runtime-configurable branding stays an open
  // scope decision (MISSION roll-in, Top 1).
  const brand = el("div", "brand");
  const logo = el("img", "brand-logo");
  logo.src = "/company_logo.jpg";
  logo.alt = t("app.logoAlt");
  brand.appendChild(logo);
  const brandText = el("div", "brand-text");
  brandText.appendChild(el("span", "brand-title", t("app.title")));
  brandText.appendChild(el("span", "brand-subtitle", t("app.subtitle")));
  brand.appendChild(brandText);
  head.appendChild(brand);

  const center = el("div", "topbar-center");
  center.appendChild(el("span", "as-of", `${t("shell.asOf")} ${data.kpis.as_of}`));
  const refresh = el("button", "refresh", "↻");
  refresh.type = "button";
  refresh.title = t("shell.refresh");
  refresh.addEventListener("click", cb.onRefresh);
  center.appendChild(refresh);
  head.appendChild(center);

  const right = el("div", "topbar-right");

  // Live-feed badge (m8 T2) — the ingestion lane's honest state: is the
  // bridge's broker link up, and has the hub spoken? This is NOT the
  // lane pill (that is attention: which world to look at); it is the
  // feed's own health, and the two stay distinct on purpose. The badge
  // says "running" ONLY after the hub has spoken — a lane that opened
  // but never streamed is not running (O6 flag #8b, discharged here).
  // The transport's own detail rides the tooltip when the lane is down:
  // the named error state, never a generic failure.
  const feedBadge = el("span", "feed-badge");
  feedBadge.setAttribute("role", "status");
  const paintFeed = (): void => {
    const s = getFeedState();
    feedBadge.className = `feed-badge feed-${s.kind}`;
    switch (s.kind) {
      case "running":
        feedBadge.textContent = t("feed.running");
        feedBadge.title = `${t("feed.runningHint")} · ${s.at}`;
        break;
      case "down":
        feedBadge.textContent = t("feed.down");
        feedBadge.title =
          s.detail !== null
            ? `${t("feed.downHint")} — ${s.detail}`
            : t("feed.downHint");
        break;
      case "reconnecting":
        feedBadge.textContent = t("feed.reconnecting");
        feedBadge.title = t("feed.reconnectingHint");
        break;
      case "unconfigured":
        feedBadge.textContent = t("feed.unconfigured");
        // The gateway's own words when it has them; the chrome's hint
        // otherwise. The 503's detail is the edge speaking — rendered
        // verbatim, never paraphrased.
        feedBadge.title =
          s.detail !== null ? s.detail : t("feed.unconfiguredHint");
        break;
      case "unreachable":
        feedBadge.textContent = t("feed.unreachable");
        feedBadge.title = s.detail;
        break;
      case "starting":
        feedBadge.textContent = t("feed.starting");
        feedBadge.title = t("feed.startingHint");
        break;
    }
  };
  paintFeed();
  feedUnsubscribers.push(onFeedChange(paintFeed));
  right.appendChild(feedBadge);

  // Lane pill (O6) — LIVE. The surface's lane switch: LIVE = the physical
  // fold, SIM = the sim lane (the scenario names itself after the pill
  // when one is on). Every role sees it (Q4): the lane is a fact about
  // ATTENTION, not a capability — the edge still decides FOR REAL what
  // each lane may serve (read:sim in policies.json), and a denial renders
  // by name, never as a silent fallback to the other lane.
  const pill = el("button", "lane-badge");
  pill.type = "button";
  const paintPill = (): void => {
    const sim = getLane() === "sim";
    const scenario = getScenario();
    pill.textContent = sim
      ? scenario !== null
        ? `${t("shell.laneSim")} · ${scenario}`
        : t("shell.laneSim")
      : t("shell.lanePhysical");
    pill.classList.toggle("lane-sim", sim);
    pill.title = t("shell.laneToggleHint");
    pill.setAttribute("aria-pressed", sim ? "true" : "false");
  };
  paintPill();
  pill.addEventListener("click", () => {
    setLane(getLane() === "physical" ? "sim" : "physical");
  });
  laneUnsubscribers.push(onLaneChange(paintPill));
  right.appendChild(pill);

  // Alert bell — LIVE (O4). Chrome, not domain: the shell merges every
  // package's bell() voice in recomputeBadges() and renders what comes
  // back — it never learns WHAT is alarming. The click opens the
  // notifications pop-up (P9), owned by the alarms package. Until the
  // first recompute lands the bell is quiet: no voice yet, not a
  // confident 0 (the fail-closed rule starts at boot, not at O4).
  bellHandle = mountBell(() => openRegisteredPopup("P9"));
  right.appendChild(bellHandle.el);

  // Identity chip (m8 T3) — who is at this screen. The O3 role
  // switcher is gone: the role scope now arrives WITH the session
  // (main.ts sets it at sign-in from the edge's own level, fail-closed),
  // and the chip shows the binding the edge minted — username verbatim,
  // level on its DESIGN §6.9 rung tone (the switcher's pill vocabulary,
  // carried over). Logout is main.ts's business (the callback owns the
  // transport); a refusal renders inline, the same discipline as a
  // name write. No session = no chip: the login view owns the screen
  // before the shell ever renders.
  const session = currentSession();
  if (session !== null) {
    const chip = el("div", "identity-chip");
    chip.title = t("shell.identityHint");
    chip.appendChild(el("span", "identity-name", session.username));
    const role = roleFromLevel(session.level);
    chip.appendChild(
      el(
        "span",
        `identity-level tone-${RUNG_TONE[ROLE_RUNG[role]]}`,
        t(`shell.${ROLE_LABEL_KEY[role]}`),
      ),
    );
    const refused = el("span", "identity-refused");
    refused.hidden = true;
    chip.appendChild(refused);
    const logout = el("button", "identity-logout", t("shell.logout"));
    logout.type = "button";
    logout.addEventListener("click", () => {
      void cb.onLogout().then((result) => {
        if (result.status === "refused") {
          refused.textContent = result.detail;
          refused.hidden = false;
        }
        // signedOut: the session listener (main.ts) swaps the login
        // view onto the screen — this chip goes with it.
      });
    });
    chip.appendChild(logout);
    right.appendChild(chip);
  }

  head.appendChild(right);
  return head;
}

export function renderShell(root: HTMLElement, data: ShellData, cb: ShellCallbacks): void {
  destroyShell();
  shellCallbacks = cb;

  root.replaceChildren();
  root.appendChild(header(data, cb));

  const body = el("div", "shell-body");
  body.appendChild(sidebar(data.hierarchy, data.devices, data.rooms, cb));
  const content = el("div", "content");
  content.appendChild(kpiStrip(data.kpis));
  // The windowed throughput chart rides WITH the fold (m8 T4 ruling
  // (a)): same /v1/kpis fetch as the strip, so tile and chart can
  // never disagree about what the twin said. The panel owns its
  // selector state (module-level in charts/throughput.ts) — the shell
  // stays thin.
  content.appendChild(throughputPanel(data.kpis));

  // Dashboard skeleton: doorway tab row + registry panels. The shell knows
  // the chrome and the mount points; what fills the panels is the
  // packages' business, through the registry alone.
  const main = el("main", "dashboard");
  main.appendChild(tabRow());
  const panels = el("div", "panels");
  main.appendChild(panels);
  content.appendChild(main);
  body.appendChild(content);
  root.appendChild(body);

  // Pop-up mount point — the primitive appends here, one at a time.
  popupHost = el("div", "popup-mount");
  root.appendChild(popupHost);

  // Registry wiring: panels first (the floor mounts its scene), then the
  // shell's own health panel, then the badge watchers.
  const panelCtx: PanelCtx = {
    openPopup: (popupId, args) => openRegisteredPopup(popupId, args),
    refresh: recomputeBadges,
    reloadDevices,
    reloadDevicesMailbox,
  };
  for (const pkg of packages()) {
    for (const mount of pkg.panels ?? []) {
      const host = el("div", "panel-host");
      panels.appendChild(host);
      panelHandles.push(mount.mount(host, panelCtx));
    }
  }
  panels.appendChild(healthPanel(data.perception));

  for (const pkg of packages()) {
    if (pkg.watch !== undefined) {
      badgeUnsubscribers.push(pkg.watch(recomputeBadges));
    }
  }
  recomputeBadges();
}