"""Shared fixtures for the m9 gates.

The parity corpus is the load-bearing fixture: ONE set of write
records, fed to BOTH the fold oracle (m4's folds, via a real sidecar
so ``_fold_writes`` stamps ``_line`` exactly like production) and the
store's apply ops. If the two ever disagree, the tests say so by
name — the wire contracts must stay byte-identical when storage moves
to SQL (m8's corpus, carried over record for record).

The substrate is new: the store tests need a live PG/Timescale.
``pg_dsn`` probes the DSN (env ``TWIN_PG_DSN``, default the compose
stack's service) and creates the test database on demand — with C
collation, because the wire's text orders are BYTE orders (the
parity corpus pins scan orders a locale collation could rearrange).
No server → every store test SKIPS BY NAME with the reason printed;
the skip count is in the run output, never hidden (mission T1).

The test database is ``twin_test``, never the stack's own store:
gates must not trash the projection the twin serves.
"""
from __future__ import annotations

import json
import os

import psycopg
import psycopg.conninfo
import pytest

from milestone_9_app.migrate import _drop_store
from milestone_9_app.store import LiveStore

# The env knob — the same name migrate.py, the stack, and the compose
# stack read (one knob, one name).
DSN_ENV = "TWIN_PG_DSN"

# The default: the compose stack's timescale service (T2's topology,
# loopback bind) — or the dev container standing in for it.
DEFAULT_DSN = "postgresql://postgres:postgres@127.0.0.1:5433/twin_test"

# The synthetic rooms — the repo seed's real extents (the parity test
# must not depend on a seed file drifting under it).
ROOMS = {
    "dock": [-5.2, -1.5, -1.5, 1.5],
    "cut": [-1.5, -1.5, 2.25, 1.5],
    "canning": [2.25, -1.5, 4.75, 1.5],
}
GRID = 0.25


