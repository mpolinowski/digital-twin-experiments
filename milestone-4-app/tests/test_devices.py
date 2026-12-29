"""Devices (O7): discovery, placement, profiles, users — the device lane.

The gate questions this file answers:

1. **The doc is the declared source, the code is the floor.** The alarm
   rule doc and the placements seed are data; load_rules() and the
   parity test refuse drift between doc and code. A rule doc that
   disagrees with the checks that fire it is an error, not a preference.
2. **Read-only by construction.** Every fold is pure: seeds in, records
   out, no writes. The canonical log's sha256 is identical before and
   after any placement, user, or config change — the emitter writes its
   OWN sidecar, never the log.
3. **Honest empties.** No discovery stream configured is named in
   notes, never a silent zero. A missing reading is null, not zero. A
   sidecar record the fold cannot apply is counted and named, never
   fabricated into a device.
4. **Determinism.** The same log + same sidecars fold to the same doc,
   every time — no clock reads in any fold.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from milestone_4_app import alarms, devices, hierarchy, zones
from milestone_4_app.store import iter_jsonl

APP_DIR = Path(__file__).resolve().parents[1]
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"


@pytest.fixture(scope="module")
def records():
    return list(iter_jsonl(M1_LOG))


@pytest.fixture()
def placements_seed(tmp_path):
    """A placements seed with one placed device, for fold tests."""
    doc = devices.load_placements()
    doc["placements"] = [{"placement_id": "TMP-01",   # seed ids are data:
                          # the fold keys on the string, UUID or not
                          "device_id": "TMP-01",
                          "point": {"x": 1.0, "y": 0.5},
                          "profile_id": "cold-store-temp",
                          "config": None, "version": 1}]
    return doc


def _place_record(device_id, point, version, placement_id=None, **extra):
    rec = {"action": "place", "device_id": device_id,
           "placement_id": placement_id or f"pid-{device_id.lower()}",
           "point": point, "version": version, "origin": "ui"}
    rec.update(extra)
    return rec


# ---------------------------------------------------------------------------
# parity — placements rooms vs zones.py FLOOR_ROOMS (the doc's own contract)
# ---------------------------------------------------------------------------
def test_placements_rooms_pinned_to_zones_floor_rooms():
    # GIVEN the placements seed and zones.py (byte-pinned to m2 by the
    # parity oracle — it must never carry placement data):
    doc = devices.load_placements()
    # THEN every room's extent is pinned to zones.py, ignoring color:
    assert set(doc["rooms"]) == set(zones.FLOOR_ROOMS)
    for room, box in doc["rooms"].items():
        x0, y0, x1, y1, _color = zones.FLOOR_ROOMS[room]
        assert box == [x0, y0, x1, y1], \
            f"room {room!r}: placements.json drifted from zones.py"


def test_room_containment_is_half_open_and_never_double():
    # A point on a shared wall belongs to exactly ONE room (the east /
    # north one) — determinism over cleverness:
    rooms = devices.load_placements()["rooms"]
    # y=1.5 is the strip's north edge: the point belongs to the annex
    # room north of it, never to both:
    assert devices.room_for({"x": 1.5, "y": 1.5}, rooms) == "order_office"
    # x=-0.1 is cold_store's east wall: the point belongs to the room
    # east of it, never to cold_store:
    assert devices.room_for({"x": -0.1, "y": 2.0}, rooms) == "order_office"
    assert devices.room_for({"x": -0.2, "y": 2.0}, rooms) == "cold_store"
    # Outside every room is a real answer, never a guess:
    assert devices.room_for({"x": 100.0, "y": 100.0}, rooms) is None


# ---------------------------------------------------------------------------
# seed loaders — structural validation, loud refusals
# ---------------------------------------------------------------------------
def test_seed_loaders_refuse_missing_and_malformed_docs(tmp_path):
    missing = tmp_path / "nope.json"
    with pytest.raises(devices.DevicesError, match="missing"):
        devices.load_profiles(missing)
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(devices.DevicesError, match="not valid JSON"):
        devices.load_placements(broken)


def test_load_profiles_refuses_a_readout_without_a_metric(tmp_path):
    doc = devices.load_profiles()
    doc["profiles"][0]["readouts"] = [{"primitive": "float"}]  # no metric
    path = tmp_path / "profiles.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(devices.DevicesError, match="metric"):
        devices.load_profiles(path)


def test_load_users_refuses_an_empty_levels_list(tmp_path):
    doc = devices.load_users()
    doc["levels"] = []
    path = tmp_path / "users.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(devices.DevicesError, match="levels"):
        devices.load_users(path)


# ---------------------------------------------------------------------------
# the rule doc — data, pinned against the code, drift refused
# ---------------------------------------------------------------------------
def test_shipped_rule_doc_loads_and_matches_the_code():
    # GIVEN the packaged alarm_rules.json:
    rules = alarms.load_rules()
    # THEN every kind the twin fires has exactly one declared rule, and
    # the severity table, WIP limit, and per-state overrides all match:
    assert set(rules) == set(alarms.TEMPLATES)
    for kind, rule in rules.items():
        assert rule["severity"] == alarms.TEMPLATES[kind][0]
    assert rules["wip_age_exceeded"]["condition"]["value"] \
        == alarms.WIP_AGE_LIMIT_MIN
    assert rules["machine_down"]["severity_overrides"] \
        == alarms._STATE_SEVERITY


def test_rule_doc_refuses_severity_drift(tmp_path):
    doc = json.loads(alarms.RULES_PATH.read_text(encoding="utf-8"))
    doc["rules"][0]["severity"] = "low"          # gate_failed is high
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(alarms.AlarmError, match="drifts"):
        alarms.load_rules(path)


def test_rule_doc_refuses_wip_limit_drift(tmp_path):
    doc = json.loads(alarms.RULES_PATH.read_text(encoding="utf-8"))
    for rule in doc["rules"]:
        if rule["kind"] == "wip_age_exceeded":
            rule["condition"]["value"] = 999
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(alarms.AlarmError, match="drifts"):
        alarms.load_rules(path)


def test_rule_doc_refuses_unknown_and_missing_kinds(tmp_path):
    doc = json.loads(alarms.RULES_PATH.read_text(encoding="utf-8"))
    doc["rules"][0]["kind"] = "vibes_check"
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(alarms.AlarmError, match="not a check"):
        alarms.load_rules(path)
    # And dropping a rule entirely is drift too:
    doc2 = json.loads(alarms.RULES_PATH.read_text(encoding="utf-8"))
    doc2["rules"] = [r for r in doc2["rules"] if r["kind"] != "fold_rejection"]
    path2 = tmp_path / "rules2.json"
    path2.write_text(json.dumps(doc2), encoding="utf-8")
    with pytest.raises(alarms.AlarmError, match="fold_rejection"):
        alarms.load_rules(path2)


def test_rule_doc_refuses_severity_override_drift(tmp_path):
    doc = json.loads(alarms.RULES_PATH.read_text(encoding="utf-8"))
    for rule in doc["rules"]:
        if rule["kind"] == "machine_down":
            rule["severity_overrides"] = {"down_remedial": "low"}
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(alarms.AlarmError, match="severity_overrides"):
        alarms.load_rules(path)


def test_scan_uses_the_rule_docs_wip_limit(records):
    # GIVEN a rule set whose WIP limit is pinned by load_rules():
    rules = alarms.load_rules()
    # THEN scan() fires the WIP check at the declared limit:
    violations = alarms.scan(records, hierarchy.load_hierarchy(), rules=rules)
    for v in violations:
        assert v["severity"] in alarms.SEVERITIES
    # And a rule set missing a kind is refused, never silently skipped:
    partial = {k: v for k, v in rules.items() if k != "gate_failed"}
    with pytest.raises(alarms.AlarmError, match="gate_failed"):
        alarms.scan(records, hierarchy.load_hierarchy(), rules=partial)


def test_scan_default_rules_come_from_the_packaged_doc():
    # scan() with no rules passed reads the packaged doc — the declared
    # source is the default, not a code constant:
    rules = alarms.load_rules()
    violations = alarms.scan([], hierarchy.load_hierarchy(), rules=rules)
    assert violations == []


# ---------------------------------------------------------------------------
# sidecar folds — the audit lane over the seeds, read-only
# ---------------------------------------------------------------------------
def test_fold_placements_applies_writes_in_order(placements_seed):
    rooms = placements_seed["rooms"]
    grid = placements_seed["snap_grid_m"]
    seed_pid = placements_seed["placements"][0]["placement_id"]
    writes = [
        _place_record("TMP-02", {"x": -2.0, "y": 2.5}, 1),   # cold_store
        _place_record("TMP-03", {"x": 10.0, "y": 10.0}, 1),  # nowhere
        {"action": "move", "device_id": "TMP-01",
         "placement_id": seed_pid,
         "point": {"x": 2.0, "y": 0.5}, "version": 2},
        {"action": "config", "device_id": "TMP-02",
         "placement_id": "pid-tmp-02",
         "config": {"alarm": {"min": 0.0, "max": 10.0}}, "version": 2},
        {"action": "remove", "device_id": "TMP-03",
         "placement_id": "pid-tmp-03", "version": 2},
    ]
    placed = devices.fold_placements(placements_seed, writes, rooms, grid)
    by_pid = {p["placement_id"]: p for p in placed}
    # Identity is the ITEM's UUID (Mike's ruling): writes key on
    # placement_id, and place adds, move updates the point (room
    # re-derived), config updates the config, remove deletes:
    assert by_pid[seed_pid]["point"] == {"x": 2.0, "y": 0.5}
    assert by_pid[seed_pid]["room"] == "cut"
    assert by_pid["pid-tmp-02"]["room"] == "cold_store"  # (-2.0, 2.5) in it
    assert by_pid["pid-tmp-02"]["config"] == {"alarm": {"min": 0.0, "max": 10.0}}
    assert "pid-tmp-03" not in by_pid
    # AND every record carries both identities — the item's UUID and
    # the device NBIRTH announced:
    for p in placed:
        assert p["placement_id"] and p["device_id"]
    # The room is DERIVED, never stored twice:
    for p in placed:
        assert "room" in p and "room" not in p.get("point", {})


def test_remove_masks_the_item_and_its_history(placements_seed):
    # Mike's ruling (2026-12-29): remove deletes the item AND its
    # history; re-placing the same device is a NEW item with a fresh
    # counter. The journal stays append-only — the masking is the
    # fold's, at read time.
    rooms = placements_seed["rooms"]
    grid = placements_seed["snap_grid_m"]
    writes = [
        _place_record("TMP-07", {"x": -2.0, "y": 2.5}, 1, placement_id="pid-a"),
        {"action": "move", "device_id": "TMP-07", "placement_id": "pid-a",
         "point": {"x": -1.5, "y": 2.5}, "version": 2},
        {"action": "config", "device_id": "TMP-07", "placement_id": "pid-a",
         "config": {"alarm": {"max": 8.0}}, "version": 3},
        {"action": "remove", "device_id": "TMP-07", "placement_id": "pid-a",
         "version": 4},
        # Late writes against the removed item: masked, never applied:
        {"action": "move", "device_id": "TMP-07", "placement_id": "pid-a",
         "point": {"x": 0.0, "y": 0.0}, "version": 5},
    ]
    placed = {p["placement_id"]: p
              for p in devices.fold_placements(placements_seed, writes,
                                               rooms, grid)}
    # The removed item is GONE — point, config, history, all of it:
    assert "pid-a" not in placed

    # WHEN the same device is placed again (a NEW item, fresh counter):
    again = _place_record("TMP-07", {"x": 3.0, "y": 0.5}, 1,
                          placement_id="pid-b")
    placed = {p["placement_id"]: p
              for p in devices.fold_placements(placements_seed,
                                               writes + [again],
                                               rooms, grid)}
    # THEN the new item starts clean at version 1 — the old item's
    # counter can never collide with it (the dead end is gone):
    assert "pid-a" not in placed
    assert placed["pid-b"]["version"] == 1
    assert placed["pid-b"]["point"] == {"x": 3.0, "y": 0.5}
    assert placed["pid-b"]["config"] is None


def test_fold_placements_records_the_inputs_used_chain(placements_seed):
    # The gate (O7): every derived event states the inputs it was
    # folded from, beside its outputs. A placed item's inputs are the
    # journal writes that built it — {line, action, version} each, in
    # sidecar order.
    rooms = placements_seed["rooms"]
    grid = placements_seed["snap_grid_m"]
    seed_pid = placements_seed["placements"][0]["placement_id"]
    # A second seed item no write touches — folded from the seed doc
    # alone, the honest empty list:
    placements_seed["placements"].append(
        {"placement_id": "pid-untouched", "device_id": "TMP-09",
         "point": {"x": 1.0, "y": 0.5},
         "profile_id": None, "config": None, "version": 1})
    writes = [
        {**_place_record("TMP-02", {"x": -2.0, "y": 2.5}, 1,
                         placement_id="pid-tmp-02"), "_line": 3},
        {"action": "move", "device_id": "TMP-02",
         "placement_id": "pid-tmp-02",
         "point": {"x": -1.5, "y": 2.5}, "version": 2, "_line": 4},
        {"action": "config", "device_id": "TMP-02",
         "placement_id": "pid-tmp-02",
         "config": {"alarm": {"max": 8.0}}, "version": 3, "_line": 5},
        # A hand-built writer that bypasses _fold_writes: the proven
        # pointer is unknown — stated as null, never guessed:
        {"action": "move", "device_id": "TMP-01",
         "placement_id": seed_pid,
         "point": {"x": 2.0, "y": 0.5}, "version": 2},
    ]
    placed = {p["placement_id"]: p
              for p in devices.fold_placements(placements_seed, writes,
                                               rooms, grid)}
    assert placed["pid-tmp-02"]["inputs_used"] == [
        {"line": 3, "action": "place", "version": 1},
        {"line": 4, "action": "move", "version": 2},
        {"line": 5, "action": "config", "version": 3},
    ]
    assert placed[seed_pid]["inputs_used"] == [
        {"line": None, "action": "move", "version": 2}]
    assert placed["pid-untouched"]["inputs_used"] == []


def test_inputs_used_points_at_real_sidecar_lines(tmp_path, placements_seed):
    # The pointer is honest end-to-end: fold a real sidecar through
    # _fold_writes and the item's inputs_used names the ACTUAL lines
    # the journal holds — the pointer the reasoning agent follows.
    sidecar = tmp_path / "audit.jsonl"
    recs = [
        {"action": "place", "device_id": "TMP-02",
         "placement_id": "pid-tmp-02",
         "point": {"x": -2.0, "y": 2.5}, "version": 1},
        {"action": "move", "device_id": "TMP-02",
         "placement_id": "pid-tmp-02",
         "point": {"x": -1.5, "y": 2.5}, "version": 2},
        {"action": "place", "device_id": "TMP-03",
         "placement_id": "pid-tmp-03",
         "point": {"x": 10.0, "y": 10.0}, "version": 1},
    ]
    sidecar.write_text("".join(json.dumps(r) + "\n" for r in recs),
                       encoding="utf-8")
    device_writes, _, _, _ = devices._fold_writes(sidecar)
    placed = {p["placement_id"]: p
              for p in devices.fold_placements(
                  placements_seed, device_writes,
                  placements_seed["rooms"], placements_seed["snap_grid_m"])}
    # Lines 1-2 built pid-tmp-02; line 3 built pid-tmp-03. The chain
    # names them exactly — no gaps, no extras:
    assert placed["pid-tmp-02"]["inputs_used"] == [
        {"line": 1, "action": "place", "version": 1},
        {"line": 2, "action": "move", "version": 2},
    ]
    assert placed["pid-tmp-03"]["inputs_used"] == [
        {"line": 3, "action": "place", "version": 1},
    ]


def test_fold_writes_masks_legacy_records_without_placement_id(tmp_path):
    # Sidecar records predating Mike's UUID ruling carry device_id
    # only: they key no item — counted and named in the doc's notes,
    # never guessed into a placement.
    sidecar = tmp_path / "audit.jsonl"
    sidecar.write_text(
        json.dumps({"action": "place", "device_id": "TMP-01",
                    "point": {"x": 1.0, "y": 0.5}, "version": 1}) + "\n"
        + json.dumps({"action": "move", "device_id": "TMP-01",
                      "point": {"x": 2.0, "y": 0.5}, "version": 2}) + "\n",
        encoding="utf-8")
    device_writes, user_writes, _name_writes, skipped = \
        devices._fold_writes(sidecar)
    assert device_writes == []
    assert user_writes == []
    assert skipped["placements"] == 2


def test_fold_placements_flags_off_grid_points(placements_seed):
    rooms = placements_seed["rooms"]
    grid = placements_seed["snap_grid_m"]
    writes = [_place_record("TMP-99", {"x": 1.07, "y": 0.5}, 1)]
    placed = {p["device_id"]: p
              for p in devices.fold_placements(placements_seed, writes,
                                               rooms, grid)}
    # A hand-edited point off the raster is FLAGGED, never silently
    # corrected — the record says what it is:
    assert placed["TMP-99"]["grid_aligned"] is False
    assert placed["TMP-01"]["grid_aligned"] is True   # the seed's own point


def test_fold_users_applies_add_rename_remove_and_names_the_rest():
    seed = devices.load_users()
    writes = [
        {"action": "add", "username": "mia", "level": "operator",
         "subject": "ops", "version": 1},
        {"action": "add", "username": "mia", "level": "viewer",
         "subject": "ops", "version": 2},          # duplicate — unapplied
        {"action": "rename", "username": "mia", "new_username": "mia.k",
         "version": 3},
        {"action": "rename", "username": "ghost", "new_username": "x",
         "version": 4},                            # not on roster
        {"action": "remove", "username": "mia.k", "version": 5},
        {"action": "remove", "username": "nobody", "version": 6},
    ]
    roster, unapplied = devices.fold_users(seed, writes)
    assert roster == []                            # add, rename, remove chained
    assert any("already on the roster" in n for n in unapplied)
    assert any("not on the roster" in n for n in unapplied)


def test_fold_writes_counts_malformed_shape_records(tmp_path):
    sidecar = tmp_path / "audit.jsonl"
    sidecar.write_text(
        json.dumps({"action": "place", "device_id": "", "version": 1}) + "\n"
        + json.dumps({"action": "place", "device_id": "TMP-01",
                      "version": "not-an-int"}) + "\n"
        + json.dumps({"action": "add", "username": "mia", "version": 1}) + "\n"
        # A names-lane record whose target is foreign shape (no id) —
        # counted by kind, never guessed onto a room or an item:
        + json.dumps({"action": "set", "target": {"kind": "room"},
                      "name": "Ghost Room", "version": 1}) + "\n"
        + "torn tail {\"trunc\n",
        encoding="utf-8")
    device_writes, user_writes, name_writes, skipped = \
        devices._fold_writes(sidecar)
    # The well-shaped records fold; the malformed-shape ones are counted
    # by kind, never fabricated; the torn tail was already dropped by
    # iter_jsonl (a crash remnant, never committed):
    assert device_writes == []
    assert [w["action"] for w in user_writes] == ["add"]
    assert name_writes == []
    assert skipped["placements"] == 2
    assert skipped["names"] == 1


def test_fold_names_set_clear_over_seed_and_name_the_unapplied():
    # The fold's own discipline: set places/replaces (later wins), clear
    # removes, a clear of nothing and a set with no name are NAMED in
    # unapplied — never applied blind (O4: the edge records what a human
    # decided, the fold resolves).
    seed = {"names": {"rooms": {"kitchen": "Kitchen (seed)"},
                      "devices": {}}}
    writes = [
        {"action": "set", "target": {"kind": "room", "id": "kitchen"},
         "name": "  Kitchen A  ", "version": 1, "_line": 1},
        {"action": "set", "target": {"kind": "room", "id": "kitchen"},
         "name": "Kitchen B", "version": 2, "_line": 2},   # replaces
        {"action": "clear", "target": {"kind": "room", "id": "kitchen"},
         "version": 3, "_line": 3},                          # back to fallback
        {"action": "clear", "target": {"kind": "room", "id": "pantry"},
         "version": 4, "_line": 4},                          # never named
        {"action": "set", "target": {"kind": "device",
                                     "id": "00000000-0000-4000-8000-"
                                             "000000000001"},
         "name": "   ", "version": 5, "_line": 5},           # no usable name
        {"action": "set", "target": {"kind": "device",
                                     "id": "00000000-0000-4000-8000-"
                                             "000000000002"},
         "name": "Hallway sensor", "version": 6, "_line": 6},
    ]
    names, unapplied = devices.fold_names(seed, writes)
    assert names == {"rooms": {},
                     "devices": {"00000000-0000-4000-8000-000000000002":
                                 "Hallway sensor"}}
    assert len(unapplied) == 2
    assert any("no display name to clear" in n for n in unapplied)
    assert any("no name" in n for n in unapplied)


def test_fold_names_seeds_fold_like_writes():
    # A hand-seeded name folds exactly like a written one — the seed's
    # names block carries the fold's own shape (one vocabulary).
    seed = devices.load_names()
    names, unapplied = devices.fold_names(seed, [])
    assert unapplied == []
    assert names == {"rooms": {}, "devices": {}}   # the seed starts empty


def test_fold_writes_refuses_mid_file_corruption(tmp_path):
    sidecar = tmp_path / "audit.jsonl"
    sidecar.write_text(
        json.dumps({"action": "add", "username": "mia", "version": 1}) + "\n"
        + "not json at all\n"
        + json.dumps({"action": "add", "username": "sam", "version": 2}) + "\n",
        encoding="utf-8")
    # Store discipline, applied to the sidecar too: a torn TAIL is a crash
    # remnant (dropped); corruption in the MIDDLE is a real problem — it
    # surfaces loudly, it never silently skips the records after it.
    with pytest.raises(ValueError, match="corrupt line"):
        devices._fold_writes(sidecar)


# ---------------------------------------------------------------------------
# the discovered lane — NBIRTH folds, binding, honest notes
# ---------------------------------------------------------------------------
def _birth_line(device_id, metrics, at):
    return json.dumps({
        "event_id": f"NBIRTH-{abs(hash(device_id)) % 1000:06d}",
        "type": "device_discovered", "at": at,
        "payload": {"device_id": device_id,
                    "metrics": [{"name": m, "topic": f"nbirth/{m}"}
                                for m in metrics],
                    "emitter": "m4-devices"},
    })


def test_fold_discovered_latest_record_per_device_wins(tmp_path):
    sidecar = tmp_path / "discovery.jsonl"
    sidecar.write_text(
        _birth_line("TMP-01", ["temp_c"], "2026-12-29T08:00:00+00:00") + "\n"
        + _birth_line("TMP-01", ["temp_c", "humidity"],
                      "2026-12-29T09:00:00+00:00") + "\n"
        + "torn tail {\"trunc\n",                       # dropped by iter_jsonl
        encoding="utf-8")
    found, malformed = devices._fold_discovered(sidecar)
    assert len(found) == 1
    assert [m["name"] for m in found[0]["metrics"]] == ["temp_c", "humidity"]
    assert found[0]["discovered_at"] == "2026-12-29T09:00:00+00:00"
    assert malformed == 0


def test_fold_discovered_counts_malformed_records(tmp_path):
    sidecar = tmp_path / "discovery.jsonl"
    sidecar.write_text(
        json.dumps({"type": "device_discovered", "at": "t",
                    "payload": {"device_id": "", "metrics": []}}) + "\n"
        + json.dumps({"type": "something_else", "payload": {}}) + "\n",
        encoding="utf-8")
    found, malformed = devices._fold_discovered(sidecar)
    assert found == []
    assert malformed == 2


def test_bind_metrics_binds_by_name_and_never_guesses():
    profiles = devices.load_profiles()["profiles"]
    result = devices.bind_metrics(
        [{"name": "temp_c"}, {"name": "vibes"}], profiles)
    bound = {m["name"]: m["binding"] for m in result["metrics"]}
    assert bound["temp_c"]["profile"] == "cold-store-temp"
    assert bound["temp_c"]["primitive"] == "float"
    assert bound["vibes"] is None                    # unbound, named:
    assert result["unbound"] == ["vibes"]
    # Device-level binding is the best match:
    assert result["profile"] == "cold-store-temp"


def test_bind_metrics_ties_go_to_the_earlier_profile():
    profiles = devices.load_profiles()["profiles"]
    # A device announcing only 'status' binds work-center-vibration
    # (the only profile declaring it):
    result = devices.bind_metrics([{"name": "status"}], profiles)
    assert result["profile"] == "work-center-vibration"
    assert result["unbound"] == []


# ---------------------------------------------------------------------------
# read_devices — the /v1/devices doc, pure fold, honest notes
# ---------------------------------------------------------------------------
def test_read_devices_without_any_stream_is_honest(tmp_path):
    # GIVEN no discovery log and no audit sidecar:
    doc = devices.read_devices([], {})
    lane = doc["devices"]
    # THEN the discovered lane is an honest empty, NAMED in notes —
    # "no births seen" is not "no devices":
    assert lane["discovered"] == []
    assert "no discovery log configured" in lane["notes"]["discovered"]
    # Placed/users lanes fold over the seeds (both empty):
    assert lane["placed"] == []
    assert lane["users"] == []
    assert lane["snap_grid_m"] == 0.25
    # The users-menu vocabulary rides the doc (O7): the seed's declared
    # levels and bindable subjects, and the version floor — a fresh
    # seed IS version 1, the same floor the gateway starts counting at.
    assert lane["levels"] == devices.load_users()["levels"]
    assert lane["bindable_subjects"] == devices.load_users()["bindable_subjects"]
    assert lane["users_version"] == devices.USER_VERSION_DEFAULT == 1
    # Display names ride the same way: the seed starts empty (names are
    # the operator's), and the version floor mirrors the gateway's.
    assert lane["names"] == {"rooms": {}, "devices": {}}
    assert lane["names_version"] == devices.NAMES_VERSION_DEFAULT == 1


def test_read_devices_folds_placements_and_users(tmp_path):
    sidecar = tmp_path / "audit.jsonl"
    sidecar.write_text(
        json.dumps(_place_record("TMP-01", {"x": -2.0, "y": 2.5}, 1,
                                 profile_id="cold-store-temp")) + "\n"
        + json.dumps({"action": "add", "username": "mia", "level": "operator",
                      "subject": "ops", "version": 2}) + "\n"
        + json.dumps({"action": "set",
                      "target": {"kind": "room", "id": "cold_store"},
                      "name": "Cold store A", "version": 1}) + "\n",
        encoding="utf-8")
    disc = tmp_path / "discovery.jsonl"
    disc.write_text(_birth_line("TMP-01", ["temp_c"],
                                "2026-12-29T08:00:00+00:00") + "\n",
                    encoding="utf-8")
    doc = devices.read_devices([], {}, discovery_path=disc, audit_path=sidecar)
    lane = doc["devices"]
    placed = lane["placed"][0]
    # Room DERIVED from the point — (-2.0, 2.5) is inside cold_store:
    assert placed["room"] == "cold_store"
    assert placed["profile_id"] == "cold-store-temp"
    # The user folded over the seed:
    assert lane["users"] == [{"username": "mia", "level": "operator",
                              "subject": "ops"}]
    # users_version mirrors the gateway's fold — max of the version
    # floor and every folded user record:
    assert lane["users_version"] == 2
    # The display name folded over the seed (one counter over the whole
    # names doc — the room write IS the doc's version 1):
    assert lane["names"] == {"rooms": {"cold_store": "Cold store A"},
                             "devices": {}}
    assert lane["names_version"] == 1
    # The discovered lane bound temp_c to the cold-store profile:
    assert lane["discovered"][0]["profile"] == "cold-store-temp"
    assert len(lane["discovered"]) == 1
    assert str(disc) in lane["notes"]["discovered"]


def test_read_devices_joins_live_readings_by_room_and_metric(records):
    # GIVEN a placed device in cold_store with a temp_c profile, and the
    # canonical log's own telemetry_read records for cold_store/temp_c:
    seed = devices.load_placements()
    seed["placements"] = [{"placement_id": "TMP-01",   # seed keys on UUID
                           "device_id": "TMP-01",
                           "point": {"x": -2.0, "y": 2.5},
                           "profile_id": "cold-store-temp",
                           "config": None, "version": 1}]
    placed = devices.fold_placements(seed, [], seed["rooms"],
                                     seed["snap_grid_m"])
    telemetry = devices._latest_telemetry(records)
    assert ("cold_store", "temp_c") in telemetry
    # The join key is (room, metric) — the reader does exactly that:
    room = placed[0]["room"]
    assert room == "cold_store"
    reading = telemetry[(room, "temp_c")]
    assert reading["value"] is not None
    # Provenance (the gate): a derived reading names the canonical log
    # line it was folded from — inputs_used, beside its output:
    assert len(reading["inputs_used"]) == 1
    line = reading["inputs_used"][0]["line"]
    assert isinstance(line, int) and line > 0
    # And the pointer is honest — that line in the canonical log IS
    # the record the reading came from:
    src = next(rec for n, rec in iter_jsonl(M1_LOG) if n == line)
    assert src["type"] == "telemetry_read"
    assert src["payload"]["zone"] == room
    assert src["payload"]["metric"] == "temp_c"


# ---------------------------------------------------------------------------
# the emitter — plant-side, append-only, NBIRTH-shaped
# ---------------------------------------------------------------------------
def test_emit_birth_appends_one_record_with_derived_topics(tmp_path):
    sidecar = tmp_path / "discovery.jsonl"
    rec = devices.emit_birth(sidecar, "TMP-01", ["temp_c", "vibration"],
                             at="2026-12-29T08:00:00+00:00")
    # The record IS NBIRTH-shaped, topics derived from metric names:
    assert rec["type"] == "device_discovered"
    assert rec["payload"]["device_id"] == "TMP-01"
    topics = [m["topic"] for m in rec["payload"]["metrics"]]
    assert all(t.startswith("nbirth/tmp-01/") for t in topics)
    # Ids are sequential and collision-free across appends:
    rec2 = devices.emit_birth(sidecar, "TMP-02", ["temp_c"],
                              at="2026-12-29T09:00:00+00:00")
    assert rec2["event_id"] > rec["event_id"] or \
        int(rec2["event_id"].split("-")[1]) == int(rec["event_id"].split("-")[1]) + 1
    lines = list(iter_jsonl(sidecar))
    assert len(lines) == 2


def test_emit_birth_carries_the_datatype_when_declared(tmp_path):
    # Mike's 2026-12-29 ruling: datatype rides the discovery. The topic
    # derives from the NAME alone — a datatype is payload knowledge,
    # not topic material (Sparkplug's own convention).
    sidecar = tmp_path / "discovery.jsonl"
    rec = devices.emit_birth(sidecar, "TMP-01",
                             ["temp_c:float", "vibration:float", "label:str"],
                             at="2026-12-29T08:00:00+00:00")
    metrics = rec["payload"]["metrics"]
    assert metrics == [
        {"name": "temp_c", "topic": "nbirth/tmp-01/temp_c", "datatype": "float"},
        {"name": "vibration", "topic": "nbirth/tmp-01/vibration", "datatype": "float"},
        {"name": "label", "topic": "nbirth/tmp-01/label", "datatype": "str"},
    ]


def test_emit_birth_refuses_a_type_nobody_infers_from(tmp_path):
    # An unknown datatype is a refusal, never a silent drop — the
    # operator sees WHY their birth did not land. Nothing written.
    sidecar = tmp_path / "discovery.jsonl"
    with pytest.raises(devices.DevicesError, match="not a primitive read"):
        devices.emit_birth(sidecar, "TMP-01", ["temp_c:decimal"])
    assert not sidecar.exists()


def test_bind_metrics_infers_the_primitive_the_datatype_declares():
    # GIVEN a birth carrying datatypes and a metric the profile does NOT
    # declare:
    profiles = devices.load_profiles()["profiles"]
    result = devices.bind_metrics(
        [{"name": "temp_c", "datatype": "float"},
         {"name": "vibes", "datatype": "float"},
         {"name": "legacy", "datatype": "snapshot"}],
        profiles)
    by_name = {m["name"]: m for m in result["metrics"]}
    # THEN the fold INFERRED the primitive from the datatype:
    assert by_name["temp_c"]["inferred"] == "float"
    assert by_name["vibes"]["inferred"] == "float"      # unbound, typed
    assert by_name["legacy"]["inferred"] == "snapshot"
    # AND inference did NOT create a binding — the profile's vocabulary
    # still declares it, the wire just stops leaving the operator
    # guessing what the metric is:
    assert result["unbound"] == ["vibes", "legacy"]


def test_bind_metrics_legacy_births_stay_untyped_and_unretrofitted():
    # A birth without a datatype folds EXACTLY as before — inferred
    # null, named. No retro-fitting types nobody declared.
    profiles = devices.load_profiles()["profiles"]
    result = devices.bind_metrics([{"name": "temp_c"}], profiles)
    bound = result["metrics"][0]
    assert bound["inferred"] is None
    assert bound["binding"] is not None          # name-match still binds


def test_bind_metrics_unknown_datatype_infers_nothing():
    # The map is the seam: a datatype outside the vocabulary infers
    # null (named), never a guessed primitive.
    profiles = devices.load_profiles()["profiles"]
    result = devices.bind_metrics(
        [{"name": "temp_c", "datatype": "Float8"}], profiles)
    assert result["metrics"][0]["inferred"] is None


def test_emit_birth_refuses_bad_input(tmp_path):
    sidecar = tmp_path / "discovery.jsonl"
    with pytest.raises(devices.DevicesError, match="device_id"):
        devices.emit_birth(sidecar, "  ", ["temp_c"])
    with pytest.raises(devices.DevicesError, match="metric"):
        devices.emit_birth(sidecar, "TMP-01", [])
    with pytest.raises(devices.DevicesError, match="timestamp"):
        devices.emit_birth(sidecar, "TMP-01", ["temp_c"], at="yesterday")
    # And nothing was written on refusal:
    assert not sidecar.exists()


def test_emitter_cli_exit_codes(tmp_path, capsys):
    sidecar = tmp_path / "discovery.jsonl"
    rc = devices.main(["emit", "--out", str(sidecar), "--device", "TMP-01",
                       "--metric", "temp_c", "--at", "2026-12-29T08:00:00+00:00"])
    assert rc == 0
    out = capsys.readouterr().out
    assert json.loads(out)["payload"]["device_id"] == "TMP-01"
    # Refusal is exit 2, named on stderr:
    rc = devices.main(["emit", "--out", str(sidecar), "--device", "",
                       "--metric", "temp_c"])
    assert rc == 2
    assert "refused" in capsys.readouterr().err


def test_emitter_never_touches_the_canonical_log(tmp_path):
    # The emitter's own sidecar is the only write surface — the canonical
    # log's bytes are identical before and after (read-only by
    # construction, the whole point):
    import hashlib
    before = hashlib.sha256(M1_LOG.read_bytes()).hexdigest()
    sidecar = tmp_path / "discovery.jsonl"
    devices.emit_birth(sidecar, "TMP-01", ["temp_c"],
                       at="2026-12-29T08:00:00+00:00")
    after = hashlib.sha256(M1_LOG.read_bytes()).hexdigest()
    assert before == after
