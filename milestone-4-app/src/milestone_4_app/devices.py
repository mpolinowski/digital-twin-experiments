"""The device lane (O7): discovery, placement, profiles, users — as data.

Five sources, one honest document, folded read-only:

1. ``profiles.json`` — the repo's seed vocabulary (primitives + metric
   bindings + allowed ranges). Read-only here: profile CREATION is a
   write this stack does not have (flagged in the MISSION scope notes);
   the UI offers the profiles that exist, never invents one.
2. ``placements.json`` — the repo's seed (room extents, snap grid, empty
   placement list). Runtime state folds over the seed from the gateway's
   audit sidecar (``write:devices`` records) — the seed file is NEVER
   rewritten at runtime.
3. ``users.json`` — the repo's seed roster (empty by design: names are
   the operator's). Runtime state folds over the seed from the audit
   sidecar (``write:users`` records), same discipline.
4. ``names.json`` — the repo's seed display names (empty by design:
   names are the operator's). Runtime state folds over the seed from
   the audit sidecar (``write:names`` records: set/clear a room or a
   placed item), same discipline. A name is an OVERRIDE, never a
   rename — surfaces fall back to the layout label or the device id.
5. The discovery sidecar (``--discovery-log``) — ``device_discovered``
   records in NBIRTH shape, appended by the plant-side emitter below.
   None configured = the discovered lane is honestly empty, named in
   notes — same discipline as ``--energy-log`` and ``--ingest-log``.

The canonical log contributes exactly one thing: live READINGS
(``telemetry_read``), joined to a placed device by room/zone. It is
never written — its sha256 is identical before and after every
placement, user, config, or display-name change in the history of
this stack.

Identity (Mike's ruling, 2026-12-29): a floor item is a placement UUID
(``placement_id``), not a ``device_id`` — NBIRTH announces the device,
the human's place creates the item, and the edge mints its identity.
``remove`` deletes the item AND masks its write history: the journal
stays append-only (nothing rewrites it), but a removed item's records
never surface again. Re-placing the same device is a NEW item with a
fresh version counter — the re-placement dead end is gone by
construction.

The emitter (``m4-devices emit``) stands in for the Sparkplug NBIRTH
source the plant does not have yet (the wire is an INSTAR camera — no
births on it). Synthetic births for the live chain are Mike-approved
evidence; a real bridge (or a sim scenario) is the production source,
named here so it cannot leak in unflagged.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .store import iter_jsonl

DATA_DIR = Path(__file__).resolve().parent
PROFILES_PATH = DATA_DIR / "profiles.json"
PLACEMENTS_PATH = DATA_DIR / "placements.json"
USERS_PATH = DATA_DIR / "users.json"
NAMES_PATH = DATA_DIR / "names.json"

# The audit sidecar's write records, classified by their own 'action'
# field. Mirrored in the gateway (milestone-6 deploy artifact — it
# cannot import this module, standalone by discipline); the drift test
# pins all three vocabularies.
DEVICE_WRITE_ACTIONS = ("place", "move", "remove", "config")
USER_WRITE_ACTIONS = ("add", "rename", "remove")
# The display-names lane (set/clear a room or a placed item). No
# collision with the other lanes' vocabularies — a name record also
# carries 'target', which the other lanes never do.
NAME_WRITE_ACTIONS = ("set", "clear")
NAME_TARGET_KINDS = ("room", "device")

# The users doc's version floor (O7): the seed IS version 1, and every
# user write advances it. Mirrors the gateway's USER_VERSION_DEFAULT —
# the doc's users_version and the edge's version count must agree, or
# honest base_version writes start failing with 409s that name numbers
# that were never true.
USER_VERSION_DEFAULT = 1

# The names doc's version floor — same discipline as the users doc:
# the seed IS version 1, every name write advances the WHOLE doc (one
# counter, rooms and devices alike — a name is a doc, not a per-item
# record). Mirrors the gateway's NAMES_VERSION_DEFAULT.
NAMES_VERSION_DEFAULT = 1


class DevicesError(ValueError):
    """A seed doc or a sidecar record broke the lane's contract."""


