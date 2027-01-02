// Bootstrap: the shell's whole life is a handful of GETs, a render, and an
// error state with a retry. LIVE on load (Q-default): no polling, no
// websocket — the refresh button re-runs the same path. If /v1/ is
// unreachable, the shell says so plainly; it never shows a stale skeleton
// as if it were live.

import "./styles.css";
import { getJson, postJson, ApiError } from "./api/client.ts";
import type {
  DevicesResponse,
  HealthResponse,
  HierarchyResponse,
  KpisResponse,
  NameWriteBody,
  PerceptionHealthResponse,
  PerceptionLoad,
} from "./api/client.ts";
import {
  renderShell,
  destroyShell,
  type ShellData,
  type NameWriteResult,
  type LogoutResult,
} from "./shell/shell.ts";
import { register } from "./registry/registry.ts";
import { onRoleChange, setRole, roleFromLevel } from "./registry/roles.ts";
import { login, logout, me, signUp } from "./api/auth.ts";
import { openLiveLane, closeLiveLane } from "./api/live.ts";
import { currentSession, signOut, onSessionChange } from "./session.ts";
import { setDevices, toRoomLabels, type RoomLabel } from "./devices.ts";
import { floorPackage } from "./packages/floor/index.ts";
import { ordersPackage } from "./packages/orders/index.ts";
import { alarmsPackage } from "./packages/alarms/index.ts";
import { qualityPackage } from "./packages/quality/index.ts";
import { insightsPackage } from "./packages/insights/index.ts";
import { simulatorPackage } from "./packages/simulator/index.ts";
import { devicesPackage } from "./packages/devices/index.ts";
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

  // A 403 is NOT an outage: the API answered, and it refused. The
  // "could not reach the twin" story would send the operator debugging
  // a healthy stack, and Retry on a policy denial is theater — it
  // refuses again. The refusal screen names the denial, keeps the
  // edge's own words verbatim (ApiError.message carries them), and
  // offers the way out — sign out — instead of the retry loop.
  // (Mike's walkthrough, 2026-12-31: a viewer bound to a narrow
  // subject landed here and was told the API was down.)
  const refused = err instanceof ApiError && err.status === 403;

  const title = document.createElement("h1");
  title.textContent = refused ? t("state.errorRefused") : t("state.error");
  box.appendChild(title);
  const detail = document.createElement("p");
  detail.className = "error-detail";
  detail.textContent = err instanceof ApiError ? err.message : String(err);
  box.appendChild(detail);
  const hint = document.createElement("p");
  hint.className = "error-hint";
  hint.textContent = refused
    ? t("state.errorRefusedHint")
    : t("state.errorHint");
  box.appendChild(hint);
  const action = document.createElement("button");
  action.className = "retry";
  action.type = "button";
  if (refused) {
    action.textContent = t("shell.logout");
    // A 403 refusal is authenticated-but-denied: the token is STILL
    // ALIVE at the edge. A local-only signOut would clear this tab's
    // store and leave a live bearer behind — so the way out goes
    // through the revocation path (logout() -> the edge's revoke, or
    // the honest 401 arm when it is already dead). onLogout never
    // rejects: the confirmed arm swaps the screen through the session
    // listener; an UNconfirmed sign-out is named here rather than
    // pretended away — the hint carries the edge's own words.
    action.addEventListener("click", () => {
      void (async () => {
        const result = await onLogout();
        if (result.status === "refused") {
          hint.textContent = result.detail;
        }
      })();
    });
  } else {
    action.textContent = t("state.retry");
    action.addEventListener("click", onRetry);
  }
  box.appendChild(action);
  root.appendChild(box);
}

// --- the login view (m8 T3) --------------------------------------------------
//
// The screen before the shell: the roster gate plus the credential,
// rendered honestly. The edge's refusals ARE the messages ("no roster
// user 'x'…", "wrong password for user 'x'…") — they render verbatim in
// the card's error slot, never rewritten into chrome that could disagree
// with the edge. The card is built here, not in shell.ts: the same
// precedent as the error-state/loading-state DOM already in this file —
// the shell owns the rendered surface, main.ts owns the screens around
// it.

