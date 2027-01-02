"""The grounded ask, owned end to end (m9 Q1): a hand-rolled stdio MCP tool.

Q1 (Mike, locked): the tool owns the WHOLE grounded ask — grounding from
the twin, the model call, citation validation. The gateway stops touching
the twin or the model directly: it decides (authn/authz/body shape in
decide()), swaps in the twin bearer, and hands the question to THIS
process over stdin/stdout. Everything past that hand-off is here.

Wire protocol: newline-delimited JSON-RPC 2.0 over stdin/stdout, MCP
protocol version 2024-11-05 — the m1 pattern (hand-rolled, no SDK, no
framework). ONE tool, ``grounded_ask``. Single-message exchanges only
(no batch): the client is this tree's own ``AskToolClient``, and the
gateway's ThreadingHTTPServer serializes asks through it.

Stdlib ONLY — by discipline, not by gate. The AST gate scans only
gateway.py + consumer.py, so this module is NOT gated and COULD carry
third-party code; it doesn't. OTLP-JSON tracing (step 3) needs only
urllib/json/base64, and a tool that owns the model call earns the right
to stay dependency-free.

The pure contract lives in gateway.py and is IMPORTED from here, not
re-implemented: build_grounding, extract_citations, validate_citations,
build_ask_prompt, ASK_SYSTEM_PROMPT, llm_answer, AskError. One source of
truth, test-pinned by test_o5; this file is the I/O around it.

The wire contract (identical to the old edge-owned ask — the 502-never-
guess rule and the citation rules do not move):

  * the events route is ESSENTIAL — no events answer -> 502 "grounding
    failed — the events route did not answer: <detail>"
  * the findings route failing is an honest GAP — the bundle names it
    ("the lane is unknown, not empty"); only events gate the answer
  * kpis is optional — the bundle says why it is missing
  * citations are validated against the REAL log: unknown ids are
    DROPPED and NAMED, valid ones keep the model's order
  * an answer with no resolving citation is flagged ungrounded
  * every failure is a 502 with a named detail — never a guess

The tool result envelope is ``{"status": <int>, "payload": <dict>}`` —
the tuple the gateway's handler always consumed. A 502 is a LEGITIMATE
answer (data), not a protocol error; ``isError`` is reserved for the
tool malfunctioning (bad arguments, an internal fault), which the
client maps to a 502 too — the caller can never tell the two apart
except by detail, and the detail says which happened.
"""
from __future__ import annotations

import base64
import json
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from milestone_6_app.deploy.gateway import gateway as _gw

# The sentinel _pump puts on every pending queue at EOF: "the child is
# gone". Module-level so every method can see it (a class attribute
# would need self._ at every use — and one bare reference would be a
# NameError at the worst moment).
_TOOL_DEAD = object()

# ---------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------

TOOL_NAME = "grounded_ask"
PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "m9-ask-tool"
SERVER_VERSION = "0.1.0"

# The twin reads are fast (the twin answers in-memory or from the live
# store); 10s mirrors the gateway's own FORWARD_TIMEOUT_S — a grounding
# read that needs longer is a twin that is down, and down is a 502.
TWIN_READ_TIMEOUT_S = 10

# The client-side wait for one whole ask: the model gets LLM_TIMEOUT_S
# (90), the grounding reads at most 3x10, and the slack is for the JSON
# round-trips. A wait past this is named, never indefinite: the handler
# thread that asked gets its 502 and moves on. The QUEUE wait keeps the
# same promise — a second concurrent ask waits at most ONE timeout for
# the first to clear, then gets its own named 502, so no handler thread
# ever waits two deadlines back to back (the additive worst case the
# review caught: unbounded lock wait, THEN a fresh 150s on top).
ASK_TIMEOUT_S = 150

# The twin's routes, verbatim — the grounding reads and nothing else.
EVENTS_PATH = "/v1/events?limit=1000"
FINDINGS_PATH = "/v1/findings"
KPIS_PATH = "/v1/kpis"

