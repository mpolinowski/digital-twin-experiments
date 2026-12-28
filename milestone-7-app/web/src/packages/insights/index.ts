// The insights package (O5) — the surface's ask side: the ask pop-up
// (question -> grounded answer -> citations), the ADVISORY
// recommendations strip (approval lands in the audit lane), and the
// per-object AI panel (DESIGN §10's key UX: scoped to the picked
// object, pre-seeded prompt, send, and the inert "Open in AI Assistant"
// seam until the full page is a later gate).
//
// WHAT THIS PACKAGE OWNS:
//   - the ask wire's UI: askOnce() is the ONE path to /v1/ask; the
//     gateway grounds, validates citations and answers — this package
//     renders the response verbatim and says WHICH KIND it is
//     (cited / ungrounded / unknown-citations), never launders
//   - the recs fold's surface: buildRecs() is pure; the strip adds the
//     approve button, gated can(role, "rec:approve") in the UI and
//     decided FOR REAL by the edge (the same /v1/alarms/decisions path,
//     action approve, target kind recommendation)
//   - the AI panel: reads the scope mailbox (the floor's pick seam
//     writes it), scopes the prompt to the object, sends through the
//     same ask wire
//
// MOTION HONESTY:
//   - an ungrounded answer renders with the UNGROUNDED warning — it is
//     an opinion, not evidence, and the surface says so
//   - unknown citations are NAMED, never dropped silently
//   - the AI Assistant link is inert with its reason stated — the full
//     page is a later gate (DESIGN §10), and an inert seam is honest

import { t } from "../../i18n/index.ts";
import { can, currentRole } from "../../registry/roles.ts";
import type {
  Package,
  PanelCtx,
  PanelHandle,
  PanelMount,
  PopupCtx,
  PopupOpener,
} from "../../registry/registry.ts";
import type { AskResponse } from "../../api/client.ts";
import { replay } from "../floor/state.ts";
import { wallClock } from "../alarms/text.ts";
import {
  alarmsSnapshot,
  decisionIndex,
  decide,
} from "../alarms/state.ts";
import { getScope, onScopeChange, setScope } from "../../scope.ts";
import { ASK_MAX_QUESTION, askErrorDetail, askOnce } from "./ask.ts";
import { buildRecs, type AdvisoryRec } from "./recs.ts";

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

/** "—" for a fact the log never stated. The surface's honest zero. */
const NO_FACT = "—";

// --- the shared answer renderer (ask pop-up + AI panel) ------------------------

interface DeepLinkCtx {
  openPopup(popupId: string, args?: Record<string, unknown>): void;
}

/** The answer, rendered verbatim — and flagged by the KIND it is:
 *   cited      -> the citations resolve; chips land on the log lines
 *   ungrounded -> the warning says OPINION, never evidence
 *   unknown    -> cited-but-unresolved ids are NAMED, never laundered */
function renderAnswer(
  host: HTMLElement,
  resp: AskResponse,
  ctx: DeepLinkCtx,
): void {
  host.replaceChildren();

  if (resp.ungrounded) {
    host.appendChild(el("p", "panel-warning", t("ask.ungroundedWarn")));
  }

  host.appendChild(el("p", "ask-answer", resp.answer));

  const meta = el(
    "p",
    "ask-meta",
    `${t("ask.modelLabel")} ${resp.model} · ${t("ask.groundedLabel")} ` +
      `${resp.grounded_on.events} ${t("ask.eventsWord")}, ` +
      `${resp.grounded_on.findings} ${t("ask.findingsWord")}`,
  );
  host.appendChild(meta);

  if (resp.unknown_citations.length > 0) {
    host.appendChild(
      el(
        "p",
        "panel-warning",
        t("ask.unknownWarn", { ids: resp.unknown_citations.join(", ") }),
      ),
    );
  }

  if (resp.citations.length > 0) {
    host.appendChild(
      el("div", "popup-section-title", t("ask.citationsTitle")),
    );
    const row = el("div", "ask-cites");
    for (const id of resp.citations) {
      const chip = el("button", "citation-chip", id);
      chip.type = "button";
      chip.title = t("quality.citationHint");
      chip.addEventListener("click", () => {
        // The deep link: land on the cited line in the event log.
        ctx.openPopup("P7", { eventId: id });
      });
      row.appendChild(chip);
    }
    host.appendChild(row);
  }
}

