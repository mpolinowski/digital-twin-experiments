"""The m9 observability seam (T6): m6's JSON log shape, on the m9
loggers.

m6's ``setup_logging`` configures the logger named ``m6`` — right for
m6's own stack, wrong here: m9's seams (``m9.bridge``, ``m9.store``)
need the SAME formatter (one JSON line per record, stderr) on THEIR
own hierarchy. This module is the m9 library the entry points import
(stack.py, twin.py): one handler on the ``m9`` logger, children
inherit through the logging hierarchy, ``propagate=False`` so records
never double-emit.

OTel stays in m6's module — ``setup_telemetry`` there is the ONE place
the exporter is chosen (console by default; the OTLP exporter is the
named swap). Nothing here re-implements it. What m6 does not own is
the FLUSH CADENCE for a long-running host: console metrics print AT
flush, and a server must flush on its own timer rather than wait for
the periodic reader's deliberately-long default interval.
"""
from __future__ import annotations

import logging
import threading
import time

from milestone_6_app.observability import JsonFormatter

# The m9 logger hierarchy: every m9 seam (m9.bridge, m9.store, ...)
# sits under this root and inherits its one JSON handler.
ROOT = "m9"


def setup_logging(stream=None) -> logging.Logger:
    """The m9 logger: JSON lines on stderr (m6's shape, m6's formatter).
    Idempotent — re-running never doubles the handlers."""
    logger = logging.getLogger(ROOT)
    if not logger.handlers:
        handler = logging.StreamHandler(stream)
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def start_metric_flush(meter_provider, interval_s: float) -> threading.Thread:
    """The flush cadence for a long-running host: force_flush() on a
    timer, so the console exporter prints metrics on a cadence instead
    of at the periodic reader's long default (m6's design: metrics
    print AT flush). A daemon thread — a killed container never
    lingers on it; the entry point flushes once more on shutdown for
    the final dump."""
    def _loop():
        while True:
            time.sleep(interval_s)
            meter_provider.force_flush()

    thread = threading.Thread(target=_loop, name="m9-metric-flush",
                              daemon=True)
    thread.start()
    return thread