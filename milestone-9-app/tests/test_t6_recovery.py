"""T6's recovery gate: snapshot certification, the loud refusal, and
the drill's protocol — driven through the runner seam, no docker
required.

The drill IS its runner call sequence: this file's ``FakeStack`` is a
state machine that answers the compose/docker commands the drill
issues (psql counts, pg_dump, cp, volume rm, psql -f restore, migrate,
restarts) with the same protocol a real stack would. Three drills are
pinned:

  - the happy path: every phase ok, the dump path PROVEN (row counts
    match the manifest, hypertable-ness native), the record path PROVEN
    (scratch rebuild PASS + dropped), the volume really removed, the
    canonical log untouched, the stack left up;
  - the corrupted variant: the restore REFUSES loudly naming the
    fallback — "full replay from the log" verbatim — the named
    fallback ACTUALLY RUNS, the verdict is FAIL with the restore
    naming itself, and the stack is still not left broken;
  - a failed snapshot: the gate holds — no certified snapshot, no
    disk loss (the volume is NEVER removed), and the failed phase
    names itself.

Plus the protocol pins a failed live drill demanded:

  - the restore is FRAMED — timescaledb_pre_restore before the stream,
    timescaledb_post_restore after (unframed, the per-backend
    hypertable cache misses the catalog bytes and the chunk COPYs die
    on their FIRST row); and the ACL grants to the absent read-only
    role are stripped NAMED — the data-row look-alike inside the COPY
    block survives, the certified dump itself is never mutated;
  - the feed cure: a stalled lane gets the documented cure — restart
    the emitter, the NBIRTH-lost seam's remedy (T2) — cited in the
    evidence; a stall that SURVIVES the cure fails the phase loudly.

Plus the pure pieces: the manifest's certification, verify_snapshot's
refusals (each names the fallback), the byte-flip corruption, the
transcript's shape, and the CLI's exit codes.
"""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import pytest

from milestone_9_app.recovery import (
    COMPOSE_DEFAULT,
    DUMP_C,
    FALLBACK,
    RESTORE_C,
    RESTORE_STREAM,
    SCRATCH_DB,
    SNAPSHOT_FORMAT,
    TABLES,
    _DEPLOY,
    _M9_ROOT,
    _strip_grants_to_missing_role,
    RecoveryError,
    build_manifest,
    drill,
    drill_transcript,
    main,
    verify_snapshot,
    _corrupt_snapshot,
)
from milestone_9_app.store import RO_PASSWORD_ENV, RO_ROLE


