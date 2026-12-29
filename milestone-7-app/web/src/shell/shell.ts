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
// The role switcher is LIVE (O3): it re-renders the shell from the
// current role — no page reload, no refetch. The role is UI state; the
// edge (policies.json) still makes the real decisions.

import { t } from "../i18n/index.ts";
import { buildNav, type NavModel } from "../nav.ts";
import { cycleTile, energyTile, gatePassTile, oeeTile, wipAgeTile, type TileValue } from "../kpi.ts";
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
  ROLES,
  ROLE_RUNG,
  RUNG_TONE,
  can,
  currentRole,
  setRole,
  type Role,
} from "../registry/roles.ts";
import { getLane, getScenario, setLane, onLaneChange } from "../lane.ts";
import { openPopup as openPopupPrimitive, type PopupHandle } from "./popup.ts";
import { mergeBell, mountBell, type BellHandle } from "./bell.ts";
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

/** Tear the previous render down: panels, watchers, pop-ups. Safe to call
 * when nothing is mounted (boot failure path). */
export function destroyShell(): void {
  for (const handle of panelHandles) handle.destroy();
  panelHandles = [];
  for (const unsub of badgeUnsubscribers) unsub();
  badgeUnsubscribers = [];
  for (const unsub of laneUnsubscribers) unsub();
  laneUnsubscribers = [];
  badgeSpans = new Map();
  activePopup?.close();
  activePopup = null;
  popupHost = null;
  bellHandle = null;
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

  const brand = el("div", "brand");
  brand.appendChild(el("span", "brand-title", t("app.title")));
  brand.appendChild(el("span", "brand-subtitle", t("app.subtitle")));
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

  // Role switcher (O3) — live. Clicking re-renders the shell under the
  // new role (main.ts subscribes to onRoleChange); no reload, no refetch.
  // Each pill carries its rung's DESIGN §6.9 tone; the active role is
  // pressed. Gated surfaces (alarm ack/resolve, sim lane) arrive with
  // O4/O6 and consult can() — until then all three roles see the same
  // read-only shell, which is the truth today, not a stub.
  const roleBox = el("div", "role-switcher");
  roleBox.title = t("shell.roleSwitcherHint");
  for (const role of ROLES) {
    const active = role === currentRole();
    const btn = el(
      "button",
      `role-btn tone-${RUNG_TONE[ROLE_RUNG[role]]}${active ? " active" : ""}`,
      t(`shell.${ROLE_LABEL_KEY[role]}`),
    );
    btn.type = "button";
    btn.setAttribute("aria-pressed", active ? "true" : "false");
    btn.addEventListener("click", () => setRole(role));
    roleBox.appendChild(btn);
  }
  right.appendChild(roleBox);

  head.appendChild(right);
  return head;
}

export function renderShell(root: HTMLElement, data: ShellData, cb: ShellCallbacks): void {
  destroyShell();
  const nav = buildNav(data.hierarchy);

  root.replaceChildren();
  root.appendChild(header(data, cb));

  const body = el("div", "shell-body");
  body.appendChild(sidebar(nav, data.hierarchy));
  const content = el("div", "content");
  content.appendChild(kpiStrip(data.kpis));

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