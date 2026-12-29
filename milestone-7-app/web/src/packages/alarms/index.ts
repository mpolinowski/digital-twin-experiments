// The alarms package (O4) — the operator's decision surface: the bell's
// pop-up (P9), the maintenance pop-up (P5), the event-log pop-up (P7) and
// the Logs surface (the audit lane, opened from the sidebar).
//
// WHAT THIS PACKAGE OWNS:
//   - the live scan + audit-lane poll (state.ts — started here, because
//     the registry has no boot hook: the package call IS the boot, the
//     floor's discipline)
//   - the bell's voice (bellState) and the watch hook that keeps the badge
//     honest when the poll lands between renders
//   - four openers. All of them render WHAT THE TWIN SENT: violations are
//     the scan's firing set, decisions are the lane's rows, events are the
//     log's records. No sentence is composed that the backend didn't send
//     (text.ts labels kinds and fields; it never writes prose).
//
// THE ONE WRITE (Q7 scope): ack + resolve, per row, on P9 — gated by
// can(role, "alarm:ack"/"alarm:resolve") in the UI, decided FOR REAL by
// the edge (policies.json). No mute, no snooze, no bulk, no undo (Q7):
// a decision is a statement, and statements don't have an un-send button.
//
// MOTION HONESTY:
//   - the bell counts UNACKED firing violations; a failed scan makes it
//     say UNKNOWN ("!"), never a confident 0
//   - a violation whose time the twin never states shows "—" — the scan
//     time is not a violation time
//   - P9 does NOT re-render on every poll while open (a search box that
//     rebuilds itself under the cursor is a broken search box); it
//     re-renders on open, on filters, and after its own writes. The bell
//     underneath stays live either way.
//   - the Logs surface omits DESIGN §6.6's Value and As columns: the audit
//     lane carries neither field. Absent is rendered absent, never hidden.

import { t } from "../../i18n/index.ts";
import { can, currentRole } from "../../registry/roles.ts";
import type { Package, PopupCtx, PopupOpener } from "../../registry/registry.ts";
import type { AuditEntry, Violation } from "../../api/client.ts";
import { replay } from "../floor/state.ts";
import { isSim } from "../../lane.ts";
import {
  alarmsSnapshot,
  auditNewestFirst,
  bellState,
  decide,
  onAlarmsChange,
  p5Groups,
  p9Visible,
  refreshAlarms,
  startAlarmsPolling,
  type P9Row,
  type P9Tab,
} from "./state.ts";
import {
  eventPlain,
  fieldFacts,
  kindLabel,
  violationTime,
  wallClock,
} from "./text.ts";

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

/** "—" for a fact the twin never stated. The surface's honest zero. */
const NO_FACT = "—";

// --- P9: the notifications modal (the bell's pop-up) ------------------------------

const TAB_KEY: Record<P9Tab, string> = {
  active: "popup.p9.tabActive",
  new: "popup.p9.tabNew",
  all: "popup.p9.tabAll",
};

const SEVERITY_CHIP: Array<{ sev: string | null; key: string }> = [
  { sev: null, key: "popup.p9.chipAll" },
  { sev: "high", key: "popup.p9.chipErrors" },
  { sev: "medium", key: "popup.p9.chipWarnings" },
  { sev: "low", key: "popup.p9.chipMessages" },
];