# --- Langfuse tracing (m9 Q2, Option A(b): stdlib OTLP-JSON) -------------
# The tool mirrors every ask to Langfuse as OTLP/JSON — no SDK, no
# exporter package, just urllib and the wire shape Langfuse's ingestion
# accepts (verified against its server tests): protobuf-JSON encoding,
# attributes as KeyValue LISTS (never {key: value} objects — Langfuse
# rejects that form), nanosecond timestamps as decimal strings, and the
# trace's name/metadata off the ROOT span's langfuse.trace.* attributes
# with its input/output carried in BOTH the trace.* and observation.*
# families — v4's events_only write mode reads a trace's I/O off the
# root observation row, so sending only one family blanks the UI (see
# _build_body for the full note).
# Fail-soft BY CONSTRUCTION: exports are single POSTs on daemon
# threads, the first failure is named to stderr and then silence — an
# ask never waits on, or fails because of, its own mirror.
OTLP_TRACES_PATH = "/api/public/otel/v1/traces"
TRACE_EXPORT_TIMEOUT_S = 5.0
# On the way down, pending exports get this bounded window to land —
# a trace cut short at shutdown is acceptable, an unbounded shutdown is not.
TRACE_SHUTDOWN_JOIN_S = 2.0
# Trace text fields are mirrors, not stores: capped so one verbose
# answer cannot bloat the export (the UI gets the same cap).
TRACE_TEXT_LIMIT = 8000


# ---------------------------------------------------------------------------
# Langfuse tracing (the mirror — never in the ask's critical path)
# ---------------------------------------------------------------------------

def _attr(key: str, value) -> dict:
    """One OTLP KeyValue attribute.

    Attributes travel as a LIST of {"key", "value": AnyValue} entries —
    the {key: value} object form is a known Langfuse ingestion reject
    (its own error path names hand-rolled exporters that get this
    wrong). Bool is checked BEFORE int: bool is an int subclass in
    Python, and {"intValue": "True"} would be a lie.
    """
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    return {"key": key, "value": {"stringValue": str(value)[:TRACE_TEXT_LIMIT]}}


def _span(trace_id: str, span_id: str, name: str,
          start_ns: int, end_ns: int, attributes: list[dict],
          status: dict | None = None,
          parent_id: str | None = None) -> dict:
    """One OTLP span, protobuf-JSON encoded.

    Timestamps are decimal STRING nanoseconds — OTLP/JSON's canonical
    int64 encoding, and the form Langfuse's converter parses (it also
    accepts numbers and {high, low} objects; one form is enough).
    """
    span = {
        "traceId": trace_id,
        "spanId": span_id,
        "name": name,
        "kind": 1,  # SPAN_KIND_INTERNAL
        "startTimeUnixNano": str(start_ns),
        "endTimeUnixNano": str(end_ns),
        "attributes": attributes,
        "status": status or {"code": 1},  # STATUS_CODE_OK
    }
    if parent_id:
        span["parentSpanId"] = parent_id
    return span


