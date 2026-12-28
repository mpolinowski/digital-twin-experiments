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
2. method + the ONE write (O4 scope change, Mike-approved): POST
   ``/v1/alarms/decisions`` is the narrow alarm ack/resolve — authz,
   then body validation, then append to the audit lane
   (``--audit-log``); the 201 is promised only once the record is on
   disk. It terminates HERE — the twin never sees it. Every other write
   method is 405 at the edge (the twin is read-only by construction too
   — the edge refuses first, loudly).
   O5 (Mike-approved LLM scope) extends the SAME lane's vocabulary:
   ``approve`` on a ``recommendation`` target (the ADVISORY-approval
   rule — approval lands in the audit lane, nothing executes).
2b. the edge-owned grounded ask (O5): POST ``/v1/ask`` — authn, method,
   authz (``read:ask``), body validation all happen in decide() like
   every other route; the handler then does the I/O decide() must not:
   grounding from the twin (events + findings + kpis), one call to the
   local model (``--llm-url``), citation validation against the real
   log. An answer that could not be grounded is a 502, never a guess.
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
import hmac
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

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
}
ENTITY_PREFIX = "/v1/entities/"

# The ONE write path (O4 scope change, Mike-approved): alarm ack/resolve.
# Deliberately NOT in ACTION_MAP — those are READ actions the twin serves;
# this is the edge's own surface, it never forwards to the twin (which
# stays read-only by construction). Separate by design, so the
# ROUTES<->ACTION_MAP drift test can never conflate the two.
WRITE_PATHS: dict[str, str] = {
    "/v1/alarms/decisions": "write:alarms",
}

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
LLM_URL_DEFAULT = "http://127.0.0.1:18600"
LLM_MODEL_DEFAULT = "qwen4-35b-a3b-balanced"
LLM_TIMEOUT_S = 90
LLM_MAX_TOKENS = 1024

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


