"""Transport-lane findings (m9 T6): m4's record contract, m6's
dedup discipline, on the m9 substrate.

The bridge OWNS this seam: when the broker goes down, the finding is
the bridge's — it observed the outage, it declared the devices
unobservable, it cites its own lifecycle record. The twin reads the
sidecar (``--findings``), the gateway proxies ``/v1/findings``; nobody
here renders — the record IS the output.

The contract, pinned:

- **m4's record shape**: ``finding_id``, ``source``, ``sentence``,
  ``reported_at``, ``status`` required; ``evidence`` optional (the
  reader lists raw rows — it never interprets them).
- **m6's discipline**: ADVISORY only (a human approves), append-only
  (a record is never rewritten), deduped on ``evidence.dedup_key`` —
  re-read from the sidecar's own history on every write, so a restart
  cannot re-page an outage the record already holds. The same outage
  never pages twice; the resolution seam is m4's resolved-stamp path
  (the store), not this sidecar — m6's precedent stands.

Why not m6's ``write_findings`` verbatim: it is coupled to the health
doc (``first_action`` names the m6-health CLI, ``check`` says
``health_doc``). The transport lane's finding must cite the transport
lane — provenance lies are worse than duplication. The SHAPE is m6's;
the citations are this lane's.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from milestone_6_app.store import iter_jsonl, next_sidecar_id

# The lane's own namespace: FND-TL-<n> (transport lane). m6's health
# findings are FND-HL-<n> — the prefixes never collide, the reader
# treats both as raw rows.
FINDING_PREFIX = "FND-TL"
SOURCE = "bridge"
KIND = "broker_down"
# m6's severity ladder, borrowed: the broker down is the high rung —
# everything downstream is blind until it is back.
SEVERITY = "high"


def dedup_key() -> str:
    """The outage's identity: one broker, one condition, one source.
    Colon-separated triple, m6's shape — stable across restarts, which
    is the whole point of deduping on it."""
    return f"transport:{KIND}:{SOURCE}"


def _known_keys(sidecar_path: Path) -> set[str]:
    """Every dedup key the sidecar already holds. A torn tail never
    committed is dropped by ``iter_jsonl`` — the key it would have
    carried was never on the record either."""
    keys: set[str] = set()
    for _, rec in iter_jsonl(sidecar_path):
        key = (rec.get("evidence") or {}).get("dedup_key")
        if key:
            keys.add(key)
    return keys


def write_broker_down(sidecar_path: str | Path, *, at: str, detail: str,
                      devices_declared: int = 0,
                      logger: logging.Logger | None = None) -> dict | None:
    """The broker-down finding — ``None`` when the record already holds
    this outage (deduped, named), the record when it is new.

    ``at`` is the bridge's own transport-down stamp (the lifecycle
    fact this finding cites); ``detail`` is the wire's reason code.
    The sentence cites BOTH — a finding without evidence is a rumour.
    """
    path = Path(sidecar_path)
    if dedup_key() in _known_keys(path):
        if logger is not None:
            # No format placeholder here: the key rides the fields,
            # and m6's formatter puts fields at the top level — a
            # literal "%s" in the msg would be the one unstructured
            # thing on the line.
            logger.info("finding deduped — already on the record; "
                        "the same outage never pages twice",
                        extra={"fields": {"dedup_key": dedup_key(),
                                          "sidecar": str(path)}})
        return None
    record = {
        "finding_id": next_sidecar_id(path, FINDING_PREFIX),
        "source": SOURCE,
        "sentence": (
            f"Broker transport down ({detail}) — bridge declared "
            f"{devices_declared} device(s) unobservable at {at} — "
            "evidence: lifecycle transport_down (transport lane)"),
        "evidence": {
            "dedup_key": dedup_key(),
            "check": "transport",
            "state": "broker_down",
            "reason": detail,
            "at": at,
            "devices_declared_unobservable": devices_declared,
            "first_action": {"tool": "docker compose",
                             "query": "ps broker"},
        },
        "reported_at": datetime.now(timezone.utc).isoformat(),
        "status": "advisory",   # ADVISORY only — a human approves.
        "severity": SEVERITY,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")
    if logger is not None:
        logger.warning("finding written — broker transport down",
                       extra={"fields": {"finding_id": record["finding_id"],
                                         "dedup_key": dedup_key(),
                                         "devices_declared": devices_declared}})
    return record