class LangfuseTracer:
    """Mirrors every ask to Langfuse as OTLP/JSON — fail-soft, stdlib.

    One ask = one trace: a root ``grounded_ask`` span carrying the
    trace's name/input/output/metadata plus the root-observation I/O
    pair (both families — v4 events_only reads trace I/O off the root
    row; _build_body explains), with three children — ``grounding``,
    ``model_call`` (a generation observation carrying its prompt and
    answer), ``citation_validation``. Exports are single POSTs on
    daemon threads: the ask never waits on its mirror, and a Langfuse
    that is down costs exactly one stderr line — named once, then
    quiet.

    Credentials: the pk/sk keys live in the process env and ride ONLY
    in the Authorization header. No key, no twin bearer, no DSN ever
    enters a span attribute — traces mirror behavior, not secrets.
    """

    def __init__(self) -> None:
        self.base_url = os.environ.get(
            "LANGFUSE_BASE_URL", "").strip().rstrip("/")
        self._public_key = os.environ.get("LANGFUSE_PUBLIC_KEY", "").strip()
        self._secret_key = os.environ.get("LANGFUSE_SECRET_KEY", "").strip()
        self.enabled = bool(self.base_url and self._public_key
                            and self._secret_key)
        self._warned = False
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()

    # -- the fail-soft voice -------------------------------------------------

    def warn_once(self, message: str) -> None:
        """Name the FIRST tracing failure, then stay quiet — a mirror
        that logs every request drowns the log it exists to help."""
        if not self._warned:
            self._warned = True
            print(f"{SERVER_NAME}: langfuse tracing: {message}",
                  file=sys.stderr)

    # -- the mirror ----------------------------------------------------------

    def export_ask(self, question: str, status: int, payload: dict,
                   facts: dict) -> None:
        """Build one ask's trace and hand the POST to a daemon thread.

        Never blocks the ask and never raises into it: a malformed
        trace (or a Langfuse answering with a grudge) costs one stderr
        line, not an operator's answer.
        """
        if not self.enabled:
            return
        body = self._build_body(question, status, payload, facts)
        data = json.dumps(body, sort_keys=True).encode("utf-8")
        auth = base64.b64encode(
            f"{self._public_key}:{self._secret_key}".encode("utf-8")
        ).decode("ascii")
        request = urllib.request.Request(
            self.base_url + OTLP_TRACES_PATH,
            data=data,
            headers={"Content-Type": "application/json",
                     "Authorization": f"Basic {auth}"},
            method="POST",
        )
        with self._lock:
            self._threads = [t for t in self._threads if t.is_alive()]
            thread = threading.Thread(target=self._post, args=(request,),
                                      daemon=True, name="langfuse-export")
            self._threads.append(thread)
        thread.start()

    def _post(self, request) -> None:
        """The export itself — runs off the ask's thread, so its
        failures belong to the mirror, never to the answer."""
        try:
            with urllib.request.urlopen(request,
                                        timeout=TRACE_EXPORT_TIMEOUT_S):
                return  # 2xx: the trace landed
        except urllib.error.HTTPError as exc:
            self.warn_once(f"Langfuse rejected the export: HTTP "
                           f"{exc.code} — the ask itself is unaffected")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            self.warn_once(f"Langfuse unreachable at {self.base_url} "
                           f"({exc}) — the ask itself is unaffected")

    def join_pending(self, timeout_s: float) -> None:
        """On the way down: give pending exports a bounded window."""
        with self._lock:
            threads, self._threads = self._threads, []
        deadline = time.monotonic() + timeout_s
        for thread in threads:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))

    # -- the wire shape ---------------------------------------------------------

    def _build_body(self, question: str, status: int, payload: dict,
                    facts: dict) -> dict:
        """One ask -> one ExportTraceServiceRequest (JSON-encoded).

        The root span's window covers the whole ask (first phase start
        to last phase end); each phase is a child. A phase that never
        ran (events died before the model) simply has no span — the
        root's ERROR status and metadata carry the story.
        """
        trace_id = secrets.token_hex(16)
        root_id = secrets.token_hex(8)
        grounding = facts["grounding_ns"]
        model = facts.get("model_ns")
        citations = facts.get("citations_ns")
        root_end = (citations or model or grounding)[1]

        root_status = ({"code": 1} if status == 200 else
                       {"code": 2,  # STATUS_CODE_ERROR
                        "message": str(payload.get("detail", ""))
                        [:TRACE_TEXT_LIMIT]})
        # The answer text, once: it is both the trace output AND the
        # root observation's output (see the two-family note below).
        answer_text = (payload.get("answer", "") if status == 200
                       else f"refused (HTTP {status}): "
                            f"{payload.get('detail', '')}")
        # Two input/output families on purpose. langfuse.trace.* is the
        # canonical trace-level pair (what dual-mode ingestion reads off
        # the synthetic root). But under Langfuse v4's events_only write
        # mode every span is persisted directly as one events row whose
        # input/output columns come ONLY from langfuse.observation.input/
        # output — and the UI reads a trace's own input/output off its
        # ROOT row. Sending both keeps the mirror whole under either
        # write mode; ingestion filters each family out of the other's
        # metadata, so nothing double-stores.
        root_attrs = [
            _attr("langfuse.trace.name", TOOL_NAME),
            _attr("langfuse.trace.input", question),
            _attr("langfuse.trace.output", answer_text),
            _attr("langfuse.observation.input", question),
            _attr("langfuse.observation.output", answer_text),
            _attr("langfuse.trace.metadata", json.dumps({
                "status": status,
                "model": payload.get("model"),
                "ungrounded": payload.get("ungrounded"),
                "grounded_on": payload.get("grounded_on"),
                "citations": len(payload.get("citations") or []),
                "unknown_citations":
                    len(payload.get("unknown_citations") or []),
            }, sort_keys=True)),
        ]
        spans = [_span(trace_id, root_id, TOOL_NAME, grounding[0], root_end,
                       root_attrs, root_status)]

        grounding_status = ({"code": 1}
                            if facts.get("grounding_error") is None else
                            {"code": 2,
                             "message": facts["grounding_error"]
                             [:TRACE_TEXT_LIMIT]})
        spans.append(_span(
            trace_id, secrets.token_hex(8), "grounding",
            grounding[0], grounding[1],
            [_attr("events", facts["events_count"]),
             _attr("findings", facts["findings_count"]),
             _attr("findings_gap", facts["findings_gap"]),
             _attr("kpis_present", facts["kpis_present"])],
            grounding_status, parent_id=root_id))

        if model is not None:
            model_status = ({"code": 1}
                            if facts.get("model_error") is None else
                            {"code": 2,
                             "message": facts["model_error"]
                             [:TRACE_TEXT_LIMIT]})
            model_attrs = [
                _attr("langfuse.observation.type", "generation"),
                _attr("langfuse.observation.model.name", facts["model"]),
            ]
            prompt = facts.get("model_prompt")
            if prompt is not None:
                # The generation's input in the platform's own shape: a
                # JSON messages array. _attr caps it like every mirror
                # field — a capped trace degrades to raw text in the UI,
                # which is the mirror's job, not the store's.
                model_attrs.append(_attr(
                    "langfuse.observation.input",
                    json.dumps([{"role": "system",
                                 "content": _gw.ASK_SYSTEM_PROMPT},
                                {"role": "user", "content": prompt}],
                               ensure_ascii=False)))
            if status == 200:
                model_attrs.append(_attr("langfuse.observation.output",
                                         payload.get("answer", "")))
            spans.append(_span(
                trace_id, secrets.token_hex(8), "model_call",
                model[0], model[1],
                model_attrs, model_status, parent_id=root_id))

        if citations is not None:
            spans.append(_span(
                trace_id, secrets.token_hex(8), "citation_validation",
                citations[0], citations[1],
                [_attr("valid_citations",
                       len(payload.get("citations") or [])),
                 _attr("unknown_citations",
                       len(payload.get("unknown_citations") or [])),
                 _attr("ungrounded", bool(payload.get("ungrounded")))],
                parent_id=root_id))

        return {
            "resourceSpans": [{
                "resource": {"attributes": [_attr("service.name",
                                                  SERVER_NAME)]},
                "scopeSpans": [{
                    "scope": {"name": SERVER_NAME,
                              "version": SERVER_VERSION},
                    "spans": spans,
                }],
            }],
        }