def decide(method: str, auth_header: str | None, path: str,
           policies: dict, tokens: dict[str, str],
           body: str | bytes | None = None) -> dict:
    """One request, one decision. Pure: (status, payload, log row).

    The whole edge in one function — tests drive this directly, no
    sockets, and the access log is assembled from the same fields the
    client sees, so a denial is never quieter than its 403. ``body`` is
    read by the narrow write path (O4) and the grounded ask (O5);
    everything else ignores it.
    """
    at = datetime.now(timezone.utc).isoformat()

    def row(subject: str | None, action: str | None, verdict: str,
            status: int, payload: dict, why: str | None = None) -> dict:
        return {"status": status, "payload": payload, "log": {
            "at": at, "method": method, "path": path, "subject": subject,
            "action": action, "decision": verdict, "status": status,
            "why": why,
        }}

    # 1. authn — bearer token -> subject. Stateless; no routing involved.
    #    Authn before method discipline: an unauthenticated POST is 401,
    #    never a method hint to a stranger (m4's edge order, kept).
    subject = _bearer(tokens, auth_header)
    if subject is None:
        return row(None, None, "unauthorized", 401,
                   {"error": "unauthorized",
                    "detail": "Authorization: Bearer <token> is required — "
                              "every route, including health"},
                   "missing or unknown bearer token")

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

    # 2. the ONE write path (O4) — alarm decisions terminate HERE, before
    #    any forwarding. Method first (the endpoint is POST-only), then
    #    authz, then body validation: a denied subject never probes the
    #    schema, and a stranger never reaches this branch (step 1 caught
    #    them — authn before method, kept).
    if path in WRITE_PATHS and method in WRITE_METHODS:
        action = WRITE_PATHS[path]
        if method != "POST":
            return row(subject, action, "method_not_allowed", 405,
                       {"error": "method not allowed",
                        "detail": "the alarm decision endpoint is "
                                  "POST-only"},
                       "the narrow write path is POST-only")
        allowed, why = authorize(policies, subject, action)
        if not allowed:
            return row(subject, action, "forbidden", 403,
                       {"error": "forbidden", "detail": why,
                        "subject": subject, "action": action}, why)
        fields, err = _validate_decision(body)
        if err is not None:
            return row(subject, action, "bad_request", 400,
                       {"error": "bad request", "detail": err,
                        "subject": subject, "action": action}, err)
        # The record IS the response: the caller sees exactly the line
        # destined for the audit lane (the handler appends it, and only a
        # decision actually on disk earns its 201). origin is "ui"
        # because every row in this lane is a human decision — the twin
        # never writes, so DESIGN §8's auto-vs-human column has exactly
        # one honest value today.
        record = {"at": at, "actor": subject, **fields, "origin": "ui"}
        return row(subject, action, "allow", 201, record,
                   f"allowed: {fields['action']!r} by {subject!r} on "
                   f"{fields['target']['kind']} {fields['target']['id']!r}")

    # 3. method discipline — every OTHER write is refused before forwarding.
    if method in WRITE_METHODS:
        return row(subject, None, "method_not_allowed", 405,
                   {"error": "method not allowed",
                    "detail": "the stack is read-only by design — the "
                              "gateway refuses writes before the twin"},
                   "write method refused at the edge")

    # 4+5. action, then RBAC. Unknown path -> no action -> default-deny.
    action = route_action(path)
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
    audit_path: Path | None = None  # set by serve() (O4: --audit-log)
    # O5: the local model's address — deployment data, never hard-coded
    # (set by serve() from --llm-url / --llm-model).
    llm_url: str = LLM_URL_DEFAULT
    llm_model: str = LLM_MODEL_DEFAULT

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
        # write's payload; O5: the ask's question). GETs never read one.
        # The read is capped; a truncated body fails validation as
        # invalid JSON — and we close the connection rather than leave
        # unread bytes to poison keep-alive.
        body = self._read_body() if method in WRITE_METHODS else None
        decision = decide(method, self.headers.get("Authorization"),
                          parsed.path, self.policies, self.tokens, body)
        status, payload, log_row = (decision["status"], decision["payload"],
                                    decision["log"])

        if status == 200 and parsed.path == ASK_PATH:
            # O5: the edge's OWN answer — grounded from the twin, spoken
            # by the local model, citations validated against the real
            # log. decide() already said allow; everything past this
            # point is I/O, and a failure here is a 502, never a guess.
            status, payload = self._answer_ask(payload["question"],
                                               self.headers.get("Authorization"))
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
            status, body, ctype = forward(
                self.upstream, method, url_path, log_row["subject"],
                self.headers.get("Authorization"))
            payload = None
        else:
            if status == 201:
                # The ONE write (O4): append the decision to the audit
                # lane, and keep the access log honest if it cannot.
                status, payload = self._record_decision(payload)
                log_row["status"] = status
                if status != 201:
                    log_row["decision"] = "refused"
                    log_row["why"] = payload["detail"]
            body = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
            ctype = "application/json"

        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

        # One JSON line per request — denials land here with the policy
        # row that caused them (the R1 gate's evidence, in the log).
        print(json.dumps(log_row, sort_keys=True), flush=True)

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

    def _record_decision(self, record: dict) -> tuple[int, dict]:
        """Append the decision to the audit lane; (status, payload) after.

        201 is promised ONLY once the record is on disk. No audit lane
        configured -> 503 (the edge refuses to record what it cannot
        write); an append that fails -> 500 naming the reason. A decision
        that did not land is not a decision — the response says so.
        """
        if self.audit_path is None:
            return 503, {"error": "unavailable",
                         "detail": "no audit lane configured — start the "
                                   "gateway with --audit-log; the edge "
                                   "refuses to record what it cannot write"}
        try:
            with self.audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, sort_keys=True) + "\n")
        except OSError as exc:
            return 500, {"error": "refused",
                         "detail": f"the decision could not be recorded: "
                                   f"{exc} — the audit lane is append-only; "
                                   f"a decision that did not land is not a "
                                   f"decision"}
        return 201, record

    def _twin_json(self, path: str,
                   auth_header: str | None) -> tuple[dict | None, int, str]:
        """One grounding read from the twin. (doc, status, detail).

        The caller's bearer rides along (same credential story as the
        forward path): the standalone twin re-verifies it, the deployed
        twin trusts the edge. A non-200 answer is returned, not raised —
        the caller decides which routes are essential and which are
        honest gaps.
        """
        status, body, _ = forward(self.upstream, "GET", path,
                                  None, auth_header)
        if status != 200:
            try:
                detail = json.loads(body).get("detail", str(body)[:200])
            except (json.JSONDecodeError, AttributeError):
                detail = str(body)[:200]
            return None, status, detail
        try:
            doc = json.loads(body)
        except json.JSONDecodeError as exc:
            return None, 502, f"the twin's {path} answer was not JSON: {exc}"
        if not isinstance(doc, dict):
            return None, 502, f"the twin's {path} answer was not an object"
        return doc, 200, ""

    def _answer_ask(self, question: str,
                    auth_header: str | None) -> tuple[int, dict]:
        """Ground, ask, validate, answer. (status, payload).

        The whole O5 contract in one place: grounding from the twin is
        essential (events or the answer is a 502), findings and kpis are
        honest gaps (the bundle names them), the model's citations are
        validated against the REAL log, and an answer with no resolving
        citation is flagged ungrounded — the UI must render it as such,
        never as a cited claim.
        """
        events_doc, status, detail = self._twin_json("/v1/events?limit=1000",
                                                     auth_header)
        if events_doc is None:
            return 502, {"error": "bad gateway",
                         "detail": f"grounding failed — the events route "
                                   f"did not answer: {detail}"}
        findings_doc, _, _ = self._twin_json("/v1/findings", auth_header)
        if findings_doc is None:
            # The findings route failing is a GAP, not a refusal: the
            # bundle says so (an empty findings lane renders its own
            # note). Only the events route is essential to grounding.
            findings_doc = {"findings": [],
                            "note": f"the findings route did not answer "
                                    f"({detail}) — the lane is unknown, "
                                    f"not empty"}
        kpis_doc, _, _ = self._twin_json("/v1/kpis", auth_header)

        try:
            bundle = build_grounding(events_doc, findings_doc, kpis_doc)
            answer = llm_answer(self.llm_url, self.llm_model,
                                ASK_SYSTEM_PROMPT,
                                build_ask_prompt(bundle, question))
        except AskError as exc:
            return 502, {"error": "bad gateway", "detail": str(exc)}

        known_ids = {str(e.get("event_id")) for e in events_doc.get("events", [])
                     if isinstance(e, dict) and e.get("event_id")}
        cited = extract_citations(answer)
        valid, unknown = validate_citations(cited, known_ids)
        return 200, {
            "answer": answer,
            "citations": valid,
            "unknown_citations": unknown,
            "ungrounded": len(valid) == 0,
            "model": self.llm_model,
            "grounded_on": {
                "events": len(events_doc.get("events", [])),
                "findings": len(findings_doc.get("findings", [])
                              if isinstance(findings_doc.get("findings"), list)
                              else []),
            },
        }

    def log_message(self, fmt, *args) -> None:  # quiet but honest
        print(f"m6-gateway: {self.address_string()} {fmt % args}",
              file=sys.stderr)


def serve(policies: dict, tokens: dict[str, str], upstream: str,
          host: str = "127.0.0.1", port: int = 8799,
          audit_path: str | Path | None = None,
          llm_url: str = LLM_URL_DEFAULT,
          llm_model: str = LLM_MODEL_DEFAULT) -> ThreadingHTTPServer:
    _GatewayHandler.policies = policies
    _GatewayHandler.tokens = tokens
    _GatewayHandler.upstream = upstream
    _GatewayHandler.audit_path = Path(audit_path) if audit_path else None
    _GatewayHandler.llm_url = llm_url
    _GatewayHandler.llm_model = llm_model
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
                             "(O5: the grounded ask; default "
                             f"{LLM_URL_DEFAULT})")
    parser.add_argument("--llm-model", default=LLM_MODEL_DEFAULT,
                        help="the model name to ask (O5; default "
                             f"{LLM_MODEL_DEFAULT})")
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
                   llm_url=args.llm_url, llm_model=args.llm_model)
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
]