const p9Opener: PopupOpener = (_args, ctx) => {
  const body = ctx.handle.body();
  body.replaceChildren();

  // The sim lane has no alarm surface (O6): the gateway serves /v1/alarms
  // and /v1/audit by name on the physical lane alone. Named gap, never a
  // stale board dressed as live — and the bell is quiet for the same
  // reason (bellState reads the same state).
  if (isSim()) {
    body.appendChild(el("p", "panel-note", t("alarms.simLaneGap")));
    return;
  }

  // The modal's UI state — closure, not a store: it dies with the pop-up.
  let tab: P9Tab = "active"; // DESIGN §11's default: Active first
  let severity: string | null = null;
  let subject: string | null = null;
  let query = "";
  let actionError: string | null = null;

  const toolbar = el("div", "p9-toolbar");
  const filters = el("div", "p9-filters");
  const tableHost = el("div", "p9-table-host");
  body.appendChild(toolbar);
  body.appendChild(filters);
  body.appendChild(tableHost);

  // --- the process filter (built with the toolbar: subjects come from
  // the scan, and the scan is re-read on every re-render of the chrome) ---
  const buildFilters = (): void => {
    filters.replaceChildren();

    const st = alarmsSnapshot();
    const subjects = [...new Set(st.violations.map((v) => v.subject))].sort();

    const processSel = el("select", "p9-select");
    const allOpt = el("option", undefined, t("popup.p9.allProcesses"));
    allOpt.value = "";
    processSel.appendChild(allOpt);
    for (const s of subjects) {
      const opt = el("option", undefined, s);
      opt.value = s;
      processSel.appendChild(opt);
    }
    processSel.value = subject ?? "";
    processSel.addEventListener("change", () => {
      subject = processSel.value === "" ? null : processSel.value;
      renderTable();
    });
    filters.appendChild(processSel);

    const search = el("input", "p9-search");
    search.type = "search";
    search.placeholder = t("popup.p9.searchPlaceholder");
    search.value = query;
    search.addEventListener("input", () => {
      query = search.value;
      renderTable(); // ONLY the table: the input keeps its focus
    });
    filters.appendChild(search);
  };

  // --- severity chips: the counts are the rows each chip would show ------
  const buildChips = (): void => {
    toolbar.replaceChildren();
    const st = alarmsSnapshot();
    for (const chip of SEVERITY_CHIP) {
      const count = p9Visible(st, {
        tab,
        severity: chip.sev,
        subject,
      }).length;
      const btn = el(
        "button",
        `p9-chip${severity === chip.sev ? " active" : ""}`,
        `${t(chip.key)} · ${count}`,
      );
      btn.type = "button";
      if (chip.sev !== null) btn.dataset.severity = chip.sev;
      btn.addEventListener("click", () => {
        severity = chip.sev;
        buildChips();
        renderTable();
      });
      toolbar.appendChild(btn);
    }
  };

  // --- the decision buttons: gated in the UI, decided at the edge --------
  const decideBtn = (
    action: "ack" | "resolve",
    v: Violation,
  ): HTMLElement => {
    const cap = action === "ack" ? "alarm:ack" : "alarm:resolve";
    const allowed = can(currentRole(), cap);
    const btn = el(
      "button",
      `p9-decide p9-decide-${action}`,
      t(`alarms.action.${action}`),
    );
    btn.type = "button";
    if (!allowed) {
      btn.disabled = true;
      btn.title = t("alarms.needRole");
      return btn;
    }
    btn.addEventListener("click", () => {
      void (async () => {
        try {
          await decide(action, { kind: "violation", id: v.id });
          actionError = null;
          buildChips();
          renderTable();
          ctx.refresh(); // the bell + badges follow the fresh state
        } catch (err) {
          // The edge's own words, verbatim — a refusal is information.
          actionError =
            err instanceof Error ? err.message : String(err);
          renderTable();
        }
      })();
    });
    return btn;
  };

  // --- the table ------------------------------------------------------------
  const renderTable = (): void => {
    tableHost.replaceChildren();
    const st = alarmsSnapshot();

    if (st.status === "error" && st.errorDetail !== null) {
      tableHost.appendChild(
        el("p", "panel-warning", `${t("alarms.scanFailed")}: ${st.errorDetail}`),
      );
    }
    if (actionError !== null) {
      tableHost.appendChild(el("p", "panel-warning", actionError));
    }

    // Structural filters (tab/severity/subject) are pure; the search
    // matches rendered text — kind labels included — so it runs here.
    let rows: P9Row[] = p9Visible(st, { tab, severity, subject });
    if (query !== "") {
      const q = query.toLowerCase();
      rows = rows.filter(({ v }) =>
        `${v.id} ${kindLabel(v.kind)} ${v.subject} ${v.check} ${fieldFacts(v)}`
          .toLowerCase()
          .includes(q),
      );
    }

    if (rows.length === 0) {
      const emptyKey =
        st.violations.length === 0
          ? "alarms.empty.allClear"
          : tab === "new"
            ? "alarms.empty.noNew"
            : tab === "active"
              ? "alarms.empty.noActive"
              : "alarms.empty.noMatches";
      tableHost.appendChild(el("p", "panel-empty", t(emptyKey)));
      return;
    }

    const table = el("table", "alarm-table");
    const head = el("thead");
    const headRow = el("tr");
    for (const col of ["alarms.th.time", "alarms.th.process", "alarms.th.message", "alarms.th.status", "alarms.th.action"]) {
      headRow.appendChild(el("th", undefined, t(col)));
    }
    head.appendChild(headRow);
    table.appendChild(head);

    const tbody = el("tbody");
    for (const { v, lifecycle } of rows) {
      const tr = el("tr");
      tr.appendChild(el("td", "alarm-time", violationTime(v) ?? NO_FACT));
      tr.appendChild(el("td", undefined, v.subject));

      const msg = el("td", "alarm-msg");
      msg.title = `${v.id} · ${v.check}`;
      msg.appendChild(el("span", "alarm-msg-kind", kindLabel(v.kind)));
      const facts = fieldFacts(v);
      if (facts !== "") {
        msg.appendChild(el("span", "alarm-msg-facts", facts));
      }
      tr.appendChild(msg);

      tr.appendChild(
        el("td", undefined, t(`alarms.status.${lifecycle}`)),
      );

      const actionCell = el("td", "alarm-actions");
      if (lifecycle !== "resolved") {
        // Ack only while New; Resolve while unresolved. Resolved rows have
        // nothing left to decide — and no undo exists (Q7).
        if (lifecycle === "new") actionCell.appendChild(decideBtn("ack", v));
        actionCell.appendChild(decideBtn("resolve", v));
      }
      tr.appendChild(actionCell);

      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    tableHost.appendChild(table);
  };

  // --- tabs: the shell resolved the labels; this opener owns the wiring --
  const tabOf = new Map<string, P9Tab>(
    (Object.keys(TAB_KEY) as P9Tab[]).map((id) => [t(TAB_KEY[id]), id]),
  );
  const buttons = Array.from(
    ctx.handle.el.querySelectorAll<HTMLButtonElement>(".popup-tab"),
  );
  const select = (label: string): void => {
    ctx.handle.selectTab(label);
    const id = tabOf.get(label);
    if (id !== undefined) {
      tab = id;
      buildChips();
      renderTable();
    }
  };
  for (const btn of buttons) {
    btn.addEventListener("click", () => select(btn.textContent ?? ""));
  }

  buildFilters();
  buildChips();
  select(buttons[0]?.textContent ?? ""); // DESIGN §11: Active is the default
};

// --- P5: the maintenance pop-up (doorway: Maintenance) -----------------------------

const p5Opener: PopupOpener = (_args, ctx) => {
  const body = ctx.handle.body();
  body.replaceChildren();
  const st = alarmsSnapshot();

  if (st.status === "error" && st.errorDetail !== null) {
    body.appendChild(
      el("p", "panel-warning", `${t("alarms.scanFailed")}: ${st.errorDetail}`),
    );
  }

  // The urgency taxonomy (DESIGN §4 P5): Now/Soon/Planned, all three
  // always visible — a missing section would hide that there is nothing.
  const GROUP_KEY: Record<string, string> = {
    high: "popup.p5.groupNow",
    medium: "popup.p5.groupSoon",
    low: "popup.p5.groupPlanned",
  };
  for (const group of p5Groups(st)) {
    body.appendChild(
      el(
        "div",
        "popup-section-title",
        `${t(GROUP_KEY[group.severity])} · ${group.violations.length}`,
      ),
    );
    if (group.violations.length === 0) continue;

    const table = el("table", "alarm-table");
    const headRow = el("tr");
    for (const col of ["popup.p5.thTask", "popup.p5.thRoom", "popup.p5.thWhen"]) {
      headRow.appendChild(el("th", undefined, t(col)));
    }
    table.appendChild(el("thead", undefined)).appendChild(headRow);
    const tbody = el("tbody");
    for (const v of group.violations) {
      const tr = el("tr");
      const task = el("td", "alarm-msg");
      task.title = `${v.id} · ${v.check}${fieldFacts(v) === "" ? "" : ` · ${fieldFacts(v)}`}`;
      task.appendChild(el("span", "alarm-msg-kind", kindLabel(v.kind)));
      tr.appendChild(task);
      tr.appendChild(el("td", undefined, v.subject));
      tr.appendChild(el("td", "alarm-time", violationTime(v) ?? NO_FACT));
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    body.appendChild(table);
  }

  // Advisory findings — the watchdog's sidecar, appended as ITS OWN class
  // of row (DESIGN §4 P5: "order a delivery" rows stay advisory). They
  // are never folded into the urgency groups: a recommendation is not a
  // task the twin will execute.
  body.appendChild(el("div", "popup-section-title", t("popup.p5.advisoryTitle")));
  const rs = replay.get();
  if (!rs.ready) {
    body.appendChild(el("p", "panel-note", t("popup.p5.findingsPending")));
  } else if (rs.sidecar.length === 0) {
    // The route's own reason for the emptiness, when it gave one.
    body.appendChild(
      el("p", "panel-note", rs.findingsNote ?? t("popup.p5.noFindings")),
    );
  } else {
    const table = el("table", "alarm-table alarm-table-advisory");
    const headRow = el("tr");
    for (const col of ["popup.p5.thFinding", "popup.p5.thWhen"]) {
      headRow.appendChild(el("th", undefined, t(col)));
    }
    table.appendChild(el("thead", undefined)).appendChild(headRow);
    const tbody = el("tbody");
    for (const f of rs.sidecar) {
      const tr = el("tr");
      const cell = el("td", "alarm-msg");
      cell.appendChild(
        el("span", "alarm-msg-kind", f.sentence ?? f.source ?? f.finding_id),
      );
      cell.appendChild(
        el("span", "alarm-msg-facts", `${f.finding_id}${f.source !== undefined ? ` · ${f.source}` : ""}`),
      );
      tr.appendChild(cell);
      const at = f.reported_at;
      tr.appendChild(
        el("td", "alarm-time", typeof at === "string" ? (wallClock(at) ?? NO_FACT) : NO_FACT),
      );
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    body.appendChild(table);
  }
  body.appendChild(el("p", "panel-note", t("popup.p5.advisoryNote")));
};

// --- P7: the event log pop-up (doorway: Event log) ------------------------------------

const p7Opener: PopupOpener = (args, ctx) => {
  const body = ctx.handle.body();
  body.replaceChildren();

  // The deep link (O5): a citation click hands us {eventId} — the log
  // line it names gets the highlight, the rest of the table stays put.
  const eventId =
    typeof args["eventId"] === "string" && args["eventId"] !== ""
      ? args["eventId"]
      : null;

  // The SAME canonical log the floor folds — no second fetcher, no second
  // truth. Newest first (the log arrives oldest-first; the surface inverts).
  const rs = replay.get();
  if (rs.eventsTruncated) {
    body.appendChild(el("p", "panel-warning", t("floor.truncatedWarn")));
  }
  if (!rs.ready && rs.events.length === 0) {
    body.appendChild(el("p", "panel-note", t("popup.p7.loading")));
    return;
  }

  const table = el("table", "alarm-table");
  const headRow = el("tr");
  for (const col of ["alarms.th.time", "alarms.th.actor", "alarms.th.event"]) {
    headRow.appendChild(el("th", undefined, t(col)));
  }
  table.appendChild(el("thead", undefined)).appendChild(headRow);

  const tbody = el("tbody");
  const rowOf = new Map<string, HTMLTableRowElement>();
  const events = [...rs.events].reverse();
  if (events.length === 0) {
    body.appendChild(el("p", "panel-empty", t("popup.p7.noEvents")));
    return;
  }
  for (const ev of events) {
    const tr = el("tr");
    tr.appendChild(el("td", "alarm-time", wallClock(ev.at) ?? NO_FACT));
    // The log carries NO actor field — rendered as "—", never invented.
    tr.appendChild(el("td", undefined, NO_FACT));
    const cell = el("td", "alarm-msg");
    cell.textContent = eventPlain(ev);
    // The sim fold's records carry source:"sim" verbatim — the m5 tag
    // the gateway passes through untouched. Rendered as DATA (the raw
    // word), never translated: the tag is the log's own statement of
    // where it came from. The physical log carries no such field.
    if (typeof ev.source === "string" && ev.source !== "") {
      cell.appendChild(el("span", "src-chip", ev.source));
    }
    tr.appendChild(cell);
    tbody.appendChild(tr);
    rowOf.set(ev.event_id, tr);
  }
  table.appendChild(tbody);
  body.appendChild(table);

  if (eventId !== null) {
    const row = rowOf.get(eventId);
    if (row === undefined) {
      // The cited event is not in the served log — truncated or never
      // landed. Named, never silently ignored.
      body.insertBefore(
        el("p", "panel-warning", t("popup.p7.notInLog")),
        table,
      );
    } else {
      row.classList.add("p7-hit");
      row.scrollIntoView({ block: "center" });
    }
  }
};

// --- the Logs surface: the audit lane (sidebar) --------------------------------------

/** The lane's own vocabulary, rendered with the twin's words when the
 * surface has never seen the word (an unknown action/origin is data).
 * approve joined the vocabulary at O5 (the advisory approval). */
function actionLabel(action: string): string {
  return action === "ack" || action === "resolve" || action === "approve"
    ? t(`alarms.action.${action}`)
    : action;
}

function originLabel(origin: string): string {
  if (origin === "ui") return t("alarms.origin.human");
  if (origin === "auto") return t("alarms.origin.auto");
  return origin;
}

function targetKindLabel(kind: string): string {
  if (kind === "violation") return t("alarms.targetKind.violation");
  if (kind === "finding") return t("alarms.targetKind.finding");
  if (kind === "recommendation") return t("alarms.targetKind.recommendation");
  return kind;
}

const logsOpener: PopupOpener = (_args, ctx) => {
  const body = ctx.handle.body();
  body.replaceChildren();

  // The audit lane is physical-only (O6) — same named gap as P9: the
  // gateway refuses /v1/audit on the sim lane, and the decisions it
  // records belong to the physical lane's scan.
  if (isSim()) {
    body.appendChild(el("p", "panel-note", t("alarms.simLaneGap")));
    return;
  }

  let actionFilter = "";
  let query = "";

  const toolbar = el("div", "p9-toolbar"); // the chip-row chrome, reused
  const filters = el("div", "p9-filters");
  const tableHost = el("div", "p9-table-host");
  body.appendChild(toolbar);
  body.appendChild(filters);
  body.appendChild(tableHost);

  const buildToolbar = (): void => {
    toolbar.replaceChildren();
    const actions: Array<{ value: string; key: string }> = [
      { value: "", key: "alarms.logs.allActions" },
      { value: "ack", key: "alarms.action.ack" },
      { value: "resolve", key: "alarms.action.resolve" },
      { value: "approve", key: "alarms.action.approve" },
    ];
    for (const a of actions) {
      const btn = el(
        "button",
        `p9-chip${actionFilter === a.value ? " active" : ""}`,
        t(a.key),
      );
      btn.type = "button";
      btn.addEventListener("click", () => {
        actionFilter = a.value;
        buildToolbar();
        renderTable();
      });
      toolbar.appendChild(btn);
    }
    const refresh = el("button", "p9-refresh", "↻");
    refresh.type = "button";
    refresh.title = t("shell.refresh");
    refresh.addEventListener("click", () => {
      void (async () => {
        await refreshAlarms();
        buildToolbar();
        renderTable();
      })();
    });
    toolbar.appendChild(refresh);
  };

  const buildFilters = (): void => {
    filters.replaceChildren();
    const search = el("input", "p9-search");
    search.type = "search";
    search.placeholder = t("alarms.logs.searchPlaceholder");
    search.value = query;
    search.addEventListener("input", () => {
      query = search.value;
      renderTable(); // only the table — the input keeps its focus
    });
    filters.appendChild(search);
  };

  const renderTable = (): void => {
    tableHost.replaceChildren();
    const st = alarmsSnapshot();

    if (st.status === "error" && st.errorDetail !== null) {
      tableHost.appendChild(
        el("p", "panel-warning", `${t("alarms.laneFailed")}: ${st.errorDetail}`),
      );
    }
    if (st.auditTruncated) {
      // The route keeps the OLDEST `limit` rows (HEAD cap on the
      // ascending lane) — the warning says exactly that, never the
      // floor's tail-truncation sentence.
      tableHost.appendChild(el("p", "panel-warning", t("alarms.logs.truncatedWarn")));
    }

    let entries: AuditEntry[] = auditNewestFirst(st.audit);
    if (actionFilter !== "") {
      entries = entries.filter((e) => e.action === actionFilter);
    }
    if (query !== "") {
      const q = query.toLowerCase();
      entries = entries.filter((e) =>
        `${e.target.id} ${e.actor} ${e.action} ${e.origin} ${e.target.kind}`
          .toLowerCase()
          .includes(q),
      );
    }

    if (entries.length === 0) {
      // The lane's own reason when it is empty because it does not exist.
      const emptyKey =
        st.audit.length === 0 && st.auditNote !== null
          ? "alarms.logs.emptyWithNote"
          : st.audit.length === 0
            ? "alarms.logs.empty"
            : "alarms.logs.noMatches";
      tableHost.appendChild(el("p", "panel-empty", t(emptyKey)));
      if (st.auditNote !== null) {
        tableHost.appendChild(el("p", "panel-note", st.auditNote));
      }
      return;
    }

    const table = el("table", "alarm-table");
    const headRow = el("tr");
    for (const col of [
      "alarms.th.time",
      "alarms.th.actor",
      "alarms.th.target",
      "alarms.th.action",
      "alarms.th.origin",
    ]) {
      headRow.appendChild(el("th", undefined, t(col)));
    }
    table.appendChild(el("thead", undefined)).appendChild(headRow);

    const tbody = el("tbody");
    for (const e of entries) {
      const tr = el("tr");
      tr.appendChild(el("td", "alarm-time", wallClock(e.at) ?? NO_FACT));

      // DESIGN §6.6's actor avatar, minimal: an initial chip derived from
      // the actor the lane states. Nothing invented — the lane has no
      // avatar, so the chip is the actor's own first letter.
      const actorCell = el("td", "alarm-actor");
      const chip = el(
        "span",
        "avatar-chip",
        e.actor.charAt(0).toUpperCase() || NO_FACT,
      );
      chip.title = e.actor;
      actorCell.appendChild(chip);
      actorCell.appendChild(document.createTextNode(e.actor));
      tr.appendChild(actorCell);

      const targetCell = el("td", undefined, e.target.id);
      targetCell.title = `${targetKindLabel(e.target.kind)} · ${t("alarms.laneLine")} ${e.line}`;
      tr.appendChild(targetCell);

      tr.appendChild(el("td", undefined, actionLabel(e.action)));
      tr.appendChild(el("td", undefined, originLabel(e.origin)));
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    tableHost.appendChild(table);

    // DESIGN §6.6's Value and As columns are NOT rendered: the audit lane
    // carries neither field. Absent is rendered absent, never hidden.
  };

  buildToolbar();
  buildFilters();
  renderTable();
};

// --- the package -------------------------------------------------------------------

export function alarmsPackage(): Package {
  // The registry has no boot hook — the package call IS the boot (the
  // floor's discipline). The poll starts here and runs for the app's life.
  startAlarmsPolling();
  return {
    id: "alarms",
    popups: [
      {
        id: "P9",
        // The bell's own vocabulary ("Alerts") — one name, one source.
        titleKey: "shell.alerts",
        icon: "🔔",
        tabs: ["popup.p9.tabActive", "popup.p9.tabNew", "popup.p9.tabAll"],
      },
      { id: "P5", titleKey: "popup.p5.title", icon: "⚙" },
      { id: "P7", titleKey: "popup.p7.title", icon: "☰" },
      { id: "logs", titleKey: "popup.logs.title", icon: "▤" },
    ],
    openers: {
      P9: p9Opener,
      P5: p5Opener,
      P7: p7Opener,
      logs: logsOpener,
    },
    // The bell's voice: unacked firing violations, or the fail-closed "!".
    bell: bellState,
    // The poll lands between renders — the shell recomputes when it does.
    watch: (recompute) => onAlarmsChange(recompute),
  };
}