// --- the ask pop-up ----------------------------------------------------------------

const askOpener: PopupOpener = (_args, ctx) => {
  const body = ctx.handle.body();
  body.replaceChildren();

  // Two panes, kept alive across tab switches (a textarea that rebuilds
  // itself on every tab click is a broken textarea — the P9 lesson).
  const askPane = el("div", "ask-pane");
  const recsPane = el("div", "ask-pane");
  body.appendChild(askPane);
  body.appendChild(recsPane);

  // --- the Ask pane ---------------------------------------------------------
  const statusLine = el("p", "panel-note");
  statusLine.hidden = true;
  const answerHost = el("div", "ask-answer-host");

  const textarea = el("textarea", "ask-input");
  textarea.rows = 3;
  textarea.placeholder = t("ask.placeholder");
  const sendBtn = el("button", "ask-send", t("ask.send"));
  sendBtn.type = "button";

  const controls = el("div", "ask-controls");
  controls.appendChild(textarea);
  controls.appendChild(sendBtn);
  askPane.appendChild(controls);
  askPane.appendChild(statusLine);
  askPane.appendChild(answerHost);

  const setStatus = (text: string | null, warn: boolean): void => {
    statusLine.hidden = text === null;
    statusLine.className = warn ? "panel-warning" : "panel-note";
    if (text !== null) statusLine.textContent = text;
  };

  sendBtn.addEventListener("click", () => {
    const q = textarea.value.trim();
    if (q === "") {
      setStatus(t("ask.empty"), false);
      return;
    }
    if (q.length > ASK_MAX_QUESTION) {
      setStatus(t("ask.tooLong", { n: ASK_MAX_QUESTION }), false);
      return;
    }
    sendBtn.disabled = true;
    setStatus(t("ask.sending"), false);
    void (async () => {
      try {
        const resp = await askOnce(q);
        setStatus(null, false);
        renderAnswer(answerHost, resp, ctx);
      } catch (err) {
        // The edge's own words, verbatim — a refusal is information.
        setStatus(`${t("ask.failed")}: ${askErrorDetail(err)}`, true);
      } finally {
        sendBtn.disabled = false;
      }
    })();
  });

  // --- the Recommendations pane ------------------------------------------------
  const renderRecs = (): void => {
    recsPane.replaceChildren();
    recsPane.appendChild(el("div", "popup-section-title", t("ask.recsTitle")));
    recsPane.appendChild(el("p", "panel-note", t("ask.recsNote")));

    const st = replay.get();
    if (!st.ready) {
      recsPane.appendChild(el("p", "panel-note", t("ask.recsPending")));
      return;
    }

    const recs = buildRecs(st.events);
    if (recs.length === 0) {
      recsPane.appendChild(el("p", "panel-empty", t("ask.noRecs")));
      return;
    }

    // The audit lane is the truth of approval — a rec whose id carries a
    // decision row is approved; the closure holds no state of its own.
    const decided = decisionIndex(alarmsSnapshot().audit);

    for (const rec of recs) {
      recsPane.appendChild(recRow(rec, decided.has(rec.recommendation_id), renderRecs));
    }
  };

  const recRow = (
    rec: AdvisoryRec,
    approved: boolean,
    rerender: () => void,
  ): HTMLElement => {
    const row = el("div", "rec-row");

    const head = el("div", "row-title");
    head.appendChild(el("span", "row-badge rec-advisory", t("ask.recAdvisory")));
    head.appendChild(el("span", "row-id", rec.recommendation_id));
    row.appendChild(head);

    const certified =
      rec.certified_at !== null
        ? (wallClock(rec.certified_at) ?? rec.certified_at)
        : NO_FACT;
    row.appendChild(
      el(
        "p",
        "rec-template",
        t("ask.recTemplate", {
          stage: rec.stage,
          qty: rec.qty === null ? NO_FACT : String(rec.qty),
          certified_at: certified,
        }),
      ),
    );

    const evidence = el("div", "rec-evidence");
    evidence.appendChild(el("span", "rec-evidence-label", t("ask.recEvidence")));
    for (const id of rec.evidence) {
      const chip = el("button", "citation-chip", id);
      chip.type = "button";
      chip.title = t("quality.citationHint");
      chip.addEventListener("click", () => {
        ctx.openPopup("P7", { eventId: id });
      });
      evidence.appendChild(chip);
    }
    row.appendChild(evidence);

    if (approved) {
      row.appendChild(el("p", "panel-note rec-approved", t("ask.recApproved")));
      return row;
    }

    // The ONE write this surface adds: approve -> the audit lane. Gated
    // in the UI (control rung), decided FOR REAL by the edge.
    const allowed = can(currentRole(), "rec:approve");
    const btn = el("button", "p9-decide rec-approve", t("ask.recApprove"));
    btn.type = "button";
    if (!allowed) {
      btn.disabled = true;
      btn.title = t("ask.needRole");
      row.appendChild(btn);
      return row;
    }
    btn.addEventListener("click", () => {
      btn.disabled = true;
      void (async () => {
        try {
          await decide("approve", {
            kind: "recommendation",
            id: rec.recommendation_id,
          });
          rerender(); // decide() polled both routes; the lane is fresh
        } catch (err) {
          // The edge's own words, verbatim — a refusal is information.
          recsPane.appendChild(
            el("p", "panel-warning", askErrorDetail(err)),
          );
          btn.disabled = false;
        }
      })();
    });
    row.appendChild(btn);
    return row;
  };

  // --- tabs: the shell resolved the labels; this opener owns the wiring ----
  // (P9's pattern: the primitive renders the tab buttons, the opener maps
  // their labels to panes and wires the clicks.)
  const PANES: Record<string, HTMLElement> = { ask: askPane, recs: recsPane };
  const tabOf = new Map<string, string>([
    [t("ask.tabAsk"), "ask"],
    [t("ask.tabRecs"), "recs"],
  ]);
  const buttons = Array.from(
    ctx.handle.el.querySelectorAll<HTMLButtonElement>(".popup-tab"),
  );
  const select = (label: string): void => {
    ctx.handle.selectTab(label);
    const id = tabOf.get(label);
    if (id === undefined) return;
    for (const [paneId, pane] of Object.entries(PANES)) {
      pane.hidden = paneId !== id;
    }
    if (id === "recs") renderRecs();
  };
  for (const btn of buttons) {
    btn.addEventListener("click", () => select(btn.textContent ?? ""));
  }

  recsPane.hidden = true;
  select(buttons[0]?.textContent ?? ""); // Ask is the default tab
};

