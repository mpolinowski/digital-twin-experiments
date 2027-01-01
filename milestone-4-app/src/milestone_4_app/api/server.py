"""HTTP surface (3.4): stdlib http.server, versioned /v1/ routes.

Three disciplines, one file:

1. **Authn at the edge.** Tokens (``subject:token`` pairs, from the
   ``--tokens`` flag or ``M4_API_TOKENS``) map to subjects; a missing or
   bad token is a 401 before any handler runs. No token configuration =
   the server refuses to start. There is no unauthenticated route —
   not even health.

2. **RBAC as policy-as-data.** ``policies.json`` holds per-subject
   allow/deny lists (Ditto pattern: deny wins, unmatched falls through
   to default-deny). The edge checks the policy for every request; the
   handlers below are pure readers and contain zero authorization
   logic — a policy test can deny a caller without touching a handler.

3. **Read-only by construction.** Only GET exists. POST/PUT/PATCH/DELETE
   get 405 at the edge. Unversioned paths get 404 — the only surface is
   ``/v1/``. The readers are pure folds of (events, t): same log in,
   same answer out, no drift, no writes anywhere (the canonical log is
   read-only; sidecars are the writers' business, not the surface's).

The readers below are shared with the MCP server (api/mcp_server.py) —
one derivation, two surfaces, no drift between them.

Run it:  m4-api serve --events <log> --tokens "ops:tok,..." [--port 8799]
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import sys
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .. import alarms, devices, health, hierarchy, kpi, statemachine, zones
from ..statemachine import StateError
from ..store import iter_jsonl

POLICIES_PATH = Path(__file__).with_name("policies.json")
API_VERSION = "v1"

# Result caps — the m1 MCP discipline (SELECT-only by construction,
# result-capped): list readers never return unbounded results.
DEFAULT_LIMIT = 200
MAX_LIMIT = 1000


class PolicyError(ValueError):
    """policies.json is malformed — the edge refuses to serve."""


class ApiError(ValueError):
    """A request cannot be answered honestly (bad filter, unknown id)."""


# ---------------------------------------------------------------------------
# the policy engine — pure data checks, no handlers involved
# ---------------------------------------------------------------------------
def load_policies(path: str | Path | None = None) -> dict:
    """Parse and validate policies.json. Malformed policy = loud refusal."""
    path = Path(path or POLICIES_PATH)
    try:
        policies = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PolicyError(f"cannot read policies {path}: {exc}") from exc
    if policies.get("default") != "deny":
        raise PolicyError("policies.json default must be 'deny' "
                          "(default-deny is the pattern; an allow-by-default "
                          "file is not a policy)")
    subjects = policies.get("subjects")
    if not isinstance(subjects, dict) or not subjects:
        raise PolicyError("policies.json needs a non-empty 'subjects' object")
    for name, subj in subjects.items():
        for key in ("allow", "deny"):
            grants = subj.get(key, [])
            if not isinstance(grants, list) or not all(
                    isinstance(g, str) for g in grants):
                raise PolicyError(f"subject {name!r}: {key} must be a list "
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


# ---------------------------------------------------------------------------
# authn — tokens are edge configuration, not policy data
# ---------------------------------------------------------------------------
def parse_tokens(spec: str) -> dict[str, str]:
    """Parse 'subject:token,subject:token' into {token: subject}."""
    tokens: dict[str, str] = {}
    for pair in spec.split(","):
        pair = pair.strip()
        if not pair:
            continue
        if ":" not in pair:
            raise PolicyError(f"bad token spec {pair!r} — want subject:token")
        subject, _, token = pair.partition(":")
        subject, token = subject.strip(), token.strip()
        if not subject or not token:
            raise PolicyError(f"bad token spec {pair!r} — empty subject/token")
        if token in tokens:
            raise PolicyError(f"duplicate token for {subject!r}/{tokens[token]!r}")
        tokens[token] = subject
    if not tokens:
        raise PolicyError("no tokens configured — the edge refuses to serve "
                          "without authn")
    return tokens


def authenticate(tokens: dict[str, str], header: str | None) -> str | None:
    """Bearer token -> subject, or None. Pure: no state, no sockets.

    The token comparison is constant-time (hmac.compare_digest): a dict
    lookup short-circuits on the first differing byte, which leaks how
    much of a guessed token was right — a prefix oracle for anyone
    patient enough to hammer the edge. parse_tokens() guarantees unique
    tokens, so at most one comparison can ever match.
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
# result discipline — caps and evidence (the m1 pattern, without SQL)
# ---------------------------------------------------------------------------
def _limit(args: dict) -> int:
    try:
        limit = int(args.get("limit", DEFAULT_LIMIT))
    except (TypeError, ValueError):
        raise ApiError("limit must be an integer")
    if limit <= 0:
        raise ApiError("limit must be positive")
    return min(limit, MAX_LIMIT)


def _cap(rows: list, limit: int) -> tuple[list, bool]:
    """Keep the NEWEST ``limit`` rows (tail retention).

    Every capped surface is a replay/read view over a growing append-only
    log: the tail is what a caller asks for next (LIVE rides it, the alarm
    scan ends there, the audit lane shows the latest decisions). Keeping
    the HEAD instead would let a long log starve every new event — the
    window would fill with history that never changes while the present
    stayed invisible. The truncated flag says the window is partial; with
    tail retention it means OLDER history fell off, and the surfaces warn
    accordingly.
    """
    if len(rows) > limit:
        return rows[-limit:], True
    return rows, False


def with_evidence(records: list, log_path: str, payload: dict) -> dict:
    """Every result carries its evidence refs — the m1 MCP discipline."""
    payload.setdefault("evidence", {
        "log": log_path,
        "events": len(records),
        "as_of": records[-1][1]["at"] if records else None,
    })
    return payload


# ---------------------------------------------------------------------------
# shared read surface — pure readers over (records, tree); BOTH servers
# import these. One derivation, two surfaces, no drift.
# ---------------------------------------------------------------------------
def _ts(value: str) -> datetime:
    """Parse an ISO-8601 stamp; naive stamps normalize to UTC.

    The canonical log's stamps are naive ISO; a caller-supplied as_of/since
    may carry a timezone. Comparing or subtracting the two raw is a
    TypeError at best and a string-comparison lie at worst ("…T06:00:00+01:00"
    sorts AFTER "…T05:30:00" as strings, but is EARLIER as an instant).
    Normalize first, then compare like for like.
    """
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        return stamp.replace(tzinfo=timezone.utc)
    return stamp


