"""Auth edge (R1 / ROADMAP 5.2): authn + RBAC terminate HERE, stateless.

Ditto gateway pattern: this is the stack's only public surface. The twin
(api/server.py) runs behind it with zero authorization logic — a request
that reaches the twin has already been decided. Tokens are config (env,
``subject:token`` pairs), policy is data (the SAME ``policies.json`` the
twin's surface is documented against — deny wins, default-deny). Every
request is logged as one JSON line, so a denial is visible in
``docker compose logs gateway`` with the policy row that caused it.

Decision order per request — fail-closed at every step:

1. authn: ``Authorization: Bearer <token>`` -> subject (stateless env
   lookup). Missing or unknown token -> 401. No routing knowledge is
   used and no handler runs. Authn comes first EVERYWHERE: a stranger's
   POST is 401, never a method hint.
2. method + the writes (O4 + O7 scope changes, Mike-approved): every
   write path is POST-only and terminates HERE — the twin never sees
   it. ``/v1/alarms/decisions`` (O4: alarm ack/resolve, action
   write:alarms), ``/v1/devices/placements`` and ``/v1/users`` (O7:
   the device lane's placements and user roster, actions write:devices
   / write:users), ``/v1/names`` (O7's display-names lane — set/clear
   a room's or a placed item's display name, action write:names; a
   name is an OVERRIDE, surfaces fall back to the layout label or the
   device id). Authz, then body validation, then append to the
   audit lane (``--audit-log``); the 201 is promised only once the
   record is on disk. The O7 lanes ALSO carry optimistic concurrency:
   the write's ``base_version`` must still match the audit sidecar's
   current version (folded BEFORE decide() runs — the brain stays
   file-free) or the write is a 409 naming the current one. The fold +
   staleness check + append are ONE atomic step under a write lock —
   the 409 contract holds under concurrency, not just in sequence.
   Every other write method is 405 at the edge (the twin is
   read-only by construction too — the edge refuses first, loudly).
   O5 (Mike-approved LLM scope) extends the O4 lane's vocabulary:
   ``approve`` on a ``recommendation`` target (the ADVISORY-approval
   rule — approval lands in the audit lane, nothing executes).
2b. the edge-owned grounded ask (O5, m9 Q1): POST ``/v1/ask`` — authn,
   method, authz (``read:ask``), body validation all happen in decide()
   like every other route; the handler then hands the question (and the
   twin bearer) to the INJECTED ask tool, which owns the WHOLE ask:
   grounding from the twin (events + findings + kpis), the model call,
   citation validation against the real log — all of it lives THERE,
   while the pure contract (build_grounding, citations, prompts) stays
   HERE, test-pinned and single-source. An answer that could not be
   grounded is a 502, never a guess; no tool injected -> 503 by name.
3. action: path -> policy action via ACTION_MAP (mirrors the twin's
   ROUTES; a test asserts the two never drift). Unknown path -> no
   action -> step 4's default.
4. RBAC: policies.json. Denied -> 403 citing the policy row. No action
   for the path -> denied by the file's default ("the gateway refuses
   what it cannot grant" — fail-closed, no route-existence oracle).
5. allow: forward to the twin (X-Subject rides along for traceability;
   the caller's bearer rides along too, so the STANDALONE twin — m4,
   the dev stack's edge — can re-verify; the deployed twin m6 trusts
   the edge's decision and ignores it), stream the response back
   verbatim. Upstream down -> 502, never a silent 404.

Standalone by discipline: imports stdlib ONLY — it cannot reach into
the app's internals (an AST test proves it, the m4 consumer pattern).
The gateway could be replaced by any Ditto-shaped edge tomorrow; the
contract is this file's decision order, nothing more.

Run it:  python gateway.py --upstream http://twin:8799 \
             --policy .../policies.json [--host 0.0.0.0] [--port 8799]
         tokens: --tokens 'subject:token,...'  (default: $GATEWAY_TOKENS)
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sys
import threading
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import ParseResult, parse_qs, urlparse

# Path -> policy action. Mirrors the twin's ROUTES (api/server.py);
# tests/test_r1.py asserts the two maps never drift. /v1/entities/<id>
# is the one dynamic family (prefix rule below).
ACTION_MAP: dict[str, str] = {
    "/v1/health":    "read:health",
    "/v1/hierarchy": "read:hierarchy",
    "/v1/entities":  "read:entity",
    "/v1/lineage":   "read:lineage",
    "/v1/machines":  "read:state",
    "/v1/events":    "read:events",
    "/v1/kpis":      "read:kpis",
    "/v1/alarms":    "read:alarms",
    "/v1/findings":  "read:findings",
    # O4 scope change (Mike-approved): the audit lane — human ack/resolve
    # decisions the gateway's ONE write path appends and the twin reads
    # back. Read action like the rest of this map; the write path itself
    # is WRITE_PATHS, deliberately not here.
    "/v1/audit": "read:audit",
    "/v1/telemetry": "read:telemetry",
    # O1 scope change (Mike-approved): perception health doc over /v1/.
    # Mirrored here so the route is never an unguarded production endpoint.
    "/v1/perception-health": "read:perception",
    # O2 scope change (Mike-approved): the floor layout contract. Mirrored
    # here so the route is never an unguarded production endpoint; covered
    # by the ops/analytics/auditor "read" prefix, contractor stays out.
    "/v1/layout": "read:layout",
    # O7 scope change (Mike-approved): the device lane - discovered
    # devices, placements, profiles, users, live readouts. Read action
    # like the rest of this map; the two paths that MUTATE it are
    # WRITE_PATHS, deliberately not here.
    "/v1/devices": "read:devices",
}
ENTITY_PREFIX = "/v1/entities/"

# The write paths — the edge's OWN surface, never forwarded to the twin
# (which stays read-only by construction): O4's alarm ack/resolve, and
# O7's device placements, user roster, and display names (Mike-approved
# scope changes). Deliberately NOT in ACTION_MAP — those are READ
# actions the twin serves; separate by design, so the ROUTES<->ACTION_MAP
# drift test can never conflate the two. All four terminate HERE and
# land in the audit sidecar; the 201 is promised only once the record is
# on disk.
WRITE_PATHS: dict[str, str] = {
    "/v1/alarms/decisions": "write:alarms",
    "/v1/devices/placements": "write:devices",
    "/v1/users": "write:users",
    "/v1/names": "write:names",
}

# The POST-only answers, by path — a 405 names the endpoint it refused,
# never a guess at which write the caller meant.
WRITE_PATH_NOTES = {
    "/v1/alarms/decisions": "the alarm decision endpoint is POST-only",
    "/v1/devices/placements": "the device placement endpoint is POST-only",
    "/v1/users": "the users endpoint is POST-only",
    "/v1/names": "the display-names endpoint is POST-only",
}

# m8 T3 — the auth family: the edge's OWN identity endpoints (login /
# logout / me). They grant nothing — identity, not data access — so
# they are deliberately in NEITHER ACTION_MAP (the drift test pins
# ACTION_MAP == the twin's ROUTES) nor WRITE_PATHS, and they never
# reach the twin. They need an injected session registry; with none
# configured the family answers 503 BY NAME (the paths exist at this
# edge — a silent 404 would be a lie about the namespace).
AUTH_LOGIN_PATH = "/v1/auth/login"
AUTH_LOGOUT_PATH = "/v1/auth/logout"
AUTH_ME_PATH = "/v1/auth/me"
AUTH_SIGNUP_PATH = "/v1/auth/signup"
AUTH_PATHS = frozenset((AUTH_LOGIN_PATH, AUTH_LOGOUT_PATH, AUTH_ME_PATH,
                        AUTH_SIGNUP_PATH))

# The first user's binding — Mike's 2027-01-02 ruling on signup. The
# SUBJECT is policies.json data, never a guess: the strongest subject
# on the ladder (full read surface + the four narrow writes). The LEVEL
# is the reserved Full rung — roles.ts reserves it for "nobody holds it
# without Mike's sign-off", and that ruling IS the sign-off, spent on
# the FIRST name only, and only while the roster is empty. decide()
# refuses a first user bound to a subject the policy file does not
# carry — a ghost binding would grant nothing forever (the write lane's
# own lesson, kept).
SIGNUP_SUBJECT = "ops"
SIGNUP_LEVEL = "full"

# O7: the write vocabularies, mirrored in the twin's devices module
# (milestone-6 mirror of m4's devices.py — the gateway is standalone by
# discipline and cannot import it); tests/test_r1.py pins the three. The
# audit sidecar classifies records by these actions and the twin's fold
# applies them — the edge only ever validates SHAPE and records what a
# human decided (O4 discipline, kept).
DEVICE_WRITE_ACTIONS = ("place", "move", "remove", "config")
USER_WRITE_ACTIONS = ("add", "rename", "remove")
# The display-names lane: set/clear a 'room' or a 'device'. No collision
# with the other lanes' vocabularies — a name record also carries
# 'target', which only the O4 decision lane and this one do (and their
# actions never overlap).
NAME_WRITE_ACTIONS = ("set", "clear")
NAME_TARGET_KINDS = ("room", "device")

# O7 optimistic concurrency (Mike's ruling): every device/user/name
# write carries a base_version; the handler folds the audit sidecar into
# the CURRENT versions before decide() runs, and a stale base is a 409
# naming the current version. The fold + check + append are atomic
# under _WRITE_LOCK — a declared contract must hold under concurrency,
# not just in sequence. The per-device
# placement counter starts at 0 (a device no record has touched); the
# users doc starts at 1, mirroring the seed's users.json — the seed IS
# version 1. The names doc follows the users doc: ONE counter over the
# whole doc (a name is a doc, not a per-item record), seed IS version 1.
DEVICE_VERSION_DEFAULT = 0
USER_VERSION_DEFAULT = 1
NAMES_VERSION_DEFAULT = 1

# The write lock: fold + staleness check + audit append are ONE atomic
# step (the 409 contract above). Two concurrent writes carrying the
# same base_version must not both fold the same state, both pass, and
# both append — that is a vanished edit with no 409 anywhere. Writes
# are rare and single-operator; the lock costs nothing measurable, and
# a write never holds it across network I/O (write paths terminate at
# the edge — they never forward).
_WRITE_LOCK = threading.Lock()

# The narrow write's whole vocabulary. Q7 default (O4): ack + resolve —
# nothing else for alarms/findings. O5 (Mike-approved, gate-mandated):
# ``approve`` joins, but ONLY against a ``recommendation`` target — the
# ADVISORY rule ("recommendations stay advisory; approval lands in the
# audit lane; nothing executes"). The pair matrix below is the contract:
# ack/resolve own the O4 kinds, approve owns the O5 kind, and no cross
# pair is valid (a 400 that names the rule, never a silent accept).
DECISION_ACTIONS = ("ack", "resolve", "approve")
DECISION_TARGET_KINDS = ("violation", "finding", "recommendation")
DECISION_MATRIX: dict[str, tuple[str, ...]] = {
    "ack": ("violation", "finding"),
    "resolve": ("violation", "finding"),
    "approve": ("recommendation",),
}

# O5: the edge-owned grounded ask (Mike-approved LLM scope). NOT in
# ACTION_MAP — like WRITE_PATHS this is the edge's own surface; the
# twin stays read-only and route-free of it, so the ROUTES<->ACTION_MAP
# drift test can never conflate the two. The action rides the policies'
# existing "read" prefix grant (ops/analytics/auditor); contractor's
# narrow allow list keeps it out — default-deny does the rest.
ASK_PATH = "/v1/ask"
ASK_ACTION = "read:ask"
ASK_MAX_QUESTION = 2000

# The local model (O5): the Strata bridge Mike named — OpenAI-shaped,
# loopback, already loaded. Configurable so the endpoint is deployment
# data, never a hard-coded dependency. A reasoning model thinks before
# it answers: the timeout is generous, the question cap is not.
# 4096, not 1024 (Mike's 2026-12-31 go-ahead on the parked experiment,
# with the evidence below): at 1024 the reasoning model truncated
# mid-sentence on the live O5 ask (finish_reason "length"); 2048 ALSO
# truncated it — reproduced twice (once at a pathological 83s, ~25
# tok/s, near this timeout). 4096 completes the same ask at 2514
# tokens in ~18s (~136 tok/s). VRAM measured flat (23457 MiB, peak =
# floor) across every generation at every cap — the engine's int8 KV
# pool is pre-sized at load, so the cap bounds the stop condition,
# never the memory. Re-proved live end-to-end 2026-12-31; evidence in
# MISSION O5 flag #6's addendum.
LLM_URL_DEFAULT = "http://127.0.0.1:18600"
LLM_MODEL_DEFAULT = "qwen4-35b-a3b-balanced"
LLM_TIMEOUT_S = 90
LLM_MAX_TOKENS = 4096

# O6: the simulation lane (m7 MISSION, Mike-approved "lane param"). The
# m5 sim artifacts are read-only files; the EDGE serves them, the twin
# never learns they exist. Deliberately NOT in ACTION_MAP — /v1/sim is
# the edge's own surface (same discipline as WRITE_PATHS and ASK_PATH),
# and the lane param on /v1/events folds at the edge too, because the
# twin has no sim log to fold. Action "read:sim" rides the policies'
# existing "read" prefix grants; contractor's narrow allow list keeps it
# out — its "no derived state" note covers the sim lane exactly.
LANE_PARAM = "lane"
SCENARIO_PARAM = "scenario"
LANE_PHYSICAL = "physical"
LANE_SIM = "sim"
LANES = (LANE_PHYSICAL, LANE_SIM)
SIM_PATH = "/v1/sim"
SIM_ACTION = "read:sim"
# m8 T2: the live lane — the edge's OWN read surface, streaming the
# MQTT bridge's hub over SSE. The named decision: it rides the EXISTING
# read:devices grant (the twin's /v1/devices route already carries it) —
# the floor that renders devices is the floor that watches them arrive;
# contractor's narrow allow list has no device read, so the live lane
# stays out for it, same as the devices doc. NOT in ACTION_MAP — same
# discipline as SIM_PATH and ASK_PATH (the edge's own surfaces, never
# twin routes). The handler STREAMS; decide() only decides.
LIVE_PATH = "/v1/live"
LIVE_ACTION = "read:devices"
# The keep-alive cadence: a comment on the stream every N seconds, so
# proxies that reap idle connections do not kill a quiet lane (and
# EventSource never sees a comment — it is not an event).
LIVE_KEEPALIVE_S = 15.0
# The ONE twin route the lane param folds. Every other /v1/ route answers
# from the twin's own physical fold; asking for lane=sim on those would
# silently serve the physical lane under a SIM badge — refused by name.
SIM_FOLD_PATH = "/v1/events"
# Scenario slugs become directory names under the sim root: the regex is
# the traversal discipline (no "..", no slashes, no absolute paths), and
# the handler re-checks the resolved path stays under the root.
SIM_SCENARIO_RE = re.compile(r"[a-z0-9][a-z0-9_-]*\Z")
# The twin's result discipline, mirrored (m4 server.py DEFAULT/MAX_LIMIT):
# the sim fold answers the same way the physical fold does, or the UI's
# one poll loop would behave differently per lane.
SIM_DEFAULT_LIMIT = 200
SIM_MAX_LIMIT = 1000

WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")

# The decision body is a few hundred bytes; anything near this cap is
# either a bug or someone testing the edge's patience. Capped so a
# hostile Content-Length can't turn one request into an OOM.
MAX_BODY_BYTES = 16 * 1024

FORWARD_TIMEOUT_S = 10


class GatewayError(ValueError):
    """The edge's own configuration is broken — refuse to serve."""


# ---------------------------------------------------------------------------
# the decision brain — pure data checks, no sockets (tests drive it directly)
# ---------------------------------------------------------------------------
def parse_tokens(spec: str) -> dict[str, str]:
    """Parse 'subject:token,subject:token' into {token: subject}.

    Tokens are edge CONFIGURATION, not policy data — but the shape is
    strict and duplicates are loud: one subject, one token, no sharing.
    """
    tokens: dict[str, str] = {}
    for pair in spec.split(","):
        pair = pair.strip()
        if not pair:
            continue
        if ":" not in pair:
            raise GatewayError(f"bad token spec {pair!r} — want subject:token")
        subject, _, token = pair.partition(":")
        subject, token = subject.strip(), token.strip()
        if not subject or not token:
            raise GatewayError(f"bad token spec {pair!r} — empty subject/token")
        if token in tokens:
            raise GatewayError(f"duplicate token for {subject!r}/{tokens[token]!r}")
        tokens[token] = subject
    if not tokens:
        raise GatewayError("no tokens configured — the edge refuses to serve "
                           "without authn")
    return tokens