// --- the per-object AI panel (DESIGN §10's key UX) --------------------------------

const TASKS = [
  { id: "state", promptKey: "ai.promptState", labelKey: "ai.taskState" },
  { id: "deviation", promptKey: "ai.promptDeviation", labelKey: "ai.taskDeviation" },
  { id: "activity", promptKey: "ai.promptActivity", labelKey: "ai.taskActivity" },
] as const;

type TaskId = (typeof TASKS)[number]["id"];

/** The entity ids the log mentions, first-appearance order — the same
 * harvest the floor's P1 uses (entity_id / box_out_id / can_id). The
 * dropdown is DATA: the log's own ids, never invented names. */
function entityIds(events: readonly { payload: Record<string, unknown> }[]): string[] {
  const ids: string[] = [];
  for (const ev of events) {
    const p = ev.payload;
    for (const key of ["entity_id", "box_out_id", "can_id"]) {
      const v = p[key];
      if (typeof v === "string" && v !== "" && !ids.includes(v)) ids.push(v);
    }
  }
  return ids;
}

function aiPanel(): PanelMount {
  return {
    id: "ai",
    mount: (host, ctx) => mountAiPanel(host, ctx),
  };
}

function mountAiPanel(host: HTMLElement, ctx: PanelCtx): PanelHandle {
  const panel = el("div", "panel panel-ai");
  panel.appendChild(el("div", "panel-title", t("ai.title")));
  const bodyHost = el("div", "ai-body");
  panel.appendChild(bodyHost);
  host.appendChild(panel);

  let disposed = false;
  let task: TaskId = "state";

  const render = (): void => {
    if (disposed) return;
    bodyHost.replaceChildren();

    const scope = getScope();
    if (scope === null) {
      bodyHost.appendChild(el("p", "panel-note", t("ai.empty")));
      return;
    }

    // --- subject: the log's own ids, scoped to the picked object ---------
    const st = replay.get();
    const ids = entityIds(st.events);
    if (!ids.includes(scope)) ids.push(scope); // a stale scope is still a scope

    const subjectSel = el("select", "p9-select ai-subject");
    for (const id of ids) {
      const opt = el("option", undefined, id);
      opt.value = id;
      subjectSel.appendChild(opt);
    }
    subjectSel.value = scope;
    subjectSel.addEventListener("change", () => {
      setScope(subjectSel.value); // the scope mailbox follows the dropdown
    });
    const subjectRow = el("div", "ai-field");
    subjectRow.appendChild(el("label", "ai-label", t("ai.subjectLabel")));
    subjectRow.appendChild(subjectSel);
    bodyHost.appendChild(subjectRow);

    // --- task: the pre-seeded prompt's shape -------------------------------
    const taskSel = el("select", "p9-select ai-task");
    for (const tsk of TASKS) {
      const opt = el("option", undefined, t(tsk.labelKey));
      opt.value = tsk.id;
      taskSel.appendChild(opt);
    }
    taskSel.value = task;
    taskSel.addEventListener("change", () => {
      task = taskSel.value as TaskId;
      // An explicit task change re-seeds the prompt — the seed is the
      // point of the dropdown; editing it stays the operator's job.
      seedPrompt();
    });
    const taskRow = el("div", "ai-field");
    taskRow.appendChild(el("label", "ai-label", t("ai.taskLabel")));
    taskRow.appendChild(taskSel);
    bodyHost.appendChild(taskRow);

    // --- the pre-seeded prompt + send --------------------------------------
    const prompt = el("textarea", "ask-input ai-prompt");
    prompt.rows = 4;
    const seedPrompt = (): void => {
      const tsk = TASKS.find((x) => x.id === task) ?? TASKS[0]!;
      prompt.value = t(tsk.promptKey, { subject: scope });
    };
    seedPrompt();
    bodyHost.appendChild(prompt);

    const sendBtn = el("button", "ask-send", t("ask.send"));
    sendBtn.type = "button";
    const statusLine = el("p", "panel-note");
    statusLine.hidden = true;
    const controls = el("div", "ask-controls");
    controls.appendChild(sendBtn);
    bodyHost.appendChild(controls);
    bodyHost.appendChild(statusLine);
    const answerHost = el("div", "ask-answer-host");
    bodyHost.appendChild(answerHost);

    sendBtn.addEventListener("click", () => {
      const q = prompt.value.trim();
      if (q === "") {
        statusLine.hidden = false;
        statusLine.className = "panel-note";
        statusLine.textContent = t("ask.empty");
        return;
      }
      if (q.length > ASK_MAX_QUESTION) {
        statusLine.hidden = false;
        statusLine.className = "panel-note";
        statusLine.textContent = t("ask.tooLong", { n: ASK_MAX_QUESTION });
        return;
      }
      sendBtn.disabled = true;
      statusLine.hidden = false;
      statusLine.className = "panel-note";
      statusLine.textContent = t("ask.sending");
      void (async () => {
        try {
          const resp = await askOnce(q);
          statusLine.hidden = true;
          renderAnswer(answerHost, resp, ctx);
        } catch (err) {
          statusLine.className = "panel-warning";
          statusLine.textContent = `${t("ask.failed")}: ${askErrorDetail(err)}`;
        } finally {
          sendBtn.disabled = false;
        }
      })();
    });

    // --- the inert seam: the full AI Assistant page is a later gate -------
    const openBtn = el("button", "ai-open inert", t("ai.openAssistant"));
    openBtn.type = "button";
    openBtn.title = t("ai.assistantInert");
    bodyHost.appendChild(openBtn);
  };

  // The panel follows BOTH mailboxes: the scope (a pick re-scopes it) and
  // the replay store (the subject list is the log's own).
  const unsubScope = onScopeChange(render);
  const unsubReplay = replay.onChange(render);
  render();

  return {
    update: render,
    destroy: () => {
      disposed = true;
      unsubScope();
      unsubReplay();
    },
  };
}

// --- the package -------------------------------------------------------------------

export function insightsPackage(): Package {
  return {
    id: "insights",
    popups: [
      {
        id: "ask", // NOT a P-id: P10 is reserved (DESIGN §4); the
        // "logs" popup proved non-P ids work.
        titleKey: "ask.title",
        icon: "◈",
        tabs: ["ask.tabAsk", "ask.tabRecs"],
      },
    ],
    openers: {
      ask: askOpener,
    },
    panels: [aiPanel()],
  };
}