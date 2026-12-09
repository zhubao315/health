"""CLI: fetch COROS health data, store it and build the dashboard payload."""

import argparse
import datetime
import gzip
import json
import os
from pathlib import Path

from . import db, fetch, quality
from .mcp import DEFAULT_ISSUER, get_token

DATA = Path("data")
DASHBOARD = Path("dashboard")


def _merge_series(path, new_rows, columns, key="ts"):
    existing = {}
    if path.exists():
        with gzip.open(path, "rt") as f:
            import csv

            for row in csv.DictReader(f):
                existing[row[key]] = row
    for row in new_rows:
        existing[str(row[key])] = {c: row.get(c) for c in columns}
    rows = sorted(existing.values(), key=lambda r: int(r[key]))
    db.export_series(path, rows, columns)
    return len(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2024-01-01")
    parser.add_argument(
        "--end",
        default=None,
        help="defaults to Beijing 'today' (UTC-agnostic; runners are UTC)",
    )
    parser.add_argument("--incremental", action="store_true")
    parser.add_argument("--skip-series", action="store_true")
    parser.add_argument("--skip-sports", action="store_true")
    parser.add_argument("--skip-daily-health", action="store_true")
    parser.add_argument("--skip-sleep", action="store_true")
    parser.add_argument("--skip-hrv", action="store_true")
    parser.add_argument("--skip-rhr", action="store_true")
    parser.add_argument("--skip-load", action="store_true")
    parser.add_argument(
        "--build-only",
        action="store_true",
        help="skip every fetch and only inspect what is in the local DB",
    )
    parser.add_argument(
        "--write-artifacts",
        action="store_true",
        help="let --build-only rewrite CSV/SQLite meta/dashboard artifacts. Off by "
        "default: a stale local DB must never push an older dashboard over the "
        "one the scheduled sync just published. Real syncs always write.",
    )
    parser.add_argument(
        "--publish-public",
        action="store_true",
        help="derive the whitelisted public bundle (dashboard/public-data.json); "
        "raw SQLite/CSV are never touched",
    )
    args = parser.parse_args()

    # A local --build-only is a read-only inspection unless explicitly asked to
    # publish. Guard against a stale local DB overwriting the fresh artifacts
    # produced by the scheduled sync (2026-12-08: a 12-08 sync was rolled back
    # to 12-02 by a later feature commit built from an old DB).
    write_artifacts = not args.build_only or args.write_artifacts

    end = datetime.date.fromisoformat(args.end) if args.end else quality.beijing_today()
    start = datetime.date.fromisoformat(args.start)
    conn = db.connect(str(DATA / "health.db"))

    if args.incremental:
        start = db.incremental_start(conn, start)

    print(f"[sync] {start} -> {end}", flush=True)
    if args.build_only:
        print("[sync] build-only: skipping all fetches", flush=True)
        token = None
    else:
        token = get_token(
            DEFAULT_ISSUER,
            os.environ.get("COROS_ACCOUNT") or os.environ.get("COROS_EMAIL"),
            os.environ.get("COROS_PASSWORD"),
        )

    hrv_series = []
    fetch_errors = {}
    fetched = set()

    def _fetch(table, fn):
        """Fetch one metric; a transient/limited API failure must never abort
        the run — the dashboard builds from whatever the DB already has and
        data_quality reports the gap. A successful table advances its own
        watermark so a later run can fill only the real gap."""
        try:
            rows = fn()
            db.upsert(conn, table, rows)
            db.mark_table_synced(conn, table, end.isoformat())
            fetched.add(table)
        except Exception as exc:
            fetch_errors[table] = str(exc)[:200]
            print(
                f"[sync] warn: {table} fetch failed; keeping existing rows", flush=True
            )

    if not args.build_only and not args.skip_daily_health:
        _fetch("daily_health", lambda: fetch.fetch_daily_health(token, start, end))

    if not args.build_only and not args.skip_sleep:
        _fetch("sleep", lambda: fetch.fetch_sleep(token, start, end))

    if not args.build_only and not args.skip_hrv:
        try:
            hrv_rows, hrv_series = fetch.fetch_hrv(token, start, end)
            db.upsert(conn, "hrv", hrv_rows)
            db.mark_table_synced(conn, "hrv", end.isoformat())
            fetched.add("hrv")
        except Exception as exc:
            fetch_errors["hrv"] = str(exc)[:200]
            print("[sync] warn: hrv fetch failed; keeping existing rows", flush=True)

    if not args.build_only:
        _fetch("avg_hr", lambda: fetch.fetch_avg_hr(token, start, end))

    if not args.build_only and not args.skip_rhr:
        _fetch("rhr", lambda: fetch.fetch_rhr(token, start, end))

    if not args.build_only:
        _fetch("stress_daily", lambda: fetch.fetch_stress_daily(token, start, end))

    if not args.build_only and not args.skip_load:
        _fetch("load", lambda: fetch.fetch_load(token, start, end))

    stress_series = []
    if not args.build_only and not args.skip_series:
        try:
            stress_series = fetch.fetch_stress_series(token, start, end)
        except Exception as exc:
            fetch_errors["stress_series"] = str(exc)[:200]
            print("[sync] warn: stress series failed; keeping existing csv", flush=True)

    sports = []
    if not args.build_only and not args.skip_sports:
        _fetch("activities", lambda: fetch.fetch_sports(token, start, end))

    try:
        snapshots = {} if args.build_only else fetch.fetch_snapshots(token)
    except Exception as exc:
        fetch_errors["snapshots"] = str(exc)[:200]
        print(f"[sync] warn: snapshots fetch failed; keeping existing rows", flush=True)
        snapshots = {}
    if snapshots:
        snapshots["fetched_at"] = db.utcnow_iso()
        db.add_snapshot(conn, snapshots)

    # build-only must not touch the raw series archives at all: with no new
    # rows the merge would still re-serialize the .gz and dirty git.
    if not args.skip_series and not args.build_only:
        n1 = _merge_series(
            DATA / "hrv_series.csv.gz",
            hrv_series,
            ["date", "ts", "timezone", "hrv", "status", "confidence"],
        )
        n2 = _merge_series(
            DATA / "stress_series.csv.gz",
            stress_series,
            ["date", "ts", "timezone", "stress", "score", "stress_hrv", "stress_hr"],
        )
        print(f"[sync] hrv_series={n1} stress_series={n2}", flush=True)

    if write_artifacts:
        for table in [
            "daily_health",
            "sleep",
            "hrv",
            "avg_hr",
            "rhr",
            "stress_daily",
            "load",
            "activities",
        ]:
            db.export_csv(conn, table, str(DATA / f"{table}.csv"))
        db.export_csv(conn, "daily", str(DATA / "daily.csv"))
    else:
        print(
            "[sync] build-only: CSV files left untouched "
            "(pass --write-artifacts to override)",
            flush=True,
        )

    payload = db.dashboard_payload(conn, write_metrics=write_artifacts)
    DASHBOARD.mkdir(exist_ok=True)
    if write_artifacts:
        (DASHBOARD / "data.json").write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        )
        if args.publish_public:
            from . import publish

            public = publish.build_public_payload(payload)
            (DASHBOARD / "public-data.json").write_text(
                json.dumps(public, ensure_ascii=False, separators=(",", ":"))
            )
            removed = sorted(publish.removed_keys(publish.load_whitelist()))
            print(
                f"[sync] public bundle: exposure=public, removed {', '.join(removed)}, "
                f"weekly={len(public['daily_weekly'])} monthly={len(public['daily_monthly'])}",
                flush=True,
            )
        # last_sync only moves when every table actually synced; any table failure
        # keeps it at the old date so the next run reaches back to the gap.
        table_errors = {k: v for k, v in fetch_errors.items() if k in db.SYNC_TABLES}
        if not table_errors:
            db.set_meta(conn, "last_sync", end.isoformat())
            db.set_meta(conn, "last_full_sync", end.isoformat())
        else:
            print(
                f"[sync] partial: {', '.join(sorted(table_errors))} failed; "
                f"last_sync stays at {db.get_meta(conn, 'last_sync')}",
                flush=True,
            )
        db.set_meta(conn, "last_run", db.utcnow_iso())
        db.set_meta(
            conn, "last_fetch_errors", json.dumps(fetch_errors, ensure_ascii=False)
        )
        # write_quality reads last_sync/last_run/last_fetch_errors from meta, so it
        # must run *after* they are written — otherwise the published report lags a
        # full day behind the data it describes.
        quality.write_quality(conn, str(DASHBOARD / "data_quality.json"))
    else:
        print(
            "[sync] build-only: dashboard artifacts and SQLite meta left untouched "
            "(pass --write-artifacts to override)",
            flush=True,
        )

    print("[sync] coverage:")
    for table, info in payload["coverage"].items():
        print(f"  {table}: {info['rows']} rows {info['start']} .. {info['end']}")
    print("[sync] done", flush=True)


if __name__ == "__main__":
    main()
