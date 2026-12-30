// The simulator package (O6) — the sim lane's offered surface. Two
// pop-ups, no panels, no bell: the scenario menu (sidebar nav item,
// engineer-gated by the shell) and the what-if report. The lane mailbox
// (src/lane.ts) is the single writer the toggles feed; the floor's poll
// and the alarms' gap are its readers. This package owns NOTHING about
// what a scenario contains — the /v1/sim payload arrives whole and is
// rendered verbatim.
//
// MOTION HONESTY:
//   - a fetch failure (403 read:sim denial, 503 --sim-root unconfigured)
//     renders the edge's OWN detail — the refusal is data, never ours
//     to rewrite or swallow
//   - scenario directories the scan refused are NAMED (the gateway's
//     skipped list), never dropped silently
//   - the baseline row is a first-class state: lane=sim with no scenario
//     param is the clean sim's own log, and the surface says so
//
// TOGGLE SEMANTICS (single-feeder mailbox):
//   - scenario OFF -> ON: selectScenario(slug) — lane becomes sim (the
//     edge would refuse a scenario fold without it), prior scenario is
//     replaced (one scenario at a time)
//   - scenario ON -> OFF: clearScenario() — back to the baseline sim
//     run, still on the sim lane
//   - baseline ON -> OFF: setLane("physical") — leaves the sim lane
//     (and clears the scenario with it, the mailbox's invariant)

import { t } from "../../i18n/index.ts";
import { ApiError } from "../../api/client.ts";
import {
  fetchSimIndex,
  type SimIndex,
  type SimScenario,
  type WhatIfReport,
} from "../../api/sim.ts";
import {
  getLane,
  getScenario,
  setLane,
  selectScenario,
  clearScenario,
  onLaneChange,
} from "../../lane.ts";
import type {
  Package,
  PopupCtx,
  PopupOpener,
} from "../../registry/registry.ts";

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

/** "—" for a fact the artifact never stated. The surface's honest zero. */
const NO_FACT = "—";

// --- the scenario menu (sidebar: Simulator) --------------------------------

