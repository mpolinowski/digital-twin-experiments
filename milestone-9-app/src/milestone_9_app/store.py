"""The TimescaleDB live store (T1): state beneath the log, never
instead of it.

One Postgres/Timescale database holds the stack's LIVE state: room
extents, placed devices, the user roster, display names, the
discovered pool, the ingestion lane's readings and lifecycle. The
canonical log stays the immutable record; the audit sidecar stays the
record of decisions. This store is the PROJECTION: every row was
folded from a source (a repo seed, an audit-sidecar record, a
discovery record), and the whole store can be rebuilt from those
sources at any time (``migrate.py`` — m1's replay-rebuild discipline,
live-store flavor, new substrate).

The swap from m8's SQLite is a SUBSTRATE change, not a semantics
change. The wire contracts the m7/m8 surface consumes are
byte-identical: same documents, same key order, same fold semantics,
same ``unapplied`` reason strings. What changes is what lives
underneath:

- **Hypertable** ``readings`` (device_id, metric, value, quality,
  ts): time-partitioned, so the time series grows by CHUNK, not by
  table. m8's latest-wins ``readings`` becomes the ``readings_latest``
  view — a ``DISTINCT ON`` over the hypertable — so the wire contract
  (latest reading per device+metric) is unchanged while the raw
  history stays queryable (the telemetry lane's windowed reads ride
  there). ``quality`` rides as a NAMED SEAM: the PoC's JSON wire
  carries no quality flag (Sparkplug B does), so this lane stores
  NULL — the column exists because the substrate must not need a
  schema change when the wire grows one.
- **Continuous aggregates** ``readings_1m`` / ``readings_10m`` /
  ``readings_1h``: the windowed throughput chart's adaptive buckets
  fold from these instead of re-scanning raw rows. They refresh on a
  policy installed at init (idempotent); the knobs are named below,
  not magic.
- **Plain tables** ported 1:1 from ``sqlite/2``: rooms, placements,
  users, names, devices, lifecycle, writes, meta. Same columns, same
  fold semantics.

Four disciplines, inherited and load-bearing (m8's, verbatim where
the substrate allows):

1. **Parameterized queries, only.** Every access path in this module
   binds its values; no SQL is ever built by string concatenation.
   The injection probe (``'; DROP TABLE names; --`` as a name value)
   is stored inert and served back verbatim — a gate criterion, not
   a hope.
2. **One fold, one semantics.** The write ops below (``apply_*``)
   apply records with EXACTLY the semantics of m4's
   ``fold_placements`` / ``fold_users`` / ``fold_names`` — same state
   changes, same ``unapplied`` reason strings, same version
   arithmetic. The parity test pins the two against each other (and
   against m8's SQLite store, the previous substrate) on a shared
   corpus; a fold that drifts here fails the test, not silently.
   (This module stays independent of m4 at runtime — it cannot import
   m4's fold; the test can.)
3. **The journal is the provenance.** Every well-shaped write record
   that touches the store lands in ``writes`` (line, actor, action,
   version, applied, reason) in the SAME transaction as its state
   change. The twin's ``unapplied`` notes fold from the journal; the
   record's ``inputs_used`` chains live on the placement rows. A
   projection can lag; a projection that cannot say what it applied
   is a lie.
4. **JSON blobs ride as TEXT, never JSONB.** JSONB would parse,
   reorder keys, and normalize whitespace — the fold serves dicts in
   their record's own order (an ``inputs_used`` entry is ``{line,
   action, version}``, a config keeps the sidecar's key order), and a
   projection that reorders keys serves a different wire. The bytes
   stored are the bytes served. This is m8's ``_dumps`` trap,
   re-pinned on the new substrate.

Concurrency: every op opens its own connection (PG's concurrency
makes m8's WAL dance unnecessary, not harder — the gateway writes and
the twin read from different threads without ever sharing a
connection). Writes run inside ONE explicit transaction that covers
BOTH the state change and its journal row — the two can never
disagree about a record. The check-then-write ops relied on m8's
``BEGIN IMMEDIATE`` for cross-writer atomicity; the lanes that hold
those guarantees serialize ABOVE this store — the gateway's
``_WRITE_LOCK`` across every write decision and its mirror call, the
bridge's single paho thread for the readings lane — and a read-committed
transaction here is exactly as safe for them. A second writer would
need the row locks the single-writer assumption never needed.

Schema versioning (m6's discipline): the store stamps ``meta.schema``
with the version it serves and refuses — by name — any database
stamped with a version this build does not serve. Unknown versions
are named, never guessed. ``timescale/1`` is the substrate stamp;
a ``sqlite/2`` database is not this store's to open (rebuild with
``m9-migrate``), and so is any stranger's.
"""
from __future__ import annotations

import json
import logging
import re
from contextlib import contextmanager
from datetime import datetime, timezone

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

# T6's observability seam: the store's own voice, on the m9 logger
# hierarchy (stack.py/twin.py install the JSON handler at their door —
# this module names NO formatter and imports NO observability package:
# the store stays a plain library, and the log it writes is the stack's
# choice, not its dependency).
LOG = logging.getLogger("m9.store")

SCHEMA = "timescale/1"


def dsn_handle(dsn: str) -> str:
    """The DSN's address+database — WHERE the store is, never WITH
    WHAT (a password must never ride a log line). This is the ONLY
    way any module renders a DSN into text: banners, error messages,
    CLI reports — every one of them rides this. Unparseable DSNs
    degrade to 'unnamed': the log's job is the fact, not the string."""
    try:
        parts = psycopg.conninfo.conninfo_to_dict(dsn)
    except psycopg.Error:
        return "unnamed"
    # conninfo splits host and port — the ADDRESS is both, or two
    # stores on one host are indistinguishable in the log.
    host = parts.get("host") or "localhost"
    if parts.get("port"):
        host = f"{host}:{parts['port']}"
    return "/".join(filter(None, (host, parts.get("dbname"))))

# The version floors — the seeds ARE version 1. Mirrors m4's
# USER_VERSION_DEFAULT / NAMES_VERSION_DEFAULT and the gateway's
# constants (the r1 drift test pins the gateway's copy). The users and
# names docs carry ONE counter over the whole doc: every well-shaped
# record advances it, applied or not (the fold counts every record the
# lane could SHAPE, whether the roster could apply it).
USER_VERSION_DEFAULT = 1
NAMES_VERSION_DEFAULT = 1

# Lane names in the journal — the three write lanes, as the audit
# sidecar classifies them.
LANE_DEVICES = "devices"
LANE_USERS = "users"
LANE_NAMES = "names"

# The continuous aggregates' refresh knobs — named here so a tuning
# pass is a one-line change, never a hunting trip. start_offset is
# the history a policy refreshes per run (a restart does not silently
# stop at 'now'); end_offset keeps the freshest bucket OUT of the
# policy's hands so the raw lane owns it; the schedule is the cadence.
_CAGG_SPECS = (
    ("readings_1m", "1 minute"),
    ("readings_10m", "10 minutes"),
    ("readings_1h", "1 hour"),
)
_CAGG_REFRESH = {"start_offset": "30 days", "end_offset": "1 minute",
                 "schedule_interval": "1 minute"}

# The windowed lane's bucket vocabulary (T3): the grain a chart asks
# for -> the continuous aggregate it folds from, and the grain's width
# in seconds (the pure fold's boundary arithmetic). FIXED literal maps
# — the table name interpolated into a read is chosen from these
# three, never from caller input (the same discipline counts() carries
# over _TABLES). The m4 lane names the same grains on the wire.
_CAGG_BY_BUCKET = {"1m": "readings_1m",
                   "10m": "readings_10m",
                   "1h": "readings_1h"}
_CAGG_SECONDS = {"1m": 60, "10m": 600, "1h": 3600}

# The compression layout (T3): the columnstore's segmentby/orderby are
# the STORE's schema design, not policy data — the policy file carries
# intervals only. segmentby the two low-cardinality keys every query
# filters on, orderby the partition column descending (cold chunks are
# read oldest-window-first; the raw lane's newest-first probe never
# touches a compressed chunk anyway — the hot window covers it).
_COMPRESS_SEGMENTBY = "device_id, metric"
_COMPRESS_ORDERBY = "ts DESC"

# Interval grammar for policy-driven retention (T3): Timescale interval
# literals, validated against this before they ride into an INTERVAL
# cast — the policy FILE is data, and data is checked at the boundary
# like every other input (fail-closed, named).
_INTERVAL_RE = re.compile(r"^\d+ (?:seconds?|minutes?|hours?|days?|weeks?)$")

# The read-only consumer role (T3) — the hook Grafana will use later.
# One name, one discipline: SELECT-only, created by the store's build
# path and refreshed by every bootstrap up. The password rides an env
# knob (never a default): an empty knob is a named note, never a
# silently absent role.
RO_ROLE = "twin_ro"
RO_PASSWORD_ENV = "TWIN_RO_PASSWORD"

# The store's table vocabulary — counts() reconciles over exactly
# these, and migrate's fresh-rebuild drops exactly these. A fixed
# literal vocabulary, never caller input.
_TABLES = ("rooms", "placements", "users", "names", "devices",
           "readings", "lifecycle", "writes", "meta")

