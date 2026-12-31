"""T2's config gate: named refusals, and the .env that never enters git.

The ingestion lane is OPTIONAL by design. No MQTT_BROKER anywhere is
the honest "not configured" state (``None``) — never a crash, never a
silent fallback; the Live badge renders that state, and /v1/live
answers 503 by name. What the config DOES refuse, by name: a copied
template (a placeholder is not a configuration), a port that is not a
number in 1..65535, a half credential, an unparseable .env line, and
a .env named explicitly that is not there.

The priority is 12-factor's: the process environment WINS over the
file — the operator's export beats a stale file.

The pin at the bottom is the repo's own contract, proven with git's
own answer rather than by reading text: the root .gitignore refuses
``.env`` (live values never enter the repo), while ``.env.example``
(placeholders only) is committed.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from milestone_8_app.config import (
    TEMPLATE_BROKER_PLACEHOLDER,
    ConfigError,
    MqttConfig,
    load_mqtt_config,
    parse_env_file,
)

APP_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_DIR.parent
ENV_EXAMPLE = APP_DIR / ".env.example"


def _env_file(tmp_path, text: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(text, encoding="utf-8")
    return path


def test_no_broker_anywhere_is_the_honest_not_configured(tmp_path):
    # GIVEN an empty env and an empty .env file:
    empty = _env_file(tmp_path, "")

    # WHEN the config is read:
    cfg = load_mqtt_config(env={}, env_file=empty)

    # THEN the lane is NOT CONFIGURED — None, never a crash, never a guess:
    assert cfg is None


def test_process_environment_wins_over_a_stale_file(tmp_path):
    # GIVEN a file pointing somewhere old and an export pointing somewhere new:
    stale = _env_file(tmp_path, "MQTT_BROKER=10.9.9.9\n")

    # WHEN both are read together:
    cfg = load_mqtt_config(env={"MQTT_BROKER": "127.0.0.1"}, env_file=stale)

    # THEN the export wins (the operator's beats the file's):
    assert cfg.broker == "127.0.0.1"


def test_copied_template_is_refused_by_name(tmp_path):
    # GIVEN a .env still carrying the template's placeholder broker:
    copied = _env_file(
        tmp_path, f'MQTT_BROKER="{TEMPLATE_BROKER_PLACEHOLDER}"\n')

    # THEN the config refuses — a copied template is not a configuration:
    with pytest.raises(ConfigError) as excinfo:
        load_mqtt_config(env={}, env_file=copied)
    assert "placeholder" in str(excinfo.value)


def test_port_that_is_not_a_number_is_refused(tmp_path):
    env_file = _env_file(
        tmp_path, "MQTT_BROKER=127.0.0.1\nMQTT_PORT=eighteen\n")
    with pytest.raises(ConfigError) as excinfo:
        load_mqtt_config(env={}, env_file=env_file)
    assert "not an integer" in str(excinfo.value)


def test_port_out_of_range_is_refused(tmp_path):
    for bad in ("0", "70000"):
        env_file = _env_file(
            tmp_path, f"MQTT_BROKER=127.0.0.1\nMQTT_PORT={bad}\n")
        with pytest.raises(ConfigError) as excinfo:
            load_mqtt_config(env={}, env_file=env_file)
        assert "out of range" in str(excinfo.value)


def test_half_credential_is_refused_in_both_directions(tmp_path):
    # A credential rides in pairs — one half is a typo the operator
    # believes is configured.
    user_only = _env_file(
        tmp_path, "MQTT_BROKER=127.0.0.1\nMQTT_USER=cam\n")
    with pytest.raises(ConfigError) as excinfo:
        load_mqtt_config(env={}, env_file=user_only)
    assert "carries a username but no password" in str(excinfo.value)

    pass_only = _env_file(
        tmp_path, "MQTT_BROKER=127.0.0.1\nMQTT_PASSWORD=s3cret\n")
    with pytest.raises(ConfigError) as excinfo:
        load_mqtt_config(env={}, env_file=pass_only)
    assert "carries a password but no username" in str(excinfo.value)


def test_unparseable_env_line_is_refused_with_its_line_number(tmp_path):
    # GIVEN a typo'd line the operator believes is configured:
    bad = _env_file(tmp_path, "MQTT_BROKER=127.0.0.1\nMQTT PORT=1883\n")

    # THEN the refusal names the line — a silently-skipped line is a
    # config the operator believes is applied and is not:
    with pytest.raises(ConfigError) as excinfo:
        load_mqtt_config(env={}, env_file=bad)
    assert ":2 is not a KEY=VALUE line" in str(excinfo.value)


def test_missing_explicit_env_file_is_a_refusal_not_a_default(tmp_path):
    missing = tmp_path / "does-not-exist.env"
    with pytest.raises(ConfigError) as excinfo:
        load_mqtt_config(env={}, env_file=missing)
    assert "no .env file" in str(excinfo.value)


def test_quotes_comments_and_blank_lines_ride_along(tmp_path):
    env_file = _env_file(tmp_path, (
        "# a comment\n"
        "\n"
        'MQTT_BROKER="127.0.0.1"\n'
        "MQTT_PORT=18883\n"
        "MQTT_CLIENT_ID='gw'\n"
    ))
    cfg = load_mqtt_config(env={}, env_file=env_file)
    assert cfg == MqttConfig(broker="127.0.0.1", port=18883, client_id="gw")


def test_full_happy_path_and_a_description_without_the_password(tmp_path):
    env_file = _env_file(tmp_path, (
        "MQTT_BROKER=192.168.1.50\n"
        "MQTT_PORT=18883\n"
        "MQTT_USER=cam\n"
        "MQTT_PASSWORD=s3cret\n"
    ))
    cfg = load_mqtt_config(env={}, env_file=env_file)
    assert cfg.broker == "192.168.1.50"
    assert cfg.port == 18883
    assert cfg.user == "cam"
    assert cfg.password == "s3cret"
    # The banner's shape: the target WITHOUT the password — a credential
    # never rides a log line, in this module or anywhere downstream.
    described = cfg.describe()
    assert "s3cret" not in described
    assert "192.168.1.50:18883" in described


def test_env_example_ships_placeholders_and_refuses_when_copied():
    # The template itself: placeholders only, committed. Parsing it must
    # succeed, and loading it directly must REFUSE — a copied template
    # is not a configuration. The two stay in sync by construction.
    template = parse_env_file(ENV_EXAMPLE)
    assert template["MQTT_BROKER"] == TEMPLATE_BROKER_PLACEHOLDER
    assert template["SESSION_SECRET"] == "replace-with-openssl-rand-hex-32"
    with pytest.raises(ConfigError):
        load_mqtt_config(env={}, env_file=ENV_EXAMPLE)


def test_env_never_enters_git_and_the_template_is_not_ignored():
    # The repo's contract, with git's own answer (not by reading text):
    # `.env` (live values) is refused at every level; `.env.example`
    # (placeholders) is not ignored; and `.env` is never tracked.
    ignored = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "check-ignore", "-q",
         "milestone-8-app/.env"])
    assert ignored.returncode == 0, "root .gitignore must refuse .env"

    example_ignored = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "check-ignore", "-q",
         "milestone-8-app/.env.example"])
    assert example_ignored.returncode == 1, \
        ".env.example must NOT be ignored — it is the committed template"

    tracked = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files", "milestone-8-app/.env"],
        capture_output=True, text=True)
    assert tracked.stdout.strip() == "", ".env must never be tracked"