function showLogin(root: HTMLElement): void {
  // A dead session must not leave orphaned panels polling detached DOM
  // (the same teardown discipline as showError).
  destroyShell();
  root.replaceChildren();
  const card = document.createElement("div");
  card.className = "login-state";

  const title = document.createElement("h1");
  title.textContent = t("auth.title");
  card.appendChild(title);

  const form = document.createElement("form");
  form.className = "login-form";
  const input = document.createElement("input");
  input.className = "login-input";
  input.type = "text";
  input.placeholder = t("auth.usernamePlaceholder");
  input.autocomplete = "username";
  form.appendChild(input);
  // The credential seam (CLOSED — post-review hardening, MISSION.md
  // Open decisions #10): the password rides the request to the edge,
  // which verifies it against the sidecar. It is never stored, logged,
  // or shown back — type="password" keeps it out of the page, and the
  // refusal renders the edge's own words, never a rewritten guess.
  const password = document.createElement("input");
  password.className = "login-input";
  password.type = "password";
  password.placeholder = t("auth.passwordPlaceholder");
  password.autocomplete = "current-password";
  form.appendChild(password);
  const button = document.createElement("button");
  button.className = "login-button";
  button.type = "submit";
  button.textContent = t("auth.signIn");
  form.appendChild(button);
  card.appendChild(form);

  const error = document.createElement("p");
  error.className = "error-detail";
  error.hidden = true;
  card.appendChild(error);

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    void doLogin(root, input.value, password.value, button, error);
  });

  // --- the first user's door (Mike's 2027-01-02 ruling) -----------------
  // The entry renders for EVERY visitor: the surface has no pre-auth
  // roster endpoint (none was built — a fresh stack is not distinguishable
  // by probing), so the EDGE decides. An open door creates the first user
  // and bounces to the login form above; a closed one answers 403 whose
  // detail IS the message — rendered verbatim, the same discipline as
  // every refusal on this card.
  const signup = document.createElement("section");
  signup.className = "signup-state";

  const signupTitle = document.createElement("h2");
  signupTitle.textContent = t("auth.signupTitle");
  signup.appendChild(signupTitle);

  const hint = document.createElement("p");
  hint.className = "signup-hint";
  hint.textContent = t("auth.signupHint");
  signup.appendChild(hint);

  const signupForm = document.createElement("form");
  signupForm.className = "login-form";
  const signupInput = document.createElement("input");
  signupInput.className = "login-input";
  signupInput.type = "text";
  signupInput.placeholder = t("auth.usernamePlaceholder");
  signupInput.autocomplete = "username";
  signupForm.appendChild(signupInput);
  // The same credential discipline as the login form: the password
  // rides the request once, is never stored, logged, or shown back.
  // autocomplete="new-password" — this credential is being CREATED.
  const signupPassword = document.createElement("input");
  signupPassword.className = "login-input";
  signupPassword.type = "password";
  signupPassword.placeholder = t("auth.passwordPlaceholder");
  signupPassword.autocomplete = "new-password";
  signupForm.appendChild(signupPassword);
  const signupButton = document.createElement("button");
  signupButton.className = "login-button";
  signupButton.type = "submit";
  signupButton.textContent = t("auth.signUp");
  signupForm.appendChild(signupButton);
  signup.appendChild(signupForm);

  const signupError = document.createElement("p");
  signupError.className = "error-detail";
  signupError.hidden = true;
  signup.appendChild(signupError);

  signupForm.addEventListener("submit", (event) => {
    event.preventDefault();
    void doSignup(signup, signupInput.value, signupPassword.value,
                  signupButton, signupError, input);
  });
  card.appendChild(signup);

  root.appendChild(card);
  input.focus();
}

/** The sign-in attempt: transport through api/auth.ts, the role scope
 * set from the edge's OWN level (fail-closed on an unknown one), then
 * the normal load. A refusal stays on the card — the edge's words,
 * verbatim, and what's typed stays typed so the fix is one edit away. */
async function doLogin(
  root: HTMLElement,
  username: string,
  password: string,
  button: HTMLButtonElement,
  error: HTMLElement,
): Promise<void> {
  button.disabled = true;
  button.textContent = t("auth.signingIn");
  error.hidden = true;
  try {
    const session = await login(username, password);
    // The session listener ignores non-null answers — this flow owns
    // the sign-in. setRole BEFORE load: the shell renders under the
    // signed-in level from the first paint, never a viewer flash.
    setRole(roleFromLevel(session.level));
    await load(root);
  } catch (err) {
    error.textContent =
      err instanceof ApiError && err.detail !== null
        ? err.detail
        : err instanceof Error
          ? err.message
          : String(err);
    error.hidden = false;
    button.disabled = false;
    button.textContent = t("auth.signIn");
  }
}

