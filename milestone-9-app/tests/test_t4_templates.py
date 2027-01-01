"""T4 — the device template registry: what a device IS, as data.

The registry is DATA and it is fail-closed at BOTH doors: every
template parses and validates at startup or the stack refuses BY NAME
(m6 R5's discipline — an unknown version is named, never guessed).
These tests pin:

  - the loader's vocabulary (schema versions, read primitives, ranges,
    coded zones, duplicate ids, missing registries, the env knob's
    authority),
  - the seed templates against m4's profiles — the parity surface:
    where template and profile declare the SAME fact the units agree
    (the surface renders template-first with the profile as fallback,
    so an agreed unit is byte-identical either way), and the two known
    divergences (the vibration device's ``status``, the camera's
    ``alarm_state``) are pinned as RECORDED facts — the template
    carries the wire's truth, the profile keeps its own vocabulary,
    neither is silently reconciled,
  - the door itself: the twin's startup refuses a corrupt registry BY
    NAME (in-process; the gateway's door is the same wiring).

The surface's copy of the same vocabulary (web/src/device-templates.ts)
is pinned by the web suite's device-templates.test.ts; the Python side
is the validator, and the m8 suite (unmodified) stays the wire oracle.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from milestone_4_app.devices import READ_PRIMITIVES, load_profiles
from milestone_9_app import template_registry, twin
from milestone_9_app.migrate import migrate
from milestone_9_app.template_registry import (
    KNOWN_SCHEMA_VERSIONS,
    READOUT_HINTS,
    TemplateError,
    load_template_registry,
)

REPO_TEMPLATES = Path(__file__).resolve().parents[1] / "templates"

# The seed set (MISSION T4): temperature, vibration, humidity,
# pressure, energy, camera, generic — one JSON per template.
SEED_IDS = {
    "temperature", "vibration", "humidity", "pressure",
    "energy", "camera", "generic",
}

# The two RECORDED divergences between the wire and the profiles
# (m9 T4 close): the template describes the truth ON THE WIRE, the
# profile keeps its own vocabulary. Neither divergent metric renders
# through a DIFFERENT branch on either side (neither is a snapshot —
# both are text rows), so the surface's bytes are identical; what is
# pinned here is the FACT of the divergence, not a silent repair.
PINNED_DIVERGENCES = {
    "status": "str",        # wire: "running" (str) | profile: int
    "alarm_state": "int",   # wire: 0 (int)         | profile: str
}


def _seed(name: str) -> dict:
    """One seed template, verbatim from the repo's registry."""
    return json.loads(
        (REPO_TEMPLATES / f"{name}.json").read_text(encoding="utf-8"))