const simOpener: PopupOpener = (_args, ctx) => {
  const body = ctx.handle.body();
  body.replaceChildren();

  let index: SimIndex | null = null;
  let error: string | null = null;

  const toggleButton = (
    active: boolean,
    onClick: () => void,
  ): HTMLButtonElement => {
    const btn = el("button", `sim-toggle${active ? " on" : ""}`,
      active ? t("popup.sim.toggleOn") : t("popup.sim.toggleOff"));
    btn.type = "button";
    btn.setAttribute("aria-pressed", active ? "true" : "false");
    btn.addEventListener("click", onClick);
    return btn;
  };

  const scenarioRow = (
    sc: SimScenario | null,
  ): HTMLTableRowElement => {
    const sim = getLane() === "sim";
    const scenario = getScenario();
    const slug = sc !== null ? sc.slug : null;
    const active = slug === null
      ? sim && scenario === null // the baseline row
      : sim && scenario === slug;

    const tr = el("tr");
    if (active) tr.classList.add("sim-row-active");

    // The name cell opens the what-if report — the menu's second depth.
    const nameCell = el("td", "sim-name");
    const nameBtn = el(
      "button",
      "sim-name-btn",
      sc !== null
        ? (sc.label ?? sc.slug)
        : t("popup.sim.baseline"),
    );
    nameBtn.type = "button";
    nameBtn.title =
      sc !== null && sc.question !== null
        ? sc.question
        : t("popup.sim.baselineHint");
    nameBtn.addEventListener("click", () => {
      if (slug !== null) ctx.openPopup("sim-whatif", { slug });
    });
    nameCell.appendChild(nameBtn);
    tr.appendChild(nameCell);

    tr.appendChild(el("td", undefined,
      sc !== null && sc.ams_problem_type !== null ? sc.ams_problem_type : NO_FACT));
    tr.appendChild(el("td", undefined,
      sc !== null && sc.question !== null ? sc.question : NO_FACT));
    tr.appendChild(el("td", undefined,
      sc !== null && sc.events !== null ? String(sc.events) : NO_FACT));

    const stateCell = el("td");
    stateCell.appendChild(
      toggleButton(active, () => {
        if (active) {
          // OFF: baseline leaves the lane; a scenario drops back to the
          // baseline run (still on the sim lane — it IS a sim run).
          if (slug === null) {
            setLane("physical");
          } else {
            clearScenario();
          }
        } else if (slug === null) {
          // Baseline ON: the sim lane with no scenario param.
          setLane("sim");
          clearScenario();
        } else {
          selectScenario(slug);
        }
      }),
    );
    tr.appendChild(stateCell);
    return tr;
  };

  const render = (): void => {
    body.replaceChildren();

    if (error !== null) {
      body.appendChild(
        el("p", "panel-warning", `${t("popup.sim.fetchFailed")}: ${error}`),
      );
      return;
    }
    if (index === null) {
      body.appendChild(el("p", "panel-note", t("popup.sim.loading")));
      return;
    }

    // The edge's own note (if any) — data, verbatim.
    if (index.note !== undefined && index.note !== "") {
      body.appendChild(el("p", "panel-note", index.note));
    }

    const table = el("table", "sim-table");
    const headRow = el("tr");
    for (const col of ["popup.sim.thScenario", "popup.sim.thGroup",
      "popup.sim.thQuestion", "popup.sim.thEvents", "popup.sim.thState"]) {
      headRow.appendChild(el("th", undefined, t(col)));
    }
    table.appendChild(el("thead", undefined)).appendChild(headRow);

    const tbody = el("tbody");
    // The baseline row is first: it is the sim lane's default state, and
    // the toggle that leaves the lane lives here, named.
    tbody.appendChild(scenarioRow(null));
    for (const sc of index.scenarios) {
      tbody.appendChild(scenarioRow(sc));
    }
    table.appendChild(tbody);
    body.appendChild(table);

    // Directories the scan refused — the gateway's own list, named.
    if (index.skipped.length > 0) {
      body.appendChild(
        el("p", "panel-warning",
           t("popup.sim.skipped", { list: index.skipped.join(", ") })),
      );
    }
  };

  // Lane mailbox subscription while the pop-up is open: the toggles' own
  // writes repaint the table. No teardown hook on PopupHandle — the
  // listener cleans itself up on the first notification after the body
  // detaches (bounded, self-healing; the popup primitive removes the
  // element on close).
  const unsub = onLaneChange(() => {
    if (!body.isConnected) {
      unsub();
      return;
    }
    render();
  });

  fetchSimIndex()
    .then((idx) => {
      index = idx;
      error = null;
      if (body.isConnected) render();
    })
    .catch((err) => {
      // The edge's refusal, verbatim: 403 says read:sim is denied, 503
      // says --sim-root was never configured. Both are states.
      error = err instanceof ApiError ? err.message : String(err);
      if (body.isConnected) render();
    });
};

// --- the what-if report (depth two: scenario name click) ------------------

