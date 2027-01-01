"""The device template registry — what a device IS, as data (m9 T4).

One JSON file per template: ``template_id``, ``schema_version``,
``standard_ref`` (the schema's source, stated plainly — nobody claims
certification), ``metrics[]`` (id, value type, unit, range where a
standard defines one, coded zones), ``readout`` hint, and
``placement_profile`` (the m7 P11 vocabulary). The registry is the
vocabulary the stack and the surface both speak about devices.

Fail-closed at the door: the loader parses and validates EVERY
template at startup (both entry points carry the door); a malformed
template is NAMED and refused — the stack does not start with a broken
registry. An unknown ``schema_version`` is named and refused, never
guessed (m6 R5's discipline): the registry's own version key is a
VOCABULARY — a new template schema joins it, never replaces it, so old
devices keep replaying under the schema they were born with while new
ones ride the new schema (T5's NBIRTH carries the tag).

Standards are borrowed as SCHEMAS, not claimed as certification: each
template's ``standard_ref`` names what it borrows and where the
boundary sits. The honest absence (generic, camera, humidity) names
the absence.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from milestone_4_app.devices import READ_PRIMITIVES, load_profiles

# The registry's own version key — the KNOWN vocabulary. A new template
# schema JOINS this vocabulary (bumping the major refuses old devices'
# replay — that is a migration decision, T5's territory); an unknown
# one is named and refused, never guessed.
KNOWN_SCHEMA_VERSIONS = ("templates/1",)

# The readout hint vocabulary — the surface's rendering vocabulary.
# sparkline and jpeg have renderers today; gauge and table are NAMED
# degradation: the hint resolves, no renderer fabricates them.
READOUT_HINTS = ("sparkline", "gauge", "jpeg", "table")

_PACKAGED = Path("/opt/templates")
_ENV_KNOB = "TEMPLATE_REGISTRY_PATH"
_REPO = Path(__file__).resolve().parents[2] / "templates"


class TemplateError(Exception):
    """A malformed template, a missing registry, or a name the
    registry cannot honor — every refusal NAMES what it refuses."""


def resolve_registry_path(explicit: str | None = None) -> Path:
    """The registry directory, by the declared order — and a refusal
    that names every path it tried, so the operator knows where to put
    it (retention.py's shape, one directory up).

    The knob is authoritative when set: an env path that does not exist
    is a NAMED refusal, never a silent fall-through to the packaged
    copy (a typo'd knob that quietly serves the repo's templates is
    worse than a refusal)."""
    if explicit is not None:
        path = Path(explicit)
        if path.is_dir():
            return path
        raise TemplateError(
            f"the explicit registry path {path} is not a directory — "
            "the stack refuses to start without one")
    from_env = os.environ.get(_ENV_KNOB)
    if from_env:
        path = Path(from_env)
        if path.is_dir():
            return path
        raise TemplateError(
            f"${_ENV_KNOB} points at {path}, which is not a directory — "
            "the stack refuses to start without one (the knob is "
            "authoritative; it never falls through silently)")
    for candidate in (_PACKAGED, _REPO):
        if candidate.is_dir():
            return candidate
    raise TemplateError(
        "no device template registry — tried: "
        f"{_PACKAGED} (the image's explicit COPY), {_REPO} (the repo "
        f"file). Pass an explicit path or set ${_ENV_KNOB}. The stack "
        "refuses to start without one — a missing registry is never "
        "an empty vocabulary")


def _is_number(value: object) -> bool:
    # bool IS an int in Python — and a range bound of True/False is a
    # type error wearing a number's clothes. Excluded by name.
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate_zones(path: Path, template_id: str, metric_id: str,
                    zones: object) -> None:
    """The coded zones: a contiguous ascending tiling, open at the top.

    Gaps and overlaps are both lies (a reading between bands would
    belong to nowhere or to both); the last band MUST be open-ended —
    a bounded top cannot say "beyond", and ISO 20816's D runs to
    infinity — and ONLY the last: an open-ended band anywhere earlier
    in the list would swallow every band after it, coding readings to
    two bands at once. Boundaries are [from, to): a reading ON a
    boundary rides the UPPER band (the stricter one — the honest side
    to err toward).
    """
    if not isinstance(zones, list) or not zones:
        raise TemplateError(
            f"{path} (template {template_id!r}): 'zones' must be a "
            "non-empty list")
    seen_ids: set[str] = set()
    previous_to: float | None = None
    for i, z in enumerate(zones):
        if not isinstance(z, dict):
            raise TemplateError(
                f"{path} (template {template_id!r}): metric "
                f"{metric_id!r} zone #{i} is not an object")
        zid = z.get("id")
        if not isinstance(zid, str) or not zid:
            raise TemplateError(
                f"{path} (template {template_id!r}): metric "
                f"{metric_id!r} zone #{i} needs a non-empty string 'id'")
        if zid in seen_ids:
            raise TemplateError(
                f"{path} (template {template_id!r}): metric "
                f"{metric_id!r} declares zone {zid!r} twice — a zone "
                "codes one band, never two")
        seen_ids.add(zid)
        if not isinstance(z.get("label"), str) or not z["label"]:
            raise TemplateError(
                f"{path} (template {template_id!r}): metric "
                f"{metric_id!r} zone {zid!r} needs a non-empty 'label'")
        z_from = z.get("from")
        if not _is_number(z_from):
            raise TemplateError(
                f"{path} (template {template_id!r}): metric "
                f"{metric_id!r} zone {zid!r}: 'from' must be a number")
        z_to = z.get("to", None)
        if z_to is not None and not _is_number(z_to):
            raise TemplateError(
                f"{path} (template {template_id!r}): metric "
                f"{metric_id!r} zone {zid!r}: 'to' must be a number or "
                "null (null = open-ended)")
        if z_to is not None and z_to <= z_from:
            raise TemplateError(
                f"{path} (template {template_id!r}): metric "
                f"{metric_id!r} zone {zid!r} spans {z_from}..{z_to} — "
                "a band must have width")
        if z_to is None and i != len(zones) - 1:
            # The contiguity tracker resets on an open-ended band —
            # which is exactly why this shape must never reach it:
            # every band after an open one would skip the check and
            # overlap the open band silently.
            raise TemplateError(
                f"{path} (template {template_id!r}): metric "
                f"{metric_id!r} zone {zid!r} is open-ended (to: null) "
                "but not the LAST band — only the top band may run to "
                "infinity; an open band earlier in the list would "
                "swallow every band after it")
        if previous_to is not None and z_from != previous_to:
            raise TemplateError(
                f"{path} (template {template_id!r}): metric "
                f"{metric_id!r}'s zones are not a contiguous tiling — "
                f"zone {zid!r} starts at {z_from} where the previous "
                f"zone ends at {previous_to} (a gap codes readings to "
                "nowhere, an overlap codes them to two bands)")
        previous_to = z_to
    if previous_to is not None:
        raise TemplateError(
            f"{path} (template {template_id!r}): metric "
            f"{metric_id!r}'s last zone must be open-ended (to: null) "
            "— a bounded top band cannot say 'beyond'")


def _validate_template(path: Path, doc: object, profile_ids: set[str],
                       ) -> dict:
    """One template, every field validated — a refusal that names the
    file, the template, and the field. The template_id may itself be
    broken; then the file's name carries the naming."""
    if not isinstance(doc, dict):
        raise TemplateError(
            f"{path}: a template is a JSON object, not "
            f"{type(doc).__name__}")
    template_id = doc.get("template_id")
    if not isinstance(template_id, str) or not template_id:
        raise TemplateError(
            f"{path}: a template needs a non-empty string 'template_id'")
    name = f"{path} (template {template_id!r})"

    schema_version = doc.get("schema_version")
    if not isinstance(schema_version, str):
        raise TemplateError(f"{name}: 'schema_version' must be a string")
    if schema_version not in KNOWN_SCHEMA_VERSIONS:
        # m6 R5's shape: the claimed tag NAMED, the full known
        # vocabulary NAMED, the guess refused.
        raise TemplateError(
            f"{name}: schema version {schema_version!r} is not in the "
            f"known vocabulary {sorted(KNOWN_SCHEMA_VERSIONS)} — "
            "refusing to guess an unknown template version")

    standard_ref = doc.get("standard_ref")
    if not isinstance(standard_ref, str) or not standard_ref:
        raise TemplateError(
            f"{name}: 'standard_ref' must name its schema source — a "
            "template that names no source names nothing; state the "
            "standard, or state the absence honestly (generic does)")

    placement = doc.get("placement_profile")
    if placement is not None and not isinstance(placement, str):
        raise TemplateError(
            f"{name}: 'placement_profile' must be a profile id or null "
            "(the honest absence)")
    if placement is not None and placement not in profile_ids:
        raise TemplateError(
            f"{name}: placement_profile {placement!r} is not a profile "
            f"in the P11 vocabulary {sorted(profile_ids)} — the "
            "template would place devices nowhere")

    hint = doc.get("readout")
    if hint not in READOUT_HINTS:
        raise TemplateError(
            f"{name}: readout hint {hint!r} is not in the vocabulary "
            f"{list(READOUT_HINTS)}")

    metrics = doc.get("metrics")
    if not isinstance(metrics, list):
        raise TemplateError(
            f"{name}: 'metrics' must be a list (generic's empty list "
            "is the honest absence — metrics arrive on the wire, named "
            "at birth)")
    seen_metric_ids: set[str] = set()
    for m in metrics:
        if not isinstance(m, dict):
            raise TemplateError(f"{name}: every metric is an object")
        mid = m.get("id")
        if not isinstance(mid, str) or not mid:
            raise TemplateError(f"{name}: every metric needs a "
                                "non-empty string 'id'")
        if mid in seen_metric_ids:
            raise TemplateError(
                f"{name}: metric {mid!r} is declared twice — one metric, "
                "one declaration")
        seen_metric_ids.add(mid)
        value_type = m.get("value_type")
        if value_type not in READ_PRIMITIVES:
            raise TemplateError(
                f"{name}: metric {mid!r}: value_type {value_type!r} is "
                f"not a read primitive {list(READ_PRIMITIVES)} — the "
                "profiles/1 read vocabulary, byte for byte")
        if "unit" in m:
            unit = m["unit"]
            if not isinstance(unit, str) or not unit:
                raise TemplateError(
                    f"{name}: metric {mid!r}: 'unit' must be a "
                    "non-empty string — the empty string is the "
                    "absence, and the absence is expressed by OMITTING "
                    "the key (the wire carries no unit)")
        if "range" in m:
            rng = m["range"]
            if not isinstance(rng, dict) \
                    or not _is_number(rng.get("min")) \
                    or not _is_number(rng.get("max")):
                raise TemplateError(
                    f"{name}: metric {mid!r}: 'range' needs numeric "
                    "'min' and 'max'")
            if rng["min"] > rng["max"]:
                raise TemplateError(
                    f"{name}: metric {mid!r}: range "
                    f"{rng['min']}..{rng['max']} is inverted — min "
                    "exceeds max")
        if "zones" in m:
            _validate_zones(path, template_id, mid, m["zones"])
    return doc


def load_template_registry(explicit: str | None = None) -> dict[str, dict]:
    """The whole registry, validated — template_id -> template.

    Every template in the directory parses and validates or the call
    raises: the registry is ALL or NOTHING (fail-closed at the door).
    Duplicate template_ids are a named refusal — one template, one id,
    however the files are named."""
    registry_dir = resolve_registry_path(explicit)
    files = sorted(registry_dir.glob("*.json"))
    if not files:
        raise TemplateError(
            f"{registry_dir}: the registry directory carries no "
            "templates — the stack refuses to start with an empty "
            "vocabulary")
    profile_ids = {p["id"] for p in load_profiles()["profiles"]}
    seen: dict[str, Path] = {}
    registry: dict[str, dict] = {}
    for path in files:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise TemplateError(
                f"{path}: template file is not valid JSON: {exc}"
            ) from exc
        except OSError as exc:
            raise TemplateError(
                f"{path}: template file is not readable: {exc}") from exc
        _validate_template(path, doc, profile_ids)
        template_id = doc["template_id"]
        if template_id in seen:
            raise TemplateError(
                f"{path}: template_id {template_id!r} is already "
                f"claimed by {seen[template_id]} — one template, one "
                "id")
        seen[template_id] = path
        registry[template_id] = doc
    return registry