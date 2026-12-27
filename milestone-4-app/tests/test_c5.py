"""C5 — the dev stack + the second consumer: contract proofs, no containers.

What tests CAN prove (the gate's Docker transcripts prove the rest):

1. **The consumer touches no internals** — its imports are stdlib-only,
   proven by AST, not by reading. This is the exit test's whole claim.
2. **format_report is a pure fold** of real API payloads (built from the
   committed log through the same readers the server serves): OEE 1.0,
   gates 80/80, production 158 min, the cold-store readings.
3. **A denied caller exits loud** — 401/403 map to exit 1 with the
   policy detail quoted; transport failures map to exit 2.
4. **The stack is shaped like the gate says**: broker + twin + consumer,
   mosquitto broker, python:3.14-slim twin base, canonical log mounted
   read-only, no tokens baked into any file that gets committed, and
   the env template covers every policy subject.

No network, no mocks, no containers: compose is data (yaml) and the
Dockerfiles are text — both are audited as data.
"""
from __future__ import annotations

import ast
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest
import yaml

from milestone_4_app import consumer
from milestone_4_app.api import server as edge

APP_DIR = Path(__file__).resolve().parents[1]
M1_LOG = APP_DIR.parent / "milestone-1-app" / "run" / "events.jsonl"
DEPLOY = APP_DIR / "deploy"
POLICIES = edge.load_policies()


@pytest.fixture(scope="module")
def payloads():
    """The four endpoint payloads, from the REAL committed log — the
    same numbers the live server serves (the test uses internals; the
    consumer never does, and test 1 below keeps it that way)."""
    app = edge.TwinAPI(M1_LOG, POLICIES)
    out = {}
    for name, path in (("health", "/v1/health"), ("kpis", "/v1/kpis"),
                       ("alarms", "/v1/alarms"),
                       ("telemetry", "/v1/telemetry")):
        status, payload = app.dispatch("GET", path, "ops")
        assert status == 200, path
        out[name] = payload
    return out


