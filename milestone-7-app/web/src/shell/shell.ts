// The shell (DESIGN §2): header, sidebar nav, KPI strip, dashboard
// skeleton. This module owns NO domain knowledge — every plant-shaped
// thing it renders arrives from /v1/ or from locales/en.json.
//
// Placeholders that are inert ON PURPOSE (wired in later gates):
//   - alert bell        → O3 (alarms/findings)
//   - lane badge        → O4/O6 (lane naming, SIM badge)
//   - role switcher     → O3 (RBAC-scoped rendering)
// They render, they are labeled, they do nothing. Present, not fake.

import { t } from "../i18n/index.ts";
import { buildNav, type NavModel } from "../nav.ts";
import { cycleTile, energyTile, gatePassTile, oeeTile, wipAgeTile, type TileValue } from "../kpi.ts";
import { perceptionRows, schemaLine, summaryLine } from "../perception.ts";
import { fmtClock } from "../format.ts";
import type {
  HealthResponse,
  HierarchyResponse,
  KpisResponse,
  PerceptionLoad,
} from "../api/client.ts";

export interface ShellData {
  kpis: KpisResponse;
  hierarchy: HierarchyResponse;
  health: HealthResponse;
  perception: PerceptionLoad;
}

export interface ShellCallbacks {
  onRefresh(): void;
}

const ROLES = ["roleViewer", "roleOperator", "roleEngineer"] as const;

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
  // Energy: the virtual meter's stream (O1 scope change). The fold's
  // union decides — numbers with the modeled label, or the reason it
  // cannot answer. The tile renders whichever arm arrived.
  strip.appendChild(tile(t("kpi.energy"), energyTile(k), t("kpi.energyNoData")));
  return strip;
}

function sidebar(nav: NavModel, hierarchy: HierarchyResponse): HTMLElement {
  const aside = el("aside", "sidebar");
  aside.appendChild(el("div", "nav-heading", t("shell.nav")));

  const list = el("ul", "nav-list");
  const overview = el("li", "nav-item nav-overview", t("nav.overview"));
  list.appendChild(overview);
  for (const node of nav.nodes) {
    const item = el("li", "nav-item", node.name);
    item.dataset.level = node.level;
    item.style.paddingLeft = `${0.75 + node.depth * 0.9}rem`;
    item.title = `${node.id} · ${node.level}`;
    list.appendChild(item);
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

  const brand = el("div", "brand");
  brand.appendChild(el("span", "brand-title", t("app.title")));
  brand.appendChild(el("span", "brand-subtitle", t("app.subtitle")));
  head.appendChild(brand);

  const center = el("div", "topbar-center");
  center.appendChild(el("span", "as-of", `${t("shell.asOf")} ${data.kpis.as_of}`));
  const refresh = el("button", "refresh", "↻");
  refresh.type = "button";
  refresh.title = "Refresh";
  refresh.addEventListener("click", cb.onRefresh);
  center.appendChild(refresh);
  head.appendChild(center);

  const right = el("div", "topbar-right");

  // Lane badge — placeholder. LIVE is honest today (we read the real log);
  // O4/O6 name the lane formally and grow the SIM badge.
  right.appendChild(el("span", "lane-badge", t("shell.lane")));

  // Alert bell — placeholder. Inert until O3 wires alarms/findings.
  const bell = el("button", "bell", "🔔");
  bell.type = "button";
  bell.title = t("shell.alertsPlaceholder");
  bell.setAttribute("aria-label", t("shell.alerts"));
  right.appendChild(bell);

  // Role switcher — placeholder. O3 renders per-policy; today it shows
  // the three roles and changes nothing.
  const roleBox = el("div", "role-switcher");
  roleBox.title = t("shell.roleSwitcherHint");
  for (const role of ROLES) {
    const btn = el("button", "role-btn", t(`shell.${role}`));
    btn.type = "button";
    roleBox.appendChild(btn);
  }
  right.appendChild(roleBox);

  head.appendChild(right);
  return head;
}

function dashboard(data: ShellData): HTMLElement {
  const main = el("main", "dashboard");

  // Dashboard skeleton with the tab-row doorway: the registry exists, it
  // is EMPTY at O1. O2 registers Orders + Traceability through this same
  // door — no new chrome.
  const tabRow = el("div", "tab-row");
  tabRow.appendChild(el("span", "tab active", t("nav.overview")));
  main.appendChild(tabRow);

  const panels = el("div", "panels");

  // Perception health — the trichotomy panel (O1 scope change: the doc
  // now has a /v1/ route). The panel renders the doc's states verbatim;
  // when the twin cannot say (no ingest log wired), it says THAT instead
  // of hiding the gap or faking a doc.
  const healthPanel = el("section", "panel panel-health");
  healthPanel.appendChild(el("h2", "panel-title", t("health.title")));
  if (!data.perception.ok) {
    healthPanel.appendChild(
      el("p", "panel-warning", t("health.unavailableNote")),
    );
    healthPanel.appendChild(
      el("p", "panel-detail", data.perception.detail),
    );
  } else {
    const doc = data.perception.doc;
    if (doc.torn_tail) {
      healthPanel.appendChild(
        el("p", "panel-warning", t("health.tornTail")),
      );
    }
    if (doc.corrupt_lines.length > 0) {
      healthPanel.appendChild(
        el("p", "panel-warning",
           `${t("health.corruptLines")}: ${doc.corrupt_lines.join(", ")}`),
      );
    }
    const summary = summaryLine(doc);
    healthPanel.appendChild(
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
      healthPanel.appendChild(line);
    }
    // Provenance, visible: which stream, which schema era.
    healthPanel.appendChild(
      el("p", "panel-detail", `${schemaLine(doc.schema)} · ${doc.log}`),
    );
    if (doc.schema.stale) {
      healthPanel.appendChild(
        el("p", "panel-warning", t("health.schemaStale")),
      );
    }
  }
  panels.appendChild(healthPanel);

  const empty = el("section", "panel");
  empty.appendChild(el("p", "panel-empty", t("state.empty")));
  panels.appendChild(empty);

  main.appendChild(panels);
  return main;
}

export function renderShell(root: HTMLElement, data: ShellData, cb: ShellCallbacks): void {
  const nav = buildNav(data.hierarchy);

  root.replaceChildren();
  root.appendChild(header(data, cb));

  const body = el("div", "shell-body");
  body.appendChild(sidebar(nav, data.hierarchy));
  const content = el("div", "content");
  content.appendChild(kpiStrip(data.kpis));
  content.appendChild(dashboard(data));
  body.appendChild(content);
  root.appendChild(body);
}