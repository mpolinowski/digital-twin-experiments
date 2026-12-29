// Bootstrap: the shell's whole life is three GETs, a render, and an error
// state with a retry. LIVE on load (Q-default): no polling, no websocket —
// the refresh button re-runs the same path. If /v1/ is unreachable, the
// shell says so plainly; it never shows a stale skeleton as if it were live.

import "./styles.css";
import { getJson, ApiError } from "./api/client.ts";
import type {
  HealthResponse,
  HierarchyResponse,
  KpisResponse,
  PerceptionHealthResponse,
  PerceptionLoad,
} from "./api/client.ts";
import { renderShell, destroyShell, type ShellData } from "./shell/shell.ts";
import { register } from "./registry/registry.ts";
import { onRoleChange } from "./registry/roles.ts";
import { floorPackage } from "./packages/floor/index.ts";
import { ordersPackage } from "./packages/orders/index.ts";
import { alarmsPackage } from "./packages/alarms/index.ts";
import { qualityPackage } from "./packages/quality/index.ts";
import { insightsPackage } from "./packages/insights/index.ts";
import { simulatorPackage } from "./packages/simulator/index.ts";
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

async function load(root: HTMLElement): Promise<void> {
  const loading = document.createElement("div");
  loading.className = "loading-state";
  loading.textContent = t("state.loading");
  root.replaceChildren(loading);

  try {
    const [kpis, hierarchy, health, perception] = await Promise.all([
      getJson<KpisResponse>("/v1/kpis"),
      getJson<HierarchyResponse>("/v1/hierarchy"),
      getJson<HealthResponse>("/v1/health"),
      loadPerception(),
    ]);
    const data: ShellData = { kpis, hierarchy, health, perception };
    lastData = data;
    const callbacks = { onRefresh: () => void load(root) };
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
    showError(root, err, () => void load(root));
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