# ---------------------------------------------------------------------------
# the grounded ask itself (the tool's whole job)
# ---------------------------------------------------------------------------

def _twin_get(base_url: str, path: str,
              auth_header: str | None) -> tuple[dict | None, int, str]:
    """One grounding read from the twin. (doc, status, detail).

    The caller's bearer rides along (same credential story as the
    gateway's forward path): the standalone twin re-verifies it, the
    deployed twin trusts the edge. A non-200 answer is returned, not
    raised — the caller decides which routes are essential and which
    are honest gaps.
    """
    url = base_url.rstrip("/") + path
    headers = {"X-Subject": ""}
    if auth_header:
        headers["Authorization"] = auth_header
    request = urllib.request.Request(url, method="GET", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TWIN_READ_TIMEOUT_S) as resp:
            status, body = resp.status, resp.read()
    except urllib.error.HTTPError as exc:  # the twin said something itself
        status, body = exc.code, exc.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return None, 502, f"twin unreachable at {url}: {exc}"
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


def grounded_ask(question: str, twin_base_url: str,
                 auth_header: str | None, llm_url: str,
                 llm_model: str,
                 tracer: LangfuseTracer | None = None) -> tuple[int, dict]:
    """The whole O5 contract in one place. (status, payload).

    Grounding from the twin is essential (events or the answer is a
    502), findings and kpis are honest gaps (the bundle names them),
    the model's citations are validated against the REAL log, and an
    answer with no resolving citation is flagged ungrounded — the UI
    must render it as such, never as a cited claim.

    The trace mirror (tracer) hangs off the END of the answer: the
    ask is computed and returned first, the export is fire-and-forget.
    Tracing that throws is caught HERE — the mirror never breaks the
    contract it mirrors.
    """
    status, payload, facts = _grounded_ask_core(question, twin_base_url,
                                                auth_header, llm_url,
                                                llm_model)
    if tracer is not None:
        try:
            tracer.export_ask(question, status, payload, facts)
        except Exception as exc:
            tracer.warn_once(f"trace hand-off failed ({type(exc).__name__}: "
                             f"{exc}) — the ask itself is unaffected")
    return status, payload