def _parse_time_arg(raw: str | None, name: str) -> datetime | None:
    """Query-param timestamp -> datetime, or None when absent.

    Garbage is refused loudly, naming the offender: a silently ignored
    as_of would answer a question that was never asked. Callers get an
    ApiError, which the edge maps to a 400.
    """
    if raw is None:
        return None
    try:
        return _ts(raw)
    except (TypeError, ValueError):
        raise ApiError(f"{name} must be an ISO-8601 timestamp — got {raw!r}")


def _prefix(records: list, as_of: str | None) -> list:
    """The log as known at as_of (original line numbers preserved)."""
    if as_of is None:
        return records
    cutoff = _parse_time_arg(as_of, "as_of")
    return [(line, rec) for line, rec in records if _ts(rec["at"]) <= cutoff]


def read_health(records: list, log_path: str) -> dict:
    return with_evidence(records, log_path, {
        "status": "ok",
        "events": len(records),
        "first_at": records[0][1]["at"] if records else None,
        "last_at": records[-1][1]["at"] if records else None,
    })


# Schema stamp for the perception doc — mirrors the m6 versioning
# vocabulary (tag field "schema"; untagged = the legacy era) as a MIRROR,
# not an import: the twin stays standalone, the same discipline the
# gateway's stdlib-only rule enforces from the other side. A tag a record
# claims but this vocabulary does not know is reported verbatim — named,
# never guessed, never normalized away.
_SCHEMA_TAG_FIELD = "schema"
_UNTAGGED_TAG = "ingest/1"  # m6's name for the pre-versioning era


def _schema_stamp(records: list[dict]) -> dict:
    tags: dict[str, int] = {}
    for rec in records:
        tag = rec.get(_SCHEMA_TAG_FIELD)
        key = str(tag) if tag is not None else _UNTAGGED_TAG
        tags[key] = tags.get(key, 0) + 1
    untagged = tags.get(_UNTAGGED_TAG, 0)
    return {
        "tag_field": _SCHEMA_TAG_FIELD,
        "tags": dict(sorted(tags.items())),
        "untagged": untagged,
        # stale = some records predate the versioning seam. Visible in
        # every reader that renders the doc; never hidden, never guessed.
        "stale": untagged > 0,
    }


def read_perception_health(ingest_path: str, args: dict) -> dict:
    """The perception health doc over HTTP — m4-health's doc, served.

    Reads the ingest log FRESH on every request (health observes the log's
    present; a snapshot would report yesterday's silence as today's) and
    derives through health.health_doc — the same pure fold the CLI uses,
    one derivation, two surfaces. Scrub-safe: ?t=<epoch> evaluates the doc
    at a fixed instant, exactly like m4-health --t.
    """
    t_raw = args.get("t")
    if t_raw is None:
        t = time.time()
    else:
        try:
            t = float(t_raw)
        except (TypeError, ValueError):
            raise ApiError("'t' must be epoch seconds (a fixed instant for "
                           "scrubbing); got " + repr(t_raw)) from None

    silence_raw = args.get("silence")
    if silence_raw is None:
        silence = health.DEFAULT_SILENCE_THRESHOLD_S
    else:
        try:
            silence = float(silence_raw)
        except (TypeError, ValueError):
            raise ApiError("'silence' must be a number of seconds; got "
                           + repr(silence_raw)) from None
        if silence < 0:
            raise ApiError("'silence' must not be negative")

    events, torn_tail, corrupt_lines = health.read_ingest_log(ingest_path)
    doc = health.health_doc(events, t, silence, torn_tail)
    doc["log"] = ingest_path
    doc["corrupt_lines"] = corrupt_lines
    doc["schema"] = _schema_stamp(events)
    return doc


def read_hierarchy(tree: dict) -> dict:
    return {
        "levels": tree.get("levels"),
        "root_level": tree.get("root_level"),
        "nodes": tree.get("nodes"),
        "placements": tree.get("placements"),
        "boundary_steps": tree.get("boundary_steps"),
        "step_center_map": hierarchy.step_center_map(tree),
        "flow_kinds": sorted(statemachine.flow_kinds(tree)),
        "hierarchy_version": tree.get("hierarchy_version"),
        "registry_version": tree.get("registry_version"),
    }


def _hex(rgb: tuple[int, int, int]) -> str:
    """sRGB tuple -> '#rrggbb' — the layout contract's colour format."""
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def read_layout() -> dict:
    """The floor layout contract: zones, kind colours, the N2 floor plan.

    Layout is data, not code: every rectangle, door and seam the operator
    surface (m7) draws comes from zones.py, served here. O2 scope change
    (Mike-approved) — /v1/ carried step->work-center ids but no geometry,
    so the floor could not render from layout-as-data until this route.

    Static presentation geometry: no log event feeds it, so it carries no
    evidence stamp — read_layout() takes no record input at all, so there
    is nothing to stamp (unlike the log-fold readers, which are wrapped).
    The plan is the twin's own geometry, not a fold of the record. The web
    client maps plan (x, y) -> screen (x, z); it never re-derives any of
    this, and the jitter parity oracle holds because the client reproduces
    offsets from THIS contract's jitterExtent, not a copy.
    """
    return {
        "zones": [
            {"id": zid, "x": x, "y": y, "color": _hex(rgb)}
            for zid, (x, y, rgb) in zones.ZONES.items()
        ],
        "kindColors": {
            kind: _hex(rgb) for kind, rgb in zones.KIND_RGB.items()
        },
        "stepZone": dict(zones.STEP_ZONE),
        "jitterExtent": zones.JITTER_EXTENT,
        "floor": {
            "rooms": [
                {
                    "id": rid,
                    "x0": r[0], "y0": r[1], "x1": r[2], "y1": r[3],
                    "color": _hex(r[4]),
                    "label": zones.ROOM_LABEL[rid],
                    "steps": zones.STEP_OF_ROOM[rid],
                }
                for rid, r in zones.FLOOR_ROOMS.items()
            ],
            "doors": [
                {"a": a, "b": b, "x": x, "y": y}
                for a, b, x, y in zones.FLOOR_DOORS
            ],
            "doorWidth": zones.DOOR_WIDTH,
            "conveyor": [{"x": x, "y": y} for x, y in zones.CONVEYOR],
        },
    }


