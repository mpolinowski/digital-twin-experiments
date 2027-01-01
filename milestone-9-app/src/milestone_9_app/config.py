"""The MQTT lane's config (m8 T2): the environment, the .env file, and
named refusals.

The template is ``.env.example`` (placeholders only, committed); live
values ride the gitignored ``.env`` — the root .gitignore refuses it,
and a test pins that at every gate that touches config. The process
environment WINS over the file (the operator's export beats a stale
file — the same priority every 12-factor tool uses), and the file is
looked for at the milestone root, next to pyproject.toml: the place
the template lives, so ``cp .env.example .env`` just works.

The lane is OPTIONAL by design. No ``MQTT_BROKER`` means the lane is
NOT CONFIGURED — an honest, named state the Live badge renders, never
a silent fallback and never a crash. A broker that IS configured but
unreachable is the bridge's named transport-down state, retried with
backoff — config refuses nothing about reachability (that is the
wire's word, not this module's).

What this module DOES refuse, by name:
  - ``MQTT_BROKER`` still carrying the template placeholder (a copied
    template is not a configuration).
  - a port that is not an integer in 1..65535.
  - a username without a password, or a password without a username.
  - an unparseable line in the .env file (a typo'd line the operator
    believes is configured is worse than a refusal).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# The milestone root: this file lives at src/milestone_8_app/config.py,
# so parents[2] is the milestone directory — where .env.example lives
# and where `cp .env.example .env` puts the live file.
_MILESTONE_ROOT = Path(__file__).resolve().parents[2]

ENV_FILE_NAME = ".env"

# The template's broker line, verbatim (.env.example). A .env copied
# from the template still carries it — connecting to "broker hostname
# or IP" is not a plan, it is a typo with backoff. Refused by name.
TEMPLATE_BROKER_PLACEHOLDER = "broker hostname or IP"

DEFAULT_PORT = 1883
DEFAULT_CLIENT_ID = "gateway-bridge"


class ConfigError(ValueError):
    """The config refused: a placeholder, a bad port, a half credential,
    an unparseable .env line. Named, never guessed at."""


@dataclass(frozen=True)
class MqttConfig:
    """One broker to point the bridge at. Frozen: the config is read
    once at startup, and a bridge that mutates its target mid-flight is
    a bridge that loses track of where it is."""
    broker: str
    port: int = DEFAULT_PORT
    client_id: str = DEFAULT_CLIENT_ID
    user: str | None = None
    password: str | None = None

    def describe(self) -> str:
        """The target, WITHOUT the password — for banners and logs. A
        credential never rides a log line, in this module or anywhere
        downstream of it."""
        cred = f" as {self.user!r}" if self.user else ""
        return f"{self.broker}:{self.port}{cred}"


def parse_env_file(path: str | Path) -> dict[str, str]:
    """One ``KEY=VALUE`` per line; ``#`` comments and blank lines ride.

    Values may carry one layer of matching quotes (the template's
    style). An unparseable line is a ConfigError naming the line — a
    silently-skipped line is a config the operator believes is applied
    and is not, which is worse than a refusal."""
    out: dict[str, str] = {}
    text = Path(path).read_text(encoding="utf-8")
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not key or any(c.isspace() for c in key):
            raise ConfigError(
                f"{path}:{lineno} is not a KEY=VALUE line — the .env file "
                "carries one assignment per line, no spacing around '='")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key] = value
    return out


def load_mqtt_config(env: dict[str, str] | None = None,
                     env_file: str | Path | None = None) -> MqttConfig | None:
    """The broker config, or None when the lane is not configured.

    ``env`` defaults to the process environment; ``env_file`` defaults
    to the milestone root's ``.env`` (absent is fine — the lane is
    optional). File values fill in ONLY what the environment does not
    carry: the export wins.

    None is the honest "not configured": no MQTT_BROKER anywhere. A
    configured-but-unreachable broker is NOT this module's answer — it
    is the bridge's named transport-down state, and this function never
    probes the wire.
    """
    merged: dict[str, str] = {}
    if env_file is not None:
        path = Path(env_file)
        if not path.exists():
            raise ConfigError(
                f"no .env file at {path} — the file was named explicitly, "
                "so its absence is a refusal, not a default")
        merged.update(parse_env_file(path))
    else:
        default = _MILESTONE_ROOT / ENV_FILE_NAME
        if default.exists():
            merged.update(parse_env_file(default))
    if env is None:
        env = os.environ  # the process environment — the docstring's word
    merged.update({k: v for k, v in env.items() if v is not None})

    broker = (merged.get("MQTT_BROKER") or "").strip()
    if not broker:
        return None  # the lane is not configured — named, honest
    if broker == TEMPLATE_BROKER_PLACEHOLDER:
        raise ConfigError(
            "MQTT_BROKER still carries the .env.example placeholder "
            f"({TEMPLATE_BROKER_PLACEHOLDER!r}) — a copied template is "
            "not a configuration; point it at a real broker (the m6 dev "
            "broker is 127.0.0.1, the INSTAR camera broker is the test "
            "target)")

    port_raw = (merged.get("MQTT_PORT") or "").strip() or str(DEFAULT_PORT)
    try:
        port = int(port_raw)
    except ValueError:
        raise ConfigError(
            f"MQTT_PORT {port_raw!r} is not an integer — the port is a "
            "number, never a guess") from None
    if not 1 <= port <= 65535:
        raise ConfigError(
            f"MQTT_PORT {port} is out of range — ports live in 1..65535")

    client_id = (merged.get("MQTT_CLIENT_ID") or "").strip() or DEFAULT_CLIENT_ID

    user = (merged.get("MQTT_USER") or "").strip()
    password = (merged.get("MQTT_PASSWORD") or "").strip()
    if bool(user) != bool(password):
        have = "a username" if user else "a password"
        missing = "password" if user else "username"
        raise ConfigError(
            f"the broker credential carries {have} but no {missing} — "
            "credentials ride in pairs (the dev broker is anonymous by "
            "decision and carries neither)")

    return MqttConfig(broker=broker, port=port, client_id=client_id,
                      user=user or None, password=password or None)
