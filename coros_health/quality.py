"""Data-quality audit → dashboard/data_quality.json.

Checks (all read-only, no data mutation):
- 最新数据日期 & 同步新鲜度（meta.last_run / last_sync vs 今天）
- 每个指标的缺失率（总量 + 最近 30/90 天）
- 日期断档（>1 天的空洞）与主键重复
- 伪零值（生理上不可能为 0 的指标出现 0）
- 异常值（滚动 MAD 的稳健 z 分数）
- 各表覆盖范围

输出字段命名与 README 数据字典一致，前端据此显示数据状态。
"""

import datetime
import json
import statistics
from pathlib import Path

ValueType = int | float | None

# Physically impossible zeros (only steps/calories/exercise may be真 0).
NEVER_ZERO = {
    "sleep_total_min",
    "hrv_avg",
    "rhr",
    "avg_hr",
    "stress_avg",
    "sleep_score",
    "load_short",
    "load_long",
}

METRIC_ROWS = [
    # key, label, unit, 醒来日(True)/自然日(False), 稳健异常窗口
    ("sleep_total_min", "睡眠时长", "min", True, 60),
    ("sleep_score", "睡眠分", "分", True, 90),
    ("sleep_hr_avg", "睡眠均心率", "bpm", True, None),
    ("hrv_avg", "夜间HRV", "ms", True, 60),
    ("rhr", "静息心率", "bpm", False, 60),
    ("avg_hr", "日均心率", "bpm", False, None),
    ("stress_avg", "平均压力", "分", False, 60),
    ("steps", "步数", "步", False, None),
    ("load_short", "短期负荷", "负荷", False, 90),
    ("load_long", "长期负荷", "负荷", False, None),
    ("load_ratio", "负荷比", "比值", False, 90),
]


def _date_list(conn, table, column="date"):
    return [
        r[0] for r in conn.execute(f"SELECT {column} FROM {table} ORDER BY {column}")
    ]


def find_gaps(dates):
    """Return [(before_date, after_date, missing_days), ...]."""
    parsed = sorted(datetime.date.fromisoformat(d) for d in dates)
    return [
        (a.isoformat(), b.isoformat(), (b - a).days - 1)
        for a, b in zip(parsed, parsed[1:])
        if (b - a).days > 1
    ]


def rolling_mad_anomalies(values, window, threshold=3.5, min_pairs=20):
    """Indices where |value − rolling median| > threshold·MAD (稳健 z)."""
    flags = []
    for i in range(len(values)):
        window_vals = [v for v in values[max(0, i - window) : i] if v is not None]
        value = values[i]
        if value is None or len(window_vals) < min_pairs:
            continue
        med = statistics.median(window_vals)
        mad = statistics.median(abs(v - med) for v in window_vals)
        if mad == 0 and value == med:
            continue
        z = 0.6745 * (value - med) / mad if mad else float("inf")
        if abs(z) > threshold:
            flags.append((i, round(z, 2)))
    return flags


def missing_rate(rows, key, window_days=None):
    recent = rows
    if window_days:
        recent = rows[-window_days:]
    if not recent:
        return None, None
    miss = sum(1 for r in recent if r.get(key) is None)
    return round(miss / len(recent), 4), miss


def zero_stats(rows, key):
    total = sum(1 for r in rows if r.get(key) == 0)
    if total and key in NEVER_ZERO:
        samples = [r["date"] for r in rows if r.get(key) == 0][-3:]
        return {"zeros": total, "last_dates": samples, "suspicious": True}
    return {"zeros": total, "suspicious": False}


def beijing_today():
    tz = datetime.timezone(datetime.timedelta(hours=8))
    return datetime.datetime.now(tz).date()


# ---------------------------------------------------------------------------
# §六 integrity checks —— 全部只读、只报告，绝不改写或插值任何值。
# ---------------------------------------------------------------------------

