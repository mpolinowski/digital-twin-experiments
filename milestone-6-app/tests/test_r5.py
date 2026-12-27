"""R5 gate tests: schema + model versioning (ROADMAP 5.6).

The generalized freeze badge, proven against real files:

- every write seam stamps its records with the current schema tag
  (adapter → ``ingest/2``, store → ``canonical/2``),
- legacy records (untagged — m1's committed log, every pre-R5 line)
  migrate by gaining the tag, and migration is provably additive:
  stripping the tag reproduces the original record exactly,
- unknown schema versions and wrong-dialect tags are named, never
  guessed (STALE-SCHEMA, fail-closed),
- m1's committed canonical log replays under the current schema —
  read-only, its bytes pinned before and after — and every one of its
  events validates against the current registry.

No mocks: real jsonl files, real sqlite store, the real m1 log.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from milestone_6_app import versioning
from milestone_6_app.adapter import IngestPipeline
from milestone_6_app.store import Store
from milestone_6_app.versioning import (CANONICAL, CANONICAL_TAG, INGEST,
                                        INGEST_TAG, VersioningError,
                                        classify, dialect_of, main,
                                        migrate, replay_log, strip_tag,
                                        vocabulary)

M1_LOG = (Path(__file__).resolve().parents[2]
          / "milestone-1-app" / "run" / "events.jsonl")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _legacy_record(event_id="EV-000001", etype="order_placed", **payload):
    return {"event_id": event_id, "type": etype,
            "at": "2026-12-25T06:00:00",
            "payload": payload or {"order_id": "O-1", "customer": "c",
                                   "product": "p", "qty_cans": 1,
                                   "qty_boxes": 0,
                                   "placed_at": "2026-12-25T06:00:00"}}


def _write(tmp_path, rows, name="log.jsonl"):
    path = tmp_path / name
    path.write_text("".join(json.dumps(r, sort_keys=True) + "\n"
                            for r in rows), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# the write seams stamp what they write
# ---------------------------------------------------------------------------
def test_adapter_and_store_stamp_every_new_record(tmp_path):
    # GIVEN the real ingest pipeline and the real store:
    pipeline = IngestPipeline(tmp_path / "run", "v5", method="emulator")
    store = Store(tmp_path / "twin.db", tmp_path / "events.jsonl")

    # WHEN a wire record, a lifecycle record, and a business event are
    # written:
    wire = pipeline.ingest(f"{pipeline.root}/mute/state/0", '{"val": 1}')
    life = pipeline.emit_lifecycle("source_gap", {"reason": "test"})
    store.emit("order_placed", {"order_id": "O-1", "customer": "c",
                                "product": "p", "qty_cans": 2,
                                "qty_boxes": 1,
                                "placed_at": "2026-12-27T00:00:00+00:00"})
    store.close()

    # THEN every record on disk carries its dialect's current tag:
    assert wire["schema"] == INGEST_TAG == "ingest/2"
    assert life["schema"] == INGEST_TAG
    ingested = [json.loads(line) for line in
                (tmp_path / "run" / "ingest.jsonl").read_text()
                .splitlines() if line.strip()]
    assert all(r["schema"] == INGEST_TAG for r in ingested)
    canonical = [json.loads(line) for line in
                 (tmp_path / "events.jsonl").read_text().splitlines()
                 if line.strip()]
    assert all(r["schema"] == CANONICAL_TAG for r in canonical)


# ---------------------------------------------------------------------------
# classify / migrate: additive, content-preserving, fail-closed
# ---------------------------------------------------------------------------
def test_classify_separates_current_legacy_and_foreign():
    legacy = _legacy_record()
    current = dict(legacy, schema=CANONICAL_TAG)
    foreign = dict(legacy, schema="canonical/99")

    assert classify(legacy, CANONICAL) == "canonical/1"
    assert classify(current, CANONICAL) == CANONICAL_TAG
    # a tag outside the vocabulary is reported verbatim, never guessed at
    assert classify(foreign, CANONICAL) == "canonical/99"
    # the dialect is the event-id counter's, structurally:
    assert dialect_of(legacy) == CANONICAL
    assert dialect_of({"event_id": "ING-000001"}) == INGEST
    assert dialect_of({"event_id": "XX-000001"}) is None


def test_migrate_is_additive_content_preserving_and_idempotent():
    # GIVEN a legacy record:
    legacy = _legacy_record()
    before = json.dumps(legacy, sort_keys=True)

    # WHEN it migrates:
    migrated = migrate(legacy, CANONICAL)

    # THEN the tag was added and NOTHING else moved — stripping it
    # reproduces the original byte-for-byte:
    assert migrated["schema"] == CANONICAL_TAG
    assert strip_tag(migrated) == legacy
    assert json.dumps(strip_tag(migrated), sort_keys=True) == before
    # the input was never mutated:
    assert json.dumps(legacy, sort_keys=True) == before
    # and migration is idempotent — a current record passes through:
    assert migrate(migrated, CANONICAL) == migrated


def test_migrate_refuses_unknown_versions_and_wrong_dialects():
    # GIVEN a record claiming a version outside the vocabulary:
    future = dict(_legacy_record(), schema="canonical/99")
    # THEN migration refuses, naming the tag and the vocabulary:
    with pytest.raises(VersioningError, match="canonical/99"):
        migrate(future, CANONICAL)

    # GIVEN a canonical-tagged record in the ingest dialect:
    wrong_dialect = dict(_legacy_record(event_id="ING-000001"),
                         schema=CANONICAL_TAG)
    # THEN it is refused — the id counter owns the dialect:
    with pytest.raises(VersioningError, match="ingest vocabulary"):
        migrate(wrong_dialect, INGEST)


# ---------------------------------------------------------------------------
# replay: the generalized freeze badge
# ---------------------------------------------------------------------------
def test_replay_of_an_untagged_log_migrates_everything(tmp_path):
    path = _write(tmp_path, [_legacy_record(f"EV-{i:06d}") for i in (1, 2, 3)])

    report = replay_log(path)

    assert report["verdict"] == "REPLAYABLE"
    assert report["events"] == 3
    assert report["by_schema"] == {"canonical/1": 3}
    assert report["migrated"] == 3 and report["already_current"] == 0
    assert report["violations"] == [] and report["stale"] == []
    # the source log is untouched — replay reads, it never rewrites:
    assert "schema" not in path.read_text()


def test_replay_names_unknown_schema_versions_as_stale(tmp_path):
    path = _write(tmp_path, [
        _legacy_record("EV-000001"),
        dict(_legacy_record("EV-000002"), schema="canonical/99"),
        _legacy_record("EV-000003"),
    ])

    report = replay_log(path)

    # GIVEN a record from an unknown version: replay must not pretend.
    assert report["verdict"] == "STALE-SCHEMA"
    assert report["stale"] == [{"line": 2, "event_id": "EV-000002",
                                "schema": "canonical/99"}]
    # the known records still classify and count:
    assert report["by_schema"] == {"canonical/1": 2, "canonical/99": 1}
    assert report["migrated"] == 2


def test_replay_reports_registry_violations_as_invalid(tmp_path):
    path = _write(tmp_path, [
        dict(_legacy_record("EV-000001"), type="not_a_real_event"),
    ])

    report = replay_log(path)

    assert report["verdict"] == "INVALID"
    assert any("undeclared event type" in v for v in report["violations"])


def test_replay_excludes_the_torn_tail(tmp_path):
    path = _write(tmp_path, [_legacy_record(f"EV-{i:06d}") for i in (1, 2)])
    with open(path, "a", encoding="utf-8") as fh:
        fh.write('{"event_id": "EV-000003", "typ')  # torn mid-write

    report = replay_log(path)

    # the same torn-tail discipline as every reader in this repo:
    assert report["events"] == 2
    assert report["verdict"] == "REPLAYABLE"


def test_unplaced_records_need_an_explicit_dialect(tmp_path):
    path = _write(tmp_path, [dict(_legacy_record("XX-000001"))])

    auto = replay_log(path)
    assert auto["verdict"] == "INVALID" and auto["unplaced"] == [1]

    explicit = replay_log(path, dialect=CANONICAL)
    assert explicit["verdict"] == "REPLAYABLE"
    assert explicit["migrated"] == 1


def test_currently_tagged_logs_replay_as_already_current(tmp_path):
    # GIVEN a log written by the stamped write seam (mixed eras):
    rows = [dict(_legacy_record(f"ING-{i:06d}", etype="telemetry_read",
                                seq=i), schema=INGEST_TAG)
            for i in (1, 2)]
    path = _write(tmp_path, rows)

    report = replay_log(path)

    assert report["verdict"] == "REPLAYABLE"
    assert report["already_current"] == 2 and report["migrated"] == 0
    assert report["by_schema"] == {"ingest/2": 2}


def test_m1_committed_log_replays_under_the_current_schema_read_only():
    # GIVEN the sacred committed log (sha pinned before anything runs):
    sha_before = hashlib.sha256(M1_LOG.read_bytes()).hexdigest()

    # WHEN it replays under the current schema:
    report = replay_log(M1_LOG)

    # THEN every event migrates and validates, and the log is untouched:
    assert report["verdict"] == "REPLAYABLE"
    assert report["events"] == 263
    assert report["by_schema"] == {"canonical/1": 263}
    assert report["migrated"] == 263
    assert report["violations"] == [] and report["stale"] == []
    assert report["registry_version"]  # the report cites the model version
    assert hashlib.sha256(M1_LOG.read_bytes()).hexdigest() == sha_before


# ---------------------------------------------------------------------------
# CLI: honest exit codes
# ---------------------------------------------------------------------------
def test_cli_replay_exit_codes_and_vocabulary(tmp_path, capsys):
    good = _write(tmp_path, [_legacy_record("EV-000001")], name="good.jsonl")
    stale = _write(tmp_path,
                   [dict(_legacy_record("EV-000001"), schema="canonical/99")],
                   name="stale.jsonl")

    # green log → exit 0, verdict on stdout:
    assert main(["replay", str(good)]) == 0
    assert "REPLAYABLE" in capsys.readouterr().out

    # stale log → exit 1, the stale record named:
    assert main(["replay", str(stale)]) == 1
    err_out = capsys.readouterr().out
    assert "STALE-SCHEMA" in err_out and "canonical/99" in err_out

    # vocabulary → exit 0, the tags and the model version as data:
    assert main(["vocabulary"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data == vocabulary()
    assert data["dialects"]["canonical"]["current"] == CANONICAL_TAG


def test_cli_missing_log_refuses(tmp_path, capsys):
    assert main(["replay", str(tmp_path / "nope.jsonl")]) == 1
    assert "refused" in capsys.readouterr().err