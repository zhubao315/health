"""Sleep & Training Relationship — 睡眠与训练关系分析（HEALTH 3.0 §三）.

扩展 db.CORRELATION_SPECS（保留原 5 组 lag=1 不动），新增：
- 原 5 组的滞后族：lag 0/1/2/3（同一配对引擎，唯一差别是 y 轴的日期偏移）；
- 运动时长 → 次日睡眠 / 次日 HRV；
- 跑步、骑行当日里程/时长 → 次日恢复指标（activities 按自然日聚合）；
- 长距离活动后的恢复变化：HRV / RHR 的「次日 − 当日」差值相关；
- 睡眠规律性 → 次日步数 / 压力 / 静息心率。

日期语义（与 db._pairs / quality.METRIC_ROWS 同一权威）：
- x 轴按自然日 D 取值（步数/压力/负荷/运动）；
- y 轴睡眠与 HRV 按醒来日索引——「lag=1」即 D 当日的运动/负荷对应
  D+1 早晨醒来时记录的睡眠与 HRV，也就是结束于 D 晚的那一夜；
- y 差值类（Δ）取同一指标在 D+lag 与 D 两天之差，配对内自洽。

统计红线：全部结果一次性进 stats_rigor.enrich（BH-FDR 全族校正）；
n<30 标 samples_ok=false；文案永远探索性——相关不是因果，不是诊断。
"""

import datetime

from . import db, metrics, stats_rigor

# 派生列的单位（其余走 db._UNITS）。
REL_UNITS = {
    "exercise_min": "min",
    "run_km": "km",
    "run_min": "min",
    "cyc_km": "km",
    "cyc_min": "min",
    "long_km": "km",
    "long_min": "min",
    "sleep_regularity": "0–1",
}


def _unit(key):
    return REL_UNITS.get(key) or db._UNITS.get(key, "")

LAGS = (0, 1, 2, 3)

# 长距离活动的定义（探索性口径，非医学阈值）：任一运动单日里程 ≥20 km
# 或时长 ≥120 分钟。Hike 天然入组；阈值改动会改变样本，须重跑对账。
LONG_DISTANCE_KM = 20.0
LONG_DURATION_MIN = 120.0

SPORT_KEYS = {"Outdoor Run": "run", "Cycling": "cyc", "Hike": "hike"}


def daily_lag_specs():
    """原 5 组对比 × lag 0/1/2/3 —— BH 族必须看到全部滞后变体。"""
    specs = []
    for label, x_key, y_key, _default_lag in db.CORRELATION_SPECS:
        for lag in LAGS:
            suffix = "（同日）" if lag == 0 else f"（滞后 {lag} 天）"
            specs.append((f"{label}{suffix}", x_key, y_key, lag))
    return specs


EXERCISE_SPECS = [
    ("运动时长 → 当晚睡眠（次日记录）", "exercise_min", "sleep_total_min", 1),
    ("运动时长 → 次日 HRV", "exercise_min", "hrv_avg", 1),
]


def activity_day_totals(conn):
    """按自然日聚合的运动量（多场同日合并），只读 activities。"""
    totals = {}
    try:
        rows = conn.execute("SELECT date, sport, distance_km, duration_min FROM activities").fetchall()
    except Exception:
        return totals
    for r in rows:
        date, sport = r["date"], r["sport"]
        key = SPORT_KEYS.get(sport)
        if key is None:
            continue
        bucket = totals.setdefault(
            date,
            {
                "run_km": 0.0, "run_min": 0.0,
                "cyc_km": 0.0, "cyc_min": 0.0,
                "hike_km": 0.0, "hike_min": 0.0,
                "long_km": 0.0, "long_min": 0.0,
            },
        )
        km = r["distance_km"] or 0.0
        mins = r["duration_min"] or 0.0
        bucket[f"{key}_km"] += km
        bucket[f"{key}_min"] += mins
        if km >= LONG_DISTANCE_KM or mins >= LONG_DURATION_MIN:
            bucket["long_km"] += km
            bucket["long_min"] += mins
    return {date: t for date, t in totals.items()}