# 生理上不可能的取值区间（传感器异常线索，非诊断）：越界即列出，不删除。
SENSOR_BOUNDS = {
    "rhr": (25.0, 150.0),
    "avg_hr": (30.0, 220.0),
    "sleep_hr_avg": (30.0, 200.0),
    "hrv_avg": (5.0, 300.0),
    "stress_avg": (0.0, 100.0),
    "sleep_total_min": (60.0, 1440.0),
    "sleep_score": (0.0, 100.0),
    "steps": (0.0, 100_000.0),
    "exercise_min": (0.0, 1440.0),
    "load_ratio": (0.0, 3.0),
}

# 未佩戴启发式：daily 行存在，但夜间三件套（HRV/静息/睡眠总时长）全缺。
# 只标注「疑似未佩戴/同步断档」，与真实缺失同列，不做任何填充。
NOT_WORN_KEYS = ("hrv_avg", "rhr", "sleep_total_min")

# 时区错位启发式：睡眠窗口起点落在白天 08:00–17:00 —— 多半是前一晚的
# 睡眠记录被归到了错误日期（醒来日语义被破坏）。只列出不移动。
DAYTIME_START_FROM, DAYTIME_START_TO = 8, 17

# 环比突变：|v_t − v_{t−1}| 超过 5×该指标环比差 MAD 且超过下限。
JUMP_MAD_K = 5.0
JUMP_FLOOR = {
    "hrv_avg": 15.0,   # ms
    "rhr": 8.0,        # bpm
    "steps": 4000.0,   # 步
    "sleep_total_min": 90.0,  # min
}


def sensor_outliers(rows):
    """Physiologically impossible values, per metric, most recent last."""
    out = {}
    for key, (lo, hi) in SENSOR_BOUNDS.items():
        hits = [
            {"date": r["date"], "value": r[key]}
            for r in rows
            if r.get(key) is not None and not (lo <= r[key] <= hi)
        ]
        if hits:
            out[key] = {"count": len(hits), "recent": hits[-5:]}
    return out


def not_worn_days(rows):
    """疑似未佩戴/整日断档：夜间三项全缺但当日行存在。"""
    dates = [
        r["date"]
        for r in rows
        if all(r.get(k) is None for k in NOT_WORN_KEYS)
    ]
    return {"count": len(dates), "recent": dates[-5:]}


def daytime_sleep_starts(rows):
    """疑似时区/日期错位：睡眠窗口起点落在白天时段。"""
    hits = []
    for r in rows:
        start = r.get("window_start")
        if not start or ":" not in str(start):
            continue
        try:
            hour = int(str(start)[:2])
        except ValueError:
            continue
        if DAYTIME_START_FROM <= hour < DAYTIME_START_TO:
            hits.append({"date": r["date"], "window_start": start})
    return {"count": len(hits), "recent": hits[-5:]}


def jump_changes(rows, metrics=("hrv_avg", "rhr", "steps", "sleep_total_min")):
    """环比突变（稳健）：差分 MAD 的 5 倍之外，且超过生理下限。"""
    out = {}
    for key in metrics:
        diffs = []
        for prev, cur in zip(rows, rows[1:]):
            a, b = prev.get(key), cur.get(key)
            if a is None or b is None:
                continue
            diffs.append(abs(b - a))
        if len(diffs) < 20:
            continue
        med = statistics.median(diffs)
        mad = statistics.median(abs(d - med) for d in diffs)
        floor = JUMP_FLOOR.get(key, med)
        threshold = max(JUMP_MAD_K * mad * 1.4826, floor)
        if threshold <= 0:
            continue
        hits = []
        for prev, cur in zip(rows, rows[1:]):
            a, b = prev.get(key), cur.get(key)
            if a is None or b is None:
                continue
            if abs(b - a) > threshold:
                hits.append({"date": cur["date"], "from": a, "to": b})
        if hits:
            out[key] = {"threshold": round(threshold, 1), "count": len(hits), "recent": hits[-5:]}
    return out


