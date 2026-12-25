"""milestone-1-app — Food Processing Plant digital shadow (M1 process core)."""
from __future__ import annotations

import json

from .process import run_happy_cycle
from .store import Store


def main() -> None:
    """Run the happy-path cycle and print the reconciliation summary."""
    store = Store("run/plant.db", "run/events.jsonl")
    summary = run_happy_cycle(store)
    store.close()
    print(json.dumps(summary, indent=2, sort_keys=True))


__all__ = ["main", "run_happy_cycle", "Store"]
