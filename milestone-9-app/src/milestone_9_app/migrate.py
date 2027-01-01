"""The explicit import step (T1): record -> TimescaleDB, reconciled
row-for-row.

``m9-migrate`` builds the PG live store from the stack's SOURCES — the
repo seed docs, the audit-lane sidecar, the discovery sidecar — and
then RECONCILES: every table's state is compared against the fold
oracle (m4's ``fold_placements`` / ``fold_users`` / ``fold_names`` /
``_fold_discovered``, lifted wholesale — the oracle IS the fold, not a
second opinion of it). A row lost or invented in the build fails the
step loudly, by name, exit 1. The canonical log is never touched (this
step does not read it).

Why the folds are lifted instead of reimplemented: the wire contracts
must stay byte-identical when storage moves to SQL, so the migration's
oracle cannot be a paraphrase. It is the same functions the JSON path
runs, applied to the same inputs. The store's ``apply_*`` ops mirror
them record-for-record; the parity test pins the two against each
other (and against m8's SQLite store on the shared corpus), and this
step's reconciliation is the runtime proof.

The users lane's journal rows carry ``line = NULL``: ``_fold_writes``
stamps ``_line`` on device and name records only (the users fold has
never consumed a line), and the migration refuses to fabricate a
provenance the fold itself does not track. The gateway's live mirror
passes the sidecar line it appended at — the journal states what each
path honestly knows.

Rebuild semantics: a store that already holds state is refused (name
the count) unless ``--fresh`` — the rebuild is explicit, never a side
effect. A fresh or empty store builds in place. ``--fresh`` drops the
store's OWN table vocabulary first (the hypertable cascades its
continuous aggregates and the latest-wins view away with it): the
store is a rebuildable projection; the record lives in the log and the
sidecars. Nothing outside the vocabulary is touched — a database that
happens to hold other things keeps them.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import psycopg
from psycopg import errors as pg_errors

from milestone_4_app.devices import (
    USER_VERSION_DEFAULT,
    NAMES_VERSION_DEFAULT,
    _fold_discovered,
    _fold_writes,
    fold_names,
    fold_placements,
    fold_users,
    load_names,
    load_placements,
    load_users,
)

from .store import LiveStore, RO_PASSWORD_ENV, StoreError, dsn_handle
# The store's table vocabulary — the two modules key on exactly the
# same names (counts, fresh-drop, refuse-if-populated); one source,
# never a drift.
from .store import _TABLES as _STORE_TABLES

# The env knob conftest, the stack, and the compose stack all read —
# one name, one knob (mission T1's test strategy + T2's .env.example).
DSN_ENV = "TWIN_PG_DSN"

# The wire-core keys of a placement record — the projection both sides
# of the placements reconciliation are compared on. The fold's output
# also carries room/grid_aligned (derived at read time by the twin, in
# BOTH modes — the store holds state, not presentation); seed items may
# carry extra keys, which import_seed_placements rejects by name.
_PLACEMENT_CORE = ("placement_id", "device_id", "point", "profile_id",
                   "config", "version", "inputs_used")


def _project_placement(record: dict) -> dict:
    """The core projection; ``version`` normalized (a seed item may
    omit it, the store serves None — both mean 'never written')."""
    out = {k: record.get(k) for k in _PLACEMENT_CORE}
    out["version"] = record.get("version")
    return out


def _fail(report: list[str], table: str, expected, actual) -> None:
    report.append(f"    {table:<14} expected {expected!r}  "
                  f"actual {actual!r}  MISMATCH")


def _ok(report: list[str], table: str, expected) -> None:
    report.append(f"    {table:<14} {expected!r}  OK")


def migrate(dsn: str,
            *,
            placements_path: str | Path | None = None,
            users_path: str | Path | None = None,
            names_path: str | Path | None = None,
            audit_path: str | Path | None = None,
            discovery_path: str | Path | None = None,
            fresh: bool = False) -> LiveStore:
    """Build (or rebuild) the live store from the record. Returns it."""
    # -- refuse, by name, a store that already holds state --------------
    if fresh:
        _drop_store(dsn)
    else:
        _refuse_if_populated(dsn)

    # -- the sources, validated by the loaders the JSON path uses -------
    placements_doc = load_placements(placements_path)
    users_doc = load_users(users_path)
    names_doc = load_names(names_path)

    device_writes, user_writes, name_writes, skipped = \
        _fold_writes(audit_path)
    discovered_raw, malformed = _fold_discovered(discovery_path)

    # -- the oracle folds, on the same inputs ---------------------------
    placed_expected = fold_placements(
        placements_doc, device_writes,
        placements_doc["rooms"], placements_doc["snap_grid_m"])
    roster_expected, unapplied_users_expected = \
        fold_users(users_doc, user_writes)
    names_expected, unapplied_names_expected = \
        fold_names(names_doc, name_writes)

    # -- build ------------------------------------------------------------
    store = LiveStore(dsn)
    store.init_schema()
    store.import_layout(placements_doc["rooms"],
                        placements_doc["snap_grid_m"])
    store.import_vocab(users_doc["levels"],
                       users_doc.get("bindable_subjects"),
                       users_doc.get("notifications"))
    store.import_seed_placements(placements_doc.get("placements", []))
    store.import_seed_users(users_doc.get("users", []))
    store.import_seed_names(names_doc.get("names", {}))
    for device in discovered_raw:
        store.import_discovered(device, device.get("line"))
    store.note_malformed("sidecar_skipped", skipped)
    store.note_malformed("discovered_malformed", malformed)
    # The lanes' own sources, stamped — the twin's SQL-mode notes quote
    # the store's memory of where its rows came from, never a guess.
    # "" (not absent) means the lane was never configured at build.
    store.note_source("audit", audit_path)
    store.note_source("discovery", discovery_path)

    # -- the write lanes, in sidecar order, through the store's own ops --
    # Device and name records carry the fold's _line stamp; users never
    # do (the fold's own discipline — see the module docstring).
    for rec in device_writes:
        store.apply_device_write(rec, rec.get("_line"))
    for rec in user_writes:
        store.apply_user_write(rec, None)
    for rec in name_writes:
        store.apply_name_write(rec, rec.get("_line"))

    # -- reconcile, by name ------------------------------------------------
    report: list[str] = []
    ok = True

    def check(table: str, expected, actual) -> None:
        nonlocal ok
        if expected == actual:
            _ok(report, table, expected)
        else:
            _fail(report, table, expected, actual)
            ok = False

    check("rooms", len(placements_doc["rooms"]),
          len(store.read_state()["rooms"]))

    state = store.read_state()
    actual_placements = [_project_placement(p) for p in state["placements"]]
    expected_placements = [_project_placement(p) for p in placed_expected]
    check("placements", len(expected_placements), len(actual_placements))
    for exp, act in zip(expected_placements, actual_placements):
        if exp != act:
            _fail(report, "placement", exp, act)
            ok = False
    if len(expected_placements) == len(actual_placements) \
            and expected_placements != actual_placements:
        # zip hid a length mismatch above; name it too
        _fail(report, "placements(order)", "fold order", "store order")
        ok = False

    actual_users = [{"username": u["username"], "level": u["level"],
                     "subject": u["subject"]} for u in state["users"]]
    expected_users = [{"username": u["username"], "level": u.get("level"),
                       "subject": u.get("subject")}
                      for u in roster_expected]
    check("users", len(expected_users), len(actual_users))
    if expected_users != actual_users:
        _fail(report, "users(order+fields)", expected_users, actual_users)
        ok = False
    check("users_unapplied", unapplied_users_expected,
          state["unapplied_users"])

    check("names", names_expected, state["names"])
    check("names_unapplied", unapplied_names_expected,
          state["unapplied_names"])

    actual_devices = {d["device_id"]: d for d in state["discovered"]}
    expected_devices = {
        d["device_id"]: {"discovered_at": d.get("discovered_at"),
                         "emitter": d.get("emitter"),
                         "metrics": d.get("metrics") or [],
                         "line": d.get("line")}
        for d in discovered_raw}
    check("devices", len(expected_devices), len(actual_devices))
    for dev_id, exp in expected_devices.items():
        act = actual_devices.get(dev_id)
        if act is None or {k: act.get(k) for k in exp} != exp:
            _fail(report, f"device {dev_id}", exp, act)
            ok = False

    check("writes(journal)", len(device_writes) + len(user_writes)
          + len(name_writes), store.counts()["writes"])
    check("users_version",
          max([USER_VERSION_DEFAULT] + [w["version"] for w in user_writes]),
          state["users_version"])
    check("names_version",
          max([NAMES_VERSION_DEFAULT] + [w["version"] for w in name_writes]),
          state["names_version"])
    check("sidecar_skipped", skipped, state["sidecar_skipped"])
    check("discovered_malformed", malformed, state["discovered_malformed"])

    header = f"m9-migrate: {dsn_handle(dsn)} — rebuilt from the record"
    lines = [header,
             f"  seeds: rooms={len(placements_doc['rooms'])} "
             f"placements={len(placements_doc.get('placements', []))} "
             f"users={len(users_doc.get('users', []))}",
             f"  audit lane: {audit_path or '(none)'} — "
             f"devices={len(device_writes)} users={len(user_writes)} "
             f"names={len(name_writes)}",
             f"  discovery lane: {discovery_path or '(none)'} — "
             f"devices={len(discovered_raw)} malformed={malformed}",
             "  reconciliation:"]
    lines.extend(report)
    verdict = "PASS — store rebuilt, reconciled against the fold oracle" \
        if ok else "FAIL — the store does not match the record"
    lines.append(f"  {verdict}")
    text = "\n".join(lines)
    print(text)
    if not ok:
        raise StoreError(f"migration failed reconciliation for "
                         f"{dsn_handle(dsn)}")
    # -- the read-only consumer role (T3) --------------------------------
    # Created on the build path, converged on every rebuild: the
    # declared knob is authoritative (an empty knob is a named note,
    # never a guessed password). The canonical log is never touched —
    # this step writes the store's grants and nothing else.
    print(f"  {store.ensure_readonly_role(os.environ.get(RO_PASSWORD_ENV))}")
    return store


def _drop_store(dsn: str) -> None:
    """--fresh: drop the store's OWN table vocabulary, rebuild from
    the record. The hypertable cascades its continuous aggregates and
    the latest-wins view away with it; the policy jobs die with their
    aggregates. Nothing outside the vocabulary is touched — a database
    that happens to hold other things keeps them."""
    try:
        conn = psycopg.connect(dsn, autocommit=True, connect_timeout=5)
    except psycopg.Error as exc:
        raise StoreError(
            f"cannot reach the live store at {dsn_handle(dsn)}: {exc} "
            "— fix the DSN or build the database first") from exc
    try:
        with conn.cursor() as cur:
            # D9, done — the race is named, not papered over: the cagg
            # refresh jobs fire every minute, and a mid-flight refresh
            # updates catalog tuples the CASCADE drop deletes under it
            # ("tuple concurrently deleted"/"...updated", T1's
            # intermittent failure). Stop the racers FIRST — the refresh
            # policies are init_schema's own (re-added on every rebuild,
            # if_not_exists), so nothing is lost by dropping them here.
            # Anything ELSE in the job catalog (retention, compression,
            # job-stat history) is NOT the store's to delete —
            # init_schema does not re-add those, and a --fresh against a
            # live stack must not silently take its retention out.
            cur.execute(
                "SELECT to_regclass('_timescaledb_catalog.bgw_job')")
            if cur.fetchone()[0] is not None:
                cur.execute(
                    "SELECT id FROM _timescaledb_catalog.bgw_job "
                    "WHERE proc_name = "
                    "'policy_refresh_continuous_aggregate'")
                for (job_id,) in cur.fetchall():
                    cur.execute("SELECT delete_job(%s)", (job_id,))
            # The drop itself, residual window named: a refresh already
            # in flight when its job was deleted can still touch one
            # catalog tuple before it notices. Retry a few times (D9's
            # second door) before refusing — both observed variants
            # carry the same word.
            for attempt in range(5):
                try:
                    # CASCADE takes the dependent views/matviews with it
                    # — the latest-wins view and the three continuous
                    # aggregates all depend on readings.
                    cur.execute(
                        "DROP TABLE IF EXISTS readings CASCADE")
                    break
                except psycopg.Error as exc:
                    if "concurrently" not in str(exc) or attempt == 4:
                        raise
                    time.sleep(0.4)
            for table in ("rooms", "placements", "users", "names",
                          "devices", "lifecycle", "writes", "meta"):
                cur.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    except psycopg.Error as exc:
        raise StoreError(
            f"cannot drop the store at {dsn_handle(dsn)}: {exc}") from exc
    finally:
        conn.close()


def _refuse_if_populated(dsn: str) -> None:
    """A store that already holds state is refused by name — rebuilds
    are explicit (``--fresh``), never a side effect of pointing at an
    old database."""
    try:
        conn = psycopg.connect(dsn, autocommit=True, connect_timeout=5)
    except psycopg.Error as exc:
        # An unreachable database is NOT 'populated' — but it is also
        # not a store this build can open. Named, never guessed.
        raise StoreError(
            f"cannot reach the live store at {dsn_handle(dsn)}: {exc} "
            "— fix the DSN, or build the database first (m9-migrate "
            "creates the schema on first build)") from exc
    try:
        with conn.cursor() as cur:
            # The store's OWN schema (whatever search_path resolves) —
            # a stranger's tables in another schema are not this
            # store's to count (and not this step's to touch).
            cur.execute("SELECT current_schema()")
            schema = cur.fetchone()[0]
            cur.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = %s", (schema,))
            present = {row[0] for row in cur.fetchall()}
        # The store's OWN vocabulary only — a stranger's tables are not
        # this store's to count (and not this step's to touch).
        owned = present & set(_STORE_TABLES)
        if not owned:
            return  # an empty database — builds in place
        rows = 0
        with conn.cursor() as cur:
            for table in sorted(owned):
                cur.execute(f"SELECT COUNT(*) FROM {table}")
                rows += cur.fetchone()[0]
        if rows:
            raise StoreError(
                f"{dsn_handle(dsn)} already holds {rows} row(s) — the "
                "rebuild is "
                "explicit: pass --fresh to drop the store and rebuild "
                "from the record (the projection is regenerable; the "
                "record lives in the log and the sidecars)")
    except pg_errors.DatabaseError as exc:
        raise StoreError(
            f"{dsn_handle(dsn)} is not a live store (not a database, "
            f"or no schema): {exc}") from exc
    except StoreError:
        raise
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m9-migrate",
        description="Rebuild the TimescaleDB live store from the record "
                    "(seeds + audit sidecar + discovery sidecar), "
                    "reconciled row-for-row. The canonical log is never "
                    "touched.")
    parser.add_argument("--dsn", default=None,
                        help="the PG/Timescale store to build "
                             f"(default: ${DSN_ENV})")
    parser.add_argument("--placements", default=None,
                        help="placements seed (default: the repo seed)")
    parser.add_argument("--users", default=None,
                        help="users seed (default: the repo seed)")
    parser.add_argument("--names", default=None,
                        help="names seed (default: the repo seed)")
    parser.add_argument("--audit-log", default=None,
                        help="the audit-lane sidecar (write records)")
    parser.add_argument("--discovery-log", default=None,
                        help="the discovery sidecar (device births)")
    parser.add_argument("--fresh", action="store_true",
                        help="drop an existing store and rebuild it")
    args = parser.parse_args(argv)
    dsn = args.dsn or os.environ.get(DSN_ENV)
    if not dsn:
        print(f"error: no DSN — pass --dsn or set ${DSN_ENV} "
              "(the PG/Timescale store's connection string)",
              file=sys.stderr)
        return 1
    try:
        migrate(dsn,
                placements_path=args.placements,
                users_path=args.users,
                names_path=args.names,
                audit_path=args.audit_log,
                discovery_path=args.discovery_log,
                fresh=args.fresh)
    except StoreError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())