def audit(conn, today=None):
    """Produce the data_quality dict."""
    today = today or beijing_today()
    rows = [dict(r) for r in conn.execute("SELECT * FROM daily ORDER BY date")]
    latest_date = rows[-1]["date"] if rows else None
    days_since = (
        (today - datetime.date.fromisoformat(latest_date)).days if latest_date else None
    )
    sync_status = (
        "empty" if latest_date is None else ("stale" if days_since > 2 else "ok")
    )

    meta = {r["key"]: r["value"] for r in conn.execute("SELECT * FROM meta")}
    last_run = meta.get("last_run")
    # table → error message, recorded by cli when a fetch step failed but the
    # dashboard was still built from existing rows
    try:
        fetch_errors = json.loads(meta.get("last_fetch_errors") or "{}")
    except ValueError:
        fetch_errors = {}
    if fetch_errors and sync_status == "ok":
        sync_status = "warn"

    metrics = {}
    for key, label, unit, wake_day, an_window in METRIC_ROWS:
        miss_total, miss_n = missing_rate(rows, key)
        miss_30, _ = missing_rate(rows, key, 30)
        miss_90, _ = missing_rate(rows, key, 90)
        zero = zero_stats(rows, key)
        values = [r.get(key) for r in rows]
        flagged = rolling_mad_anomalies(values, an_window) if an_window else []
        anomalies = [
            {"date": rows[i]["date"], "value": values[i], "robust_z": z}
            for i, z in flagged[-5:]
        ]
        non_null = [v for v in values if v is not None]
        metrics[key] = {
            "label": label,
            "unit": unit,
            "wake_day_indexed": wake_day,
            "missing_total": miss_total,
            "missing_30d": miss_30,
            "missing_90d": miss_90,
            "zeros": zero,
            "anomaly_count": len(flagged),
            "anomalies_recent": anomalies,
            "p50": round(statistics.median(non_null), 1) if non_null else None,
            "obs_days": len(non_null),
        }

    gaps = {}
    for table in [
        "daily_health",
        "sleep",
        "hrv",
        "avg_hr",
        "rhr",
        "stress_daily",
        "load",
    ]:
        dates = _date_list(conn, table)
        found = find_gaps(dates)
        if found:
            gaps[table] = found[-3:]

    tables = {}
    pk_column = {
        **{
            t: "date"
            for t in [
                "daily_health",
                "sleep",
                "hrv",
                "avg_hr",
                "rhr",
                "stress_daily",
                "load",
                "body",
            ]
        },
        "activities": "label_id",
    }
    for table in [
        "daily_health",
        "sleep",
        "hrv",
        "avg_hr",
        "rhr",
        "stress_daily",
        "load",
        "body",
        "activities",
    ]:
        key = pk_column[table]
        r = conn.execute(
            f"SELECT COUNT(*) n, COUNT(DISTINCT {key}) d, MIN(date) a, MAX(date) b FROM {table}"
        ).fetchone()
        tables[table] = {
            "rows": r["n"],
            "unique_keys": r["d"],
            "duplicate_keys": r["n"] - r["d"],
            "primary_key": key,
            "start": r["a"],
            "end": r["b"],
        }

    payload = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(
            timespec="seconds"
        ),
        "today_utc8": today.isoformat(),
        "latest_data_date": latest_date,
        "days_since_latest": days_since,
        "sync_status": sync_status,
        "last_sync": meta.get("last_sync"),
        "last_run": last_run,
        "partial_fetch_errors": fetch_errors or None,
        "metrics": metrics,
        "date_gaps": gaps,
        "tables": tables,
        # §六 integrity block：未佩戴 / 传感器越界 / 时区错位 / 环比突变。
        # 只读报告——任何命中都不触发插值、移动或改写。
        "integrity": {
            "not_worn": not_worn_days(rows),
            "sensor_outliers": sensor_outliers(rows),
            "daytime_sleep_starts": daytime_sleep_starts(rows),
            "jump_changes": jump_changes(rows),
        },
    }
    return payload


def write_quality(conn, path="dashboard/data_quality.json", today=None):
    payload = audit(conn, today=today)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    )
    return payload