def _index(records: list) -> hierarchy.EntityIndex:
    index = hierarchy.EntityIndex()
    for line, rec in records:
        index.ingest(rec, line)
    return index


def _entity_views(records: list):
    """(index, parent map, packed map, children map) — two relationships,
    both declared in the log, neither inferred:

    - parent:  entity_created's parent_id — the LINEAGE chain
               (box_in -> pineapple -> can). box_out is a root: nothing
               is created from it.
    - packed:  entity_packed's can->box_out link — the CONTAINER relation
               (a can lives IN a box_out, it is not born from it).

    Conflating them would put BOXOUT-1 in CAN-001's ancestry, which the
    log never claims.
    """
    index = _index(records)
    parent: dict[str, str] = {}
    packed: dict[str, str] = {}      # can_id -> box_out_id
    for _, rec in records:
        payload = rec.get("payload") or {}
        if rec.get("type") == "entity_created" and payload.get("parent_id"):
            parent[payload["entity_id"]] = payload["parent_id"]
        elif rec.get("type") == "entity_packed":
            if payload.get("can_id") and payload.get("box_out_id"):
                packed[payload["can_id"]] = payload["box_out_id"]
    children: dict[str, list[str]] = {}
    for child, par in parent.items():
        children.setdefault(par, []).append(child)
    return index, parent, packed, children


def _row_view(row: hierarchy.EntityRow) -> dict:
    return {"entity_id": row.entity_id, "kind": row.kind, "step": row.step,
            "ended": row.ended, "order_id": row.order_id,
            "created_line": row.created_line}


def read_entities(records: list, args: dict) -> dict:
    index, _, _ = _entity_views(records)
    kind = args.get("kind")
    step = args.get("step")
    rows = [_row_view(r) for r in index.entities.values()
            if (kind is None or r.kind == kind)
            and (step is None or r.step == step)]
    rows.sort(key=lambda r: (r["kind"], r["entity_id"]))
    limit = _limit(args)
    rows, truncated = _cap(rows, limit)
    return {"entities": rows, "truncated": truncated, "limit": limit}


def read_entity(records: list, entity_id: str) -> dict:
    index, parent, packed, children = _entity_views(records)
    row = index.entities.get(entity_id)
    if row is None:
        raise LookupError(f"no entity {entity_id}")
    return {
        "entity": _row_view(row),
        "parent": parent.get(entity_id),
        "children": sorted(children.get(entity_id, [])),
        "packed_into": packed.get(entity_id),
    }


def _tree_view(records: list, entity_id: str) -> dict:
    index, parent, _, children = _entity_views(records)
    row = index.entities.get(entity_id)
    if row is None:
        raise LookupError(f"no entity {entity_id}")

    def build(eid: str) -> dict:
        r = index.entities[eid]
        return {**_row_view(r),
                "children": [build(c) for c in sorted(children.get(eid, []))]}

    return {"tree": build(entity_id)}


def read_lineage(records: list, entity_id: str | None = None) -> dict:
    index, parent, packed, _ = _entity_views(records)
    if entity_id:
        return _tree_view(records, entity_id)
    # Roots: nothing declares this entity as its parent. Box_outs are
    # roots of the packing relation, not of the lineage chain — the log
    # says so, and the surface reads what the log says.
    roots = sorted(eid for eid in index.entities if eid not in parent)
    return {"roots": roots, "trees": [_tree_view(records, r)["tree"]
                                      for r in roots]}


def read_state(records: list, tree: dict, args: dict) -> dict:
    """Machine states as of a moment — the C2 fold over the log prefix."""
    prefix = _prefix(records, args.get("as_of"))
    fold = statemachine.fold(
        statemachine.derive_machine_events(prefix, tree),
        statemachine.machines_in(tree))
    payload = fold.as_dict()
    machine = args.get("machine")
    if machine is not None:
        if machine not in payload["machines"]:
            raise LookupError(f"no work-center {machine}")
        payload = {"machines": {machine: payload["machines"][machine]},
                   "rejections": payload["rejections"],
                   "applied": payload["applied"]}
    payload["as_of"] = args.get("as_of") or (
        records[-1][1]["at"] if records else None)
    return payload


def read_events(records: list, args: dict) -> dict:
    etype = args.get("type")
    since = _parse_time_arg(args.get("since"), "since")
    rows = [{"line": line, **rec} for line, rec in records
            if (etype is None or rec.get("type") == etype)
            and (since is None or _ts(rec["at"]) >= since)]
    limit = _limit(args)
    rows, truncated = _cap(rows, limit)
    return {"events": rows, "truncated": truncated, "limit": limit}


def read_kpis(records: list, tree: dict, args: dict,
              energy_path: str | Path | None = None) -> dict:
    prefix = _prefix(records, args.get("as_of"))
    # The energy stream is read fresh per request (like findings): the
    # sidecar can be rewritten by m4-energy at any time, and a stale
    # snapshot would report yesterday's meter as today's.
    energy_records: list[dict] | None = None
    if energy_path is not None:
        energy_path = Path(energy_path)
        energy_records = ([rec for _, rec in iter_jsonl(energy_path)]
                          if energy_path.exists() else [])
    return kpi.compute(prefix, tree, t=args.get("as_of"),
                       energy_records=energy_records)