def enrich_rows(rows, conn):
    """给 daily 行附加派生列：运动聚合 + 睡眠规律性（同一 metrics 引擎）。"""
    totals = activity_day_totals(conn)
    bedtimes = [metrics.wrap_bedtime(r.get("window_start")) for r in rows]
    regularity = metrics.sleep_regularity_series(bedtimes)
    for r, reg in zip(rows, regularity):
        day = totals.get(r["date"], {})
        for key in ("run_km", "run_min", "cyc_km", "cyc_min", "hike_km", "hike_min", "long_km", "long_min"):
            r[key] = day.get(key)
        r["sleep_regularity"] = reg
    return rows


def _pair_delta(rows, x_key, y_key, lag):
    """(x on D, y on D+lag − y on D) —— 恢复差值相关。缺失任一侧即弃对。"""
    by_date = {r["date"]: r for r in rows}
    xs, ys = [], []
    for row in rows:
        x = row.get(x_key)
        base = row.get(y_key)
        if x is None:
            continue
        target = (
            datetime.date.fromisoformat(row["date"]) + datetime.timedelta(days=lag)
        ).isoformat()
        other = by_date.get(target)
        if not other:
            continue
        delta_y = other.get(y_key)
        if delta_y is None or base is None:
            continue
        xs.append(x)
        ys.append(delta_y - base)
    return xs, ys


def _correlation_on(rows, label, x_key, y_key, lag, delta_y=False):
    by_date = {r["date"]: r for r in rows}
    if delta_y:
        xs, ys = _pair_delta(rows, x_key, y_key, lag)
    else:
        xs, ys = db._pairs(rows, x_key, y_key, by_date, lag)
    r, n, lo, hi = db.pearson_with_ci(xs, ys)
    clean = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    rho = stats_rigor.spearman([p[0] for p in clean], [p[1] for p in clean])
    p_value = stats_rigor.two_sided_p(r, n)
    return {
        "label": label,
        "r": round(r, 3) if r is not None else None,
        "n": n,
        "ci_low": round(lo, 3) if lo is not None else None,
        "ci_high": round(hi, 3) if hi is not None else None,
        "lag": lag,
        "x_unit": _unit(x_key),
        "y_unit": _unit(y_key),
        "spearman_rho": round(rho, 3) if rho is not None else None,
        "p_value": round(p_value, 4) if p_value is not None else None,
        "coverage": round(n / len(rows), 3) if rows else None,
    }


RELATIONSHIP_SPECS = [
    # (label, x_key, y_key, lag, delta_y)
    ("跑步日里程 → 次日 HRV", "run_km", "hrv_avg", 1, False),
    ("跑步日时长 → 当晚睡眠（次日记录）", "run_min", "sleep_total_min", 1, False),
    ("骑行日里程 → 次日 HRV", "cyc_km", "hrv_avg", 1, False),
    ("骑行日时长 → 当晚睡眠（次日记录）", "cyc_min", "sleep_total_min", 1, False),
    ("长距离日里程 → 次日 HRV 变化（Δ）", "long_km", "hrv_avg", 1, True),
    ("长距离日时长 → 次日静息心率变化（Δ）", "long_min", "rhr", 1, True),
    ("睡眠规律性 → 次日步数", "sleep_regularity", "steps", 1, False),
    ("睡眠规律性 → 次日压力", "sleep_regularity", "stress_avg", 1, False),
    ("睡眠规律性 → 次日静息心率", "sleep_regularity", "rhr", 1, False),
]


def build(conn):
    """完整关系族：原 5 组×4 滞后 + 运动 2 组 + 关系 9 组，BH 全族校正。

    对账红线：lag=1 的原 5 组结果必须与 db.correlations() 逐字段相等
    （同一引擎同一配对），由 tests/test_relationships.py 锁死。
    """
    rows = [dict(r) for r in conn.execute("SELECT * FROM daily ORDER BY date")]
    rows = [db.decorate_row(r) for r in rows]
    enrich_rows(rows, conn)

    results = []
    for label, x_key, y_key, lag in daily_lag_specs():
        results.append(_correlation_on(rows, label, x_key, y_key, lag))
    for label, x_key, y_key, lag in EXERCISE_SPECS:
        results.append(_correlation_on(rows, label, x_key, y_key, lag))
    for label, x_key, y_key, lag, delta_y in RELATIONSHIP_SPECS:
        results.append(_correlation_on(rows, label, x_key, y_key, lag, delta_y))

    return stats_rigor.enrich(results)