/** The first user's door (Mike's 2027-01-02 ruling): the EDGE decides
 * whether the door is open — this function only carries the attempt and
 * renders the answer. A closed roster's 403 shows the edge's own words
 * verbatim (a verdict no retry can change). Success BOUNCES TO LOGIN
 * (ruling 2 — no auto-login, no token rides the answer): the section
 * swaps for the confirmation, the new username lands prefilled in the
 * login input, focus moves there. The password was used once; it is
 * never kept. */
async function doSignup(
  section: HTMLElement,
  username: string,
  password: string,
  button: HTMLButtonElement,
  error: HTMLElement,
  loginInput: HTMLInputElement,
): Promise<void> {
  button.disabled = true;
  button.textContent = t("auth.signingUp");
  error.hidden = true;
  try {
    await signUp(username, password);
    const done = document.createElement("p");
    done.className = "signup-success";
    done.textContent = t("auth.signedUp");
    section.replaceChildren(done);
    loginInput.value = username;
    loginInput.focus();
  } catch (err) {
    error.textContent =
      err instanceof ApiError && err.detail !== null
        ? err.detail
        : err instanceof Error
          ? err.message
          : String(err);
    error.hidden = false;
    button.disabled = false;
    button.textContent = t("auth.signUp");
  }
}

/** The sign-out transport (m8 T3): auth.ts owns the wire (the edge's
 * revoke, or the honest 401 arm when the token is already dead), this
 * owns the shell's wording. Never rejects — the chip renders the
 * refusal inline; a confirmed sign-out swaps the screen through the
 * session listener. */
async function onLogout(): Promise<LogoutResult> {
  try {
    await logout();
    return { status: "signedOut" };
  } catch (err) {
    const detail =
      err instanceof ApiError && err.detail !== null
        ? err.detail
        : err instanceof Error
          ? err.message
          : String(err);
    return { status: "refused", detail };
  }
}

/** Boot's session gate (m8 T3): no session = the login view; a stored
 * session is VERIFIED against the edge before the shell loads — the
 * token may be dead (revoked, gateway restarted) and the roster's level
 * may have moved since it was minted. Verification IS the me() call,
 * and its answer is the role's source of truth, not the stored copy. */
async function bootSession(root: HTMLElement): Promise<void> {
  if (currentSession() === null) {
    showLogin(root);
    return;
  }
  try {
    const identity = await me();
    setRole(roleFromLevel(identity.level));
    await load(root);
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      // The stored token is dead. me() is auth-family, so client.ts's
      // 401 hook does not fire for it — the death is named HERE: sign
      // out (the listener swaps the login view onto the screen).
      signOut();
      return;
    }
    // Anything else (edge down, 503) is a broken surface, not a dead
    // session: the error state, with a retry that re-runs this gate.
    showError(root, err, () => void bootSession(root));
  }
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

/** The sidebar's room list — layout order + labels, nothing else. The
 * floor package validates the FULL layout for the scene; a layout that
 * cannot be read degrades the devices section to an honest gap (rooms:
 * null — every placed device lands unassigned, named), it never takes
 * the shell down with it. */
async function loadRooms(): Promise<RoomLabel[] | null> {
  try {
    return toRoomLabels(await getJson<unknown>("/v1/layout"));
  } catch {
    return null;
  }
}

async function load(root: HTMLElement): Promise<void> {
  const loading = document.createElement("div");
  loading.className = "loading-state";
  loading.textContent = t("state.loading");
  root.replaceChildren(loading);

  try {
    // The devices doc is HARD (O7): /v1/devices always answers (an
    // honest empty rides notes), so a failure here is a broken surface —
    // the same posture as kpis/hierarchy/health. Rooms are soft: the
    // sidebar degrades honestly, the floor's own fetch fails loudly.
    const [kpis, hierarchy, health, perception, devicesDoc, rooms] =
      await Promise.all([
        getJson<KpisResponse>("/v1/kpis"),
        getJson<HierarchyResponse>("/v1/hierarchy"),
        getJson<HealthResponse>("/v1/health"),
        loadPerception(),
        getJson<DevicesResponse>("/v1/devices"),
        loadRooms(),
      ]);
    setDevices(devicesDoc.devices);
    const data: ShellData = {
      kpis,
      hierarchy,
      health,
      perception,
      devices: devicesDoc.devices,
      rooms,
    };
    lastData = data;
    const callbacks = {
      onRefresh: () => void load(root),
      onDevicesRefresh: reloadDevices,
      onDevicesMailboxRefresh: reloadDevicesMailbox,
      onNameWrite: writeName,
      onLogout,
    };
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
    // The live lane opens WITH the shell (m8 T2): the feed badge has a
    // screen to report to, and the SSE stream has an authenticated
    // session to ride (?token=). Idempotent — a refresh re-runs this
    // path and the already-open lane stays open. The catch arm above
    // never gets here: a failed load has no shell, and the retry
    // re-runs the whole path.
    openLiveLane();
  } catch (err) {
    lastData = null;
    rerender = null;
    setDevices(null);
    // A dead session signed us out mid-load: client.ts's 401 hook
    // already fired and the session listener swapped the login view
    // onto the screen. showError would clobber it — and "Could not
    // reach the twin" is the wrong story for a revoked session. The
    // login view owns the screen; stay out.
    if (currentSession() === null) return;
    showError(root, err, () => void load(root));
  }
}

