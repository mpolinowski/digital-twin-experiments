// The devices package (O7) — the four device-lane pop-ups: P10's
// read-out visualization, P11's config pop-up, P12's add-device
// dialogue, P13's users menu.
//
// WHAT THIS PACKAGE READS AND NOTHING ELSE FETCHES:
//   - the devices mailbox (src/devices.ts): main.ts writes the FOLD
//     (the load Promise.all + the post-write refetch), the live lane
//     writes LIFECYCLE DELTAS (m8 T2 — api/live.ts, birth/death/
//     reading); every opener reads the doc through getDevices(). No
//     second /v1/devices fetcher — two pollers would be two sources of
//     truth for one fold.
//   - the replay store (floor/state.ts) for P10's history strips: the
//     same store orders reads, same discipline — telemetry history is a
//     pure fold over (events, t), never a second clock.
//
// WRITE DISCIPLINE (the only POSTs outside the alarms lane):
//   - every write goes to /v1/devices with the edge's contract:
//     device writes carry base_version (the version the client last
//     saw), user writes carry users_version. A stale base is refused
//     (409) naming the current version — the refusal renders the edge's
//     own detail, verbatim.
//   - after a SUCCESSFUL write: ctx.reloadDevices() — refetch the doc,
//     re-render from the new fold. The pop-up does NOT survive the
//     re-render (teardown closes it); a FAILED refetch renders
//     "saved — refresh failed, use ↻" in place. Never touch the handle
//     after a resolved reloadDevices — the surface is gone.
//   - gating: writes are OFFERED only to roles that hold the capability
//     (device:write / user:write, configure rung). Absent, never greyed
//     — and the edge still decides FOR REAL (policies.json is the
//     decision, this is the courtesy).
//
// INERT DISCIPLINE (present-but-inert, named so it cannot lie):
//   - schedule "always" is the only schedule the scan honors today.
//   - notify is DEACTIVATED — no notifier exists; targets would be
//     roster usernames.
//   - write primitives (button/switch/slider) are GATED, NOT BUILT —
//     the actuation path is the control plane, the one place this stack
//     says no by construction. Nothing in this package writes a
//     setpoint, ever.

import { t } from "../../i18n/index.ts";
import { fmtClock, fmtClockSeconds, fmtHhmm } from "../../format.ts";
import { postJson, ApiError } from "../../api/client.ts";
import type {
  DeviceProfile,
  PlacedDevice,
} from "../../api/client.ts";
import type { Package, PopupOpener } from "../../registry/registry.ts";
import { can, currentRole } from "../../registry/roles.ts";
import {
  deviceDisplayName,
  fmtReadingValue,
  getDevices,
  onDevicesChange,
  readoutMetricNames,
  resolvePlacedReading,
  setPendingPlacement,
  templateForDevice,
  type DevicesDoc,
} from "../../devices.ts";
import { replay } from "../floor/state.ts";
import { telemetryAt } from "../floor/panels.ts";
import {
  addRecipient,
  buildConfigSkeleton,
  newestFirst,
  parseConfigJson,
  siblingsOf,
  userAddFormValid,
} from "./folds.ts";

export function devicesPackage(): Package {
  return {
    id: "devices",
    popups: [
      { id: "P10", titleKey: "devices.p10.title", icon: "◉" },
      { id: "P11", titleKey: "devices.p11.title", icon: "⚒" },
      { id: "P12", titleKey: "devices.p12.title", icon: "⊕" },
      { id: "P13", titleKey: "devices.p13.title", icon: "👥" },
    ],
    openers: {
      P10: deviceDetailOpener,
      P11: configOpener,
      P12: addDeviceOpener,
      P13: usersOpener,
    },
  };
}

// --- shared helpers ------------------------------------------------------------------------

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

function placedById(doc: DevicesDoc, deviceId: string): PlacedDevice | null {
  return doc.placed.find((p) => p.device_id === deviceId) ?? null;
}

function profileById(
  doc: DevicesDoc,
  profileId: string | null,
): DeviceProfile | null {
  if (profileId === null) return null;
  return doc.profiles.find((p) => p.id === profileId) ?? null;
}

function setTitle(ctx: { handle: { el: HTMLElement } }, text: string): void {
  const title = ctx.handle.el.querySelector(".popup-title");
  if (title !== null) title.textContent = text;
}

/** The edge's own words, verbatim — a refusal is a refusal, and the
 * detail the gateway gave IS the explanation (409 names the current
 * version; 403 names the missing grant). */
function writeErrorText(err: unknown): string {
  if (err instanceof ApiError && err.detail !== null) return err.detail;
  return err instanceof Error ? err.message : String(err);
}

function sectionTitle(parent: HTMLElement, text: string): void {
  parent.appendChild(el("div", "popup-section-title", text));
}

function honestNote(parent: HTMLElement, text: string): void {
  parent.appendChild(el("div", "popup-note", text));
}

// --- P10: the read-out visualization ------------------------------------------------------

/** A device's history strip: the room's telemetry fold for one metric
 * (zone telemetry is the readings lane's source, so the history IS what
 * the reading came from). SVG polyline — no chart library, no second
 * data source; one series, normalized, honest about its own emptiness. */
function sparkline(
  points: { at: number; value: number }[],
): SVGElement {
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 100 24");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.classList.add("devices-sparkline");
  const xs = points.map((p) => p.at);
  const vs = points.map((p) => p.value);
  const minAt = Math.min(...xs);
  const maxAt = Math.max(...xs);
  const minV = Math.min(...vs);
  const maxV = Math.max(...vs);
  const x = (at: number): number =>
    maxAt === minAt ? 50 : ((at - minAt) / (maxAt - minAt)) * 100;
  const y = (v: number): number =>
    maxV === minV ? 12 : 24 - ((v - minV) / (maxV - minV)) * 24;
  if (points.length === 1) {
    const dot = document.createElementNS(NS, "circle");
    dot.setAttribute("cx", String(x(points[0].at)));
    dot.setAttribute("cy", String(y(points[0].value)));
    dot.setAttribute("r", "1.6");
    svg.appendChild(dot);
  } else {
    const line = document.createElementNS(NS, "polyline");
    line.setAttribute(
      "points",
      points.map((p) => `${x(p.at).toFixed(2)},${y(p.value).toFixed(2)}`).join(" "),
    );
    svg.appendChild(line);
  }
  return svg;
}