# Split into individual statements on purpose: each runs in the SAME
# writer transaction, and the hypertable/cagg steps are function calls
# that need their own statement boundaries (a script runner would
# hide the transaction from us).
_SCHEMA_STATEMENTS = (
    # The extension first — the hypertable and the continuous
    # aggregates below are built by it. The image ships it; the
    # preload is the image's business, the IF NOT EXISTS is ours.
    "CREATE EXTENSION IF NOT EXISTS timescaledb",
    """
    CREATE TABLE IF NOT EXISTS meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rooms (
        name TEXT PRIMARY KEY,
        x0   DOUBLE PRECISION NOT NULL,
        y0   DOUBLE PRECISION NOT NULL,
        x1   DOUBLE PRECISION NOT NULL,
        y1   DOUBLE PRECISION NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS placements (
        placement_id TEXT PRIMARY KEY,
        device_id    TEXT NOT NULL,
        point        TEXT NOT NULL,
        profile_id   TEXT,
        config       TEXT,
        version      INTEGER,
        inputs_used  TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS users (
        username TEXT PRIMARY KEY,
        level    TEXT,
        subject  TEXT,
        seq      INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS names (
        kind      TEXT NOT NULL,
        target_id TEXT NOT NULL,
        label     TEXT NOT NULL,
        -- The explicit rowid: m8's SQLite names table rode the implicit
        -- rowid for its scan order (insertion order — first position
        -- kept on overwrite, new position after clear+set), and the
        -- wire's names dict keys in THAT order. PG has no rowid, so the
        -- order is a column: identity seq, never touched by the
        -- upsert's DO UPDATE (an overwrite keeps its position).
        seq       BIGINT GENERATED ALWAYS AS IDENTITY,
        PRIMARY KEY (kind, target_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS devices (
        device_id     TEXT PRIMARY KEY,
        discovered_at TEXT,
        emitter       TEXT,
        metrics       TEXT NOT NULL,
        source_line   INTEGER,
        state         TEXT,
        last_seen     TEXT,
        -- T5's template binding: the template_id the device's NBIRTH
        -- hint validated against the registry. NULL is the honest fact
        -- for every device born before T5 (or born hintless) — the
        -- column is ADDITIVE (the stamp stays: no contract shape
        -- changed), and a hintless rebirth NEVER nulls it (COALESCE
        -- in note_birth: a birth binds or reaffirms; absence is not
        -- a retraction).
        template_id   TEXT,
        -- The explicit rowid (same discipline as names): m8's devices
        -- scan rode the rowid — the discovered pool's wire order is
        -- first-arrival order, kept across rebirth's in-place update.
        seq           BIGINT GENERATED ALWAYS AS IDENTITY
    )
    """,
    # T5's binding column for stores built BEFORE it: idempotent, and
    # it rides init_schema (m9-migrate) — the honest migration path.
    # require_built checks the stamp only; DDL is the build's business,
    # never a reader's.
    "ALTER TABLE devices ADD COLUMN IF NOT EXISTS template_id TEXT",
    """
    CREATE TABLE IF NOT EXISTS lifecycle (
        seq       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        at        TEXT NOT NULL,
        device_id TEXT,
        event     TEXT NOT NULL,
        detail    TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS writes (
        seq     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        line    INTEGER,
        at      TEXT,
        actor   TEXT,
        lane    TEXT NOT NULL,
        action  TEXT,
        version INTEGER,
        payload TEXT NOT NULL,
        applied INTEGER NOT NULL,
        reason  TEXT
    )
    """,
    # -- the hypertable: the time series proper -------------------------
    # value rides as a JSON scalar blob (TEXT — wire fidelity, never
    # JSONB); ts is the INSTANT (timestamptz — the hypertable's
    # partitioning column and the order of every time query); ts_text
    # is the wire's OWN WORD, served verbatim on the readings lane
    # (an instant normalized in SQL and served back re-spelled is a
    # different wire); quality is the named seam (NULL from this lane
    # — the PoC wire carries no quality flag); value_num is the
    # derived numeric index the aggregates fold (NULL for bool/string
    # scalars — the wire value never changes, the index only aids).
    # The PK includes ts — the partitioning column — because that is
    # what a hypertable's unique index must carry.
    """
    CREATE TABLE IF NOT EXISTS readings (
        device_id TEXT NOT NULL,
        metric    TEXT NOT NULL,
        value     TEXT NOT NULL,
        quality   TEXT,
        value_num DOUBLE PRECISION,
        ts        TIMESTAMPTZ NOT NULL,
        ts_text   TEXT NOT NULL,
        -- The arrival counter: m8's readings rows kept their rowid
        -- (first-arrival order of each device+metric pair, in-place
        -- updates kept the position), and the wire's readings dict
        -- keys in that order. Identity seq reproduces it on PG —
        -- assigned at INSERT, monotonic across chunks (the first
        -- reading of a pair, not the latest, carries the order).
        seq       BIGINT GENERATED ALWAYS AS IDENTITY,
        PRIMARY KEY (device_id, metric, ts)
    )
    """,
    "SELECT create_hypertable('readings', 'ts', if_not_exists => TRUE)",
    # -- the continuous aggregates: adaptive buckets pre-folded ---------
    # last(value, ts) is the last NON-NULL value by instant — the
    # raw lane's own latest-wins rule, at bucket grain. count(*) is
    # the throughput the chart's adaptive buckets fold from.
    *(f"""
    CREATE MATERIALIZED VIEW IF NOT EXISTS {name}
    WITH (timescaledb.continuous) AS
    SELECT device_id, metric,
           time_bucket('{bucket}', ts) AS bucket,
           count(*)             AS n,
           avg(value_num)       AS avg_value,
           min(value_num)       AS min_value,
           max(value_num)       AS max_value,
           last(value, ts)      AS last_value
    FROM readings
    GROUP BY device_id, metric, bucket
    WITH NO DATA
    """ for name, bucket in _CAGG_SPECS),
    # -- the refresh policies (idempotent; knobs named above) -----------
    *(f"""
    SELECT add_continuous_aggregate_policy(
        '{name}',
        start_offset      => INTERVAL '{off}',
        end_offset        => INTERVAL '{off_end}',
        schedule_interval => INTERVAL '{sched}',
        if_not_exists     => TRUE)
    """ for name, _ in _CAGG_SPECS
        for off, off_end, sched in
        ((_CAGG_REFRESH["start_offset"], _CAGG_REFRESH["end_offset"],
          _CAGG_REFRESH["schedule_interval"]),)),
    # -- the latest-wins view: m8's readings table, re-expressed -------
    # DISTINCT ON (device_id, metric) ORDER BY ts DESC — the latest
    # instant per device+metric. Ties cannot occur: the lane refuses a
    # reading that does not strictly advance the stored instant (the
    # first writer of an instant keeps it, m8's strict '>' rule), so
    # (device_id, metric) holds exactly one row per distinct instant.
    # ts_text rides as 'ts' — the wire's own word, verbatim.
    """
    CREATE OR REPLACE VIEW readings_latest AS
    SELECT DISTINCT ON (device_id, metric)
           device_id, metric, value, ts_text AS ts
    FROM readings
    ORDER BY device_id, metric, ts DESC
    """,
)

# meta keys this store owns. The vocabularies (levels, bindable
# subjects, notifications) ride meta as JSON: they are read whole,
# never queried per-row, and one honest row beats a table with one
# column.
_META_VOCAB = ("levels", "bindable_subjects", "notifications")


class StoreError(ValueError):
    """The store refused: unknown schema, malformed record, bad input."""


def _dumps(value) -> str:
    """JSON for every stored blob — faithful to the source's key
    order, no NaN. NOT sort_keys: the fold serves dicts in their
    record's own order (an inputs_used entry is ``{line, action,
    version}``, a config keeps the sidecar's key order), and a
    projection that reorders keys serves a different wire — dict ==
    would pass while the bytes diverged. Same input -> same bytes
    either way: determinism never needed a sort, fidelity does."""
    return json.dumps(value, allow_nan=False)


def _parse_stamp(stamp: str, what: str) -> datetime:
    """An ISO stamp as an aware instant — stamps are compared as
    INSTANTS, never as strings. String order lies across offset
    spellings ("…T10:00:00Z" vs "…T09:00:00+01:00" sort backwards
    against their own instants), and a stamp that does not parse at
    all ("zzz") outranks every honest stamp in a string comparison —
    pinning a metric forever. Naive stamps are UTC: the lane's
    convention is that every stamp this repo writes carries an
    offset, and a bare one is read as the zero meridian's. Unparseable
    stamps are refused BY NAME — a comparison against garbage is a
    guess, and the lane never guesses."""
    try:
        parsed = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        raise StoreError(
            f"{what} stamp {stamp!r} is not ISO-8601 — the lane compares "
            "stamps as instants, not strings; a stamp that cannot be "
            "parsed cannot order anything") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


# ---------------------------------------------------------------------------
# the cagg oracle (T3) — the continuous aggregates' fold, in pure Python
# ---------------------------------------------------------------------------
def _bucket_floor(ts: datetime, seconds: int) -> datetime:
    """time_bucket's own boundary, re-expressed: the EPOCH floor.

    Verified against the live 2.32.3: time_bucket('1 hour', ...) puts
    23:45 UTC in 23:00, and the SAME instant under a +05:30 session
    still lands in 23:00 UTC — the boundary is the epoch's, not the
    session's, for grains that divide the hour cleanly (all three of
    the store's do). Floor, then read back as an aware UTC instant:
    equal instants compare equal to what psycopg returns from the
    hypertable's timestamptz."""
    epoch = int(ts.timestamp())
    return datetime.fromtimestamp(epoch - epoch % seconds,
                                  tz=timezone.utc)


