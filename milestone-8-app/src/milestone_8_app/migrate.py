"""The explicit import step (T1): record -> SQLite, reconciled row-for-row.

``m8-migrate`` builds ``run/twin.db`` from the stack's SOURCES — the repo
seed docs, the audit-lane sidecar, the discovery sidecar — and then
RECONCILES: every table's state is compared against the fold oracle
(m4's ``fold_placements`` / ``fold_users`` / ``fold_names`` /
``_fold_discovered``, lifted wholesale — the oracle IS the fold, not a
second opinion of it). A row lost or invented in the build fails the
step loudly, by name, exit 1. The canonical log is never touched (this
step does not read it).

Why the folds are lifted instead of reimplemented: the wire contracts
must stay byte-identical when storage moves to SQL, so the migration's
oracle cannot be a paraphrase. It is the same functions the JSON path
runs, applied to the same inputs. The store's ``apply_*`` ops mirror
them record-for-record; the parity test pins the two against each
other, and this step's reconciliation is the runtime proof.

The users lane's journal rows carry ``line = NULL``: ``_fold_writes``
stamps ``_line`` on device and name records only (the users fold has
never consumed a line), and the migration refuses to fabricate a
provenance the fold itself does not track. The gateway's live mirror
passes the sidecar line it appended at — the journal states what each
path honestly knows.

Rebuild semantics: a store with ANY rows is refused (name the count)
unless ``--fresh`` — the rebuild is explicit, never a side effect. A
fresh or empty store builds in place. ``--fresh`` removes the db file
(and its WAL siblings) first: the store is a rebuildable projection;
the record lives in the log and the sidecars.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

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

from .store import LiveStore, StoreError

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


def migrate(db_path: str | Path,
            *,
            placements_path: str | Path | None = None,
            users_path: str | Path | None = None,
            names_path: str | Path | None = None,
            audit_path: str | Path | None = None,
            discovery_path: str | Path | None = None,
            fresh: bool = False) -> LiveStore:
    """Build (or rebuild) the live store from the record. Returns it."""
    db_path = Path(db_path)

    # -- refuse, by name, a store that already holds state --------------
    if db_path.exists():
        if fresh:
            for sibling in (db_path,
                            db_path.with_name(db_path.name + "-wal"),
                            db_path.with_name(db_path.name + "-shm")):
                sibling.unlink(missing_ok=True)
        else:
            _refuse_if_populated(db_path)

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
    store = LiveStore(db_path)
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

    header = f"m8-migrate: {db_path} — rebuilt from the record"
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
        raise StoreError(f"migration failed reconciliation for {db_path}")
    return store


def _refuse_if_populated(db_path: Path) -> None:
    """A store that already holds state is refused by name — rebuilds
    are explicit (``--fresh``), never a side effect of pointing at an
    old file."""
    try:
        conn = sqlite3.connect(db_path)
    except sqlite3.Error as exc:
        raise StoreError(
            f"{db_path} exists but is not a readable database: {exc} — "
            "remove it or pass --fresh") from exc
    try:
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")]
        if not tables:
            return  # an empty file — builds in place
        rows = 0
        for table in tables:
            rows += conn.execute(
                f"SELECT COUNT(*) FROM '{table}'").fetchone()[0]
        if rows:
            raise StoreError(
                f"{db_path} already holds {rows} row(s) — the rebuild is "
                "explicit: pass --fresh to remove the store and rebuild "
                "from the record (the projection is regenerable; the "
                "record lives in the log and the sidecars)")
    except sqlite3.DatabaseError as exc:
        raise StoreError(
            f"{db_path} is not a live store (not a database, or no "
            f"schema): {exc}") from exc
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="m8-migrate",
        description="Rebuild the SQLite live store from the record "
                    "(seeds + audit sidecar + discovery sidecar), "
                    "reconciled row-for-row. The canonical log is never "
                    "touched.")
    parser.add_argument("--db", default="run/twin.db",
                        help="the live store to build (default: run/twin.db)")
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
                        help="remove an existing store and rebuild it")
    args = parser.parse_args(argv)
    try:
        migrate(args.db,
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