const deviceDetailOpener: PopupOpener = (args, ctx) => {
  const body = ctx.handle.body();
  const doc = getDevices();
  const deviceId =
    typeof args["deviceId"] === "string" ? args["deviceId"] : null;
  if (doc === null || deviceId === null) {
    honestNote(body, t("devices.p10.noDoc"));
    return;
  }
  const device = placedById(doc, deviceId);
  if (device === null) {
    // Named, never guessed: the id the sidebar sent does not resolve to
    // a placement (removed between click and open, or a stale doc).
    honestNote(body, `${t("devices.p10.noDevice")} · ${deviceId}`);
    return;
  }
  // The render closure below re-resolves the placement on every paint,
  // and closures see declared types — the guard's fact rides as its own
  // const (the announced id: what NBIRTH said the device is). The
  // profile rides the same way: a placement's profile is FIXED for its
  // life (a move keeps it — the gateway records profile_id on place
  // only), so the open-time read IS the fact.
  const announcedId = device.device_id;
  const profileId = device.profile_id;
  // The title carries the OVERRIDE-first name (#11) — the announced id
  // stays in the meta section below, verbatim from the record.
  setTitle(ctx, `${deviceDisplayName(doc, device)} · ${t("devices.p10.title")}`);

  // --- meta: what the placement record says, verbatim -----------------------------
  const profile = profileById(doc, device.profile_id);
  const meta = el("div", "devices-meta");
  const metaRow = (label: string, value: string): void => {
    const row = el("div", "devices-meta-row");
    row.appendChild(el("span", "devices-meta-label", label));
    row.appendChild(el("span", "devices-meta-value", value));
    meta.appendChild(row);
  };
  metaRow(t("devices.p10.profile"), profile?.name ?? t("devices.p10.noProfile"));
  metaRow(
    t("devices.p10.room"),
    device.room ?? t("devices.p10.noRoom"),
  );
  metaRow(
    t("devices.p10.point"),
    `x ${device.point.x} · y ${device.point.y} (${t("devices.p10.meters")})`,
  );
  metaRow(t("devices.p10.version"), `v${device.version}`);
  body.appendChild(meta);

  // --- readouts: the profile's vocabulary joined to the doc's readings -------------
  // The join resolves through ONE rule (resolvePlacedReading — the
  // discovered row first, the placement's fold-time join as the
  // fallback): the same rule the rail's sensor tiles use, so the modal
  // and the rail never disagree about a reading. The rows render into
  // their own host because the live lane re-renders them while this
  // pop-up is open (the subscription at the end of this opener): meta,
  // history and siblings are fold facts the deltas never touch, so they
  // stay put — the modal's scroll and an armed remove survive every delta.
  sectionTitle(body, t("devices.p10.readouts"));
  const readoutHost = el("div");
  body.appendChild(readoutHost);
  // The device template (m9 T4/T5) — the registry's word on what this
  // device IS, through the ONE rule (templateForDevice): the device's
  // own validated binding first, the profile as the fallback for the
  // devices that never claimed one. The per-metric value_type and unit
  // render template-first, the profile answers for everything the
  // template doesn't declare. The metric vocabulary itself rides the
  // ONE rule (readoutMetricNames): the profile's readouts when the
  // placement carries one (the seeded devices render byte-identically
  // — the template covers the profile's metrics, pinned by the parity
  // tests), otherwise the TEMPLATE's metrics — the registry's word on
  // what the device is, for the devices that never claimed a placement
  // profile (pressure). Resolved at OPEN time: a placement's bindings
  // can only ever appear, never change (a rebirth's bad or changed
  // hint is refused BY NAME at the bridge), and the badges below
  // re-resolve from the FRESH doc on every render anyway.
  const metricNames = readoutMetricNames(doc, device);
  if (metricNames.length === 0) {
    honestNote(body, t("devices.p10.noMetrics"));
  }

  // The snapshot's last-rendered frame. A data-URI reassignment reloads
  // the image, and the sim carries the SAME frame every cycle — so the
  // node is reused until a new frame actually arrives (the rail tile's
  // rule: one signature gate, no per-cycle re-decode).
  let lastFrameValue: string | null = null;
  let frameImg: HTMLImageElement | null = null;

  function renderReadouts(): void {
    // The doc is read FRESH on every render (P12's discipline): deltas
    // land in the mailbox while this pop-up is open, and a render from
    // the open-time snapshot would show yesterday's lifecycle. A null
    // mailbox (sign-out mid-open) leaves the last good render on screen.
    const fresh = getDevices();
    if (fresh === null) return;
    const placedNow = placedById(fresh, announcedId);
    readoutHost.replaceChildren();
    if (placedNow === null) {
      // The placement left the doc mid-open — removed through another
      // door (this pop-up's own remove flow closes it via reloadDevices).
      // Named, never a stale row.
      readoutHost.appendChild(
        el("div", "devices-reading-value", t("devices.p10.noDevice")),
      );
      return;
    }
    const template = templateForDevice(fresh, announcedId, profileId);
    for (const metric of metricNames) {
      const readout = profile?.readouts.find((r) => r.metric === metric);
      const tplMetric = template?.metrics.find((m) => m.id === metric);
      const reading = resolvePlacedReading(fresh, placedNow, metric);
      const row = el("div", "devices-reading-row");
      const head = el("div", "devices-reading-head");
      head.appendChild(el("span", "devices-reading-metric", metric));
      if (readout !== undefined) {
        head.appendChild(
          el(
            "span",
            "devices-reading-kind",
            readout.primitive + (readout.unit !== undefined ? ` · ${readout.unit}` : ""),
          ),
        );
      } else if (tplMetric !== undefined) {
        // T5: no profile readout for this metric — the device never
        // claimed a placement profile (pressure) — so the TEMPLATE's
        // own vocabulary answers for the badge: the wire's unit, and
        // the declared range when it has one (the honest absence names
        // itself with a missing key, never a fabricated bound). The
        // profile branch above is untouched: every seeded device
        // renders byte-identically.
        const unit = tplMetric.unit !== undefined ? ` · ${tplMetric.unit}` : "";
        const range = tplMetric.range !== undefined
          ? ` · ${tplMetric.range.min}–${tplMetric.range.max}`
          : "";
        head.appendChild(
          el("span", "devices-reading-kind", tplMetric.value_type + unit + range),
        );
      }
      row.appendChild(head);

      if (reading === undefined) {
        // A missing reading is NOT a zero — the row says so.
        row.appendChild(el("div", "devices-reading-value", t("devices.p10.missing")));
      } else if ((tplMetric?.value_type ?? readout?.primitive) ===
        "snapshot") {
        // The camera's own vocabulary: base64 JPEG rides as an image or
        // not at all. No frame is rendered as the dash, never as a box.
        // The branch is TEMPLATE-FIRST (m9 T4): the template's
        // value_type names the branch when it knows the metric; the
        // profile's primitive answers when it doesn't — the same bytes
        // for every seeded device (the parity tests pin that).
        if (typeof reading.value === "string" && reading.value !== "") {
          let img = frameImg;
          if (img === null || lastFrameValue !== reading.value) {
            img = el("img", "devices-snapshot");
            img.alt = `${metric} — ${t("devices.p10.frame")}`;
            img.src = `data:image/jpeg;base64,${reading.value}`;
            lastFrameValue = reading.value;
            frameImg = img;
          }
          row.appendChild(img);
        } else {
          // The frame went away (or never arrived): drop the cached node
          // with it — a stale image must not ride a missing frame.
          frameImg = null;
          lastFrameValue = null;
          row.appendChild(el("div", "devices-reading-value", t("devices.p10.missing")));
        }
      } else {
        row.appendChild(
          el("div", "devices-reading-value", fmtReadingValue(reading.value)),
        );
      }
      if (reading !== undefined) {
        // Provenance: when the reading was observed — and, when the fold
        // carried it, from which canonical log line. A live-lane reading
        // has no inputs_used (the hub's deltas carry no citation
        // vocabulary): the clock alone tells the truth, the citation is
        // dropped, not invented.
        const prov = reading.inputs_used.length > 0
          ? ` · ${t("devices.p10.line")} ${reading.inputs_used[0].line}`
          : "";
        row.appendChild(
          el(
            "div",
            "devices-reading-prov",
            `${fmtClock(reading.ts)}${prov}`,
          ),
        );
      }
      readoutHost.appendChild(row);
    }
  }
  renderReadouts();

  // --- history: the room's telemetry fold for each metric that has one --------------
  const st = replay.get();
  const tMs = replay.tMs();
  if (device.room !== null && st.ready && tMs !== null) {
    for (const metric of metricNames) {
      const series = telemetryAt(st.events, tMs, device.room, metric);
      const s = series[0];
      if (s === undefined || s.points.length === 0) continue;
      const block = el("div", "devices-history-block");
      const label = el("div", "devices-history-label");
      label.appendChild(
        el(
          "span",
          "",
          `${metric} — ${t("devices.p10.history")}`,
        ),
      );
      label.appendChild(
        el(
          "span",
          "devices-history-window",
          `${fmtHhmm(s.points[0].at)}–${fmtHhmm(s.points[s.points.length - 1].at)} · ${String(s.points.length)}`,
        ),
      );
      block.appendChild(label);
      block.appendChild(sparkline(s.points));
      body.appendChild(block);
    }
  } else if (device.room === null && metricNames.length > 0) {
    // No room, no zone telemetry to chart — the fold has nothing to say.
    honestNote(body, t("devices.p10.historyNoRoom"));
  }

  // --- siblings: room co-membership, the fold's own correlation hint ---------------
  const sibs = siblingsOf(device, doc.placed);
  sectionTitle(body, t("devices.p10.siblings"));
  if (sibs.length === 0) {
    honestNote(body, t("devices.p10.noSiblings"));
  }
  for (const sib of sibs) {
    const row = el("div", "devices-sibling-row live");
    row.appendChild(el("span", "devices-sibling-id", sib.device_id));
    const parts: string[] = [];
    for (const [metric, reading] of Object.entries(sib.readings)) {
      parts.push(`${metric} ${fmtReadingValue(reading.value)}`);
    }
    if (parts.length > 0) {
      row.appendChild(el("span", "devices-sibling-readings", parts.join(" · ")));
    }
    const sibId = sib.device_id;
    row.addEventListener("click", () => {
      ctx.openPopup("P10", { deviceId: sibId });
    });
    body.appendChild(row);
  }

  // --- actions: configure + remove, gated (absent-not-greyed) -------------------------
  if (can(currentRole(), "device:write")) {
    const status = el("div", "devices-status");

    const actions = el("div", "devices-actions");
    const configBtn = el("button", "devices-btn", t("devices.p10.configure"));
    configBtn.type = "button";
    configBtn.addEventListener("click", () => {
      ctx.openPopup("P11", { deviceId: device.device_id });
    });
    actions.appendChild(configBtn);

    // Remove (Mike's ruling, 2026-12-29): deletes the floor item AND
    // its write history. Two-step, the roster's own discipline — a
    // destructive write without a moment of doubt is how floors get
    // erased by accident. The warning rides BELOW the buttons, always
    // visible: the operator knows what remove means before arming it.
    const removeBtn = el("button", "devices-btn danger", t("devices.p10.remove"));
    removeBtn.type = "button";
    let removeArmed = false;
    const paintRemove = (): void => {
      removeBtn.classList.toggle("armed", removeArmed);
      removeBtn.textContent = removeArmed
        ? t("devices.p10.removeConfirm")
        : t("devices.p10.remove");
    };
    removeBtn.addEventListener("click", () => {
      if (!removeArmed) {
        removeArmed = true;
        paintRemove();
        return;
      }
      removeBtn.disabled = true;
      void (async () => {
        try {
          // The item is NAMED by its UUID (server-minted identity) —
          // the edge masks the item and its history at fold time; the
          // journal stays append-only, nothing is rewritten.
          await postJson("/v1/devices/placements", {
            action: "remove",
            device_id: device.device_id,
            placement_id: device.placement_id,
            base_version: device.version,
          });
        } catch (err) {
          // 409: the edge names the current version. Verbatim.
          status.textContent = writeErrorText(err);
          removeBtn.disabled = false;
          return;
        }
        // The write landed: refetch and re-render from the new fold —
        // teardown closes this pop-up; do NOT touch the handle or the
        // status after a resolved reloadDevices.
        try {
          await ctx.reloadDevices();
        } catch {
          status.textContent = t("devices.p10.savedRefreshFailed");
          removeBtn.disabled = false;
        }
      })();
    });
    actions.appendChild(removeBtn);
    body.appendChild(actions);
    body.appendChild(status);
    honestNote(body, t("devices.p10.removeWarning"));
  }

  // The live lane's deltas re-render the readouts while this pop-up is
  // open (m8 T2 — the same self-cleaning subscription P12's pool uses:
  // PopupHandle has no teardown hook, so the listener leaves on the
  // first notification after the body detaches). Only the readouts host
  // re-renders — it is the ONLY section the deltas touch.
  const unsubDoc = onDevicesChange(() => {
    if (!body.isConnected) {
      unsubDoc();
      return;
    }
    renderReadouts();
  });
};

