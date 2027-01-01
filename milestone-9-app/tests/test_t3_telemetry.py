"""T3's telemetry gates: the history in the hypertable, the windowed
lane through the edge, and the read-only hook.

The criteria, pinned one by one:

1. The hypertable holds the full history — the cited count IS the
   table's own (SELECT count(*), never the writer's memory) — and the
   latest-wins view serves m8's wire contract byte-for-byte against a
   fresh LiveHub fed the identical corpus.
2. The windowed chart buckets fold from the continuous aggregates and
   match the pure fold (``fold_readings``) on a shared corpus —
   LIST-equal, in the chart's own reading order (bucket, device_id,
   metric).
3. ``/v1/telemetry``'s time-window lane answers through the edge for
   the granted subjects (contractor's explicit ``read:telemetry``,
   analytics through ``read``), and an unauthorized subject is refused
   BY NAME — default-deny unchanged.
4. ``twin_ro`` exists, SELECTs, and is refused on every write by name;
   the empty knob is a named note, never a guessed password; the
   ``.env.example`` carries the attach step's DSN shape (placeholder —
   config, not rediscovery).

The substrate is the test database (conftest's ``pg_dsn`` — twin_test
on :5433); the gates never trash the store the twin serves. No server
→ every store test skips by name with the reason printed (mission T1).
"""
from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import psycopg
import psycopg.conninfo
import psycopg.sql
import pytest

from milestone_4_app.api import server as m4_server
from milestone_4_app.devices import read_devices
from milestone_6_app.deploy.gateway import gateway

from milestone_9_app.live import LiveHub
from milestone_9_app.migrate import migrate
from milestone_9_app.store import (
    RO_PASSWORD_ENV,
    RO_ROLE,
    StoreError,
    fold_readings,
)

APP_DIR = Path(__file__).resolve().parents[1]
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"
GATEWAY_POLICIES = (Path(gateway.__file__).resolve().parents[2] / "api"
                    / "policies.json")
ENV_EXAMPLE = APP_DIR / ".env.example"

# Dev tokens — the same shape .env.example ships (config, not code),
# and the same spec the o7 harness uses.
TOKEN_SPEC = ("ops:tok-ops,contractor:tok-con,analytics:tok-analytics,"
              "auditor:tok-auditor")

BIRTH_AT = "2026-12-31T11:59:00.000+00:00"

# The corpus: two born-and-online devices, strictly advancing instants
# per (device, metric) — the lane's own fail-closed rule (ties do not
# outrank honest stamps). Values are multiples of 0.25: every partial
# sum stays exact in IEEE-754, so SQL's avg and the fold's sum/len
# agree bit-for-bit and the parity oracle is LIST-equality, not a
# tolerance. The string value pins the all-NULL bucket (a bool/string
# carries no numeric index — avg folds to NULL, never to zero).
DEVICES = (
    ("SIM-CAM", ["temp_c", "vibration"]),
    ("SIM-PUMP", ["temp_c", "flow_lpm", "status"]),
)
READINGS = (
    ("SIM-CAM", "temp_c", 21.5, "2026-12-31T12:00:00.000+00:00"),
    ("SIM-CAM", "temp_c", 22.25, "2026-12-31T12:00:30.000+00:00"),
    ("SIM-CAM", "temp_c", 21.75, "2026-12-31T12:01:00.000+00:00"),
    ("SIM-CAM", "vibration", 0.25, "2026-12-31T12:00:10.000+00:00"),
    ("SIM-CAM", "vibration", 0.5, "2026-12-31T12:02:00.000+00:00"),
    ("SIM-PUMP", "temp_c", 61.25, "2026-12-31T12:00:20.000+00:00"),
    ("SIM-PUMP", "temp_c", 61.5, "2026-12-31T12:05:00.000+00:00"),
    ("SIM-PUMP", "flow_lpm", 12.25, "2026-12-31T12:00:40.000+00:00"),
    ("SIM-PUMP", "flow_lpm", 12.0, "2026-12-31T12:06:00.000+00:00"),
    ("SIM-PUMP", "status", "ok", "2026-12-31T12:03:00.000+00:00"),
)


@pytest.fixture(scope="module")
def policies():
    return gateway.load_policies(GATEWAY_POLICIES)


@pytest.fixture(scope="module")
def tokens():
    return gateway.parse_tokens(TOKEN_SPEC)


