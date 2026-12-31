// The alert bell (MISSION tree: shell/bell.ts — placeholder in O1, LIVE
// from O4). Chrome, not domain: the bell knows a count, a severity word,
// and an error flag — every one of them a package's data via the registry's
// bell() hook. It never learns WHAT is alarming.
//
// Merge semantics (pure, tested): counts sum across packages, the worst
// severity wins (high > medium > low), and ANY package's error fails the
// bell closed — a bell that says 0 when the scan is unreachable is the
// exact lie the fail-closed rule exists to prevent.
//
// The error bell DEACTIVATES (Mike's ruling, 2026-12-31): a bell whose
// scan is refused opens no popup — the popup could only be an error
// wall. The refusal is not swallowed: the badge says the count is
// unknown, the tooltip carries the edge's own words verbatim, and the
// gateway's access log names the denial. A quiet bell (sim lane, no
// scan yet) is unaffected — it has no error to fail closed on.
//
// Bell count semantics (the alarms package's decision, honoured here):
// the count is UNACKNOWLEDGED violations — firing, no decision in the
// audit lane. Acking moves a row out of the count (the O4 evidence story:
// bell → modal → ack → badge decrements); acked-but-firing rows live in
// the modal's Active tab, owned by a human.

import { t } from "../i18n/index.ts";
import { SEVERITY_RANK, type BellState } from "../registry/registry.ts";

/** Merge every package's bell voice into the one state the bell renders.
 * No packages (or all silent) = a quiet, healthy bell: count 0, no error. */
export function mergeBell(states: readonly (BellState | null)[]): BellState {
  let count = 0;
  let worst: BellState["worst"] = null;
  let error = false;
  const details: string[] = [];
  for (const s of states) {
    if (s === null) continue;
    count += s.count;
    if (s.error) {
      error = true;
      if (s.detail !== null) details.push(s.detail);
    }
    if (s.worst !== null && (worst === null || SEVERITY_RANK[s.worst] > SEVERITY_RANK[worst])) {
      worst = s.worst;
    }
  }
  return { count, worst, error, detail: details.length > 0 ? details.join(" · ") : null };
}

/** The CSS severity class for a bell state — pure so tests pin the mapping
 * without a DOM. Error wins over severity (fail-closed is louder than
 * colour); a quiet bell carries no severity class. */
export function bellClass(state: BellState): string {
  if (state.error) return "bell bell-error";
  if (state.count <= 0) return "bell bell-quiet";
  if (state.worst !== null) return `bell bell-${state.worst}`;
  return "bell";
}

/** The bell's tooltip: the count when known, the failure when the scan is
 * unreachable. Never a confident 0 on an error — the honest sentence says
 * the count is unknown — and when the reason is known it rides along, the
 * edge's own words, so a deactivated bell still names what it cannot see. */
export function bellTitle(state: BellState): string {
  if (state.error) {
    return state.detail !== null
      ? `${t("bell.errorTitle")} — ${state.detail}`
      : t("bell.errorTitle");
  }
  return `${state.count} · ${t("bell.countLabel")}`;
}

export interface BellHandle {
  el: HTMLButtonElement;
  /** Re-apply a merged state after every badge recompute (shell render +
   * live invalidation both land here). */
  update(state: BellState): void;
}

/** Mount the bell button. ``onOpen`` fires on click — the shell wires it
 * to the notifications pop-up (P9); the bell itself never fetches. */
export function mountBell(onOpen: () => void): BellHandle {
  const el = document.createElement("button");
  el.type = "button";
  el.className = "bell bell-quiet";
  el.textContent = "🔔";
  const badge = document.createElement("span");
  badge.className = "bell-badge";
  badge.hidden = true;
  el.appendChild(badge);
  el.setAttribute("aria-label", t("shell.alerts"));
  el.addEventListener("click", onOpen);

  const update = (state: BellState): void => {
    el.className = bellClass(state);
    el.title = bellTitle(state);
    // The ruling: a bell that cannot scan offers no popup. Disabled, not
    // hidden — the badge and the tooltip stay, the click goes nowhere.
    el.disabled = state.error;
    if (state.error) {
      // Unknown, not zero: the badge says the scan failed, loudly.
      badge.hidden = false;
      badge.textContent = "!";
      badge.className = "bell-badge bell-badge-error";
    } else if (state.count > 0) {
      badge.hidden = false;
      badge.textContent = String(state.count);
      badge.className = "bell-badge";
    } else {
      badge.hidden = true;
      badge.textContent = "";
      badge.className = "bell-badge";
    }
  };

  return { el, update };
}
