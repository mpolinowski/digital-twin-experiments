// One clock for the floor surface — m2's two-mode contract, lifted:
// LIVE follows the log tail; dragging the scrub bar takes over; the LIVE
// button returns. Everything downstream (entity positions, WIP counts,
// panels, charts) is a pure function of (events, t) — so scrubbing twice
// to the same minute lands on the same numbers, by construction.
//
// The pure core (currentMinute / scrubMax) is exported for tests: the
// mode logic is exactly what the double-render gate asserts, and it
// must not need a DOM to prove it.

import { scrubGridMax } from "./position.ts";

export type ClockMode = "live" | "scrub";

/** The mode logic, standalone: live parks at the tail; scrub clamps to
 * it (a log that shrank — it never does, but the clamp is honest —
 * pulls the cursor back instead of rendering past the end). */
export function currentMinute(
  mode: ClockMode,
  scrubMin: number,
  tailMin: number,
): number {
  return mode === "live" ? tailMin : Math.min(scrubMin, tailMin);
}

/** The scrub bar's max: the log tail rounded UP to the slider's own
 * step grid, so the last partial minute — where resolutions land — is
 * reachable by scrubbing instead of LIVE-only (m2 REVIEW.md). */
export function scrubMax(tailMin: number, stepMin: number): number {
  return scrubGridMax(tailMin, stepMin);
}

export interface ClockHandle {
  mode(): ClockMode;
  /** The shared cursor every renderer reads. */
  minute(): number;
  /** Log tail moved (a poll appended events): refresh max + LIVE view. */
  setTail(tailMin: number): void;
  setLive(): void;
  dispose(): void;
}

export interface ClockOptions {
  /** Wall ms of the first logged fact — the factory clock's epoch. */
  t0Ms(): number;
  getTail(): number;
  /** Fires on every mode change AND every scrub drag; the floor's
   * render loop reads minute() itself, this is for display sync. */
  onModeChange(mode: ClockMode, minute: number): void;
}

/** DOM instantiation: clock readout · range slider · LIVE button.
 * The slider's step is read from the element — one grid, one source of
 * truth (m2's discipline: the grid lives in the markup, not in code). */
export function mountClock(host: HTMLElement, opts: ClockOptions): ClockHandle {
  let mode: ClockMode = "live";
  let scrubMin = 0;
  let tailMin = 0;

  const readout = document.createElement("span");
  readout.className = "floor-clock";

  const scrub = document.createElement("input");
  scrub.type = "range";
  scrub.className = "floor-scrub";
  scrub.step = "0.5"; // the grid: 0.5-min, same as m2's index.html
  scrub.min = "0";

  const liveBtn = document.createElement("button");
  liveBtn.type = "button";
  liveBtn.className = "floor-live";

  host.append(readout, scrub, liveBtn);

  const step = Number(scrub.step) || 0.5;
  const render = (): void => {
    const minute = currentMinute(mode, scrubMin, tailMin);
    const d = new Date(opts.t0Ms() + minute * 60_000);
    readout.textContent = `${d.toISOString().slice(11, 16)} · min ${minute.toFixed(1)}`;
    if (mode === "live") scrub.value = String(minute);
    liveBtn.classList.toggle("active", mode === "live");
  };

  scrub.addEventListener("input", () => {
    mode = "scrub";
    scrubMin = Number(scrub.value);
    opts.onModeChange(mode, scrubMin);
    render();
  });
  liveBtn.addEventListener("click", () => {
    mode = "live";
    opts.onModeChange(mode, currentMinute(mode, scrubMin, tailMin));
    render();
  });

  render();

  return {
    mode: () => mode,
    minute: () => currentMinute(mode, scrubMin, tailMin),
    setTail(t: number): void {
      tailMin = t;
      scrub.max = String(scrubMax(t, step));
      render();
    },
    setLive(): void {
      mode = "live";
      opts.onModeChange(mode, currentMinute(mode, scrubMin, tailMin));
      render();
    },
    dispose(): void {
      host.replaceChildren();
    },
  };
}
