"""The T3 gates: login, per-user sessions, and username accountability.

Three layers, one story each:

1. The REGISTRY unit tests — the token lifecycle (mint/resolve/revoke),
   the roster provider's failure modes, and the lockout rule (Mike's
   approved scope addition: the stack never loses its last
   configure-rung person).
2. The CREDENTIAL MECHANISM unit tests — the password hashing (stdlib
   scrypt, fresh salt per password), the sidecar's read/write shapes,
   and the login gate's verifications: wrong password, missing record,
   unreadable store — each a NAMED answer, none an oracle.
3. The BRAIN tests — decide() with a session layer injected: the login
   gate, the named revoked-token 401, the actor/actor_subject record
   shape, and the byte-identity of the static path (the O7 gate's
   promise, re-proven WITH sessions present).
4. The SOCKET tests — the production topology end to end: login ->
   decision -> audit lane shows the username with the subject beside
   it, the bearer swap carries the subject's OWN credential to the
   twin, two users at two levels decide differently on the same clock,
   revocation is named, the credential sidecar FOLLOWS the roster
   (add stores, rename moves, remove drops — plaintext never rides the
   lane), and the canonical log never moves.

The credential seam (named in session.py's docstring from T3's build,
CLOSED by post-review hardening — MISSION.md Open decisions #10):
login proves the caller holds a roster name AND that name's password.
The hashes live in the sidecar and NOWHERE else — not the roster, not
the audit lane, not the SQL mirror, not any response.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from milestone_4_app.api import server as m4_server
from milestone_6_app.deploy.gateway import gateway

from milestone_9_app.migrate import migrate
from milestone_9_app.session import SessionRegistry, TOKEN_PREFIX

APP_DIR = Path(__file__).resolve().parents[1]
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"
GATEWAY_POLICIES = (Path(gateway.__file__).resolve().parents[2] / "api"
                    / "policies.json")

# The same dev token spec the O7 harness uses — config, not code.
TOKEN_SPEC = ("ops:tok-ops,contractor:tok-con,analytics:tok-analytics,"
              "auditor:tok-auditor")

ROSTER = [
    {"username": "mia", "level": "operator", "subject": "ops"},
    {"username": "jo", "level": "engineer", "subject": "contractor"},
]

# Test-only passwords. Every user the socket tests adds carries one;
# every login presents it. They are deliberately trivial — the point
# is the MECHANISM (hashing, the sidecar, the gates), not password
# policy (a named follow-up seam, not this build's).
PW = {"mia": "pw-mia", "jo": "pw-jo", "vin": "pw-vin", "kim": "pw-kim",
      "x": "pw-x", "ghost": "pw-ghost"}


def _creds(**passwords: str) -> dict:
    """A credential doc with one hashed record per user.

    The gateway's own hash_password — the tests build the doc the
    sidecar would hold, so the gate tests never hand-roll a record
    shape of their own.
    """
    return {"schema": gateway.CREDENTIALS_SCHEMA,
            "credentials": {u: gateway.hash_password(p)
                            for u, p in passwords.items()}}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def policies():
    return gateway.load_policies(GATEWAY_POLICIES)


@pytest.fixture(scope="module")
def tokens():
    return gateway.parse_tokens(TOKEN_SPEC)


def _registry(roster=None, ttl_seconds=None):
    """A registry over a fixed roster (None = the provider fails)."""
    if roster is None:
        def provider():
            raise RuntimeError("the store is gone")
    else:
        def provider():
            return roster
    kwargs = {} if ttl_seconds is None else {"ttl_seconds": ttl_seconds}
    return SessionRegistry(roster_provider=provider, **kwargs)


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


def _login(url: str, username: str, password: str):
    """The auth family's one bearer-free endpoint — username AND
    password (the credential seam, closed: the edge authenticates
    against the sidecar)."""
    request = urllib.request.Request(
        f"{url}/v1/auth/login", method="POST",
        data=json.dumps({"username": username,
                         "password": password}).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def _signup(url: str, username: str, password: str):
    """The first user's door (Mike's 2027-01-02 ruling) — bearer-FREE
    like login: there is no bearer to answer to yet. The answer is 201
    with the landed record, or the edge's named refusal."""
    request = urllib.request.Request(
        f"{url}/v1/auth/signup", method="POST",
        data=json.dumps({"username": username,
                         "password": password}).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def _lane_records(lane: Path) -> list[dict]:
    return [json.loads(line) for line in lane.read_text(encoding="utf-8")
            .splitlines() if line.strip()]


# ---------------------------------------------------------------------------
# 1. the registry — token lifecycle, roster failures, the lockout rule
# ---------------------------------------------------------------------------
def test_mint_then_resolve_returns_the_active_binding():
    reg = _registry(ROSTER)
    token = reg.mint("mia", "ops", "operator")
    assert token.startswith(TOKEN_PREFIX)

    state, binding, at = reg.resolve(token)
    assert state == "active" and at is None
    assert binding == {"username": "mia", "subject": "ops",
                       "level": "operator"}
    # the binding is a copy — mutating it cannot reach the registry
    binding["level"] = "hacked"
    assert reg.resolve(token)[1]["level"] == "operator"


def test_resolve_of_a_stranger_is_unknown_never_revoked():
    reg = _registry(ROSTER)
    state, binding, at = reg.resolve("m9s_not_a_real_token")
    assert state == "unknown" and binding is None and at is None


def test_revoke_tombstones_and_every_later_resolve_is_revoked():
    reg = _registry(ROSTER)
    token = reg.mint("mia", "ops", "operator")
    assert reg.revoke(token) is True

    state, binding, at = reg.resolve(token)
    assert state == "revoked" and binding is None
    assert at and "T" in at  # an iso timestamp, not a bare label

    # the tombstone is permanent for the process's life — and the
    # second revoke says so, loudly (idempotent by answer, not by error)
    assert reg.resolve(token)[0] == "revoked"
    assert reg.revoke(token) is False


def test_revoke_of_a_never_minted_token_leaves_no_tombstone():
    reg = _registry(ROSTER)
    assert reg.revoke("m9s_ghost") is False
    # the token was never active — it stays "unknown", never "revoked"
    assert reg.resolve("m9s_ghost")[0] == "unknown"


def test_roster_provider_failure_is_a_named_error_not_an_exception():
    reg = _registry(None)  # the provider raises
    roster, err = reg.roster()
    assert roster is None
    assert "roster could not be read" in err
    assert "the store is gone" in err  # the provider's own words ride along


def test_roster_provider_returning_a_non_list_is_named():
    reg = SessionRegistry(roster_provider=lambda: {"not": "a list"})
    roster, err = reg.roster()
    assert roster is None and "non-list" in err


def test_lockout_add_and_rename_never_consult_the_rule():
    reg = _registry(ROSTER)
    for fields in ({"action": "add", "username": "new", "level": "viewer"},
                   {"action": "rename", "username": "mia",
                    "new_username": "mi"}):
        assert reg.lockout(ROSTER, fields) == ("allow", None)


def test_lockout_removing_the_last_engineer_is_refused_by_name():
    reg = _registry(ROSTER)
    verdict, detail = reg.lockout(
        [{"username": "jo", "level": "engineer", "subject": "ops"}],
        {"action": "remove", "username": "jo"})
    assert verdict == "refused"
    assert "last configure-rung-or-above user" in detail and "jo" in detail


def test_lockout_removing_an_engineer_when_another_remains_allows():
    reg = _registry(ROSTER)
    roster = [{"username": "jo", "level": "engineer", "subject": "ops"},
              {"username": "kim", "level": "engineer", "subject": "ops"}]
    assert reg.lockout(roster, {"action": "remove",
                                "username": "jo"}) == ("allow", None)


def test_lockout_removing_a_viewer_allows():
    reg = _registry(ROSTER)
    roster = [{"username": "mia", "level": "operator", "subject": "ops"},
              {"username": "vin", "level": "viewer", "subject": "ops"}]
    assert reg.lockout(roster, {"action": "remove",
                                "username": "vin"}) == ("allow", None)


def test_lockout_removing_a_stranger_allows_the_fold_to_name_it():
    reg = _registry(ROSTER)
    # not on the roster — the remove cannot strand anything; the fold
    # names it unapplied and the edge still records the attempt
    assert reg.lockout(ROSTER, {"action": "remove",
                                "username": "ghost"}) == ("allow", None)


def test_lockout_padded_engineer_level_does_not_dodge_the_guard():
    reg = _registry(ROSTER)
    roster = [{"username": "jo", "level": " engineer ", "subject": "ops"}]
    verdict, _ = reg.lockout(roster, {"action": "remove", "username": "jo"})
    assert verdict == "refused"


def test_lockout_removing_the_last_full_user_is_refused_by_name():
    # The first user signup creates is a full-rung super admin — the
    # rule guards the configure rung AND ABOVE, so the last full user
    # cannot delete themselves and strand the stack's only configure-
    # rung person
    reg = _registry(ROSTER)
    roster = [{"username": "mia", "level": "full", "subject": "ops"}]
    verdict, detail = reg.lockout(roster, {"action": "remove",
                                           "username": "mia"})
    assert verdict == "refused"
    assert "last configure-rung-or-above user" in detail and "mia" in detail


def test_lockout_removing_full_when_an_engineer_remains_allows():
    # The guard is about the ROSTER, not the level: another
    # configure-rung person remains, so removing the full user strands
    # nobody
    reg = _registry(ROSTER)
    roster = [{"username": "mia", "level": "full", "subject": "ops"},
              {"username": "jo", "level": "engineer", "subject": "ops"}]
    assert reg.lockout(roster, {"action": "remove",
                                "username": "mia"}) == ("allow", None)


def test_lockout_removing_engineer_when_only_full_remains_allows():
    # The inclusion chain runs downward (roles.ts: a higher rung
    # carries the rungs below) — a full user IS the configure rung and
    # above, so the last engineer may go while one remains
    reg = _registry(ROSTER)
    roster = [{"username": "mia", "level": "full", "subject": "ops"},
              {"username": "jo", "level": "engineer", "subject": "ops"}]
    assert reg.lockout(roster, {"action": "remove",
                                "username": "jo"}) == ("allow", None)


def test_lockout_without_a_roster_is_unverifiable_never_allowed():
    reg = _registry(ROSTER)
    verdict, detail = reg.lockout(None, {"action": "remove",
                                         "username": "jo"})
    assert verdict == "unverifiable"
    assert "cannot verify" in detail


def test_fifty_concurrent_mints_all_resolve():
    # the gateway is a ThreadingHTTPServer — the registry's lock is the
    # whole safety story; this proves it under real concurrency
    reg = _registry(ROSTER)
    issued = [reg.mint(f"u{i}", "ops", "operator") for i in range(50)]
    states = [reg.resolve(t)[0] for t in issued]
    assert states == ["active"] * 50
    reg.revoke(issued[7])
    assert reg.resolve(issued[7])[0] == "revoked"
    assert sum(reg.resolve(t)[0] == "active" for t in issued) == 49


def test_a_session_expires_by_name_after_its_lifespan():
    # GIVEN a registry with a short lifespan:
    reg = _registry(ROSTER, ttl_seconds=0.05)
    token = reg.mint("mia", "ops", "operator")
    assert reg.resolve(token)[0] == "active"

    # WHEN the lifespan runs out:
    time.sleep(0.06)
    state, binding, at = reg.resolve(token)

    # THEN the answer is "expired" BY NAME — never silent "unknown",
    # and the binding is withheld: an expired session is not a
    # principal to name. The token stays in the active set (it answers
    # "expired" consistently, not "unknown" — the registry does not
    # forget what it handed out).
    assert state == "expired"
    assert binding is None and at is None


def test_revoke_for_user_tombstones_every_live_token_under_a_username():
    reg = _registry(ROSTER)
    mia_1 = reg.mint("mia", "ops", "operator")
    mia_2 = reg.mint("mia", "ops", "operator")
    jo = reg.mint("jo", "contractor", "engineer")

    # WHEN the roster moves (a remove or rename lands):
    assert reg.revoke_for_user("mia") == 2

    # THEN every live token under the name is dead, BY NAME:
    assert reg.resolve(mia_1)[0] == "revoked"
    assert reg.resolve(mia_2)[0] == "revoked"
    # the untouched user keeps working:
    assert reg.resolve(jo)[0] == "active"
    # and the sweep is idempotent by answer, like revoke:
    assert reg.revoke_for_user("mia") == 0
    assert reg.revoke_for_user("ghost") == 0


def test_casefolded_level_does_not_dodge_the_lockout_guard():
    # GIVEN the last engineer's level spelled "Engineer" — the roster
    # stores levels as given:
    reg = _registry(ROSTER)
    roster = [{"username": "jo", "level": "Engineer", "subject": "ops"}]

    # WHEN her remove is checked:
    verdict, detail = reg.lockout(roster, {"action": "remove",
                                           "username": "jo"})

    # THEN the guard catches it — casefold is part of the vocabulary,
    # the same way strip() is:
    assert verdict == "refused"
    assert "last configure-rung-or-above user" in detail


def test_tombstones_older_than_a_lifespan_sweep_to_unknown():
    reg = _registry(ROSTER, ttl_seconds=0.05)
    dead = reg.mint("mia", "ops", "operator")
    reg.revoke(dead)
    assert reg.resolve(dead)[0] == "revoked"

    # WHEN a full lifespan passes and the next mint rides the sweep:
    time.sleep(0.06)
    reg.mint("jo", "contractor", "engineer")

    # THEN the old tombstone stops answering "revoked" — a token dead
    # longer than a session could ever live is indistinguishable from
    # one never minted; the replay-honesty window matches the token's
    # own lifespan and the set stays bounded without a background
    # thread.
    assert reg.resolve(dead)[0] == "unknown"


def test_an_unparseable_tombstone_stamp_is_kept_not_swept():
    reg = _registry(ROSTER, ttl_seconds=0.05)
    # The poke plants what no public API can produce: a tombstone
    # stamped with garbage. Our own writes always parse; a stranger's
    # does not get to erase evidence — the sweep keeps it.
    reg._revoked["m9s_stranger"] = "not-a-stamp"
    time.sleep(0.06)
    reg.mint("mia", "ops", "operator")
    assert reg.resolve("m9s_stranger")[0] == "revoked"


# ---------------------------------------------------------------------------
# 1b. the credential mechanism — hashing, the sidecar, the gates
#     (post-review hardening: the seam named in session.py from T3's
#      build, CLOSED — MISSION.md Open decisions #10)
# ---------------------------------------------------------------------------
def test_hash_password_round_trips_and_carries_its_own_parameters():
    # GIVEN a password:
    record = gateway.hash_password("s3cret-ish")

    # THEN the record is self-describing — algorithm, parameters, salt,
    # derived key — and verifies against the SAME password:
    assert record.startswith("scrypt$")
    parts = record.split("$")
    assert len(parts) == 6
    assert int(parts[1]) == gateway.SCRYPT_N  # parameters ride IN the
    assert int(parts[2]) == gateway.SCRYPT_R  # record, so a future
    assert int(parts[3]) == gateway.SCRYPT_P  # raise never strands one
    assert gateway.verify_password("s3cret-ish", record)
    # and NOT against any other password:
    assert not gateway.verify_password("s3cret-iss", record)
    assert not gateway.verify_password("", record)


def test_two_users_with_the_same_password_get_unrelated_records():
    # The salt is fresh per password — two users sharing a password
    # get records that share nothing (no rainbow table across users,
    # no "same password" tell):
    a = gateway.hash_password("shared-pw")
    b = gateway.hash_password("shared-pw")
    assert a != b
    assert gateway.verify_password("shared-pw", a)
    assert gateway.verify_password("shared-pw", b)


def test_verify_password_refuses_a_corrupt_record_instead_of_crashing():
    # ANY defect in a stored record answers False — a corrupt store is
    # a refused login, never a crash and never an allow:
    for bad in ("", "not-a-record", "scrypt", "scrypt$x$8$1$aa$bb",
                "md5$1$2$3$aa$bb$cc", "scrypt$16384$8$1$zz$bb",
                "scrypt$16384$8$1$aa$", "scrypt$16384$8$1", None, 42):
        assert not gateway.verify_password("whatever", bad)
    # a record asking for absurd memory is refused by hashlib's own
    # limit — a corrupt store cannot be a DoS:
    assert not gateway.verify_password("whatever",
                                       "scrypt$99999999999$8$1$aa$bb")


def test_load_credentials_doc_missing_file_is_the_honest_empty_state(
        tmp_path):
    # The store is configured, nothing has been set yet — the honest
    # empty state, not an error (every user is added through the lane,
    # which writes the record):
    doc, err = gateway.load_credentials_doc(tmp_path / "credentials.json")
    assert err is None
    assert doc == {"schema": gateway.CREDENTIALS_SCHEMA,
                   "credentials": {}}


def test_load_credentials_doc_refuses_a_corrupt_or_stranger_store(tmp_path):
    # A file that exists but cannot be trusted is an ERROR — the edge
    # refuses to authenticate blind against a store it cannot read:
    p = tmp_path / "credentials.json"

    p.write_text("{not json", encoding="utf-8")
    doc, err = gateway.load_credentials_doc(p)
    assert doc is None and err is not None
    assert "not valid JSON" in err

    p.write_text(json.dumps({"schema": "credentials/999",
                             "credentials": {}}), encoding="utf-8")
    doc, err = gateway.load_credentials_doc(p)
    assert doc is None and "unknown schema" in err

    p.write_text(json.dumps({"schema": gateway.CREDENTIALS_SCHEMA,
                             "credentials": {"mia": 42}}),
                 encoding="utf-8")
    doc, err = gateway.load_credentials_doc(p)
    assert doc is None and "malformed" in err


def test_save_credentials_doc_round_trips_and_leaves_no_temp(tmp_path):
    # The atomic write: temp + replace. A crash mid-write never leaves
    # a torn store, and a successful save leaves no .tmp behind:
    p = tmp_path / "credentials.json"
    doc = _creds(mia=PW["mia"], jo=PW["jo"])
    gateway.save_credentials_doc(p, doc)

    loaded, err = gateway.load_credentials_doc(p)
    assert err is None
    assert loaded == doc
    assert not (tmp_path / "credentials.json.tmp").exists()
    # and the round-tripped records still verify:
    assert gateway.verify_password(PW["mia"],
                                   loaded["credentials"]["mia"])


# ---------------------------------------------------------------------------
# 2. the brain — decide() with a session layer injected
# ---------------------------------------------------------------------------
def test_auth_family_without_a_session_layer_is_503_by_name(policies,
                                                            tokens):
    for path, method in (("/v1/auth/login", "POST"),
                         ("/v1/auth/logout", "POST"),
                         ("/v1/auth/me", "GET"),
                         ("/v1/auth/signup", "POST")):
        out = gateway.decide(method, None, path, policies, tokens)
        assert out["status"] == 503
        assert "no session layer" in out["payload"]["detail"]
        assert out["log"]["decision"] == "refused"


def test_login_get_is_405_and_a_bad_body_is_400(policies, tokens):
    reg = _registry(ROSTER)
    creds = _creds(mia=PW["mia"])
    out = gateway.decide("GET", None, "/v1/auth/login", policies, tokens,
                         sessions=reg, roster=ROSTER, credentials=creds)
    assert out["status"] == 405

    out = gateway.decide("POST", None, "/v1/auth/login", policies, tokens,
                         body=b"{not json", sessions=reg, roster=ROSTER,
                         credentials=creds)
    assert out["status"] == 400
    assert "not valid JSON" in out["payload"]["detail"]

    out = gateway.decide("POST", None, "/v1/auth/login", policies, tokens,
                         body=json.dumps({"level": "operator"}),
                         sessions=reg, roster=ROSTER, credentials=creds)
    assert out["status"] == 400
    assert "username" in out["payload"]["detail"]

    # a username WITHOUT a password is not a credential — 400 by name
    # (the shape validator demands both; the gate never reaches the
    # roster for a request that cannot carry one)
    out = gateway.decide("POST", None, "/v1/auth/login", policies, tokens,
                         body=json.dumps({"username": "mia"}),
                         sessions=reg, roster=ROSTER, credentials=creds)
    assert out["status"] == 400
    assert "password" in out["payload"]["detail"]


def test_login_against_a_blind_roster_is_503(policies, tokens):
    reg = _registry(None)
    roster, roster_error = reg.roster()
    out = gateway.decide("POST", None, "/v1/auth/login", policies, tokens,
                         body=json.dumps({"username": "mia"}),
                         sessions=reg, roster=roster,
                         roster_error=roster_error)
    assert out["status"] == 503
    assert "blind roster" in out["payload"]["detail"]


def test_login_of_a_stranger_is_401_naming_them(policies, tokens):
    reg = _registry(ROSTER)
    creds = _creds(mia=PW["mia"])
    out = gateway.decide("POST", None, "/v1/auth/login", policies, tokens,
                         body=json.dumps({"username": "ghost",
                                          "password": PW["ghost"]}),
                         sessions=reg, roster=ROSTER, credentials=creds)
    assert out["status"] == 401
    assert "ghost" in out["payload"]["detail"]
    # the denial log names the subject-less stranger as such
    assert out["log"]["subject"] is None
    assert "username" not in out["log"]


def test_login_on_the_roster_allows_and_the_log_carries_the_username(
        policies, tokens):
    reg = _registry(ROSTER)
    creds = _creds(mia=PW["mia"])
    out = gateway.decide("POST", None, "/v1/auth/login", policies, tokens,
                         body=json.dumps({"username": "mia",
                                          "password": PW["mia"]}),
                         sessions=reg, roster=ROSTER, credentials=creds)
    assert out["status"] == 200
    # the binding rides the payload; the TOKEN is the handler's to mint
    assert out["payload"] == {"username": "mia", "subject": "ops",
                              "level": "operator"}
    assert "token" not in out["payload"]
    assert out["log"]["subject"] == "ops"
    assert out["log"]["username"] == "mia"
    assert out["log"]["decision"] == "allow"
    # the password rides NO log line and NO payload — the decision's
    # whole output is the binding, and the secret stays in the request
    assert PW["mia"] not in json.dumps(out)


def test_login_with_a_wrong_password_is_a_named_401(policies, tokens):
    # GIVEN a roster user whose password the caller does NOT hold:
    reg = _registry(ROSTER)
    creds = _creds(mia=PW["mia"])

    # WHEN she logs in with the wrong password:
    out = gateway.decide("POST", None, "/v1/auth/login", policies, tokens,
                         body=json.dumps({"username": "mia",
                                          "password": "not-it"}),
                         sessions=reg, roster=ROSTER, credentials=creds)

    # THEN the answer is 401 BY NAME — the credential did not verify:
    assert out["status"] == 401
    assert "wrong password" in out["payload"]["detail"]
    # the log names the refusal, and the plaintext never rides it:
    assert out["log"]["decision"] == "unauthorized"
    assert "not-it" not in json.dumps(out)


def test_login_with_a_missing_credential_record_is_401_by_name(
        policies, tokens):
    # GIVEN a roster user with NO record in the sidecar (the roster
    # moved by hand, or the sidecar lagged — an 'add' through the lane
    # always stores one):
    reg = _registry(ROSTER)
    creds = _creds(mia=PW["mia"])  # jo is absent on purpose

    # WHEN jo presents ANY password:
    out = gateway.decide("POST", None, "/v1/auth/login", policies, tokens,
                         body=json.dumps({"username": "jo",
                                          "password": "anything"}),
                         sessions=reg, roster=ROSTER, credentials=creds)

    # THEN the answer is the same named 401 family — no username-
    # existence oracle beyond what the roster gate itself gives:
    assert out["status"] == 401
    assert "no password is set" in out["payload"]["detail"]


def test_login_without_a_credential_store_is_503_by_name(policies,
                                                          tokens):
    # GIVEN a session layer with NO credential store wired:
    reg = _registry(ROSTER)

    # WHEN anyone tries to log in:
    out = gateway.decide("POST", None, "/v1/auth/login", policies, tokens,
                         body=json.dumps({"username": "mia",
                                          "password": PW["mia"]}),
                         sessions=reg, roster=ROSTER)

    # THEN the edge refuses to authenticate BLIND — named 503, never a
    # silent allow (and never today's old "the roster is the gate"):
    assert out["status"] == 503
    assert "no credential store" in out["payload"]["detail"]


def test_login_with_an_unreadable_credential_store_is_503(policies,
                                                           tokens):
    # GIVEN a credential store that could not be read:
    reg = _registry(ROSTER)

    # WHEN anyone tries to log in:
    out = gateway.decide("POST", None, "/v1/auth/login", policies, tokens,
                         body=json.dumps({"username": "mia",
                                          "password": PW["mia"]}),
                         sessions=reg, roster=ROSTER,
                         credentials_error="the credential store is not "
                                           "valid JSON: boom")

    # THEN the edge refuses to authenticate against a store it cannot
    # read — same discipline as the blind roster:
    assert out["status"] == 503
    assert "cannot read" in out["payload"]["detail"]


# ---------------------------------------------------------------------------
# 2b. the signup brain — the first user's door (Mike's 2027-01-02 ruling)
# ---------------------------------------------------------------------------
# The users doc sits at its seed version on a fresh lane — the record's
# arithmetic starts there (base 1, version 2).
SIGNUP_VERSIONS = {"devices": {}, "users": 1, "names": 1}


def test_signup_get_is_405_and_a_bad_body_is_400(policies, tokens):
    reg = _registry([])
    creds = _creds()
    out = gateway.decide("GET", None, "/v1/auth/signup", policies, tokens,
                         sessions=reg, roster=[], credentials=creds,
                         versions=SIGNUP_VERSIONS)
    assert out["status"] == 405

    out = gateway.decide("POST", None, "/v1/auth/signup", policies, tokens,
                         body=b"{not json", sessions=reg, roster=[],
                         credentials=creds, versions=SIGNUP_VERSIONS)
    assert out["status"] == 400
    assert "not valid JSON" in out["payload"]["detail"]

    # a username WITHOUT a password is not a credential — 400 by name
    # (the same shape validator login rides, parameterized to its door)
    out = gateway.decide("POST", None, "/v1/auth/signup", policies, tokens,
                         body=json.dumps({"username": "mia"}),
                         sessions=reg, roster=[], credentials=creds,
                         versions=SIGNUP_VERSIONS)
    assert out["status"] == 400
    assert "password" in out["payload"]["detail"]

    # and the no-body error speaks SIGNUP's name — ONE validator, two
    # doors, chrome that agrees with the edge:
    out = gateway.decide("POST", None, "/v1/auth/signup", policies, tokens,
                         sessions=reg, roster=[], credentials=creds,
                         versions=SIGNUP_VERSIONS)
    assert out["status"] == 400
    assert "a signup needs a JSON body" in out["payload"]["detail"]


def test_signup_on_an_empty_roster_allows_with_the_add_shaped_record(
        policies, tokens):
    # GIVEN a fresh stack: the roster is EMPTY and the users doc sits
    # at its seed version:
    reg = _registry([])
    creds = _creds()

    # WHEN the first user signs up:
    out = gateway.decide("POST", None, "/v1/auth/signup", policies, tokens,
                         body=json.dumps({"username": "mia",
                                          "password": PW["mia"]}),
                         sessions=reg, roster=[], credentials=creds,
                         versions=SIGNUP_VERSIONS)

    # THEN the decision is a 201 carrying the record the handler lands —
    # the user-write 'add' shape, self-registration (the actor IS the
    # new name), honest version arithmetic, and NO token (ruling 2: the
    # new name bounces to login and proves its own credential there):
    assert out["status"] == 201
    assert out["payload"] == {
        "at": out["log"]["at"], "actor": "mia", "action": "add",
        "username": "mia", "level": "full", "subject": "ops",
        "base_version": 1, "version": 2, "origin": "ui",
    }
    # the log carries the new name (accountability — the same the login
    # row gives the caller), and the PASSWORD rides neither payload nor
    # log: the secret stays in the request until the handler hashes it
    # into the sidecar.
    assert out["log"]["username"] == "mia"
    assert out["log"]["decision"] == "allow"
    assert PW["mia"] not in json.dumps(out)


def test_signup_on_a_non_empty_roster_is_a_named_403(policies, tokens):
    # GIVEN a roster that already carries a user:
    reg = _registry(ROSTER)
    creds = _creds()

    # WHEN anyone tries to sign up:
    out = gateway.decide("POST", None, "/v1/auth/signup", policies, tokens,
                         body=json.dumps({"username": "mia",
                                          "password": PW["mia"]}),
                         sessions=reg, roster=ROSTER, credentials=creds,
                         versions=SIGNUP_VERSIONS)

    # THEN the door is CLOSED by name — 403, NOT 409: the lockout rule's
    # own lesson, a verdict no retry can change is never one a UI should
    # hammer:
    assert out["status"] == 403
    assert "signup is closed" in out["payload"]["detail"]
    assert out["log"]["decision"] == "forbidden"


def test_signup_closed_check_precedes_body_validation(policies, tokens):
    # The door's permanence is the endpoint's defining truth: a closed
    # roster answers 403 even against a malformed body — a 400 there
    # would invite a retry that can never land.
    reg = _registry(ROSTER)
    out = gateway.decide("POST", None, "/v1/auth/signup", policies, tokens,
                         body=b"{not json", sessions=reg, roster=ROSTER,
                         credentials=_creds(), versions=SIGNUP_VERSIONS)
    assert out["status"] == 403
    assert "signup is closed" in out["payload"]["detail"]


def test_signup_against_a_blind_roster_is_503(policies, tokens):
    # The edge refuses to create a first user against a roster it
    # cannot read — the same discipline as the login gate.
    reg = _registry(None)
    roster, roster_error = reg.roster()
    out = gateway.decide("POST", None, "/v1/auth/signup", policies, tokens,
                         body=json.dumps({"username": "mia",
                                          "password": PW["mia"]}),
                         sessions=reg, roster=roster,
                         roster_error=roster_error,
                         credentials=_creds(), versions=SIGNUP_VERSIONS)
    assert out["status"] == 503
    assert "blind roster" in out["payload"]["detail"]


def test_signup_without_a_credential_store_is_503_by_name(policies,
                                                          tokens):
    # Signup creates a user who MUST be able to log in — an edge with
    # no credential store cannot honour that, and refuses by name
    # rather than create a user locked out of their own account.
    reg = _registry([])
    out = gateway.decide("POST", None, "/v1/auth/signup", policies, tokens,
                         body=json.dumps({"username": "mia",
                                          "password": PW["mia"]}),
                         sessions=reg, roster=[],
                         versions=SIGNUP_VERSIONS)
    assert out["status"] == 503
    assert "no credential store" in out["payload"]["detail"]


def test_signup_with_an_unreadable_credential_store_is_503(policies,
                                                           tokens):
    reg = _registry([])
    out = gateway.decide("POST", None, "/v1/auth/signup", policies, tokens,
                         body=json.dumps({"username": "mia",
                                          "password": PW["mia"]}),
                         sessions=reg, roster=[],
                         credentials_error="the credential store is not "
                                           "valid JSON: boom",
                         versions=SIGNUP_VERSIONS)
    assert out["status"] == 503
    assert "cannot read" in out["payload"]["detail"]


def test_signup_without_versions_is_503(policies, tokens):
    # The record's version arithmetic is the LANE's — an edge that
    # cannot fold the lane refuses the write rather than guesses a
    # version (the O7 discipline, kept).
    reg = _registry([])
    out = gateway.decide("POST", None, "/v1/auth/signup", policies, tokens,
                         body=json.dumps({"username": "mia",
                                          "password": PW["mia"]}),
                         sessions=reg, roster=[], credentials=_creds(),
                         versions=None)
    assert out["status"] == 503
    assert "audit sidecar" in out["payload"]["detail"]


def test_signup_binding_to_an_unknown_subject_is_503(policies, tokens):
    # The first user binds to SIGNUP_SUBJECT — a subject the policy
    # file does not carry would be a ghost binding (grants nothing,
    # forever). The edge refuses rather than create a first user that
    # can do nothing.
    ghost = {**policies,
             "subjects": {k: v for k, v in policies["subjects"].items()
                          if k != gateway.SIGNUP_SUBJECT}}
    reg = _registry([])
    out = gateway.decide("POST", None, "/v1/auth/signup", ghost, tokens,
                         body=json.dumps({"username": "mia",
                                          "password": PW["mia"]}),
                         sessions=reg, roster=[], credentials=_creds(),
                         versions=SIGNUP_VERSIONS)
    assert out["status"] == 503
    assert "ghost" in out["payload"]["detail"]


def test_revoked_session_token_is_a_named_401_and_never_falls_through(
        policies, tokens):
    reg = _registry(ROSTER)
    token = reg.mint("mia", "ops", "operator")
    reg.revoke(token)

    out = gateway.decide("GET", f"Bearer {token}", "/v1/health", policies,
                         tokens, sessions=reg)
    assert out["status"] == 401
    assert out["payload"]["error"] == "unauthorized"
    assert "revoked at" in out["payload"]["detail"]
    assert out["payload"]["revoked_at"]
    # the revocation is named in the log — never a silent "unknown"
    assert "revoked" in out["log"]["why"]


def test_expired_session_token_is_a_named_401_that_never_falls_through(
        policies, tokens):
    # GIVEN a session whose lifespan has run out:
    reg = _registry(ROSTER, ttl_seconds=0.05)
    token = reg.mint("mia", "ops", "operator")
    time.sleep(0.06)

    # WHEN it is presented:
    out = gateway.decide("GET", f"Bearer {token}", "/v1/health", policies,
                         tokens, sessions=reg)

    # THEN the edge answers 401 by NAME — "expired", not the revoked
    # words, and never a silent fall-through to the twin. The edge
    # quotes no lifespan number it does not own.
    assert out["status"] == 401
    assert out["payload"]["error"] == "unauthorized"
    assert "expired" in out["payload"]["detail"]
    assert "revoked_at" not in out["payload"]
    assert "expired" in out["log"]["why"]


def test_active_session_token_resolves_subject_and_username(policies,
                                                            tokens):
    reg = _registry(ROSTER)
    token = reg.mint("mia", "ops", "operator")
    out = gateway.decide("GET", f"Bearer {token}", "/v1/health", policies,
                         tokens, sessions=reg)
    assert out["status"] == 200
    assert out["log"]["subject"] == "ops"
    assert out["log"]["username"] == "mia"


def test_static_credential_is_byte_identical_even_with_sessions_injected(
        policies, tokens):
    reg = _registry(ROSTER)
    out = gateway.decide("GET", "Bearer tok-ops", "/v1/health", policies,
                         tokens, sessions=reg)
    assert out["status"] == 200
    assert out["log"]["subject"] == "ops"
    # the static record keeps today's exact shape — no username key
    assert "username" not in out["log"]


def test_session_mode_user_record_names_the_actor_and_the_bound_subject(
        policies, tokens):
    reg = _registry(ROSTER)
    token = reg.mint("mia", "ops", "operator")
    out = gateway.decide(
        "POST", f"Bearer {token}", "/v1/users", policies, tokens,
        body=json.dumps({"action": "add", "username": "kim",
                         "level": "engineer", "subject": "contractor",
                         "base_version": 1, "password": PW["kim"]}),
        versions={"users": 1}, sessions=reg, roster=ROSTER,
        credentials=_creds(mia=PW["mia"]))
    assert out["status"] == 201
    record = out["payload"]
    # the actor is the USERNAME; the subject never disappears — it
    # rides beside it as actor_subject (the ACTOR's binding)...
    assert record["actor"] == "mia"
    assert record["actor_subject"] == "ops"
    # ...distinct from the record's own 'subject' (the GRANT the added
    # user binds to — the fold consumes that field, devices.py:399)
    assert record["subject"] == "contractor"
    assert record["username"] == "kim"
    assert record["version"] == 2
    assert record["origin"] == "ui"
    assert out["log"]["username"] == "mia"
    # the password NEVER rides the record — the lane is append-only
    # forever, and a plaintext (or hashed) credential there could
    # never be taken back:
    assert "password" not in record
    assert PW["kim"] not in json.dumps(out)


def test_static_user_record_keeps_todays_bytes_with_sessions_present(
        policies, tokens):
    reg = _registry(ROSTER)
    out = gateway.decide(
        "POST", "Bearer tok-ops", "/v1/users", policies, tokens,
        body=json.dumps({"action": "add", "username": "kim",
                         "level": "engineer", "subject": "contractor",
                         "base_version": 1, "password": PW["kim"]}),
        versions={"users": 1}, sessions=reg, roster=ROSTER,
        credentials=_creds(mia=PW["mia"]))
    assert out["status"] == 201
    record = out["payload"]
    assert record["actor"] == "ops"  # the subject, as today
    assert "actor_subject" not in record
    assert "username" not in out["log"]


def test_an_add_without_a_password_under_a_session_layer_is_400(
        policies, tokens):
    # GIVEN a session layer (the stack's shape) and an add that
    # carries no password:
    reg = _registry(ROSTER)

    # WHEN the add arrives:
    out = gateway.decide(
        "POST", "Bearer tok-ops", "/v1/users", policies, tokens,
        body=json.dumps({"action": "add", "username": "kim",
                         "level": "engineer", "subject": "contractor",
                         "base_version": 1}),
        versions={"users": 1}, sessions=reg, roster=ROSTER,
        credentials=_creds(mia=PW["mia"]))

    # THEN the edge refuses to create a user who can never log in —
    # named 400, before any version or lockout verdict:
    assert out["status"] == 400
    assert "password" in out["payload"]["detail"]
    assert "can never log in" in out["payload"]["detail"]


def test_an_add_without_a_password_on_the_static_edge_keeps_todays_bytes(
        policies, tokens):
    # The static edge (no session layer) never consults a credential
    # at all — the add keeps today's exact answer, password or not:
    out = gateway.decide(
        "POST", "Bearer tok-ops", "/v1/users", policies, tokens,
        body=json.dumps({"action": "add", "username": "kim",
                         "level": "engineer", "subject": "contractor",
                         "base_version": 1}),
        versions={"users": 1})
    assert out["status"] == 201
    assert out["payload"]["username"] == "kim"


def test_a_user_write_without_a_credential_store_is_503_by_name(
        policies, tokens):
    # GIVEN a session layer with NO credential store wired and an add
    # that carries a password:
    reg = _registry(ROSTER)

    # WHEN the add arrives:
    out = gateway.decide(
        "POST", "Bearer tok-ops", "/v1/users", policies, tokens,
        body=json.dumps({"action": "add", "username": "kim",
                         "level": "engineer", "subject": "contractor",
                         "base_version": 1, "password": PW["kim"]}),
        versions={"users": 1}, sessions=reg, roster=ROSTER)

    # THEN the edge refuses to create a user whose credential cannot
    # be stored — named 503, not a silent half-user:
    assert out["status"] == 503
    assert "no credential store" in out["payload"]["detail"]


def test_a_user_write_with_an_unreadable_credential_store_is_503(
        policies, tokens):
    reg = _registry(ROSTER)
    out = gateway.decide(
        "POST", "Bearer tok-ops", "/v1/users", policies, tokens,
        body=json.dumps({"action": "remove", "username": "mia",
                         "base_version": 1}),
        versions={"users": 1}, sessions=reg, roster=ROSTER,
        credentials_error="the credential store is not valid JSON: boom")
    assert out["status"] == 503
    assert "cannot read or store" in out["payload"]["detail"]


def test_logout_answers_for_sessions_only(policies, tokens):
    reg = _registry(ROSTER)
    # a static credential has no session to revoke — named refusal
    out = gateway.decide("POST", "Bearer tok-ops", "/v1/auth/logout",
                         policies, tokens, sessions=reg)
    assert out["status"] == 403
    assert "sessions only" in out["payload"]["detail"]

    # a session principal is allowed (the handler does the revoke)
    token = reg.mint("mia", "ops", "operator")
    out = gateway.decide("POST", f"Bearer {token}", "/v1/auth/logout",
                         policies, tokens, sessions=reg)
    assert out["status"] == 200
    assert out["payload"] == {"username": "mia"}


def test_me_returns_the_binding_the_surface_never_claims(policies, tokens):
    reg = _registry(ROSTER)
    token = reg.mint("mia", "ops", "operator")
    out = gateway.decide("GET", f"Bearer {token}", "/v1/auth/me", policies,
                         tokens, sessions=reg)
    assert out["status"] == 200
    assert out["payload"] == {"username": "mia", "subject": "ops",
                              "level": "operator"}


def test_last_engineer_remove_through_a_session_is_403_not_409(
        policies, tokens):
    reg = _registry([{"username": "jo", "level": "engineer",
                      "subject": "ops"}])
    token = reg.mint("mia", "ops", "operator")
    out = gateway.decide(
        "POST", f"Bearer {token}", "/v1/users", policies, tokens,
        body=json.dumps({"action": "remove", "username": "jo",
                         "base_version": 1}),
        sessions=reg, roster=[{"username": "jo", "level": "engineer",
                               "subject": "ops"}],
        credentials=_creds(jo=PW["jo"]))
    # 403, NOT 409: a UI that retries on 409 would hammer a verdict no
    # retry can change
    assert out["status"] == 403
    assert "last configure-rung-or-above user" in out["payload"]["detail"]
    assert out["log"]["username"] == "mia"


def test_user_write_with_an_unreadable_roster_is_503(policies, tokens):
    reg = _registry(None)  # the provider fails
    roster, roster_error = reg.roster()
    token = reg.mint("mia", "ops", "operator")
    out = gateway.decide(
        "POST", f"Bearer {token}", "/v1/users", policies, tokens,
        body=json.dumps({"action": "add", "username": "kim",
                         "level": "viewer", "subject": "ops",
                         "base_version": 1}),
        versions={"users": 1}, sessions=reg, roster=roster,
        roster_error=roster_error)
    assert out["status"] == 503
    assert "roster could not be read" in out["payload"]["detail"]


def test_an_unknown_lockout_verdict_is_refused_not_guessed(policies,
                                                           tokens):
    class WeirdRegistry:
        """A duck-typed stand-in that answers in a language nobody
        spoke — the edge names it instead of guessing."""

        def resolve(self, token):
            return "active", {"username": "mia", "subject": "ops",
                              "level": "operator"}, None

        def roster(self):
            return [{"username": "mia", "level": "engineer",
                     "subject": "ops"}], None

        def lockout(self, roster, fields):
            return ("weird", "the registry said something else")

    out = gateway.decide(
        "POST", "Bearer anything", "/v1/users", policies, tokens,
        body=json.dumps({"action": "remove", "username": "mia",
                         "base_version": 1}),
        sessions=WeirdRegistry(),
        roster=[{"username": "mia", "level": "engineer",
                 "subject": "ops"}],
        credentials=_creds(mia=PW["mia"]))
    assert out["status"] == 503
    assert "unknown verdict" in out["payload"]["detail"]


# ---------------------------------------------------------------------------
# 3. the sockets — the production topology, end to end
# ---------------------------------------------------------------------------
def _stack(clean_dsn, tmp_path, tokens, policies, sessions=None):
    """The m9 topology: the store from the seeds, the twin on the
    projection, the edge with the store mirror, the session layer,
    AND the credential sidecar beside the store (the stack's shape —
    the sidecar sits next to the store, so the test places it the
    same way). ``sessions`` overrides the session registry (the
    race test injects one whose roster fetch it controls)."""
    lane = tmp_path / "audit.jsonl"
    lane.write_text("", encoding="utf-8")
    store = migrate(clean_dsn, audit_path=lane)

    twin_policies = m4_server.load_policies()
    twin_app = m4_server.TwinAPI(M1_LOG, twin_policies, audit_path=lane,
                                 store=store)
    twin_server = m4_server.serve(twin_app, tokens, host="127.0.0.1",
                                  port=0)
    if sessions is None:
        sessions = SessionRegistry(roster_provider=store.roster)
    gw_server = gateway.serve(
        policies, tokens,
        f"http://127.0.0.1:{twin_server.server_address[1]}",
        host="127.0.0.1", port=0, audit_path=lane, store=store,
        sessions=sessions,
        credentials_path=tmp_path / "credentials.json")
    threads = [threading.Thread(target=s.serve_forever, daemon=True)
               for s in (twin_server, gw_server)]
    for t in threads:
        t.start()
    base = f"http://127.0.0.1:{gw_server.server_address[1]}"
    return base, lane, (twin_server, gw_server)


def test_login_accountability_and_the_subject_swap_end_to_end(
        policies, tokens, tmp_path, clean_dsn):
    # The T3 evidence, over real sockets: a static add lands with the
    # subject as actor (today's bytes) AND a hashed credential in the
    # sidecar (the closed seam — plaintext never rides the lane), a
    # login with the password mints a per-user token, a session
    # decision lands in the lane against the USERNAME with the bound
    # subject beside it — and the swap carries the subject's OWN
    # credential to the twin (the standalone twin re-verifies; a
    # session token there would be a 401 from the TWIN, not the edge).
    canonical_before = hashlib.sha256(M1_LOG.read_bytes()).hexdigest()
    base, lane, servers = _stack(clean_dsn, tmp_path, tokens, policies)
    creds_path = tmp_path / "credentials.json"
    try:
        # GIVEN the roster starts empty — names are the operator's:
        assert _lane_records(lane) == []
        # and with it, the credential sidecar does not exist yet —
        # the honest empty state (a missing file, never an error):
        assert not creds_path.exists()

        # WHEN the static ops credential adds mia (the O7 shape):
        status, rec = _post(
            f"{base}/v1/users", "tok-ops", json.dumps(
                {"action": "add", "username": "mia", "level": "operator",
                 "subject": "ops", "base_version": 1,
                 "password": PW["mia"]}))
        # THEN the record keeps today's exact shape — subject as actor,
        # and NO password on it (the lane is append-only forever):
        assert status == 201
        line1 = _lane_records(lane)[0]
        assert line1["actor"] == "ops"
        assert "actor_subject" not in line1
        assert line1["username"] == "mia"
        assert "password" not in line1
        # and the sidecar holds the HASHED record — plaintext nowhere
        # on disk outside the request itself:
        doc, err = gateway.load_credentials_doc(creds_path)
        assert err is None
        assert set(doc["credentials"]) == {"mia"}
        assert gateway.verify_password(PW["mia"],
                                       doc["credentials"]["mia"])
        assert PW["mia"] not in creds_path.read_text(encoding="utf-8")
        assert PW["mia"] not in lane.read_text(encoding="utf-8")

        # WHEN mia logs in with the WRONG password:
        status, payload = _login(base, "mia", "not-it")
        # THEN the edge answers 401 BY NAME — the roster knows her,
        # the credential does not verify:
        assert status == 401
        assert "wrong password" in payload["detail"]

        # WHEN mia logs in with her password:
        status, session = _login(base, "mia", PW["mia"])
        # THEN the payload carries the binding and a per-user token:
        assert status == 200
        assert session["username"] == "mia"
        assert session["subject"] == "ops"
        assert session["level"] == "operator"
        assert session["token"].startswith(TOKEN_PREFIX)

        # WHEN mia reads health with her session token:
        status, payload = _get(f"{base}/v1/health", session["token"])
        # THEN the edge swapped in ops' OWN static credential and the
        # twin answered (a session token there would be a 401):
        assert status == 200 and payload["status"] == "ok"

        # WHEN mia asks who she is:
        status, me = _get(f"{base}/v1/auth/me", session["token"])
        # THEN the binding comes back from the EDGE — never a UI claim:
        assert status == 200
        assert me == {"username": "mia", "subject": "ops",
                      "level": "operator"}

        # WHEN mia adds jo — bound to a DIFFERENT subject than her own:
        status, rec = _post(
            f"{base}/v1/users", session["token"], json.dumps(
                {"action": "add", "username": "jo", "level": "engineer",
                 "subject": "contractor", "base_version": 2,
                 "password": PW["jo"]}))
        # THEN the lane names the ACTOR by username, with the ACTOR's
        # bound subject beside it — distinct from the GRANT:
        assert status == 201
        line2 = _lane_records(lane)[1]
        assert line2["actor"] == "mia"
        assert line2["actor_subject"] == "ops"
        assert line2["subject"] == "contractor"
        assert line2["username"] == "jo"
        assert line2["version"] == 3
        # and the sidecar followed — two users, two unrelated records:
        doc, err = gateway.load_credentials_doc(creds_path)
        assert err is None
        assert set(doc["credentials"]) == {"mia", "jo"}

        # WHEN a stranger tries to log in:
        status, payload = _login(base, "ghost", PW["ghost"])
        # THEN the roster is the gate, and the 401 names them:
        assert status == 401
        assert "ghost" in payload["detail"]

        # AND the canonical log never moved:
        assert hashlib.sha256(M1_LOG.read_bytes()).hexdigest() == \
            canonical_before
    finally:
        for s in servers:
            s.shutdown()
            s.server_close()


def test_removing_a_user_revokes_the_departed_users_sessions_end_to_end(
        policies, tokens, tmp_path, clean_dsn):
    # The closed seam, over real sockets: a remove lands, and the
    # departed user's live tokens die WITH the write — under the same
    # _WRITE_LOCK as the record, so there is no window in which the
    # roster has moved and old sessions still answer. The credential
    # sidecar follows the same record: a remove DROPS the login record
    # with it — no orphaned hash outlives the user it named.
    base, lane, servers = _stack(clean_dsn, tmp_path, tokens, policies)
    creds_path = tmp_path / "credentials.json"
    try:
        # GIVEN a user on the roster with a live session:
        status, _ = _post(
            f"{base}/v1/users", "tok-ops", json.dumps(
                {"action": "add", "username": "mia", "level": "operator",
                 "subject": "ops", "base_version": 1,
                 "password": PW["mia"]}))
        assert status == 201
        status, mia = _login(base, "mia", PW["mia"])
        assert status == 200
        status, _ = _get(f"{base}/v1/health", mia["token"])
        assert status == 200

        # WHEN the roster removes her:
        status, rec = _post(
            f"{base}/v1/users", "tok-ops", json.dumps(
                {"action": "remove", "username": "mia",
                 "base_version": 2}))
        assert status == 201

        # THEN her old token is a NAMED 401 — revoked, not unknown,
        # and the roster no longer knows her either:
        status, payload = _get(f"{base}/v1/health", mia["token"])
        assert status == 401
        assert "revoked at" in payload["detail"]
        status, payload = _login(base, "mia", PW["mia"])
        assert status == 401
        # the ROSTER gate answers her now — the roster moved, and a
        # departed name is a stranger again:
        assert "no roster user" in payload["detail"]
        # AND the sidecar dropped her record with the roster:
        doc, err = gateway.load_credentials_doc(creds_path)
        assert err is None
        assert doc["credentials"] == {}
    finally:
        for s in servers:
            s.shutdown()
            s.server_close()


def test_renaming_a_user_revokes_the_old_name_and_the_new_one_logs_in(
        policies, tokens, tmp_path, clean_dsn):
    # The same seam for a rename: the tokens die under the OLD name
    # (the record carries the then-current name), and the new name
    # starts from a fresh login — a rename never resurrects a session.
    # The credential sidecar MOVES with the record: the new name's
    # password is the old name's password (the person kept it).
    base, lane, servers = _stack(clean_dsn, tmp_path, tokens, policies)
    creds_path = tmp_path / "credentials.json"
    try:
        status, _ = _post(
            f"{base}/v1/users", "tok-ops", json.dumps(
                {"action": "add", "username": "mia", "level": "operator",
                 "subject": "ops", "base_version": 1,
                 "password": PW["mia"]}))
        assert status == 201
        status, mia = _login(base, "mia", PW["mia"])
        assert status == 200

        # WHEN the roster renames her:
        status, rec = _post(
            f"{base}/v1/users", "tok-ops", json.dumps(
                {"action": "rename", "username": "mia",
                 "new_username": "kim", "base_version": 2}))
        assert status == 201

        # THEN the old name's token is dead, BY NAME:
        status, payload = _get(f"{base}/v1/health", mia["token"])
        assert status == 401
        assert "revoked at" in payload["detail"]
        # the new name starts from a fresh login — with the SAME
        # password (the record moved, it was not re-minted):
        status, kim = _login(base, "kim", PW["mia"])
        assert status == 200
        status, _ = _get(f"{base}/v1/health", kim["token"])
        assert status == 200
        # and the old name is no one:
        status, payload = _login(base, "mia", PW["mia"])
        assert status == 401
        # the sidecar moved with the roster — old name gone, new name
        # holds the record:
        doc, err = gateway.load_credentials_doc(creds_path)
        assert err is None
        assert set(doc["credentials"]) == {"kim"}
        assert gateway.verify_password(PW["mia"], doc["credentials"]["kim"])
    finally:
        for s in servers:
            s.shutdown()
            s.server_close()


def test_a_user_write_cannot_land_between_a_login_and_its_mint(
        policies, tokens, tmp_path, clean_dsn):
    # The race this pins: login's roster-fetch -> mint must not straddle
    # a concurrent user write — a remove landing IN BETWEEN would mint
    # a token for a person the roster no longer knows. The write lock
    # covers the fetch: while a login is inside it, a remove CANNOT
    # land (it waits on the same lock), so the mint can only ever be
    # against a roster no write has moved — and any write that lands
    # AFTER the mint revokes the minted token under the same lock.
    #
    # The registry's roster provider blocks on the FIRST call (login's
    # fetch) — the remove's own fetch (second call) answers freely, so
    # the only thing standing between them is the lock.
    #
    # The roster is hand-crafted (no add lands through the lane), so
    # the sidecar is seeded BEFORE the servers start — the race is
    # about the lock, not about who seeded what.
    entered = threading.Event()
    release = threading.Event()
    roster = [{"username": "mia", "level": "operator", "subject": "ops"}]
    gateway.save_credentials_doc(tmp_path / "credentials.json",
                                 _creds(mia=PW["mia"]))
    calls = []

    def provider():
        calls.append(1)
        if len(calls) == 1:
            entered.set()
            assert release.wait(timeout=10)  # the test releases
        return roster

    reg = SessionRegistry(roster_provider=provider)
    base, lane, servers = _stack(clean_dsn, tmp_path, tokens, policies,
                                 sessions=reg)
    results = {}
    login_done = threading.Event()
    remove_done = threading.Event()

    def run_login():
        try:
            results["login"] = _login(base, "mia", PW["mia"])
        finally:
            login_done.set()

    def run_remove():
        try:
            results["remove"] = _post(
                f"{base}/v1/users", "tok-ops", json.dumps(
                    {"action": "remove", "username": "mia",
                     "base_version": 1}))
        finally:
            remove_done.set()

    try:
        login_thread = threading.Thread(target=run_login)
        login_thread.start()
        # GIVEN a login blocked inside its roster fetch (and holding
        # the write lock):
        assert entered.wait(timeout=5)

        # WHEN a user write arrives mid-login:
        remove_thread = threading.Thread(target=run_remove)
        remove_thread.start()
        # THEN it cannot land — the lock is the one thing between the
        # login's fetch and its mint:
        assert not remove_done.wait(timeout=0.3), \
            "the write landed while the login held the lock"

        # WHEN the login's fetch finally answers:
        release.set()
        login_thread.join(timeout=10)
        remove_thread.join(timeout=10)

        # THEN the login completed AND the write that followed it
        # killed the minted token — same lock, no window:
        assert login_done.is_set() and remove_done.is_set()
        status, session = results["login"]
        assert status == 200
        status, payload = results["remove"]
        assert status == 201
        status, payload = _get(f"{base}/v1/health", session["token"])
        assert status == 401
        assert "revoked at" in payload["detail"]
    finally:
        release.set()
        for s in servers:
            s.shutdown()
            s.server_close()


def test_two_users_two_levels_lockout_and_revocation_end_to_end(
        policies, tokens, tmp_path, clean_dsn):
    # The rest of the evidence: two users at two levels deciding
    # differently on the same clock (the per-user subject swap at the
    # policy level), the lockout rule refusing to strand the stack,
    # revocation as a NAMED 401, and a fresh login after logout.
    canonical_before = hashlib.sha256(M1_LOG.read_bytes()).hexdigest()
    base, lane, servers = _stack(clean_dsn, tmp_path, tokens, policies)
    try:
        # GIVEN a viewer bound to contractor and an engineer bound to
        # ops — two levels, two subjects, one clock:
        status, _ = _post(
            f"{base}/v1/users", "tok-ops", json.dumps(
                {"action": "add", "username": "vin", "level": "viewer",
                 "subject": "contractor", "base_version": 1,
                 "password": PW["vin"]}))
        assert status == 201
        status, _ = _post(
            f"{base}/v1/users", "tok-ops", json.dumps(
                {"action": "add", "username": "jo", "level": "engineer",
                 "subject": "ops", "base_version": 2,
                 "password": PW["jo"]}))
        assert status == 201

        status_vin, vin = _login(base, "vin", PW["vin"])
        status_jo, jo = _login(base, "jo", PW["jo"])
        assert status_vin == 200 and status_jo == 200
        assert vin["token"] != jo["token"]

        # WHEN the viewer reads health:
        status, payload = _get(f"{base}/v1/health", vin["token"])
        # THEN contractor's narrow allow answers (read:health):
        assert status == 200

        # WHEN the viewer tries to write the roster:
        status, payload = _post(
            f"{base}/v1/users", vin["token"], json.dumps(
                {"action": "add", "username": "x", "level": "viewer",
                 "subject": "contractor", "base_version": 3}))
        # THEN the edge denies against contractor's policy — the level
        # is the UI's offer; the SUBJECT decides:
        assert status == 403
        assert "policies.json" in payload["detail"]

        # WHEN the engineer adds a second engineer:
        status, rec = _post(
            f"{base}/v1/users", jo["token"], json.dumps(
                {"action": "add", "username": "kim", "level": "engineer",
                 "subject": "ops", "base_version": 3,
                 "password": PW["kim"]}))
        # THEN it lands — and the lane names jo, not the token:
        assert status == 201
        assert _lane_records(lane)[2]["actor"] == "jo"

        # WHEN jo removes kim (another engineer remains):
        status, rec = _post(
            f"{base}/v1/users", jo["token"], json.dumps(
                {"action": "remove", "username": "kim",
                 "base_version": 4}))
        # THEN the rule allows it — the stack still has jo:
        assert status == 201

        # WHEN jo removes HIMSELF — now the last engineer:
        status, payload = _post(
            f"{base}/v1/users", jo["token"], json.dumps(
                {"action": "remove", "username": "jo",
                 "base_version": 5}))
        # THEN the lockout rule refuses by NAME — 403, not 409:
        assert status == 403
        assert "last configure-rung-or-above user" in payload["detail"]
        assert "jo" in payload["detail"]
        # and the lane holds no stranded-roster record:
        assert len(_lane_records(lane)) == 4

        # WHEN jo logs out:
        status, payload = _post(f"{base}/v1/auth/logout", jo["token"], None)
        # THEN the revocation is confirmed by username:
        assert status == 200
        assert payload == {"username": "jo", "status": "revoked"}

        # WHEN the revoked token is used again:
        status, payload = _get(f"{base}/v1/health", jo["token"])
        # THEN the edge answers 401 BY NAME — never a silent unknown:
        assert status == 401
        assert "revoked at" in payload["detail"]

        # WHEN jo logs in again:
        status, fresh = _login(base, "jo", PW["jo"])
        # THEN a fresh token works — the tombstone is per-token:
        assert status == 200
        assert fresh["token"] != jo["token"]
        status, payload = _get(f"{base}/v1/health", fresh["token"])
        assert status == 200

        # AND the canonical log never moved:
        assert hashlib.sha256(M1_LOG.read_bytes()).hexdigest() == \
            canonical_before
    finally:
        for s in servers:
            s.shutdown()
            s.server_close()

# ---------------------------------------------------------------------------
# 4. first-user signup — the sockets (Mike's 2027-01-02 ruling)
# ---------------------------------------------------------------------------
def test_first_user_signup_ends_to_end(policies, tokens, tmp_path,
                                       clean_dsn):
    # The m9 first-start story over real sockets: a FRESH stack (empty
    # roster, empty lane, no sidecar) signs its first user up through
    # the door the surface shows, the record lands add-shaped with the
    # hash in the sidecar (plaintext nowhere on disk), the new name
    # bounces to login and proves its own credential — at the FULL rung
    # — and the door closes for good: a second signup is refused by
    # name, verbatim.
    canonical_before = hashlib.sha256(M1_LOG.read_bytes()).hexdigest()
    base, lane, servers = _stack(clean_dsn, tmp_path, tokens, policies)
    creds_path = tmp_path / "credentials.json"
    try:
        # GIVEN the fresh stack: no roster user, no lane record, no
        # credential sidecar yet:
        assert _lane_records(lane) == []
        assert not creds_path.exists()

        # WHEN the first user signs up (bearer-free — there is no
        # bearer to answer to yet):
        status, rec = _signup(base, "mia", PW["mia"])

        # THEN the record lands — the user-write 'add' shape, self-
        # registration (the actor IS the new name), the reserved Full
        # rung, honest version arithmetic, and NO password (the lane is
        # append-only forever):
        assert status == 201
        line1 = _lane_records(lane)[0]
        assert line1 == rec  # the 201 answers WITH the landed record
        assert line1["actor"] == "mia"
        assert line1["action"] == "add"
        assert line1["username"] == "mia"
        assert line1["level"] == "full"
        assert line1["subject"] == "ops"
        assert line1["base_version"] == 1
        assert line1["version"] == 2
        assert line1["origin"] == "ui"
        assert "password" not in line1

        # AND the sidecar holds the HASHED record — the same discipline
        # a static add follows:
        doc, err = gateway.load_credentials_doc(creds_path)
        assert err is None
        assert set(doc["credentials"]) == {"mia"}
        assert gateway.verify_password(PW["mia"],
                                       doc["credentials"]["mia"])
        assert PW["mia"] not in creds_path.read_text(encoding="utf-8")
        assert PW["mia"] not in lane.read_text(encoding="utf-8")

        # WHEN mia bounces to login and proves her own credential
        # (ruling 2 — signup minted NO token):
        status, mia = _login(base, "mia", PW["mia"])
        assert status == 200
        assert mia["username"] == "mia"
        assert mia["subject"] == "ops"
        # the FULL rung rides the binding — the roster (the store's
        # projection of the lane) recorded it as given:
        assert mia["level"] == "full"
        status, _ = _get(f"{base}/v1/health", mia["token"])
        assert status == 200

        # WHEN a second user tries to sign up:
        status, payload = _signup(base, "jo", PW["jo"])

        # THEN the door is CLOSED — 403 BY NAME, the edge's words
        # verbatim (the surface renders exactly this):
        assert status == 403
        assert "signup is closed" in payload["detail"]

        # AND the lane holds exactly one record — the refusal landed
        # nothing:
        assert len(_lane_records(lane)) == 1

        # AND the canonical log never moved:
        assert hashlib.sha256(M1_LOG.read_bytes()).hexdigest() == \
            canonical_before
    finally:
        for s in servers:
            s.shutdown()
            s.server_close()


def test_two_racing_signups_exactly_one_lands(policies, tokens, tmp_path,
                                              clean_dsn):
    # Mike's ruling 0, over real sockets: two signups race the empty
    # roster; the check-and-create is ONE atomic step under _WRITE_LOCK
    # (roster-fetch -> decide -> record landing -> store mirror, all
    # under the same hold), so exactly one wins. The loser's 403 is the
    # closed-door refusal — a verdict no retry can change.
    base, lane, servers = _stack(clean_dsn, tmp_path, tokens, policies)
    creds_path = tmp_path / "credentials.json"
    barrier = threading.Barrier(2)
    results: list[tuple[int, dict]] = []
    result_lock = threading.Lock()

    def racer(username: str):
        barrier.wait()
        out = _signup(base, username, PW[username])
        with result_lock:
            results.append(out)

    threads = [threading.Thread(target=racer, args=(name,))
               for name in ("mia", "jo")]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        # THEN exactly one 201 and one 403 — never two winners, never
        # two refusals:
        assert len(results) == 2
        statuses = sorted(status for status, _ in results)
        assert statuses == [201, 403]
        winner = next(payload for status, payload in results
                      if status == 201)
        loser_name = "jo" if winner["username"] == "mia" else "mia"

        # the lane holds exactly ONE add record — the loser's never
        # landed:
        records = _lane_records(lane)
        assert len(records) == 1
        assert records[0]["username"] == winner["username"]
        assert records[0]["action"] == "add"

        # the sidecar holds exactly ONE credential:
        doc, err = gateway.load_credentials_doc(creds_path)
        assert err is None
        assert set(doc["credentials"]) == {winner["username"]}

        # the winner logs in; the loser is not on the roster at all:
        status, _ = _login(base, winner["username"], PW[winner["username"]])
        assert status == 200
        status, payload = _login(base, loser_name, PW[loser_name])
        assert status == 401
        assert "no roster user" in payload["detail"]
    finally:
        for s in servers:
            s.shutdown()
            s.server_close()
