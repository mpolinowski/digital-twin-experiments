"""Recovery drill (m9 T6): snapshot → disk loss → restore → rebuild →
resume → health. The exit test, on the m9 substrate.

The design is m6's recovery, re-pinned here: **evidence, never vibes**.
Every phase cites numbers that came off real files (shas, row counts,
exit codes); a phase that fails NAMES ITSELF — the report collects
failures, it does not hide them behind the first one; the drill ALWAYS
brings the stack back (a finally block restarts the lane if the phases
did not), because a drill that leaves the stack broken is not a drill,
it is an outage.

Two honest proofs, honestly split — the store has two ways to exist
again, and the drill proves BOTH:

1. **The dump path** (the restore phase): pg_dump of the live store,
   volume removed, the dump restored into a fresh server — row counts
   must match the snapshot manifest AND the store must still be
   TimescaleDB-native (the round-trip preserves hypertable-ness; the
   phase asserts it, it does not assume it).

   The restore is framed the way TimescaleDB demands — a failed live
   drill pinned why: the per-backend hypertable cache does not see the
   catalog bytes as they are COPY'd in, so the dump lands between
   ``timescaledb_pre_restore()`` and ``timescaledb_post_restore()``;
   unframed, the chunk restores die on their FIRST row ("could not
   find hypertable with id"). And the ACL section is conditional and
   NAMED: the dump grants to the store's read-only consumer role,
   which the target may deliberately not have (the password knob
   empty = a named note, never a guessed role); every ACL line naming
   the role — grant/revoke target, or default-privileges statement —
   is stripped, outside COPY data blocks where a look-alike line is
   data, not ACL, and the count rides the evidence. A failed live
   drill pinned why the filter is broader than bare GRANT lines: the
   dump's ALTER DEFAULT PRIVILEGES line names the role too, and
   ON_ERROR_STOP kills the restore on it just the same.

2. **The record path** (the rebuild phase): ``m9-migrate --fresh``
   against a SCRATCH database, from the explicit seeds + the audit
   sidecar — reconciled row-for-row against the fold oracle (migrate's
   own report is the evidence), then dropped. This is the proof that
   the record alone can rebuild a store.

The adaptation, NAMED (T5's discipline): m9-migrate rebuilds from the
RECORD — seeds plus the write lanes — not from the canonical log. The
canonical log is the twin's history; it is not the store's ingestion
lane, and no recovery step here touches it (its bytes are pinned
before and after the drill, and the match is cited).

The corrupted-snapshot variant (``--corrupt``): the dump is corrupted
after the snapshot certifies it, and the restore MUST refuse loudly,
naming the fallback — **full replay from the log** — instead of
guessing. The named fallback then ACTUALLY RUNS (rebuild the live
store from the record), so the stack is never left broken; the drill
reports FAIL with the restore phase naming itself, and exits 1. The
refusal is the proof; the drill that needed it fails ON PURPOSE.

CLI:  m9-recover drill [--corrupt] [--backup-dir DIR]
      [--canonical-log PATH] [--compose "docker compose ..."]

The drill targets the compose stack's conventions (postgres/twin on the
timescale service); point --compose at another stack at your own risk.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from .store import RO_PASSWORD_ENV, RO_ROLE

SNAPSHOT_FORMAT = "milestone-9-recovery-snapshot/1"

# The fallback string — the Exit row restates it verbatim, and the
# refusal text below carries it verbatim. Never paraphrase it.
FALLBACK = "full replay from the log"

SCRATCH_DB = "twin_drill_rebuild"     # the rebuild proof's scratch store
DUMP_C = "/tmp/twin-drill-snapshot.sql"    # inside the timescale container
RESTORE_C = "/tmp/twin-drill-restore.sql"
RESTORE_STREAM = "twin-drill-restore-stream.sql"  # the derived replay stream

# The store's table vocabulary (store.py's CREATE TABLE list) — the
# manifest cites every one. The continuous aggregates are projections
# (rebuilt by init_schema, refilled by the policy), not record; they
# are not cited.
TABLES = ("meta", "rooms", "placements", "users", "names",
          "devices", "lifecycle", "writes", "readings")

_REPO_ROOT = Path(__file__).resolve().parents[3]
_M9_ROOT = _REPO_ROOT / "milestone-9-app"
_DEPLOY = _M9_ROOT / "deploy"
CANONICAL_LOG_DEFAULT = _REPO_ROOT / "milestone-1-app" / "run" / "events.jsonl"
BACKUP_DIR_DEFAULT = _M9_ROOT / "run" / "recovery-drill"
# .env rides at the PROJECT root, not beside compose.yaml — the stack
# has always been run as `docker compose --env-file .env -f
# deploy/compose.yaml` from the milestone dir, and the drill's default
# prefix must be the prefix the stack actually answers to.
COMPOSE_DEFAULT = ["docker", "compose", "--env-file", str(_M9_ROOT / ".env"),
                   "-f", str(_DEPLOY / "compose.yaml")]

_COUNTS_SQL = " union all ".join(
    f"select '{t}='||count(*) from {t}" for t in TABLES)


class RecoveryError(RuntimeError):
    """A recovery operation refused. Loudly, with the reason and the
    fallback named — a silent recovery is not a recovery."""


def _sha256(path: Path) -> tuple[str, int]:
    data = path.read_bytes()
    return hashlib.sha256(data).hexdigest(), len(data)


def _now_stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# the snapshot: manifest over the dump's bytes, and its verification
# ---------------------------------------------------------------------------
def build_manifest(dump_path: Path, counts: dict, *, audit_path: Path,
                   canonical_sha: str) -> dict:
    """The snapshot's certification: WHERE the bytes are, WHAT they
    promised (sha256, size, per-table row counts), and the two shas
    that pin the world around it (the audit sidecar, the canonical
    log). A manifest that does not cite its derivation is a wish."""
    sha, size = _sha256(dump_path)
    return {
        "format": SNAPSHOT_FORMAT,
        "created_at": _now_stamp(),
        "dump": str(dump_path),
        "dump_sha256": sha,
        "dump_bytes": size,
        "table_counts": counts,
        "audit_path": str(audit_path),
        "audit_sha256": _sha256(audit_path)[0],
        "canonical_log_sha256": canonical_sha,
    }


def verify_snapshot(dump_path: str | Path, manifest: dict) -> None:
    """The snapshot's derivation must hold in the dump's OWN bytes.

    Refuses — loudly, naming the fallback — when the dump is gone, the
    manifest is foreign, or the bytes no longer match the certification
    (sha256 or size). The snapshot is an optimization, so the loud
    refusal names what always works: full replay from the log."""
    path = Path(dump_path)
    if manifest.get("format") != SNAPSHOT_FORMAT:
        raise RecoveryError(
            f"{path}: unknown snapshot format {manifest.get('format')!r} — "
            f"expected {SNAPSHOT_FORMAT!r}; fall back to {FALLBACK}")
    if not path.exists():
        raise RecoveryError(
            f"{path}: snapshot is gone — the dump cannot certify itself; "
            f"fall back to {FALLBACK}")
    sha, size = _sha256(path)
    if sha != manifest.get("dump_sha256") or \
            size != manifest.get("dump_bytes"):
        raise RecoveryError(
            f"{path}: snapshot bytes do not match the manifest "
            f"(sha256 {sha}, {size} bytes — certified {manifest.get('dump_sha256')}, "
            f"{manifest.get('dump_bytes')}) — the dump is corrupted or "
            "foreign; the snapshot is an optimization: fall back to "
            f"{FALLBACK}, which always works")


def _corrupt_snapshot(src: Path, dst: Path) -> None:
    """Flip ONE byte deep inside the dump — enough to break the
    manifest's sha, never enough to change the file's shape. The
    original survives untouched: the corruption is a copy, and the
    evidence of what WAS is kept."""
    data = bytearray(src.read_bytes())
    data[min(1 << 20, len(data) - 1)] ^= 0xFF
    dst.write_bytes(bytes(data))


def _strip_grants_to_missing_role(dump_path: Path, role: str,
                                  dst: Path) -> tuple[Path, int]:
    """Strip the dump's ACL statements naming a role the target lacks.

    The dump's ACL section grants to the store's read-only consumer
    role; on a fresh cluster that role may deliberately not exist (the
    password knob empty = a named note, never a guessed password).
    Restoring those lines verbatim would fail the whole restore on a
    role the deployment refuses to create — so they are stripped here,
    NAMED and counted in the drill's evidence, and the store's own
    bootstrap re-asserts the grants AND the default privileges when the
    knob is set.

    A failed live drill pinned the shapes: not just ``GRANT ... TO``
    but also ``ALTER DEFAULT PRIVILEGES ... TO`` (the dump's last line
    bit us once), and for symmetry the revoke and the default-privileges-
    owner forms — every statement that hard-fails on a target without
    the role. A shape not covered would fail the restore LOUDLY and the
    named fallback runs; this filter is not a promise about pg_dump's
    full vocabulary, it is the known-failure set plus its obvious
    symmetric cases.

    Only lines OUTSIDE a COPY data block are candidates: a data row
    that happens to look like a GRANT is data, not ACL. The COPY
    blocks are entered and left on the same markers psql reads —
    ``COPY ... FROM stdin;`` in, ``\\.`` out."""
    escaped = re.escape(role)
    pattern = re.compile(
        r"^(?:"
        r"GRANT\b[^;]*\bTO\s+" + escaped + r"\s*;"
        r"|REVOKE\b[^;]*\bFROM\s+" + escaped + r"\s*;"
        r"|ALTER\s+DEFAULT\s+PRIVILEGES\b[^;]*\bTO\s+" + escaped + r"\s*;"
        r"|ALTER\s+DEFAULT\s+PRIVILEGES\b[^;]*\bFOR\s+ROLE\s+" + escaped + r"\b"
        r")"
    )
    stripped = 0
    in_copy = False
    with dump_path.open("r", encoding="utf-8",
                        errors="surrogateescape") as src_f, \
            dst.open("w", encoding="utf-8",
                     errors="surrogateescape") as dst_f:
        for line in src_f:
            bare = line.rstrip("\r\n")
            if not in_copy and bare.startswith("COPY ") \
                    and bare.endswith("FROM stdin;"):
                in_copy = True
            elif in_copy and bare == "\\.":
                in_copy = False
            elif not in_copy and pattern.match(bare):
                stripped += 1
                continue
            dst_f.write(line)
    return dst, stripped


# ---------------------------------------------------------------------------
# the drill
# ---------------------------------------------------------------------------
def drill(*, compose: list[str] | None = None, runner=None,
          backup_dir: str | Path | None = None,
          canonical_log: str | Path | None = None,
          corrupt: bool = False,
          poll: tuple[int, float] = (10, 3.0),
          sleeper=time.sleep) -> dict:
    """The rehearsed recovery drill — milestone 9's exit test.

    Phases: feed → snapshot → disk_loss → restore → rebuild → resume →
    health_doc. Every phase cites evidence; a failed phase names
    itself; the stack is ALWAYS brought back (finally).

    ``runner`` is the command seam: ``runner(argv) -> CompletedProcess``.
    The default runs subprocesses; tests inject a script (the drill's
    protocol IS its runner call sequence). ``poll`` is (attempts,
    interval_s) for the wait loops; ``sleeper`` makes them testable."""
    compose = list(compose or COMPOSE_DEFAULT)
    backup_dir = Path(backup_dir or BACKUP_DIR_DEFAULT)
    canonical_log = Path(canonical_log or CANONICAL_LOG_DEFAULT)
    attempts, interval = poll
    backup_dir.mkdir(parents=True, exist_ok=True)

    def run(argv: list[str]) -> subprocess.CompletedProcess:
        if runner is not None:
            return runner(argv)
        return subprocess.run(argv, capture_output=True, text=True,
                              cwd=str(_M9_ROOT))

    def compose_run(*args: str) -> subprocess.CompletedProcess:
        return run(compose + list(args))

    def psql(sql: str, *, db: str = "twin") -> str:
        res = compose_run("exec", "-T", "timescale", "psql", "-U",
                          "postgres", "-d", db, "-At", "-c", sql)
        if res.returncode != 0:
            raise RecoveryError(
                f"psql on {db} failed (rc={res.returncode}): "
                f"{res.stderr.strip()[:400]}")
        return res.stdout

    def counts() -> dict:
        out = psql(_COUNTS_SQL)
        parsed = {}
        for line in out.strip().splitlines():
            key, _, value = line.partition("=")
            if key.strip():
                parsed[key.strip()] = int(value.strip())
        return parsed

    def poll_for(check, what: str):
        """check() -> (ok, payload); polls until ok, then names the
        timeout by what it was waiting for."""
        payload = None
        for _ in range(attempts):
            ok, payload = check()
            if ok:
                return payload
            sleeper(interval)
        raise RecoveryError(
            f"{what}: still not true after {attempts} attempts "
            f"(last: {payload!r})")

    report: dict = {"verdict": "PASS", "failures": [], "phases": []}

    def phase(name: str, ok: bool, evidence: dict) -> None:
        report["phases"].append({"phase": name, "ok": ok, **evidence})
        if not ok:
            report["verdict"] = "FAIL"
            report["failures"].append(name)

    def canonical_sha() -> str:
        if not canonical_log.exists():
            raise RecoveryError(
                f"{canonical_log}: the canonical log is not there — the "
                "drill pins its bytes; it cannot pin what is absent")
        return _sha256(canonical_log)[0]

    gateway_health = ["exec", "-T", "gateway", "python", "/opt/healthcheck.py",
                      "--url", "http://127.0.0.1:8798/v1/health",
                      "--tokens-env", "GATEWAY_TOKENS"]

    resumed = False
    # The certification chain, initialized: a failed phase must never
    # hand the NEXT phase an undefined name — every consumer of these
    # checks for the gate instead.
    canon_before = None
    manifest = None
    dump_path = None
    corrupt_path = None
    snapshot_ok = False
    try:
        # -- phase 1: feed (the world before the loss) ----------------------
        # The lane can stall here for ONE named reason: the NBIRTH-lost
        # seam (T2 — m8's documented coin toss). The bridge's SUBACK is
        # async and nothing is retained, so a rebirth that lands before
        # the bridge re-subscribes is lost, and the lane stays quiet.
        # The documented cure is restarting the EMITTER: a second
        # restart re-emits NBIRTH into a lane that is already answering.
        # The drill applies the cure itself and cites it — a stall that
        # survives the cure is a real failure, and it names itself.
        try:
            canon_before = canonical_sha()
            c0 = counts()

            def readings_grew():
                c = counts()
                return (c.get("readings", -1) > c0.get("readings", -1), c)

            lane_stalled = sim_restarted = False
            try:
                grew = poll_for(
                    readings_grew,
                    "readings grow (the sim is emitting into the lane)")
            except RecoveryError:
                lane_stalled = True
                res = compose_run("restart", "sim")
                if res.returncode != 0:
                    raise RecoveryError(
                        "the lane stalled and the documented cure failed "
                        f"— sim restart: {res.stderr.strip()[:200]}")
                sim_restarted = True
                grew = poll_for(
                    readings_grew,
                    "readings grow after the emitter restart (the "
                    "documented cure for the NBIRTH-lost seam)")
            phase("feed", grew.get("devices", 0) >= 1,
                  {"readings_before": c0.get("readings"),
                   "readings_after": grew.get("readings"),
                   "devices": grew.get("devices"),
                   "lane_stalled": lane_stalled,
                   "sim_restarted": sim_restarted,
                   "cure": ("restart the emitter — the documented cure "
                            "for the NBIRTH-lost seam (T2)"
                            if lane_stalled else None),
                   "canonical_log_sha256": canon_before,
                   "canonical_log": str(canonical_log)})
        except RecoveryError as exc:
            phase("feed", False, {"error": str(exc)})

        # -- phase 2: snapshot (the dump certifies itself) -------------------
        try:
            # Freeze the lane BEFORE the dump — and keep it frozen through
            # the whole surgery: the restore's count proof ("the restored
            # store matches the manifest") is only TRUE while nothing else
            # writes. The sim stays down until the resume phase thaws it.
            res = compose_run("stop", "sim")
            if res.returncode != 0:
                raise RecoveryError(
                    f"freezing the lane failed — sim stop: "
                    f"{res.stderr.strip()[:400]}")
            res = compose_run("exec", "-T", "timescale", "pg_dump", "-U",
                              "postgres", "-d", "twin", "-f", DUMP_C)
            if res.returncode != 0:
                raise RecoveryError(
                    f"pg_dump failed (rc={res.returncode}): "
                    f"{res.stderr.strip()[:400]}")
            dump_path = backup_dir / "twin-drill-snapshot.sql"
            res = compose_run("cp", f"timescale:{DUMP_C}", str(dump_path))
            if res.returncode != 0 or not dump_path.exists():
                raise RecoveryError(
                    f"copying the dump out of the container failed: "
                    f"{res.stderr.strip()[:400]}")
            compose_run("exec", "-T", "timescale", "rm", "-f", DUMP_C)
            snap_counts = counts()
            audit_path = backup_dir / "audit.jsonl"
            res = compose_run("cp", "gateway:/data/lanes/audit.jsonl",
                              str(audit_path))
            if res.returncode != 0 or not audit_path.exists():
                raise RecoveryError(
                    f"copying the audit sidecar failed: "
                    f"{res.stderr.strip()[:400]}")
            manifest = build_manifest(dump_path, snap_counts,
                                      audit_path=audit_path,
                                      canonical_sha=canon_before)
            verify_snapshot(dump_path, manifest)  # self-check: the
            # snapshot certifies its own bytes before the drill trusts it
            if corrupt:
                corrupt_path = backup_dir / "twin-drill-snapshot.corrupt.sql"
                _corrupt_snapshot(dump_path, corrupt_path)
            snapshot_ok = bool(snap_counts) and audit_path.exists()
            phase("snapshot", snapshot_ok,
                  {"dump": str(dump_path),
                   "dump_sha256": manifest["dump_sha256"],
                   "dump_bytes": manifest["dump_bytes"],
                   "table_counts": snap_counts,
                   "audit_sha256": manifest["audit_sha256"],
                   "corrupt_copy": str(corrupt_path) if corrupt else None})
        except RecoveryError as exc:
            phase("snapshot", False, {"error": str(exc)})

        # -- phase 3: disk loss (the volume goes; the store goes with it) ---
        # The gate: NO certified snapshot, NO disk loss. A drill without
        # a snapshot is not a rehearsal, it is an outage — the phase
        # refuses and names itself instead.
        if not snapshot_ok:
            phase("disk_loss", False,
                  {"error": "skipped — no certified snapshot; the drill "
                            "never loses the disk without one"})
        else:
            try:
                cid = compose_run("ps", "-q", "timescale")
                if cid.returncode != 0 or not cid.stdout.strip():
                    raise RecoveryError(
                        f"timescale container not found: "
                        f"{cid.stderr.strip()[:200]}")
                container = cid.stdout.strip().splitlines()[0]
                vol = run(["docker", "inspect", "--format",
                           "{{range .Mounts}}{{if eq .Destination "
                           "\"/var/lib/postgresql/data\"}}{{.Name}}"
                           "{{end}}{{end}}",
                           container])
                volume = vol.stdout.strip()
                if not volume:
                    raise RecoveryError(
                        f"timescale container {container[:12]} has no "
                        "named PGDATA volume — the drill will not "
                        "guess one")
                compose_run("rm", "-sf", "timescale")
                gone = run(["docker", "volume", "rm", volume])
                if gone.returncode != 0:
                    raise RecoveryError(
                        f"volume rm failed: {gone.stderr.strip()[:200]}")
                compose_run("up", "-d", "timescale")
                poll_for(lambda: (lambda r: (r.returncode == 0,
                                             r.stderr.strip()[:200]))(
                    compose_run("exec", "-T", "timescale", "pg_isready",
                                "-U", "postgres", "-d", "twin")),
                    "the fresh server answers (initdb done)")
                empty = psql("select to_regclass('readings') is null").strip()
                phase("disk_loss", empty == "t",
                      {"volume": volume, "volume_removed": True,
                       "fresh_store_empty": empty == "t",
                       "snapshot_survived":
                           str(backup_dir / "twin-drill-snapshot.sql")})
            except RecoveryError as exc:
                phase("disk_loss", False, {"error": str(exc)})

        # -- phase 4: restore (the dump path — or its loud refusal) ---------
        # Same gate as the disk loss: no certified snapshot, nothing to
        # restore — and nothing to refuse.
        #
        # The protocol, pinned by a failed live drill:
        #   1. the extension exists — the fresh server may not have it
        #      (the dump carries it too, but pre_restore needs it NOW);
        #   2. timescaledb_pre_restore() — the per-backend hypertable
        #      cache must not be warmed before the catalog's bytes land,
        #      or the chunk COPYs fail on their FIRST row;
        #   3. the stream, ON_ERROR_STOP;
        #   4. timescaledb_post_restore() — even when the stream fails:
        #      pre_restore disabled the background workers, and leaving
        #      them disabled silently is a fact the evidence must carry.
        # The ACL section is conditional, and NAMED: the dump grants to
        # the store's read-only consumer role; on a fresh cluster that
        # role may deliberately not exist (TWIN_RO_PASSWORD empty = a
        # named note). The drill never fabricates the role — it strips
        # every ACL line naming the role, cites the count, and notes
        # that the store's own bootstrap re-asserts the grants when set.
        if not snapshot_ok:
            phase("restore", False,
                  {"error": "skipped — no certified snapshot; there is "
                            "nothing to restore"})
        else:
            try:
                refused = None
                restored = None
                hypertables = None
                grants_stripped = 0
                stream_error = None
                framing_error = None
                stream = corrupt_path or dump_path
                try:
                    verify_snapshot(stream, manifest)
                    role_exists = psql(
                        "select count(*) from pg_roles where rolname = "
                        f"'{RO_ROLE}'").strip() == "1"
                    if not role_exists:
                        stream, grants_stripped = \
                            _strip_grants_to_missing_role(
                                stream, RO_ROLE,
                                backup_dir / RESTORE_STREAM)
                    compose_run("cp", str(stream), f"timescale:{RESTORE_C}")
                    psql("create extension if not exists timescaledb")
                    psql("select timescaledb_pre_restore()")
                    try:
                        res = compose_run("exec", "-T", "timescale", "psql",
                                          "-U", "postgres", "-d", "twin",
                                          "-q", "-v", "ON_ERROR_STOP=1",
                                          "-f", RESTORE_C)
                        if res.returncode != 0:
                            raise RecoveryError(
                                f"restore failed (rc={res.returncode}): "
                                f"{res.stderr.strip()[:400]}")
                        restored = counts()
                    finally:
                        # post_restore runs EVEN on a failed stream:
                        # pre_restore disabled the background workers,
                        # and leaving them disabled silently is a fact
                        # the evidence must carry, not hide.
                        try:
                            psql("select timescaledb_post_restore()")
                        except RecoveryError as exc:
                            framing_error = ("timescaledb_post_restore "
                                             f"failed: {exc}")
                    hypertables = int(psql(
                        "select count(*) from "
                        "timescaledb_information.hypertables").strip())
                except RecoveryError as exc:
                    stream_error = str(exc)
                if stream_error or framing_error:
                    # The named fallback ACTUALLY RUNS: rebuild the live
                    # store from the record. A drill never leaves the
                    # stack broken — the refusal names the way out, and
                    # the drill walks it.
                    refused = "; ".join(part for part in
                                        (stream_error, framing_error)
                                        if part)
                    res = compose_run(
                        "exec", "-T", "gateway", "sh", "-c",
                        "python -m milestone_9_app.migrate --fresh "
                        "--placements /opt/seeds/placements.json "
                        "--users /opt/seeds/users.json "
                        "--names /opt/seeds/names.json "
                        "--audit-log /data/lanes/audit.jsonl")
                    fallback_ok = (res.returncode == 0
                                   and "PASS — store rebuilt" in res.stdout)
                    phase("restore", False,
                          {"refused": refused, "fallback": FALLBACK,
                           "fallback_ran": fallback_ok,
                           "corrupt_variant": corrupt})
                else:
                    match = all(
                        restored.get(t) == manifest["table_counts"].get(t)
                        for t in TABLES)
                    evidence = {
                        "rows_restored": restored.get("readings"),
                        "counts_match_manifest": match,
                        "hypertables": hypertables,
                        "timescaledb_native": hypertables >= 1,
                        "dump_sha256": manifest["dump_sha256"],
                        "restore_framing":
                            "timescaledb_pre_restore -> restore -> "
                            "timescaledb_post_restore",
                        "grants_stripped": grants_stripped,
                    }
                    if grants_stripped:
                        evidence["grants_note"] = (
                            f"{grants_stripped} ACL lines naming {RO_ROLE} "
                            f"stripped from the restore stream — the role "
                            f"is not provisioned on the target (empty "
                            f"${RO_PASSWORD_ENV} is a named note, never "
                            f"a guessed role); the store's bootstrap "
                            f"re-asserts the grants and default "
                            f"privileges when the knob is set")
                    phase("restore", match and hypertables >= 1, evidence)
            except RecoveryError as exc:
                phase("restore", False, {"error": str(exc)})

        # -- phase 5: rebuild (the record path — a scratch proof) ------------
        # The adaptation, named: m9-migrate rebuilds from the RECORD
        # (seeds + the audit lane), NOT from the canonical log. The
        # canonical log is the twin's history, not the store's
        # ingestion lane — and this phase drops the scratch store
        # afterwards, whether the reconcile passed or not.
        try:
            psql(f"DROP DATABASE IF EXISTS {SCRATCH_DB}", db="postgres")
            psql(f"CREATE DATABASE {SCRATCH_DB}", db="postgres")
            res = compose_run(
                "exec", "-T", "gateway", "sh", "-c",
                "python -m milestone_9_app.migrate --fresh "
                "--dsn \"${TWIN_PG_DSN%%/twin}/" + SCRATCH_DB + "\" "
                "--placements /opt/seeds/placements.json "
                "--users /opt/seeds/users.json "
                "--names /opt/seeds/names.json "
                "--audit-log /data/lanes/audit.jsonl")
            verdict = next((line.strip() for line in res.stdout.splitlines()
                            if "store rebuilt" in line
                            or "does not match" in line),
                            f"no verdict (rc={res.returncode})")
            ok = res.returncode == 0 and verdict.startswith("PASS")
            dropped = False
            try:
                psql(f"DROP DATABASE IF EXISTS {SCRATCH_DB}", db="postgres")
                dropped = True
            except RecoveryError:
                pass  # a leftover scratch is named by the evidence below
            phase("rebuild", ok,
                  {"scratch_db": SCRATCH_DB, "verdict": verdict,
                   "dropped": dropped,
                   "rebuilt_from": "the record (seeds + audit lane) — "
                                   "NOT the canonical log (named adaptation)"})
        except RecoveryError as exc:
            phase("rebuild", False, {"error": str(exc)})

        # -- phase 6: resume (the lane speaks again) -------------------------
        try:
            base = counts()
            compose_run("restart", "gateway")
            # wait-lane (the sim's door) needs the lane ANSWERING — the
            # gateway is healthy BEFORE the sim restarts, never after.
            poll_for(lambda: (lambda r: (r.returncode == 0,
                                         r.stderr.strip()[:200]))(
                compose_run(*gateway_health)),
                "the gateway edge answers after restart")
            compose_run("restart", "sim")
            refilled = poll_for(
                lambda: (lambda c: (c.get("readings", -1) >
                                    base.get("readings", -1), c))(counts()),
                "readings refill (NBIRTH re-discovers, NDATA refills)")
            resumed = True
            phase("resume", True,
                  {"baseline_readings": base.get("readings"),
                   "refilled_readings": refilled.get("readings"),
                   "devices": refilled.get("devices"),
                   "gateway_healthy_before_sim_restart": True})
        except RecoveryError as exc:
            phase("resume", False, {"error": str(exc)})

        # -- phase 7: the health doc shows recovery ---------------------------
        try:
            res = compose_run(*gateway_health)
            canon_after = canonical_sha()
            phase("health_doc",
                  res.returncode == 0 and canon_after == canon_before,
                  {"edge_healthy": res.returncode == 0,
                   "edge": res.stdout.strip()[:200],
                   "canonical_log_sha256_before": canon_before,
                   "canonical_log_sha256_after": canon_after,
                   "canonical_untouched": canon_after == canon_before})
        except RecoveryError as exc:
            phase("health_doc", False, {"error": str(exc)})
    finally:
        # The drill ALWAYS brings the stack back: a failed phase must
        # never become an outage. Best-effort, and its own failures are
        # named in the report (they are not the drill's verdict).
        if not resumed:
            notes = []
            for argv in (compose + ["start", "sim"],
                         compose + ["restart", "gateway"]):
                try:
                    res = run(argv)
                    if res.returncode != 0:
                        notes.append(f"{' '.join(argv)}: "
                                     f"{res.stderr.strip()[:200]}")
                except Exception as exc:  # cleanup names, never crashes
                    notes.append(f"{' '.join(argv)}: {exc}")
            if notes:
                report["cleanup"] = "; ".join(notes)

    return report


def drill_transcript(report: dict) -> str:
    """The drill, phase by phase, with its evidence — the recovery
    transcript the gate asks for. Evidence, not vibes: every line cites
    numbers that came off real files."""
    lines = ["recovery drill — " + report["verdict"], "=" * 60]
    for p in report["phases"]:
        mark = "ok  " if p["ok"] else "FAIL"
        lines.append(f"[{mark}] {p['phase']}")
        for k, v in p.items():
            if k in ("phase", "ok"):
                continue
            lines.append(f"        {k}: {v}")
    if report["failures"]:
        lines.append(f"failed phases: {', '.join(report['failures'])}")
    if report.get("cleanup"):
        lines.append(f"cleanup: {report['cleanup']}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="m9-recover",
        description="recovery drill (m9 T6): snapshot the store, lose "
                    "the volume, restore, rebuild from the record, "
                    "resume, health — every phase citing evidence")
    sub = ap.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("drill", help="the rehearsed recovery drill "
                                     "(the T6 exit test)")
    d.add_argument("--corrupt", action="store_true",
                   help="corrupt a COPY of the snapshot after it is "
                        "certified — the restore MUST refuse loudly and "
                        "name the fallback (full replay from the log); "
                        "the named fallback then runs, the drill reports "
                        "FAIL with the restore naming itself, and the "
                        "stack is still brought back")
    d.add_argument("--backup-dir", default=str(BACKUP_DIR_DEFAULT),
                   help=f"where the snapshot + sidecar land "
                        f"(default: {BACKUP_DIR_DEFAULT})")
    d.add_argument("--canonical-log", default=str(CANONICAL_LOG_DEFAULT),
                   help="the canonical log whose bytes are pinned "
                        "before/after (default: the repo's)")
    d.add_argument("--compose", default=None,
                   help="the compose command prefix (default: "
                        "'docker compose --env-file <m9>/.env -f "
                        "<m9>/deploy/compose.yaml')")

    args = ap.parse_args(argv)
    try:
        compose = shlex.split(args.compose) if args.compose else None
        report = drill(compose=compose,
                       backup_dir=Path(args.backup_dir),
                       canonical_log=Path(args.canonical_log),
                       corrupt=args.corrupt)
        print(drill_transcript(report))
        return 0 if report["verdict"] == "PASS" else 1
    except RecoveryError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())