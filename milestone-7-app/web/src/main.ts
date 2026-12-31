// Bootstrap: the shell's whole life is a handful of GETs, a render, and an
// error state with a retry. LIVE on load (Q-default): no polling, no
// websocket — the refresh button re-runs the same path. If /v1/ is
// unreachable, the shell says so plainly; it never shows a stale skeleton
// as if it were live.

import "./styles.css";
import { getJson, postJson, ApiError } from "./api/client.ts";
import type {
  DevicesResponse,
  HealthResponse,
  HierarchyResponse,
  KpisResponse,
  NameWriteBody,
  PerceptionHealthResponse,
  PerceptionLoad,
} from "./api/client.ts";
import {
  renderShell,
  destroyShell,
  type ShellData,
  type NameWriteResult,
} from "./shell/shell.ts";
import { register } from "./registry/registry.ts";
import { onRoleChange } from "./registry/roles.ts";
import { setDevices, toRoomLabels, type RoomLabel } from "./devices.ts";
import { floorPackage } from "./packages/floor/index.ts";
import { ordersPackage } from "./packages/orders/index.ts";
import { alarmsPackage } from "./packages/alarms/index.ts";
import { qualityPackage } from "./packages/quality/index.ts";
import { insightsPackage } from "./packages/insights/index.ts";
import { simulatorPackage } from "./packages/simulator/index.ts";
import { devicesPackage } from "./packages/devices/index.ts";
import { t } from "./i18n/index.ts";

// The role is chrome, not data (O3): switching re-renders the shell from
// the LAST good ShellData — no refetch, no reload. A refetch would lie
// about why the surface changed. The edge makes the real decisions; this
// only keeps the offered surface honest about the current role.
let lastData: ShellData | null = null;
let rerender: (() => void) | null = null;

function showError(root: HTMLElement, err: unknown, onRetry: () => void): void {
  // A failed refresh after a good render must not leave orphaned panels
  // polling detached DOM — tear the previous shell down first.
  destroyShell();
  root.replaceChildren();
  const box = document.createElement("div");
  box.className = "error-state";
  const title = document.createElement("h1");
  title.textContent = t("state.error");
  box.appendChild(title);
  const detail = document.createElement("p");
  detail.className = "error-detail";
  detail.textContent = err instanceof ApiError ? err.message : String(err);
  box.appendChild(detail);
  const hint = document.createElement("p");
  hint.className = "error-hint";
  hint.textContent = t("state.errorHint");
  box.appendChild(hint);
  const retry = document.createElement("button");
  retry.className = "retry";
  retry.type = "button";
  retry.textContent = t("state.retry");
  retry.addEventListener("click", onRetry);
  box.appendChild(retry);
  root.appendChild(box);
}

/** The perception-health load: the doc, or the honest gap. This one
 * never rejects — the route's 503 ("unknown is not healthy") is a state
 * the panel renders, not a failure that should take the whole shell down
 * with it. Everything else still lives in the Promise.all below. */
async function loadPerception(): Promise<PerceptionLoad> {
  try {
    const doc = await getJson<PerceptionHealthResponse>(
      "/v1/perception-health",
    );
    return { ok: true, doc };
  } catch (err) {
    const status = err instanceof ApiError ? err.status : null;
    const detail = err instanceof ApiError ? err.message : String(err);
    return { ok: false, status, detail };
  }
}

/** The sidebar's room list — layout order + labels, nothing else. The
 * floor package validates the FULL layout for the scene; a layout that
 * cannot be read degrades the devices section to an honest gap (rooms:
 * null — every placed device lands unassigned, named), it never takes
 * the shell down with it. */
async function loadRooms(): Promise<RoomLabel[] | null> {
  try {
    return toRoomLabels(await getJson<unknown>("/v1/layout"));
  } catch {
    return null;
  }
}

