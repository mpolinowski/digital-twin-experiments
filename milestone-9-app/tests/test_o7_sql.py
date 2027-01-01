"""The O7 hard proof, re-run against SQL — the T1 gate.

The m6 suite proved the device lane end-to-end over real sockets
against the fold. This re-runs the SAME sequence on the production
stack: the gateway mirrors every write into the TimescaleDB store
(injected — the edge never names the package), and the twin serves
/v1/devices from the projection. The fold runs alongside IN-PROCESS
as the parity reference: every document the SQL twin serves must equal
what the fold would serve — content and evidence stamp included (the
wire serializer is shared, so equal dicts are equal bytes; payload-
level byte identity is test_store.py's gate).

The reference is in-process, not a second server: m4's serve() binds
its handler class, so two twins in one process would share one app.
The wire bytes are the same code path either way; this test owns the
behavioral sequence over sockets, with the gateway's mirror in the
loop.
"""
from __future__ import annotations

import hashlib
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from milestone_4_app.api import server as m4_server
from milestone_4_app.devices import read_devices
from milestone_6_app.deploy.gateway import gateway

from milestone_9_app.migrate import migrate

APP_DIR = Path(__file__).resolve().parents[1]
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"
GATEWAY_POLICIES = (Path(gateway.__file__).resolve().parents[2] / "api"
                    / "policies.json")

# Dev tokens — the same shape .env.example ships (config, not code),
# and the same spec the m6 O7 harness uses: the gateway authenticates
# the caller, and the STANDALONE twin (m4) authenticates on its own —
# the edge forwards the caller's bearer (gateway.forward).
TOKEN_SPEC = ("ops:tok-ops,contractor:tok-con,analytics:tok-analytics,"
              "auditor:tok-auditor")

USER_ADD_BODY = json.dumps({
    "action": "add", "username": "mia", "level": "operator",
    "subject": "ops", "base_version": 1})


@pytest.fixture(scope="module")
def policies():
    return gateway.load_policies(GATEWAY_POLICIES)


@pytest.fixture(scope="module")
def tokens():
    return gateway.parse_tokens(TOKEN_SPEC)


def _get(url: str, token: str | None = None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=5) as resp:
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


