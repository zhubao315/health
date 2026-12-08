"""Release reconciliation gate — SQLite ↔ CSV ↔ data.json ↔ public bundle.

§七 acceptance: every number the dashboard shows must trace back to the raw
stores through one engine. This script is read-only and fails loudly:

1. daily view row count / date range / per-field spot check vs data.json
2. CSV archives vs SQLite table counts
3. baseline blocks recomputed from the DB vs data.json baseline
4. relationships: original five comparisons at lag=1 must equal
   db.correlations() byte-for-byte (single-engine red line)
5. public bundle (if present) must contain no private-whitelist keys

Usage:  python3 scripts/verify_release.py [--json out.json]
Exit code 0 = all checks pass.
"""

import argparse
import csv
import json
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from coros_health import baseline, db, publish, quality, relationships  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append({"check": name, "pass": bool(ok), "detail": detail})
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", help="write the result summary to this path")
    args = ap.parse_args()

    conn = sqlite3.connect(f"file:{REPO/'data/health.db'}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    payload = json.loads((REPO / "dashboard/data.json").read_text(encoding="utf-8"))

    # ---- 1. daily view vs data.json ---------------------------------------
    view_rows = [dict(r) for r in conn.execute("SELECT * FROM daily ORDER BY date")]
    daily = payload.get("daily") or []
    check("daily.row_count", len(view_rows) == len(daily), f"sqlite={len(view_rows)} data.json={len(daily)}")
    check(
        "daily.date_range",
        view_rows and daily and view_rows[0]["date"] == daily[0]["date"] and view_rows[-1]["date"] == daily[-1]["date"],
        f"{daily[0]['date'] if daily else '?'}..{daily[-1]['date'] if daily else '?'}",
    )

    # per-field equality on a deterministic sample: first, middle, last 5 rows
    idxs = sorted(set(list(range(5)) + list(range(len(daily) // 2 - 2, len(daily) // 2 + 3)) + list(range(max(0, len(daily) - 5), len(daily)))))
    mismatch = []
    shared = [c for c in view_rows[0].keys() if c in daily[0]] if view_rows and daily else []
    for i in idxs:
        if i >= len(daily):
            continue
        for col in shared:
            a, b = view_rows[i].get(col), daily[i].get(col)
            if isinstance(a, float) and isinstance(b, (int, float)):
                if abs(a - b) > 1e-9:
                    mismatch.append((daily[i]["date"], col, a, b))
            elif a != b:
                mismatch.append((daily[i]["date"], col, a, b))
    check("daily.field_equality_sample", not mismatch, f"{len(shared)} cols × {len(idxs)} rows, mismatches={mismatch[:3]}")

    # ---- 2. CSV archives vs SQLite ----------------------------------------
    csv_map = {
        "activities": "data/activities.csv",
        "sleep": "data/sleep.csv",
        "hrv": "data/hrv.csv",
        "rhr": "data/rhr.csv",
        "stress_daily": "data/stress_daily.csv",
        "load": "data/load.csv",
        "body": "data/body.csv",
    }
    for table, rel in csv_map.items():
        path = REPO / rel
        if not path.exists():
            check(f"csv.{table}", True, "no CSV archive (skipped)")
            continue
        with path.open(newline="", encoding="utf-8") as f:
            csv_n = sum(1 for _ in csv.reader(f)) - 1  # minus header
        sqlite_n = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        check(f"csv.{table}.count", csv_n == sqlite_n, f"csv={csv_n} sqlite={sqlite_n}")

    # ---- 3. baseline recomputation ----------------------------------------
    fresh = baseline.build(conn)
    stored = payload.get("baseline") or {}
    base_ok = set(fresh.keys()) == set(stored.keys())
    diffs = []
    for metric, windows in fresh.items():
        for window, block in windows.items():
            old = (stored.get(metric) or {}).get(window)
            if old != block:
                diffs.append(f"{metric}.{window}")
            base_ok = base_ok and old is not None
    check("baseline.recomputed_equals_stored", base_ok and not diffs, f"diffs={diffs[:5]}")

    # ---- 4. relationships single-engine red line ---------------------------
    rows = [dict(r) for r in conn.execute("SELECT * FROM daily ORDER BY date")]
    rows = [db.decorate_row(r) for r in rows]
    legacy = db.correlations(rows)
    rels = payload.get("relationships") or []
    rel_by_label = {item["label"]: item for item in rels}
    red_line = []
    for label, _x, _y, _lag in db.CORRELATION_SPECS:
        fresh_item = next((r for r in legacy if r["label"].startswith(label)), None)
        stored_item = next(
            (r for r in rels if r["lag"] == 1 and r["label"].startswith(label)),
            None,
        )
        if fresh_item is None or stored_item is None:
            red_line.append(f"{label}: missing")
            continue
        for field in ("r", "n", "ci_low", "ci_high", "spearman_rho", "p_value"):
            if fresh_item[field] != stored_item[field]:
                red_line.append(f"{label}.{field}")
    check("relationships.lag1_equals_legacy_engine", not red_line, f"diffs={red_line[:5]}")

    # ---- 5. public bundle privacy gate ------------------------------------
    public_path = REPO / "dashboard/public-data.json"
    if public_path.exists():
        public = json.loads(public_path.read_text(encoding="utf-8"))
        private = publish.removed_keys(publish.load_whitelist())
        leaked = [k for k in private if k in public]
        check("public.no_private_keys", not leaked and public.get("exposure") == "public", f"leaked={leaked}")
    else:
        check("public.bundle_present", True, "not built yet (skipped)")

    # ---- quality snapshot exists and matches DB row count ------------------
    qpath = REPO / "dashboard/data_quality.json"
    if qpath.exists():
        q = json.loads(qpath.read_text(encoding="utf-8"))
        check(
            "quality.table_counts",
            q.get("tables", {}).get("daily_health", {}).get("rows")
            == conn.execute("SELECT COUNT(*) FROM daily_health").fetchone()[0],
        )
        check("quality.integrity_block", "integrity" in q)

    conn.close()
    failed = [r for r in RESULTS if not r["pass"]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    if args.json:
        Path(args.json).write_text(
            json.dumps({"results": RESULTS, "failed": len(failed)}, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