async function load(root: HTMLElement): Promise<void> {
  const loading = document.createElement("div");
  loading.className = "loading-state";
  loading.textContent = t("state.loading");
  root.replaceChildren(loading);

  try {
    // The devices doc is HARD (O7): /v1/devices always answers (an
    // honest empty rides notes), so a failure here is a broken surface —
    // the same posture as kpis/hierarchy/health. Rooms are soft: the
    // sidebar degrades honestly, the floor's own fetch fails loudly.
    const [kpis, hierarchy, health, perception, devicesDoc, rooms] =
      await Promise.all([
        getJson<KpisResponse>("/v1/kpis"),
        getJson<HierarchyResponse>("/v1/hierarchy"),
        getJson<HealthResponse>("/v1/health"),
        loadPerception(),
        getJson<DevicesResponse>("/v1/devices"),
        loadRooms(),
      ]);
    setDevices(devicesDoc.devices);
    const data: ShellData = {
      kpis,
      hierarchy,
      health,
      perception,
      devices: devicesDoc.devices,
      rooms,
    };
    lastData = data;
    const callbacks = {
      onRefresh: () => void load(root),
      onDevicesRefresh: reloadDevices,
      onDevicesMailboxRefresh: reloadDevicesMailbox,
      onNameWrite: writeName,
    };
    rerender = () => {
      // Role changed: re-render under the cached data. If the data went
      // stale meanwhile, the ↻ button is one click away and tells the
      // truth about its own age — the role switch does not pretend to
      // refresh anything.
      if (lastData !== null) {
        renderShell(root, lastData, callbacks);
      }
    };
    renderShell(root, data, callbacks);
  } catch (err) {
    lastData = null;
    rerender = null;
    setDevices(null);
    showError(root, err, () => void load(root));
  }
}

/** The devices refetch transport (O7) — shared by both reload arms:
 * refold the doc, carry it into lastData (when a shell exists), and
 * reinstall it in the mailbox. */
async function refetchDevices(): Promise<DevicesResponse> {
  const doc = await getJson<DevicesResponse>("/v1/devices");
  if (lastData !== null) {
    lastData = { ...lastData, devices: doc.devices };
  }
  setDevices(doc.devices);
  return doc;
}

/** The devices refetch (O7): refold the doc, reinstall it in the
 * mailbox, re-render from the new data. A successful write calls this —
 * teardown closes the writing pop-up (acceptable for rare writes) and
 * the surface comes back carrying the new fold. Rejects when the refetch
 * itself fails; the caller renders THAT honestly. No shell rendered =
 * nothing to refresh: the write landed and the error state already tells
 * the truth. */
async function reloadDevices(): Promise<void> {
  if (lastData === null) return;
  await refetchDevices();
  rerender?.();
}

/** The mailbox-only refetch (O7's 409 arm): refold the doc and
 * reinstall it in the mailbox — NO re-render. The caller is the floor's
 * placement banner after a stale-base refusal: the edge's words must
 * stay on screen, and a re-render would remount the panel (the refusal
 * lives in mount-local state and would die with the old DOM). The
 * mailbox update IS the recovery: the next arm reads the CURRENT
 * version, so the operator's next pick lands instead of 409ing again. */
async function reloadDevicesMailbox(): Promise<void> {
  await refetchDevices();
}

/** The display-name write (O7 #11): post it, refetch on success. The
 * shell owns the wording; this owns the transport. A refusal comes back
 * as the edge's words verbatim (409 names the current names version);
 * a landed write refetches FIRST — the re-render carries the new name
 * before the result resolves — and a landed-write-but-failed-refetch is
 * its own honest arm (↻ is the recovery; a retry would apply twice). */
async function writeName(body: NameWriteBody): Promise<NameWriteResult> {
  try {
    await postJson("/v1/names", body);
  } catch (err) {
    const detail =
      err instanceof ApiError && err.detail !== null
        ? err.detail
        : err instanceof Error
          ? err.message
          : String(err);
    return { status: "refused", detail };
  }
  try {
    await reloadDevices();
    return { status: "saved" };
  } catch {
    return { status: "savedRefreshFailed" };
  }
}

function boot(): void {
  const root = document.getElementById("app");
  if (root === null) {
    throw new Error("index.html is missing #app");
  }
  // Registration order matters: the floor package is the replay store's
  // writer (boot + poll), orders and alarms read through it. Floor first,
  // always. The alarms package's call ALSO starts its live-scan poll —
  // the registry has no boot hook, the registration IS the boot.
  // Quality and insights (O5) follow: both read through the replay
  // store, so they register after the writer that fills it.
  register(floorPackage());
  register(ordersPackage());
  register(alarmsPackage());
  register(qualityPackage());
  register(insightsPackage());
  // Devices (O7): reads the devices mailbox (main.ts is its one writer)
  // and the replay store for P10's history strips — registers with the
  // other readers, after floor (the store's writer) and before the
  // simulator (which writes lane mailboxes).
  register(devicesPackage());
  // Simulator (O6): pop-ups only — the scenario menu and the what-if
  // report. Registered last: it reads the lane mailbox that the shell's
  // pill and its own toggles write, and the floor's poll is its reader.
  register(simulatorPackage());
  // One subscription for the shell's whole life: role change -> re-render
  // from the last good data (O3). The unsubscribe is never needed — the
  // subscription dies with the page.
  onRoleChange(() => rerender?.());
  void load(root);
}

boot();