def fold_readings(rows, bucket: str) -> list[dict]:
    """The raw fold — the cagg's SQL, re-expressed exactly.

    One dict per (device, metric, bucket): ``n`` the throughput,
    ``avg_value``/``min_value``/``max_value`` over the DERIVED numeric
    index (NULL for bool/string scalars — SQL's avg/min/max ignore
    NULLs, so an all-NULL bucket folds to NULLs, never to zero), and
    ``last_value`` the wire blob at the greatest instant (ties cannot
    occur — the PK carries ts — first-seen keeps any that somehow
    arrive). Output sorted by (bucket, device_id, metric): the order
    both sides of a parity comparison impose — bucket-first, the chart's
    own reading order — so the cagg's answer and this fold's answer
    are list-equal, not just set-equal.

    This is the ORACLE the continuous aggregates are checked against
    (T3's shared-corpus test) — the cagg's SQL and this function must
    never drift, and the test says so, loudly."""
    seconds = _CAGG_SECONDS.get(bucket)
    if seconds is None:
        raise StoreError(
            f"bucket {bucket!r} is not one of the store's grains "
            f"({', '.join(sorted(_CAGG_SECONDS))})")
    groups: dict[tuple, list] = {}
    for row in rows:
        key = (row["device_id"], row["metric"],
               _bucket_floor(row["ts"], seconds))
        groups.setdefault(key, []).append(row)
    out: list[dict] = []
    for (device_id, metric, bkt), group in groups.items():
        nums = [r["value_num"] for r in group
                if r["value_num"] is not None]
        best = group[0]
        for row in group[1:]:
            if row["ts"] > best["ts"]:
                best = row
        out.append({
            "device_id": device_id,
            "metric": metric,
            "bucket": bkt,
            "n": len(group),
            "avg_value": (sum(nums) / len(nums)) if nums else None,
            "min_value": min(nums) if nums else None,
            "max_value": max(nums) if nums else None,
            "last_value": best["value"],
        })
    out.sort(key=lambda r: (r["bucket"], r["device_id"], r["metric"]))
    return out