def read_alarms(records: list, tree: dict, args: dict) -> dict:
    """The alarms SCAN — read-only by construction: no sidecar is written
    here (that is the alarms CLI's business). Findings are a human's to
    record; the surface only reads what they decided."""
    prefix = _prefix(records, args.get("as_of"))
    violations = alarms.scan(prefix, tree, t=args.get("as_of"))
    # O4: every violation carries a STABLE, deterministic id — the handle
    # the audit lane records decisions against. (kind, subject) alone can
    # repeat (two failed inspections on one entity are two violations), so
    # occurrences are numbered: "kind:subject#1", "#2", ... Derived purely
    # from the fold's own output: same log, same ids, every time, and
    # appending events cannot renumber existing violations (the scan walks
    # the log in order; the only re-sort — machines — is sorted() by name,
    # which keeps existing entries' relative order). scan() is untouched:
    # the CLI and the findings sidecar never see this field.
    seen: dict[str, int] = {}
    for v in violations:
        base = f"{v['kind']}:{v.get('subject', '?')}"
        seen[base] = seen.get(base, 0) + 1
        v["id"] = f"{base}#{seen[base]}"
    return {"violations": violations,
            "as_of": args.get("as_of") or (
                records[-1][1]["at"] if records else None)}


def read_findings(findings_path: Path, args: dict) -> dict:
    if not findings_path.exists():
        return {"findings": [], "truncated": False,
                "note": "no findings sidecar yet — the shift's record is "
                        "clean, or findings were never written"}
    rows = []
    for line, rec in iter_jsonl(findings_path):
        rows.append({"line": line, **rec})
    rows.sort(key=lambda r: (r.get("reported_at") or "",
                             r.get("finding_id") or ""))
    limit = _limit(args)
    rows, truncated = _cap(rows, limit)
    return {"findings": rows, "truncated": truncated, "limit": limit}


def read_audit(audit_path: Path, args: dict) -> dict:
    """The audit lane (O4): human ack/resolve decisions, sidecar discipline.

    Append-only, written by the GATEWAY's one narrow write path — never by
    the twin, never by anything here. The canonical log is untouched by
    any of it: decisions land in their own stream, so the sacred log's
    sha256 is identical before and after every ack in the history of the
    stack. Missing file = empty lane with a note, same as findings.
    """
    if not audit_path.exists():
        return {"entries": [], "truncated": False,
                "note": "no audit lane yet — nothing has been acked or "
                        "resolved; the canonical log is untouched either way"}
    rows = []
    for line, rec in iter_jsonl(audit_path):
        # The sidecar is a SHARED journal: the O7 device/user write lanes
        # append records without a `target` (they name a device_id /
        # username plus a version, not a decision), and the O7 names
        # lane appends records WITH a `target` (a room id or a
        # placement UUID) — but a name write is not a decision either.
        # This lane is the DECISION lane — only decision-shaped rows
        # belong here; the write journal's own readers are the gateway's
        # version fold and the evidence chain. Filtering here keeps
        # every client's AuditEntry contract (target required) honest,
        # in one place.
        if rec.get("action") in devices.NAME_WRITE_ACTIONS:
            continue  # a name write rides the journal, not the bell
        target = rec.get("target")
        if not isinstance(target, dict) or not isinstance(target.get("id"), str):
            continue
        rows.append({"line": line, **rec})
    rows.sort(key=lambda r: (r.get("at") or "",
                             str((r.get("target") or {}).get("id", ""))))
    limit = _limit(args)
    rows, truncated = _cap(rows, limit)
    return {"entries": rows, "truncated": truncated, "limit": limit}


# The window lane's vocabulary (m9 T3): the params that ask for
# HISTORY — a window, a device, a grain. zone is NOT here: zone is the
# canonical log's own vocabulary (the store's readings carry no zone
# column), and a zone query stays on the log lane, always.
_WINDOW_KEYS = ("from", "to", "device", "bucket")


def _history_wanted(args: dict) -> bool:
    """Does this query ask the history lane?

    Window keys, device, bucket, or metric — anything the hypertable
    and the continuous aggregates answer. zone pins the query to the
    log lane (the store cannot serve it). Without an injected store the
    window keys are a named 400 (read_telemetry refuses); metric alone
    stays on the log lane — the pre-T3 contract, byte-identical."""
    if args.get("zone") is not None:
        return False
    return any(args.get(k) is not None
               for k in (*_WINDOW_KEYS, "metric"))


def read_telemetry(records: list, args: dict, store=None) -> dict:
    """The telemetry lane — two surfaces, one name.

    The LOG lane (default): telemetry_read records folded from the
    canonical log, zone/metric/since filters, tail-capped. Byte-
    identical to the pre-T3 contract — the caller stamps its evidence;
    this lane never changes shape.

    The HISTORY lane (m9 T3, when a history-capable store is
    injected): from/to/device/bucket/metric queries answered from the
    hypertable and its continuous aggregates — the app's own history
    charts read through the edge. The rows are a NEW surface with
    their own shape (no line, no zone — the store carries neither),
    and the payload stamps its own source: canonical-log evidence on
    hypertable rows would mix two streams (the perception_health /
    read_layout precedent). The "source" key IS the marker — its
    presence tells the caller the answer came from the store.

    Window params WITHOUT a store are a named 400: the log's telemetry
    rows carry no device id and no buckets — a silent log scan would
    answer a question the log cannot answer."""
    if args.get("zone") is not None and any(
            args.get(k) is not None for k in _WINDOW_KEYS):
        raise ApiError(
            "zone and from/to/device/bucket cannot ride together — zone "
            "is the canonical log's vocabulary (the store's readings "
            "carry no zone column); filter the log lane by zone, or the "
            "history lane by device/metric")
    if store is not None and _history_wanted(args):
        return _read_telemetry_history(store, args)
    if store is None and any(args.get(k) is not None for k in _WINDOW_KEYS):
        raise ApiError(
            "the history lane (from/to/device/bucket) needs a history "
            "store — the canonical log's telemetry rows carry no device "
            "id and no buckets; inject one (m9's LiveStore) or drop the "
            "window params")
    zone = args.get("zone")
    metric = args.get("metric")
    since = _parse_time_arg(args.get("since"), "since")
    rows = []
    for line, rec in records:
        if rec.get("type") != "telemetry_read":
            continue
        payload = rec.get("payload") or {}
        if zone and payload.get("zone") != zone:
            continue
        if metric and payload.get("metric") != metric:
            continue
        ts = payload.get("ts") or rec["at"]
        if since is not None:
            try:
                ts_stamp = _ts(ts)
            except (TypeError, ValueError):
                # A reading we cannot place in time is quarantined under
                # a filter, never guessed at — the row stays in the log,
                # the answer stays honest.
                continue
            if ts_stamp < since:
                continue
        rows.append({"line": line, "ts": ts, "metric": payload.get("metric"),
                     "value": payload.get("value"),
                     "zone": payload.get("zone")})
    limit = _limit(args)
    rows, truncated = _cap(rows, limit)
    return {"telemetry": rows, "truncated": truncated, "limit": limit}