// --- P11: the config pop-up -----------------------------------------------------------------

const configOpener: PopupOpener = (args, ctx) => {
  const body = ctx.handle.body();
  const doc = getDevices();
  const deviceId =
    typeof args["deviceId"] === "string" ? args["deviceId"] : null;
  if (doc === null || deviceId === null) {
    honestNote(body, t("devices.p11.noDoc"));
    return;
  }
  const device = placedById(doc, deviceId);
  if (device === null) {
    honestNote(body, `${t("devices.p11.noDevice")} · ${deviceId}`);
    return;
  }
  setTitle(ctx, `${device.device_id} · ${t("devices.p11.title")}`);

  const profile = profileById(doc, device.profile_id);

  // Roles without the capability see the config, they do not write it —
  // the edge would refuse anyway; the surface says so instead of
  // pretending a button works.
  if (!can(currentRole(), "device:write")) {
    honestNote(body, t("devices.p11.cannotWrite"));
    const view = el("pre", "devices-config-view");
    view.textContent =
      device.config !== null
        ? JSON.stringify(device.config, null, 2)
        : t("devices.p11.noConfig");
    body.appendChild(view);
    return;
  }

  // --- the form: flat JSON in the alarm-condition shape ------------------------------
  honestNote(
    body,
    `${t("devices.p11.baseVersion")} v${device.version} — ${t("devices.p11.staleNote")}`,
  );
  const textarea = el("textarea", "devices-config-input");
  textarea.rows = 14;
  textarea.spellcheck = false;
  textarea.value = buildConfigSkeleton(profile, device.config);
  body.appendChild(textarea);

  const legend = el("div", "devices-legend");
  legend.appendChild(el("div", "", t("devices.p11.legendSeverity")));
  legend.appendChild(el("div", "", t("devices.p11.legendSchedule")));
  legend.appendChild(el("div", "", t("devices.p11.legendDebounce")));
  legend.appendChild(el("div", "", t("devices.p11.legendNotify")));
  if (profile !== null && profile.readouts.length > 0) {
    legend.appendChild(el("div", "", t("devices.p11.legendFromProfile")));
  } else {
    legend.appendChild(el("div", "", t("devices.p11.legendNoProfile")));
  }
  body.appendChild(legend);

  // Declared BEFORE the notify picker below: the picker's click
  // handlers write into `status`, so the binding must exist before the
  // closures that capture it are built. The DOM position is unchanged —
  // the append stays after the picker (see below), and
  // .devices-status:empty { margin: 0 } keeps the empty-state layout
  // identical either way.
  const status = el("div", "devices-status");

  // --- notify recipients (O7 flag #12 tail — Mike's 2026-12-30 ruling) ---------------
  // The rule doc's dropdown, built: recipients are usernames from the
  // users roster — the same mailbox doc the P13 users menu renders, so
  // ONE data path, no second store. The picker edits the textarea's
  // conditions' notify lists; the notifier engine stays out of scope,
  // and the note says so — present-but-inert, the rule doc's own
  // notify_note discipline. No groups exist in this system, so the
  // picker offers usernames only; a group dropdown would be invented.
  const notifySection = el("div", "devices-notify");
  sectionTitle(notifySection, t("devices.p11.notifyRecipients"));
  if (doc.users.length === 0) {
    // Honest empty: the seed roster is empty ON PURPOSE — names are the
    // operator's. A dropdown of nothing is a lie; the note names the path.
    honestNote(notifySection, t("devices.p11.notifyNoUsers"));
  } else {
    const picker = el("div", "devices-notify-picker");
    const select = el("select", "devices-notify-select");
    for (const u of doc.users) {
      const opt = el("option", "", u.username);
      opt.value = u.username;
      select.appendChild(opt);
    }
    const addBtn = el("button", "devices-btn small", t("devices.p11.notifyAdd"));
    addBtn.type = "button";
    addBtn.addEventListener("click", () => {
      const result = addRecipient(textarea.value, select.value);
      if (!result.ok) {
        status.textContent = result.error;
        return;
      }
      textarea.value = result.text;
      status.textContent =
        result.conditions === 1
          ? t("devices.p11.notifyAddedOne")
          : t("devices.p11.notifyAddedMany", { n: result.conditions });
    });
    picker.appendChild(select);
    picker.appendChild(addBtn);
    notifySection.appendChild(picker);
  }
  honestNote(notifySection, t("devices.p11.notifyInert"));
  body.appendChild(notifySection);

  // The append stays HERE — DOM order is the design (status sits below
  // the notify section, above the actions); only the declaration moved
  // up to the picker that writes into it.
  body.appendChild(status);

  const actions = el("div", "devices-actions");
  const saveBtn = el("button", "devices-btn primary", t("devices.p11.save"));
  saveBtn.type = "button";
  const cancelBtn = el("button", "devices-btn", t("devices.p11.cancel"));
  cancelBtn.type = "button";
  cancelBtn.addEventListener("click", () => ctx.handle.close());
  actions.appendChild(saveBtn);
  actions.appendChild(cancelBtn);
  body.appendChild(actions);

  saveBtn.addEventListener("click", () => {
    const parsed = parseConfigJson(textarea.value);
    if (!parsed.ok) {
      // The textarea's own parse, in the parse's own words — before the
      // edge is asked.
      status.textContent = `${t("devices.p11.malformed")}: ${parsed.error}`;
      return;
    }
    saveBtn.disabled = true;
    void (async () => {
      try {
        // The device lane of the edge's write surface (gateway
        // WRITE_PATHS) — the twin is read-only, so the write terminates
        // here and lands in the audit sidecar.
        await postJson("/v1/devices/placements", {
          action: "config",
          device_id: device.device_id,
          placement_id: device.placement_id,
          base_version: device.version,
          config: parsed.value,
        });
      } catch (err) {
        // 409: the edge names the current version. 403: the missing
        // grant. Verbatim, never paraphrased.
        status.textContent = writeErrorText(err);
        saveBtn.disabled = false;
        return;
      }
      // The write landed. Refetch the doc and re-render from the new
      // fold: teardown closes this pop-up — do NOT touch the handle or
      // the status after this resolves. A FAILED refetch is the one
      // case the pop-up survives: render it honestly.
      try {
        await ctx.reloadDevices();
      } catch {
        status.textContent = t("devices.p11.savedRefreshFailed");
        saveBtn.disabled = false;
      }
    })();
  });
};