def _load_seed(path: Path) -> dict:
    """Load a repo seed doc; refuse loudly on missing/corrupt/invalid."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise DevicesError(f"seed doc missing: {path}") from exc
    except json.JSONDecodeError as exc:
        raise DevicesError(f"seed doc is not valid JSON ({path}): {exc}") from exc
    if not isinstance(doc, dict):
        raise DevicesError(f"seed doc must be a JSON object ({path})")
    return doc


def load_profiles(path: str | Path | None = None) -> dict:
    """The profiles seed, structurally validated."""
    doc = _load_seed(Path(path) if path else PROFILES_PATH)
    for field in ("schema", "primitives", "profiles"):
        if field not in doc:
            raise DevicesError(f"profiles doc missing {field!r}")
    if doc["schema"] != "profiles/1":
        raise DevicesError(f"unknown profiles schema: {doc['schema']!r}")
    if not isinstance(doc["profiles"], list):
        raise DevicesError("'profiles' must be a list")
    for p in doc["profiles"]:
        if not isinstance(p, dict) or not isinstance(p.get("id"), str) \
                or not p["id"]:
            raise DevicesError("every profile needs a non-empty string 'id'")
        if not isinstance(p.get("readouts"), list):
            raise DevicesError(f"profile {p['id']!r}: 'readouts' must be a list")
        for r in p["readouts"]:
            if not isinstance(r, dict) or not isinstance(r.get("metric"), str):
                raise DevicesError(
                    f"profile {p['id']!r}: every readout needs a 'metric' name")
    return doc


def load_placements(path: str | Path | None = None) -> dict:
    """The placements seed, structurally validated (rooms + grid)."""
    doc = _load_seed(Path(path) if path else PLACEMENTS_PATH)
    for field in ("schema", "rooms", "snap_grid_m"):
        if field not in doc:
            raise DevicesError(f"placements doc missing {field!r}")
    if doc["schema"] != "placements/1":
        raise DevicesError(f"unknown placements schema: {doc['schema']!r}")
    rooms = doc["rooms"]
    if not isinstance(rooms, dict) or not rooms:
        raise DevicesError("'rooms' must be a non-empty object")
    for room, box in rooms.items():
        if (not isinstance(box, list) or len(box) != 4
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                           for v in box)):
            raise DevicesError(
                f"room {room!r}: extent must be [x0, y0, x1, y1] numbers")
        if box[0] >= box[2] or box[1] >= box[3]:
            raise DevicesError(f"room {room!r}: extent must be non-degenerate")
    grid = doc["snap_grid_m"]
    if not isinstance(grid, (int, float)) or isinstance(grid, bool) or grid <= 0:
        raise DevicesError("'snap_grid_m' must be a positive number")
    if not isinstance(doc.get("placements"), list):
        raise DevicesError("'placements' must be a list (the seed starts empty)")
    return doc


def load_users(path: str | Path | None = None) -> dict:
    """The users seed, structurally validated (levels + roster)."""
    doc = _load_seed(Path(path) if path else USERS_PATH)
    for field in ("schema", "levels", "users"):
        if field not in doc:
            raise DevicesError(f"users doc missing {field!r}")
    if doc["schema"] != "users/1":
        raise DevicesError(f"unknown users schema: {doc['schema']!r}")
    if not isinstance(doc["levels"], list) or not doc["levels"]:
        raise DevicesError("'levels' must be a non-empty list")
    if not isinstance(doc["users"], list):
        raise DevicesError("'users' must be a list (the seed starts empty)")
    return doc


def load_names(path: str | Path | None = None) -> dict:
    """The display-names seed, structurally validated (empty by design).

    The seed's ``names`` block carries the SAME shape the fold produces
    — ``{"rooms": {...}, "devices": {...}}``, ids mapped to non-empty
    strings — so seed and fold speak one vocabulary and a hand-seeded
    name folds exactly like a written one.
    """
    doc = _load_seed(Path(path) if path else NAMES_PATH)
    for field in ("schema", "names"):
        if field not in doc:
            raise DevicesError(f"names doc missing {field!r}")
    if doc["schema"] != "names/1":
        raise DevicesError(f"unknown names schema: {doc['schema']!r}")
    names = doc["names"]
    if not isinstance(names, dict):
        raise DevicesError("'names' must be an object")
    for lane in ("rooms", "devices"):
        block = names.get(lane, {})
        if not isinstance(block, dict) or not all(
                isinstance(k, str) and isinstance(v, str) and v.strip()
                for k, v in block.items()):
            raise DevicesError(
                f"names '{lane}' must map ids to non-empty strings")
    return doc


# ---------------------------------------------------------------------------
# sidecar folds — the audit lane's write records over the repo seeds
# ---------------------------------------------------------------------------
def _fold_writes(audit_path: str | Path | None
                 ) -> tuple[list, list, list, dict]:
    """Fold the audit sidecar into (device, user, name writes, skipped).

    ``skipped`` counts records the lane could not apply, by kind — a
    foreign record SHAPE degrades the lane honestly (named in the doc's
    notes), it never fabricates a placement. Torn tails are already gone
    (iter_jsonl drops them — a crash remnant, never committed). But
    mid-file corruption raises: the store's discipline applies to the
    sidecar too — a hole in the middle of the write history is a real
    problem, and a fold that silently skips past it is lying about what
    it folded.

    Every device write carries ``_line`` — its 1-based position in the
    sidecar — because each floor item's ``inputs_used`` points at the
    journal lines it was folded from (the gate: every derived event
    states its inputs beside its outputs). Name writes carry it too —
    one lane's discipline is every lane's.
    """
    device_writes: list[dict] = []
    user_writes: list[dict] = []
    name_writes: list[dict] = []
    skipped = {"placements": 0, "users": 0, "names": 0, "discovered": 0}
    if audit_path is None:
        return device_writes, user_writes, name_writes, skipped
    path = Path(audit_path)
    if not path.exists():
        return device_writes, user_writes, name_writes, skipped
    for line, rec in iter_jsonl(path):
        if not isinstance(rec, dict):
            skipped["placements"] += 1
            continue
        action = rec.get("action")
        version = rec.get("version")
        known_version = (isinstance(version, int) and not isinstance(version, bool)
                         and version >= 1)
        if action in DEVICE_WRITE_ACTIONS and isinstance(rec.get("device_id"), str) \
                and rec["device_id"].strip() and known_version \
                and isinstance(rec.get("placement_id"), str) \
                and rec["placement_id"].strip():
            # placement_id is part of the lane's shape (Mike's ruling:
            # every floor item is a UUID). A device write without one is
            # pre-UUID legacy — counted and named in the doc's notes,
            # never keyed into an item.
            rec["_line"] = line
            device_writes.append(rec)
        elif action in USER_WRITE_ACTIONS and isinstance(rec.get("username"), str) \
                and rec["username"].strip() and known_version:
            user_writes.append(rec)
        elif action in NAME_WRITE_ACTIONS \
                and isinstance(rec.get("target"), dict) \
                and rec["target"].get("kind") in NAME_TARGET_KINDS \
                and isinstance(rec["target"].get("id"), str) \
                and rec["target"]["id"].strip() and known_version:
            # The names lane keys on 'target' — the one lane that does.
            # A 'set'/'clear' record whose target is foreign shape (or
            # missing) is malformed to the lane: counted below, never
            # guessed onto a room or an item.
            rec["_line"] = line
            name_writes.append(rec)
        elif action in DEVICE_WRITE_ACTIONS or action in USER_WRITE_ACTIONS \
                or action in NAME_WRITE_ACTIONS:
            # A write record with a shape the lane cannot apply: named,
            # not folded. (O4 decision records carry 'target' with
            # ack/resolve actions — they never reach here.)
            if action in DEVICE_WRITE_ACTIONS:
                skipped["placements"] += 1
            elif action in USER_WRITE_ACTIONS:
                skipped["users"] += 1
            else:
                skipped["names"] += 1
    return device_writes, user_writes, name_writes, skipped


def room_for(point: dict, rooms: dict) -> str | None:
    """The room containing a point, or None. Half-open extents ([x0,x1)
    x [y0,y1)) — a wall point belongs to the room east/north of it,
    never to both. Determinism over cleverness."""
    x, y = point.get("x"), point.get("y")
    if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
        return None
    for room, (x0, y0, x1, y1) in rooms.items():
        if x0 <= x < x1 and y0 <= y < y1:
            return room
    return None


def _grid_aligned(point: dict, grid: float) -> bool:
    """Whether a point sits on the snap raster (tolerance: float dust)."""
    for axis in ("x", "y"):
        value = point.get(axis)
        if not isinstance(value, (int, float)):
            return False
        # A float that is a multiple of the grid within 1e-9 is on the
        # raster; anything else (a hand-edited point, a foreign writer)
        # is flagged, never silently corrected.
        if abs(value / grid - round(value / grid)) > 1e-9:
            return False
    return True


def fold_placements(seed: dict, writes: list[dict], rooms: dict,
                    grid: float) -> list[dict]:
    """Apply device writes over the seed, in sidecar order.

    Identity is the placement's UUID (Mike's ruling, 2026-12-29): a
    floor item is a ``placement_id``, not a ``device_id`` — NBIRTH
    announces the device, the human's place creates the item. place
    adds, move updates the point, config updates the config, remove
    deletes the item AND masks its write history: the journal stays
    append-only (nothing rewrites it), but a removed item's records
    never surface again — not even a late move/config against it.
    Re-placing the same ``device_id`` is a NEW item with a fresh
    version counter. Writes without a ``placement_id`` key nothing
    (legacy records are counted in the doc's notes, never guessed
    into an item). The stored record holds the POINT only; the room
    is DERIVED here, never stored twice.

    Every item carries ``inputs_used`` — the journal lines it was
    folded from, each ``{line, action, version}`` in sidecar order
    (the gate: every derived event states its inputs beside its
    outputs). ``line`` is the record's 1-based sidecar position,
    stamped by ``_fold_writes``; a hand-built writer that bypasses it
    yields ``null`` — stated as unknown, never guessed. Seed-only
    items fold from the seed doc alone: the honest empty list.
    """
    state: dict[str, dict] = {}
    for p in seed.get("placements", []):
        pid = p.get("placement_id") if isinstance(p, dict) else None
        if isinstance(pid, str) and pid.strip():
            record = dict(p)
            record["inputs_used"] = []  # seed doc, no write inputs yet
            state[pid] = record
    for w in writes:
        pid = w.get("placement_id")
        if not isinstance(pid, str) or not pid.strip():
            continue  # shapeless / legacy — keys no item, ever
        action = w["action"]
        entry = {"line": w.get("_line"), "action": action,
                 "version": w["version"]}
        if action == "place":
            point = w.get("point")
            if not isinstance(point, dict):
                continue
            state[pid] = {"placement_id": pid,
                          "device_id": w["device_id"],
                          "point": {"x": point.get("x"),
                                    "y": point.get("y")},
                          "profile_id": w.get("profile_id"),
                          "config": w.get("config"),
                          "version": w["version"],
                          "inputs_used": [entry]}
        elif action == "move":
            if pid in state and isinstance(w.get("point"), dict):
                state[pid]["point"] = {"x": w["point"].get("x"),
                                       "y": w["point"].get("y")}
                state[pid]["version"] = w["version"]
                state[pid]["inputs_used"].append(entry)
        elif action == "config":
            if pid in state and isinstance(w.get("config"), dict):
                state[pid]["config"] = w["config"]
                state[pid]["version"] = w["version"]
                state[pid]["inputs_used"].append(entry)
        elif action == "remove":
            state.pop(pid, None)
    out = []
    for pid in sorted(state):
        record = state[pid]
        record["room"] = room_for(record["point"], rooms)
        record["grid_aligned"] = _grid_aligned(record["point"], grid)
        out.append(record)
    return out


# The wire's canonical placement key order — ONE order for BOTH modes
# (m8 T1): the fold carries the seed file's key order (dict(p) keeps
# it), the store carries its column order; identical content,
# different order. Parsed JSON does not care, but one canonical order
# makes the fold/SQL agreement byte-clean instead of merely equal.
_PLACEMENT_KEY_ORDER = ("placement_id", "device_id", "point", "profile_id",
                        "config", "version", "inputs_used", "room",
                        "grid_aligned", "readings")


def _ordered_placement(record: dict) -> dict:
    """Rebuild one placement record in the canonical key order.

    Keys outside the vocabulary (a seed item's extras — ``dict(p)``
    keeps them, the store refuses them at build, by name) ride along
    LAST, in their own order. Nothing is added, dropped, or renamed.
    """
    out = {k: record[k] for k in _PLACEMENT_KEY_ORDER if k in record}
    for key, value in record.items():
        if key not in out:
            out[key] = value
    return out


def fold_users(seed: dict, writes: list[dict]) -> tuple[list[dict], list[str]]:
    """Apply user writes over the seed roster, in sidecar order.

    A rename or remove whose target is not on the roster is named in
    the returned notes, never applied blind — the edge validated SHAPE
    (O4 discipline: it records what a human decided), the fold resolves
    the ROSTER, and a record the roster cannot apply stays visible.
    """
    roster: dict[str, dict] = {
        u["username"]: dict(u) for u in seed.get("users", [])
        if isinstance(u, dict) and isinstance(u.get("username"), str)
    }
    unapplied: list[str] = []
    for w in writes:
        action, username = w["action"], w["username"]
        if action == "add":
            if username in roster:
                unapplied.append(f"add of {username!r}: already on the roster")
                continue
            roster[username] = {"username": username,
                                "level": w.get("level"),
                                "subject": w.get("subject")}
        elif action == "rename":
            new = w.get("new_username")
            if username not in roster:
                unapplied.append(f"rename of {username!r}: not on the roster")
            elif not isinstance(new, str) or not new.strip():
                unapplied.append(f"rename of {username!r}: no new username")
            elif new in roster:
                unapplied.append(f"rename of {username!r}: {new!r} already taken")
            else:
                entry = roster.pop(username)
                entry["username"] = new
                roster[new] = entry
        elif action == "remove":
            if username in roster:
                del roster[username]
            else:
                unapplied.append(f"remove of {username!r}: not on the roster")
    return list(roster.values()), unapplied


def fold_names(seed: dict, writes: list[dict]) -> tuple[dict, list[str]]:
    """Apply display-name writes over the seed, in sidecar order.

    Returns ``(names, unapplied)``. ``names`` carries the seed's own
    shape — ``{"rooms": {...}, "devices": {...}}`` — so the wire, the
    seed and the fold are one vocabulary. A ``set`` places or replaces
    the override (later writes win); a ``clear`` removes it. A write
    the fold cannot carry — a ``set`` with no usable name, a ``clear``
    of something that was never named — is named in ``unapplied``,
    never applied blind (the edge validated SHAPE and records what a
    human decided; the fold resolves, O4 discipline).

    A name is an OVERRIDE, never a rename: clearing restores the
    fallback (the layout's room label, the device's id) — the record
    stays in the journal either way, the fold just stops speaking it.
    """
    seed_names = seed.get("names")
    seed_names = seed_names if isinstance(seed_names, dict) else {}
    rooms = {k: v for k, v in (seed_names.get("rooms") or {}).items()
             if isinstance(k, str) and isinstance(v, str) and v.strip()}
    devices = {k: v for k, v in (seed_names.get("devices") or {}).items()
               if isinstance(k, str) and isinstance(v, str) and v.strip()}
    unapplied: list[str] = []
    for w in writes:
        target = w["target"]
        kind, target_id = target["kind"], target["id"]
        table = rooms if kind == "room" else devices
        label = f"{kind} {target_id!r}"
        if w["action"] == "set":
            name = w.get("name")
            if not isinstance(name, str) or not name.strip():
                unapplied.append(f"set of {label}: no name")
                continue
            table[target_id] = name.strip()
        else:  # clear
            if target_id in table:
                del table[target_id]
            else:
                unapplied.append(
                    f"clear of {label}: no display name to clear")
    return {"rooms": rooms, "devices": devices}, unapplied


def _fold_discovered(discovery_path: str | Path | None) -> tuple[list[dict], int]:
    """Fold the discovery sidecar: latest record per device wins.

    A rebirth UPDATES the device (new metrics, new stamp) — the lane
    shows the device as it most recently announced itself. Malformed
    records are counted and named in the doc's notes, never fabricated
    into devices.
    """
    devices: dict[str, dict] = {}
    malformed = 0
    if discovery_path is None:
        return [], 0
    path = Path(discovery_path)
    if not path.exists():
        return [], 0
    for line, rec in iter_jsonl(path):
        if (not isinstance(rec, dict)
                or rec.get("type") != "device_discovered"
                or not isinstance(rec.get("payload"), dict)):
            malformed += 1
            continue
        payload = rec["payload"]
        device_id = payload.get("device_id")
        metrics = payload.get("metrics")
        if not isinstance(device_id, str) or not device_id.strip() \
                or not isinstance(metrics, list):
            malformed += 1
            continue
        devices[device_id] = {
            "device_id": device_id,
            "discovered_at": rec.get("at"),
            "emitter": payload.get("emitter"),
            "line": line,
            "metrics": [m for m in metrics
                        if isinstance(m, dict) and isinstance(m.get("name"), str)],
        }
    return list(devices.values()), malformed


# Discovery's datatype vocabulary -> the profile vocabulary's primitives
# (Mike's 2026-12-29 ruling: datatype rides the discovery, the fold
# INFERS the primitive — nobody assigns a type by hand). In the PoC
# the two vocabularies coincide; this map is the seam a real Sparkplug
# bridge's datatype vocabulary (Float8, Int32, ...) maps through, and
# the only place the two can ever diverge. Mirrors the seed's
# primitives.read keys — the emitter validates against this tuple.
READ_PRIMITIVES = ("float", "int", "str", "bool", "snapshot")
INFERRED_PRIMITIVE = {p: p for p in READ_PRIMITIVES}


def _discovered_metric_objects(metrics) -> list[dict]:
    """The seam's two dialects, one language.

    The discovery fold holds metric OBJECTS (``{"name": ...}`` — what
    a canonical NBIRTH record carries); the store's live lane holds
    NAMES (strings — the bridge normalizes NBIRTH to names, and the
    hub speaks names). ``bind_metrics`` speaks the object dialect, so
    the merge normalizes here: names become ``{"name": ...}``, objects
    ride through untouched (the fold's own filter shape), anything
    else is dropped — the fold drops it too, by name. Without this the
    store mode folds names into ``metric["name"]`` and crashes on the
    first live birth (T2's first drill, found live).
    """
    out: list[dict] = []
    for m in metrics or []:
        if isinstance(m, str) and m.strip():
            out.append({"name": m.strip()})
        elif isinstance(m, dict) and isinstance(m.get("name"), str):
            out.append(m)
    return out


def bind_metrics(metrics: list[dict], profiles: list[dict]) -> dict:
    """Auto-match a device's metric names against the profile vocabulary.

    Topics are never typed: a metric binds to the FIRST profile that
    declares it (profiles are the repo's ordered vocabulary). A metric
    with no match stays unbound — named, not guessed. The device-level
    'profile' is the best match: most bound metrics; ties go to the
    earlier profile, so the same birth folds to the same binding every
    time.

    Datatypes ride the birth (Mike's ruling): a metric carrying
    ``datatype`` also carries ``inferred`` — the primitive the fold
    infers from it, or null when the datatype is absent/unknown. The
    inference does NOT create a binding: a profile still declares its
    own vocabulary, and an undeclared metric stays unbound — the wire
    just no longer leaves the operator guessing WHAT the metric is.
    Legacy births without a datatype fold exactly as before (inferred
    null, named), never retro-fitted.
    """
    by_name: dict[str, dict] = {}
    best: dict[str, int] = {}
    for profile in profiles:
        for readout in profile.get("readouts", []):
            by_name.setdefault(readout["metric"],
                               {"profile": profile["id"],
                                "primitive": readout.get("primitive"),
                                "unit": readout.get("unit"),
                                "min": readout.get("min"),
                                "max": readout.get("max")})
    bound: list[dict] = []
    unbound: list[str] = []
    for metric in metrics:
        name = metric["name"]
        datatype = metric.get("datatype")
        inferred = (INFERRED_PRIMITIVE.get(datatype)
                    if isinstance(datatype, str) else None)
        hit = by_name.get(name)
        if hit is None:
            unbound.append(name)
            bound.append({**metric, "binding": None, "inferred": inferred})
            continue
        best[hit["profile"]] = best.get(hit["profile"], 0) + 1
        bound.append({**metric, "binding": hit, "inferred": inferred})
    # The device-level binding is the best match: most bound metrics;
    # ties go to the earlier profile in the repo's order, so the same
    # birth folds to the same binding every time.
    profile_id = None
    if best:
        order = {p["id"]: i for i, p in enumerate(profiles)}
        profile_id = sorted(best, key=lambda p: (-best[p], order[p]))[0]
    return {"metrics": bound, "profile": profile_id, "unbound": unbound}


def _latest_telemetry(records: list) -> dict[tuple[str, str], dict]:
    """Latest telemetry reading per (zone, metric) — the readings lane."""
    latest: dict[tuple[str, str], dict] = {}
    for line, rec in records:
        if rec.get("type") != "telemetry_read":
            continue
        payload = rec.get("payload") or {}
        zone, metric = payload.get("zone"), payload.get("metric")
        if not isinstance(zone, str) or not isinstance(metric, str):
            continue
        key = (zone, metric)
        # The log walks in order; a later line is a later reading (the
        # log IS the timeline — no clock reads, same fold discipline as
        # everywhere else). The reading states its provenance the way
        # every derived event does — inputs_used, naming the canonical
        # log line it was folded from (the gate's opentwins pattern).
        latest[key] = {"value": payload.get("value"),
                       "ts": payload.get("ts") or rec.get("at"),
                       "zone": zone,
                       "inputs_used": [{"line": line}]}
    return latest


def read_devices(records: list, args: dict, *,
                 discovery_path: str | Path | None = None,
                 audit_path: str | Path | None = None,
                 store=None) -> dict:
    """The /v1/devices doc — discovered, placed, profiles, users, notes.

    Pure fold of (canonical records, the two sidecars, the three repo
    seeds). Placed devices carry their DERIVED room and, when the room
    matches a telemetry zone, the latest reading per bound metric —
    the live readout the side nav renders. Every derived record states
    its inputs: placed items carry the journal lines they folded
    (``inputs_used``), readings name the canonical line they came from
    (the gate's opentwins provenance). No stream configured is an
    honest empty, named in notes; nothing here fabricates a device.

    The users menu's vocabulary rides along (O7): the seed's ``levels``
    and ``bindable_subjects`` (the UI's dropdowns fill from the wire,
    never from a hand-copied seed) and ``users_version`` — the doc's
    count of user writes, mirroring the gateway's version fold so the
    UI's ``base_version`` and the edge's agree on every number.

    Display names ride along the same way: ``names`` (the fold's
    rooms/devices overrides) and ``names_version`` — one counter over
    the whole doc, mirroring the gateway's count. A name is an
    override: the wire carries the overrides, the UI resolves
    ``display_name ?? fallback`` and never re-derives anything else.

    ``store`` (m8 T1) is the SQLite live projection — duck-typed: only
    ``read_state()`` is ever called. Given it, the write lanes (placed,
    roster, names) and the discovered pool come from there instead of
    the sidecar fold; EVERYTHING ELSE IS IDENTICAL — the repo seeds
    still ride the wire (profiles and the user-menu vocabulary are
    config, never state: the store never carries them), the readings
    still fold from the canonical log, and the assembly below is one
    path for both modes, so the two docs agree field for field. The
    twin never imports the store package — the stack injects the
    object; without it the doc folds the sidecars, exactly as before.
    """
    profiles_doc = load_profiles(args.get("profiles_path"))
    placements_doc = load_placements(args.get("placements_path"))
    users_doc = load_users(args.get("users_path"))
    names_doc = load_names(args.get("names_path"))

    rooms = placements_doc["rooms"]
    grid = placements_doc["snap_grid_m"]

    if store is not None:
        # SQL mode (m8 T1): the STATE comes from the projection; the
        # config (profiles, rooms extents, snap grid, the user-menu
        # vocabulary) still comes from the repo seeds — config is
        # never state, and the store never carries it.
        st = store.read_state()
        placed_raw = st["placements"]
        roster = st["users"]
        unapplied_users = st["unapplied_users"]
        names = st["names"]
        unapplied_names = st["unapplied_names"]
        discovered_raw = st["discovered"]
        malformed = st["discovered_malformed"]
        skipped = st["sidecar_skipped"]
        users_version = st["users_version"]
        names_version = st["names_version"]
        # The discovered lane's notes speak the STORE's memory of its
        # build-time source — a projection never guesses. Never stamped
        # (hand-built store): the runtime arg is all there is. "" =
        # built without a discovery lane: honestly unconfigured.
        if st["source_discovery"] is None:
            disc_source = discovery_path
        else:
            disc_source = st["source_discovery"] or None
    else:
        device_writes, user_writes, name_writes, skipped = \
            _fold_writes(audit_path)
        placed_raw = fold_placements(placements_doc, device_writes,
                                     rooms, grid)
        roster, unapplied_users = fold_users(users_doc, user_writes)
        names, unapplied_names = fold_names(names_doc, name_writes)
        discovered_raw, malformed = _fold_discovered(discovery_path)
        disc_source = discovery_path
        # users_version mirrors the gateway's _sidecar_versions users
        # count (the max of USER_VERSION_DEFAULT and every folded user
        # record's version — the same shape filter _fold_writes already
        # applied), so the write body's base_version comes from the doc
        # and the edge agrees on every number. names_version does the
        # same for the display-names doc — ONE counter over the whole
        # doc (a name write on any room or device advances it), same
        # mirror discipline.
        users_version = max([USER_VERSION_DEFAULT]
                            + [w["version"] for w in user_writes])
        names_version = max([NAMES_VERSION_DEFAULT]
                            + [w["version"] for w in name_writes])

    profile_list = profiles_doc["profiles"]
    # T2: the lifecycle lane's verdict rides the discovered rows. SQL
    # mode carries it from the store (the bridge's births/deaths and
    # latest readings); fold mode answers honestly "unknown"/null/{} —
    # the read-only edge models no lifecycle today (flag #8b's premise,
    # discharged by the broker lane). Identical fields in BOTH modes:
    # the doc never drifts by mode, and the UI never branches on one.
    live_readings = st["readings"] if store is not None else {}
    discovered = []
    for device in sorted(discovered_raw,
                         key=lambda d: (d.get("discovered_at") or "",
                                        d["device_id"])):
        binding = bind_metrics(_discovered_metric_objects(
            device["metrics"]), profile_list)
        discovered.append({"device_id": device["device_id"],
                           "discovered_at": device["discovered_at"],
                           "emitter": device["emitter"],
                           "metrics": binding["metrics"],
                           "profile": binding["profile"],
                           "unbound": binding["unbound"],
                           # T5's template binding (additive): the
                           # store carries the bridge's validated
                           # template_id, or null — pre-T5 devices and
                           # hintless births never claim a template.
                           # Fold-mode records carry no such key:
                           # .get() answers the honest null there too.
                           # Identical fields in BOTH modes, as above.
                           "template_id": device.get("template_id"),
                           # The bridge's verdict: online/offline, or
                           # "unknown" for a device no wire has ever
                           # announced (a historical import — the store
                           # never guesses "offline").
                           "state": device.get("state") or "unknown",
                           "last_seen": device.get("last_seen"),
                           "readings": (live_readings.get(
                               device["device_id"]) or {})})

    # Live readings: a placed device's room joins the telemetry zone;
    # each bound metric name joins the metric. A device in no room, or
    # with no readings for its metrics, answers honestly null — a
    # missing reading is not a zero. Each reading carries inputs_used —
    # the canonical log line it was folded from (provenance for the
    # reasoning agent, beside its output).
    telemetry = _latest_telemetry(records)
    profile_metrics = {p["id"]: [r["metric"] for r in p.get("readouts", [])]
                       for p in profile_list}
    for record in placed_raw:
        # Derivation rides ONE path for both modes: fold_placements
        # already derived these in fold mode — re-deriving is
        # idempotent (pure functions over the same point and rooms),
        # and the store's records arrive bare. The room is never
        # stored twice: the point is the fact, the room is derived.
        record["room"] = room_for(record["point"], rooms)
        record["grid_aligned"] = _grid_aligned(record["point"], grid)
        readings = {}
        room = record["room"]
        if room is not None:
            for metric in profile_metrics.get(record.get("profile_id"), []):
                hit = telemetry.get((room, metric))
                if hit is not None:
                    readings[metric] = {k: hit[k]
                                        for k in ("value", "ts",
                                                  "inputs_used")}
        record["readings"] = readings

    placed = [_ordered_placement(record) for record in placed_raw]

    notes = {
        "writes": "placements, users and display names fold over the repo "
                  "seeds from the gateway's audit sidecar; the twin never "
                  "writes, and the canonical log is untouched by any of it",
    }
    if disc_source is None:
        if discovered:
            # Store mode, built without a discovery lane: every row here
            # is a LIVE birth the bridge recorded — the note must not
            # claim "no births have been seen" while they ride the same
            # doc (T2: the first real corpus caught this lie).
            notes["discovered"] = (f"{len(discovered)} device(s) in the "
                                   "live store — the bridge's NBIRTH lane "
                                   "(no discovery log folded at build)")
        else:
            notes["discovered"] = ("no discovery log configured — start "
                                   "m4-api with --discovery-log; no births "
                                   "have been seen, which is not the same "
                                   "as no devices")
    else:
        notes["discovered"] = (f"{len(discovered)} device(s) folded from "
                               f"{disc_source}")
    if malformed:
        notes["discovered_skipped"] = malformed
    if unapplied_users:
        notes["users_unapplied"] = unapplied_users
    if unapplied_names:
        notes["names_unapplied"] = unapplied_names
    if any(skipped.values()):
        notes["sidecar_skipped"] = {k: v for k, v in skipped.items() if v}

    # The users-menu vocabulary rides the doc (O7): levels and bindable
    # subjects are the seed's declared options, so the UI fills its
    # dropdowns from the wire — never by copying the seed by hand (two
    # vocabularies, two sources of truth, guaranteed drift).
    # (users_version/names_version mirror the gateway's counts — they
    # are computed alongside the state they count, in the branch above.)
    return {
        "devices": {
            "discovered": discovered,
            "placed": placed,
            "profiles": profile_list,
            "users": roster,
            "notifications": users_doc.get("notifications"),
            "levels": users_doc["levels"],
            "bindable_subjects": users_doc.get("bindable_subjects"),
            "users_version": users_version,
            "names": names,
            "names_version": names_version,
            "snap_grid_m": placements_doc["snap_grid_m"],
            "notes": notes,
        },
    }


# ---------------------------------------------------------------------------
# the emitter — plant-side, NBIRTH-shaped, append-only
# ---------------------------------------------------------------------------
def _next_birth_id(path: Path) -> str:
    """The next collision-free NBIRTH id: max existing + 1 (the
    next_sidecar_id pattern, over this sidecar's own event_id field)."""
    best = 0
    if path.exists():
        for _, rec in iter_jsonl(path):
            fid = rec.get("event_id") if isinstance(rec, dict) else None
            if isinstance(fid, str) and fid.startswith("NBIRTH-"):
                try:
                    best = max(best, int(fid[len("NBIRTH-"):]))
                except ValueError:
                    continue
    return f"NBIRTH-{best + 1:06d}"


def _parse_metric_spec(spec: str) -> tuple[str, str | None]:
    """One --metric argument: 'temp_c' or 'temp_c:float'.

    The datatype is optional (legacy births carry names only) and must
    be a primitive read type — the vocabulary the fold infers from.
    The topic derives from the NAME alone: a datatype is payload
    knowledge, not topic material (Sparkplug's own convention).
    """
    name, sep, datatype = spec.partition(":")
    name = name.strip()
    if not name:
        raise DevicesError(f"metric names must be non-empty strings — "
                           f"got {spec!r}")
    if not sep:
        return name, None
    datatype = datatype.strip()
    if datatype not in READ_PRIMITIVES:
        raise DevicesError(
            f"--metric datatype {datatype!r} is not a primitive read "
            f"type — one of: {', '.join(READ_PRIMITIVES)} (the datatype "
            f"rides the birth so the fold can infer the primitive; a "
            f"type nobody infers from is not a datatype)")
    return name, datatype


def emit_birth(out: str | Path, device_id: str, metrics: list[str], *,
               at: str | None = None,
               emitter: str = "m4-devices") -> dict:
    """Append ONE device_discovered record; return what was written.

    Topics are derived from the metric names — nobody types a topic,
    not here, not in the UI. The derived shape (nbirth/<device>/<metric>)
    is a PLACEHOLDER convention: a real Sparkplug bridge would produce
    real spBv1.0/... topics, and this doc's consumer binds by metric
    NAME, never by topic, so the convention can be replaced without
    touching the fold.

    A metric may carry its datatype ('temp_c:float', Mike's 2026-12-29
    ruling): the birth records it, the fold infers the primitive from
    it — the type is the discovery's to state, never a user's to
    assign. Bare names fold as before (no datatype, inferred null).
    """
    path = Path(out)
    if not device_id or not device_id.strip():
        raise DevicesError("device_id must be a non-empty string")
    if not metrics:
        raise DevicesError("a birth needs at least one metric name")
    parsed: list[tuple[str, str | None]] = []
    for m in metrics:
        if not isinstance(m, str):
            raise DevicesError(f"metric names must be non-empty strings — "
                               f"got {m!r}")
        parsed.append(_parse_metric_spec(m))
    stamp = at or datetime.now(timezone.utc).isoformat()
    try:
        datetime.fromisoformat(stamp)
    except (TypeError, ValueError) as exc:
        raise DevicesError(f"--at is not a parseable ISO-8601 timestamp: "
                           f"{stamp!r}") from exc
    device = device_id.strip()
    record = {
        "event_id": _next_birth_id(path),
        "type": "device_discovered",
        "at": stamp,
        "payload": {
            "device_id": device,
            "metrics": [{"name": name,
                         "topic": f"nbirth/{device.lower()}/{name}",
                         **({"datatype": datatype} if datatype else {})}
                        for name, datatype in parsed],
            "emitter": emitter,
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m4-devices",
        description="The device lane's plant side: append NBIRTH-shaped "
                    "discovery records to a sidecar the twin reads via "
                    "--discovery-log. Append-only; the canonical log is "
                    "never touched.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("emit", help="append one device_discovered record")
    p.add_argument("--out", required=True, help="discovery sidecar to append to")
    p.add_argument("--device", required=True, help="device id (e.g. TMP-01)")
    p.add_argument("--metric", action="append", required=True,
                   help="metric name, optionally with its datatype "
                        "(temp_c:float — repeatable). Topics derive from "
                        "the name; the datatype rides the birth so the "
                        "fold infers the primitive — nobody assigns one "
                        "by hand.")
    p.add_argument("--at", default=None,
                   help="ISO-8601 stamp (default: now; pinned in tests)")
    args = parser.parse_args(argv)

    try:
        record = emit_birth(args.out, args.device, args.metric, at=args.at)
        print(json.dumps(record, indent=2, sort_keys=True))
        return 0
    except DevicesError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2


__all__ = [
    "DevicesError", "DEVICE_WRITE_ACTIONS", "USER_WRITE_ACTIONS",
    "NAME_WRITE_ACTIONS", "NAME_TARGET_KINDS",
    "READ_PRIMITIVES", "INFERRED_PRIMITIVE",
    "load_profiles", "load_placements", "load_users", "load_names",
    "room_for", "fold_placements", "fold_users", "fold_names",
    "bind_metrics", "read_devices", "emit_birth", "main",
]
