"""Simulated ERP feed — the source the adapter polls.

Two target shapes prove the adapter's source seam (P2.5):

* ``--target file`` (default): the original pipe-delimited file drop
  (``ts|TYPE|id|key=value...``).
* ``--target sqlite``: the same raw lines in an ``erp_raw`` table —
  the stand-in for a real ERP's DB view / API poll.

Raw records are deliberately a DIFFERENT shape than the canonical event
log: normalizing that shape is the adapter's job. The scenario includes
one unknown type and one garbage line so the alert path gets exercised
end to end.
"""

from __future__ import annotations

import argparse
import pathlib
import sqlite3

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
EXPORT_PATH = REPO_ROOT / "run" / "erp-export.txt"
DB_PATH = REPO_ROOT / "run" / "erp.db"

# One simulated shift: two orders, three totes through
# receiving -> cold_store -> process -> pack -> ship, a temperature
# alarm in cold_store, and two bad lines at the end.
SCENARIO = [
    "2026-12-24T09:00:00Z|ORDER|SO-88123|due=2026-12-25|customer=Acme Foods",
    "2026-12-24T09:00:30Z|ORDER|SO-88124|due=2026-12-26|customer=Baltic Market",
    "2026-12-24T09:05:00Z|INTAKE|TOTE-00417|order=SO-88123|sku=SKU-1123",
    "2026-12-24T09:06:00Z|INTAKE|TOTE-00418|order=SO-88123|sku=SKU-1123",
    "2026-12-24T09:07:00Z|INTAKE|TOTE-00419|order=SO-88124|sku=SKU-2299",
    "2026-12-24T09:20:00Z|STAGE_IN|TOTE-00417|order=SO-88123|zone=cold_store",
    "2026-12-24T09:21:00Z|STAGE_OUT|TOTE-00417|order=SO-88123|zone=cold_store",
    "2026-12-24T09:25:00Z|STAGE_IN|TOTE-00417|order=SO-88123|zone=process|station=station_mixer_01",
    "2026-12-24T09:40:00Z|STAGE_OUT|TOTE-00417|order=SO-88123|zone=process",
    "2026-12-24T09:41:00Z|STAGE_IN|TOTE-00418|order=SO-88123|zone=cold_store",
    "2026-12-24T09:50:00Z|ALARM|zone=cold_store|value=6.2|limit=4.0|note=temperature excursion",
    "2026-12-24T09:55:00Z|STAGE_OUT|TOTE-00418|order=SO-88123|zone=cold_store",
    "2026-12-24T09:58:00Z|STAGE_IN|TOTE-00418|order=SO-88123|zone=process|station=station_filler_02",
    "2026-12-24T10:10:00Z|STAGE_OUT|TOTE-00418|order=SO-88123|zone=process",
    "2026-12-24T10:15:00Z|STAGE_IN|TOTE-00419|order=SO-88124|zone=cold_store",
    "2026-12-24T10:30:00Z|PACKED|TOTE-00417|order=SO-88123",
    "2026-12-24T10:31:00Z|PACKED|TOTE-00418|order=SO-88123",
    "2026-12-24T10:35:00Z|SHIPPED|SO-88123|units=2",
    "2026-12-24T11:00:00Z|STAGE_OUT|TOTE-00419|order=SO-88124|zone=cold_store",
    "2026-12-24T11:05:00Z|STAGE_IN|TOTE-00419|order=SO-88124|zone=process|station=station_mixer_01",
    # Bad lines on purpose: unknown type, then garbage. The adapter must
    # turn both into alert.raised events, never drop them silently.
    "2026-12-24T11:20:00Z|FOO|bar|baz=qux",
    "this line is not an ERP record at all",
]


def write_export(path: pathlib.Path, lines: list[str] = SCENARIO) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(lines)


def write_db(path: pathlib.Path, lines: list[str] = SCENARIO,
             table: str = "erp_raw") -> int:
    """Populate the DB-view stand-in: one raw line per row, source order.

    DROP + CREATE + INSERT with explicit rowids — a full replace, so a
    re-run with the same scenario is a no-op for the rowid cursor, and
    a shorter scenario trips the connector's replacement guard.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.execute(
            f"CREATE TABLE {table} (rowid INTEGER PRIMARY KEY, "
            f"raw TEXT NOT NULL)")
        conn.executemany(
            f"INSERT INTO {table} (rowid, raw) VALUES (?, ?)",
            enumerate(lines, 1))
        conn.commit()
    finally:
        conn.close()
    return len(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=("file", "sqlite"),
                        default="file",
                        help="write a file drop (default) or populate "
                             "the sqlite DB stand-in")
    parser.add_argument("--out", type=pathlib.Path, default=EXPORT_PATH,
                        help="file-drop path (--target file)")
    parser.add_argument("--db", type=pathlib.Path, default=DB_PATH,
                        help="sqlite path (--target sqlite)")
    args = parser.parse_args(argv)

    if args.target == "sqlite":
        count = write_db(args.db)
        print(f"[fake-erp] wrote {count} raw rows to {args.db}")
    else:
        count = write_export(args.out)
        print(f"[fake-erp] wrote {count} raw lines to {args.out}")


if __name__ == "__main__":
    main()