# A pg_dump-shaped fake: a COPY data block holding data rows that LOOK
# like a grant and like a default-privileges statement (must survive
# any strip — inside COPY data, a look-alike is DATA, not ACL), a
# grant to a role that is not the store's (also survives), and the ACL
# section's four real statements naming the store's read-only role —
# two bare grants, an ALTER DEFAULT PRIVILEGES grant, and a revoke
# (the strip's targets). A failed live drill pinned the ALTER DEFAULT
# shape: ON_ERROR_STOP kills the restore on it exactly like a bare
# GRANT line.
FAKE_DUMP = (
    b"-- fake pg_dump\n"
    b"CREATE TABLE public.readings (device_id text);\n"
    b"COPY public.readings FROM stdin;\n"
    b"GRANT SELECT ON TABLE fake_device TO twin_ro;\n"
    b"ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public "
    b"GRANT SELECT ON TABLES TO twin_ro;\n"
    b"GRANT SELECT ON TABLE public.readings TO some_other_role;\n"
    b"\\.\n"
    b"GRANT SELECT ON TABLE public.readings TO twin_ro;\n"
    b"GRANT SELECT ON TABLE public.meta TO twin_ro;\n"
    b"ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public "
    b"GRANT SELECT ON TABLES TO twin_ro;\n"
    b"REVOKE ALL ON TABLE public.readings FROM twin_ro;\n"
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _phase(report: dict, name: str) -> dict:
    return next(p for p in report["phases"] if p["phase"] == name)


def _canonical(tmp_path) -> "path":
    """A canonical log of our own — the drill pins ITS bytes, so the
    test controls them (and proves the pin is real)."""
    path = tmp_path / "events.jsonl"
    path.write_text('{"record": 1}\n{"record": 2}\n', encoding="utf-8")
    return path


def test_default_compose_prefix_points_at_the_project_root_env():
    # The drill's FIRST live run failed every phase on
    # "couldn't find env file: .../deploy/.env" — the stack's .env
    # rides at the PROJECT root (where .env.example lives), never
    # beside compose.yaml. The default prefix must be the prefix the
    # stack actually answers to.
    env_file = COMPOSE_DEFAULT[COMPOSE_DEFAULT.index("--env-file") + 1]
    compose_file = COMPOSE_DEFAULT[COMPOSE_DEFAULT.index("-f") + 1]

    assert env_file == str(_M9_ROOT / ".env")
    assert compose_file == str(_DEPLOY / "compose.yaml")
    # The layout fact that pins it: .env.example lives at the project
    # root — that is where the stack's env has always been read from.
    assert (_M9_ROOT / ".env.example").is_file()


# ---------------------------------------------------------------------------
# the pure pieces: certification, refusal, corruption
# ---------------------------------------------------------------------------
def test_the_fallback_string_is_the_one_the_exit_row_restates():
    # The Exit row and the refusal text carry this EXACT string — a
    # paraphrase is a different promise.
    assert FALLBACK == "full replay from the log"


def test_build_manifest_certifies_the_dumps_own_bytes(tmp_path):
    # GIVEN a dump and its sidecars:
    dump = tmp_path / "snap.sql"
    dump.write_bytes(b"-- fake pg_dump\n" + b"\\n" * 50)
    audit = tmp_path / "audit.jsonl"
    audit.write_text('{"finding_id": "FND-TL-1"}\n', encoding="utf-8")
    counts = {"meta": 1, "readings": 42}

    # WHEN the manifest is built:
    manifest = build_manifest(dump, counts, audit_path=audit,
                              canonical_sha="cafe")

    # THEN it cites WHERE the bytes are and WHAT they promised — sha,
    # size, per-table counts, and the two shas pinning the world:
    assert manifest["format"] == SNAPSHOT_FORMAT
    assert manifest["dump"] == str(dump)
    assert manifest["dump_sha256"] == _sha(dump.read_bytes())
    assert manifest["dump_bytes"] == dump.stat().st_size
    assert manifest["table_counts"] == counts
    assert manifest["audit_sha256"] == _sha(audit.read_bytes())
    assert manifest["canonical_log_sha256"] == "cafe"


def test_verify_snapshot_accepts_its_own_certified_bytes(tmp_path):
    dump = tmp_path / "snap.sql"
    dump.write_bytes(b"dump bytes")
    manifest = build_manifest(dump, {"readings": 1},
                              audit_path=dump, canonical_sha="x")
    verify_snapshot(dump, manifest)  # no raise — the certification holds


def test_verify_snapshot_refuses_a_corrupted_dump_naming_the_fallback(
        tmp_path):
    # GIVEN a certified snapshot:
    dump = tmp_path / "snap.sql"
    dump.write_bytes(b"dump bytes that must not change")
    manifest = build_manifest(dump, {"readings": 1},
                              audit_path=dump, canonical_sha="x")

    # WHEN a byte flips under the manifest:
    data = bytearray(dump.read_bytes())
    data[5] ^= 0xFF
    dump.write_bytes(bytes(data))

    # THEN the snapshot refuses LOUDLY, naming the way out — the
    # snapshot is an optimization; the fallback always works:
    with pytest.raises(RecoveryError) as excinfo:
        verify_snapshot(dump, manifest)
    assert FALLBACK in str(excinfo.value)
    assert "corrupted" in str(excinfo.value)


def test_verify_snapshot_refuses_a_missing_dump_naming_the_fallback(
        tmp_path):
    dump = tmp_path / "snap.sql"
    dump.write_bytes(b"gone soon")
    manifest = build_manifest(dump, {"readings": 1},
                              audit_path=dump, canonical_sha="x")
    dump.unlink()
    with pytest.raises(RecoveryError) as excinfo:
        verify_snapshot(dump, manifest)
    assert FALLBACK in str(excinfo.value)


def test_verify_snapshot_refuses_a_foreign_manifest_naming_the_fallback(
        tmp_path):
    dump = tmp_path / "snap.sql"
    dump.write_bytes(b"dump bytes")
    manifest = build_manifest(dump, {"readings": 1},
                              audit_path=dump, canonical_sha="x")
    manifest["format"] = "someone-elses-format/9"
    with pytest.raises(RecoveryError) as excinfo:
        verify_snapshot(dump, manifest)
    assert FALLBACK in str(excinfo.value)


def test_corrupt_snapshot_flips_one_byte_and_keeps_the_original(tmp_path):
    # GIVEN a certified snapshot:
    src = tmp_path / "snap.sql"
    original = b"-- fake pg_dump\n" + b"\\n" * (1 << 20)  # > 1 MiB deep
    src.write_bytes(original)
    manifest = build_manifest(src, {"readings": 1},
                              audit_path=src, canonical_sha="x")
    dst = tmp_path / "snap.corrupt.sql"

    # WHEN the corruption copy is made (the evidence of what WAS is
    # kept — the original survives untouched):
    _corrupt_snapshot(src, dst)

    # THEN the copy differs in exactly one byte, the same shape, and
    # the manifest no longer certifies it:
    assert dst.read_bytes() != original
    assert len(dst.read_bytes()) == len(original)
    flipped = sum(1 for a, b in zip(dst.read_bytes(), original) if a != b)
    assert flipped == 1
    assert src.read_bytes() == original
    with pytest.raises(RecoveryError):
        verify_snapshot(dst, manifest)


# ---------------------------------------------------------------------------
# the fake stack — the drill's protocol as a state machine
# ---------------------------------------------------------------------------
class FakeStack:
    """Answers the compose/docker commands the drill issues, keeping
    the store's state honest: the volume really goes, the fresh server
    really comes up empty, the restore really puts the snapshot's rows
    back, and the sim's restart really refills the lane."""

    def __init__(self, *, pg_dump_fails: bool = False,
                 sim_stop_fails: bool = False,
                 health_always_fails: bool = False,
                 ro_role_exists: bool = True,
                 lane_stalled: bool = False,
                 sim_restart_cures: bool = True) -> None:
        self.calls: list[list[str]] = []
        self.readings = 100          # the feed's live row count
        self.growing = True          # feed live; sim restart resumes
        self.lane_stalled = lane_stalled  # the NBIRTH-lost seam: the
                                          # sim runs, the lane stays
                                          # quiet until the cure
        self.sim_restart_cures = sim_restart_cures
        self.ro_role_exists = ro_role_exists  # the fresh cluster may
                                              # deliberately not have
                                              # the read-only role
        self.store_present = True    # the readings table exists
        self.snap_readings = 0       # what the restore must put back
        self.pg_dump_fails = pg_dump_fails
        self.sim_stop_fails = sim_stop_fails  # the freeze itself breaks
        self.health_always_fails = health_always_fails
        self.volumes_removed = 0
        self.restore_ran = False
        self.fallback_ran = False
        self.rebuild_ran = False

    def __call__(self, argv: list[str]) -> subprocess.CompletedProcess:
        self.calls.append(list(argv))
        if "compose" not in argv:
            return self._docker(argv)
        return self._compose(argv[argv.index("compose") + 1:])

    # -- the plain docker commands ------------------------------------
    def _docker(self, argv: list[str]):
        if argv[:2] == ["docker", "inspect"]:
            return self._done("fakecid123\n")
        if argv[:3] == ["docker", "volume", "rm"]:
            self.volumes_removed += 1
            return self._done("")
        return self._done("")

    # -- the compose commands ------------------------------------------
    def _compose(self, args: list[str]):
        head = args[0]
        if head == "exec":
            return self._exec(args)
        if head == "cp":
            return self._cp(args)
        if head == "stop":
            if args[1] == "sim":
                if self.sim_stop_fails:
                    return self._fail("sim: container refused to stop\n")
                self.growing = False   # the wire goes quiet for the dump
            return self._done("")
        if head == "restart":
            if args[1] == "sim":
                self.growing = True    # NBIRTH refills the lane —
                                       # IF the restart is the cure for
                                       # whatever stalled it
                if self.sim_restart_cures:
                    self.lane_stalled = False
            return self._done("")
        if head == "start":
            return self._done("")
        if head == "rm":
            if args[-1] == "timescale":
                self.store_present = False
            return self._done("")
        if head == "up":
            # A fresh server: empty store. The readings at this moment
            # are what the restore must put back (the snapshot's).
            self.snap_readings = self.readings
            self.readings = 0
            return self._done("")
        if head == "ps":
            return self._done("fakecid123\n")
        return self._done("")

    def _exec(self, args: list[str]):
        if "psql" in args:
            return self._psql(args)
        if "pg_dump" in args:
            if self.pg_dump_fails:
                return self._fail("pg_dump: could not connect")
            return self._done("")
        if "pg_isready" in args:
            return self._done("")
        if "/opt/healthcheck.py" in args:
            if self.health_always_fails:
                return self._fail("edge not answering")
            return self._done('{"status": "ok"}')
        if "sh" in args and "migrate" in " ".join(args):
            script = args[-1]
            if SCRATCH_DB in script:
                self.rebuild_ran = True   # the scratch proof
            else:
                self.fallback_ran = True  # the named fallback, live DB
                self.store_present = True  # it really rebuilds
            return self._done("PASS — store rebuilt, reconciled "
                              "against the fold oracle")
        return self._done("")  # rm -f, and anything else benign

    def _psql(self, args: list[str]):
        sql = args[-1]
        if "-f" in args:  # the restore: psql -f <file>
            self.restore_ran = True
            self.store_present = True
            self.readings = self.snap_readings
            return self._done("")
        if "pg_roles" in sql:  # the RO role's existence check
            return self._done("1\n" if self.ro_role_exists else "0\n")
        if "to_regclass" in sql:
            return self._done("t\n" if not self.store_present else "f\n")
        if "hypertables" in sql:
            return self._done("1\n")
        if "DATABASE" in sql:
            return self._done("")
        if "'meta='" in sql:  # the counts union
            if self.growing and not self.lane_stalled:
                self.readings += 1
            out = "\n".join(
                f"{t}={self.readings if t == 'readings' else 1}"
                for t in TABLES)
            return self._done(out + "\n")
        return self._done("")

    def _cp(self, args: list[str]):
        src, dst = args[1], args[2]
        if src == f"timescale:{DUMP_C}":
            # The dump lands on the host — small, but the manifest
            # certifies ITS bytes, and verify re-reads the same file.
            Path(dst).write_bytes(FAKE_DUMP)
        elif src == "gateway:/data/lanes/audit.jsonl":
            Path(dst).write_text('{"finding_id": "FND-TL-1"}\n',
                                 encoding="utf-8")
        return self._done("")

    @staticmethod
    def _done(stdout: str = ""):
        return subprocess.CompletedProcess(args=[], returncode=0,
                                           stdout=stdout, stderr="")

    @staticmethod
    def _fail(stderr: str = ""):
        return subprocess.CompletedProcess(args=[], returncode=1,
                                           stdout="", stderr=stderr)


def _drill(fake: FakeStack, tmp_path, **kwargs) -> dict:
    return drill(compose=["docker", "compose"], runner=fake,
                 backup_dir=tmp_path / "backup",
                 canonical_log=_canonical(tmp_path),
                 poll=(3, 0.0), sleeper=lambda _s: None, **kwargs)


# ---------------------------------------------------------------------------
# the happy path — both proofs, the stack left up
# ---------------------------------------------------------------------------
def test_drill_happy_path_proves_both_paths_and_leaves_the_stack_up(
        tmp_path):
    # GIVEN a stack that answers the protocol:
    fake = FakeStack()

    # WHEN the drill runs:
    report = _drill(fake, tmp_path)

    # THEN every phase is ok, in order:
    assert report["verdict"] == "PASS"
    assert report["failures"] == []
    assert [p["phase"] for p in report["phases"]] == [
        "feed", "snapshot", "disk_loss", "restore", "rebuild", "resume",
        "health_doc"]
    assert all(p["ok"] for p in report["phases"])

    # AND the feed cited the live lane + the canonical pin:
    feed = _phase(report, "feed")
    assert feed["readings_after"] > feed["readings_before"]
    assert feed["canonical_log_sha256"]
    # AND the lane never stalled — no cure ran when there was nothing
    # to cure (the evidence distinguishes the two states):
    assert feed["lane_stalled"] is False
    assert feed["sim_restarted"] is False
    assert feed["cure"] is None

    # AND the snapshot certified real bytes:
    snap = _phase(report, "snapshot")
    assert snap["dump_sha256"] == _sha(
        (tmp_path / "backup" / "twin-drill-snapshot.sql").read_bytes())
    assert snap["table_counts"]

    # AND the disk really went, with the snapshot surviving:
    disk = _phase(report, "disk_loss")
    assert disk["volume_removed"] and disk["fresh_store_empty"]
    assert fake.volumes_removed == 1

    # AND the DUMP path is proven: rows match the manifest, the store
    # is still TimescaleDB-native (hypertable-ness survived the
    # round-trip — asserted, not assumed):
    restore = _phase(report, "restore")
    assert restore["counts_match_manifest"] is True
    assert restore["hypertables"] == 1
    assert restore["timescaledb_native"] is True
    assert fake.restore_ran
    # AND the restore was FRAMED the way TimescaleDB demands, and no
    # grants were stripped (the role exists — grants apply as-is):
    assert "timescaledb_pre_restore" in restore["restore_framing"]
    assert "timescaledb_post_restore" in restore["restore_framing"]
    assert restore["grants_stripped"] == 0

    # AND the RECORD path is proven: the scratch rebuild PASSed against
    # the fold oracle, and the scratch store was dropped:
    rebuild = _phase(report, "rebuild")
    assert rebuild["verdict"].startswith("PASS")
    assert rebuild["dropped"] is True
    assert fake.rebuild_ran and not fake.fallback_ran

    # AND the lane resumed, and the health doc shows recovery with the
    # canonical log's bytes untouched:
    resume = _phase(report, "resume")
    assert resume["refilled_readings"] > resume["baseline_readings"]
    health = _phase(report, "health_doc")
    assert health["edge_healthy"] and health["canonical_untouched"]
    assert health["canonical_log_sha256_before"] == \
        health["canonical_log_sha256_after"]

    # AND the stack is up (resumed means the finally had nothing to
    # force — no cleanup note):
    assert "cleanup" not in report


# ---------------------------------------------------------------------------
# the corrupted variant — the loud refusal, the fallback that runs
# ---------------------------------------------------------------------------
def test_drill_corrupt_variant_refuses_loudly_and_runs_the_named_fallback(
        tmp_path):
    # GIVEN a stack and a snapshot corrupted AFTER certification:
    fake = FakeStack()

    # WHEN the drill runs with --corrupt:
    report = _drill(fake, tmp_path, corrupt=True)

    # THEN the verdict is FAIL and the restore NAMES ITSELF:
    assert report["verdict"] == "FAIL"
    assert report["failures"] == ["restore"]
    restore = _phase(report, "restore")
    assert restore["ok"] is False

    # AND the refusal is loud and names the fallback — verbatim:
    assert FALLBACK in restore["refused"]
    assert restore["fallback"] == FALLBACK

    # AND the named fallback ACTUALLY RAN (the live store rebuilt from
    # the record) — and the scratch proof still ran:
    assert restore["fallback_ran"] is True
    assert fake.fallback_ran and fake.rebuild_ran
    assert not fake.restore_ran  # the corrupt dump was never restored

    # AND the refusal happened BEFORE the server was touched — the
    # corrupt bytes never reached psql, and no framing ran:
    assert not any("timescaledb_pre_restore" in x
                   for argv in fake.calls for x in argv)

    # AND the stack is NOT left broken — the other phases completed:
    assert _phase(report, "rebuild")["ok"] is True
    assert _phase(report, "resume")["ok"] is True
    assert _phase(report, "health_doc")["ok"] is True
    assert "cleanup" not in report


# ---------------------------------------------------------------------------
# the gate — no certified snapshot, no disk loss
# ---------------------------------------------------------------------------
def test_drill_never_loses_the_disk_without_a_certified_snapshot(
        tmp_path):
    # GIVEN a stack whose pg_dump fails:
    fake = FakeStack(pg_dump_fails=True)

    # WHEN the drill runs:
    report = _drill(fake, tmp_path)

    # THEN the snapshot phase fails NAMING ITSELF, with the wire's own
    # error as evidence:
    assert report["verdict"] == "FAIL"
    assert "snapshot" in report["failures"]
    snap = _phase(report, "snapshot")
    assert snap["ok"] is False
    assert "pg_dump" in snap["error"]

    # AND the gate held: the volume was NEVER removed — a drill without
    # a snapshot is an outage, not a rehearsal:
    assert fake.volumes_removed == 0
    assert _phase(report, "disk_loss")["ok"] is False
    assert _phase(report, "restore")["ok"] is False
    assert not fake.restore_ran

    # AND the stack is intact — the disk never went, so there is
    # nothing to bring back, and the drill still proves what it can:
    assert fake.store_present
    assert _phase(report, "rebuild")["ok"] is True
    assert _phase(report, "resume")["ok"] is True


# ---------------------------------------------------------------------------
# the restore protocol — the frame, and the conditional ACL strip
# ---------------------------------------------------------------------------
def test_strip_grants_to_a_missing_role_leaves_copy_data_untouched(tmp_path):
    # GIVEN a dump-shaped file: a COPY block whose data rows LOOK like
    # grants and default-privileges statements, a grant to a role that
    # is not the store's, and the ACL section's four real statements
    # naming the store's read-only role:
    src = tmp_path / "snap.sql"
    src.write_bytes(FAKE_DUMP)
    dst = tmp_path / "stream.sql"

    # WHEN the statements naming the missing role are stripped:
    stream, stripped = _strip_grants_to_missing_role(src, "twin_ro", dst)

    # THEN only the ACL-section statements went — all four shapes:
    assert stripped == 4
    text = stream.read_text(encoding="utf-8")

    # AND the in-COPY look-alikes survived — a data row that looks
    # like a GRANT or an ALTER DEFAULT PRIVILEGES is DATA, not ACL:
    assert "GRANT SELECT ON TABLE fake_device TO twin_ro;" in text
    alter_default = ("ALTER DEFAULT PRIVILEGES FOR ROLE postgres "
                     "IN SCHEMA public GRANT SELECT ON TABLES TO twin_ro;")
    assert text.count(alter_default) == 1   # the in-COPY one, once

    # AND a grant to ANOTHER role survives too:
    assert ("GRANT SELECT ON TABLE public.readings "
            "TO some_other_role;" in text)

    # AND every real ACL statement naming the absent role is gone:
    assert "GRANT SELECT ON TABLE public.readings TO twin_ro;" not in text
    assert "GRANT SELECT ON TABLE public.meta TO twin_ro;" not in text
    assert "REVOKE ALL ON TABLE public.readings FROM twin_ro;" not in text

    # AND the certified dump itself is untouched — the strip is a
    # derivation, never a mutation of the evidence:
    assert src.read_bytes() == FAKE_DUMP


def test_drill_restore_frames_with_pre_and_post_restore(tmp_path):
    # GIVEN the fake stack:
    fake = FakeStack()

    # WHEN the drill runs:
    report = _drill(fake, tmp_path)
    assert report["verdict"] == "PASS"

    # THEN the restore stream is FRAMED — the extension exists, then
    # pre_restore BEFORE the stream, post_restore AFTER. A failed live
    # drill pinned why: the per-backend hypertable cache does not see
    # the catalog bytes as they are COPY'd in, and an unframed restore
    # dies on the chunk COPYs' FIRST row ("could not find hypertable
    # with id") even though the catalog rows are committed.
    def _index_of(pred) -> int:
        for i, argv in enumerate(fake.calls):
            if pred(argv):
                return i
        return -1

    ext = _index_of(lambda argv: any("create extension" in x
                                     for x in argv))
    pre = _index_of(lambda argv: any("timescaledb_pre_restore" in x
                                     for x in argv))
    stream = _index_of(lambda argv: any(x == RESTORE_C for x in argv))
    post = _index_of(lambda argv: any("timescaledb_post_restore" in x
                                      for x in argv))
    assert -1 not in (ext, pre, stream, post)   # all four ran
    assert ext < pre < stream < post            # and in the right order


def test_drill_restore_strips_grants_when_the_ro_role_is_absent(tmp_path):
    # GIVEN a stack WITHOUT the read-only role (the password knob
    # empty — the deployment's named note, never a guessed role):
    fake = FakeStack(ro_role_exists=False)

    # WHEN the drill runs:
    report = _drill(fake, tmp_path)

    # THEN the verdict still PASSes — the strip is the honest way
    # through, not a refusal:
    assert report["verdict"] == "PASS"

    # AND the restore stripped EXACTLY the ACL statements naming the
    # absent role — all four shapes, bare GRANT and ALTER DEFAULT
    # PRIVILEGES alike — cited the count, and NAMED why (the knob,
    # verbatim):
    restore = _phase(report, "restore")
    assert restore["grants_stripped"] == 4
    assert RO_ROLE in restore["grants_note"]
    assert RO_PASSWORD_ENV in restore["grants_note"]

    # AND the derived stream really lost the grants — while the data
    # rows that LOOK like them survived:
    stream = (tmp_path / "backup" / RESTORE_STREAM).read_text(
        encoding="utf-8")
    assert "GRANT SELECT ON TABLE public.readings TO twin_ro;" not in stream
    assert "GRANT SELECT ON TABLE fake_device TO twin_ro;" in stream
    alter_default = ("ALTER DEFAULT PRIVILEGES FOR ROLE postgres "
                     "IN SCHEMA public GRANT SELECT ON TABLES TO twin_ro;")
    assert stream.count(alter_default) == 1   # the in-COPY look-alike

    # AND the certified dump itself is untouched:
    assert (tmp_path / "backup" / "twin-drill-snapshot.sql").read_bytes() \
        == FAKE_DUMP


# ---------------------------------------------------------------------------
# the feed cure — the documented remedy for the NBIRTH-lost seam
# ---------------------------------------------------------------------------
def test_feed_applies_the_documented_cure_when_the_lane_stalls(tmp_path):
    # GIVEN a stack whose lane is stalled — the NBIRTH-lost seam (T2):
    # the rebirth landed before the bridge's async SUBACK, nothing is
    # retained, and the lane stays quiet:
    fake = FakeStack(lane_stalled=True)

    # WHEN the drill runs:
    report = _drill(fake, tmp_path)

    # THEN the drill applies the documented cure ITSELF — restart the
    # emitter — and the lane refills:
    assert report["verdict"] == "PASS"
    feed = _phase(report, "feed")
    assert feed["ok"] is True
    assert feed["lane_stalled"] is True
    assert feed["sim_restarted"] is True
    assert "restart the emitter" in feed["cure"]
    assert feed["readings_after"] > feed["readings_before"]

    # AND the sim was restarted exactly twice overall — the cure here,
    # the resume phase's standard procedure there:
    sim_restarts = [argv for argv in fake.calls
                    if "restart" in argv and argv[-1] == "sim"]
    assert len(sim_restarts) == 2


def test_feed_fails_loudly_when_the_cure_does_not_heal_the_lane(tmp_path):
    # GIVEN a stall the emitter restart cannot cure (the lane is dead
    # for some other reason — the cure was tried, and it is named):
    fake = FakeStack(lane_stalled=True, sim_restart_cures=False)

    # WHEN the drill runs:
    report = _drill(fake, tmp_path)

    # THEN the feed phase NAMES ITSELF — the cure ran, the lane stayed
    # quiet, and the failure is the drill's own, not hidden behind a
    # later phase:
    assert report["verdict"] == "FAIL"
    assert "feed" in report["failures"]
    feed = _phase(report, "feed")
    assert feed["ok"] is False
    assert "emitter restart" in feed["error"]


def test_drill_names_the_freeze_failure_when_the_sim_stop_fails(tmp_path):
    # GIVEN a stack where the freeze itself breaks — the sim stop is
    # load-bearing: the count proof ("the restored store matches the
    # manifest") is only TRUE while nothing else writes, so a silent
    # stop failure would quietly invalidate every count the drill cites:
    fake = FakeStack(sim_stop_fails=True)

    # WHEN the drill runs:
    report = _drill(fake, tmp_path)

    # THEN the snapshot phase fails NAMING THE FREEZE, with the wire's
    # own error as evidence — an unchecked load-bearing action is a
    # silent hole, and the drill runs on evidence:
    assert report["verdict"] == "FAIL"
    assert "snapshot" in report["failures"]
    snap = _phase(report, "snapshot")
    assert snap["ok"] is False
    assert "sim stop" in snap["error"]

    # AND the gate held — no freeze, no surgery: the volume was NEVER
    # removed, and the restore never ran:
    assert fake.volumes_removed == 0
    assert not fake.restore_ran
    assert _phase(report, "disk_loss")["ok"] is False
    assert _phase(report, "restore")["ok"] is False

    # AND the stack is intact — the disk never went, so the drill still
    # proves what it can:
    assert fake.store_present
    assert _phase(report, "rebuild")["ok"] is True
    assert _phase(report, "resume")["ok"] is True


# ---------------------------------------------------------------------------
# the transcript and the CLI
# ---------------------------------------------------------------------------
def test_drill_transcript_cites_every_phase_and_names_failures():
    report = {
        "verdict": "FAIL", "failures": ["restore"],
        "phases": [
            {"phase": "feed", "ok": True, "readings_after": 5},
            {"phase": "restore", "ok": False,
             "refused": "snapshot bytes do not match the manifest",
             "fallback": FALLBACK},
        ],
    }
    transcript = drill_transcript(report)
    assert "[ok  ] feed" in transcript
    assert "[FAIL] restore" in transcript
    assert "readings_after: 5" in transcript
    assert f"fallback: {FALLBACK}" in transcript
    assert "failed phases: restore" in transcript


def test_main_exits_zero_and_prints_the_transcript_on_a_clean_drill(
        monkeypatch, capsys):
    monkeypatch.setattr(
        "milestone_9_app.recovery.drill",
        lambda **kw: {"verdict": "PASS", "failures": [],
                      "phases": [{"phase": "feed", "ok": True,
                                  "readings_after": 2}]})
    rc = main(["drill"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "recovery drill — PASS" in out
    assert "[ok  ] feed" in out


def test_main_exits_one_when_a_phase_failed(monkeypatch, capsys):
    monkeypatch.setattr(
        "milestone_9_app.recovery.drill",
        lambda **kw: {"verdict": "FAIL", "failures": ["restore"],
                      "phases": [{"phase": "restore", "ok": False,
                                  "refused": "corrupted",
                                  "fallback": FALLBACK}]})
    rc = main(["drill"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "[FAIL] restore" in out
    assert FALLBACK in out  # the refusal rides the transcript