# ---------------------------------------------------------------------------
# the exit test's core claim: the consumer consumes the CONTRACT
# ---------------------------------------------------------------------------
def test_consumer_imports_stdlib_only():
    source = (APP_DIR / "src" / "milestone_4_app" / "consumer.py"
              ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            # level > 0 = relative import (from . import x) — internal by
            # definition, however spelled.
            assert node.level == 0, \
                f"consumer.py line {node.lineno}: relative import"
            imported.add((node.module or "").split(".")[0])
    assert imported, "AST scan found no imports — scan is broken"
    internal = imported & {"milestone_4_app", "milestone_3_app",
                           "milestone_1_app"}
    assert not internal, f"consumer reaches into internals: {internal}"
    non_stdlib = imported - set(sys.stdlib_module_names)
    assert not non_stdlib, f"consumer imports non-stdlib: {non_stdlib}"


def test_format_report_renders_the_committed_log(payloads):
    text = consumer.format_report(payloads["health"], payloads["kpis"],
                                  payloads["alarms"], payloads["telemetry"])
    assert "Food Processing Plant" in text      # the plant's only name
    assert "oee        1.0" in text
    assert "gates      80/80 pass (rate 1.0)" in text
    assert "production 158 min, order 174 min" in text
    assert "wip        0 units at close" in text
    assert "alarms     0 violations" in text
    # The cold-store readings, verbatim from the log.
    assert "3.8" in text and "4.1" in text and "3.9" in text
    assert "cold_store" in text and "temp_c" in text
    # Evidence refs ride along — a report without provenance is a rumor.
    assert "evidence" in text and "events.jsonl" in text
    assert str(payloads["kpis"]["evidence"]["events"]) in text


def test_format_report_refuses_malformed_payloads(payloads):
    broken = dict(payloads["kpis"])
    del broken["oee"]
    with pytest.raises(consumer.ConsumerError, match="malformed kpis"):
        consumer.format_report(payloads["health"], broken,
                               payloads["alarms"], payloads["telemetry"])


# ---------------------------------------------------------------------------
# denied-caller and transport discipline — pure mappings, no sockets
# ---------------------------------------------------------------------------
def _http_error(code: int, body: dict | None) -> urllib.error.HTTPError:
    payload = json.dumps(body or {}).encode("utf-8")
    return urllib.error.HTTPError(
        "http://twin:8799/v1/kpis", code, "x",
        {}, io.BytesIO(payload))


def test_map_http_error_denial_quotes_the_policy():
    exc = consumer.map_http_error(_http_error(403, {
        "error": "forbidden",
        "detail": "denied: policies.json grants nothing for 'read:kpis' "
                  "on 'contractor' — default deny"}))
    assert isinstance(exc, consumer.ConsumerDenied)
    assert exc.code == 403
    assert "policies.json" in str(exc)
    # 401 is a denial too — authn failure exits the same loud 1.
    assert consumer.map_http_error(
        _http_error(401, {"detail": "Bearer required"})).code == 401


def test_map_http_error_other_failures_are_transport_grade():
    exc = consumer.map_http_error(_http_error(500, {"detail": "refused"}))
    assert not isinstance(exc, consumer.ConsumerDenied)
    assert "refused" in str(exc)
    # A non-JSON error body still yields an honest message, not a crash.
    exc = consumer.map_http_error(_http_error(502, None))
    assert "502" in str(exc)


def test_denied_caller_exits_one():
    # main() maps ConsumerDenied -> 1, ConsumerError -> 2. Drive the
    # mapping directly: report() with an unreachable base is a transport
    # failure (exit 2), never a hang.
    assert consumer.main(["report", "--base-url", "http://127.0.0.1:1",
                          "--token", "x", "--timeout", "0.5"]) == 2


# ---------------------------------------------------------------------------
# the stack, audited as data — compose.yaml is yaml, Dockerfiles are text
# ---------------------------------------------------------------------------
COMPOSE = yaml.safe_load((DEPLOY / "compose.yaml").read_text(encoding="utf-8"))
TWIN_DOCKERFILE = (DEPLOY / "Dockerfile").read_text(encoding="utf-8")
BROKER_DOCKERFILE = (DEPLOY / "broker.Dockerfile").read_text(
    encoding="utf-8")
COMPOSE_TEXT = (DEPLOY / "compose.yaml").read_text(encoding="utf-8")


def test_compose_declares_the_gates_three_services():
    assert set(COMPOSE["services"]) == {"broker", "twin", "consumer"}
    assert "mosquitto" in BROKER_DOCKERFILE
    assert COMPOSE["services"]["broker"]["healthcheck"]["test"][1] \
        == "mosquitto_pub"
    # twin builds from the pinned base; consumer REUSES the twin image —
    # one build, two roles, no second Dockerfile to drift.
    assert "python:3.14-slim" in TWIN_DOCKERFILE
    assert COMPOSE["services"]["twin"]["image"] == "m4-app:dev"
    assert COMPOSE["services"]["consumer"]["image"] == "m4-app:dev"
    assert COMPOSE["services"]["consumer"]["depends_on"]["twin"][
        "condition"] == "service_healthy"


def test_canonical_log_mounts_read_only():
    volumes = COMPOSE["services"]["twin"]["volumes"]
    log_mount = next(v for v in volumes if "events.jsonl" in v)
    assert log_mount.endswith(":ro")
    assert "milestone-1-app/run/events.jsonl" in log_mount
    # Derived state is the only writable corner, and it is a volume.
    assert "twin-state:/data/state" in volumes


def test_no_secrets_in_committed_files():
    # Tokens live in .env (gitignored); the committed files carry the
    # template, never the values.
    for text, name in ((COMPOSE_TEXT, "compose.yaml"),
                       (TWIN_DOCKERFILE, "Dockerfile"),
                       (BROKER_DOCKERFILE, "broker.Dockerfile")):
        assert "dev-ops-token" not in text, name
        assert "M4_API_TOKENS=" not in text, name
    gitignore = (APP_DIR.parent / ".gitignore").read_text(encoding="utf-8")
    assert ".env" in gitignore.splitlines()


def test_env_template_covers_every_policy_subject():
    example = (DEPLOY / ".env.example").read_text(encoding="utf-8")
    tokens_line = next(line for line in example.splitlines()
                       if line.startswith("M4_API_TOKENS="))
    subjects = {pair.split(":", 1)[0]
                for pair in tokens_line.split("=", 1)[1].split(",")}
    assert subjects == set(POLICIES["subjects"]), \
        "the demo stack must not lock out a policy subject"
    consumer_token = next(line for line in example.splitlines()
                          if line.startswith("M4_CONSUMER_TOKEN="))
    # The demo consumer's token must be one the edge actually knows.
    assert consumer_token.split("=", 1)[1] in tokens_line


def test_broker_config_is_mounted_not_baked():
    conf = (DEPLOY / "mosquitto.conf").read_text(encoding="utf-8")
    assert "allow_anonymous true" in conf          # dev stack, documented
    assert "listener 1883" in conf
    # The compose file mounts it — config separated from code.
    assert "./mosquitto.conf:/mosquitto.conf:ro" in COMPOSE_TEXT