def _grounded_ask_core(question: str, twin_base_url: str,
                       auth_header: str | None, llm_url: str,
                       llm_model: str) -> tuple[int, dict, dict]:
    """The ask itself, plus the phase facts the trace mirror needs.

    (status, payload, facts) — facts carries per-phase nanosecond
    windows and the gap flags; every return path carries them, so a
    refused ask still gets a trace (with the refusal named in the
    root span's ERROR status).
    """
    facts: dict = {"model": llm_model, "model_ns": None,
                   "model_error": None, "citations_ns": None}

    grounding_start = time.time_ns()
    events_doc, _, detail = _twin_get(twin_base_url, EVENTS_PATH, auth_header)
    if events_doc is None:
        return 502, {"error": "bad gateway",
                     "detail": f"grounding failed — the events route "
                               f"did not answer: {detail}"}, {
            **facts,
            "grounding_ns": (grounding_start, time.time_ns()),
            "grounding_error": f"the events route did not answer: {detail}",
            "events_count": 0, "findings_count": 0,
            "findings_gap": False, "kpis_present": False,
        }
    findings_doc, _, f_detail = _twin_get(twin_base_url, FINDINGS_PATH,
                                          auth_header)
    findings_gap = findings_doc is None
    if findings_gap:
        # The findings route failing is a GAP, not a refusal: the
        # bundle says so (an empty findings lane renders its own
        # note). Only the events route is essential to grounding.
        findings_doc = {"findings": [],
                        "note": f"the findings route did not answer "
                                f"({f_detail}) — the lane is unknown, "
                                f"not empty"}
    kpis_doc, _, _ = _twin_get(twin_base_url, KPIS_PATH, auth_header)
    facts.update({
        "grounding_ns": (grounding_start, time.time_ns()),
        "grounding_error": None,
        "findings_gap": findings_gap,
        "kpis_present": kpis_doc is not None,
        "events_count": len(events_doc.get("events", [])),
        "findings_count": len(findings_doc.get("findings", [])
                              if isinstance(findings_doc.get("findings"),
                                              list) else []),
    })

    model_start = time.time_ns()
    try:
        bundle = _gw.build_grounding(events_doc, findings_doc, kpis_doc)
        prompt = _gw.build_ask_prompt(bundle, question)
        answer = _gw.llm_answer(llm_url, llm_model, _gw.ASK_SYSTEM_PROMPT,
                                prompt)
    except _gw.AskError as exc:
        facts["model_ns"] = (model_start, time.time_ns())
        facts["model_error"] = str(exc)
        return 502, {"error": "bad gateway", "detail": str(exc)}, facts
    facts["model_ns"] = (model_start, time.time_ns())
    facts["model_prompt"] = prompt

    citations_start = time.time_ns()
    known_ids = {str(e.get("event_id")) for e in events_doc.get("events", [])
                 if isinstance(e, dict) and e.get("event_id")}
    cited = _gw.extract_citations(answer)
    valid, unknown = _gw.validate_citations(cited, known_ids)
    facts["citations_ns"] = (citations_start, time.time_ns())
    return 200, {
        "answer": answer,
        "citations": valid,
        "unknown_citations": unknown,
        "ungrounded": len(valid) == 0,
        "model": llm_model,
        "grounded_on": {
            "events": facts["events_count"],
            "findings": facts["findings_count"],
        },
    }, facts


# ---------------------------------------------------------------------------
# the MCP server side (stdio, newline-delimited JSON-RPC 2.0)
# ---------------------------------------------------------------------------

_TOOL_DESC = {
    "name": TOOL_NAME,
    "description": "Answer an operator's question about the Food "
                   "Processing Plant from the digital twin's own log: "
                   "grounds on events + findings + kpis, asks the local "
                   "model, validates every citation against the real "
                   "log. Returns {status, payload} — a 502 is an honest "
                   "refusal, never a guess.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "question": {"type": "string",
                         "description": "the operator's question "
                                        "(1..2000 chars)"},
            "twin_base_url": {"type": "string",
                              "description": "the twin's base URL — the "
                                             "grounding reads go HERE"},
            "auth_header": {"type": ["string", "null"],
                            "description": "the twin bearer for the "
                                           "grounding reads, or null "
                                           "(the deployed twin trusts "
                                           "the edge)"},
            "llm_url": {"type": "string",
                        "description": "the local model's OpenAI-shaped "
                                       "base URL"},
            "llm_model": {"type": "string",
                          "description": "the model name to ask"},
        },
        "required": ["question", "twin_base_url", "llm_url", "llm_model"],
        "additionalProperties": False,
    },
}