def _post(url: str, token: str, body: str | None):
    headers = {"Authorization": f"Bearer {token}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = body.encode("utf-8")
    else:
        data = None
    request = urllib.request.Request(url, method="POST", data=data,
                                     headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_o7_device_lane_end_to_end_against_sql(policies, tokens, tmp_path,
                                                clean_dsn):
    # The O7 hard proof, over real sockets, on the SQL stack: a
    # placement lands in the audit sidecar AND mirrors into the store,
    # the twin serves it back folded from the projection (room DERIVED,
    # never stored twice), a stale base is a 409 naming the current
    # version, REMOVE masks the item AND its history, re-placing the
    # same device is a NEW item with a fresh counter, a user lands on
    # the roster — every document equal to the fold oracle's — and
    # the canonical log's sha256 is IDENTICAL before and after all of it.
    canonical_before = hashlib.sha256(M1_LOG.read_bytes()).hexdigest()

    # GIVEN the production build: the store from the repo seeds and the
    # still-empty lane — m9-migrate is the explicit import step, and
    # the gateway will fill the lane (the mirror rides along):
    lane = tmp_path / "audit.jsonl"
    lane.write_text("", encoding="utf-8")
    store = migrate(clean_dsn, audit_path=lane)

    # GIVEN the twin on the projection and the edge that mirrors into it:
    twin_policies = m4_server.load_policies()
    sql_app = m4_server.TwinAPI(M1_LOG, twin_policies, audit_path=lane,
                                store=store)
    sql_server = m4_server.serve(sql_app, tokens, host="127.0.0.1", port=0)
    gw_server = gateway.serve(policies, tokens,
                              f"http://127.0.0.1:{sql_server.server_address[1]}",
                              host="127.0.0.1", port=0, audit_path=lane,
                              store=store)
    base = f"http://127.0.0.1:{gw_server.server_address[1]}"
    threads = [threading.Thread(target=s.serve_forever, daemon=True)
               for s in (sql_server, gw_server)]
    for t in threads:
        t.start()

    def fold_doc():
        """The parity reference: the SAME doc from the fold, in-process.

        Same records, same seeds, same lane — the only difference is
        WHERE the write lanes come from. Any divergence between the
        projection and the fold shows up here, by name."""
        payload = read_devices(sql_app.records, {}, discovery_path=None,
                               audit_path=lane)
        return m4_server.with_evidence(sql_app.records, sql_app.events_path,
                                       payload)

    def sql_devices_doc():
        status, doc = _get(f"{base}/v1/devices", "tok-ops")
        assert status == 200
        return doc

    def assert_wire_parity():
        # Content parity against the fold oracle, over sockets. The
        # WIRE serializer is shared by both modes (m4's handler:
        # sort_keys=True — the contract since m4, forwarded verbatim by
        # the edge), so equal dicts ARE equal bytes on the wire; the
        # payload's own byte identity — canonical key order, inputs_used
        # entries included — is test_store.py's parity gate, at the
        # function level. Dict == would let reordered KEYS pass, but a
        # re-serializing comparison here would be circular (sort_keys
        # normalizes both sides); the serializer is the same code, so
        # content equality is the claim this test owns.
        assert sql_devices_doc() == fold_doc()

    try:
        # WHEN ops places the first sensor of the shift (base 0 — the
        # seeds place nobody):
        place = json.dumps({"action": "place", "device_id": "wc-01",
                            "point": {"x": 3.0, "y": 0.5},
                            "base_version": 0})
        status, record = _post(f"{base}/v1/devices/placements", "tok-ops",
                               place)
        # THEN the 201 IS the audit row — version = base + 1, provenance
        # kept, the item's UUID MINTED by the edge, promised only once
        # on disk:
        assert status == 201
        assert record["version"] == 1 and record["base_version"] == 0
        assert record["origin"] == "ui" and record["actor"] == "ops"
        pid = record["placement_id"]
        assert gateway._is_uuid(pid)
        lines = lane.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1 and json.loads(lines[0]) == record

        # AND the projection serves it back folded — room DERIVED by
        # containment (x=3.0, y=0.5 sits in canning, from the store's
        # imported layout), grid-aligned — with the item's inputs (the
        # gate): the journal line that built it, line 1 of the lane:
        doc = sql_devices_doc()
        placed = doc["devices"]["placed"]
        assert [p["device_id"] for p in placed] == ["wc-01"]
        assert placed[0]["placement_id"] == pid
        assert placed[0]["room"] == "canning"
        assert placed[0]["grid_aligned"] is True
        assert placed[0]["version"] == 1
        assert placed[0]["inputs_used"] == [
            {"line": 1, "action": "place", "version": 1}]
        # AND the fold oracle agrees:
        assert_wire_parity()

        # WHEN a client moves it against a STALE base (place can never
        # go stale — it always starts a NEW item at 0 — so move is the
        # stale vector):
        stale_move = json.dumps({"action": "move", "device_id": "wc-01",
                                 "placement_id": pid,
                                 "point": {"x": 3.25, "y": 0.75},
                                 "base_version": 0})
        status, payload = _post(f"{base}/v1/devices/placements", "tok-ops",
                                stale_move)
        # THEN 409 naming the CURRENT version of the ITEM — the staleness
        # check reads the projection (the gateway folds the lane before
        # deciding; the store mirrors what the lane took), no stale write
        # lands:
        assert status == 409
        assert f"item {pid!r} is at version 1" in payload["detail"]
        assert len(lane.read_text(encoding="utf-8").splitlines()) == 1

        # WHEN ops moves it against the CURRENT base:
        move = json.dumps({"action": "move", "device_id": "wc-01",
                           "placement_id": pid,
                           "point": {"x": 3.25, "y": 0.75},
                           "base_version": 1})
        status, record = _post(f"{base}/v1/devices/placements", "tok-ops",
                               move)
        assert status == 201 and record["version"] == 2
        # AND the chain grew — place AND move, in journal order (the
        # refused stale move never entered the lane, so it is not here
        # either) — with the mirror stamping the SAME line numbers:
        doc = sql_devices_doc()
        assert doc["devices"]["placed"][0]["inputs_used"] == [
            {"line": 1, "action": "place", "version": 1},
            {"line": 2, "action": "move", "version": 2},
        ]
        assert_wire_parity()

        # WHEN ops removes the item (Mike's ruling: remove deletes the
        # item AND its history — the journal stays append-only, the
        # masking is the fold's, and the projection's too):
        remove = json.dumps({"action": "remove", "device_id": "wc-01",
                             "placement_id": pid, "base_version": 2})
        status, record = _post(f"{base}/v1/devices/placements", "tok-ops",
                               remove)
        assert status == 201 and record["version"] == 3
        # THEN the projection serves an EMPTY floor — the removed item's
        # place/move history never surfaces again:
        doc = sql_devices_doc()
        assert doc["devices"]["placed"] == []
        assert_wire_parity()

        # AND re-placing the SAME device is a NEW item — fresh UUID,
        # fresh counter starting at 0 (the dead end is gone):
        status, record = _post(f"{base}/v1/devices/placements", "tok-ops",
                               place)
        assert status == 201
        assert record["placement_id"] != pid
        assert record["version"] == 1
        doc = sql_devices_doc()
        placed = doc["devices"]["placed"]
        assert [p["device_id"] for p in placed] == ["wc-01"]
        assert placed[0]["placement_id"] == record["placement_id"]
        assert placed[0]["version"] == 1
        # AND the NEW item's chain is only its own line (journal line
        # 4) — the masked item's history never leaks into it:
        assert placed[0]["inputs_used"] == [
            {"line": 4, "action": "place", "version": 1}]
        assert_wire_parity()

        # AND a user lands on the roster through the OTHER lane — the
        # roster read from the store's users table, the doc-level counter
        # starting at the seed's 1:
        status, record = _post(f"{base}/v1/users", "tok-ops", USER_ADD_BODY)
        assert status == 201
        assert record["version"] == 2 and record["username"] == "mia"
        doc = sql_devices_doc()
        assert [u["username"] for u in doc["devices"]["users"]] == ["mia"]
        assert doc["devices"]["users"][0]["subject"] == "ops"
        assert_wire_parity()

        # WHEN a contractor tries either lane:
        status, _ = _post(f"{base}/v1/devices/placements", "tok-con", place)
        assert status == 403
        status, _ = _post(f"{base}/v1/users", "tok-con", USER_ADD_BODY)
        assert status == 403
        # THEN the lane did NOT grow — five records (place, move,
        # remove, re-place, user), nothing more:
        assert len(lane.read_text(encoding="utf-8").splitlines()) == 5

        # AND the canonical log is untouched — the sha256 proof:
        assert hashlib.sha256(M1_LOG.read_bytes()).hexdigest() \
            == canonical_before
    finally:
        for s in (gw_server, sql_server):
            s.shutdown()
            s.server_close()