def _read_telemetry_history(store, args: dict) -> dict:
    """The history lane's answer — raw window or folded buckets.

    One store call, one payload: the rows say what they are, ``source``
    says where they came from, ``query`` echoes what was asked. Both
    grains probe with limit+1 so ``truncated`` is honest (the same tail
    discipline the log lane's _cap carries). A store refusal (unknown
    grain, broken projection) propagates — the edge maps it to a named
    500, never to a 400 that blames the caller."""
    metric = args.get("metric")
    device = args.get("device")
    ts_from = _parse_time_arg(args.get("from"), "from")
    ts_to = _parse_time_arg(args.get("to"), "to")
    limit = _limit(args)
    query = {"from": args.get("from"), "to": args.get("to"),
             "device": device, "metric": metric}
    bucket = args.get("bucket")
    if bucket is not None:
        rows = store.read_buckets(bucket, device_id=device, metric=metric,
                                  ts_from=ts_from, ts_to=ts_to,
                                  limit=limit + 1)
        truncated = len(rows) > limit
        rows = rows[-limit:]
        buckets = [{"bucket": r["bucket"].isoformat(),
                    "device_id": r["device_id"], "metric": r["metric"],
                    "n": r["n"], "avg_value": r["avg_value"],
                    "min_value": r["min_value"],
                    "max_value": r["max_value"],
                    "last_value": json.loads(r["last_value"])}
                   for r in rows]
        return {"buckets": buckets, "truncated": truncated,
                "limit": limit, "source": f"readings_{bucket}",
                "bucket": bucket, "query": query}
    rows = store.read_window(device_id=device, metric=metric,
                             ts_from=ts_from, ts_to=ts_to,
                             limit=limit + 1)
    truncated = len(rows) > limit
    rows = rows[-limit:]
    telemetry = [{"ts": r["ts_text"], "metric": r["metric"],
                  "value": json.loads(r["value"]),
                  "device_id": r["device_id"]} for r in rows]
    return {"telemetry": telemetry, "truncated": truncated,
            "limit": limit, "source": "hypertable", "query": query}


# ---------------------------------------------------------------------------
# the HTTP edge — routing, versioning, policy check. Handlers stay pure.
# ---------------------------------------------------------------------------
ROUTES: dict[str, tuple[str, str]] = {
    # path -> (action, reader name). The action is what policies.json grants.
    "/v1/health":    ("read:health", "health"),
    "/v1/hierarchy": ("read:hierarchy", "hierarchy"),
    "/v1/entities":  ("read:entity", "entities"),
    "/v1/lineage":   ("read:lineage", "lineage"),
    "/v1/machines":  ("read:state", "machines"),
    "/v1/events":    ("read:events", "events"),
    "/v1/kpis":      ("read:kpis", "kpis"),
    "/v1/alarms":    ("read:alarms", "alarms"),
    "/v1/findings":  ("read:findings", "findings"),
    # O4 scope change (Mike-approved): the audit lane — human ack/resolve
    # decisions, appended by the GATEWAY's one narrow write path and read
    # here. The twin stays a pure reader: a decision never touches the
    # canonical log, it lands in its own sidecar (audit.jsonl). Its own
    # action — read:audit — covered by the ops/auditor "read" prefix;
    # analytics denies it (same spirit as findings: folds, not verdicts),
    # contractor's narrow grant does not reach it.
    "/v1/audit": ("read:audit", "audit"),
    "/v1/telemetry": ("read:telemetry", "telemetry"),
    # O1 scope change (Mike-approved): the perception health doc was a CLI
    # artifact (m4-health); the operator surface needs it over /v1/. Its own
    # action — NOT read:health — so the contractor's narrow "raw log +
    # liveness only" grant does not silently widen to derived state.
    "/v1/perception-health": ("read:perception", "perception_health"),
    # O2 scope change (Mike-approved): the floor layout contract. The m2
    # viewer served it at /layout.json; the operator surface needs it over
    # /v1/ like everything else. Its own action — read:layout — covered by
    # the ops/analytics/auditor "read" prefix; the contractor's narrow grant
    # does not reach it (floor geometry is derived plant knowledge, not raw
    # log + liveness).
    "/v1/layout": ("read:layout", "layout"),
    # O7 scope change (Mike-approved): the device lane — discovered
    # devices (NBIRTH sidecar), placements (derived rooms, folded over
    # the seed from the audit sidecar), profiles and users as data. Its
    # own action — read:devices — covered by the ops/analytics/auditor
    # "read" prefix; the contractor's narrow grant does not reach it
    # (device roster and user bindings are operator knowledge, not raw
    # log + liveness). Writes ride the GATEWAY's write:devices /
    # write:users paths — the twin stays a pure reader, by construction.
    "/v1/devices": ("read:devices", "devices"),
}

WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")