def write_sidecar(path, records: list[dict]) -> None:
    """One JSON object per line — the audit lane's shape."""
    with open(path, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


# The corpus: every action, every unapplied case, the injection probe,
# and an out-of-order version (the counters are max(), never last()).
CORPUS = [
    # -- devices lane -------------------------------------------------
    {"at": "2026-12-31T10:00:00Z", "actor": "ops", "action": "place",
     "placement_id": "u-1", "device_id": "dev-1",
     "point": {"x": 1.0, "y": 0.5}, "profile_id": "p1",
     "config": {"a": 1}, "version": 1},
    {"at": "2026-12-31T10:01:00Z", "actor": "ops", "action": "move",
     "placement_id": "u-1", "device_id": "dev-1",
     "point": {"x": 2.5, "y": 0.5}, "version": 2},
    {"at": "2026-12-31T10:02:00Z", "actor": "ops", "action": "config",
     "placement_id": "u-1", "device_id": "dev-1",
     "config": {"a": 2, "b": None}, "version": 3},
    # move of an item that is not there — journaled unapplied, no state
    {"at": "2026-12-31T10:03:00Z", "actor": "ops", "action": "move",
     "placement_id": "ghost", "device_id": "dev-9",
     "point": {"x": 3.0, "y": 0.5}, "version": 4},
    # place with a malformed point — fold skips, store journals
    {"at": "2026-12-31T10:04:00Z", "actor": "ops", "action": "place",
     "placement_id": "u-bad", "device_id": "dev-2",
     "point": "not-an-object", "version": 5},
    # a second item, then the first one removed (history masked), then
    # re-placed (a NEW item, fresh chain)
    {"at": "2026-12-31T10:05:00Z", "actor": "ops", "action": "place",
     "placement_id": "u-2", "device_id": "dev-2",
     "point": {"x": 0.0, "y": 0.0}, "version": 6},
    {"at": "2026-12-31T10:06:00Z", "actor": "ops", "action": "remove",
     "placement_id": "u-1", "device_id": "dev-1", "version": 7},
    # remove of an absent item — a no-op, applied, never a failure
    {"at": "2026-12-31T10:07:00Z", "actor": "ops", "action": "remove",
     "placement_id": "absent", "device_id": "dev-9", "version": 8},
    {"at": "2026-12-31T10:08:00Z", "actor": "ops", "action": "place",
     "placement_id": "u-1", "device_id": "dev-1",
     "point": {"x": 1.0, "y": -0.5}, "version": 9},
    # the injection probe — a placement id that is a SQL statement
    {"at": "2026-12-31T10:09:00Z", "actor": "ops", "action": "place",
     "placement_id": "'; DROP TABLE placements; --", "device_id": "dev-3",
     "point": {"x": -1.0, "y": 0.25}, "version": 10},
    # -- users lane ----------------------------------------------------
    {"at": "2026-12-31T11:00:00Z", "actor": "ops", "action": "add",
     "username": "mike", "level": "engineer", "subject": "spBv1.0/mike",
     "version": 1},
    {"at": "2026-12-31T11:01:00Z", "actor": "ops", "action": "add",
     "username": "ana", "level": "operator", "subject": "spBv1.0/ana",
     "version": 2},
    # duplicate add — unapplied, named
    {"at": "2026-12-31T11:02:00Z", "actor": "ops", "action": "add",
     "username": "mike", "level": "viewer", "subject": "spBv1.0/mike",
     "version": 3},
    {"at": "2026-12-31T11:03:00Z", "actor": "ops", "action": "rename",
     "username": "mike", "new_username": "mp", "version": 4},
    # rename of a stranger — unapplied, named
    {"at": "2026-12-31T11:04:00Z", "actor": "ops", "action": "rename",
     "username": "ghost", "new_username": "x", "version": 5},
    # rename onto a taken name — unapplied, named
    {"at": "2026-12-31T11:05:00Z", "actor": "ops", "action": "rename",
     "username": "ana", "new_username": "mp", "version": 6},
    {"at": "2026-12-31T11:06:00Z", "actor": "ops", "action": "remove",
     "username": "ana", "version": 7},
    # remove of a stranger — unapplied, named
    {"at": "2026-12-31T11:07:00Z", "actor": "ops", "action": "remove",
     "username": "nobody", "version": 8},
    # an out-of-order version: the counters are max(), never last()
    {"at": "2026-12-31T11:08:00Z", "actor": "ops", "action": "add",
     "username": "'; DROP TABLE users; --", "level": "viewer",
     "subject": None, "version": 3},
    # -- names lane ----------------------------------------------------
    {"at": "2026-12-31T12:00:00Z", "actor": "ops", "action": "set",
     "target": {"kind": "room", "id": "dock"}, "name": "  Receiving  ",
     "version": 1},
    # a set with no usable name — unapplied, named
    {"at": "2026-12-31T12:01:00Z", "actor": "ops", "action": "set",
     "target": {"kind": "room", "id": "cut"}, "name": "   ", "version": 2},
    {"at": "2026-12-31T12:02:00Z", "actor": "ops", "action": "set",
     "target": {"kind": "device", "id": "dev-1"},
     "name": "'; DROP TABLE names; --", "version": 3},
    # clear of something never named — unapplied, named
    {"at": "2026-12-31T12:03:00Z", "actor": "ops", "action": "clear",
     "target": {"kind": "room", "id": "nowhere"}, "version": 4},
    {"at": "2026-12-31T12:04:00Z", "actor": "ops", "action": "set",
     "target": {"kind": "room", "id": "cut"}, "name": "Cutting",
     "version": 5},
]

# A malformed device write (shapeless: no placement_id) — counted in
# sidecar_skipped, never keyed into an item.
SHAPELESS = [
    {"at": "2026-12-31T13:00:00Z", "actor": "ops", "action": "place",
     "device_id": "dev-x", "point": {"x": 0.0, "y": 0.0}, "version": 1},
]


@pytest.fixture(scope="session")
def pg_dsn():
    """The test DSN — probed once, created on demand, skipped by name.

    No server → every test that asks for this fixture SKIPS with the
    reason printed (mission T1: the skip count is in the run output,
    never hidden). The database, when it must be created, carries C
    collation: the wire's text orders are byte orders, and a locale
    collation could rearrange the very scan orders the parity corpus
    pins (template0 is the only template that allows it).

    The probe rides the MAINTENANCE database ('postgres', always
    present): connecting to a database that does not exist yet surfaces
    as a generic OperationalError — the server answers, the database
    simply isn't there — so the fixture checks pg_database and creates
    what's missing instead of guessing from error classes.
    """
    dsn = os.environ.get(DSN_ENV, DEFAULT_DSN)
    params = psycopg.conninfo.conninfo_to_dict(dsn)
    maint = psycopg.conninfo.make_conninfo(**{**params, "dbname": "postgres"})
    dbname = params.get("dbname", "twin_test")
    try:
        with psycopg.connect(maint, autocommit=True,
                             connect_timeout=3) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_database WHERE datname = %s",
                            (dbname,))
                exists = cur.fetchone() is not None
            if not exists:
                # CREATE DATABASE takes no bound values (an identifier,
                # not a parameter — and it cannot run inside a
                # transaction, hence autocommit above), so the name is
                # quoted as an identifier: the repo's parameterization
                # discipline, in the one place a placeholder is
                # impossible.
                conn.execute(
                    psycopg.sql.SQL(
                        "CREATE DATABASE {} TEMPLATE template0 "
                        "LC_COLLATE 'C' LC_CTYPE 'C'"
                    ).format(psycopg.sql.Identifier(dbname)))
    except psycopg.Error as exc:
        pytest.skip(
            f"store tests need the PG/Timescale test substrate: cannot "
            f"reach {dsn} ({exc.__class__.__name__}: {exc}) — bring the "
            f"5433 test store up (the docker run command is pinned in "
            f"deploy/compose.yaml's timescale ports comment) or set "
            f"${DSN_ENV} to a reachable store; nothing here skips "
            f"silently")
    return dsn


@pytest.fixture
def clean_dsn(pg_dsn):
    """The test DSN with the store's OWN vocabulary dropped — every
    test that builds a store builds it from scratch, so no test
    inherits another's rows (the shared twin_test database is one
    database; the per-test discipline is the drop, not the file)."""
    _drop_store(pg_dsn)
    return pg_dsn


@pytest.fixture
def seeded_store(pg_dsn):
    """A store holding the repo's room extents + the empty seeds.

    Fresh per test: the store's own table vocabulary is dropped first
    (the same --fresh discipline migrate uses) — a gate that inherits
    the last test's rows is a gate that proves nothing.
    """
    _drop_store(pg_dsn)
    store = LiveStore(pg_dsn)
    store.init_schema()
    store.import_layout(ROOMS, GRID)
    store.import_vocab(["viewer", "operator", "engineer"],
                       ["spBv1.0/%"], {"on_ack": True})
    store.import_seed_placements([])
    store.import_seed_users([])
    store.import_seed_names({})
    return store


@pytest.fixture
def corpus_sidecar(tmp_path):
    """The corpus written to a real audit sidecar (so _fold_writes
    stamps _line exactly like production), plus the shapeless record
    folded in after it."""
    path = tmp_path / "audit.jsonl"
    write_sidecar(path, CORPUS + SHAPELESS)
    return path