def _seed(store, hub=None):
    """The bridge's flow at the store's scale: BIRTH first (the lane is
    fail-closed — data never enters a device that is not born-and-
    online), then the readings. The hub, when given, is fed the SAME
    corpus — the wire reference for the latest-wins comparison."""
    for device_id, metrics in DEVICES:
        store.note_birth({"device_id": device_id, "emitter": "m9-sim",
                          "metrics": metrics}, None, BIRTH_AT)
        if hub is not None:
            hub.note_birth(device_id, BIRTH_AT, "m9-sim", metrics)
    for device_id, metric, value, ts in READINGS:
        store.note_reading(device_id, metric, value, ts)
        if hub is not None:
            hub.note_reading(device_id, metric, value, ts)


def _refresh_caggs(store):
    """Fold the continuous aggregates NOW — evidence, not a background
    worker's timing. The caggs are created WITH NO DATA; the refresh
    policy would fold them on its own minute, but a gate proves the
    fold, it does not wait on a cron.

    Two drills baked into the shape: refresh_continuous_aggregate
    refuses to run inside a transaction block (autocommit), and the
    regclass argument rides as a STRING literal — an identifier
    ("readings_1m") resolves as a column reference, not a relation
    name."""
    with psycopg.connect(store.dsn, autocommit=True) as conn:
        for table in ("readings_1m", "readings_10m", "readings_1h"):
            conn.execute(psycopg.sql.SQL(
                "CALL refresh_continuous_aggregate({}::regclass, NULL, "
                "NULL)").format(psycopg.sql.Literal(table)))


def _with_value_num(rows):
    """The fold oracle's input: read_window's rows plus the derived
    numeric index, derived the way note_reading derives it at write
    time — int/float fold, bool/string carry NULL. If the derivation
    drifts from the write path, the parity assertion fails loudly:
    that is the oracle's whole job."""
    out = []
    for row in rows:
        value = json.loads(row["value"])
        num = (float(value)
               if isinstance(value, (int, float))
               and not isinstance(value, bool) else None)
        out.append({**row, "value_num": num})
    return out