// --- P12: the add-device dialogue --------------------------------------------------------------

/** The lifecycle chip's locale keys (m8 T2) — the closed vocabulary:
 * online/offline from the bridge's verdicts, "unknown" for a device no
 * wire has ever announced. A state outside it rides verbatim, dim —
 * the client renders what arrives, never relabels it. */
const P12_STATE_KEYS: Record<string, string> = {
  online: "devices.p12.stateOnline",
  offline: "devices.p12.stateOffline",
  unknown: "devices.p12.stateUnknown",
};

const addDeviceOpener: PopupOpener = (_args, ctx) => {
  const body = ctx.handle.body();
  if (getDevices() === null) {
    honestNote(body, t("devices.p12.noDoc"));
    return;
  }
  setTitle(ctx, t("devices.p12.title"));

  // Selection state lives in the closure; paint() rebuilds the body from
  // it. One selected device, one profile choice — the dialogue's whole
  // state, nothing hidden in the DOM.
  let selected: string | null = null;
  let profileChoice: string | null = null;

  const paint = (): void => {
    // The doc is read FRESH on every paint (m8 T2): the live lane's
    // deltas install into the mailbox while this dialogue is open, and
    // a repaint from the open-time snapshot would render yesterday's
    // lifecycle. A null mailbox (sign-out mid-open) leaves the last
    // good paint on screen — the body detaches a moment later, and the
    // self-cleaning subscription at the end of this opener leaves on
    // the next notification.
    const doc = getDevices();
    if (doc === null) return;
    body.replaceChildren();
    const placedIds = new Set(doc.placed.map((p) => p.device_id));

    // --- discovered, newest on top ------------------------------------------------
    sectionTitle(
      body,
      `${t("devices.p12.discovered")} (${String(doc.discovered.length)})`,
    );
    const discovered = newestFirst(doc.discovered);
    if (discovered.length === 0) {
      // The doc's own reason, verbatim — the fold says why the lane is
      // empty ("no discovery log configured — ..."), and that IS the
      // answer to "why is my device not here".
      honestNote(body, doc.notes.discovered);
    }
    for (const d of discovered) {
      const isPlaced = placedIds.has(d.device_id);
      const row = el(
        "div",
        "devices-pool-row live" + (selected === d.device_id ? " selected" : ""),
      );
      const head = el("div", "devices-pool-head");
      head.appendChild(el("span", "devices-pool-id", d.device_id));
      if (isPlaced) {
        head.appendChild(el("span", "devices-chip", t("devices.p12.placedChip")));
      }
      row.appendChild(head);
      const sub = el("div", "devices-pool-sub");
      // The lifecycle verdict (m8 T2) first: the store's state, named.
      // The vocabulary is closed — online/offline from the bridge's
      // verdicts, "unknown" for a device no wire has ever announced —
      // but the client renders what arrives: a state outside the
      // vocabulary rides verbatim, dim, never relabeled.
      const stateKey = P12_STATE_KEYS[d.state];
      sub.appendChild(
        el(
          "span",
          stateKey !== undefined
            ? `devices-state devices-state-${d.state}`
            : "devices-state",
          stateKey !== undefined ? t(stateKey) : d.state,
        ),
      );
      const seen =
        d.last_seen !== null
          ? t("devices.p12.lastSeen", { time: fmtClockSeconds(d.last_seen) })
          : t("devices.p12.neverSeen");
      sub.appendChild(el("span", "", seen));
      const when =
        d.discovered_at !== null ? fmtClock(d.discovered_at) : t("devices.p12.unknownWhen");
      sub.appendChild(el("span", "", `${when} · ${d.emitter}`));
      const bound = d.metrics.filter((m) => m.binding !== null).length;
      sub.appendChild(
        el(
          "span",
          "",
          `${String(bound)}/${String(d.metrics.length)} ${t("devices.p12.bound")} · ${d.unbound.length} ${t("devices.p12.unbound")}`,
        ),
      );
      if (d.profile !== null) {
        sub.appendChild(el("span", "devices-chip", d.profile));
      }
      row.appendChild(sub);
      // The latest readings (m8 T2): latest-wins per metric, each with
      // the timestamp it was observed at. A metric with no reading is
      // absent, never zero — the row says what the store holds. Online
      // with nothing yet is named (born, not yet observed); any other
      // state with no readings stays quiet — the sub-line above already
      // tells that story, and a second silence is noise.
      const readingMetrics = Object.keys(d.readings).sort();
      if (readingMetrics.length > 0) {
        const rRow = el("div", "devices-pool-sub devices-pool-readings");
        for (const metric of readingMetrics) {
          const r = d.readings[metric];
          rRow.appendChild(
            el(
              "span",
              "",
              `${metric} ${fmtReadingValue(r.value)} @ ${fmtClockSeconds(r.ts)}`,
            ),
          );
        }
        row.appendChild(rRow);
      } else if (d.state === "online") {
        row.appendChild(
          el(
            "div",
            "devices-pool-sub devices-pool-readings dim",
            t("devices.p12.noReadingsYet"),
          ),
        );
      }
      const picked = d.device_id;
      row.addEventListener("click", () => {
        selected = picked;
        // The best match pre-selects; the operator may override it — the
        // binding preview follows the choice, never the other way.
        profileChoice = d.profile;
        paint();
      });
      body.appendChild(row);
    }

    // --- the selected device: binding preview + profile choice + arm ----------------
    if (selected !== null) {
      const dev =
        doc.discovered.find((d) => d.device_id === selected) ?? null;
      if (dev === null) {
        // The selection names a device the doc no longer carries (a
        // refetch landed between click and paint) — named, never guessed.
        honestNote(body, `${t("devices.p12.gone")} · ${selected}`);
        selected = null;
      } else {
        sectionTitle(body, t("devices.p12.bindingFor"));
        const profile =
          profileChoice !== null ? profileById(doc, profileChoice) : null;
        for (const m of dev.metrics) {
          const row = el("div", "devices-metric-row");
          row.appendChild(el("span", "devices-metric-name", m.name));
          const bind = profile?.readouts.find((r) => r.metric === m.name);
          row.appendChild(
            el(
              "span",
              "devices-metric-topic",
              m.topic,
            ),
          );
          if (profile === null) {
            row.appendChild(
              el("span", "devices-metric-state", t("devices.p12.chooseProfileFirst")),
            );
          } else if (bind !== undefined) {
            row.appendChild(
              el(
                "span",
                "devices-metric-state bound",
                `${bind.primitive}${bind.unit !== undefined ? ` · ${bind.unit}` : ""}`,
              ),
            );
          } else {
            // Unbound metrics are NAMED, never guessed — the same
            // honesty the fold applies at discovery.
            row.appendChild(
              el(
                "span",
                "devices-metric-state unbound",
                t("devices.p12.unboundByProfile"),
              ),
            );
          }
          // The fold's INFERRED type (Mike's 2026-12-29 ruling: the
          // datatype rides the discovery) shows on every row it rides —
          // bound or not, profile chosen or not. The wire value, never
          // a guess; absent on legacy births, honestly absent here too.
          if (m.inferred !== undefined && m.inferred !== null) {
            row.appendChild(
              el(
                "span",
                "devices-metric-inferred",
                t("devices.p12.inferredType", { type: m.inferred }),
              ),
            );
          }
          body.appendChild(row);
        }

        const control = el("div", "devices-control-row");
        const label = el("label", "", t("devices.p12.profile"));
        const select = el("select", "devices-select");
        const blank = el("option", "", t("devices.p12.chooseProfile"));
        blank.value = "";
        select.appendChild(blank);
        for (const p of doc.profiles) {
          const opt = el("option", "", `${p.name} (${p.id})`);
          opt.value = p.id;
          if (profileChoice === p.id) opt.selected = true;
          select.appendChild(opt);
        }
        select.addEventListener("change", () => {
          profileChoice = select.value === "" ? null : select.value;
          paint();
        });
        label.appendChild(select);
        control.appendChild(label);
        body.appendChild(control);

        if (doc.profiles.length === 0) {
          honestNote(body, t("devices.p12.noProfiles"));
        }

        const actions = el("div", "devices-actions");
        const alreadyPlaced = placedIds.has(dev.device_id);
        const placed = alreadyPlaced ? placedById(doc, dev.device_id) : null;
        const armBtn = el(
          "button",
          "devices-btn primary",
          alreadyPlaced ? t("devices.p12.move") : t("devices.p12.place"),
        );
        armBtn.type = "button";
        armBtn.disabled = profileChoice === null;
        armBtn.title =
          profileChoice === null
            ? t("devices.p12.needProfile")
            : alreadyPlaced
              ? t("devices.p12.moveHint")
              : t("devices.p12.placeHint");
        armBtn.addEventListener("click", () => {
          if (profileChoice === null) return;
          // Arm the placement and get out of the way: the floor's
          // placement mode (layer 4) consumes the mailbox on the next
          // pick, snaps it to the grid, and POSTs the write.
          setPendingPlacement({
            device_id: dev.device_id,
            // A move NAMES the item (the edge mints place's identity);
            // a place carries none — the new item's UUID is server
            // authority, never client-invented.
            placement_id: alreadyPlaced && placed !== null
              ? placed.placement_id
              : undefined,
            base_version: alreadyPlaced && placed !== null ? placed.version : 0,
            mode: alreadyPlaced ? "move" : "place",
            // The selected profile rides the place write so the fold can
            // join readings through it. A move keeps the placed record's
            // profile — the dropdown may name a different one, and the
            // edge reads no profile_id on move anyway.
            profile_id: alreadyPlaced ? undefined : profileChoice,
          });
          ctx.handle.close();
        });
        actions.appendChild(armBtn);
        body.appendChild(actions);
      }
    } else {
      honestNote(body, t("devices.p12.selectHint"));
    }

    // --- assigned, pinned at the bottom ----------------------------------------------
    sectionTitle(
      body,
      `${t("devices.p12.assigned")} (${String(doc.placed.length)})`,
    );
    if (doc.placed.length === 0) {
      honestNote(body, t("devices.p12.emptyAssigned"));
    }
    for (const p of doc.placed) {
      const row = el("div", "devices-pool-row live");
      const head = el("div", "devices-pool-head");
      head.appendChild(el("span", "devices-pool-id", p.device_id));
      head.appendChild(el("span", "devices-chip", `v${String(p.version)}`));
      row.appendChild(head);
      const sub = el("div", "devices-pool-sub");
      const prof = profileById(doc, p.profile_id);
      sub.appendChild(
        el(
          "span",
          "",
          `${p.room ?? t("devices.p12.noRoom")} · x ${String(p.point.x)} y ${String(p.point.y)} · ${prof?.name ?? t("devices.p12.noProfile")}`,
        ),
      );
      row.appendChild(sub);
      const actions = el("div", "devices-row-actions");
      const viewId = p.device_id;
      const viewBtn = el("button", "devices-btn small", t("devices.p10.title"));
      viewBtn.type = "button";
      viewBtn.addEventListener("click", () => {
        ctx.openPopup("P10", { deviceId: viewId });
      });
      actions.appendChild(viewBtn);
      if (can(currentRole(), "device:write")) {
        const moveId = p.device_id;
        const placementId = p.placement_id;
        const baseVersion = p.version;
        const moveBtn = el("button", "devices-btn small", t("devices.p12.move"));
        moveBtn.type = "button";
        moveBtn.addEventListener("click", () => {
          setPendingPlacement({
            device_id: moveId,
            placement_id: placementId,
            base_version: baseVersion,
            mode: "move",
          });
          ctx.handle.close();
        });
        actions.appendChild(moveBtn);
      }
      row.appendChild(actions);
      body.appendChild(row);
    }

    // --- the profile note: authoring stays repo-side ---------------------------------
    honestNote(body, t("devices.p12.profilesNote"));
  };

  paint();

  // The live lane's deltas repaint the pool while this dialogue is open
  // (m8 T2 — NBIRTH/NDEATH and readings visible without a reload; the
  // floor moves, so does the pool). Same self-cleaning subscription the
  // simulator's scenario menu uses: PopupHandle has no teardown hook, so
  // the listener leaves on the first notification after the body detaches
  // (bounded, self-healing — the popup primitive removes the element on
  // close).
  const unsubDoc = onDevicesChange(() => {
    if (!body.isConnected) {
      unsubDoc();
      return;
    }
    paint();
  });
};

