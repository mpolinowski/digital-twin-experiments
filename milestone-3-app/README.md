# milestone-3-app — The Honest Listener

MQTT ingestion with Sparkplug-style discipline, and the camera as a sensor —
the leg that turns the plant's event log into a **perception-native digital
shadow**: append-only canonical log, declarative topic→event mapping,
fail-closed source lifecycle (birth/death/gap, never silent backfill),
deterministic camera emulator with plantable perception failures, and a
read-only Rerun viewer.

Everything here honours the milestone-1 discipline: the canonical log is
append-only and never mutated, the SQL projection is a rebuildable derived
read side, tests use no mocks and no network, and every finding cites the
events it derives from. The ported plant core (process/store/zones/motion)
is byte-identical to milestone-1-app; the formal asset model
(`registry.py`, v3.0.0) is the schema everything else keys off.

**Gates, evidence, and deviations live in [MISSION.md](MISSION.md)** —
that file is the build spec and the verification log; this README points at
its goals, it does not restate them.

    uv sync --group dev
    uv run pytest tests/            # no network, no mocks
    uv run milestone-3-app          # canonical shift
    uv run m3-registry --dump       # the declared asset model