def load_policies(path: str | Path) -> dict:
    """Parse and validate policies.json. Malformed policy = loud refusal.

    Same validation contract as the twin's former edge (m4 3.4):
    default must be 'deny', subjects must be a non-empty dict, grants
    must be string lists. The gateway owns the policy now; the file
    itself did not move.
    """
    path = Path(path)
    try:
        policies = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GatewayError(f"cannot read policies {path}: {exc}") from exc
    if policies.get("default") != "deny":
        raise GatewayError("policies.json default must be 'deny' "
                           "(default-deny is the pattern; an allow-by-default "
                           "file is not a policy)")
    subjects = policies.get("subjects")
    if not isinstance(subjects, dict) or not subjects:
        raise GatewayError("policies.json needs a non-empty 'subjects' object")
    for name, subj in subjects.items():
        for key in ("allow", "deny"):
            grants = subj.get(key, [])
            if not isinstance(grants, list) or not all(
                    isinstance(g, str) for g in grants):
                raise GatewayError(f"subject {name!r}: {key} must be a list "
                                   "of permission strings")
    return policies


def _pattern_grants(action: str, patterns: list[str]) -> bool:
    """Prefix-segment match: 'read' grants 'read:kpis'; 'read:k' does not."""
    return any(p == action or action.startswith(p + ":") for p in patterns)


def authorize(policies: dict, subject: str,
              action: str) -> tuple[bool, str]:
    """The edge's whole authorization decision: (allowed, why).

    Deny wins over allow; an unknown subject falls through to the file's
    default (deny). The 'why' cites the policy — a denial a human can
    read and fix in data, not in code.
    """
    subj = policies.get("subjects", {}).get(subject)
    if subj is None:
        return False, (f"denied: subject {subject!r} is not in policies.json "
                       f"— default {policies['default']}")
    if _pattern_grants(action, subj.get("deny", [])):
        return False, (f"denied: policies.json denies {action!r} for "
                       f"{subject!r} (deny wins)")
    if _pattern_grants(action, subj.get("allow", [])):
        return True, f"allowed: policies.json grants {action!r} to {subject!r}"
    return False, (f"denied: policies.json grants nothing for {action!r} on "
                   f"{subject!r} — default {policies['default']}")


def route_action(path: str) -> str | None:
    """Path -> policy action, or None (unknown path = no grantable action).

    The gateway deliberately keeps NO routing knowledge beyond the
    action map: it grants or denies, it never guesses what a path means.
    An unknown path yields None and the decision falls through to the
    policy default — fail-closed, and no route-existence oracle.
    """
    if path in ACTION_MAP:
        return ACTION_MAP[path]
    if path.startswith(ENTITY_PREFIX) and len(path) > len(ENTITY_PREFIX):
        return ACTION_MAP["/v1/entities"]
    return None


def _validate_decision(
        body: str | bytes | None) -> tuple[dict | None, str | None]:
    """Parse and validate a decision body. (record fields, error detail).

    Pure: no file, no clock — the caller stamps ``at``. The narrow write
    accepts exactly the shapes in DECISION_MATRIX (O4: ack/resolve on
    violations and findings; O5: approve on recommendations); anything
    else is a 400 that names the problem. The target id is opaque here:
    the gateway knows nothing of the twin's violation/finding schemas,
    it records what a human decided against — it does not second-guess
    whether the target still exists (a resolved finding does not
    un-resolve; the lane is append-only).
    """
    if body is None:
        return None, "a decision needs a JSON body"
    try:
        doc = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return None, f"body is not valid JSON: {exc}"
    if not isinstance(doc, dict):
        return None, "body must be a JSON object"
    action = doc.get("action")
    if action not in DECISION_ACTIONS:
        return None, ("'action' must be one of "
                      + ", ".join(repr(a) for a in DECISION_ACTIONS)
                      + f" — got {action!r}")
    target = doc.get("target")
    if not isinstance(target, dict):
        return None, "'target' must be an object: {kind, id}"
    kind = target.get("kind")
    if kind not in DECISION_TARGET_KINDS:
        return None, ("'target.kind' must be one of "
                      + ", ".join(repr(k) for k in DECISION_TARGET_KINDS)
                      + f" — got {kind!r}")
    # The pair matrix (O5): ack/resolve own the O4 kinds, approve owns
    # the recommendation kind. A cross pair is a 400 naming the rule —
    # the lane never guesses what a decision against the wrong kind
    # meant (an "approve" on a violation is not a resolution, and a
    # "resolve" on a recommendation pretends nothing executes).
    if kind not in DECISION_MATRIX[action]:
        return None, (f"action {action!r} does not apply to target kind "
                      f"{kind!r} — {action!r} applies to "
                      + ", ".join(repr(k) for k in DECISION_MATRIX[action]))
    tid = target.get("id")
    if not isinstance(tid, str) or not tid.strip():
        return None, "'target.id' must be a non-empty string"
    return {"action": action, "target": {"kind": kind, "id": tid}}, None


# ---------------------------------------------------------------------------
# O7 — the device/user write lanes: shape at the edge, roster in the fold
# ---------------------------------------------------------------------------
# Same discipline as the O4 decision lane: the edge validates SHAPE and
# records what a human decided; it knows NO device ids and NO roster, so
# a write the fold cannot apply (a move against an unknown device, a
# rename of someone not on the roster) is named THERE, in the doc's
# notes — never guessed at, never refused here on a fact the edge does
# not hold. The ONE exception is 'subject' (user adds): every user binds
# to a policies.json subject, and that IS the edge's own fact.
def _is_finite_number(value) -> bool:
    """A JSON number that is finite. bool is not a number here (the
    classic isinstance(True, int) footgun), and json.loads happily
    parses NaN/Infinity literals — neither is a coordinate."""
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def _is_uuid(value: str) -> bool:
    """Whether the string parses as a UUID — the floor item's identity
    form (Mike's ruling, 2026-12-29: every item is a UUID)."""
    try:
        uuid.UUID(value)
        return True
    except (ValueError, TypeError):
        return False


def _validate_base_version(doc: dict) -> str | None:
    """The optimistic-concurrency base, SHAPE-checked (decide() checks staleness).

    A missing or wrong-shaped base is a 400; the staleness check needs
    the sidecar fold, which is decide()'s input, not the body's.
    """
    base = doc.get("base_version")
    if not isinstance(base, int) or isinstance(base, bool) or base < 0:
        return ("'base_version' must be a non-negative integer — the "
                f"version of the doc you just read — got {base!r}")
    return None


def _validate_point(doc: dict) -> str | None:
    """The 'point' field, or an error naming what is wrong. Plan frame
    (metres, +x east +y north — the /v1/layout frame). The grid snap is
    the UI's job and the room derivation the fold's — the edge validates
    shape only."""
    point = doc.get("point")
    if not isinstance(point, dict):
        return "'point' must be an object: {x, y}"
    for axis in ("x", "y"):
        value = point.get(axis)
        if not _is_finite_number(value):
            return f"'point.{axis}' must be a finite number — got {value!r}"
    return None


def _validate_device_write(
        body: str | bytes | None) -> tuple[dict | None, str | None]:
    """Parse and validate a device placement write. (record fields, error).

    Pure: no file, no clock — the caller stamps ``at``, mints a place's
    ``placement_id``, and stamps the resulting ``version``. Actions:
    place/move/remove/config. Identity is the ITEM (Mike's ruling,
    2026-12-29): every floor item is a placement UUID. place CREATES a
    new item — its base_version must be 0 and the edge mints its
    placement_id; move/config/remove NAME the item by that UUID (the
    device_id rides along for the record's self-description). place may
    carry a profile binding and a config; move needs only the new
    point; config must carry a config; remove needs nothing else — the
    fold masks the removed item's history, and re-placing the same
    device is a NEW item with a fresh counter.
    """
    if body is None:
        return None, "a device write needs a JSON body"
    try:
        doc = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return None, f"body is not valid JSON: {exc}"
    if not isinstance(doc, dict):
        return None, "body must be a JSON object"
    action = doc.get("action")
    if action not in DEVICE_WRITE_ACTIONS:
        return None, ("'action' must be one of "
                      + ", ".join(repr(a) for a in DEVICE_WRITE_ACTIONS)
                      + f" — got {action!r}")
    device_id = doc.get("device_id")
    if not isinstance(device_id, str) or not device_id.strip():
        return None, "'device_id' must be a non-empty string"
    err = _validate_base_version(doc)
    if err is not None:
        return None, err
    fields = {"action": action, "device_id": device_id,
              "base_version": doc["base_version"]}
    if action == "place":
        # A place starts a NEW item: the base is always 0, and the
        # placement_id is MINTED by the edge (decide stamps it) — the
        # item's UUID is server authority, never client-invented.
        if doc["base_version"] != 0:
            return None, ("'base_version' must be 0 for a place — a "
                          "placement starts a NEW floor item; got "
                          f"{doc['base_version']}")
    else:
        pid = doc.get("placement_id")
        if not isinstance(pid, str) or not _is_uuid(pid):
            return None, ("a move/config/remove names the floor item by "
                          "'placement_id' (the UUID from the devices "
                          f"doc) — got {pid!r}")
        fields["placement_id"] = pid
    if action in ("place", "move"):
        err = _validate_point(doc)
        if err is not None:
            return None, err
        fields["point"] = {"x": doc["point"]["x"], "y": doc["point"]["y"]}
        if action == "place":
            profile_id = doc.get("profile_id")
            if profile_id is not None and (not isinstance(profile_id, str)
                                           or not profile_id.strip()):
                return None, ("'profile_id' must be a non-empty string "
                              "when present")
            if profile_id is not None:
                fields["profile_id"] = profile_id
            config = doc.get("config")
            if config is not None and not isinstance(config, dict):
                return None, "'config' must be an object when present"
            if config is not None:
                fields["config"] = config
    elif action == "config":
        config = doc.get("config")
        if not isinstance(config, dict):
            return None, "a config write needs 'config' to be an object"
        fields["config"] = config
    return fields, None


# ---------------------------------------------------------------------------
# credentials (m8 post-review hardening — Mike-approved scope addition,
# MISSION.md Open decisions #10): a password per roster user, hashed,
# verified at login. The seam this closes was NAMED in session.py's
# docstring from T3's build: username-only login against the roster.
#
# The store is a SIDECAR (run/credentials.json), NOT the roster and NOT
# the audit lane: the lane is an append-only record of what a human
# decided — a password hash there could never be removed, not even
# when the user leaves, and the sacred log would carry offline
# cracking targets forever. The SQL mirror folds the ROSTER, never
# credentials. The sidecar is the one place the hashes live, written
# by the user-write lane (add stores, rename moves, remove drops)
# under the same _WRITE_LOCK as the roster record it follows.
# ---------------------------------------------------------------------------

# scrypt: memory-hard, stdlib (hashlib), no dependency. The parameters
# are OWASP's 2024 floor for interactive logins; the record carries
# them, so a future raise never strands the records already stored.
SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SALT_BYTES = 16

CREDENTIALS_SCHEMA = "credentials/1"


def hash_password(password: str) -> str:
    """One password -> one self-describing record:
    ``scrypt$<n>$<r>$<p>$<salt-hex>$<derived-key-hex>``.

    The salt is fresh per password (two users with the same password
    get unrelated records), the parameters ride IN the record (a raise
    never strands stored records), and the plaintext is this function's
    only input — it never rides a record, a log, or a payload anywhere.
    """
    salt = secrets.token_bytes(SALT_BYTES)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt,
                             n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P,
                             dklen=SCRYPT_DKLEN)
    return (f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}"
            f"${salt.hex()}${derived.hex()}")


def verify_password(password: str, encoded: str) -> bool:
    """Constant-time verification against a stored record.

    ANY defect in the record — wrong algorithm, bad parameters, torn
    hex, a non-string — answers False: a corrupt record is a refused
    login, never a crash and never an allow. The parameters are parsed
    out of the record itself, and a record that asks for an absurd
    memory size is refused by hashlib's own limit (ValueError), not
    served — a corrupt store cannot be a DoS.
    """
    if not isinstance(encoded, str):
        return False
    parts = encoded.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
    except ValueError:
        return False
    if not expected:
        return False
    try:
        derived = hashlib.scrypt(password.encode("utf-8"), salt=salt,
                                 n=n, r=r, p=p, dklen=len(expected))
    except (ValueError, MemoryError, TypeError):
        return False
    return hmac.compare_digest(derived, expected)