def _get(url: str, token: str | None = None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as resp:
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


# ---------------------------------------------------------------------------
# criterion 1 — the full history, and the wire contract it serves
# ---------------------------------------------------------------------------

def test_hypertable_holds_full_history_and_latest_wins_matches_the_wire(
        seeded_store):
    # GIVEN the corpus seeded through the bridge's own flow (births
    # first — the lane is fail-closed):
    hub = LiveHub()
    _seed(seeded_store, hub)

    # THEN the hypertable holds the full history — and the cited count
    # IS the table's own (SELECT count(*), never the writer's memory;
    # the bridge's summary() discipline, at the gate's scale):
    published = len(READINGS)
    assert seeded_store.counts()["readings"] == published
    with psycopg.connect(seeded_store.dsn) as conn:
        direct = conn.execute("SELECT count(*) FROM readings").fetchone()[0]
    assert direct == published

    # AND the latest-wins view serves m8's wire contract byte-for-byte:
    # the SAME dicts a fresh LiveHub holds for the SAME corpus — the
    # value and the wire's own ts word, per device, per metric.
    doc = read_devices([], {}, store=seeded_store, discovery_path=None,
                       audit_path=None)
    store_devices = {d["device_id"]: d
                     for d in doc["devices"]["discovered"]}
    hub_devices = {d["device_id"]: d for d in hub.status()["devices"]}
    assert set(store_devices) == {did for did, _ in DEVICES}
    for device_id, _metrics in DEVICES:
        assert store_devices[device_id]["readings"] == \
            hub_devices[device_id]["readings"]


# ---------------------------------------------------------------------------
# criterion 2 — the caggs fold, and the pure fold is the oracle
# ---------------------------------------------------------------------------

def test_windowed_buckets_fold_from_caggs_and_match_the_pure_fold(
        seeded_store):
    # GIVEN the shared corpus, folded two ways:
    _seed(seeded_store)
    _refresh_caggs(seeded_store)
    raw = _with_value_num(seeded_store.read_window())

    # THEN every grain's cagg answer is LIST-equal to the pure fold's —
    # same buckets, same order (bucket, device_id, metric: the chart's
    # own reading order), same counts, same NULLs, same last_value
    # blob. The cagg's SQL and the fold must never drift; this is
    # where they say so.
    for grain in ("1m", "10m", "1h"):
        folded = seeded_store.read_buckets(grain)
        assert folded == fold_readings(raw, grain), \
            f"grain {grain}: the cagg and the pure fold disagree"

    # AND the fold's own rules are visible in the answer — the all-
    # string bucket folds to NULLs (never zero), and the throughput
    # counts sum to the published history:
    one_m = seeded_store.read_buckets("1m")
    status_buckets = [b for b in one_m if b["metric"] == "status"]
    assert len(status_buckets) == 1
    assert status_buckets[0]["avg_value"] is None
    assert status_buckets[0]["min_value"] is None
    assert status_buckets[0]["max_value"] is None
    assert sum(b["n"] for b in one_m) == len(READINGS)


# ---------------------------------------------------------------------------
# criterion 3 — the windowed lane through the edge, policy-gated
# ---------------------------------------------------------------------------

def test_windowed_lane_answers_through_the_edge_and_refuses_by_name(
        policies, tokens, tmp_path, clean_dsn):
    # GIVEN the production build with the corpus in the hypertable,
    # the twin on the projection and the edge in front of it (the o7
    # harness's shape — real sockets, real authn, real policy):
    lane = tmp_path / "audit.jsonl"
    lane.write_text("", encoding="utf-8")
    store = migrate(clean_dsn, audit_path=lane)
    _seed(store)
    _refresh_caggs(store)

    twin_policies = m4_server.load_policies()
    sql_app = m4_server.TwinAPI(M1_LOG, twin_policies, audit_path=lane,
                                store=store)
    sql_server = m4_server.serve(sql_app, tokens, host="127.0.0.1",
                                 port=0)
    # The edge's token dict is {token: subject} (parse_tokens' own
    # shape) — the guest rides the SAME parser as every other subject,
    # so the spec's discipline (no duplicates, no empties) is unchanged:
    edge_tokens = gateway.parse_tokens(
        f"{TOKEN_SPEC},guest:tok-guest")
    gw_server = gateway.serve(
        policies, edge_tokens,
        f"http://127.0.0.1:{sql_server.server_address[1]}",
        host="127.0.0.1", port=0, audit_path=lane, store=store)
    base = f"http://127.0.0.1:{gw_server.server_address[1]}"
    threads = [threading.Thread(target=s.serve_forever, daemon=True)
               for s in (sql_server, gw_server)]
    for t in threads:
        t.start()

    try:
        # WHEN contractor asks for SIM-CAM's raw history in a window —
        # the explicit read:telemetry grant, answered from the
        # hypertable:
        query = urllib.parse.urlencode({
            "from": "2026-12-31T12:00:00Z",
            "to": "2026-12-31T12:00:59Z",
            "device": "SIM-CAM"})
        status, payload = _get(f"{base}/v1/telemetry?{query}", "tok-con")
        # THEN the window lane answers — source hypertable, the rows
        # inside the window oldest-first, the query echoed:
        assert status == 200
        assert payload["source"] == "hypertable"
        assert [r["ts"] for r in payload["telemetry"]] == [
            "2026-12-31T12:00:00.000+00:00",
            "2026-12-31T12:00:10.000+00:00",
            "2026-12-31T12:00:30.000+00:00"]
        assert all(r["device_id"] == "SIM-CAM"
                   for r in payload["telemetry"])
        assert payload["query"]["device"] == "SIM-CAM"
        assert payload["truncated"] is False

        # WHEN analytics asks for folded buckets (the read prefix
        # reaches read:telemetry — the grant rides policies.json as
        # data):
        query = urllib.parse.urlencode({
            "from": "2026-12-31T12:00:00Z", "bucket": "1m"})
        status, payload = _get(f"{base}/v1/telemetry?{query}",
                               "tok-analytics")
        # THEN the buckets fold from the named aggregate, and the
        # throughput sums to the published history:
        assert status == 200
        assert payload["source"] == "readings_1m"
        assert sum(b["n"] for b in payload["buckets"]) == len(READINGS)

        # WHEN a subject policies.json does not know asks (the edge's
        # default-deny, unchanged by T3):
        status, payload = _get(f"{base}/v1/telemetry?device=SIM-CAM",
                               "tok-guest")
        # THEN the refusal names the subject, the action, and the
        # default that denied it:
        assert status == 403
        assert payload["error"] == "forbidden"
        assert payload["subject"] == "guest"
        assert payload["action"] == "read:telemetry"
        assert "default deny" in payload["detail"]

        # AND no token at all is 401 — authn before any lane:
        status, _payload = _get(f"{base}/v1/telemetry?device=SIM-CAM")
        assert status == 401
    finally:
        sql_server.shutdown()
        gw_server.shutdown()


def test_policy_grants_name_the_telemetry_lane_and_default_deny_holds(
        seeded_store):
    # The twin's OWN policy check (the edge's is the same code — the o7
    # harness pins it over sockets): contractor's explicit grant,
    # analytics/auditor/ops through the read prefix, and the unknown
    # subject falls through to default-deny — T3 changed no grant.
    app = m4_server.TwinAPI(M1_LOG, m4_server.load_policies(),
                            store=seeded_store)
    query = {"device": ["SIM-CAM"], "from": ["2026-12-31T12:00:00Z"]}
    for subject in ("contractor", "analytics", "auditor", "ops"):
        status, payload = app.dispatch("GET", "/v1/telemetry", subject,
                                       query)
        assert status == 200, subject
        assert payload["source"] == "hypertable", subject
    status, payload = app.dispatch("GET", "/v1/telemetry", "guest", query)
    assert status == 403
    assert payload["error"] == "forbidden"
    assert payload["subject"] == "guest"
    assert payload["action"] == "read:telemetry"
    assert "default deny" in payload["detail"]


def test_zone_and_window_together_are_refused_by_name():
    # zone is the log's vocabulary; the store's readings carry no zone
    # column. The two ride together, the lane refuses — by name.
    with pytest.raises(m4_server.ApiError) as excinfo:
        m4_server.read_telemetry([], {"zone": "dock",
                                      "from": "2026-12-31T12:00:00Z"})
    detail = str(excinfo.value)
    assert "zone" in detail and "cannot ride together" in detail


def test_window_without_a_store_is_a_named_400_never_a_silent_log_scan():
    # The log's telemetry rows carry no device id and no buckets —
    # asking for a window without a store is a named refusal, not a
    # quiet answer to a question the log cannot answer.
    with pytest.raises(m4_server.ApiError) as excinfo:
        m4_server.read_telemetry([], {"device": "SIM-CAM"})
    assert "history" in str(excinfo.value)


def test_metric_only_without_a_store_stays_on_the_log_lane_byte_for_byte():
    # The pre-T3 contract, pinned: metric alone scans the log, and the
    # answer carries NO source stamp (the log lane's evidence rides on
    # the caller's stamp — the "source" key's absence IS the marker).
    records = [(1, {"at": "2026-12-31T12:00:00",
                    "type": "telemetry_read",
                    "payload": {"zone": "dock", "metric": "temp_c",
                                "value": 21.5,
                                "ts": "2026-12-31T12:00:00.000+00:00"}})]
    payload = m4_server.read_telemetry(records, {"metric": "temp_c"})
    assert set(payload) == {"telemetry", "truncated", "limit"}
    assert payload["telemetry"] == [{
        "line": 1,
        "ts": "2026-12-31T12:00:00.000+00:00",
        "metric": "temp_c",
        "value": 21.5,
        "zone": "dock"}]


def test_a_grain_without_a_cagg_is_a_named_500_never_a_blame_on_the_caller(
        seeded_store):
    # The store's refusal rides as a plain ValueError — the dispatch
    # maps it to a named 500 naming the offending grain, never a 400
    # that blames the caller for the projection's vocabulary.
    app = m4_server.TwinAPI(M1_LOG, m4_server.load_policies(),
                            store=seeded_store)
    status, payload = app.dispatch("GET", "/v1/telemetry", "contractor",
                                   {"bucket": ["7d"]})
    assert status == 500
    assert payload["error"] == "refused"
    assert "7d" in payload["detail"]
    assert "grain" in payload["detail"]


# ---------------------------------------------------------------------------
# criterion 4 — the read-only role, the Grafana seam
# ---------------------------------------------------------------------------

def _drop_readonly_role(store):
    """Test-owned cleanup: the CLI NEVER drops a role (its discipline),
    but a gate that inherits a role proves nothing about creation —
    the test revokes what it granted and drops what it made, so the
    creation pin runs against a world where the role truly is absent."""
    role = psycopg.sql.Identifier(RO_ROLE)
    with psycopg.connect(store.dsn, autocommit=True) as conn:
        exists = conn.execute(
            "SELECT 1 AS one FROM pg_roles WHERE rolname = %s",
            (RO_ROLE,)).fetchone() is not None
        if not exists:
            return
        conn.execute(psycopg.sql.SQL(
            "REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}"
        ).format(role))
        conn.execute(psycopg.sql.SQL(
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
            "REVOKE ALL ON TABLES FROM {}").format(role))
        conn.execute(psycopg.sql.SQL("DROP ROLE {}").format(role))


def _ro_dsn(store_dsn: str, password: str) -> str:
    params = psycopg.conninfo.conninfo_to_dict(store_dsn)
    return psycopg.conninfo.make_conninfo(**{**params, "user": RO_ROLE,
                                             "password": password})


def test_readonly_role_selects_and_is_refused_on_every_write(seeded_store):
    # GIVEN the declared knob (the test's own password — alphanumeric,
    # the compose DSN gotcha's discipline):
    seeded_store.ensure_readonly_role("rotest123")

    # THEN the role exists and SELECTs the store:
    with psycopg.connect(_ro_dsn(seeded_store.dsn, "rotest123"),
                         autocommit=True) as conn:
        n = conn.execute("SELECT count(*) FROM readings").fetchone()[0]
        assert n == seeded_store.counts()["readings"]

        # AND every write is refused BY NAME — the lane's fail-closed
        # discipline, at the role's scale:
        for stmt in (
                "INSERT INTO readings (device_id, metric, value, ts, "
                "ts_text) VALUES ('SIM-GHOST', 'temp_c', '1', now(), "
                "'now')",
                "UPDATE readings SET value_num = 0 "
                "WHERE device_id = 'nobody'",
                "DELETE FROM readings WHERE device_id = 'nobody'"):
            with pytest.raises(psycopg.Error) as excinfo:
                conn.execute(stmt)
            assert "permission denied" in str(excinfo.value)


def test_readonly_role_converges_to_the_declared_knob(seeded_store):
    # The declared knob is authoritative — a consumer holding an older
    # password re-attaches with the new one (config, not rediscovery):
    seeded_store.ensure_readonly_role("rofirst123")
    note = seeded_store.ensure_readonly_role("rosecond456")
    assert "converged" in note
    with pytest.raises(psycopg.Error):
        psycopg.connect(_ro_dsn(seeded_store.dsn, "rofirst123"),
                        connect_timeout=3)
    with psycopg.connect(_ro_dsn(seeded_store.dsn, "rosecond456"),
                         autocommit=True) as conn:
        conn.execute("SELECT count(*) AS n FROM readings").fetchone()


def test_empty_readonly_knob_is_a_named_note_never_a_guessed_password(
        seeded_store):
    # The empty knob: a named note, and NO role — the build never
    # guesses a password (the Grafana seam attaches when the operator
    # declares one).
    _drop_readonly_role(seeded_store)
    note = seeded_store.ensure_readonly_role("")
    assert RO_ROLE in note and RO_PASSWORD_ENV in note
    with psycopg.connect(seeded_store.dsn, autocommit=True) as conn:
        assert conn.execute(
            "SELECT 1 AS one FROM pg_roles WHERE rolname = %s",
            (RO_ROLE,)).fetchone() is None


def test_non_alphanumeric_readonly_knob_is_refused(seeded_store):
    # Compose substitutes the knob into DSN strings un-escaped — a
    # punctuation-bearing password breaks the URL. Refused by name,
    # never substituted into a broken DSN.
    with pytest.raises(StoreError, match="alphanumeric"):
        seeded_store.ensure_readonly_role("bad-pass!")


def test_env_example_ships_the_readonly_dsn_shape():
    # The attach step's DSN shape — placeholder, committed: config,
    # not rediscovery. The consumer (Grafana, later) attaches with
    # this shape and the declared knob's password.
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    assert re.search(
        r'TWIN_RO_DSN="postgresql://twin_ro:[^"@]+@[a-z0-9.:-]+/[a-z0-9_]+"',
        text), "the .env.example must carry the read-only DSN shape"
    assert re.search(r'^TWIN_RO_PASSWORD="[^"]+"$', text, re.M), \
        "the .env.example must declare the knob"