const whatifOpener: PopupOpener = (args, ctx) => {
  const body = ctx.handle.body();
  body.replaceChildren();

  const slug = typeof args["slug"] === "string" && args["slug"] !== ""
    ? args["slug"]
    : null;
  if (slug === null) {
    body.appendChild(el("p", "panel-note", t("popup.noSelection")));
    return;
  }

  const renderReport = (report: WhatIfReport): void => {
    // Header: the scenario's own words — label, question, taxonomy word.
    const head = el("div", "kv-host");
    const rows: Array<[string, string]> = [
      [t("popup.sim.qScenario"), report.scenario],
      [t("popup.sim.thGroup"), report.ams_problem_type ?? NO_FACT],
      [t("popup.sim.qQuestion"), report.question ?? NO_FACT],
    ];
    if (report.label !== undefined && report.label !== "") {
      rows.unshift([t("popup.sim.thScenario"), report.label]);
    }
    for (const [k, v] of rows) {
      const line = el("p", "sim-head-line");
      line.appendChild(el("span", "sim-head-key", k));
      line.appendChild(el("span", "sim-head-val", v));
      head.appendChild(line);
    }
    body.appendChild(head);

    // The injected fault — the scenario's whole premise, in a table.
    body.appendChild(el("div", "popup-section-title", t("popup.sim.qFaults")));
    if (report.faults.length === 0) {
      body.appendChild(el("p", "panel-note", t("popup.sim.qNoFaults")));
    } else {
      const table = el("table", "sim-table");
      const headRow = el("tr");
      for (const col of ["popup.sim.qStation", "popup.sim.qMode",
        "popup.sim.qFactor", "popup.sim.qWindow"]) {
        headRow.appendChild(el("th", undefined, t(col)));
      }
      table.appendChild(el("thead", undefined)).appendChild(headRow);
      const tbody = el("tbody");
      for (const f of report.faults) {
        const tr = el("tr");
        tr.appendChild(el("td", undefined, f.station));
        tr.appendChild(el("td", undefined, f.mode));
        tr.appendChild(el("td", undefined, String(f.factor)));
        tr.appendChild(el("td", undefined, `${f.start_min}–${f.end_min}`));
        tbody.appendChild(tr);
      }
      table.appendChild(tbody);
      body.appendChild(table);
    }

    // Summary: the run's own census — numbers, never adjectives.
    if (report.summary !== undefined) {
      body.appendChild(el("div", "popup-section-title", t("popup.sim.qSummary")));
      const s = report.summary;
      const facts: string[] = [];
      if (s.events_logged !== undefined) {
        facts.push(`${t("popup.sim.qEventsLogged")}: ${s.events_logged}`);
      }
      if (s.cycle_closed_at !== undefined) {
        facts.push(`${t("popup.sim.qCycleClosed")}: ${s.cycle_closed_at}`);
      }
      if (s.exceptions !== undefined) {
        for (const [k, v] of Object.entries(s.exceptions)) {
          if (typeof v === "number") {
            facts.push(`${k}: ${v}`);
          } else if (v !== null && typeof v === "object") {
            // Nested counts (the spares pool): flattened to "k v" pairs —
            // data stays data, no invented grouping.
            const inner = Object.entries(v as Record<string, unknown>)
              .filter(([, n]) => typeof n === "number")
              .map(([ik, n]) => `${ik} ${n}`)
              .join(" · ");
            if (inner !== "") facts.push(`${k}: ${inner}`);
          }
        }
      }
      if (facts.length === 0) {
        body.appendChild(el("p", "panel-note", t("popup.sim.qNoSummary")));
      } else {
        for (const fact of facts) {
          body.appendChild(el("p", "panel-detail", fact));
        }
      }
    }

    // Citations: the report's evidence, each one a click into the event
    // log. On the sim lane the replay store holds this scenario's fold,
    // so the SIM- ids resolve; an id that never landed renders P7's own
    // named gap (popup.p7.notInLog) — the deep link degrades honestly.
    body.appendChild(el("div", "popup-section-title", t("popup.sim.qCitations")));
    if (report.citations.length === 0) {
      body.appendChild(el("p", "panel-note", t("popup.sim.qNoCitations")));
    } else {
      const list = el("div", "sim-cite-list");
      for (const c of report.citations) {
        // O6 lane honesty ("named at all times", flag #8c): the SIM- id
        // leads the chip's FACE — the "SIM-" prefix names the lane at a
        // glance, so the id is visible without a hover, not tooltip-only.
        // What the citation shows + the event type ride the tooltip; the
        // id stays the drill-in reference (the click opens P7 on it).
        const btn = el("button", "sim-cite", c.event_id);
        btn.type = "button";
        const detail = [c.shows, c.type]
          .filter((v): v is string => v !== undefined && v !== "")
          .join(" · ");
        btn.title = detail !== "" ? detail : c.event_id;
        btn.addEventListener("click", () => {
          ctx.openPopup("P7", { eventId: c.event_id });
        });
        list.appendChild(btn);
      }
      body.appendChild(list);
    }
  };

  fetchSimIndex()
    .then((idx) => {
      if (!body.isConnected) return;
      const sc = idx.scenarios.find((s) => s.slug === slug);
      if (sc === undefined) {
        // Named, never a blank report: the slug the menu served is gone
        // (or never was) — the gateway's scenario list is the truth.
        body.appendChild(
          el("p", "panel-warning",
             t("popup.sim.whatifMissing", { slug })),
        );
        return;
      }
      renderReport(sc.report);
    })
    .catch((err) => {
      const detail = err instanceof ApiError ? err.message : String(err);
      if (body.isConnected) {
        body.replaceChildren(
          el("p", "panel-warning", `${t("popup.sim.fetchFailed")}: ${detail}`),
        );
      }
    });
};

export function simulatorPackage(): Package {
  return {
    id: "simulator",
    popups: [
      { id: "sim", titleKey: "popup.sim.title" },
      { id: "sim-whatif", titleKey: "popup.sim.whatifTitle" },
    ],
    openers: {
      sim: simOpener,
      "sim-whatif": whatifOpener,
    },
  };
}