/** The devices refetch transport (O7) — shared by both reload arms:
 * refold the doc, carry it into lastData (when a shell exists), and
 * reinstall it in the mailbox. */
async function refetchDevices(): Promise<DevicesResponse> {
  const doc = await getJson<DevicesResponse>("/v1/devices");
  if (lastData !== null) {
    lastData = { ...lastData, devices: doc.devices };
  }
  setDevices(doc.devices);
  return doc;
}

/** The devices refetch (O7): refold the doc, reinstall it in the
 * mailbox, re-render from the new data. A successful write calls this —
 * teardown closes the writing pop-up (acceptable for rare writes) and
 * the surface comes back carrying the new fold. Rejects when the refetch
 * itself fails; the caller renders THAT honestly. No shell rendered =
 * nothing to refresh: the write landed and the error state already tells
 * the truth. */
async function reloadDevices(): Promise<void> {
  if (lastData === null) return;
  await refetchDevices();
  rerender?.();
}

/** The mailbox-only refetch (O7's 409 arm): refold the doc and
 * reinstall it in the mailbox — NO re-render. The caller is the floor's
 * placement banner after a stale-base refusal: the edge's words must
 * stay on screen, and a re-render would remount the panel (the refusal
 * lives in mount-local state and would die with the old DOM). The
 * mailbox update IS the recovery: the next arm reads the CURRENT
 * version, so the operator's next pick lands instead of 409ing again. */
async function reloadDevicesMailbox(): Promise<void> {
  await refetchDevices();
}

/** The display-name write (O7 #11): post it, refetch on success. The
 * shell owns the wording; this owns the transport. A refusal comes back
 * as the edge's words verbatim (409 names the current names version);
 * a landed write refetches FIRST — the re-render carries the new name
 * before the result resolves — and a landed-write-but-failed-refetch is
 * its own honest arm (↻ is the recovery; a retry would apply twice). */
async function writeName(body: NameWriteBody): Promise<NameWriteResult> {
  try {
    await postJson("/v1/names", body);
  } catch (err) {
    const detail =
      err instanceof ApiError && err.detail !== null
        ? err.detail
        : err instanceof Error
          ? err.message
          : String(err);
    return { status: "refused", detail };
  }
  try {
    await reloadDevices();
    return { status: "saved" };
  } catch {
    return { status: "savedRefreshFailed" };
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
  // Devices (O7): reads the devices mailbox (main.ts is its one writer)
  // and the replay store for P10's history strips — registers with the
  // other readers, after floor (the store's writer) and before the
  // simulator (which writes lane mailboxes).
  register(devicesPackage());
  // Simulator (O6): pop-ups only — the scenario menu and the what-if
  // report. Registered last: it reads the lane mailbox that the shell's
  // pill and its own toggles write, and the floor's poll is its reader.
  register(simulatorPackage());
  // One subscription for the shell's whole life: role change -> re-render
  // from the last good data (O3). The unsubscribe is never needed — the
  // subscription dies with the page.
  onRoleChange(() => rerender?.());
  // m8 T3: the session listener. A dead session (client.ts's 401 hook,
  // or a confirmed sign-out) swaps the login view onto the screen — the
  // shell's state comes down first, the same discipline as showError.
  // Sign-in is NOT handled here: doLogin/bootSession own that flow
  // (setRole + load), so the listener only ever answers the null arm.
  onSessionChange((session) => {
    if (session !== null) return;
    lastData = null;
    rerender = null;
    // The live lane closes with the session (m8 T2): no session = no
    // credential to authenticate the stream, and the badge's story
    // resets to its honest default rather than keeping a dead lane's
    // verdict on screen. The deltas stop with it — applyLiveDelta on
    // a nulled mailbox is a no-op either way, but a closed lane is the
    // honest fact, not a silent one.
    closeLiveLane();
    setDevices(null);
    showLogin(root);
  });
  void bootSession(root);
}

boot();