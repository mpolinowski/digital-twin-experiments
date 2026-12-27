"""milestone-6-app — Boring & Recoverable (Stage 5).

The production leg: hardened orchestration with auth terminating at the
gateway, observability (logs/metrics/traces + health-doc alerting), a
chaos suite whose every scenario names its expected twin behavior,
backup/recovery/retention drills, and schema versioning. It hardens
m3/m4's artifacts — ported, not redesigned.

Stance: read-only digital shadow. Hardening is about reliability, not
capability — the twin still never writes back.

This milestone has no single entry point; every phase is a console
script (MISSION entity map). ``milestone-6-app`` points at them.
"""
from __future__ import annotations

import sys

PHASE_TOOLS = {
    "R1 orchestration + gateway": "m6-api serve ... / deploy/compose.yaml "
                                  "(gateway = /opt/gateway/gateway.py)",
    "R1 second consumer":         "m6-consumer report --base-url ... --token ...",
    "R2 observability":           "m6-observability alert --run-dir run",
    "R3 chaos suite":             "m6-chaos --run-dir run/chaos --seed 7",
    "R4 recovery drills":         "m6-recovery drill --run-dir ... --backup-dir ...",
    "R5 schema versioning":       "m6-versioning replay <log> | vocabulary",
    "health doc (m3 L3 port)":    "m6-health --run-dir run",
    "the twin's ear (m3 L2 port)": "m6-adapter --broker ... (R3 chaos target)",
    "derived state (ported)":     "m6-hierarchy / m6-state / m6-kpi / m6-alarms",
}


def main(argv: list[str] | None = None) -> int:
    print("milestone-6-app — Boring & Recoverable. Phase tools:", file=sys.stderr)
    width = max(len(k) for k in PHASE_TOOLS)
    for phase, tool in PHASE_TOOLS.items():
        print(f"  {phase:<{width}}  {tool}", file=sys.stderr)
    print("\nGates, evidence, and deviations live in MISSION.md.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())