"""Source connectors for the ERP adapter — the seam that keeps the
adapter source-agnostic.

The adapter's contract (MISSION.md): ``fake_erp.py`` is a stand-in for
a real ERP poller (DB view / API / file drop); swapping the source must
not touch the adapter. Every connector hands the adapter raw lines in
source order plus a new opaque cursor position; all source-specific
detail (file bytes vs SQL rows) dies here.

Two implementations prove the seam:

* ``FileDropConnector`` — the original P1 behavior: byte-offset
  cursor, shrink detection.
* ``SqliteDbConnector`` — a DB-view stand-in: ``rowid`` cursor over an
  ``erp_raw`` table holding the same raw lines (populated by
  ``erp-fake --target sqlite``).

Both raise ``SourceReplaced`` when the source shrank or was replaced
since the stored cursor — the adapter turns that into the ``--fresh``
refusal, never a silent rescan that would duplicate state.
"""

from __future__ import annotations

import pathlib
import sqlite3
from dataclasses import dataclass


class SourceReplaced(RuntimeError):
    """The source shrank/was replaced since the stored cursor."""


@dataclass(frozen=True)
class FetchResult:
    """New raw lines (source order) + the cursor position after them."""

    lines: list[str]
    cursor: int


class FileDropConnector:
    """The original P1 source: a pipe-delimited file, byte-offset cursor.

    ``cursor`` is the byte size already consumed; ``fetch(None)`` reads
    the whole file (first run). A file smaller than the cursor was
    replaced under us → ``SourceReplaced``.
    """

    kind = "file_drop"

    def __init__(self, path: pathlib.Path) -> None:
        self.path = pathlib.Path(path)

    def fetch(self, cursor: int | None) -> FetchResult:
        if not self.path.exists():
            raise SystemExit(
                f"no export found at {self.path} — run: uv run erp-fake")
        size = self.path.stat().st_size
        if cursor is None:
            cursor = 0
        elif size < cursor:
            raise SourceReplaced(
                f"{self.path} shrank since the last run "
                f"(cursor={cursor}, file={size})")
        data = self.path.read_bytes()[cursor:].decode("utf-8")
        lines = [ln for ln in data.splitlines() if ln.strip()]
        return FetchResult(lines=lines, cursor=size)


class SqliteDbConnector:
    """DB-view stand-in: raw lines in an ``erp_raw`` table, rowid cursor.

    The simulated ERP appends rows (``erp-fake --target sqlite``);
    ``rowid > cursor`` yields the new tail in source order. A replaced
    table (max rowid below the cursor) is ``SourceReplaced`` — the same
    guard the file drop gets, so both sources fail loudly instead of
    duplicating state.
    """

    kind = "sqlite"

    def __init__(self, path: pathlib.Path, table: str = "erp_raw") -> None:
        self.path = pathlib.Path(path)
        self.table = table

    def fetch(self, cursor: int | None) -> FetchResult:
        if not self.path.exists():
            raise SystemExit(
                f"no DB found at {self.path} — run: "
                f"uv run erp-fake --target sqlite")
        conn = sqlite3.connect(self.path)
        try:
            try:
                (max_rowid,) = conn.execute(
                    f"SELECT COALESCE(MAX(rowid), 0) FROM {self.table}"
                ).fetchone()
            except sqlite3.OperationalError:
                raise SystemExit(
                    f"{self.path} has no table {self.table} — run: "
                    f"uv run erp-fake --target sqlite") from None
            if cursor is not None and max_rowid < cursor:
                raise SourceReplaced(
                    f"{self.path} table {self.table} was replaced since "
                    f"the last run (max rowid={max_rowid}, "
                    f"cursor={cursor})")
            if cursor is None:
                cursor = 0
            rows = conn.execute(
                f"SELECT rowid, raw FROM {self.table} "
                f"WHERE rowid > ? ORDER BY rowid", (cursor,)
            ).fetchall()
        finally:
            conn.close()
        lines = [raw for _, raw in rows]
        new_cursor = rows[-1][0] if rows else cursor
        return FetchResult(lines=lines, cursor=new_cursor)