def load_credentials_doc(path: str | Path) -> tuple[dict | None, str | None]:
    """(doc, error) — the credential sidecar, read and shape-validated.

    A MISSING file is the honest empty state: the store is configured,
    nothing has been set yet (every user is added through the lane,
    which writes the record — an empty file means no passwords exist,
    and login answers "no password is set" by name). A file that exists
    but does not parse, or carries a stranger schema, is an ERROR: the
    edge refuses to authenticate blind against a store it cannot read —
    the same discipline as the roster provider's failures.
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"schema": CREDENTIALS_SCHEMA, "credentials": {}}, None
    except OSError as exc:
        return None, f"the credential store could not be read: {exc}"
    try:
        doc = json.loads(text)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return None, f"the credential store is not valid JSON: {exc}"
    if not isinstance(doc, dict) or doc.get("schema") != CREDENTIALS_SCHEMA:
        return None, ("the credential store carries an unknown schema — "
                      f"expected {CREDENTIALS_SCHEMA!r}, got "
                      f"{doc.get('schema') if isinstance(doc, dict) else type(doc).__name__!r}")
    creds = doc.get("credentials")
    if (not isinstance(creds, dict)
            or any(not isinstance(k, str) or not isinstance(v, str)
                   for k, v in creds.items())):
        return None, ("the credential store's 'credentials' map is "
                      "malformed — every entry must be a username to "
                      "an encoded record, both strings")
    return doc, None


def save_credentials_doc(path: str | Path, doc: dict) -> None:
    """Write the sidecar atomically: temp file + os.replace.

    A crash mid-write never leaves a torn store — the previous doc is
    whole until the replacement lands. The caller holds _WRITE_LOCK,
    so the read-modify-write has no competitor; the atomic replace is
    for the crash, not for concurrency.
    """
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def _validate_login(
        body: str | bytes | None,
        what: str = "login") -> tuple[str | None, str | None,
                                             str | None]:
    """Parse and validate a login (or signup) body. (username, password,
    error).

    The ROSTER decides membership (decide(), against the roster the
    handler fetched); this validator checks SHAPE only: a username is a
    non-empty string, and so is a password. Both are required — the
    credential seam (named in session.py from T3's build) is CLOSED
    (post-review hardening, MISSION.md Open decisions #10): login
    authenticates against the credential sidecar, and an empty or
    absent password is not a credential. ``what`` names the endpoint in
    the no-body error — the shape is ONE validator for both doors, and
    a signup told "a login needs a JSON body" would be a chrome that
    disagrees with the edge.
    """
    if body is None:
        return None, None, f"a {what} needs a JSON body"
    try:
        doc = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return None, None, f"body is not valid JSON: {exc}"
    if not isinstance(doc, dict):
        return None, None, "body must be a JSON object"
    username = doc.get("username")
    if not isinstance(username, str) or not username.strip():
        return None, None, "'username' must be a non-empty string"
    password = doc.get("password")
    if not isinstance(password, str) or not password.strip():
        return None, None, ("'password' must be a non-empty string — "
                            "the edge authenticates against the "
                            "credential store, and an empty password "
                            "is not one")
    return username, password, None


def _validate_user_write(
        body: str | bytes | None,
        policies: dict) -> tuple[dict | None, str | None, str | None]:
    """Parse and validate a user roster write. (record fields, password,
    error).

    add/rename/remove. The ROSTER is the fold's to resolve (a rename of
    someone not on the roster is named in the doc's notes, never applied
    blind — O4 discipline). 'level' is the ladder's name, not the edge's
    knowledge — recorded as given. 'subject' IS the edge's: every user
    binds to a policies.json subject (users.json bind_note — "the
    subject decides what the edge grants"), and a binding to a ghost
    subject would grant nothing forever, so it is a 400 naming the
    known subjects.

    The password rides ONLY on 'add' and ONLY as the second element —
    NEVER inside the record: the audit lane is an append-only record of
    what a human decided, and a plaintext (or even hashed) credential
    there could never be taken back. decide() enforces its presence
    under a session layer (the static edge keeps today's bytes); the
    HANDLER hashes it into the credential sidecar once the record
    lands. rename/remove carry no password — a rename MOVES the stored
    record to the new name, a remove DROPS it.
    """
    if body is None:
        return None, None, "a user write needs a JSON body"
    try:
        doc = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return None, None, f"body is not valid JSON: {exc}"
    if not isinstance(doc, dict):
        return None, None, "body must be a JSON object"
    action = doc.get("action")
    if action not in USER_WRITE_ACTIONS:
        return None, None, ("'action' must be one of "
                            + ", ".join(repr(a) for a in USER_WRITE_ACTIONS)
                            + f" — got {action!r}")
    username = doc.get("username")
    if not isinstance(username, str) or not username.strip():
        return None, None, "'username' must be a non-empty string"
    err = _validate_base_version(doc)
    if err is not None:
        return None, None, err
    fields = {"action": action, "username": username,
              "base_version": doc["base_version"]}
    password: str | None = None
    if action == "add":
        level = doc.get("level")
        if not isinstance(level, str) or not level.strip():
            return None, None, ("an 'add' needs 'level' to be a non-empty "
                                "string — the ladder is the twin's data, "
                                "the edge records it as given")
        fields["level"] = level
        subject = doc.get("subject")
        subjects = policies.get("subjects", {})
        if not isinstance(subject, str) or subject not in subjects:
            return None, None, ("'subject' must be a policies.json subject — "
                                "known: "
                                + ", ".join(repr(s) for s in sorted(subjects))
                                + f" — got {subject!r}")
        fields["subject"] = subject
        # The password: SHAPE here, PRESENCE is decide()'s (only a
        # session layer demands it — the static edge keeps today's
        # bytes). A password that rides along but is malformed is
        # refused HERE, by name, before anything lands.
        password = doc.get("password")
        if password is not None and (not isinstance(password, str)
                                     or not password.strip()):
            return None, None, ("'password' must be a non-empty string — "
                                "the edge stores it hashed in the "
                                "credential sidecar, and an empty "
                                "password is not one")
    elif action == "rename":
        new = doc.get("new_username")
        if not isinstance(new, str) or not new.strip():
            return None, None, "'new_username' must be a non-empty string"
        fields["new_username"] = new
    # remove: username + base_version is the whole record.
    return fields, password, None


def _validate_name_write(
        body: str | bytes | None) -> tuple[dict | None, str | None]:
    """Parse and validate a display-name write. (record fields, error).

    set/clear against a 'room' or a 'device'. A device is named by its
    PLACEMENT UUID — the floor item's identity (Mike's ruling): a name
    dies with its item (a re-place mints a NEW UUID, so the old name
    never follows), and two items announcing the same device carry two
    names. The edge validates SHAPE only; the fold resolves what
    exists — a clear of something never named is named in the doc's
    notes, never applied blind (O4 discipline). A name is an OVERRIDE,
    never a rename: surfaces fall back to the layout's room label or
    the device's id when no name exists, and 'clear' restores that
    fallback.
    """
    if body is None:
        return None, "a names write needs a JSON body"
    try:
        doc = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return None, f"body is not valid JSON: {exc}"
    if not isinstance(doc, dict):
        return None, "body must be a JSON object"
    action = doc.get("action")
    if action not in NAME_WRITE_ACTIONS:
        return None, ("'action' must be one of "
                      + ", ".join(repr(a) for a in NAME_WRITE_ACTIONS)
                      + f" — got {action!r}")
    target = doc.get("target")
    if not isinstance(target, dict):
        return None, "'target' must be an object: {kind, id}"
    kind = target.get("kind")
    if kind not in NAME_TARGET_KINDS:
        return None, ("'target.kind' must be one of "
                      + ", ".join(repr(k) for k in NAME_TARGET_KINDS)
                      + f" — got {kind!r}")
    target_id = target.get("id")
    if not isinstance(target_id, str) or not target_id.strip():
        return None, "'target.id' must be a non-empty string"
    if kind == "device" and not _is_uuid(target_id):
        return None, ("a device is named by its placement UUID (the "
                      "floor item's identity, from the devices doc) — "
                      f"got {target_id!r}")
    err = _validate_base_version(doc)
    if err is not None:
        return None, err
    fields = {"action": action,
              "target": {"kind": kind, "id": target_id},
              "base_version": doc["base_version"]}
    if action == "set":
        name = doc.get("name")
        if not isinstance(name, str) or not name.strip():
            return None, ("a 'set' needs 'name' to be a non-empty "
                          "string — a name is an override, and an empty "
                          "override is no override at all")
        fields["name"] = name
    # clear: action + target + base_version is the whole record.
    return fields, None


# The fold cache: ONE entry per audit path — (stat key, folded state).
# The sidecar is append-only and every writer goes through _WRITE_LOCK,
# so a cached fold cannot go stale between requests: any landed write
# changes mtime AND size, the key misses, and the fold re-runs. Keeps a
# write lane from re-reading its whole history on every write.
_SIDECAR_FOLD_CACHE: dict[str, tuple[tuple[int, int], dict | None]] = {}


def _sidecar_stat_key(audit_path: Path) -> tuple[int, int]:
    """(mtime_ns, size) — the fold cache key. Missing file -> (0, 0)."""
    try:
        st = audit_path.stat()
    except OSError:
        return (0, 0)
    return (st.st_mtime_ns, st.st_size)


def _fold_sidecar_file(audit_path: Path) -> dict | None:
    """The audit sidecar folded into CURRENT versions. (fold, or None).

    The O7 lanes' optimistic concurrency needs ONE fact from the lane:
    what version is each floor item's placement doc — and the users
    doc — and the names doc — at, right now? The handler folds the
    sidecar BEFORE decide() runs (the brain stays file-free) and this
    is that fold: self-contained stdlib parsing under the SAME
    discipline as the twin's store — torn LAST line is a crash remnant,
    dropped loudly; corruption ANYWHERE ELSE is a real hole.

    - No lane configured (audit_path None) -> None: the edge refuses a
      write it cannot verify (decide() answers 503), never verifies
      blind.
    - Missing file -> empty state: legitimate — no write has ever
      landed; every device sits at DEVICE_VERSION_DEFAULT, the users
      doc at USER_VERSION_DEFAULT and the names doc at
      NAMES_VERSION_DEFAULT (the seeds ARE version 1).
    - Torn LAST line -> dropped with a warning, exactly like the
      store's iter_jsonl.
    - Corruption anywhere else, or an unreadable file -> None: a hole
      in the middle of the write history means no honest current
      version can be named, and a write that cannot be verified is
      refused (503), not guessed at.

    Versions count as the MAX per ITEM (placement_id) across ALL
    records — including removed items, whose counter still advanced
    (the journal IS the version history; the twin's fold masks the
    removed item itself, and a re-place mints a NEW UUID, so the old
    counter can never collide with the fresh one). The max never goes
    backwards, which is what makes the 409 token sound even if the
    sidecar was hand-tampered. The users and names docs count the same
    way at DOC level (one counter each — the lanes advance the whole
    doc per write). A record that is not a device/user/name write
    shape contributes no version: foreign records carry anything (O4
    decisions' actions never overlap the write vocabularies — and
    names records DO carry 'target', but the action decides the lane),
    device writes missing a device_id or a placement_id are pre-UUID
    legacy or malformed, and name writes whose target is foreign shape
    are malformed too. The twin's fold names those records in the
    doc's notes — this fold only counts.
    """
    if not audit_path.exists():
        return {"devices": {}, "users": USER_VERSION_DEFAULT,
                "names": NAMES_VERSION_DEFAULT}
    try:
        text = audit_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"warning: gateway: cannot read the audit lane {audit_path}: "
              f"{exc} — device/user/name writes refuse until it is "
              f"readable", file=sys.stderr)
        return None
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()  # trailing newline — end of file, not a record
    devices: dict[str, int] = {}
    users = USER_VERSION_DEFAULT
    names = NAMES_VERSION_DEFAULT
    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            if i == len(lines) - 1:
                print(f"warning: gateway: dropping torn last line {i + 1} "
                      f"of {audit_path} (never committed — mid-write flush)",
                      file=sys.stderr)
                break
            print(f"warning: gateway: audit lane {audit_path} is corrupt at "
                  f"line {i + 1} — device/user/name writes refuse until "
                  f"it is repaired", file=sys.stderr)
            return None
        if not isinstance(rec, dict):
            continue
        version = rec.get("version")
        if not (isinstance(version, int) and not isinstance(version, bool)
                and version >= 1):
            continue  # not a versioned write record — nothing to count
        action = rec.get("action")
        pid = rec.get("placement_id")
        device_id = rec.get("device_id")
        # Shape decides the lane, never action alone — the twin's
        # discipline. "remove" lives in BOTH write vocabularies, so a
        # device branch that claims by action first swallows every user
        # removal (no device shape -> counted nowhere): the users doc
        # then lags a version behind the lane, and every later user
        # write 409s as stale against a counter the lane disproves.
        # The counter tracks exactly what the twin's fold applies: a
        # device_id AND a placement_id, both non-empty. A record
        # missing either is malformed to the twin — counting it would
        # make the 409 name a version the doc never reached. (No
        # placement_id: pre-UUID legacy — it keys no item. The edge
        # refuses shapeless writes with a 400, so nothing legacy can
        # arrive here again; the twin's fold counts it in the doc's
        # notes.)
        if action in DEVICE_WRITE_ACTIONS \
                and isinstance(pid, str) and pid.strip() \
                and isinstance(device_id, str) and device_id.strip():
            if version > devices.get(pid, DEVICE_VERSION_DEFAULT):
                devices[pid] = version
        elif action in USER_WRITE_ACTIONS:
            username = rec.get("username")
            if isinstance(username, str) and username.strip():
                users = max(users, version)
        elif action in NAME_WRITE_ACTIONS:
            target = rec.get("target")
            # The names counter tracks exactly what the twin's fold
            # applies: a target of shape {kind: room|device, id:
            # non-empty}. A foreign-shaped target is malformed to the
            # twin — counting it here would make the 409 name a
            # version the doc never reached.
            if isinstance(target, dict) \
                    and target.get("kind") in NAME_TARGET_KINDS \
                    and isinstance(target.get("id"), str) \
                    and target["id"].strip():
                names = max(names, version)
    return {"devices": devices, "users": users, "names": names}


def _sidecar_versions(audit_path: Path | None) -> dict | None:
    """_fold_sidecar_file, memoized per (mtime_ns, size) — same result,
    fewer re-reads on a write lane that grows with every placement.

    The cache is honest because the fold is a pure parse of an
    append-only file and every writer goes through _WRITE_LOCK: a stat
    hit cannot be stale.
    """
    if audit_path is None:
        return None
    key = _sidecar_stat_key(audit_path)
    cached = _SIDECAR_FOLD_CACHE.get(str(audit_path))
    if cached is not None and cached[0] == key:
        return cached[1]
    versions = _fold_sidecar_file(audit_path)
    _SIDECAR_FOLD_CACHE[str(audit_path)] = (key, versions)
    return versions


# ---------------------------------------------------------------------------
# O5 — the grounded ask: pure brains, one I/O boundary
# ---------------------------------------------------------------------------
# decide() validates and authorizes /v1/ask like every other route; the
# I/O lives HERE and in the handler. The contract (erp P4's grounding
# rule, extended to the edge by DESIGN §10): an answer is grounded or it
# is a 502 — never a guess dressed as one. Citations are event ids that
# resolve against the REAL log; an id the log does not carry is dropped
# and named, never laundered into a citation.
class AskError(RuntimeError):
    """The ask could not be grounded or answered — the edge says so."""


def _validate_ask(
        body: str | bytes | None) -> tuple[str | None, str | None]:
    """Parse and validate an ask body. (question, error detail).

    Pure: the question in, the question out (stripped), nothing fetched.
    One shape, strictly: {"question": "<1..2000 chars>"} — no context
    field, no extras. The per-object scoping rides the QUESTION (the UI
    pre-seeds "Analyse the state of X now: ..."), which keeps the wire
    contract one field wide and the model's job honest: answer from the
    evidence, cite what you used.
    """
    if body is None:
        return None, "an ask needs a JSON body"
    try:
        doc = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return None, f"body is not valid JSON: {exc}"
    if not isinstance(doc, dict):
        return None, "body must be a JSON object"
    extra = sorted(set(doc) - {"question"})
    if extra:
        return None, ("unknown field(s) " + ", ".join(repr(k) for k in extra)
                      + " — the ask body is exactly {question}")
    question = doc.get("question")
    if not isinstance(question, str):
        return None, "'question' must be a string"
    question = question.strip()
    if not question:
        return None, "'question' must not be empty"
    if len(question) > ASK_MAX_QUESTION:
        return None, (f"'question' is capped at {ASK_MAX_QUESTION} "
                      f"characters — got {len(question)}")
    return question, None


def _event_facts(payload: dict) -> str:
    """One lean line of payload facts for the grounding bundle.

    Scalars only, at most four, in the payload's own key order — the
    bundle carries the shift's shape, not a re-serialization of the log.
    Nested dicts/lists are named but not expanded (a model that needs
    the full payload can be pointed at the event id, which resolves).
    """
    parts: list[str] = []
    for key, value in payload.items():
        if isinstance(value, (str, int, float, bool)) and value != "":
            parts.append(f"{key}={value}")
        if len(parts) == 4:
            break
    nested = [k for k, v in payload.items() if isinstance(v, (dict, list))]
    if nested and len(parts) < 4:
        parts.append("fields=" + ",".join(nested[:3]))
    return " ".join(parts) if parts else "(no scalar facts)"


def build_grounding(events_doc: dict, findings_doc: dict,
                    kpis_doc: dict | None,
                    recent: int = 40) -> str:
    """The evidence bundle — PURE, compact, honest about its own edges.

    What the model is allowed to know: the shift's event census, the
    quality-gate fold, the most recent events with their facts, the
    findings lane (or its honest note), and the KPI headline (or the
    reason it is missing). Everything in the bundle is a fold over the
    twin's own answers — nothing is invented, and every truncation the
    routes declared is declared here too.
    """
    events = events_doc.get("events")
    if not isinstance(events, list):
        raise AskError("the twin's events answer carried no event list — "
                       "grounding refused (an ungrounded ask is a 502)")
    lines: list[str] = []

    # --- the shift's shape -------------------------------------------------
    at_values = [str(e.get("at", "")) for e in events
                 if isinstance(e, dict) and e.get("at")]
    span = (f"{min(at_values)} .. {max(at_values)}" if at_values
            else "(no timestamps in the log)")
    census: dict[str, int] = {}
    for e in events:
        if isinstance(e, dict):
            t = str(e.get("type", "?"))
            census[t] = census.get(t, 0) + 1
    census_line = ", ".join(f"{t}×{n}" for t, n in sorted(census.items()))
    truncated = bool(events_doc.get("truncated"))
    lines.append(f"Shift: {span}, {len(events)} events "
                 f"({'log truncated — oldest events missing' if truncated else 'complete log'})")
    lines.append(f"Event types: {census_line or '(none)'}")

    # --- the quality fold (m1 M2 gate results, as the log recorded them) ---
    gates: dict[str, list[str]] = {}
    for e in events:
        if not isinstance(e, dict) or e.get("type") != "inspection_recorded":
            continue
        p = e.get("payload") or {}
        model = str(p.get("model", "?"))
        gates.setdefault(model, []).append(str(p.get("gate", "?")))
    if gates:
        gate_line = "; ".join(
            f"{model}: {verdicts.count('pass')}/{len(verdicts)} pass"
            + (f" ({', '.join(sorted(set(verdicts) - {'pass'}))})"
               if len(set(verdicts)) > 1 else "")
            for model, verdicts in sorted(gates.items()))
        lines.append(f"Quality gates: {gate_line}")
    else:
        lines.append("Quality gates: none recorded in this log")

    # --- the recent window (oldest first, so the model reads the shift) ----
    recent_events = [e for e in events if isinstance(e, dict)][-recent:]
    lines.append(f"Recent events (last {len(recent_events)} of {len(events)}, oldest first):")
    for e in recent_events:
        payload = e.get("payload") if isinstance(e.get("payload"), dict) else {}
        lines.append(f"  {e.get('event_id', '?')} {e.get('at', '?')} "
                     f"{e.get('type', '?')} {_event_facts(payload)}")

    # --- the findings lane --------------------------------------------------
    findings = findings_doc.get("findings")
    if isinstance(findings, list) and findings:
        lines.append(f"Findings ({len(findings)}):")
        for f in findings[:20]:
            if not isinstance(f, dict):
                continue
            evidence = f.get("evidence")
            ev_line = ""
            if isinstance(evidence, dict) and evidence:
                ev_line = " evidence=" + ",".join(
                    f"{k}={v}" for k, v in list(evidence.items())[:4])
            lines.append(f"  {f.get('finding_id', '?')} "
                         f"[{f.get('status', '?')}] "
                         f"{f.get('sentence', '(no sentence)')}{ev_line}")
    else:
        note = findings_doc.get("note")
        lines.append(f"Findings: none — {note or 'the lane is empty'}")

    # --- the KPI headline (or the honest reason it is missing) -------------
    if isinstance(kpis_doc, dict):
        kpis: list[str] = []
        cycle = kpis_doc.get("cycle")
        if isinstance(cycle, dict):
            order = cycle.get("order")
            if isinstance(order, dict):
                for key in ("order_minutes", "production_minutes"):
                    if key in order:
                        kpis.append(f"{key}={order[key]}")
        wip = kpis_doc.get("wip")
        if isinstance(wip, dict) and "count" in wip:
            kpis.append(f"wip_count={wip['count']}")
        lines.append(f"KPIs: {', '.join(kpis) if kpis else '(no headline figures)'}"
                     f" (as_of {kpis_doc.get('as_of', '?')})")
    else:
        lines.append("KPIs: unavailable — the kpis route did not answer; "
                     "the bundle carries events and findings only")
    return "\n".join(lines)


# Event ids in the canonical log look like EV-000091. The pattern is
# deliberately loose (4+ digits): an id the model MANGLES still gets
# caught by validation against the real log — extraction is not trust.
_CITATION_RE = re.compile(r"EV-\d{4,}")


def extract_citations(text: str) -> list[str]:
    """The event ids a model cited, in order of first appearance, deduped.

    Pure over text: [EV-000091] markers, bare EV-000091 mentions, and
    repeated citations all behave the same. Whether a cited id is real
    is validate_citations' job — extraction never vouches.
    """
    seen: dict[str, None] = {}
    for match in _CITATION_RE.finditer(text):
        seen.setdefault(match.group(0), None)
    return list(seen)


def validate_citations(cited: list[str], known_ids: set[str]) -> tuple[list[str], list[str]]:
    """(valid, unknown) — valid keeps the citation order the model used.

    An unknown id is DROPPED and NAMED, never laundered: the UI shows
    only citations that resolve, and the honest remainder says what did
    not. This is erp P4's rule at the edge — a claim without a resolving
    citation does not render as cited.
    """
    valid = [c for c in cited if c in known_ids]
    unknown = [c for c in cited if c not in known_ids]
    return valid, unknown


def llm_answer(llm_url: str, llm_model: str, system: str, user: str,
               timeout_s: float = LLM_TIMEOUT_S,
               max_tokens: int = LLM_MAX_TOKENS) -> str:
    """One call to the local model; the answer text out. I/O — the only
    one in this section. Failure is an AskError naming the reason: an
    unreachable model is a 502, and the edge never substitutes its own
    words for the model's.
    """
    request = urllib.request.Request(
        llm_url.rstrip("/") + "/v1/chat/completions",
        data=json.dumps({
            "model": llm_model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "max_tokens": max_tokens,
        }).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as resp:
            doc = json.loads(resp.read())
    except (urllib.error.URLError, TimeoutError, OSError,
            json.JSONDecodeError) as exc:
        raise AskError(f"the model at {llm_url} did not answer: {exc}") \
            from exc
    choices = doc.get("choices")
    if not isinstance(choices, list) or not choices:
        raise AskError("the model's answer carried no choices — refused "
                       "to pass an empty answer off as an answer")
    message = choices[0].get("message") or {}
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        # A reasoning model that spent its whole budget thinking has
        # nothing to answer with — say so, honestly.
        raise AskError("the model returned no answer content (a reasoning "
                       "model that thought past its token budget) — "
                       "refused to pass an empty answer off as an answer")
    return content.strip()


ASK_SYSTEM_PROMPT = """You are the factory's grounded assistant, answering an \
operator's question about the Food Processing Plant's digital twin. You may \
ONLY use the evidence bundle provided. Rules:
- Cite the evidence behind every claim as [EV-XXXXXX], using event ids \
that appear in the bundle. Never invent, guess, or reuse an event id that \
is not in the bundle.
- If the evidence cannot answer the question, say exactly what is missing. \
Never fill a gap with imagination.
- Plain language, short paragraphs. No markdown headers, no bullet-point \
spree.
- You are ADVISORY: you never command machines, and you never claim an \
action was taken. Recommendations are recommendations."""


def build_ask_prompt(bundle: str, question: str) -> str:
    """The user turn: the bundle, then the question. Pure."""
    return (f"=== EVIDENCE BUNDLE ===\n{bundle}\n\n"
            f"=== QUESTION ===\n{question}")


# ---------------------------------------------------------------------------
# O6 — the simulation lane: artifact discipline (the handler owns sockets,
# these functions own the files; tests drive them with tmp roots)
# ---------------------------------------------------------------------------
class SimLaneError(Exception):
    """A sim-lane request that failed on facts, not policy.

    ``status`` is the answer the client gets: 400 for malformed params
    (the caller's fault), 404 for a scenario with no served artifact,
    502 for a corrupt or missing artifact (the deployment's fault),
    503 for an unconfigured lane. The message IS the detail the client
    sees — it names the cause, never the stack.
    """

    def __init__(self, detail: str, status: int = 400):
        super().__init__(detail)
        self.status = status


_SIM_ERROR_KIND = {400: "bad request", 404: "not found",
                   502: "bad gateway", 503: "unavailable"}


def sim_error_payload(exc: SimLaneError) -> dict:
    """SimLaneError -> the edge's error envelope. Pure."""
    return {"error": _SIM_ERROR_KIND.get(exc.status, "error"),
            "detail": str(exc)}


def parse_lane_params(query: str) -> tuple[str, str | None]:
    """Raw query string -> (lane, scenario). Raises SimLaneError (400).

    Discipline — every refusal names its rule:
      - lane absent -> physical (the default lane is never a param lie)
      - lane must be exactly "physical" or "sim", given once
      - scenario requires lane=sim — a scenario selects a simulated run;
        on the physical lane it would silently select nothing
      - scenario slug matches SIM_SCENARIO_RE, given once — the slug
        becomes a directory name under the sim root, so the regex IS
        the traversal discipline, checked here where decide() can
        refuse without touching the filesystem
    """
    # keep_blank_values: "lane=" is a malformed lane, not an absent one —
    # it must fail the rule with its name attached, not slip through as
    # the physical default.
    params = parse_qs(query, keep_blank_values=True)
    lanes = params.get(LANE_PARAM, [])
    scenarios = params.get(SCENARIO_PARAM, [])
    if len(lanes) > 1:
        raise SimLaneError(f"{LANE_PARAM} given more than once — one lane "
                           f"per request, or the edge would have to guess")
    if len(scenarios) > 1:
        raise SimLaneError(f"{SCENARIO_PARAM} given more than once — one "
                           f"scenario per request, or the edge would have "
                           f"to guess")
    lane = lanes[0] if lanes else LANE_PHYSICAL
    if lane not in LANES:
        raise SimLaneError(f"lane must be one of {list(LANES)} — got "
                           f"{lane!r}")
    if not scenarios:
        return lane, None
    slug = scenarios[0]
    if lane != LANE_SIM:
        raise SimLaneError(f"scenario selects a simulated run — it requires "
                           f"lane=sim (the physical lane has no scenarios)")
    if not SIM_SCENARIO_RE.match(slug):
        raise SimLaneError(f"scenario must match {SIM_SCENARIO_RE.pattern} "
                           f"— got {slug!r} (the slug names a directory "
                           f"under the sim root: no traversal, no case "
                           f"games, no slashes)")
    return lane, slug


def _sim_ts(value: str) -> datetime:
    """m4's _ts discipline: naive stamps normalize to UTC, aware stamps
    compare as instants. The sim log's stamps are UTC-aware; a caller's
    since= may be either — never compare the two raw."""
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        return stamp.replace(tzinfo=timezone.utc)
    return stamp


def scan_sim_scenarios(sim_root: Path) -> tuple[list[str], list[dict]]:
    """(servable slugs sorted, skipped dirs named). Pure listing.

    A whatif-* directory counts only when it carries BOTH artifacts
    (events.jsonl + report.json) — a half-written run is not servable,
    and it is NAMED in ``skipped`` rather than vanishing: a directory
    that silently disappears from the menu is how deployments lie.
    """
    base = sim_root / "sim-run"
    valid: list[str] = []
    skipped: list[dict] = []
    if not base.is_dir():
        return valid, skipped
    for entry in sorted(base.iterdir()):
        if not entry.name.startswith("whatif-") or not entry.is_dir():
            continue
        slug = entry.name[len("whatif-"):]
        if not SIM_SCENARIO_RE.match(slug):
            skipped.append({"name": entry.name,
                            "reason": "slug does not match the scenario "
                                      "discipline"})
            continue
        missing = [f for f in ("events.jsonl", "report.json")
                   if not (entry / f).is_file()]
        if missing:
            skipped.append({"name": entry.name,
                            "reason": f"missing {', '.join(missing)}"})
            continue
        valid.append(slug)
    return valid, skipped


def read_sim_log(log_path: Path) -> list[tuple[int, dict]]:
    """The JSONL log as (line_number, record) pairs. Raises 502.

    Strict except for blank lines: a malformed line is a corrupt
    artifact, and a corrupt artifact is NAMED (line number + reason),
    never silently skipped — a fold that drops evidence without saying
    so is worse than one that fails.
    """
    try:
        text = log_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SimLaneError(f"the sim log could not be read: {exc}", 502) \
            from exc
    records: list[tuple[int, dict]] = []
    for n, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        try:
            rec = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise SimLaneError(f"the sim log is corrupt at line {n} — "
                               f"{exc}", 502) from exc
        if not isinstance(rec, dict):
            raise SimLaneError(f"sim log line {n} is not a JSON object",
                               502)
        records.append((n, rec))
    return records


def fold_sim_events(log_path: Path, args: dict) -> dict:
    """The sim log in the twin's /v1/events envelope. Raises SimLaneError.

    Mirrors m4's read_events discipline exactly — {"line": n, **rec}
    pass-through (the record's own source:"sim" rides along, which is
    the gate's end-to-end naming), type/since filters, the twin's
    DEFAULT/MAX limit cap, the truncated flag, and the evidence stamp
    (whole-log counts, last stamp as as_of) — so the UI's one poll loop
    cannot tell which lane it is on except by the ids themselves.

    ``args``: raw query values ({str: str}); absent = missing key.
    """
    records = read_sim_log(log_path)

    since_raw = args.get("since")
    since = None
    if since_raw is not None:
        try:
            since = _sim_ts(since_raw)
        except (TypeError, ValueError) as exc:
            raise SimLaneError(f"since must be an ISO-8601 timestamp — "
                               f"got {since_raw!r}") from exc

    etype = args.get("type")
    kept: list[tuple[int, dict]] = []
    for n, rec in records:
        try:
            at = _sim_ts(str(rec["at"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise SimLaneError(f"sim log line {n} carries no usable 'at' "
                               f"stamp — {exc}", 502) from exc
        if etype is not None and rec.get("type") != etype:
            continue
        if since is not None and at < since:
            continue
        kept.append((n, rec))
    rows = [{"line": n, **rec} for n, rec in kept]

    limit_raw = args.get("limit")
    try:
        limit = int(limit_raw) if limit_raw is not None else SIM_DEFAULT_LIMIT
    except (TypeError, ValueError) as exc:
        raise SimLaneError("limit must be an integer") from exc
    if limit <= 0:
        raise SimLaneError("limit must be positive")
    limit = min(limit, SIM_MAX_LIMIT)
    truncated = len(rows) > limit
    if truncated:
        rows = rows[:limit]

    return {
        "events": rows,
        "truncated": truncated,
        "limit": limit,
        "evidence": {
            "log": str(log_path),
            "events": len(records),
            "as_of": (str(records[-1][1]["at"]) if records else None),
        },
    }


def build_sim_index(sim_root: Path) -> dict:
    """The /v1/sim payload: scenario menu + both deviation folds.

    Read-only file reads and nothing else — the edge serves the m5
    artifacts verbatim (report.json embedded whole, so the UI renders
    faults/citations/summary without a second round trip) and folds no
    math of its own. A missing deviation report is a NAMED gap, never
    a silent null.
    """
    if not sim_root.is_dir():
        raise SimLaneError(f"the sim root is not a directory: {sim_root}",
                           503)
    slugs, skipped = scan_sim_scenarios(sim_root)
    scenarios = []
    for slug in slugs:
        report_path = sim_root / "sim-run" / f"whatif-{slug}" / "report.json"
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SimLaneError(f"the scenario report for {slug!r} is not "
                               f"readable JSON: {exc}", 502) from exc
        if not isinstance(report, dict):
            raise SimLaneError(f"the scenario report for {slug!r} is not "
                               f"a JSON object", 502)
        census = report.get("summary", {}).get("by_type")
        events = (sum(census.values())
                  if isinstance(census, dict) else None)
        scenarios.append({
            "slug": slug,
            "label": report.get("label"),
            "question": report.get("question"),
            "ams_problem_type": report.get("ams_problem_type"),
            "events": events,
            "report": report,
        })

    deviation: dict = {}
    notes: dict = {}
    for lane, rel in (("physical", "run/deviation-report.json"),
                      ("simulation", "sim-run/deviation-report.json")):
        path = sim_root / rel
        if path.is_file():
            try:
                deviation[lane] = json.loads(path.read_text(
                    encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                deviation[lane] = None
                notes[lane] = f"the deviation report at {rel} is not " \
                              f"readable JSON: {exc}"
            continue
        deviation[lane] = None
        notes[lane] = f"no deviation report at {rel} under the sim root"

    return {
        "lane": LANE_SIM,
        "sim_root": str(sim_root),
        "scenarios": scenarios,
        "skipped": skipped,
        "deviation": deviation,
        "deviation_notes": notes,
        "note": "read-only m5 artifacts — the edge serves files; it "
                "folds no math and writes nothing",
    }


def decide(method: str, auth_header: str | None, path: str,
           policies: dict, tokens: dict[str, str],
           body: str | bytes | None = None,
           query: str = "",
           versions: dict | None = None,
           sessions: object | None = None,
           roster: list | None = None,
           roster_error: str | None = None,
           credentials: dict | None = None,
           credentials_error: str | None = None) -> dict:
    """One request, one decision. Pure: (status, payload, log row).

    The whole edge in one function — tests drive this directly, no
    sockets, and the access log is assembled from the same fields the
    client sees, so a denial is never quieter than its 403. ``body`` is
    read by the write paths (O4 decisions, O7 device/user writes) and
    the grounded ask (O5); everything else ignores it. ``query`` is the
    RAW query string (O6): the lane params are validated for EVERY
    request here, so no branch can serve a malformed lane, and lane=sim
    never reaches a route that cannot fold it. ``versions`` (O7) is the
    audit sidecar's fold of CURRENT versions — computed by the handler
    (the brain stays file-free) and consumed ONLY by the device/user
    write lanes: a stale base is a 409 naming the current version, and
    None (lane absent or unreadable) refuses the write (503) rather
    than verifies blind. The O4 decision path ignores it.

    m8 T3: ``sessions`` is the INJECTED session registry (duck-typed —
    this module never imports it), ``roster``/``roster_error`` the
    roster the HANDLER fetched for the login gate and the lockout rule
    (same file-free discipline as ``versions``). With ``sessions``
    None, every session branch is skipped and the decision is today's
    byte-for-byte — the static-token edge is untouched, not patched.

    m8 credentials (post-review hardening): ``credentials``/
    ``credentials_error`` are the credential sidecar the HANDLER read
    (load_credentials_doc's shape). Login verifies the password against
    it; an 'add' under a session layer is refused without it — the edge
    creates no user it cannot give a password to. None = unconfigured
    (503, never a blind allow); an error = the store could not be read
    (503, same discipline as the roster). The static edge (``sessions``
    None) never consults either — byte-for-byte unchanged.
    """
    at = datetime.now(timezone.utc).isoformat()

    # The principal's username, once authn resolved one (m8 T3). Rows
    # assembled AFTER that carry it beside the subject: every decision
    # lands against a person, and the access log says which. Static
    # principals leave it None — their rows keep today's exact shape.
    principal_username: str | None = None

    def row(subject: str | None, action: str | None, verdict: str,
            status: int, payload: dict, why: str | None = None) -> dict:
        log = {"at": at, "method": method, "path": path, "subject": subject,
               "action": action, "decision": verdict, "status": status,
               "why": why}
        if principal_username is not None:
            log["username"] = principal_username
        return {"status": status, "payload": payload, "log": log}

    # 0. the auth family (m8 T3) — the edge's identity endpoints. They
    #    grant nothing (no policy action, no ACTION_MAP entry) and never
    #    reach the twin. With no session layer injected the family is
    #    UNCONFIGURED — 503 by name, never a silent 404.
    if path in AUTH_PATHS and sessions is None:
        detail = ("no session layer is configured on this edge — the "
                  "auth family is not available here (the gateway serves "
                  "static tokens only; the session layer is injected by "
                  "the stack)")
        return row(None, None, "refused", 503,
                   {"error": "unavailable", "detail": detail}, detail)

    # 0a. login — THE exception to authn: it answers without a bearer,
    #     because establishing a bearer is its whole job. It runs
    #     before the lane-param validation (step 1a) because it folds
    #     no lane — there is no malformed-lane answer for a request
    #     that cannot serve one. The ROSTER decides membership and the
    #     CREDENTIAL SIDEcar decides the password (post-review
    #     hardening — the credential seam named in session.py from
    #     T3's build is CLOSED, MISSION.md Open decisions #10): a
    #     login proves the caller holds a roster name AND that name's
    #     password. The edge's denials stay NAMED — the same
    #     discipline as every other refusal at this edge.
    if path == AUTH_LOGIN_PATH:
        if method != "POST":
            return row(None, None, "method_not_allowed", 405,
                       {"error": "method not allowed",
                        "detail": "login is POST-only — it carries the "
                                  "username and the password in the "
                                  "body"},
                       "login is POST-only")
        if roster_error is not None:
            detail = (f"the roster could not be read: {roster_error} — "
                      f"the edge refuses to log anyone in against a "
                      f"blind roster")
            return row(None, None, "refused", 503,
                       {"error": "unavailable", "detail": detail}, detail)
        if credentials_error is not None:
            detail = (f"{credentials_error} — the edge refuses to "
                      f"authenticate against a credential store it "
                      f"cannot read")
            return row(None, None, "refused", 503,
                       {"error": "unavailable", "detail": detail}, detail)
        if credentials is None:
            detail = ("no credential store is configured on this edge — "
                      "login is not available (the stack wires the "
                      "credential sidecar; without it the edge refuses "
                      "to authenticate blind)")
            return row(None, None, "refused", 503,
                       {"error": "unavailable", "detail": detail}, detail)
        username, password, err = _validate_login(body)
        if err is not None:
            return row(None, None, "bad_request", 400,
                       {"error": "bad request", "detail": err}, err)
        match = next((u for u in (roster or [])
                      if isinstance(u, dict)
                      and u.get("username") == username), None)
        if match is None:
            detail = (f"no roster user {username!r} — the login gate is "
                      f"the roster (users.json folded over the audit "
                      f"sidecar); names are added through the "
                      f"write:users lane")
            return row(None, None, "unauthorized", 401,
                       {"error": "unauthorized", "detail": detail},
                       detail)
        # The password: the record must EXIST (an 'add' under a session
        # layer always stores one — a missing record means the sidecar
        # lagged or the store was hand-edited) and must VERIFY. Both
        # failures are the same named 401 family the roster gate
        # already names; neither leaks more than the roster gate's own
        # stranger answer does. The comparison itself is constant-time
        # (verify_password) — a dict miss here is not the secret.
        record = credentials.get("credentials", {}).get(username)
        if record is None:
            detail = (f"no password is set for user {username!r} — every "
                      f"user added through the write:users lane carries "
                      f"one; a missing record means the credential "
                      f"sidecar lagged the roster")
            return row(None, None, "unauthorized", 401,
                       {"error": "unauthorized", "detail": detail},
                       detail)
        if not verify_password(password, record):
            detail = (f"wrong password for user {username!r} — the "
                      f"credential did not verify")
            return row(None, None, "unauthorized", 401,
                       {"error": "unauthorized", "detail": detail},
                       detail)
        subject = match.get("subject")
        level = match.get("level")
        principal_username = username
        # The token itself is the HANDLER's to mint: the registry is
        # state, and decide() decides while the handler acts (the ask's
        # precedent). The binding rides in the payload; the handler
        # appends the credential behind this decision. The row carries
        # the username (the closure picks it up) beside the subject.
        return row(subject, None, "allow", 200,
                   {"username": username, "subject": subject,
                    "level": level},
                   f"allowed: login as {username!r} "
                   f"(subject {subject!r})")

    # 0b. signup — THE first user's door (Mike's 2027-01-02 ruling).
    #     Same exception to authn as login: it answers without a bearer
    #     because there is no bearer to answer to yet. It fires ONLY
    #     against an EMPTY roster — the first user exists and the door
    #     is closed for good. A non-empty roster is a named 403, not a
    #     409: the lockout rule's own lesson — a verdict no retry can
    #     change is never one a UI should hammer. The closed check runs
    #     BEFORE body validation: the door's permanence is the
    #     endpoint's defining truth, and a 400 against a closed door
    #     would invite a retry that can never land.
    #
    #     PRECONDITION — loopback-only bind. This door is unauthenticated
    #     BY DESIGN while the roster is empty, which makes it a
    #     first-past-the-post race for root: whoever reaches the edge
    #     first becomes the Full-rung super admin. Every bind in
    #     deploy/compose.yaml is 127.0.0.1 for exactly that reason. If
    #     this edge ever binds beyond loopback, THIS handler becomes a
    #     privilege-escalation door — put a real authn or a network
    #     boundary in front of it before widening any bind. Mike ruled
    #     the behaviour; this paragraph is the warning label.
    #
    #     The CHECK is decide()'s; the check-and-CREATE is ONE atomic
    #     step in the handler: the caller holds _WRITE_LOCK across
    #     roster-fetch -> this decide -> the record's landing, and the
    #     store mirror inside the landing writes the SAME store the
    #     roster reads — a racer's fetch cannot miss the landed record,
    #     so exactly one signup lands (Mike's ruling 0, proven over
    #     sockets in m9's tests). No token is minted here: the new name
    #     bounces to login and proves its own credential (ruling 2).
    if path == AUTH_SIGNUP_PATH:
        if method != "POST":
            return row(None, None, "method_not_allowed", 405,
                       {"error": "method not allowed",
                        "detail": "signup is POST-only — it carries the "
                                  "username and the password in the "
                                  "body"},
                       "signup is POST-only")
        if roster is None:
            detail = (f"the roster could not be read: "
                      f"{roster_error or 'the roster provider returned nothing'} "
                      f"— the edge refuses to create a first user against "
                      f"a blind roster")
            return row(None, None, "refused", 503,
                       {"error": "unavailable", "detail": detail}, detail)
        if credentials_error is not None:
            detail = (f"{credentials_error} — the edge refuses to create "
                      f"a first user whose credential record it cannot "
                      f"read or store")
            return row(None, None, "refused", 503,
                       {"error": "unavailable", "detail": detail}, detail)
        if credentials is None:
            detail = ("no credential store is configured on this edge — "
                      "signup creates a user who must log in, and the "
                      "edge refuses to create a user whose credential "
                      "cannot be stored")
            return row(None, None, "refused", 503,
                       {"error": "unavailable", "detail": detail}, detail)
        if versions is None:
            detail = ("the audit sidecar could not be folded — signup "
                      "lands a roster record whose version the edge "
                      "cannot verify, and the edge refuses a write it "
                      "cannot verify")
            return row(None, None, "refused", 503,
                       {"error": "unavailable", "detail": detail}, detail)
        if SIGNUP_SUBJECT not in policies.get("subjects", {}):
            detail = (f"the first user binds to {SIGNUP_SUBJECT!r}, which "
                      f"is not a policies.json subject — the edge refuses "
                      f"to create a first user bound to a ghost")
            return row(None, None, "refused", 503,
                       {"error": "unavailable", "detail": detail}, detail)
        if roster:
            detail = ("signup is closed — the roster already carries a "
                      "user; the first user's door opens once, on an "
                      "empty roster, and stays closed after (names are "
                      "added through the write:users lane)")
            return row(None, None, "forbidden", 403,
                       {"error": "forbidden", "detail": detail}, detail)
        username, password, err = _validate_login(body, what="signup")
        if err is not None:
            return row(None, None, "bad_request", 400,
                       {"error": "bad request", "detail": err}, err)
        # The log row carries the new name (the same accountability the
        # login row gives the caller): the closure reads it at row()
        # time. The SUBJECT stays out of the log — no bearer resolved
        # to one; the binding the record carries IS the decision's
        # output, and the why names it.
        principal_username = username
        # Empty roster -> allow. The record carries the honest version
        # arithmetic (the users doc's counter is the lane's per-record
        # max — a roster emptied by removes still advances it), and the
        # HANDLER lands it under the same _WRITE_LOCK hold this decision
        # was made in. The password NEVER rides the record — the lane is
        # append-only forever; the handler hashes it into the credential
        # sidecar behind the record (the user write's own discipline).
        current = versions["users"]
        record = {"at": at, "actor": username, "action": "add",
                  "username": username, "level": SIGNUP_LEVEL,
                  "subject": SIGNUP_SUBJECT, "base_version": current,
                  "version": current + 1, "origin": "ui"}
        return row(None, "add", "allow", 201, record,
                   f"allowed: first-user signup {username!r} "
                   f"(subject {SIGNUP_SUBJECT!r}, level {SIGNUP_LEVEL!r})")

    # 1. authn — bearer token -> principal. A SESSION token resolves
    #    FIRST (m8 T3): the registry is the only authority on it, and a
    #    REVOKED token is named here — never downgraded to "unknown"
    #    and never silently tried against the static map. A static
    #    credential then rides its unchanged path (the same bytes as
    #    before the session layer existed).
    subject = None
    username = None
    level = None
    if sessions is not None:
        bearer = _extract_bearer(auth_header)
        if bearer is not None:
            state, binding, revoked_at = sessions.resolve(bearer)
            if state == "revoked":
                detail = (f"this token was revoked at {revoked_at} — the "
                          f"revocation is permanent for this edge's life; "
                          f"log in again for a fresh one")
                return row(None, None, "unauthorized", 401,
                           {"error": "unauthorized", "detail": detail,
                            "revoked_at": revoked_at},
                           f"revoked token: revoked at {revoked_at}")
            if state == "expired":
                # The registry owns the lifespan; the edge quotes none
                # of its own — the named answer is simply "expired".
                detail = ("this session has expired — a session does not "
                          "outlive its shift; log in again for a fresh "
                          "one")
                return row(None, None, "unauthorized", 401,
                           {"error": "unauthorized", "detail": detail},
                           "session expired")
            if state == "active":
                subject = binding["subject"]
                username = binding["username"]
                level = binding.get("level")
                principal_username = username
    if subject is None:
        subject = _bearer(tokens, auth_header)
    if subject is None:
        return row(None, None, "unauthorized", 401,
                   {"error": "unauthorized",
                    "detail": "Authorization: Bearer <token> is required — "
                              "every route, including health"},
                   "missing or unknown bearer token")

    # 1a. the lane params (O6) — validated for EVERY request, before any
    #     branch sees them: a malformed lane is a 400 that names the
    #     rule, and a scenario slug is traversal discipline checked here
    #     (pure strings; the artifact facts are the handler's I/O).
    #     lane=sim is restricted to the two routes that can honestly
    #     fold it — every other /v1/ route answers from the twin's
    #     physical fold, and serving that under a SIM badge is the exact
    #     lie the O6 gate names, so it is refused here by name.
    try:
        lane, scenario = parse_lane_params(query)
    except SimLaneError as exc:
        return row(subject, None, "bad_request", exc.status,
                   {"error": _SIM_ERROR_KIND.get(exc.status, "error"),
                    "detail": str(exc), "subject": subject},
                   str(exc))
    if lane == LANE_SIM and path not in (SIM_FOLD_PATH, SIM_PATH):
        detail = (f"the sim lane folds only {SIM_FOLD_PATH} and {SIM_PATH} "
                  f"— {path} has no sim fold; asking for lane=sim here "
                  f"would silently serve the physical lane under a SIM "
                  f"badge")
        return row(subject, None, "bad_request", 400,
                   {"error": "bad request", "detail": detail,
                    "subject": subject}, detail)

    # 1a'. the auth family's session endpoints (m8 T3) — logout and me.
    #      They answer for SESSION principals only: a static credential
    #      has no session to revoke and no identity to report (a named
    #      refusal, never a silent half-answer). A REVOKED bearer died
    #      at step 1, already named. The lane params ran first, like
    #      every other authenticated request.
    if path in (AUTH_LOGOUT_PATH, AUTH_ME_PATH):
        expected = "POST" if path == AUTH_LOGOUT_PATH else "GET"
        if method != expected:
            return row(subject, None, "method_not_allowed", 405,
                       {"error": "method not allowed",
                        "detail": f"{path} is {expected}-only"},
                       f"{path} is {expected}-only")
        if username is None:
            detail = (f"{path} answers for sessions only — a static "
                      f"credential has no session behind it")
            return row(subject, None, "forbidden", 403,
                       {"error": "forbidden", "detail": detail,
                        "subject": subject}, detail)
        if path == AUTH_LOGOUT_PATH:
            # The handler revokes (registry state); decide() decided.
            # The response says who was logged out.
            return row(subject, None, "allow", 200,
                       {"username": username},
                       f"allowed: logout as {username!r}")
        # me: the binding IS the answer — the surface re-reads who it
        # is from the edge, never from a UI claim (O3 flag #3).
        return row(subject, None, "allow", 200,
                   {"username": username, "subject": subject,
                    "level": level},
                   f"allowed: me for {username!r}")

    # 1b. the edge-owned grounded ask (O5) — POST-only, like the write
    #     path, and for the same reason: it terminates HERE. decide()
    #     stays pure — it validates and authorizes; the handler does the
    #     I/O (grounding from the twin, one model call, citation
    #     validation). Non-POST is 405 before anything else probes.
    if path == ASK_PATH:
        if method != "POST":
            return row(subject, ASK_ACTION, "method_not_allowed", 405,
                       {"error": "method not allowed",
                        "detail": "the grounded ask endpoint is POST-only"},
                       "the ask endpoint is POST-only")
        allowed, why = authorize(policies, subject, ASK_ACTION)
        if not allowed:
            return row(subject, ASK_ACTION, "forbidden", 403,
                       {"error": "forbidden", "detail": why,
                        "subject": subject, "action": ASK_ACTION}, why)
        question, err = _validate_ask(body)
        if err is not None:
            return row(subject, ASK_ACTION, "bad_request", 400,
                       {"error": "bad request", "detail": err,
                        "subject": subject, "action": ASK_ACTION}, err)
        return row(subject, ASK_ACTION, "allow", 200,
                   {"question": question}, why)

    # 1c. the sim index (O6) — the edge's OWN read surface: GET-only,
    #     action read:sim, the handler serves the m5 artifacts (scan +
    #     file reads; zero math). NOT in ACTION_MAP — same discipline as
    #     ASK_PATH and WRITE_PATHS, so the ROUTES<->ACTION_MAP drift test
    #     can never conflate it with a twin route.
    if path == SIM_PATH:
        if method != "GET":
            return row(subject, SIM_ACTION, "method_not_allowed", 405,
                       {"error": "method not allowed",
                        "detail": "the sim index is GET-only — it reads "
                                  "artifacts, it writes nothing"},
                       "the sim index is GET-only")
        allowed, why = authorize(policies, subject, SIM_ACTION)
        if not allowed:
            return row(subject, SIM_ACTION, "forbidden", 403,
                       {"error": "forbidden", "detail": why,
                        "subject": subject, "action": SIM_ACTION}, why)
        return row(subject, SIM_ACTION, "allow", 200, {}, why)

    # 1d. the live lane (m8 T2) — the edge's OWN read surface: GET-only,
    #     action read:devices (the EXISTING grant — named decision above).
    #     Same shape as the sim index: the brain decides, the handler
    #     acts. The hub being unconfigured is the HANDLER's 503 by name
    #     (this brain stays duck-typed and file-free, same discipline as
    #     the sim root). NOT in ACTION_MAP — same as SIM_PATH.
    if path == LIVE_PATH:
        if method != "GET":
            return row(subject, LIVE_ACTION, "method_not_allowed", 405,
                       {"error": "method not allowed",
                        "detail": "the live lane is GET-only — it streams "
                                  "the hub's state, it writes nothing"},
                       "the live lane is GET-only")
        allowed, why = authorize(policies, subject, LIVE_ACTION)
        if not allowed:
            return row(subject, LIVE_ACTION, "forbidden", 403,
                       {"error": "forbidden", "detail": why,
                        "subject": subject, "action": LIVE_ACTION}, why)
        return row(subject, LIVE_ACTION, "allow", 200, {}, why)

    # 2. the write paths — O4's alarm decisions and O7's device/user
    #    lanes terminate HERE, before any forwarding. Method first
    #    (every write path is POST-only), then authz, then body
    #    validation: a denied subject never probes the schema, and a
    #    stranger never reaches this branch (step 1 caught them —
    #    authn before method, kept).
    if path in WRITE_PATHS and method in WRITE_METHODS:
        action = WRITE_PATHS[path]
        if method != "POST":
            return row(subject, action, "method_not_allowed", 405,
                       {"error": "method not allowed",
                        "detail": WRITE_PATH_NOTES.get(
                            path, f"{path} is POST-only")},
                       "the write path is POST-only")
        allowed, why = authorize(policies, subject, action)
        if not allowed:
            return row(subject, action, "forbidden", 403,
                       {"error": "forbidden", "detail": why,
                        "subject": subject, "action": action}, why)
        if path == "/v1/alarms/decisions":
            # The O4 lane: the record IS the response — the caller sees
            # exactly the line destined for the audit lane (the handler
            # appends it, and only a decision actually on disk earns its
            # 201). origin is "ui" because every row in this lane is a
            # human decision — the twin never writes, so DESIGN §8's
            # auto-vs-human column has exactly one honest value today.
            fields, err = _validate_decision(body)
            if err is not None:
                return row(subject, action, "bad_request", 400,
                           {"error": "bad request", "detail": err,
                            "subject": subject, "action": action}, err)
            # m8 T3: the actor is the USERNAME when the decision came
            # through a session — the bound subject rides beside it
            # (the subject never disappears from the record). A static
            # credential still records its subject as the actor: the
            # honest answer, since there is no username behind a shared
            # token, and today's bytes, untouched.
            if username is not None:
                record = {"at": at, "actor": username,
                          "actor_subject": subject, **fields,
                          "origin": "ui"}
                by = f"{username!r} (subject {subject!r})"
            else:
                record = {"at": at, "actor": subject, **fields,
                          "origin": "ui"}
                by = repr(subject)
            return row(subject, action, "allow", 201, record,
                       f"allowed: {fields['action']!r} by {by} on "
                       f"{fields['target']['kind']} "
                       f"{fields['target']['id']!r}")
        # O7: the device/user lanes — same append discipline, plus
        # optimistic concurrency (Mike's ruling): the base_version the
        # client read must still be the sidecar's current version, or
        # the write is a 409 naming the current one. The fold is the
        # single source of truth — and the handler holds _WRITE_LOCK
        # across fold + check + append, so the truth cannot move
        # mid-write. Body SHAPE is
        # validated first (a 400 is about the request); the lane check
        # and the staleness check follow.
        if path == "/v1/devices/placements":
            fields, err = _validate_device_write(body)
            if err is None and fields["action"] == "place":
                # Mike's ruling (2026-12-29): every floor item is a
                # UUID. place CREATES the item — the edge mints its
                # identity; re-placing a removed device is a NEW item
                # by construction, so its version counter restarts at
                # 0 and the old item's masked history can never
                # collide with the fresh one.
                fields["placement_id"] = str(uuid.uuid4())
        elif path == "/v1/users":
            fields, password, err = _validate_user_write(body, policies)
        else:  # "/v1/names" — the display-names lane
            fields, err = _validate_name_write(body)
        if err is not None:
            return row(subject, action, "bad_request", 400,
                       {"error": "bad request", "detail": err,
                        "subject": subject, "action": action}, err)
        # m8 T3: the lockout rule (Mike-approved scope addition) — the
        # Engineer-protection verdict on a user write, against the
        # roster the HANDLER fetched (the brain stays file-free). Only
        # the session shape has a roster; the standalone edge carries
        # none and keeps today's bytes. A remove that would strand the
        # stack with no configure-rung person is refused by NAME — 403,
        # not 409: a UI that retries on 409 would hammer this forever
        # against a verdict no retry can change.
        if path == "/v1/users" and sessions is not None:
            if roster is None:
                detail = (f"the roster could not be read: "
                          f"{roster_error or 'the roster provider returned nothing'} "
                          f"— the edge refuses a user write whose roster "
                          f"consequences it cannot verify")
                return row(subject, action, "refused", 503,
                           {"error": "unavailable", "detail": detail,
                            "subject": subject, "action": action}, detail)
            # The credential seam (CLOSED — post-review hardening,
            # MISSION.md Open decisions #10): every user write under a
            # session layer needs a READABLE credential store. The
            # roster record lands in the audit lane; the login record
            # lands in the sidecar beside it — a write whose credential
            # cannot be stored would create a user who can never log in.
            # The stack always wires the store; an error is a corrupt or
            # unreadable one (named first — the specific failure beats
            # the generic misconfiguration), and None alone is a
            # misconfiguration. Same order as login: the roster's state
            # first, then the credential store's.
            if credentials_error is not None:
                detail = (f"{credentials_error} — the edge refuses a "
                          f"user write whose credential record it "
                          f"cannot read or store")
                return row(subject, action, "refused", 503,
                           {"error": "unavailable", "detail": detail,
                            "subject": subject, "action": action}, detail)
            if credentials is None:
                detail = ("no credential store is configured on this "
                          "edge — user writes store a login record "
                          "beside the roster, and the edge refuses to "
                          "create a user whose credential cannot be "
                          "stored")
                return row(subject, action, "refused", 503,
                           {"error": "unavailable", "detail": detail,
                            "subject": subject, "action": action}, detail)
            # 'add' is refused WITHOUT a password: the edge creates no
            # user it cannot give a login to. Shape was checked above;
            # PRESENCE is the session layer's demand — the static edge
            # (no sessions) keeps today's bytes and never consults a
            # credential at all.
            if fields["action"] == "add" and password is None:
                detail = ("an 'add' under a session layer needs "
                          "'password' — every user the edge creates "
                          "carries a login (stored hashed in the "
                          "credential sidecar); an add without one "
                          "would create a user who can never log in")
                return row(subject, action, "bad_request", 400,
                           {"error": "bad request", "detail": detail,
                            "subject": subject, "action": action}, detail)
            verdict, detail = sessions.lockout(roster, fields)
            if verdict == "refused":
                return row(subject, action, "forbidden", 403,
                           {"error": "forbidden", "detail": detail,
                            "subject": subject, "action": action}, detail)
            if verdict != "allow":
                # Unknown verdict shape — the registry is ours, but a
                # stranger's duck-typed stand-in gets named, not guessed.
                detail = (f"the lockout rule returned an unknown verdict "
                          f"{verdict!r} — the edge refuses the write "
                          f"rather than guess what it means")
                return row(subject, action, "refused", 503,
                           {"error": "unavailable", "detail": detail,
                            "subject": subject, "action": action}, detail)
        if versions is None:
            detail = ("the device/user/name write lanes verify base "
                      "versions against the audit sidecar — the lane is "
                      "absent or unreadable, and the edge refuses a "
                      "write it cannot verify")
            return row(subject, action, "refused", 503,
                       {"error": "unavailable", "detail": detail,
                        "subject": subject, "action": action}, detail)
        if "username" in fields:
            kind, ident = "user", fields["username"]
            current = versions["users"]
        elif "target" in fields:
            # The names lane: the counter is ONE over the whole doc — a
            # name write on any room or device advances it (a name is a
            # doc, not a per-item record). The target still names what
            # the write touched, for the log line's sake.
            kind, ident = "the names doc", None
            current = versions["names"]
        else:
            # The device lane's identity is the ITEM's UUID — the
            # counter lives per placement_id, never per device_id:
            # two items announcing the same device never collide.
            kind, ident = "item", fields["placement_id"]
            current = versions["devices"].get(ident, DEVICE_VERSION_DEFAULT)
        touched = f"{kind} {ident!r}" if ident is not None else kind
        if fields["base_version"] != current:
            detail = (f"stale base_version: the write names "
                      f"{fields['base_version']}, but {touched} is "
                      f"at version {current} — re-read the doc and "
                      "retry; the edge records no stale write")
            return row(subject, action, "conflict", 409,
                       {"error": "conflict", "detail": detail,
                        "subject": subject, "action": action}, detail)
        # m8 T3: same actor rule as the O4 lane — the username under a
        # session (subject beside it), the subject under a static
        # credential. NOTE the user lane's own 'subject' field is the
        # GRANT (who the added user binds to, the fold consumes it);
        # 'actor_subject' is the ACTOR's binding — the two are distinct
        # facts and the record carries both when they diverge.
        if username is not None:
            record = {"at": at, "actor": username,
                      "actor_subject": subject, **fields,
                      "version": fields["base_version"] + 1,
                      "origin": "ui"}
            by = f"{username!r} (subject {subject!r})"
        else:
            record = {"at": at, "actor": subject, **fields,
                      "version": fields["base_version"] + 1,
                      "origin": "ui"}
            by = repr(subject)
        return row(subject, action, "allow", 201, record,
                   f"allowed: {fields['action']!r} by {by} on "
                   f"{touched}")

    # 3. method discipline — every OTHER write is refused before forwarding.
    if method in WRITE_METHODS:
        return row(subject, None, "method_not_allowed", 405,
                   {"error": "method not allowed",
                    "detail": "the stack is read-only by design — the "
                              "gateway refuses writes before the twin"},
                   "write method refused at the edge")

    # 4+5. action, then RBAC. Unknown path -> no action -> default-deny.
    action = route_action(path)
    if lane == LANE_SIM:
        # O6: 1a guarantees path == SIM_FOLD_PATH here. The fold answers
        # from the m5 sim artifacts — derived state — so the action is
        # read:sim, STRICTER than the route's own read:events: a subject
        # granted the raw log (contractor's "no derived state" note)
        # must not widen its grant through the lane's back door.
        action = SIM_ACTION
    if action is None:
        return row(subject, None, "forbidden", 403,
                   {"error": "forbidden", "subject": subject,
                    "detail": f"no policy action for {path} — the gateway "
                              f"refuses what it cannot grant "
                              f"(default {policies['default']})"},
                   "path has no grantable action")
    allowed, why = authorize(policies, subject, action)
    if not allowed:
        return row(subject, action, "forbidden", 403,
                   {"error": "forbidden", "detail": why,
                    "subject": subject, "action": action},
                   why)

    # 6. allow — the handler forwards; this brain stays pure.
    return row(subject, action, "allow", 200, {}, why)


def _bearer(tokens: dict[str, str], header: str | None) -> str | None:
    """Bearer token -> subject, or None. Pure: no state, no sockets.

    The token comparison is constant-time (hmac.compare_digest): a dict
    lookup short-circuits on the first differing byte, which leaks how
    much of a guessed token was right — a prefix oracle for anyone
    patient enough to hammer the edge. Tokens are unique by construction
    (the parser refuses duplicates), so at most one can ever match.
    """
    if not header:
        return None
    parts = header.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    supplied = parts[1].encode("utf-8")
    for token, subject in tokens.items():
        if hmac.compare_digest(supplied, token.encode("utf-8")):
            return subject
    return None


def _extract_bearer(header: str | None) -> str | None:
    """The raw bearer string, or None. Pure PARSING — no comparison.

    m8 T3: the session registry takes the raw token and does its own
    constant-time resolution; this helper only lifts it out of the
    header shape. The static path keeps ``_bearer`` untouched — its
    compare-and-return loop is one constant-time discipline, not two.
    """
    if not header:
        return None
    parts = header.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1]


def _subject_token(tokens: dict[str, str], subject: str) -> str | None:
    """A static credential for subject — the first configured one.

    The token map's inversion, for the per-user subject swap (m8 T3,
    O3 flag #3): the standalone twin re-verifies every bearer itself,
    so a session principal's registry token must NOT ride toward it —
    the edge carries the subject's OWN static credential instead.
    parse_tokens() guarantees unique TOKENS, but several tokens can
    map to one subject; the inversion picks the first — deterministic
    in config order. None = the edge holds no credential for this
    subject, and the swap names that instead of forwarding a token the
    twin will refuse.
    """
    for token, sub in tokens.items():
        if sub == subject:
            return token
    return None


# ---------------------------------------------------------------------------
# stdlib http.server wiring — the only part that touches sockets
# ---------------------------------------------------------------------------
def forward(upstream: str, method: str, path: str,
            subject: str, auth_header: str | None = None
            ) -> tuple[int, bytes, str]:
    """GET one path from the twin, verbatim. (status, body, content-type).

    The twin's answer is streamed back untouched — the gateway forwards,
    it does not re-render. Upstream failure is 502 with the reason: an
    edge that hides its upstream's death invents a silent 404.

    The caller's bearer rides along (O4): the deployed twin (m6) trusts
    the edge's decision and ignores it; the STANDALONE twin (m4 — the
    dev stack's edge) authenticates on its own, and X-Subject alone would
    make every proxied read a 401 there. Same credentials, same decision,
    two deployment shapes.
    """
    url = upstream.rstrip("/") + path
    headers = {"X-Subject": subject or ""}
    if auth_header:
        headers["Authorization"] = auth_header
    request = urllib.request.Request(url, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=FORWARD_TIMEOUT_S) as resp:
            return (resp.status, resp.read(),
                    resp.headers.get("Content-Type", "application/json"))
    except urllib.error.HTTPError as exc:  # the twin said something itself
        return exc.code, exc.read(), "application/json"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return 502, json.dumps({
            "error": "bad gateway",
            "detail": f"twin unreachable at {url}: {exc}",
        }, indent=2, sort_keys=True).encode("utf-8"), "application/json"


class _GatewayHandler(BaseHTTPRequestHandler):
    policies: dict = {}            # set by serve()
    tokens: dict = {}              # set by serve()
    upstream: str = ""             # set by serve()
    audit_path: Path | None = None  # set by serve() (O4/O7: --audit-log)
    # m8 T1: the SQLite live store (duck-typed — anything with the
    # apply_* mirror surface). INJECTED, never imported: this module
    # stays standalone by discipline (the r1 AST gate scans the whole
    # tree, lazy imports included). None = no store configured; the
    # lane lands the record and nothing else.
    store: object | None = None
    # m8 T3: the session registry (duck-typed — anything with the
    # resolve/mint/revoke/lockout/roster surface). INJECTED, never
    # imported — same discipline as the store. None = no session
    # layer: the auth family answers 503 by name, and every decision
    # rides the static path's unchanged bytes.
    sessions: object | None = None
    # m8 credentials (post-review hardening): the credential sidecar's
    # path (run/credentials.json in the stack). INJECTED like the rest —
    # the hashes live HERE, never in the roster, the audit lane, or the
    # SQL mirror. None = unconfigured: login answers 503 by name, and
    # user writes are refused (the edge creates no user it cannot give
    # a login to).
    credentials_path: Path | None = None
    # m8 T2: the live hub (duck-typed — anything with the
    # subscribe/unsubscribe/status surface). INJECTED, never imported —
    # same discipline as the store and the sessions. None = the live
    # lane is not configured: /v1/live answers 503 by name, never a
    # silent empty stream.
    live: object | None = None
    # O5: the local model's address — deployment data, never hard-coded
    # (set by serve() from --llm-url / --llm-model). m9 Q1: the gateway
    # no longer calls the model itself — the injected ask tool owns the
    # model call and carries these as per-call data. They stay on the
    # handler because serve()'s call surface keeps them (m8's stack
    # passes them) and the CLI still accepts them.
    llm_url: str = LLM_URL_DEFAULT
    llm_model: str = LLM_MODEL_DEFAULT
    # m9 Q1: the grounded-ask tool (duck-typed — anything with an
    # answer(question, auth_header) -> (status, payload) surface).
    # INJECTED, never imported: the tool owns the WHOLE ask (grounding
    # reads, model call, citation validation). None = no tool: /v1/ask
    # answers 503 by name — the edge never guesses without its tool.
    ask_tool: object | None = None
    # O6: the m5 artifact root — deployment data (set by serve() from
    # --sim-root). None = the sim lane is not configured; every sim
    # request then answers 503 by name, never a silent physical fold.
    sim_root: Path | None = None

    def do_GET(self) -> None:  # noqa: N802 — stdlib naming
        self._handle("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._handle("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._handle("PUT")

    def do_PATCH(self) -> None:  # noqa: N802
        self._handle("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._handle("DELETE")

    def _handle(self, method: str) -> None:
        parsed = urlparse(self.path)
        # Write methods carry the body into decide() (O4: the narrow
        # write's payload; O5: the ask's question; O7: the device/user
        # lane records). GETs never read one. The read is capped; a
        # truncated body fails validation as invalid JSON — and we close
        # the connection rather than leave unread bytes to poison
        # keep-alive.
        body = self._read_body() if method in WRITE_METHODS else None
        # O7: the write lanes carry optimistic concurrency — fold +
        # staleness check + audit append are ONE atomic step under
        # _WRITE_LOCK (the 409 contract must hold under concurrency,
        # not just in sequence). The auth family's state endpoints join
        # the lock for the same reason in reverse: login's
        # roster-fetch -> mint must not straddle a concurrent user
        # write — a remove landing in between would mint a token for a
        # person the roster no longer knows. (The auth family does no
        # network I/O inside _decide_and_land, so the lock still never
        # rides across a socket.) Logout's revoke joins for symmetry.
        # Writes are rare and single-operator: the lock costs nothing
        # measurable. It is released before the response hits the wire.
        # Signup joins the lock (Mike's ruling 0): its roster-fetch ->
        # first-user landing is the check-and-create — one atomic step,
        # so two racers cannot both find an empty roster and both land.
        auth_state = parsed.path in (AUTH_LOGIN_PATH, AUTH_LOGOUT_PATH,
                                     AUTH_SIGNUP_PATH)
        if (parsed.path in WRITE_PATHS and method in WRITE_METHODS
                or auth_state):
            with _WRITE_LOCK:
                status, body, ctype, log_row, bearer = \
                    self._decide_and_land(method, parsed, body)
        else:
            status, body, ctype, log_row, bearer = \
                self._decide_and_land(method, parsed, body)

        # m8 T2: the live lane STREAMS — no Content-Length, no buffer,
        # one thread per connection (ThreadingHTTPServer), and the log
        # row lands ONCE the stream ends. decide() already decided;
        # everything past here is the hub's state and this client's
        # patience. The bearer rides along: the stream re-resolves it
        # on every wake and dies when the bearer dies (post-review
        # hardening — a logged-out or removed principal's stream cannot
        # outlive the session that opened it).
        if status == 200 and ctype == "text/event-stream":
            self._stream_live(log_row, bearer)
            return

        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

        # One JSON line per request — denials land here with the policy
        # row that caused them (the R1 gate's evidence, in the log).
        print(json.dumps(log_row, sort_keys=True), flush=True)

    def _decide_and_land(self, method: str, parsed: ParseResult,
                         body: bytes | None) -> tuple[int, bytes, str,
                                                      dict, str | None]:
        """decide() the request and land an allowed write. -> (status,
        body, ctype, log row, bearer); the caller sends the response.

        Everything between "request fully read" and "response ready":
        the sidecar fold, decide(), the O6 lane re-parse, the ask/sim
        branches, the forward, and the audit append for allowed writes.
        For write requests the caller holds _WRITE_LOCK across this
        call — fold, staleness check, and append are one atomic step,
        and the 409 contract holds under concurrency, not just in
        sequence. The SAME lock also covers a landed user write's
        session invalidation (a remove/rename tombstones the affected
        user's live tokens before the caller releases the lock — the
        roster never moves while old sessions still answer). The
        bearer is the credential the request arrived with (header or
        the live lane's ?token=), for the stream's re-resolve; None
        when the request carried none.
        """
        versions = None
        roster, roster_error = None, None
        credentials, credentials_error = None, None
        # Signup is not a WRITE_PATH, but it LANDS a roster record — the
        # users doc's version must come from the lane's fold, under the
        # same lock hold (the record's version arithmetic is the lane's,
        # and a roster emptied by removes still advances the counter).
        if (parsed.path in WRITE_PATHS and method in WRITE_METHODS
                or parsed.path == AUTH_SIGNUP_PATH):
            versions = _sidecar_versions(self.audit_path)
        # m8 T3: the roster the session layer decides against — the
        # login gate and the lockout rule both read it. Fetched HERE
        # (the brain stays file-free), fresh per request: user writes
        # move the roster, and a stale answer is a guard that guards
        # nothing. Only the paths that consult it pay for the read.
        # m8 credentials: the sidecar rides the SAME fetch — login
        # verifies against it, and a landed user write's record
        # follows into it (the 201 branch below holds the same doc).
        # Signup joins both: it decides against the roster's emptiness
        # and lands a record the sidecar must carry a hash for.
        if self.sessions is not None and (
                parsed.path == AUTH_LOGIN_PATH or parsed.path == "/v1/users"
                or parsed.path == AUTH_SIGNUP_PATH):
            roster, roster_error = self.sessions.roster()
            if self.credentials_path is not None:
                credentials, credentials_error = load_credentials_doc(
                    self.credentials_path)
        # m8 T2: the live lane is EventSource — the browser cannot set
        # headers on it, so its token rides ?token=. Synthesize the SAME
        # Authorization shape decide() already understands and let the
        # ONE auth authority decide: no second gate, no special case
        # past this line. (decide()'s log row carries path only — the
        # query never lands there — and log_message redacts the token
        # on the request line, so no credential rides any log.)
        auth_header = self.headers.get("Authorization")
        if auth_header is None and parsed.path == LIVE_PATH:
            query_tokens = parse_qs(parsed.query).get("token") or []
            if len(query_tokens) == 1 and query_tokens[0]:
                auth_header = f"Bearer {query_tokens[0]}"
        decision = decide(method, auth_header,
                          parsed.path, self.policies, self.tokens, body,
                          parsed.query, versions,
                          sessions=self.sessions, roster=roster,
                          roster_error=roster_error,
                          credentials=credentials,
                          credentials_error=credentials_error)
        status, payload, log_row = (decision["status"], decision["payload"],
                                    decision["log"])

        # O6: decide() validated the lane params (step 1a) — re-parsed
        # here so the fold branches read them without threading state
        # through the pure brain's payload. Only for ALLOWED decisions:
        # a refused request's query is already refused as-is, and
        # re-parsing it would only re-fail (a 400 must not become a 500).
        # Same pure function ran, so success is guaranteed; the except
        # is a tripwire, not a fallback.
        lane, scenario = LANE_PHYSICAL, None
        # The auth family folds no lane (m8 T3) — its endpoints never
        # reach the sim branch below; re-parsing their query would only
        # hand a stray ?lane=sim to a fold that must never see one.
        if status in (200, 201) and parsed.path not in AUTH_PATHS:
            try:
                lane, scenario = parse_lane_params(parsed.query)
            except SimLaneError as exc:  # impossible after decide() allowed
                status = 500
                payload = sim_error_payload(exc)
                log_row["status"] = 500
                log_row["decision"] = "refused"
                log_row["why"] = (f"validated lane params no longer parse: "
                                  f"{exc}")

        # m8 T3: the auth family terminates HERE — decide() decided,
        # the handler acts. Login mints (the registry is state); logout
        # revokes; me's payload is already whole; a refused family
        # request (401/403/405/503) serializes its payload. The family
        # OWNS its endpoints: the ask/sim/forward chain below can never
        # pick one up, so no identity answer is ever overwritten by the
        # twin's 404.
        if parsed.path in AUTH_PATHS:
            if status == 200 and parsed.path == AUTH_LOGIN_PATH:
                token = self.sessions.mint(payload["username"],
                                           payload["subject"],
                                           payload["level"])
                payload = {**payload, "token": token}
            elif status == 201 and parsed.path == AUTH_SIGNUP_PATH:
                # The first user's record lands HERE — and the landing
                # IS the atomic check-and-create (Mike's ruling 0): the
                # caller holds _WRITE_LOCK across roster-fetch ->
                # decide -> this append, decide() decided against the
                # roster fetched UNDER that hold, and the store mirror
                # inside _record_decision writes the SAME store the
                # roster reads — a racer's fetch cannot miss this
                # record, so exactly one signup lands. The credential
                # sidecar takes the hash behind the record (the user
                # write's own discipline — plaintext never rides the
                # lane). A follow failure is NAMED, never silent: the
                # roster now carries the name and the signup door is
                # closed for good, so the 500 points at the one repair
                # that remains (the static write:users lane still
                # answers).
                status, payload = self._record_decision(payload)
                log_row["status"] = status
                if status != 201:
                    log_row["decision"] = "refused"
                    log_row["why"] = payload["detail"]
                else:
                    fail = self._follow_signup_credential(body, payload,
                                                          credentials)
                    if fail is not None:
                        status = 500
                        payload = {
                            "error": "internal",
                            "detail": (f"the first user's record landed "
                                       f"in the audit lane, but {fail} — "
                                       f"the roster carries the name and "
                                       f"the signup door is closed; log "
                                       f"in is impossible until the "
                                       f"credential sidecar is repaired "
                                       f"(the static write:users lane "
                                       f"still answers)")}
                        log_row["status"] = 500
                        log_row["why"] = payload["detail"]
            elif status == 200 and parsed.path == AUTH_LOGOUT_PATH:
                # Revoke the bearer that logged out. decide() verified
                # it was ACTIVE (a revoked token died at authn, named);
                # a concurrent revoke landing in between still leaves
                # the token dead — the caller's intent held either way.
                self.sessions.revoke(
                    _extract_bearer(self.headers.get("Authorization")))
                payload = {"username": payload["username"],
                           "status": "revoked"}
            elif status == 200:
                # me: the binding IS the answer — no handler I/O.
                pass
            # Every family answer — minted, revoked, or refused — is
            # this edge's own JSON. Never the twin's.
            body = json.dumps(payload, indent=2,
                              sort_keys=True).encode("utf-8")
            ctype = "application/json"
        elif status == 200 and parsed.path == ASK_PATH:
            # O5 (m9 Q1): the edge's OWN decision, the tool's WHOLE
            # answer — decide() already said allow; everything past
            # this point is the injected ask tool's I/O (grounding,
            # model call, citation validation), and a failure there is
            # a 502, never a guess. The grounding reads carry the
            # TWIN's credential (m8 T3 bearer swap) — a session token
            # never rides toward it; the tool passes it through.
            twin_auth, swap = self._twin_auth_header(
                log_row.get("username"), log_row["subject"])
            if swap is not None:
                status, payload = 503, swap
                log_row["status"] = status
                log_row["decision"] = "refused"
                log_row["why"] = payload["detail"]
            else:
                status, payload = self._answer_ask(payload["question"],
                                                   twin_auth)
                log_row["status"] = status
                if status != 200:
                    log_row["decision"] = "refused"
                    log_row["why"] = payload["detail"]
            body = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
            ctype = "application/json"
        elif status == 200 and parsed.path == SIM_PATH:
            # O6: the sim index — the edge's own artifact surface (scan
            # + file reads, zero math). A failure names itself; the log
            # carries the downgrade like the ask's 502 does.
            status, payload = self._serve_sim_index()
            log_row["status"] = status
            if status != 200:
                log_row["decision"] = "refused"
                log_row["why"] = payload["detail"]
            body = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
            ctype = "application/json"
        elif status == 200 and parsed.path == LIVE_PATH:
            # m8 T2: the live lane — the edge's OWN read surface. The
            # hub is INJECTED (same discipline as the store/sessions):
            # unconfigured answers 503 BY NAME, never a silent empty
            # stream. Configured: decide() already authorized (GET-only,
            # read:devices) — the handler STREAMS from here. The empty
            # body + SSE ctype is _handle's cue to take over; no
            # Content-Length, no buffer, no twin in sight.
            if self.live is None:
                status, payload = 503, {
                    "error": "service unavailable",
                    "detail": "the live lane is not configured on this "
                              "edge — no hub is injected (the stack wires "
                              "the MQTT bridge's hub here; without it "
                              "there is nothing to stream)"}
                log_row["status"] = status
                log_row["decision"] = "refused"
                log_row["why"] = payload["detail"]
                body = json.dumps(payload, indent=2,
                                  sort_keys=True).encode("utf-8")
                ctype = "application/json"
            else:
                body, ctype = b"", "text/event-stream"
        elif status == 200 and lane == LANE_SIM:
            # O6: lane=sim on /v1/events — the fold happens HERE, from
            # the m5 artifacts. decide() already enforced the path and
            # authorized read:sim; everything past this point is file
            # I/O, and a failure names itself (404/502/503), never a
            # silent physical answer.
            status, payload = self._serve_sim_events(scenario,
                                                     parsed.query)
            log_row["status"] = status
            if status != 200:
                log_row["decision"] = "refused"
                log_row["why"] = payload["detail"]
            body = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
            ctype = "application/json"
        # Allowed: forward and stream the twin's answer verbatim.
        elif status == 200:
            qs = parsed.query
            url_path = parsed.path + (f"?{qs}" if qs else "")
            # m8 T3: the credential the TWIN sees is the subject's OWN
            # static token under a session — the standalone twin
            # re-verifies every bearer itself and knows no registry
            # tokens. A swap failure is a named 503, never a forward
            # the twin will refuse.
            twin_auth, swap = self._twin_auth_header(
                log_row.get("username"), log_row["subject"])
            if swap is not None:
                status, payload = 503, swap
                log_row["status"] = status
                log_row["decision"] = "refused"
                log_row["why"] = payload["detail"]
                body = json.dumps(payload, indent=2,
                                  sort_keys=True).encode("utf-8")
                ctype = "application/json"
            else:
                status, body, ctype = forward(
                    self.upstream, method, url_path, log_row["subject"],
                    twin_auth)
                payload = None
        else:
            if status == 201:
                # A write path (O4 alarm decisions, O7 device/user
                # records): append the record to the audit lane, and
                # keep the access log honest if it cannot. decide()
                # already verified shape, authz, and (O7) the base
                # version — only the landing is left, and a record that
                # did not land is not a record.
                status, payload = self._record_decision(payload)
                log_row["status"] = status
                if status != 201:
                    log_row["decision"] = "refused"
                    log_row["why"] = payload["detail"]
                elif parsed.path == "/v1/users" and self.sessions is not None:
                    # The roster moved — the affected person's live
                    # sessions die with it (the closed seam in
                    # session.py). remove tombstones the departed
                    # user's tokens; rename tombstones the OLD name
                    # (the record carries the then-current name in
                    # "username"; the new name starts from a fresh
                    # login). This runs under the caller's
                    # _WRITE_LOCK, so there is no window in which the
                    # roster has moved and old sessions still answer.
                    if payload.get("action") in ("remove", "rename"):
                        self.sessions.revoke_for_user(payload["username"])
                    # m8 credentials: the sidecar FOLLOWS the roster —
                    # same _WRITE_LOCK, same atomic step (add stores a
                    # hashed record, rename moves it, remove drops it).
                    # decide() refused every user write whose store was
                    # unreadable or unconfigured, so the doc loaded at
                    # the top of this request is always the live one.
                    # A write failure is NAMED, not silent: the lane
                    # record landed (the truth, and un-landing is not
                    # an option), but the login record did not — the
                    # user exists on the roster and cannot log in until
                    # the sidecar is repaired.
                    fail = self._follow_credential(body, payload,
                                                   credentials)
                    if fail is not None:
                        status = 500
                        payload = {
                            "error": "internal",
                            "detail": (f"the user write landed in the "
                                       f"audit lane, but {fail} — the "
                                       f"user exists on the roster and "
                                       f"cannot log in until the "
                                       f"credential sidecar is "
                                       f"repaired")}
                        log_row["status"] = 500
                        log_row["why"] = payload["detail"]
            body = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
            ctype = "application/json"
        bearer = _extract_bearer(auth_header) if auth_header else None
        return status, body, ctype, log_row, bearer

    def _read_body(self) -> bytes | None:
        """The request body, capped at MAX_BODY_BYTES. None = no body.

        A declared length beyond the cap is read only up to the cap —
        the remainder stays unread, so the connection closes instead of
        desyncing keep-alive. The client sees a 400 from decide()'s
        validation (truncated JSON), never a hang or an OOM.
        """
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return None
        body = self.rfile.read(min(length, MAX_BODY_BYTES))
        if length > MAX_BODY_BYTES:
            self.close_connection = True
        return body

    def _follow_credential(self, body: bytes | None, record: dict,
                           doc: dict) -> str | None:
        """The credential sidecar follows a landed user record.

        add STORES a hashed record — the plaintext rides the request
        body and NOTHING else: re-extracted from the body HERE (the
        same validator decide() ran), hashed before it touches disk,
        never in the decision, the audit lane, the SQL mirror, or any
        response. rename MOVES the old name's record to the new name
        (a record that was never there stays absent — the user gets a
        named "no password is set" at login, not a crash). remove
        DROPS it. The caller holds _WRITE_LOCK and the doc is the one
        this request loaded — the read-modify-write has no competitor.

        Returns None on success, a NAMED failure otherwise (the caller
        answers 500: the lane record landed, the derived record did
        not — the user exists but cannot log in until it is repaired).
        """
        action = record.get("action")
        username = record["username"]
        creds = doc["credentials"]
        if action == "add":
            _, password, err = _validate_user_write(body, self.policies)
            if err is not None:  # impossible: decide() ran this body
                return f"the user write's password no longer parses: {err}"
            creds[username] = hash_password(password)
        elif action == "rename":
            new = record["new_username"]
            if username in creds:
                creds[new] = creds.pop(username)
        elif action == "remove":
            creds.pop(username, None)
        try:
            save_credentials_doc(self.credentials_path, doc)
        except OSError as exc:
            return f"the credential sidecar could not be written: {exc}"
        return None

    def _follow_signup_credential(self, body: bytes | None, record: dict,
                                  doc: dict) -> str | None:
        """The credential sidecar takes the FIRST user's hash.

        Signup's own follow — the same discipline as a user write's,
        with the shape signup's body carries: the plaintext rides the
        request body and NOTHING else, re-extracted from the body HERE
        (the same validator decide() ran), hashed before it touches
        disk, never in the decision, the audit lane, the SQL mirror, or
        any response. The caller holds _WRITE_LOCK and the doc is the
        one this request loaded — the read-modify-write has no
        competitor.

        Returns None on success, a NAMED failure otherwise (the caller
        answers 500: the lane record landed, the derived record did
        not — the first user exists and cannot log in until it is
        repaired).
        """
        username = record["username"]
        _, password, err = _validate_login(body, what="signup")
        if err is not None:  # impossible: decide() ran this body
            return f"the signup body no longer parses: {err}"
        creds = doc["credentials"]
        creds[username] = hash_password(password)
        try:
            save_credentials_doc(self.credentials_path, doc)
        except OSError as exc:
            return f"the credential sidecar could not be written: {exc}"
        return None

    def _record_decision(self, record: dict) -> tuple[int, dict]:
        """Append the decision to the audit lane; (status, payload) after.

        201 is promised ONLY once the record is on disk. No audit lane
        configured -> 503 (the edge refuses to record what it cannot
        write); an append that fails -> 500 naming the reason. A decision
        that did not land is not a decision — the response says so.

        A configured live store (m8 T1) mirrors the landed record — the
        lane is the truth, the store is the projection, and the mirror
        folds exactly what the lane took (see ``_mirror_to_store``).
        """
        if self.audit_path is None:
            return 503, {"error": "unavailable",
                         "detail": "no audit lane configured — start the "
                                   "gateway with --audit-log; the edge "
                                   "refuses to record what it cannot write"}
        # The physical line this record will occupy — the SAME numbering
        # _fold_writes stamps on device and name records (1-based
        # position in the lane). Counted BEFORE the append: the append
        # is what creates the line. A lane that cannot be counted still
        # lands the record; the journal then states an unknown line
        # rather than guessing one.
        try:
            line = self.audit_path.read_text(encoding="utf-8").count("\n") + 1
        except FileNotFoundError:
            line = 1  # the append creates line 1
        except OSError:
            line = None
        try:
            with self.audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, sort_keys=True) + "\n")
        except OSError as exc:
            return 500, {"error": "refused",
                         "detail": f"the decision could not be recorded: "
                                   f"{exc} — the audit lane is append-only; "
                                   f"a decision that did not land is not a "
                                   f"decision"}
        self._mirror_to_store(record, line)
        return 201, record

    def _mirror_to_store(self, record: dict, line: int | None) -> None:
        """Fold ONE landed write record into the live store (m8 T1).

        The classification is ``_fold_writes``' shape chain, VERBATIM —
        a record belongs to a lane by its shape, never by its action
        alone ('remove' lives in two lanes; the chain's order decides).
        Alarm decisions (ack/resolve) carry no lane's shape: the lane
        takes them, the store holds nothing for them.

        A mirror failure never fails the decision: the record is on the
        lane (the truth) and the projection is rebuildable (m8-migrate).
        The failure is named on stderr — a projection that silently
        stopped mirroring is a lie waiting to happen.
        """
        store = self.store
        if store is None:
            return
        action = record.get("action")
        version = record.get("version")
        known_version = (isinstance(version, int)
                         and not isinstance(version, bool) and version >= 1)
        try:
            if action in DEVICE_WRITE_ACTIONS \
                    and isinstance(record.get("device_id"), str) \
                    and record["device_id"].strip() and known_version \
                    and isinstance(record.get("placement_id"), str) \
                    and record["placement_id"].strip():
                store.apply_device_write(record, line)
            elif action in USER_WRITE_ACTIONS \
                    and isinstance(record.get("username"), str) \
                    and record["username"].strip() and known_version:
                store.apply_user_write(record, line)
            elif action in NAME_WRITE_ACTIONS \
                    and isinstance(record.get("target"), dict) \
                    and record["target"].get("kind") in NAME_TARGET_KINDS \
                    and isinstance(record["target"].get("id"), str) \
                    and record["target"]["id"].strip() and known_version:
                store.apply_name_write(record, line)
            # else: no lane's shape — nothing for the store to hold.
        except Exception as exc:  # the projection's failure is a warning
            print(f"warning: gateway: live store mirror refused the "
                  f"{action!r} record at lane line {line}: {exc} — the "
                  "record is on the audit lane (the truth); rebuild the "
                  "store (m8-migrate) to catch the projection up",
                  file=sys.stderr)

    def _twin_auth_header(self, username: str | None,
                          subject: str | None) -> tuple[str | None, dict | None]:
        """The credential the TWIN sees, and a named error if the swap fails.

        Static principals (m8 T3: ``username is None``): the caller's
        own bearer rides along — O4's credential story, unchanged since
        m4. Session principals: the registry token NEVER rides toward
        the twin. The standalone twin (m4) re-verifies every bearer
        itself and knows only the configured static tokens — a session
        token there is a 401 from the TWIN, not from this edge. So the
        edge swaps it for the subject's OWN static credential (the
        token map inverted — first match in config order).

        ``(None, payload)`` = this edge holds no credential for the
        subject: a NAMED 503, never a forward the twin will refuse.
        """
        if username is None:
            return self.headers.get("Authorization"), None
        token = _subject_token(self.tokens, subject or "")
        if token is None:
            detail = (f"the session for {username!r} (subject "
                      f"{subject!r}) has no static credential on this "
                      "edge to swap in — the standalone twin "
                      "re-verifies bearers itself; configure one with "
                      "--tokens 'subject:token,...' and restart")
            return None, {"error": "unavailable", "detail": detail}
        return f"Bearer {token}", None

    def _answer_ask(self, question: str,
                    auth_header: str | None) -> tuple[int, dict]:
        """Hand the ask to the injected tool. (status, payload).

        m9 Q1: the tool owns the WHOLE grounded ask — grounding from
        the twin, the model call, citation validation all live THERE.
        The gateway owns only the decision (decide(): authn, authz,
        body shape), the twin bearer swap above, and this hand-off.
        The grounding reads (and the 502-never-guess contract they
        carry) moved with the tool; the handler's payload handling is
        unchanged because the tool answers in the SAME shape this
        method always returned.

        No tool injected (the standalone m6 CLI carries none) -> 503
        by name: the edge never guesses, and never answers what it
        cannot ground.
        """
        if self.ask_tool is None:
            return 503, {"error": "unavailable",
                         "detail": "the grounded ask is not wired — no "
                                   "ask tool injected (the standalone "
                                   "gateway carries none); run the m9 "
                                   "stack, or inject one via "
                                   "gateway.serve(ask_tool=...)"}
        return self.ask_tool.answer(question, auth_header)

    def _serve_sim_events(self, scenario: str | None,
                          query: str) -> tuple[int, dict]:
        """lane=sim on /v1/events — the m5 fold. (status, payload).

        decide() already enforced the path and authorized read:sim;
        this method owns the artifact I/O and nothing else:
          - no --sim-root configured  -> 503 (named, never a silent
            physical answer)
          - scenario given            -> its whatif-<slug> log
            (unknown slug -> 404 naming the servable slugs)
          - no scenario               -> the baseline sim log
        Any fold failure is a SimLaneError carrying its own status
        (400 bad params, 502 corrupt artifact) — passed through, never
        swallowed into a 200.
        """
        if self.sim_root is None:
            return 503, {"error": "unavailable",
                         "detail": "the sim lane is not configured — start "
                                   "the gateway with --sim-root pointing at "
                                   "the m5 artifact root; the edge will not "
                                   "answer from the physical lane in a SIM "
                                   "badge"}
        args = {k: v[-1] for k, v in parse_qs(query).items()}
        try:
            if scenario is not None:
                base = self.sim_root / "sim-run" / f"whatif-{scenario}"
                servable, _ = scan_sim_scenarios(self.sim_root)
                if scenario not in servable:
                    raise SimLaneError(
                        f"no servable scenario named {scenario!r} — the "
                        f"sim root serves: {sorted(servable) or '(none)'}",
                        404)
                log_path = base / "events.jsonl"
            else:
                log_path = self.sim_root / "sim-run" / "events.jsonl"
            payload = fold_sim_events(log_path, args)
        except SimLaneError as exc:
            return exc.status, sim_error_payload(exc)
        return 200, payload

    def _serve_sim_index(self) -> tuple[int, dict]:
        """GET /v1/sim — scenario menu + both deviation folds.

        Pure artifact reads (build_sim_index); failures are SimLaneError
        statuses (503 unconfigured, 502 corrupt artifact), named.
        """
        if self.sim_root is None:
            return 503, {"error": "unavailable",
                         "detail": "the sim lane is not configured — start "
                                   "the gateway with --sim-root pointing at "
                                   "the m5 artifact root"}
        try:
            return 200, build_sim_index(self.sim_root)
        except SimLaneError as exc:
            return exc.status, sim_error_payload(exc)

    def _stream_live(self, log_row: dict, bearer: str | None) -> None:
        """The SSE lane (m8 T2): subscribe ATOMICALLY (snapshot + queue
        — a delta can never land between the two), stream until the
        client goes away, the BEARER dies, or the hub drops this
        consumer by name, then log the row ONCE.

        The hub is duck-typed (this module never imports it): anything
        with subscribe()/unsubscribe() will do. A slow consumer is
        dropped BY NAME at the hub (its EventSource reconnects and gets
        a fresh snapshot) — the stream simply ends here, no error, no
        silent throttle. The keep-alive comment is invisible to
        EventSource and keeps quiet lanes warm through idle-reaping
        proxies.

        Post-review hardening: the stream re-resolves its bearer on
        every wake (an event or a keep-alive) and closes when the
        bearer answers "revoked" or "expired" — a stream never
        outlives the session that opened it. "unknown" KEEPS the
        stream: a static token is not the registry's to judge, and a
        tombstone older than a full lifespan answers "unknown" too
        (the registry's own honesty window). With no session layer
        injected there is nothing to re-resolve — static lanes run
        exactly as before. The keep-alive cadence (LIVE_KEEPALIVE_S)
        bounds how stale a quiet lane's death check can be; a busy
        lane checks on every event.

        "Closes" means the SOCKET closes: the response is served with
        Connection: close and the handler flags the connection for
        shutdown, so an ended stream is an EOF the EventSource sees —
        and reconnects on (a fresh snapshot, or a named 401 once the
        bearer is dead). A handler that merely returned while the
        socket stayed open would leave the browser staring at a
        silent stall — the one outcome the death check exists to
        prevent. The same EOF is what makes the slow-consumer drop
        above a reconnect, as documented.
        """
        sub, snapshot = self.live.subscribe()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            self._sse_write("snapshot", snapshot)
            while not sub.closed:
                event = sub.get(timeout=LIVE_KEEPALIVE_S)
                if bearer is not None and self.sessions is not None:
                    state, _, _ = self.sessions.resolve(bearer)
                    if state in ("revoked", "expired"):
                        break  # the bearer died — the stream dies with it
                if event is None:
                    self.wfile.write(b": keep-alive\n\n")
                else:
                    self._sse_write(event["type"], event)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client went away — the subscription dies with it
        except Exception as exc:  # named on stderr — never silent
            print(f"m8-gateway: live stream ended unexpectedly: {exc}",
                  file=sys.stderr, flush=True)
        finally:
            self.close_connection = True  # EOF for the client, not a stall
            self.live.unsubscribe(sub)
            # One JSON line per request — denials land here with the
            # policy row that caused them; the live lane's row lands
            # when its stream ends (the decision was made before it).
            print(json.dumps(log_row, sort_keys=True), flush=True)

    def _sse_write(self, event: str, data: dict) -> None:
        """One SSE frame: the event NAME (the client's addEventListener
        key) and the JSON payload. The hub's events are JSON-clean by
        construction (the store validates every scalar); default=str is
        a tripwire, not a serializer."""
        payload = json.dumps(data, sort_keys=True, default=str).encode("utf-8")
        self.wfile.write(b"event: " + event.encode("utf-8")
                         + b"\ndata: " + payload + b"\n\n")

    def log_message(self, fmt, *args) -> None:  # quiet but honest
        line = fmt % args
        # m8 T2: the live lane's query-token never rides the access log
        # (EventSource cannot set headers, so its credential is a query
        # param — the ONE place a credential is allowed there). Redact
        # at the single choke point every log line passes through.
        line = re.sub(r"token=[^&\s\"]+", "token=REDACTED", line)
        print(f"m6-gateway: {self.address_string()} {line}",
              file=sys.stderr)


def serve(policies: dict, tokens: dict[str, str], upstream: str,
          host: str = "127.0.0.1", port: int = 8799,
          audit_path: str | Path | None = None,
          llm_url: str = LLM_URL_DEFAULT,
          llm_model: str = LLM_MODEL_DEFAULT,
          sim_root: str | Path | None = None,
          store: object | None = None,
          sessions: object | None = None,
          credentials_path: str | Path | None = None,
          live: object | None = None,
          ask_tool: object | None = None) -> ThreadingHTTPServer:
    _GatewayHandler.policies = policies
    _GatewayHandler.tokens = tokens
    _GatewayHandler.upstream = upstream
    _GatewayHandler.audit_path = Path(audit_path) if audit_path else None
    # m9 Q1: llm_url/llm_model still ride this surface (m8's stack
    # passes them; the CLI still accepts them), but the gateway no
    # longer calls the model itself — the injected ask tool owns the
    # model call and carries these as per-call data.
    _GatewayHandler.llm_url = llm_url
    _GatewayHandler.llm_model = llm_model
    _GatewayHandler.sim_root = Path(sim_root) if sim_root else None
    # m8 T1: the live store, INJECTED (this module never imports it —
    # standalone by discipline). None = the lane lands records and the
    # projection is somebody else's problem (rebuild via m8-migrate).
    _GatewayHandler.store = store
    # m8 T3: the session registry, INJECTED — same discipline as the
    # store (the r1 AST gate keeps this module import-free). None =
    # the static edge: the auth family answers 503 by name, and every
    # decision rides the static path's unchanged bytes.
    _GatewayHandler.sessions = sessions
    # m8 credentials (post-review hardening): the credential sidecar's
    # path, INJECTED — same discipline. None = unconfigured: login
    # answers 503 by name and user writes are refused (the edge never
    # creates a user it cannot give a login to). The stack derives it
    # from --db (the sidecar lives beside the store it mirrors).
    _GatewayHandler.credentials_path = (Path(credentials_path)
                                        if credentials_path else None)
    # m8 T2: the live hub, INJECTED — same discipline again. None =
    # the live lane answers 503 by name (nothing to stream).
    _GatewayHandler.live = live
    # m9 Q1: the grounded-ask tool, INJECTED — same discipline again.
    # The tool owns the WHOLE ask (grounding reads, model call,
    # citation validation). None = the ask lane answers 503 by name:
    # the edge never guesses without its tool.
    _GatewayHandler.ask_tool = ask_tool
    server = ThreadingHTTPServer((host, port), _GatewayHandler)
    return server


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m6-gateway",
        description="The stack's auth edge: bearer authn + policy-as-data "
                    "RBAC terminate here; the twin behind it is a pure "
                    "reader.")
    parser.add_argument("--upstream", required=True,
                        help="twin base URL (e.g. http://twin:8799)")
    parser.add_argument("--policy", required=True,
                        help="policies.json (the twin's, unchanged)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8799)
    parser.add_argument("--tokens", default=None,
                        help="'subject:token,subject:token' "
                             "(default: $GATEWAY_TOKENS)")
    parser.add_argument("--audit-log", default=None,
                        help="audit lane sidecar for the ONE write (O4): "
                             "alarm ack/resolve decisions append here, and "
                             "the twin reads them back via /v1/audit. "
                             "Without it the write answers 503 — the edge "
                             "refuses to record what it cannot write")
    parser.add_argument("--llm-url", default=LLM_URL_DEFAULT,
                        help="the local model's OpenAI-shaped base URL "
                             "(O5). m9 Q1: the ask tool owns the model "
                             "call — the standalone gateway answers "
                             "/v1/ask 503 by name; this flag is kept "
                             "for serve()'s call surface")
    parser.add_argument("--llm-model", default=LLM_MODEL_DEFAULT,
                        help="the model name to ask (O5; default "
                             f"{LLM_MODEL_DEFAULT})")
    parser.add_argument("--sim-root", default=None,
                        help="m5 artifact root for the sim lane (O6): the "
                             "gateway serves sim-run/events.jsonl (and "
                             "whatif-*/ scenarios + deviation reports) "
                             "read-only. Without it every sim-lane request "
                             "answers 503 by name — the edge never answers "
                             "from the physical lane under a SIM badge")
    args = parser.parse_args(argv)

    try:
        policies = load_policies(args.policy)
        tokens = parse_tokens(args.tokens
                              or os.environ.get("GATEWAY_TOKENS", ""))
    except GatewayError as exc:
        print(f"refused to serve: {exc}", file=sys.stderr)
        return 1

    server = serve(policies, tokens, args.upstream,
                   host=args.host, port=args.port,
                   audit_path=args.audit_log,
                   llm_url=args.llm_url, llm_model=args.llm_model,
                   sim_root=args.sim_root)
    print(f"m6-gateway: authn+RBAC on http://{args.host}:{args.port} -> "
          f"{args.upstream} — {len(tokens)} token(s), "
          f"{len(policies['subjects'])} subject(s), fail-closed",
          file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "GatewayError", "parse_tokens", "load_policies", "authorize",
    "route_action", "decide", "forward", "serve", "ACTION_MAP",
    "WRITE_PATHS", "DECISION_ACTIONS", "DECISION_TARGET_KINDS",
    "DECISION_MATRIX", "WRITE_METHODS", "main",
    # O5 — the grounded ask (pure brains; the handler owns the I/O):
    "AskError", "ASK_PATH", "ASK_ACTION", "ASK_MAX_QUESTION",
    "build_grounding", "build_ask_prompt", "extract_citations",
    "validate_citations", "llm_answer", "ASK_SYSTEM_PROMPT",
    # O6 — the sim lane (pure brains; the handler owns the artifact I/O):
    "SimLaneError", "sim_error_payload", "parse_lane_params",
    "scan_sim_scenarios", "read_sim_log", "fold_sim_events",
    "build_sim_index", "LANE_PARAM", "SCENARIO_PARAM", "LANES",
    "LANE_PHYSICAL", "LANE_SIM", "SIM_PATH", "SIM_ACTION",
    "SIM_FOLD_PATH", "SIM_SCENARIO_RE",
    # m8 T2 — the live lane (decide() decides; the handler streams):
    "LIVE_PATH", "LIVE_ACTION", "LIVE_KEEPALIVE_S",
]