// --- P13: the users menu ------------------------------------------------------------------------

const usersOpener: PopupOpener = (_args, ctx) => {
  const body = ctx.handle.body();
  const doc = getDevices();
  if (doc === null) {
    honestNote(body, t("devices.p13.noDoc"));
    return;
  }
  setTitle(ctx, t("devices.p13.title"));

  const canWrite = can(currentRole(), "user:write");
  const subjects = doc.bindable_subjects;

  // Form state in the closure — paint() rebuilds the body, so every
  // typed value lives here, not in a DOM node that the rebuild eats.
  let addUsername = "";
  let addLevel: string | null = doc.levels[0] ?? null;
  let addSubject: string | null =
    subjects !== null && subjects.length > 0 ? subjects[0] : null;
  let renaming: string | null = null; // username whose rename input is open
  let renameValue = "";
  let removeArmed: string | null = null; // username awaiting the confirming click
  let status = "";

  const paint = (): void => {
    body.replaceChildren();

    // --- the roster -----------------------------------------------------------------
    sectionTitle(body, `${t("devices.p13.roster")} (${String(doc.users.length)})`);
    if (doc.users.length === 0) {
      // The seed is empty ON PURPOSE — names are the operator's, not
      // ours. The empty is a fact, stated plainly.
      honestNote(body, t("devices.p13.emptyRoster"));
    }
    for (const u of doc.users) {
      const row = el("div", "devices-user-row");
      if (renaming === u.username) {
        const input = el("input", "devices-input");
        input.value = renameValue;
        input.addEventListener("input", () => {
          renameValue = input.value;
        });
        row.appendChild(input);
        const confirmBtn = el("button", "devices-btn small", t("devices.p13.renameConfirm"));
        confirmBtn.type = "button";
        confirmBtn.addEventListener("click", () => {
          void doWrite({
            action: "rename",
            username: u.username,
            new_username: renameValue.trim(),
            base_version: doc.users_version,
          });
          renaming = null;
          renameValue = "";
        });
        const cancelBtn = el("button", "devices-btn small", t("devices.p13.renameCancel"));
        cancelBtn.type = "button";
        cancelBtn.addEventListener("click", () => {
          renaming = null;
          renameValue = "";
          paint();
        });
        row.appendChild(confirmBtn);
        row.appendChild(cancelBtn);
      } else {
        row.appendChild(el("span", "devices-user-name", u.username));
        row.appendChild(el("span", "devices-user-level", u.level));
        row.appendChild(el("span", "devices-user-subject", u.subject));
        if (canWrite) {
          const actions = el("div", "devices-row-actions");
          const renameBtn = el("button", "devices-btn small", t("devices.p13.rename"));
          renameBtn.type = "button";
          renameBtn.addEventListener("click", () => {
            renaming = u.username;
            renameValue = u.username;
            paint();
          });
          actions.appendChild(renameBtn);
          const removeBtn = el(
            "button",
            "devices-btn small danger" + (removeArmed === u.username ? " armed" : ""),
            removeArmed === u.username
              ? t("devices.p13.removeConfirm")
              : t("devices.p13.remove"),
          );
          removeBtn.type = "button";
          removeBtn.addEventListener("click", () => {
            if (removeArmed !== u.username) {
              // Two-step: the first click arms, the second removes. A
              // destructive write without a moment of doubt is how
              // rosters get erased by accident.
              removeArmed = u.username;
              paint();
              return;
            }
            removeArmed = null;
            void doWrite({
              action: "remove",
              username: u.username,
              base_version: doc.users_version,
            });
          });
          actions.appendChild(removeBtn);
          row.appendChild(actions);
        }
      }
      body.appendChild(row);
    }

    if (!canWrite) {
      honestNote(body, t("devices.p13.cannotWrite"));
    }

    // --- the add form -------------------------------------------------------------------
    if (canWrite) {
      sectionTitle(body, t("devices.p13.addUser"));
      const form = el("div", "devices-form");

      const nameInput = el("input", "devices-input");
      nameInput.placeholder = t("devices.p13.username");
      nameInput.value = addUsername;
      nameInput.addEventListener("input", () => {
        addUsername = nameInput.value;
      });
      form.appendChild(nameInput);

      const levelSelect = el("select", "devices-select");
      for (const lvl of doc.levels) {
        const opt = el("option", "", lvl);
        opt.value = lvl;
        if (addLevel === lvl) opt.selected = true;
        levelSelect.appendChild(opt);
      }
      levelSelect.addEventListener("change", () => {
        addLevel = levelSelect.value;
      });
      form.appendChild(levelSelect);

      if (subjects === null || subjects.length === 0) {
        // The doc cannot enumerate subjects — the bind is impossible,
        // and the form says so instead of pretending.
        honestNote(body, t("devices.p13.subjectsUnavailable"));
      } else {
        const subjectSelect = el("select", "devices-select");
        for (const s of subjects) {
          const opt = el("option", "", s);
          opt.value = s;
          if (addSubject === s) opt.selected = true;
          subjectSelect.appendChild(opt);
        }
        subjectSelect.addEventListener("change", () => {
          addSubject = subjectSelect.value;
        });
        form.appendChild(subjectSelect);
      }

      const addBtn = el("button", "devices-btn primary", t("devices.p13.add"));
      addBtn.type = "button";
      addBtn.addEventListener("click", () => {
        if (!userAddFormValid(addUsername, addLevel, addSubject)) {
          status = t("devices.p13.invalidForm");
          paint();
          return;
        }
        void doWrite({
          action: "add",
          username: addUsername.trim(),
          base_version: doc.users_version,
          level: addLevel ?? undefined,
          subject: addSubject ?? undefined,
        });
      });
      form.appendChild(addBtn);
      body.appendChild(form);
    }

    // --- status + version note -----------------------------------------------------------
    if (status !== "") {
      const s = el("div", "devices-status");
      s.textContent = status;
      body.appendChild(s);
    }
    honestNote(
      body,
      `${t("devices.p13.rosterVersion")} v${String(doc.users_version)} — ${t("devices.p13.staleNote")}`,
    );

    // --- notifications: present-but-inert, named so it cannot lie ------------------------
    sectionTitle(body, t("devices.p13.notifications"));
    if (doc.notifications === null) {
      honestNote(body, t("devices.p13.notificationsUnavailable"));
    } else {
      const box = el("div", "devices-notifications");
      const toggle = el("input", "");
      toggle.type = "checkbox";
      toggle.checked = doc.notifications.enabled;
      toggle.disabled = true; // DEACTIVATED: no notifier exists — inert.
      box.appendChild(toggle);
      box.appendChild(
        el(
          "span",
          "",
          doc.notifications.enabled
            ? t("devices.p13.notificationsOn")
            : t("devices.p13.notificationsOff"),
        ),
      );
      body.appendChild(box);
      if (doc.notifications.note !== undefined) {
        honestNote(body, doc.notifications.note);
      }
    }
  };

  /** One write path for every roster action: POST to the edge's users
   * lane (gateway WRITE_PATHS — the twin stays read-only), render the
   * edge's refusal verbatim, then refetch — the pop-up dies on success,
   * and a failed refetch renders honestly in its place. */
  const doWrite = (body_: Record<string, unknown>): void => {
    void (async () => {
      try {
        await postJson("/v1/users", body_);
      } catch (err) {
        status = writeErrorText(err);
        paint();
        return;
      }
      try {
        await ctx.reloadDevices();
      } catch {
        status = t("devices.p13.savedRefreshFailed");
        paint();
      }
    })();
  };

  paint();
};