def _write_registry(tmp_path: Path, docs: dict[str, object]) -> str:
    """A registry directory holding one JSON file per doc."""
    d = tmp_path / "registry"
    d.mkdir(exist_ok=True)
    for name, doc in docs.items():
        (d / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")
    return str(d)


# ---------------------------------------------------------------------------
# the seeds — what the registry carries
# ---------------------------------------------------------------------------

def test_registry_loads_every_seed_template():
    registry = load_template_registry()
    assert set(registry) == SEED_IDS
    for template_id, doc in registry.items():
        # The shape every template carries — the loader's own rules,
        # restated against the DATA (a seed that drifts fails here).
        assert doc["template_id"] == template_id
        assert doc["schema_version"] in KNOWN_SCHEMA_VERSIONS
        assert isinstance(doc["standard_ref"], str) and doc["standard_ref"]
        assert doc["readout"] in READOUT_HINTS
        assert isinstance(doc["metrics"], list)


def test_every_readout_hint_has_a_seed_template():
    # All four hints are carried (MISSION T4): sparkline (temp, vib,
    # energy), gauge (humidity, pressure), jpeg (camera), table
    # (generic). gauge and table are NAMED degradation — the hint
    # resolves, no renderer fabricates them.
    registry = load_template_registry()
    hints = {doc["readout"] for doc in registry.values()}
    assert hints == set(READOUT_HINTS)


def test_declared_value_types_are_read_primitives_and_cover_the_branches():
    registry = load_template_registry()
    declared = {m["value_type"] for doc in registry.values()
                for m in doc["metrics"]}
    # The vocabulary is profiles/1's read primitives, byte for byte.
    assert declared <= set(READ_PRIMITIVES)
    # The renderer branches on snapshot vs text; the seeds carry every
    # branch the seeded devices render through. bool is loader
    # vocabulary — no seeded device streams one (the honest absence).
    assert {"float", "int", "str", "snapshot"} <= declared


def test_standard_refs_name_their_source_or_the_absence():
    registry = load_template_registry()
    # Borrowed schemas, not certification — each ref NAMES what it
    # borrows, and the honest absences name the absence.
    assert "IEC 60751" in registry["temperature"]["standard_ref"]
    assert "ISO 20816" in registry["vibration"]["standard_ref"]
    assert "IEC 62053" in registry["energy"]["standard_ref"]
    for honest in ("humidity", "pressure", "camera", "generic"):
        ref = registry[honest]["standard_ref"].lower()
        assert "absence" in ref or "no external standard" in ref \
            or "none" in ref


def test_generic_template_declares_no_metrics_honestly():
    registry = load_template_registry()
    # A generic device's metrics arrive on the wire, named at birth
    # (T5); the emptiness IS the schema — nothing is pre-declared.
    assert registry["generic"]["metrics"] == []
    assert registry["generic"]["placement_profile"] is None


# ---------------------------------------------------------------------------
# the parity surface — template vs profile, byte facts
# ---------------------------------------------------------------------------

def test_templates_agree_with_the_profile_vocabulary_where_they_agree():
    """The parity oracle at the data layer: for every placed template,
    the template COVERS the profile's metrics (the P10 row list is
    profile-driven — a profile metric the template doesn't know would
    render through the fallback alone), the units agree wherever both
    declare one (template-first rendering with the profile fallback is
    byte-identical when they agree), and the value types agree with
    the profile's primitives EXCEPT the two pinned divergences — which
    are asserted as divergences, not silently reconciled."""
    profiles = {p["id"]: p for p in load_profiles()["profiles"]}
    registry = load_template_registry()
    placed = [doc for doc in registry.values()
              if doc["placement_profile"] is not None]
    assert len(placed) == 3  # cold-store-temp, work-center-vibration, vision-cam
    for doc in placed:
        profile = profiles[doc["placement_profile"]]
        profile_metrics = {r["metric"]: r for r in profile["readouts"]}
        tpl_metrics = {m["id"]: m for m in doc["metrics"]}
        assert set(profile_metrics) <= set(tpl_metrics), (
            f"{doc['template_id']}: the template misses profile metrics "
            f"{set(profile_metrics) - set(tpl_metrics)} — the P10 rows "
            "would render through the fallback alone")
        for metric, readout in profile_metrics.items():
            tpl = tpl_metrics[metric]
            # Units: byte-identical where both declare one (None == None
            # for the camera's unit-less metrics — the wire carries no
            # unit, the key is omitted, the profile agrees).
            assert tpl.get("unit") == readout.get("unit"), (
                f"{doc['template_id']}.{metric}: template unit "
                f"{tpl.get('unit')!r} != profile unit "
                f"{readout.get('unit')!r}")
            if metric in PINNED_DIVERGENCES:
                # The divergence is RECORDED: the template carries the
                # wire's truth, the profile keeps its own vocabulary.
                assert tpl["value_type"] == PINNED_DIVERGENCES[metric]
                assert readout["primitive"] != PINNED_DIVERGENCES[metric]
            else:
                assert tpl["value_type"] == readout["primitive"], (
                    f"{doc['template_id']}.{metric}: template "
                    f"{tpl['value_type']!r} != profile "
                    f"{readout['primitive']!r} — an UNPINNED divergence")


def test_pinned_divergences_exist_on_the_wire_facts():
    # The divergence pin is only honest if the metrics it names exist:
    # status rides the vibration template/profile, alarm_state the
    # camera's. (The wire values themselves — "running", 0 — are the
    # sim's, pinned by the m8 suite, which rides unmodified.)
    registry = load_template_registry()
    vib = {m["id"]: m for m in registry["vibration"]["metrics"]}
    cam = {m["id"]: m for m in registry["camera"]["metrics"]}
    assert vib["status"]["value_type"] == "str"
    assert cam["alarm_state"]["value_type"] == "int"
    assert cam["snapshot"]["value_type"] == "snapshot"


# ---------------------------------------------------------------------------
# the loader's refusals — every one NAMES what it refuses
# ---------------------------------------------------------------------------

def test_malformed_template_refuses_by_name(tmp_path):
    d = _write_registry(tmp_path, {"broken": {"template_id": "broken"}})
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry(d)
    msg = str(excinfo.value)
    assert "broken.json" in msg        # the FILE is named
    assert "schema_version" in msg     # the FIELD that broke is named


def test_broken_json_refuses_by_name(tmp_path):
    d = tmp_path / "registry"
    d.mkdir()
    (d / "garbage.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry(str(d))
    assert "garbage.json" in str(excinfo.value)


def test_unknown_schema_version_is_named_never_guessed(tmp_path):
    # m6 R5's discipline at the registry's door: the CLAIMED tag is
    # named, the FULL known vocabulary is named, the guess is refused.
    doc = _seed("temperature")
    doc["schema_version"] = "templates/2"
    d = _write_registry(tmp_path, {"temperature": doc})
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry(d)
    msg = str(excinfo.value)
    assert "templates/2" in msg
    assert "templates/1" in msg  # the known vocabulary, in full


def test_inverted_range_refused(tmp_path):
    doc = _seed("temperature")
    doc["metrics"][0]["range"] = {"min": 60, "max": -20}
    d = _write_registry(tmp_path, {"temperature": doc})
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry(d)
    assert "inverted" in str(excinfo.value)


def test_non_numeric_range_bound_refused(tmp_path):
    doc = _seed("temperature")
    doc["metrics"][0]["range"] = {"min": "cold", "max": 60}
    d = _write_registry(tmp_path, {"temperature": doc})
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry(d)
    assert "range" in str(excinfo.value)


def test_unknown_value_type_refused(tmp_path):
    doc = _seed("temperature")
    doc["metrics"][0]["value_type"] = "decimal"
    d = _write_registry(tmp_path, {"temperature": doc})
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry(d)
    msg = str(excinfo.value)
    assert "decimal" in str(excinfo.value)
    assert "snapshot" in msg  # the known vocabulary, named


def test_duplicate_metric_id_refused(tmp_path):
    doc = _seed("temperature")
    doc["metrics"].append({"id": "temp_c", "value_type": "float"})
    d = _write_registry(tmp_path, {"temperature": doc})
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry(d)
    assert "declared twice" in str(excinfo.value)


def test_duplicate_template_id_refused(tmp_path):
    # Two files, one id — however the files are named.
    a = _seed("temperature")
    b = _seed("temperature")
    b["template_id"] = "temperature"
    d = tmp_path / "registry"
    d.mkdir()
    (d / "one.json").write_text(json.dumps(a), encoding="utf-8")
    (d / "two.json").write_text(json.dumps(b), encoding="utf-8")
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry(str(d))
    msg = str(excinfo.value)
    assert "already claimed" in msg
    assert "one.json" in msg  # the claimant is named


def test_unknown_placement_profile_refused(tmp_path):
    # The template would place devices nowhere — cross-checked against
    # m4's profiles/1 vocabulary.
    doc = _seed("temperature")
    doc["placement_profile"] = "no-such-profile"
    d = _write_registry(tmp_path, {"temperature": doc})
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry(d)
    msg = str(excinfo.value)
    assert "no-such-profile" in msg
    assert "cold-store-temp" in msg  # the real vocabulary, named


def test_zone_gap_refused(tmp_path):
    # A gap codes readings between bands to NOWHERE.
    doc = _seed("vibration")
    zones = doc["metrics"][0]["zones"]
    zones[1]["from"] = 1.6  # A ends at 1.4 — B starts at 1.6
    d = _write_registry(tmp_path, {"vibration": doc})
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry(d)
    assert "contiguous" in str(excinfo.value)


def test_zone_overlap_refused(tmp_path):
    # An overlap codes readings to TWO bands.
    doc = _seed("vibration")
    zones = doc["metrics"][0]["zones"]
    zones[1]["from"] = 1.2  # A ends at 1.4 — B starts inside it
    d = _write_registry(tmp_path, {"vibration": doc})
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry(d)
    assert "contiguous" in str(excinfo.value)


def test_zone_bounded_top_refused(tmp_path):
    # A bounded top band cannot say "beyond" — D runs to infinity.
    doc = _seed("vibration")
    doc["metrics"][0]["zones"][-1]["to"] = 99.0
    d = _write_registry(tmp_path, {"vibration": doc})
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry(d)
    assert "open-ended" in str(excinfo.value)


def test_zone_open_ended_before_last_refused(tmp_path):
    # An open-ended band anywhere but the last swallows every band
    # after it — a reading would belong to TWO bands at once. This is
    # the shape that used to slip through: the contiguity tracker
    # reset on an open band, so every band after it skipped the check.
    doc = _seed("vibration")
    doc["metrics"][0]["zones"] = [
        {"id": "A", "label": "A", "from": 0, "to": None},
        {"id": "B", "label": "B", "from": 5, "to": None},
    ]
    d = _write_registry(tmp_path, {"vibration": doc})
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry(d)
    msg = str(excinfo.value)
    assert "open-ended" in msg
    assert "not the LAST band" in msg


def test_zone_open_ended_then_bounded_refused(tmp_path):
    # The other shape through the same hole: open top, bounded middle,
    # open top — the middle band's edges were never checked against
    # the bands around it.
    doc = _seed("vibration")
    doc["metrics"][0]["zones"] = [
        {"id": "A", "label": "A", "from": 0, "to": None},
        {"id": "B", "label": "B", "from": 5, "to": 10},
        {"id": "C", "label": "C", "from": 10, "to": None},
    ]
    d = _write_registry(tmp_path, {"vibration": doc})
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry(d)
    assert "open-ended" in str(excinfo.value)


def test_zone_duplicate_id_refused(tmp_path):
    doc = _seed("vibration")
    doc["metrics"][0]["zones"][1]["id"] = "A"
    d = _write_registry(tmp_path, {"vibration": doc})
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry(d)
    assert "twice" in str(excinfo.value)


def test_empty_registry_dir_refused(tmp_path):
    d = tmp_path / "registry"
    d.mkdir()
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry(str(d))
    assert "empty vocabulary" in str(excinfo.value)


# ---------------------------------------------------------------------------
# path resolution — the declared order, and the knob's authority
# ---------------------------------------------------------------------------

def test_missing_registry_names_every_candidate(tmp_path, monkeypatch):
    monkeypatch.delenv("TEMPLATE_REGISTRY_PATH", raising=False)
    monkeypatch.setattr(template_registry, "_PACKAGED",
                        tmp_path / "no-packaged")
    monkeypatch.setattr(template_registry, "_REPO",
                        tmp_path / "no-repo")
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry()
    msg = str(excinfo.value)
    assert "tried" in msg
    assert "no-packaged" in msg
    assert "no-repo" in msg


def test_env_knob_is_authoritative_and_never_falls_through(
        tmp_path, monkeypatch):
    # A typo'd knob that quietly serves the packaged copy is worse than
    # a refusal: the knob's path must exist or the stack refuses.
    good = _write_registry(tmp_path, {"temperature": _seed("temperature")})
    monkeypatch.setenv("TEMPLATE_REGISTRY_PATH", good)
    assert set(load_template_registry()) == {"temperature"}
    monkeypatch.setenv("TEMPLATE_REGISTRY_PATH", str(tmp_path / "gone"))
    with pytest.raises(TemplateError) as excinfo:
        load_template_registry()
    assert "gone" in str(excinfo.value)
    assert "never falls through" in str(excinfo.value)


def test_explicit_path_wins_over_the_knob(tmp_path, monkeypatch):
    good = _write_registry(tmp_path, {"temperature": _seed("temperature")})
    monkeypatch.setenv("TEMPLATE_REGISTRY_PATH", str(tmp_path / "gone"))
    registry = load_template_registry(good)
    assert set(registry) == {"temperature"}


# ---------------------------------------------------------------------------
# the door — the real startup, refusing by name (PG-dependent: skips
# by name when no server answers, conftest's precedent)
# ---------------------------------------------------------------------------

def test_twin_door_refuses_a_corrupt_registry_by_name(
        clean_dsn, tmp_path, monkeypatch, capsys):
    """The twin's startup door, end to end: the store door first (a
    built store gets it there — otherwise the refusal is the store's,
    not the registry's), then the registry, which NAMES the broken
    file and the field that broke. The gateway's door is the same
    wiring (same loader, same refusal shape) — one real door is the
    pattern's proof."""
    lane = tmp_path / "audit.jsonl"
    lane.write_text("", encoding="utf-8")
    migrate(clean_dsn, audit_path=lane)

    corrupt = tmp_path / "corrupt-templates"
    corrupt.mkdir()
    (corrupt / "broken.json").write_text(
        '{"template_id": "broken"}', encoding="utf-8")
    monkeypatch.setenv("TEMPLATE_REGISTRY_PATH", str(corrupt))

    events = tmp_path / "events.jsonl"
    events.write_text("", encoding="utf-8")
    code = twin.main([
        "--events", str(events),
        "--dsn", clean_dsn,
        "--tokens", "t4:test-token",
    ])
    assert code == 1
    err = capsys.readouterr().err
    assert "refused to serve" in err
    assert "broken.json" in err
    assert "schema_version" in err