class TwinAPI:
    """The edge's brain: pure dispatch, no sockets.

    Loaded at startup from the canonical log (read-only) and the policy
    file — and re-read whenever the log file changes, so an append to the
    log is visible without a restart. dispatch() is a function of
    (method, path, query, subject) over the current snapshot — tests
    drive it directly, no network required.
    """

    def __init__(self, events_path: str | Path, policies: dict,
                 findings_path: str | Path | None = None,
                 ingest_path: str | Path | None = None,
                 energy_path: str | Path | None = None,
                 audit_path: str | Path | None = None,
                 discovery_path: str | Path | None = None,
                 live_path: str | Path | None = None,
                 store=None):
        self.events_path = str(events_path)
        # The live lane (MISSION Next item 6, Mike's unattended directive
        # 2026-12-29): a growing append-only stream the plant's emitter
        # feeds (m4-live). Its records fold INTO the canonical records —
        # same contract, line numbers continuing from the canonical log's
        # last line — so every route, the alarm scan and the timeline see
        # the present without a restart. None = canonical-only, exactly
        # as before (the optional-stream discipline of discovery/energy).
        self.live_path = str(live_path) if live_path else None
        self._log_stamp = self._stat_log()
        self.records = self._read_log()
        self.tree = hierarchy.load_hierarchy()
        self.policies = policies
        self.findings_path = Path(findings_path) if findings_path else \
            Path("run") / "findings.jsonl"
        # The perception health doc reads the INGEST log (m3's run
        # artifact), not the canonical log — a different stream, a
        # different dirt profile. None = the route answers 503, honestly.
        self.ingest_path = str(ingest_path) if ingest_path else None
        # The energy virtual meter's sidecar (m4-energy's output). None =
        # the KPI fold's energy section degrades to unavailable — a
        # missing stream is not a zero-energy plant.
        self.energy_path = str(energy_path) if energy_path else None
        # The audit lane (O4): human ack/resolve decisions, appended by the
        # gateway's one narrow write path. The twin READS it exactly like
        # findings — append-only, never rewritten here. Appended at the end
        # of the signature: every existing positional caller stays valid.
        self.audit_path = Path(audit_path) if audit_path else \
            Path("run") / "audit.jsonl"
        # The device lane's discovery sidecar (O7): device_discovered
        # records in NBIRTH shape, appended by the plant-side emitter
        # (m4-devices emit). None = the discovered lane is honestly
        # empty, named in the doc's notes — same optional-stream
        # discipline as --energy-log and --ingest-log.
        self.discovery_path = str(discovery_path) if discovery_path else None
        # The SQLite live store (m8 T1), INJECTED by the stack — m4
        # never imports the store package (the seam lives in main()'s
        # --db branch, and the stack's entry point). Given it,
        # /v1/devices reads its write lanes and discovered pool from
        # the projection instead of folding the sidecars; None = fold
        # mode, exactly as before.
        self.store = store

    # -- the log is alive: contract validation + staleness ----------------
    def _stat_file(self, path: str) -> tuple[int, int] | None:
        """(mtime_ns, size) fingerprint of one file, or None."""
        try:
            st = os.stat(path)
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _stat_log(self) -> tuple:
        """(canonical, live) fingerprints — either may be None. The live
        lane is optional, so its absence is a stable None, not a change:
        a missing live file never triggers a re-read, and an appearing
        one does."""
        return (self._stat_file(self.events_path),
                self._stat_file(self.live_path) if self.live_path else None)

    def _read_log_file(self, path: str, line_offset: int) -> list:
        """One JSONL file's contract-validated records; line numbers are
        offset so a folded stream keeps unique refs across files.

        Every record must carry non-empty string event_id, type and at,
        and at must parse as ISO-8601. A record that parses as JSON but
        breaks the contract is corruption, not a record: serve it and
        every downstream read becomes a 404 'at' that blames the
        caller's path for the log's rot. Refuse at load, naming the
        offending line — the same discipline as the empty-log refusal.
        (payload is optional: handlers default it to {}.)

        iter_jsonl raises ValueError on mid-file corruption (its torn
        last line is dropped loudly by the reader itself); re-raised as
        ApiError so a corrupt lane is handled by the refresh's
        last-good-snapshot rule instead of taking a request down.
        """
        p = Path(path)
        if not p.exists():
            raise ApiError(f"no log at {path} — the surface refuses to "
                           "serve a log it cannot read")
        records = []
        try:
            for line, rec in iter_jsonl(p):
                if not isinstance(rec, dict):
                    raise ApiError(f"{path}:{line}: record is not "
                                   "a JSON object")
                for field in ("event_id", "type", "at"):
                    value = rec.get(field)
                    if not isinstance(value, str) or not value:
                        raise ApiError(f"{path}:{line}: record "
                                       f"breaks the contract — {field!r} "
                                       "must be a non-empty string")
                try:
                    datetime.fromisoformat(rec["at"])
                except ValueError:
                    raise ApiError(f"{path}:{line}: 'at' is not a "
                                   f"parseable ISO-8601 timestamp: "
                                   f"{rec['at']!r}")
                records.append((line_offset + line, rec))
        except ValueError as exc:
            raise ApiError(str(exc)) from exc
        return records

    def _read_log(self) -> list:
        """Load the canonical log, then fold the live lane into it.

        The canonical log is frozen history; the live lane (when
        configured) is the plant's present — appended by m4-live with
        real wall-clock stamps. Folding it in here means every route,
        the alarm scan, the telemetry lane and the timeline see the
        present through the SAME snapshot machinery: no second reader,
        no second contract, no restart. Line numbers continue from the
        canonical log's last line, so evidence refs stay unique across
        the pair. A missing live file is the optional-stream default
        (canonical-only, exactly as before); an empty one is the emitter
        not having written yet — both honest, neither fatal.
        """
        records = self._read_log_file(self.events_path, 0)
        if not records:
            raise ApiError(f"no events at {self.events_path} — the surface "
                           "refuses to serve an empty log")
        if self.live_path is not None and Path(self.live_path).exists():
            records = records + self._read_log_file(self.live_path,
                                                    len(records))
        return records

    def _refresh_if_log_changed(self) -> None:
        """Re-read the log when the file changed since the last read.

        A snapshot frozen at startup lies the moment the log grows:
        health reports yesterday's event count and new records are
        invisible until restart. Dirt is data, not a takedown — if the
        re-read fails validation, the last good snapshot stays on duty
        and the refusal goes to stderr, once per change.
        """
        stamp = self._stat_log()
        if stamp == self._log_stamp:
            return
        try:
            records = self._read_log()
        except ApiError as exc:
            print(f"m4-api: log changed but re-read refused — serving the "
                  f"last good snapshot: {exc}", file=sys.stderr)
        else:
            self.records = records
        self._log_stamp = stamp  # stamp either way: retry on the NEXT change

    # -- one route family is dynamic: /v1/entities/<id> -------------------
    def _entity_detail_path(self, path: str) -> str | None:
        prefix = f"/{API_VERSION}/entities/"
        if path.startswith(prefix) and len(path) > len(prefix):
            return path[len(prefix):]
        return None

    def dispatch(self, method: str, path: str, subject: str,
                 query: dict | None = None) -> tuple[int, dict]:
        """(status, payload) for one request. The ONLY place policy runs."""
        self._refresh_if_log_changed()
        query = query or {}
        args = {k: v[0] for k, v in query.items()}

        # Versioning: the only surface is /v1/. Nothing else exists.
        if not (path == f"/{API_VERSION}"
                or path.startswith(f"/{API_VERSION}/")):
            return 404, {"error": "not found",
                         "detail": f"the twin's surface is /{API_VERSION}/... "
                                   f"only — {path} does not exist"}

        # Read-only by construction: non-GET is refused at the edge.
        if method in WRITE_METHODS:
            return 405, {"error": "method not allowed",
                         "detail": "the twin's surface is read-only by "
                                   "design — no write path exists"}

        route = ROUTES.get(path)
        entity_id = self._entity_detail_path(path)
        if route is None and entity_id is None:
            return 404, {"error": "not found",
                         "detail": f"no /{API_VERSION} route for {path}"}
        action = route[0] if route else "read:entity"

        # THE policy check — at the edge, data-driven, before any handler.
        allowed, why = authorize(self.policies, subject, action)
        if not allowed:
            return 403, {"error": "forbidden", "detail": why,
                         "subject": subject, "action": action}

        # Perception health without an ingest log is an AVAILABILITY fact:
        # unknown is not healthy, and an empty doc would say "all sources
        # fine" about a log nobody ever pointed at. 503, named.
        if route is not None and route[1] == "perception_health":
            if self.ingest_path is None or not Path(self.ingest_path).exists():
                return 503, {"error": "unavailable",
                             "detail": "no ingest log configured — start "
                                       "m4-api with --ingest-log; perception "
                                       "health is unknown, not healthy"}

        try:
            if route is None:
                payload = with_evidence(self.records, self.events_path,
                                        read_entity(self.records, entity_id))
            elif route[1] == "health":
                payload = read_health(self.records, self.events_path)
            elif route[1] == "hierarchy":
                payload = with_evidence(self.records, self.events_path,
                                        read_hierarchy(self.tree))
            elif route[1] == "entities":
                payload = with_evidence(self.records, self.events_path,
                                        read_entities(self.records, args))
            elif route[1] == "lineage":
                payload = with_evidence(self.records, self.events_path,
                                        read_lineage(self.records,
                                                     args.get("entity_id")))
            elif route[1] == "machines":
                payload = with_evidence(self.records, self.events_path,
                                        read_state(self.records, self.tree,
                                                   args))
            elif route[1] == "events":
                payload = with_evidence(self.records, self.events_path,
                                        read_events(self.records, args))
            elif route[1] == "kpis":
                payload = with_evidence(self.records, self.events_path,
                                        read_kpis(self.records, self.tree,
                                                  args,
                                                  energy_path=self.energy_path))
            elif route[1] == "alarms":
                payload = with_evidence(self.records, self.events_path,
                                        read_alarms(self.records, self.tree,
                                                    args))
            elif route[1] == "findings":
                payload = with_evidence(self.records, self.events_path,
                                        read_findings(self.findings_path,
                                                      args))
            elif route[1] == "audit":
                # Sidecar like findings — the evidence stamp cites the
                # canonical log the snapshot came from, same as every
                # other folded read.
                payload = with_evidence(self.records, self.events_path,
                                        read_audit(self.audit_path, args))
            elif route[1] == "perception_health":
                # Not with_evidence-wrapped: the doc's evidence is its own
                # (ingest log, per-source seqs, corrupt lines) — stamping
                # canonical-log evidence on it would mix two streams.
                payload = read_perception_health(self.ingest_path, args)
            elif route[1] == "layout":
                # Static geometry from zones.py — no log fold, no evidence
                # stamp (see read_layout's docstring).
                payload = read_layout()
            elif route[1] == "devices":
                # The device lane (O7): a pure fold of (canonical records,
                # the discovery sidecar, the audit sidecar, the four repo
                # seeds). Evidence stamp is the canonical log — the live
                # readings come from it; the sidecar folds are named in
                # the doc's own notes, never mixed into the stamp.
                payload = with_evidence(self.records, self.events_path,
                                        devices.read_devices(
                                            self.records, args,
                                            discovery_path=self.discovery_path,
                                            audit_path=self.audit_path,
                                            store=self.store))
            else:  # telemetry
                # Two surfaces, one name (m9 T3): read_telemetry decides
                # — window/device/bucket/metric queries ride the injected
                # store's hypertable and caggs when one is present, and
                # the log lane answers everything else (byte-identical
                # to the pre-T3 contract). The history answer carries
                # its OWN source stamp; the log's evidence stamp never
                # rides it. The "source" key IS the marker — one
                # surface, one payload, no second guess.
                payload = read_telemetry(self.records, args,
                                         store=self.store)
                if "source" not in payload:
                    payload = with_evidence(self.records,
                                            self.events_path, payload)
        except KeyError as exc:
            # KeyError SUBCLASSES LookupError, so this clause is load-
            # bearing: a record missing a field the readers index is
            # corruption, not a missing resource. Refuse loudly with a 500
            # — never a 404 that blames the caller's path for the log's
            # rot. (Load-time contract validation should make this
            # unreachable; it is the second lock on the same door.)
            return 500, {"error": "refused",
                         "detail": f"record broke the contract at read "
                                   f"time — missing key {exc.args[0]!r}"}
        except LookupError as exc:
            return 404, {"error": "not found", "detail": str(exc)}
        except ApiError as exc:
            return 400, {"error": "bad request", "detail": str(exc)}
        except ValueError as exc:
            # The injected store's refusals ride as a plain ValueError
            # (m4 never imports the store package — the devices lane's
            # duck-typed precedent, where the store's own error class
            # subclasses ValueError): a projection that cannot answer is
            # a named 500, never a dropped connection and never a 400
            # that blames the caller. ApiError is caught above, so the
            # caller's own bad params still land on 400.
            return 500, {"error": "refused", "detail": str(exc)}
        except (kpi.KpiError, StateError,
                hierarchy.HierarchyError, alarms.AlarmError,
                devices.DevicesError) as exc:
            # A broken log cannot yield an honest answer: say so loudly,
            # never serve a half-folded number.
            return 500, {"error": "refused", "detail": str(exc)}
        return 200, payload


