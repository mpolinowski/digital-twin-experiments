// Bootstrap: the shell's whole life is three GETs, a render, and an error
// state with a retry. LIVE on load (Q-default): no polling, no websocket —
// the refresh button re-runs the same path. If /v1/ is unreachable, the
// shell says so plainly; it never shows a stale skeleton as if it were live.

import "./styles.css";
import { getJson, ApiError } from "./api/client.ts";
import type { HealthResponse, HierarchyResponse, KpisResponse } from "./api/client.ts";
import { renderShell, type ShellData } from "./shell/shell.ts";
import { t } from "./i18n/index.ts";

function showError(root: HTMLElement, err: unknown, onRetry: () => void): void {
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

async function load(root: HTMLElement): Promise<void> {
  const loading = document.createElement("div");
  loading.className = "loading-state";
  loading.textContent = t("state.loading");
  root.replaceChildren(loading);

  try {
    const [kpis, hierarchy, health] = await Promise.all([
      getJson<KpisResponse>("/v1/kpis"),
      getJson<HierarchyResponse>("/v1/hierarchy"),
      getJson<HealthResponse>("/v1/health"),
    ]);
    const data: ShellData = { kpis, hierarchy, health };
    renderShell(root, data, { onRefresh: () => void load(root) });
  } catch (err) {
    showError(root, err, () => void load(root));
  }
}

function boot(): void {
  const root = document.getElementById("app");
  if (root === null) {
    throw new Error("index.html is missing #app");
  }
  void load(root);
}

boot();