_INITIALIZE_RESULT = {
    "protocolVersion": PROTOCOL_VERSION,
    "capabilities": {"tools": {}},
    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
}


def _respond(rid, result=None, error=None) -> None:
    """One JSON-RPC response, on stdout — every request gets exactly one."""
    msg: dict = {"jsonrpc": "2.0", "id": rid}
    if error is not None:
        msg["error"] = error
    else:
        msg["result"] = result
    sys.stdout.write(json.dumps(msg, sort_keys=True) + "\n")
    sys.stdout.flush()


def _text_result(payload: dict) -> dict:
    return {"content": [{"type": "text",
                         "text": json.dumps(payload, sort_keys=True)}]}


def _error_result(detail: str) -> dict:
    return {"isError": True,
            "content": [{"type": "text", "text": detail}]}


def _handle_tools_call(params: dict,
                       tracer: LangfuseTracer) -> dict:
    """One tools/call — the tool's whole surface in one function."""
    if params.get("name") != TOOL_NAME:
        return _error_result(f"unknown tool: {params.get('name')!r}")
    args = params.get("arguments")
    if not isinstance(args, dict):
        return _error_result("tools/call arguments must be an object")

    # The gateway's decide() already validated the question — but the
    # tool owns the WHOLE ask now, so it validates what it owns. A
    # malformed call is the tool malfunctioning (isError), never a
    # silent half-answer.
    question = args.get("question")
    if not isinstance(question, str) or not question.strip():
        return _error_result("'question' must be a non-empty string")
    question = question.strip()
    if len(question) > _gw.ASK_MAX_QUESTION:
        return _error_result(
            f"'question' is capped at {_gw.ASK_MAX_QUESTION} characters "
            f"— got {len(question)}")

    twin_base_url = args.get("twin_base_url")
    llm_url = args.get("llm_url")
    llm_model = args.get("llm_model")
    if not isinstance(twin_base_url, str) or not twin_base_url.strip():
        return _error_result("'twin_base_url' must be a non-empty string")
    if not isinstance(llm_url, str) or not llm_url.strip():
        return _error_result("'llm_url' must be a non-empty string")
    if not isinstance(llm_model, str) or not llm_model.strip():
        return _error_result("'llm_model' must be a non-empty string")

    auth_header = args.get("auth_header")
    if auth_header is not None and not isinstance(auth_header, str):
        return _error_result("'auth_header' must be a string or null")

    try:
        status, payload = grounded_ask(question, twin_base_url, auth_header,
                                       llm_url, llm_model, tracer=tracer)
    except Exception as exc:  # the tool malfunctioning — named, not guessed
        return _error_result(
            f"{SERVER_NAME} faulted while answering: "
            f"{type(exc).__name__}: {exc}")
    return _text_result({"status": status, "payload": payload})


def serve_stdio() -> int:
    """The serve loop: read requests from stdin, answer on stdout.

    Single-message exchanges only (no JSON-RPC batch) — the client is
    this tree's own AskToolClient and speaks one message at a time.
    Notifications carry no id and get no answer; every request gets
    exactly one. The loop ends when stdin closes (the parent died) —
    quietly: a child that outlives its parent with nowhere to answer is
    noise, not a refusal. Pending trace exports get a bounded window to
    land before the process goes.
    """
    tracer = LangfuseTracer()
    print(f"{SERVER_NAME}: serving on stdio (protocol {PROTOCOL_VERSION}, "
          f"1 tool: {TOOL_NAME})", file=sys.stderr)
    if tracer.enabled:
        print(f"{SERVER_NAME}: langfuse tracing ON -> "
              f"{tracer.base_url}{OTLP_TRACES_PATH} (OTLP-JSON, stdlib, "
              f"fail-soft)", file=sys.stderr)
    else:
        print(f"{SERVER_NAME}: langfuse tracing OFF (LANGFUSE_BASE_URL / "
              f"LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY not all set)",
              file=sys.stderr)
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            _respond(None,
                     error={"code": -32700, "message": "parse error"})
            continue
        if not isinstance(msg, dict):
            _respond(None,
                     error={"code": -32600, "message": "invalid request"})
            continue
        rid = msg.get("id")
        if rid is None:
            continue  # a notification is a statement, never a question
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "initialize":
            _respond(rid, _INITIALIZE_RESULT)
        elif method == "tools/list":
            _respond(rid, {"tools": [_TOOL_DESC]})
        elif method == "tools/call":
            _respond(rid, _handle_tools_call(params, tracer))
        else:
            _respond(rid,
                     error={"code": -32601,
                            "message": f"unknown method: {method!r}"})
    tracer.join_pending(TRACE_SHUTDOWN_JOIN_S)
    return 0