# ---------------------------------------------------------------------------
# stdlib http.server wiring — the only part that touches sockets
# ---------------------------------------------------------------------------
class _RequestHandler(BaseHTTPRequestHandler):
    api: TwinAPI = None            # set by serve()
    tokens: dict = {}              # set by serve()

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authenticated(self) -> tuple[str | None, str | None]:
        """(subject, error) — authn at the edge, before any routing."""
        subject = authenticate(self.tokens,
                               self.headers.get("Authorization"))
        if subject is None:
            return None, (401, {"error": "unauthorized",
                                "detail": "Authorization: Bearer <token> "
                                          "is required — every route, "
                                          "including health"})
        return subject, None

    def do_GET(self) -> None:  # noqa: N802 — stdlib naming
        subject, err = self._authenticated()
        if err:
            self._send(err[0], err[1])
            return
        parsed = urlparse(self.path)
        status, payload = self.api.dispatch(
            "GET", parsed.path, subject, parse_qs(parsed.query))
        self._send(status, payload)

    def _refuse_write(self) -> None:
        subject, err = self._authenticated()
        if err:
            self._send(err[0], err[1])
            return
        self._send(405, {"error": "method not allowed",
                         "detail": "the twin's surface is read-only by "
                                   "design — no write path exists"})

    do_POST = _refuse_write
    do_PUT = _refuse_write
    do_PATCH = _refuse_write
    do_DELETE = _refuse_write

    def log_message(self, fmt, *args) -> None:  # quiet but honest
        print(f"m4-api: {self.address_string()} {fmt % args}",
              file=sys.stderr)