class LiveStore:
    """The live store: one PG/Timescale database, per-op connections.

    Every operation opens its own connection (PG's concurrency makes
    m8's per-op-connection-under-WAL cheap in a way SQLite needed
    PRAGMAs for: the gateway writes and the twin reads from different
    threads, and a connection is not shared state). Writes run inside
    one explicit transaction that covers BOTH the state change and its
    journal row — the two can never disagree about a record.
    """

    def __init__(self, dsn: str):
        self.dsn = dsn

    # -- lifecycle -------------------------------------------------------
    @contextmanager
    def _conn(self, writer: bool = False):
        conn = psycopg.connect(self.dsn, autocommit=True,
                               row_factory=dict_row, connect_timeout=5)
        try:
            if writer:
                # One explicit transaction per write op: the state
                # change and its journal row commit together (or not
                # at all). psycopg3's transaction() rolls back on ANY
                # exception raised inside — including the StoreError
                # refusals — so a refused op leaves nothing behind.
                with conn.transaction():
                    yield conn
            else:
                yield conn
        finally:
            conn.close()

    def init_schema(self) -> None:
        """Create the schema if absent; stamp it; refuse a stranger.

        Idempotent (``IF NOT EXISTS`` / ``CREATE OR REPLACE`` /
        ``if_not_exists =>`` everywhere). A database stamped with a
        version this build does not serve is refused BY NAME — never
        opened, never guessed at (m6's versioning discipline: old
        logs replay under the new schema; unknown versions are named).
        """
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            for statement in _SCHEMA_STATEMENTS:
                conn.execute(statement)
            self._meta_set(conn, "schema", SCHEMA)

    def require_built(self) -> None:
        """The store must EXIST and carry its schema stamp (m9 T1).

        Readers open the projection; they never fabricate one. An
        unreachable database, a database that was never built, and a
        stamped stranger are all named errors: a twin silently serving
        empty state from a typo'd DSN is a lie with extra steps.
        Called by the entry points (m9-gateway) at startup, before a
        single request is served.
        """
        try:
            with self._conn() as conn:
                self._require_stamp(conn)
        except StoreError:
            raise
        except psycopg.Error as exc:
            raise StoreError(
                f"cannot reach the live store at {dsn_handle(self.dsn)} "
                "— build it first with m9-migrate (the store is a "
                "projection of the record; a reader never fabricates "
                "one)") from exc
        # T6's seam: the store's own voice at the door — opened is a
        # fact worth one JSON line (which store, which schema). The
        # DSN rides as address+database only: never WITH WHAT.
        LOG.info("store open — schema stamp served",
                 extra={"fields": {"store": dsn_handle(self.dsn),
                                   "schema": SCHEMA}})

    def _require_stamp(self, conn) -> None:
        """The schema stamp must be present and served — an unstamped
        database was never built (refuse by name), and a stranger's
        stamp is named by ``_assert_schema`` (never opened, never
        guessed at). The read surface calls this too: a projection is
        never fabricated from an empty database, at any door."""
        self._assert_schema(conn)
        if self._meta_get(conn, "schema") is None:
            raise StoreError(
                f"live store {dsn_handle(self.dsn)} carries no schema "
                "stamp — it "
                "was never built; build it with m9-migrate (an empty "
                "database is not a store)")

    def _assert_schema(self, conn) -> None:
        # to_regclass asks "does this table exist?" WITHOUT erroring —
        # a SELECT on a missing table would abort the whole transaction
        # in PG (every later statement then fails), and catching the
        # exception is not enough: the transaction is already dead.
        if conn.execute("SELECT to_regclass('meta') AS t").fetchone()["t"] \
                is None:
            # No meta table yet — a fresh database (init_schema creates
            # the schema and stamps it right after). Fresh is not a
            # stranger; only a stamped version this build does not
            # serve is.
            return
        row = conn.execute(
            "SELECT value FROM meta WHERE key = %s", ("schema",)
        ).fetchone()
        if row is None:
            return  # fresh (or pre-stamp) database — init stamps it
        if row["value"] != SCHEMA:
            raise StoreError(
                f"live store {dsn_handle(self.dsn)} is stamped schema "
                f"{row['value']!r}, "
                f"but this build serves {SCHEMA!r} — unknown versions are "
                "named, never guessed; rebuild the store from the record "
                "(m9-migrate) rather than pointing a new build at an old "
                "stamp")

    # -- meta -------------------------------------------------------------
    def _meta_get(self, conn, key: str, default=None):
        # A getter does not crash on "no value yet": a database with no
        # meta table (never built) has no values, and the default IS
        # the honest answer. (to_regclass, not try/except: one aborted
        # statement kills the whole PG transaction — see _assert_schema.)
        # The stamp check on top of this getter is what turns "never
        # built" into a named refusal.
        if conn.execute("SELECT to_regclass('meta') AS t").fetchone()["t"] \
                is None:
            return default
        row = conn.execute(
            "SELECT value FROM meta WHERE key = %s", (key,)
        ).fetchone()
        return row["value"] if row is not None else default

    def _meta_set(self, conn, key: str, value: str) -> None:
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (%s, %s) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value))

    def _meta_int(self, conn, key: str, default: int) -> int:
        raw = self._meta_get(conn, key)
        return default if raw is None else int(raw)

    # -- import surface (migrate.py — seeds, in source order) ------------
    def import_layout(self, rooms: dict, snap_grid_m: float) -> None:
        """Room extents + the snap grid, from the placements seed."""
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            for name, box in rooms.items():
                conn.execute(
                    "INSERT INTO rooms (name, x0, y0, x1, y1) "
                    "VALUES (%s, %s, %s, %s, %s) "
                    "ON CONFLICT(name) DO UPDATE SET x0 = excluded.x0, "
                    "y0 = excluded.y0, x1 = excluded.x1, y1 = excluded.y1",
                    (name, box[0], box[1], box[2], box[3]))
            self._meta_set(conn, "snap_grid_m", repr(float(snap_grid_m)))

    def import_vocab(self, levels: list, bindable_subjects,
                     notifications) -> None:
        """The users doc's declared vocabulary (dropdowns ride the wire)."""
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            self._meta_set(conn, "levels", _dumps(levels))
            self._meta_set(conn, "bindable_subjects",
                           _dumps(bindable_subjects))
            self._meta_set(conn, "notifications", _dumps(notifications))

    # The record shape a seed placement may carry — the same core the
    # write records carry. Anything else the fold would keep (dict(p))
    # and the store would silently drop, so the import refuses it.
    _SEED_PLACEMENT_KEYS = frozenset(("placement_id", "device_id", "point",
                                      "profile_id", "config", "version"))

    def import_seed_placements(self, items: list) -> None:
        """Seed placements (the seed is empty by design — this is the
        'if ever added' path): inputs_used starts empty, exactly like
        the fold's seed handling. The item shape is validated loudly —
        a seed the store cannot carry faithfully is a named error, not
        a silent drop."""
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            for item in items:
                pid = item.get("placement_id")
                if not isinstance(pid, str) or not pid.strip():
                    raise StoreError(
                        "seed placement without a placement_id — every "
                        "floor item is a UUID (Mike's ruling); the seed "
                        "cannot invent identity")
                extra = set(item) - self._SEED_PLACEMENT_KEYS
                if extra:
                    raise StoreError(
                        f"seed placement {pid!r} carries keys the store "
                        f"cannot carry: {sorted(extra)} — the fold keeps "
                        "them, the store would drop them silently; seed "
                        "items carry the record shape, nothing more")
                point = item.get("point")
                if not isinstance(point, dict):
                    raise StoreError(
                        f"seed placement {pid!r} without a point object — "
                        "the fold derives the room from it; a seed item "
                        "cannot place nowhere")
                device_id = item.get("device_id")
                if not isinstance(device_id, str) or not device_id.strip():
                    raise StoreError(
                        f"seed placement {pid!r} without a device_id — "
                        "the row keys the wire record on it")
                version = item.get("version", ...)
                if version is not ... and (
                        not isinstance(version, int)
                        or isinstance(version, bool)):
                    raise StoreError(
                        f"seed placement {pid!r}: version must be an "
                        "integer when present (a seed carrying null "
                        "would fold as null and serve as absent — the "
                        "wire cannot hold both)")
                conn.execute(
                    "INSERT INTO placements (placement_id, device_id, "
                    "point, profile_id, config, version, inputs_used) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT(placement_id) DO UPDATE SET device_id = "
                    "excluded.device_id, point = excluded.point, "
                    "profile_id = excluded.profile_id, config = "
                    "excluded.config, version = excluded.version, "
                    "inputs_used = excluded.inputs_used",
                    (pid, device_id,
                     # The point rides as a JSON blob, NOT x/y numeric
                     # columns: a numeric affinity would serve an int
                     # point ({"x": 0}) back as 0.0, and the fold's
                     # other way flips 2.0 -> 2 the same trick. The
                     # fold serves the record's values byte-for-byte,
                     # so the store must carry them exactly.
                     _dumps({"x": point.get("x"), "y": point.get("y")}),
                     item.get("profile_id"),
                     _dumps(item["config"]) if item.get("config") is not None
                     else None,
                     version if version is not ... else None,
                     _dumps([])))

    # The record shape a seed user may carry — the fold's roster entry
    # IS {username, level, subject} (dict(u) keeps extras, and a rename
    # carries them to the end of the roster). The store holds exactly
    # those three: a seed carrying more would serve extras on the JSON
    # wire and drop them on the SQL one — refused at build, by name.
    _SEED_USER_KEYS = frozenset(("username", "level", "subject"))

    def import_seed_users(self, users: list) -> None:
        """The seed roster, in seed order (seq = position; the fold's
        dict insertion order, preserved for byte-identical reads)."""
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            for seq, user in enumerate(users):
                username = user.get("username")
                if not isinstance(username, str) or not username.strip():
                    raise StoreError(
                        f"seed user #{seq} without a username — the roster "
                        "keys on it, never on a guess")
                extra = set(user) - self._SEED_USER_KEYS
                if extra:
                    raise StoreError(
                        f"seed user {username!r} carries keys the store "
                        f"cannot carry: {sorted(extra)} — the fold keeps "
                        "them and serves them; the store would drop them "
                        "silently on the SQL wire; seed users carry the "
                        "roster shape, nothing more")
                conn.execute(
                    "INSERT INTO users (username, level, subject, seq) "
                    "VALUES (%s, %s, %s, %s) "
                    "ON CONFLICT(username) DO UPDATE SET level = "
                    "excluded.level, subject = excluded.subject, "
                    "seq = excluded.seq",
                    (username, user.get("level"), user.get("subject"), seq))

    def import_seed_names(self, names: dict) -> None:
        """The names seed (empty by design): a hand-seeded name folds
        exactly like a written one — one vocabulary, two sources.

        The fold's own filter rides along: a seed label that is not a
        non-empty string is dropped by the fold, so the import drops it
        too — byte-identity with the oracle outranks a second opinion
        here (the repo loader validates the shape first; this is the
        belt behind the suspenders)."""
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            for lane in ("rooms", "devices"):
                for target_id, label in (names.get(lane) or {}).items():
                    if not isinstance(label, str) or not label.strip():
                        continue  # the fold drops it; so does this
                    conn.execute(
                        "INSERT INTO names (kind, target_id, label) "
                        "VALUES (%s, %s, %s) "
                        "ON CONFLICT(kind, target_id) DO UPDATE SET "
                        "label = excluded.label",
                        (lane, target_id, label))

    def import_discovered(self, device: dict, line: int | None) -> None:
        """One discovery record (latest-wins per device — the fold's
        rule): rebirth UPDATES the row, never duplicates it."""
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            conn.execute(
                "INSERT INTO devices (device_id, discovered_at, emitter, "
                "metrics, source_line) VALUES (%s, %s, %s, %s, %s) "
                "ON CONFLICT(device_id) DO UPDATE SET discovered_at = "
                "excluded.discovered_at, emitter = excluded.emitter, "
                "metrics = excluded.metrics, source_line = "
                "excluded.source_line",
                (device["device_id"], device.get("discovered_at"),
                 device.get("emitter"),
                 _dumps(device.get("metrics") or []), line))

    # -- T2: the ingestion lane's write surface ----------------------------
    # The gateway-writes-to-SQL is the bridge's ONLY write path: these
    # tables are written by the MQTT bridge and nothing else, and the
    # canonical log is never touched (the bridge reads the WIRE, not the
    # log). One fact = one transaction — a device row and its lifecycle
    # record can never disagree about what happened.

    def _lifecycle(self, conn, at: str, device_id: str | None,
                   event: str, detail: dict | None) -> None:
        """One lifecycle record — the lane's own accounting (birth,
        death, gap, transport, malformed). The canonical log stays
        untouched; THIS is the record of the bridge's lane."""
        conn.execute(
            "INSERT INTO lifecycle (at, device_id, event, detail) "
            "VALUES (%s, %s, %s, %s)",
            (at, device_id, event,
             _dumps(detail) if detail is not None else None))

    def note_birth(self, device: dict, line: int | None, at: str) -> None:
        """The bridge's NBIRTH: the device is discovered AND online.

        Latest-wins per device (the fold's rule — rebirth UPDATES the
        row, never duplicates it), plus the lifecycle facts: state
        online, last_seen the birth's own stamp. ``at`` is the stamp the
        bridge observed the birth under — the wire's word, not the
        store's clock.

        T5's template binding rides the same UPSERT. The hint's
        template_id (already VALIDATED against the registry by the
        bridge — the store carries facts, never guesses them) binds on
        first birth and on every rebirth that carries it. COALESCE is
        the discipline: a rebirth WITHOUT a hint never nulls an
        established binding, and a refused template change passes the
        OLD binding through — the row never switches on a wire message's
        authority. ``device.get("template_id")`` is None for hintless
        births and pre-T5 callers: the honest absence.
        """
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            try:
                conn.execute(
                    "INSERT INTO devices (device_id, discovered_at, "
                    "emitter, metrics, source_line, state, last_seen, "
                    "template_id) "
                    "VALUES (%s, %s, %s, %s, %s, 'online', %s, %s) "
                    "ON CONFLICT(device_id) DO UPDATE SET discovered_at "
                    "= excluded.discovered_at, emitter = excluded.emitter, "
                    "metrics = excluded.metrics, source_line = "
                    "excluded.source_line, state = 'online', "
                    "last_seen = excluded.last_seen, template_id = "
                    "COALESCE(excluded.template_id, devices.template_id)",
                    (device["device_id"], device.get("discovered_at") or at,
                     device.get("emitter"),
                     _dumps(device.get("metrics") or []), line, at,
                     device.get("template_id")))
            except psycopg.errors.UndefinedColumn as exc:
                raise StoreError(
                    f"live store {dsn_handle(self.dsn)} predates T5's "
                    "template "
                    "binding (devices.template_id absent) — the bridge "
                    "cannot record births against it: rebuild the store "
                    "with m9-migrate --fresh (the projection is rebuilt "
                    "from the record, never guessed at)") from exc
            self._lifecycle(conn, at, device["device_id"], "birth",
                            {"emitter": device.get("emitter")})

    def device_binding(self, device_id: str) -> dict | None:
        """The device's CURRENT template binding — the bridge's rebirth
        decision input (reaffirm vs. named template-change refusal).

        None means the store has never seen the device at all; a dict
        with ``template_id`` None means seen, but never bound (pre-T5,
        or born hintless). The binding lives in the store because it is
        a fact of the pool; the registry is the vocabulary, not the
        keeper of who carries which word."""
        with self._conn() as conn:
            self._require_stamp(conn)
            try:
                row = conn.execute(
                    "SELECT template_id FROM devices "
                    "WHERE device_id = %s", (device_id,)).fetchone()
            except psycopg.errors.UndefinedColumn as exc:
                raise StoreError(
                    f"live store {dsn_handle(self.dsn)} predates T5's "
                    "template "
                    "binding (devices.template_id absent) — rebuild it "
                    "with m9-migrate --fresh (the projection is rebuilt "
                    "from the record, never guessed at)") from exc
            if row is None:
                return None
            return {"template_id": row["template_id"]}

    def note_death(self, device_id: str, at: str, reason: str) -> None:
        """NDEATH — or a transport-loss declaration: the device is
        offline, and the reason rides the record. Never a silent flip:
        the lane says WHY a device left the pool."""
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            conn.execute(
                "UPDATE devices SET state = 'offline' WHERE device_id = %s",
                (device_id,))
            self._lifecycle(conn, at, device_id, "death",
                            {"reason": reason})

    def note_reading(self, device_id: str, metric: str, value,
                     ts: str) -> None:
        """One NDATA metric: latest-wins per (device, metric); the
        device's last_seen advances only FORWARD — a late-arriving
        older reading never rewinds the clock.

        Stamps are compared as INSTANTS, not strings (see
        ``_parse_stamp``): the same instant spelled two ways ties, a
        different instant spelled oddly still orders correctly, and a
        stamp that cannot be parsed is refused by name — it can never
        pin a metric the way "zzz" outranking every honest string did.
        The instant rides the row's ``ts`` (timestamptz — the
        hypertable's partitioning column); the wire's own word rides
        ``ts_text`` and is what the lane serves.

        The comparison reads the current latest instant and decides in
        Python, then writes: safe because readings are written by
        exactly ONE writer — the bridge's single paho thread (the
        gateway mirrors write records, never readings). Two writers
        would need SQL-side row locks the single-writer assumption
        never needed; the lane does not have two.

        Fail-closed: a reading for a device the store has never seen
        announced is refused BY NAME, and so is one from a device that
        is not online (rebirth first). Data alone never invents a
        device and never revives one that left the pool — the birth is
        the announcement (m3's discipline: connection is not
        observation; neither is data).

        The value rides as a JSON scalar blob (TEXT — wire fidelity,
        never JSONB) — the PoC's encoding (protobuf is a named seam,
        not built). A nested shape is a shape change, named here
        rather than stored as an unqueryable blob.
        """
        if isinstance(value, bool) or isinstance(value, (int, float, str)):
            blob = _dumps(value)  # allow_nan=False: NaN is not a reading
        else:
            raise StoreError(
                f"reading value for {device_id!r}/{metric!r} is not a "
                "JSON scalar — the lane carries scalars, not shapes")
        reading_at = _parse_stamp(ts, "reading")
        # The derived numeric index: int/float values fold into the
        # continuous aggregates; bools and strings carry NULL (the
        # wire value is the blob — this column only aids the SQL).
        value_num = (float(value)
                     if isinstance(value, (int, float))
                     and not isinstance(value, bool) else None)
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            row = conn.execute(
                "SELECT state, last_seen FROM devices WHERE device_id = %s",
                (device_id,)).fetchone()
            if row is None:
                raise StoreError(
                    f"reading for unknown device {device_id!r} — the lane "
                    "is fail-closed: a device enters the pool by BIRTH, "
                    "never by data alone")
            if row["state"] != "online":
                raise StoreError(
                    f"reading from {device_id!r} while it is not online "
                    f"(state={row['state']!r}) — data flows only from a "
                    "born-and-online device; rebirth (NBIRTH) first, "
                    "the lane is fail-closed and never renders a "
                    "confident value from a device that left the pool")
            current = conn.execute(
                "SELECT max(ts) AS ts FROM readings "
                "WHERE device_id = %s AND metric = %s",
                (device_id, metric)).fetchone()
            # Latest-wins by instant: the stored instant (a row that
            # cannot be parsed is named, not overwritten on a guess —
            # and here the parse happens BEFORE the write, so the row
            # always holds an honest instant) decides; ties do NOT
            # overwrite — the first writer of an instant keeps it,
            # same as m8's strict ">".
            current_ts = current["ts"] if current is not None else None
            if current_ts is None or current_ts < reading_at:
                conn.execute(
                    "INSERT INTO readings (device_id, metric, value, "
                    "quality, value_num, ts, ts_text) "
                    "VALUES (%s, %s, %s, NULL, %s, %s, %s)",
                    (device_id, metric, blob, value_num, reading_at, ts))
            # last_seen advances only FORWARD — by instant, same rule.
            seen = row["last_seen"]
            if seen is None or _parse_stamp(seen, "stored") < reading_at:
                conn.execute(
                    "UPDATE devices SET last_seen = %s WHERE device_id = %s",
                    (ts, device_id))

    def note_transport(self, event: str, at: str,
                       detail: str | None = None) -> None:
        """A transport fact — up or down — as a lifecycle record. The
        bridge's OWN state, nothing about devices: m3's discipline
        keeps connection and observation apart, and the record keeps
        both honest."""
        if event not in ("transport_up", "transport_down"):
            raise StoreError(
                f"unknown transport event {event!r} — the lane records "
                "'transport_up' and 'transport_down', nothing else")
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            self._lifecycle(conn, at, None, event,
                            {"detail": detail} if detail else None)

    def note_gap(self, at: str, gap_start: str | None, gap_end: str | None,
                 reason: str, device_id: str | None = None) -> None:
        """A named blind window — the accounting m3's gap record carries,
        in SQL because the canonical log is untouched. NEVER backfilled:
        the window is recorded as MISSED, and whatever happened inside
        it is gone — the lane never invents it."""
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            self._lifecycle(conn, at, device_id, "gap",
                            {"from": gap_start, "to": gap_end,
                             "reason": reason, "device_id": device_id})

    def note_malformed_live(self, at: str, topic: str,
                            detail: str) -> None:
        """A wire message the bridge could not shape — recorded, named,
        fail-closed (the message is dropped, never guessed at). The
        lane's own malformed count; the discovered lane's keeps its own
        (``discovered_malformed``)."""
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            self._lifecycle(conn, at, None, "malformed",
                            {"topic": topic, "detail": detail})

    def note_refused(self, at: str, topic: str, detail: str) -> None:
        """A WELL-FORMED wire message the lane refused BY NAME (unknown
        device, device not online, non-scalar value, hub divergence):
        a policy refusal, NOT malformed wire — its own event, so an
        audit can tell 'the message was garbage' from 'the message was
        fine but the device earned no write'. Same fail-closed drop."""
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            self._lifecycle(conn, at, None, "refused",
                            {"topic": topic, "detail": detail})

    # -- T5: the template-hint lane's named records --------------------------
    # Every refusal the birth lane makes speaks for ITSELF — its own
    # event, the device's id on the record, the hint it claimed and why.
    # A quarantine is never a silent drop, and a templateless onboarding
    # is never a nameless one.

    def note_quarantined(self, at: str, device_id: str,
                         detail: dict) -> None:
        """A birth the bridge's template-hint validation refused — the
        NAMED quarantine record (T5): the device id, the hint it
        claimed, and why. Visible as refused, never silently dropped,
        never guessed into a template. For a device the store has never
        seen, THIS record is the whole accounting — the device exists
        nowhere else. A known device rebirthing with a bad hint keeps
        its established binding (a bad hint never binds, never erases);
        the record still names the refusal."""
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            self._lifecycle(conn, at, device_id, "quarantined", detail)

    def note_template_change_refused(self, at: str, device_id: str,
                                     detail: dict) -> None:
        """A rebirth claimed a DIFFERENT template than the device's
        established binding — a silent identity swap is refused BY
        NAME: the old binding stays until a human re-places, the device
        lands online under it, and the refusal is on the record.
        Identity is its template; a change is a human decision, never
        a wire message's authority."""
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            self._lifecycle(conn, at, device_id,
                            "template_change_refused", detail)

    def note_templateless(self, at: str, device_id: str,
                          detail: dict) -> None:
        """A birth that carried NO template hint — onboarded into the
        generic pool, NAMED as such: an honest "unknown device", not a
        failure. The record names the absence every time the device
        speaks without claiming what it is. It never retracts a binding
        (note_birth's COALESCE keeps the established fact; only the
        absence is re-recorded)."""
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            self._lifecycle(conn, at, device_id, "templateless", detail)

    def stale_online_devices(self) -> list[dict]:
        """Devices the store claims are ONLINE from a previous life.

        The bridge's restart rescan (m3's ``_resume_scan`` discipline):
        a new process has observed NOTHING, so a prior 'online' claim
        is stale. The bridge declares each one offline (fail-closed)
        and waits for the device to speak again — the store lists, it
        never declares on its own."""
        with self._conn() as conn:
            self._require_stamp(conn)
            return [{"device_id": row["device_id"],
                     "last_seen": row["last_seen"]}
                    for row in conn.execute(
                        "SELECT device_id, last_seen FROM devices "
                        "WHERE state = 'online' ORDER BY device_id")]

    def note_malformed(self, key: str, count: int) -> None:
        """A count the doc's notes must carry (sidecar_skipped per lane,
        discovered_malformed) — folded at import, named on the wire."""
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            self._meta_set(conn, key, _dumps(count))

    def note_source(self, lane: str, path) -> None:
        """Where a lane was built from (migrate stamps it; an empty
        string means 'the lane was never configured'). The twin's
        SQL-mode notes speak the store's OWN sources — a projection
        never guesses where its rows came from."""
        if lane not in ("audit", "discovery"):
            raise StoreError(
                f"unknown source lane {lane!r} — the store stamps "
                "'audit' and 'discovery', nothing else")
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            self._meta_set(conn, f"source_{lane}", str(path) if path else "")

    # -- mirror surface (the gateway's writes; one record = one txn) -----
    def _journal(self, conn, rec: dict, lane: str, line: int | None,
                 applied: bool, reason: str | None, action: str | None,
                 version) -> None:
        conn.execute(
            "INSERT INTO writes (line, at, actor, lane, action, version, "
            "payload, applied, reason) VALUES (%s, %s, %s, %s, %s, %s, "
            "%s, %s, %s)",
            (line, rec.get("at"), rec.get("actor"), lane, action, version,
             _dumps(rec), 1 if applied else 0, reason))

    def apply_device_write(self, rec: dict,
                           line: int | None) -> tuple[bool, str | None]:
        """Fold ONE device write into the placement state.

        Semantics are m4's ``fold_placements``, record for record:
        ``place`` (re)creates the item with a fresh one-entry
        ``inputs_used`` chain, ``move``/``config`` update and append to
        the chain, ``remove`` deletes the item AND its history (a
        removed item's records never surface again). A record the state
        cannot carry (move/config of an item that is not there, a
        place with a malformed point) is journaled unapplied with its
        reason — the fold skips it silently; the journal says why, and
        the wire never changes.
        """
        action = rec.get("action")
        pid = rec.get("placement_id")
        version = rec.get("version")
        entry = {"line": line, "action": action, "version": version}
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            row = conn.execute(
                "SELECT inputs_used FROM placements WHERE placement_id = %s",
                (pid,)).fetchone()
            applied, reason = True, None
            if action == "place":
                point = rec.get("point")
                if not isinstance(point, dict):
                    applied, reason = False, "point is not an object"
                else:
                    config = rec.get("config")
                    conn.execute(
                        "INSERT INTO placements (placement_id, device_id, "
                        "point, profile_id, config, version, inputs_used) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s) "
                        "ON CONFLICT(placement_id) DO UPDATE SET "
                        "device_id = excluded.device_id, "
                        "point = excluded.point, "
                        "profile_id = excluded.profile_id, "
                        "config = excluded.config, version = "
                        "excluded.version, inputs_used = "
                        "excluded.inputs_used",
                        (pid, rec.get("device_id"),
                         # The point rides as a JSON blob, NOT x/y
                         # numeric columns (the affinity trick — same
                         # reason as import_seed_placements): the fold
                         # serves the record's values byte-for-byte.
                         _dumps({"x": point.get("x"),
                                 "y": point.get("y")}),
                         rec.get("profile_id"),
                         _dumps(config) if config is not None else None,
                         version, _dumps([entry])))
            elif action in ("move", "config"):
                point = rec.get("point")
                if row is None:
                    applied, reason = False, "no such placement"
                elif action == "move" and not isinstance(point, dict):
                    applied, reason = False, "point is not an object"
                elif action == "config" and not isinstance(rec.get("config"),
                                                           dict):
                    applied, reason = False, "config is not an object"
                else:
                    chain = json.loads(row["inputs_used"])
                    chain.append(entry)
                    if action == "move":
                        conn.execute(
                            "UPDATE placements SET point = %s, "
                            "version = %s, inputs_used = %s "
                            "WHERE placement_id = %s",
                            (_dumps({"x": point.get("x"),
                                     "y": point.get("y")}),
                             version, _dumps(chain), pid))
                    else:
                        conn.execute(
                            "UPDATE placements SET config = %s, "
                            "version = %s, inputs_used = %s "
                            "WHERE placement_id = %s",
                            (_dumps(rec["config"]), version,
                             _dumps(chain), pid))
            elif action == "remove":
                conn.execute("DELETE FROM placements WHERE placement_id = %s",
                             (pid,))
                # The fold pops without complaint whether the item was
                # there or not — removal of an absent item is a no-op,
                # not a failure. Journaled applied.
            else:
                applied, reason = False, f"unknown action {action!r}"
            self._journal(conn, rec, LANE_DEVICES, line, applied, reason,
                          action, version)
            return applied, reason

    def apply_user_write(self, rec: dict,
                         line: int | None) -> tuple[bool, str | None]:
        """Fold ONE user write into the roster.

        ``line`` is the record's 1-based sidecar position, passed by the
        caller (the gateway mirror knows it at append time; migrate
        knows it from the fold) — the users lane never stamps it on the
        record itself, so the journal takes it as an argument.

        Semantics are m4's ``fold_users``: ``add``/``rename``/``remove``
        over the roster, with the SAME ``unapplied`` reason strings
        (a record the roster cannot apply stays visible, never applied
        blind — the edge validated SHAPE, the fold resolves the
        ROSTER). Rename moves the user to the END of the roster
        (the fold pops and re-adds; dict order is the wire order). The
        doc's version counter advances on EVERY well-shaped record,
        applied or not — the fold counts the lane, not the roster.
        """
        action = rec.get("action")
        username = rec.get("username")
        version = rec.get("version")
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            current = self._meta_int(conn, "users_version",
                                     USER_VERSION_DEFAULT)
            if isinstance(version, int) and not isinstance(version, bool):
                self._meta_set(conn, "users_version",
                               str(max(current, version)))
            applied, reason = True, None
            if action == "add":
                exists = conn.execute(
                    "SELECT 1 FROM users WHERE username = %s",
                    (username,)).fetchone()
                if exists is not None:
                    applied = False
                    reason = f"add of {username!r}: already on the roster"
                else:
                    seq = self._next_seq(conn)
                    conn.execute(
                        "INSERT INTO users (username, level, subject, seq) "
                        "VALUES (%s, %s, %s, %s)",
                        (username, rec.get("level"), rec.get("subject"),
                         seq))
            elif action == "rename":
                new = rec.get("new_username")
                row = conn.execute(
                    "SELECT username FROM users WHERE username = %s",
                    (username,)).fetchone()
                if row is None:
                    applied = False
                    reason = f"rename of {username!r}: not on the roster"
                elif not isinstance(new, str) or not new.strip():
                    applied = False
                    reason = f"rename of {username!r}: no new username"
                elif conn.execute(
                        "SELECT 1 FROM users WHERE username = %s",
                        (new,)).fetchone() is not None:
                    applied = False
                    reason = f"rename of {username!r}: {new!r} already taken"
                else:
                    # Read the carried fields BEFORE the delete — the
                    # fold's pop-and-re-add keeps the entry's level and
                    # subject; the store reads them off the row first.
                    level = self._renamed_level(conn, username)
                    subject = self._renamed_subject(conn, username)
                    conn.execute("DELETE FROM users WHERE username = %s",
                                 (username,))
                    conn.execute(
                        "INSERT INTO users (username, level, subject, seq) "
                        "VALUES (%s, %s, %s, %s)",
                        (new, level, subject, self._next_seq(conn)))
            elif action == "remove":
                row = conn.execute(
                    "SELECT 1 FROM users WHERE username = %s",
                    (username,)).fetchone()
                if row is None:
                    applied = False
                    reason = f"remove of {username!r}: not on the roster"
                else:
                    conn.execute("DELETE FROM users WHERE username = %s",
                                 (username,))
            else:
                applied, reason = False, f"unknown action {action!r}"
            self._journal(conn, rec, LANE_USERS, line, applied,
                          reason, action, version)
            return applied, reason

    def _renamed_level(self, conn, username: str):
        row = conn.execute("SELECT level FROM users WHERE username = %s",
                           (username,)).fetchone()
        return row["level"] if row is not None else None

    def _renamed_subject(self, conn, username: str):
        row = conn.execute("SELECT subject FROM users WHERE username = %s",
                           (username,)).fetchone()
        return row["subject"] if row is not None else None

    def _next_seq(self, conn) -> int:
        row = conn.execute("SELECT COALESCE(MAX(seq), -1) + 1 AS s "
                           "FROM users").fetchone()
        return int(row["s"])

    def apply_name_write(self, rec: dict,
                         line: int | None) -> tuple[bool, str | None]:
        """Fold ONE display-name write (set/clear).

        ``line`` is the record's 1-based sidecar position (the fold
        stamps ``_line`` on names records, but the store takes it as an
        argument — one journal vocabulary for all three lanes).

        Semantics are m4's ``fold_names``, record for record:
        routing mirrors the fold's — ``kind == "room"`` lands in the
        rooms bucket, EVERYTHING else in the devices bucket (the edge
        only shapes ``room``/``device`` targets; the mirror holds the
        same routing, never a private opinion). A ``set`` places or
        replaces the override (later writes win; the stored label is
        stripped — the fold strips, the wire serves the strip). Any
        action that is not ``set`` is the fold's ``clear`` — same
        reason strings, same journal. A ``set`` with no usable name or
        a ``clear`` of something never named is journaled unapplied,
        never applied blind. The doc's ONE counter advances on every
        well-shaped record — a name write on any room or device
        advances the whole doc.
        """
        action = rec.get("action")
        target = rec.get("target") or {}
        kind, target_id = target.get("kind"), target.get("id")
        bucket = "rooms" if kind == "room" else "devices"
        version = rec.get("version")
        label = f"{kind} {target_id!r}"
        with self._conn(writer=True) as conn:
            self._assert_schema(conn)
            current = self._meta_int(conn, "names_version",
                                     NAMES_VERSION_DEFAULT)
            if isinstance(version, int) and not isinstance(version, bool):
                self._meta_set(conn, "names_version",
                               str(max(current, version)))
            applied, reason = True, None
            if action == "set":
                name = rec.get("name")
                if not isinstance(name, str) or not name.strip():
                    applied, reason = False, f"set of {label}: no name"
                else:
                    conn.execute(
                        "INSERT INTO names (kind, target_id, label) "
                        "VALUES (%s, %s, %s) ON CONFLICT(kind, target_id) "
                        "DO UPDATE SET label = excluded.label",
                        (bucket, target_id, name.strip()))
            else:  # the fold's else is clear — the mirror holds it too
                row = conn.execute(
                    "SELECT 1 FROM names WHERE kind = %s AND target_id = %s",
                    (bucket, target_id)).fetchone()
                if row is None:
                    applied = False
                    reason = (f"clear of {label}: no display name to clear")
                else:
                    conn.execute(
                        "DELETE FROM names WHERE kind = %s AND target_id = %s",
                        (bucket, target_id))
            self._journal(conn, rec, LANE_NAMES, line, applied,
                          reason, action, version)
            return applied, reason

    # -- read surface (the twin) ------------------------------------------
    def roster(self) -> list[dict]:
        """The folded user roster: username/level/subject, in seq order.

        The session layer's login gate and the lockout rule read THIS
        (stack.py wires it as the registry's roster provider) — fresh
        per request, because user writes move the roster and a stale
        answer is a guard that guards nothing. Slim on purpose: the
        login gate needs the binding, not the whole state.
        """
        with self._conn() as conn:
            self._require_stamp(conn)
            return [{"username": row["username"], "level": row["level"],
                     "subject": row["subject"]}
                    for row in conn.execute(
                        "SELECT * FROM users ORDER BY seq")]

    def read_state(self) -> dict:
        """The whole live state, in wire-ready shape.

        One read transaction: the state tables, the version counters,
        the vocabularies, and the journal's unapplied reasons — the
        twin's SQL-mode doc assembles from this alone. Placements come
        back keyed-identical to the fold's records (``point``
        reconstructed, ``version`` omitted when the seed never carried
        one, ``inputs_used`` a list). Users in roster order. Names as
        the fold's two-lane dict. Discovered rows carry their metrics
        list (binding is the twin's fold, not the store's business).

        The readings ride ``readings_latest`` — the DISTINCT ON view
        over the hypertable — so the wire contract (latest reading per
        device+metric) is exactly m8's, and ``ts`` is the wire's OWN
        WORD (``ts_text``), verbatim.
        """
        with self._conn() as conn:
            self._require_stamp(conn)
            rooms = {row["name"]: [row["x0"], row["y0"], row["x1"], row["y1"]]
                     for row in conn.execute(
                         "SELECT * FROM rooms ORDER BY name")}
            grid_raw = self._meta_get(conn, "snap_grid_m")
            placements = []
            for row in conn.execute(
                    "SELECT * FROM placements ORDER BY placement_id"):
                record = {"placement_id": row["placement_id"],
                          "device_id": row["device_id"],
                          "point": json.loads(row["point"]),
                          "profile_id": row["profile_id"],
                          "config": (json.loads(row["config"])
                                     if row["config"] is not None else None),
                          "inputs_used": json.loads(row["inputs_used"])}
                if row["version"] is not None:
                    record["version"] = row["version"]
                placements.append(record)
            users = [{"username": row["username"], "level": row["level"],
                      "subject": row["subject"]}
                     for row in conn.execute(
                         "SELECT * FROM users ORDER BY seq")]
            names = {"rooms": {}, "devices": {}}
            # ORDER BY seq — the explicit rowid (see the schema comment):
            # insertion order, first position kept on overwrite. The
            # wire's names dict keys in exactly this order.
            for row in conn.execute("SELECT * FROM names ORDER BY seq"):
                names[row["kind"]][row["target_id"]] = row["label"]
            discovered = [{
                "device_id": row["device_id"],
                "discovered_at": row["discovered_at"],
                "emitter": row["emitter"],
                "metrics": json.loads(row["metrics"]),
                "line": row["source_line"],
                # The bridge's verdict (online/offline) and when the
                # device was last heard from. NULL state = never
                # observed live (a historical import) — the wire says
                # "unknown", never guesses "offline".
                "state": row["state"],
                "last_seen": row["last_seen"],
                # T5's template binding: the validated template_id the
                # device's birth hint claimed, or NULL (pre-T5, or born
                # hintless — the honest fact). The defensive read: a
                # store built before the column serves the absence,
                # never a KeyError.
                "template_id": (row["template_id"]
                                if "template_id" in row.keys() else None),
            } for row in conn.execute("SELECT * FROM devices ORDER BY seq")]
            # Latest-wins per (device, metric), keyed for the doc's
            # merge — a value is a JSON scalar, a ts is the wire's own
            # word. The rows come from readings_latest (the DISTINCT ON
            # view over the hypertable); the ORDER BY reproduces m8's
            # rowid scan order — first-arrival order of each pair (the
            # min(seq) per pair, not the latest row's seq): the wire's
            # readings dict keys in arrival order, and a projection
            # that re-sorts serves a different doc.
            readings: dict[str, dict] = {}
            for row in conn.execute("""
                    SELECT r.device_id, r.metric, r.value, r.ts
                    FROM readings_latest r
                    JOIN (SELECT device_id, metric, min(seq) AS min_seq
                          FROM readings GROUP BY device_id, metric) first
                      ON first.device_id = r.device_id
                     AND first.metric = r.metric
                    ORDER BY first.min_seq"""):
                readings.setdefault(row["device_id"], {})[row["metric"]] = {
                    "value": json.loads(row["value"]),
                    "ts": row["ts"],
                }
            # The lane's own accounting, in record order.
            lifecycle = [{
                "seq": row["seq"],
                "at": row["at"],
                "device_id": row["device_id"],
                "event": row["event"],
                "detail": (json.loads(row["detail"])
                           if row["detail"] is not None else None),
            } for row in conn.execute("SELECT * FROM lifecycle ORDER BY seq")]
            unapplied_users = [row["reason"] for row in conn.execute(
                "SELECT reason FROM writes WHERE lane = %s AND applied = 0 "
                "AND reason IS NOT NULL ORDER BY seq", (LANE_USERS,))]
            unapplied_names = [row["reason"] for row in conn.execute(
                "SELECT reason FROM writes WHERE lane = %s AND applied = 0 "
                "AND reason IS NOT NULL ORDER BY seq", (LANE_NAMES,))]
            skipped_raw = self._meta_get(conn, "sidecar_skipped")
            malformed_raw = self._meta_get(conn, "discovered_malformed")
            source_audit = self._meta_get(conn, "source_audit")
            source_discovery = self._meta_get(conn, "source_discovery")
            vocab = {}
            for key in _META_VOCAB:
                raw = self._meta_get(conn, key)
                vocab[key] = json.loads(raw) if raw is not None else None
            return {
                "rooms": rooms,
                "snap_grid_m": float(grid_raw) if grid_raw is not None
                else None,
                "levels": vocab["levels"],
                "bindable_subjects": vocab["bindable_subjects"],
                "notifications": vocab["notifications"],
                "placements": placements,
                "users": users,
                "names": names,
                "discovered": discovered,
                "users_version": self._meta_int(conn, "users_version",
                                                USER_VERSION_DEFAULT),
                "names_version": self._meta_int(conn, "names_version",
                                                NAMES_VERSION_DEFAULT),
                "sidecar_skipped": (json.loads(skipped_raw)
                                    if skipped_raw is not None else {}),
                "discovered_malformed": (int(malformed_raw)
                                         if malformed_raw is not None else 0),
                # The lanes' own sources, as stamped by migrate — the
                # twin's SQL-mode notes quote THESE, never a guess.
                # None = never stamped (hand-built store); "" = the
                # lane was never configured at build time.
                "source_audit": source_audit,
                "source_discovery": source_discovery,
                "unapplied_users": unapplied_users,
                "unapplied_names": unapplied_names,
                # The ingestion lane's state — latest readings per
                # device+metric, and the lane's lifecycle accounting.
                "readings": readings,
                "lifecycle": lifecycle,
            }

    # -- reconciliation ----------------------------------------------------
    def counts(self) -> dict[str, int]:
        """Row counts per table — the migration's reconciliation input
        (a fold that loses or invents a row says so, loudly)."""
        with self._conn() as conn:
            self._assert_schema(conn)
            out = {}
            # The table names are a fixed literal vocabulary — never
            # caller input — so interpolation here is safe; every VALUE
            # binding in this module goes through a parameter.
            for table in _TABLES:
                out[table] = conn.execute(
                    f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
            return out

    # -- the history lane (T3): windows, buckets, the read-only role ----
    def read_window(self, device_id: str | None = None,
                    metric: str | None = None,
                    ts_from: datetime | None = None,
                    ts_to: datetime | None = None,
                    limit: int = 200) -> list[dict]:
        """Raw history rows from the hypertable — oldest-first.

        The window is [ts_from, ts_to] INCLUSIVE on both ends (a chart
        boundary spelled as an instant includes that instant's row);
        absent bounds are open. ``limit`` CAPS the answer — the caller
        probes with limit+1 to learn ``truncated`` (the same tail
        discipline m4's _cap carries: the newest rows survive, the
        oldest fall off). ORDER BY ts DESC, seq DESC then reversed:
        deterministic even when devices share an instant (the PK only
        rules out ties WITHIN a device+metric pair).

        Every optional filter is a parameter — the table name is a
        literal, the values never touch the SQL string.
        """
        with self._conn() as conn:
            self._require_stamp(conn)
            rows = conn.execute("""
                    SELECT device_id, metric, value, ts, ts_text
                    FROM readings
                    WHERE (%s::text IS NULL OR device_id = %s)
                      AND (%s::text IS NULL OR metric = %s)
                      AND (%s::timestamptz IS NULL OR ts >= %s)
                      AND (%s::timestamptz IS NULL OR ts <= %s)
                    ORDER BY ts DESC, seq DESC
                    LIMIT %s""",
                    (device_id, device_id,
                     metric, metric,
                     ts_from, ts_from,
                     ts_to, ts_to,
                     limit)).fetchall()
            rows.reverse()  # newest-first probe -> oldest-first answer
            return [dict(row) for row in rows]

    def read_buckets(self, bucket: str, device_id: str | None = None,
                     metric: str | None = None,
                     ts_from: datetime | None = None,
                     ts_to: datetime | None = None,
                     limit: int = 200) -> list[dict]:
        """Pre-folded chart buckets from the named continuous aggregate.

        The grain must be one of the store's three — a grain without a
        cagg is refused BY NAME, never computed on the fly (the chart's
        adaptive buckets fold from the aggregates, and an ad-hoc fold
        at request time is exactly the re-scan the caggs exist to
        avoid). ``bucket`` boundaries: a bucket whose START falls in
        [ts_from, ts_to] inclusive, same convention as read_window.
        Rows oldest-first. LIMIT applies as-is — the bucket payload
        carries no truncated flag: buckets are bounded by grain and
        window, and overflow is a chart's problem, not the store's.
        """
        table = _CAGG_BY_BUCKET.get(bucket)
        if table is None:
            raise StoreError(
                f"bucket {bucket!r} is not one of the store's grains "
                f"({', '.join(sorted(_CAGG_BY_BUCKET))}) — the windowed "
                "lane folds from the continuous aggregates, and a grain "
                "without one is refused by name, never computed on the "
                "fly")
        with self._conn() as conn:
            self._require_stamp(conn)
            rows = conn.execute(f"""
                    SELECT device_id, metric, bucket, n, avg_value,
                           min_value, max_value, last_value
                    FROM {table}
                    WHERE (%s::text IS NULL OR device_id = %s)
                      AND (%s::text IS NULL OR metric = %s)
                      AND (%s::timestamptz IS NULL OR bucket >= %s)
                      AND (%s::timestamptz IS NULL OR bucket <= %s)
                    ORDER BY bucket DESC, device_id DESC, metric DESC
                    LIMIT %s""",
                    (device_id, device_id,
                     metric, metric,
                     ts_from, ts_from,
                     ts_to, ts_to,
                     limit)).fetchall()
            # All three keys DESC, then reversed: the output is
            # (bucket, device_id, metric) ASCENDING — the exact order
            # fold_readings imposes, so the cagg's answer and the pure
            # fold's answer are list-equal (the parity oracle).
            rows.reverse()
            return [dict(row) for row in rows]

    def ensure_readonly_role(self, password: str | None) -> str:
        """The read-only consumer role (T3) — created, or converged.

        The hook Grafana will use later: SELECT-only on the store, no
        write path of any kind. Created by the build path (migrate) and
        re-asserted by every bootstrap up, so the role CONVERGES to the
        declared knob: the password follows ``TWIN_RO_PASSWORD`` (the
        declared config is authoritative — a consumer holding an older
        password re-attaches with the new one, which is config, not
        rediscovery), and the SELECT grants re-assert (a half-granted
        role reads nothing it was meant to read).

        An EMPTY knob is a named note, never a silently absent role and
        never a guessed password. A non-alphanumeric password is
        refused by name: compose substitutes it into DSN strings
        un-escaped, and a punctuation-bearing password breaks the URL
        (the .env.example gotcha).

        The role is never dropped here: its grants ride the tables
        (DROP TABLE CASCADE takes them, DROP ROLE would need a
        REVOKE dance the lifecycle never needs).
        """
        if not password:
            return (f"{RO_ROLE}: not created — ${RO_PASSWORD_ENV} is "
                    "empty; set it to attach a read-only consumer (the "
                    "Grafana seam — config, not rediscovery)")
        if not password.isalnum():
            raise StoreError(
                f"${RO_PASSWORD_ENV} must be alphanumeric — compose "
                "substitutes it into DSN strings un-escaped, and a "
                "punctuation-bearing password breaks the URL (the "
                ".env.example gotcha)")
        with self._conn(writer=True) as conn:
            self._require_stamp(conn)
            exists = conn.execute(
                "SELECT 1 AS one FROM pg_roles WHERE rolname = %s",
                (RO_ROLE,)).fetchone() is not None
            if exists:
                conn.execute(sql.SQL(
                    "ALTER ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(RO_ROLE), sql.Literal(password)))
                note = (f"{RO_ROLE}: converged — password synced to "
                        f"${RO_PASSWORD_ENV}, grants re-asserted")
            else:
                # CREATE ROLE refuses parameter binding for the password
                # ($1 is not legal there) — the Literal rides the alnum
                # validation above, never raw caller input.
                conn.execute(sql.SQL(
                    "CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(RO_ROLE), sql.Literal(password)))
                note = f"{RO_ROLE}: created — LOGIN, SELECT-only"
            # SELECT-only, now and forever: every table in public (the
            # store's whole vocabulary) PLUS every table future builds
            # create under this role (the migration user — the bridge
            # rides the same role). Chunks are internal: a query on the
            # hypertable checks the hypertable's grants, not the chunks'.
            conn.execute(sql.SQL(
                "GRANT SELECT ON ALL TABLES IN SCHEMA public TO {}").format(
                sql.Identifier(RO_ROLE)))
            conn.execute(sql.SQL(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                "GRANT SELECT ON TABLES TO {}").format(
                sql.Identifier(RO_ROLE)))
            return note

    # -- retention (T3): m3's policy, enforced on the new substrate ------
    def compression_state(self) -> dict:
        """Is ``readings`` compressed, and how is it laid out?

        The honest sources on 2.32 are the information-schema views —
        NOT reloptions, and NOT the catalog's ``compression_state``
        smallint (drilled: the smallint reads 0 before AND after
        enabling, and pg_class reloptions stay empty; the layout lives
        in ``timescaledb_information.compression_settings`` — one row
        per segmentby/orderby column — and the boolean in
        ``timescaledb_information.hypertables.compression_enabled``).
        A store whose readings is not a hypertable at all is a named
        refusal, never a guessed state."""
        with self._conn() as conn:
            self._require_stamp(conn)
            row = conn.execute("""
                    SELECT compression_enabled
                    FROM timescaledb_information.hypertables
                    WHERE hypertable_schema = 'public'
                      AND hypertable_name = 'readings'
                    """).fetchone()
            if row is None:
                raise StoreError(
                    "readings is not a hypertable — the store is broken "
                    "(schema refused or never built); refusing to guess "
                    "a compression state")
            settings = conn.execute("""
                    SELECT attname, segmentby_column_index,
                           orderby_column_index, orderby_asc,
                           orderby_nullsfirst
                    FROM timescaledb_information.compression_settings
                    WHERE hypertable_schema = 'public'
                      AND hypertable_name = 'readings'
                    ORDER BY segmentby_column_index NULLS LAST,
                             orderby_column_index NULLS LAST
                    """).fetchall()
            segmentby = [s["attname"] for s in settings
                         if s["segmentby_column_index"] is not None]
            orderby: list[str] = []
            for s in settings:
                if s["orderby_column_index"] is None:
                    continue
                part = s["attname"]
                if not s["orderby_asc"]:
                    part += " DESC"
                if s["orderby_nullsfirst"]:
                    part += " NULLS FIRST"
                orderby.append(part)
            return {
                "enabled": bool(row["compression_enabled"]),
                "segmentby": ", ".join(segmentby) or None,
                "orderby": ", ".join(orderby) or None,
            }

    def policy_jobs(self) -> list[dict]:
        """The background jobs THIS store owns — compression and
        retention on ``readings``.

        2.32.3 carries no ``policies`` view: the jobs live in
        ``_timescaledb_catalog.bgw_job``, joined to the hypertable they
        belong to (the cagg refresh jobs belong to the aggregates' own
        backing hypertables and are intentionally NOT here — this is
        the retention CLI's view, not the whole catalog). The config
        rides as jsonb — the declared intervals read back verbatim,
        which is what makes a re-apply's idempotence checkable."""
        with self._conn() as conn:
            self._require_stamp(conn)
            rows = conn.execute("""
                    SELECT j.id AS job_id, j.proc_name, j.config
                    FROM _timescaledb_catalog.bgw_job j
                    JOIN _timescaledb_catalog.hypertable h
                      ON h.id = j.hypertable_id
                    WHERE h.schema_name = 'public'
                      AND h.table_name = 'readings'
                      AND j.proc_name IN ('policy_compression',
                                          'policy_retention')
                    ORDER BY j.id
                    """).fetchall()
            kind = {"policy_compression": "compression",
                    "policy_retention": "retention"}
            return [{"job_id": r["job_id"], "kind": kind[r["proc_name"]],
                     "config": dict(r["config"] or {})} for r in rows]

    def chunk_stats(self) -> dict:
        """Chunk counts for ``readings`` — total and compressed.

        The discriminator is the hypertable's schema+name (chunks are
        internal tables; their own names carry no policy meaning).
        Compression happens in the background worker per the policy —
        this view is the honest "how much has it reclaimed so far"."""
        with self._conn() as conn:
            self._require_stamp(conn)
            row = conn.execute("""
                    SELECT count(*) AS total,
                           count(*) FILTER (WHERE is_compressed) AS compressed
                    FROM timescaledb_information.chunks
                    WHERE hypertable_schema = 'public'
                      AND hypertable_name = 'readings'
                    """).fetchone()
            return {"total": row["total"],
                    "compressed": row["compressed"],
                    "uncompressed": row["total"] - row["compressed"]}

    def enable_compression(self) -> str:
        """Turn on chunk compression for ``readings`` — idempotently.

        The layout is the store's own (``_COMPRESS_SEGMENTBY`` /
        ``_COMPRESS_ORDERBY``, schema design, never policy data); the
        intervals are the policy's business. Re-applying the same SET
        is a no-op the compression views already say — the note
        reflects state, never a guess. NOTE: Timescale refuses ``RESET
        (timescaledb.compress)`` as a group (only the columnstore
        layout options reset), so once enabled, compression stays on —
        the retention CLI reports that honestly instead of promising
        an undo that does not exist."""
        state = self.compression_state()
        if state["enabled"]:
            return ("readings: compression already enabled — "
                    f"segmentby {state['segmentby']!r}, orderby "
                    f"{state['orderby']!r} (unchanged)")
        with self._conn(writer=True) as conn:
            self._require_stamp(conn)
            conn.execute(sql.SQL(
                "ALTER TABLE readings SET (timescaledb.compress, "
                "timescaledb.compress_segmentby = {}, "
                "timescaledb.compress_orderby = {})").format(
                sql.Literal(_COMPRESS_SEGMENTBY),
                sql.Literal(_COMPRESS_ORDERBY)))
            return ("readings: compression enabled — segmentby "
                    f"{_COMPRESS_SEGMENTBY!r}, orderby {_COMPRESS_ORDERBY!r}")

    def add_retention_policy(self, compress_after: str,
                             drop_after: str) -> dict:
        """The compression + retention policy on ``readings`` — added
        if absent, left alone if present (``if_not_exists``).

        Both are Timescale SELECT functions returning the job id (-1
        and a NOTICE = already present, which is the idempotence the
        CLI's re-apply leans on). The intervals ride as BOUND
        parameters cast to interval — the policy file is data, and
        data never rides raw into SQL text; the grammar was validated
        at load (``_INTERVAL_RE``) and re-checked here, because a
        refused write is cheaper than a broken interval literal."""
        for label, interval in (("compress_after", compress_after),
                                ("drop_after", drop_after)):
            if not _INTERVAL_RE.match(interval):
                raise StoreError(
                    f"retention interval {interval!r} ({label}) is not "
                    "Timescale grammar 'N unit' (seconds/minutes/hours/"
                    "days/weeks) — the policy file is data, checked at "
                    "the boundary")
        with self._conn(writer=True) as conn:
            self._require_stamp(conn)
            # Explicit aliases: the connection's row factory yields
            # dicts, so the scalar result rides a named column.
            compression_job = conn.execute(
                "SELECT add_compression_policy("
                "'readings', compress_after => %s::interval, "
                "if_not_exists => TRUE) AS job_id",
                (compress_after,)).fetchone()["job_id"]
            retention_job = conn.execute(
                "SELECT add_retention_policy("
                "'readings', drop_after => %s::interval, "
                "if_not_exists => TRUE) AS job_id",
                (drop_after,)).fetchone()["job_id"]
            return {"compression_job": compression_job,
                    "retention_job": retention_job}