def main(argv: list[str] | None = None) -> int:
    return serve_stdio()


# ---------------------------------------------------------------------------
# the client side (the gateway's hand — injected, duck-typed)
# ---------------------------------------------------------------------------

class AskToolClient:
    """One long-lived stdio child, one question at a time.

    The gateway's injection surface is exactly one method —
    ``answer(question, auth_header) -> (status, payload)`` — and it
    NEVER raises: every failure (dead child, timeout, malformed answer)
    is a 502 with a named detail, the same shape the handler always
    consumed. The edge that serves everything else never crashes
    because the tool had a bad day.

    Concurrency: asks are serialized through ``_call_lock`` (the model
    is one GPU — parallel asks would only queue somewhere anyway), and
    the queue wait is BOUNDED — one timeout, then a named 502, so the
    promise above holds for the queued ask too — while a reader thread
    dispatches responses by request id, so a caller waiting on its own
    id can time out independently of the pipe.
    """

    def __init__(self, twin_base_url: str, llm_url: str, llm_model: str,
                 timeout_s: float = ASK_TIMEOUT_S):
        self._twin_base_url = twin_base_url
        self._llm_url = llm_url
        self._llm_model = llm_model
        self._timeout_s = timeout_s
        self._proc: subprocess.Popen | None = None
        self._reader: threading.Thread | None = None
        self._call_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._responses: dict[int, queue.Queue] = {}
        self._next_id = 0
        self._dead = False

    # -- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        """Spawn the child and complete the MCP handshake.

        A child that cannot spawn (or will not hand-shake) raises —
        the stack turns that into a named refusal at startup. The
        alternative (serve, and 502 every ask) would hide a broken
        deployment behind honest-but-useless answers.
        """
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "milestone_9_app.ask_tool"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            # stderr inherits: the tool's own voice lands in the
            # gateway's logs, where an operator looks for it.
        )
        self._reader = threading.Thread(target=self._pump, daemon=True,
                                        name="ask-tool-reader")
        self._reader.start()
        try:
            reply = self._request("initialize", {}, timeout_s=10)
            if reply is _TOOL_DEAD or reply is None \
                    or not isinstance(reply, dict) or "result" not in reply:
                raise RuntimeError("the ask tool did not complete the MCP "
                                   "handshake (it died at startup)")
            self._notify("notifications/initialized")
        except Exception:
            self.close()
            raise
        print(f"{SERVER_NAME}: client connected (pid {self._proc.pid})",
              file=sys.stderr)

    def close(self) -> None:
        """Terminate the child (kill if it lingers). Idempotent."""
        proc = self._proc
        if proc is None or proc.poll() is not None:
            self._dead = True
            return
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        self._dead = True

    def describe(self) -> str:
        proc = self._proc
        state = ("running" if proc is not None and proc.poll() is None
                 else "DEAD")
        return f"stdio child pid {proc.pid if proc else '?'} ({state})"

    # -- the injection surface ------------------------------------------------

    def answer(self, question: str,
               auth_header: str | None) -> tuple[int, dict]:
        """One grounded ask. (status, payload) — never raises."""
        if self._proc is None:
            return 502, {"error": "bad gateway",
                         "detail": "the ask tool was never started — the "
                                   "stack did not wire it (the edge never "
                                   "guesses without its tool)"}
        args = {
            "question": question,
            "twin_base_url": self._twin_base_url,
            "auth_header": auth_header,
            "llm_url": self._llm_url,
            "llm_model": self._llm_model,
        }
        # The QUEUE wait is bounded too — the module's promise covers
        # it: a second concurrent ask waits at most ONE timeout for the
        # first to clear, then gets its own named 502. An open-ended
        # `with` here was additive (unbounded lock wait, THEN a fresh
        # deadline on top — the ~300s worst case the review caught).
        if not self._call_lock.acquire(timeout=self._timeout_s):
            return 502, {"error": "bad gateway",
                         "detail": f"another ask is in flight — the tool "
                                   f"serializes asks (one model), and this "
                                   f"one waited {self._timeout_s:g}s for "
                                   f"the queue to clear"}
        try:
            msg = self._request("tools/call",
                                {"name": TOOL_NAME, "arguments": args},
                                timeout_s=self._timeout_s)
        finally:
            self._call_lock.release()
        if msg is _TOOL_DEAD:
            return 502, {"error": "bad gateway",
                         "detail": "the ask tool is not running — it died; "
                                   "the stack must be restarted (the edge "
                                   "never guesses without its tool)"}
        if msg is None:
            return 502, {"error": "bad gateway",
                         "detail": f"the ask tool did not answer within "
                                   f"{self._timeout_s:g}s — refused to "
                                   f"wait forever"}
        if isinstance(msg, dict) and "error" in msg:
            err = msg.get("error") or {}
            return 502, {"error": "bad gateway",
                         "detail": f"the ask tool refused the call: "
                                   f"{err.get('message', err)}"}
        result = (msg or {}).get("result") or {}
        parts = result.get("content")
        text = ""
        if isinstance(parts, list) and parts and isinstance(parts[0], dict):
            text = parts[0].get("text", "")
        if result.get("isError"):
            return 502, {"error": "bad gateway",
                         "detail": f"the ask tool failed: {text}"}
        try:
            doc = json.loads(text)
            status = doc.get("status")
            payload = doc.get("payload")
        except (json.JSONDecodeError, AttributeError):
            status = payload = None
        if not isinstance(status, int) or not isinstance(payload, dict):
            return 502, {"error": "bad gateway",
                         "detail": "the ask tool's answer was not the "
                                   "expected {status, payload} envelope"}
        return status, payload

    # -- pipe plumbing ---------------------------------------------------------

    def _send(self, msg: dict) -> None:
        data = (json.dumps(msg, sort_keys=True) + "\n").encode("utf-8")
        self._proc.stdin.write(data)
        self._proc.stdin.flush()

    def _request(self, method: str, params: dict,
                 timeout_s: float):
        """Send one request, return its response (or None on timeout, or
        _TOOL_DEAD if the child is gone). Caller serializes asks; the
        handshake path runs before any concurrency exists."""
        if self._proc is None:
            raise RuntimeError("ask tool not started")
        if self._proc.poll() is not None:
            return _TOOL_DEAD
        with self._state_lock:
            rid = self._next_id
            self._next_id += 1
            q: queue.Queue = queue.Queue(maxsize=1)
            self._responses[rid] = q
            try:
                self._send({"jsonrpc": "2.0", "id": rid,
                            "method": method, "params": params})
            except OSError as exc:
                self._responses.pop(rid, None)
                return _TOOL_DEAD
        try:
            return q.get(timeout=timeout_s)
        except queue.Empty:
            return None
        finally:
            with self._state_lock:
                self._responses.pop(rid, None)

    def _notify(self, method: str) -> None:
        try:
            self._send({"jsonrpc": "2.0", "method": method, "params": {}})
        except OSError:
            pass  # the child died mid-handshake; _request already said so

    def _pump(self) -> None:
        """The reader thread: dispatch responses by id; at EOF, wake
        every waiter with _TOOL_DEAD."""
        proc = self._proc
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue  # a stray line on stdout is the tool's bug
            rid = msg.get("id") if isinstance(msg, dict) else None
            if not isinstance(rid, int):
                continue
            with self._state_lock:
                q = self._responses.get(rid)
            if q is not None:
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    pass  # the caller timed out already; drop it
        self._dead = True
        with self._state_lock:
            pending = list(self._responses.values())
        for q in pending:
            try:
                q.put_nowait(_TOOL_DEAD)
            except queue.Full:
                pass


if __name__ == "__main__":
    raise SystemExit(main())