def serve(app: TwinAPI, tokens: dict[str, str],
          host: str = "127.0.0.1", port: int = 8799) -> ThreadingHTTPServer:
    _RequestHandler.api = app
    _RequestHandler.tokens = tokens
    server = ThreadingHTTPServer((host, port), _RequestHandler)
    return server


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m4-api",
        description="The twin's HTTP surface: /v1/ read-only routes, token "
                    "authn and policy authz at the edge.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("serve", help="serve the read-only API")
    p.add_argument("--events", required=True, help="canonical log (read-only)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8799)
    p.add_argument("--policies", default=None,
                   help="policy file (default: the packaged policies.json)")
    p.add_argument("--tokens", default=None,
                   help="'subject:token,subject:token' "
                        "(default: $M4_API_TOKENS)")
    p.add_argument("--findings", default=None,
                   help="findings sidecar to read (default: run/findings.jsonl)")
    p.add_argument("--ingest-log", default=None,
                   help="ingestion log (m3 run artifact) for "
                        "/v1/perception-health; without it that route "
                        "answers 503 — unknown is not healthy")
    p.add_argument("--energy-log", default=None,
                   help="energy sidecar (m4-energy's output) for the "
                        "KPI energy section; without it that section "
                        "degrades to unavailable — no stream, no number")
    p.add_argument("--audit-log", default=None,
                   help="audit lane sidecar to read (default: "
                        "run/audit.jsonl) — the gateway's ack/resolve "
                        "decisions land there; the twin only reads")
    p.add_argument("--discovery-log", default=None,
                   help="device discovery sidecar (m4-devices emit's output) "
                        "for /v1/devices; without it the discovered lane is "
                        "honestly empty — no births seen is not no devices")
    p.add_argument("--live-log", default=None,
                   help="live telemetry lane (m4-live's output) folded into "
                        "the canonical records with continuing line numbers "
                        "— the twin serves the plant's PRESENT, not just its "
                        "frozen history; without it the surface is "
                        "canonical-only, exactly as before")
    p.add_argument("--db", default=None,
                   help="SQLite live store (m8 T1): /v1/devices reads its "
                        "write lanes and discovered pool from the "
                        "projection instead of folding the sidecars. Build "
                        "it FIRST with m8-migrate. Needs the "
                        "milestone-8-app package installed — m4 itself "
                        "never imports it (the stack injects the store; "
                        "this flag is the standalone convenience)")
    args = parser.parse_args(argv)

    try:
        tokens = parse_tokens(args.tokens or os.environ.get("M4_API_TOKENS", ""))
        policies = load_policies(args.policies)
        store = None
        if args.db:
            # LAZY on purpose: m4's normal operation stays standalone;
            # only the --db lane names the store package. A missing
            # package is a named refusal, not an ImportError mid-boot.
            try:
                from milestone_8_app.store import LiveStore, StoreError
            except ImportError:
                print("refused to serve: --db needs the milestone-8-app "
                      "package installed (the live store is m8's; m4 "
                      "itself never imports it)", file=sys.stderr)
                return 1
            try:
                store = LiveStore(args.db)
                # Fail at startup, named: a typo'd path must not serve
                # an empty projection to the plant's only reader.
                store.require_built()
            except StoreError as exc:
                print(f"refused to serve: {exc}", file=sys.stderr)
                return 1
        app = TwinAPI(args.events, policies, findings_path=args.findings,
                      ingest_path=args.ingest_log,
                      energy_path=args.energy_log,
                      audit_path=args.audit_log,
                      discovery_path=args.discovery_log,
                      live_path=args.live_log,
                      store=store)
    except (PolicyError, ApiError, kpi.KpiError, StateError,
            hierarchy.HierarchyError) as exc:
        print(f"refused to serve: {exc}", file=sys.stderr)
        return 1

    server = serve(app, tokens, host=args.host, port=args.port)
    print(f"m4-api: serving /{API_VERSION}/ on http://{args.host}:{args.port}"
          f" — {len(app.records)} events, {len(tokens)} token(s), "
          f"read-only by design", file=sys.stderr)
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
    "PolicyError", "ApiError", "load_policies", "authorize", "parse_tokens",
    "authenticate", "TwinAPI", "serve", "ROUTES", "WRITE_METHODS",
    "DEFAULT_LIMIT", "MAX_LIMIT", "main",
    "read_health", "read_hierarchy", "read_entities", "read_entity",
    "read_lineage", "read_state", "read_events", "read_kpis", "read_alarms",
    "read_findings", "read_audit", "read_telemetry", "read_perception_health",
    "read_layout",
]