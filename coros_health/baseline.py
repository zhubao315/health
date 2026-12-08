"""Personal Baseline Intelligence — 纵向个人基线分析（HEALTH 3.0 §二）.

窗口：最近 7 / 28 / 90 / 365 天与全部历史。每项指标输出八元组：
当前值、对比基线、均值、中位数、波动范围、样本数量、缺失比例、变化趋势。

语义红线（与 quality.METRIC_ROWS 的 wake_day 权威一致）：
- 睡眠/HRV 行按**醒来日**索引，RHR/压力/步数/负荷按**自然日**索引；
  本模块在唯一的 daily 日期轴上做窗口裁剪，不跨轴搬移数值——
  某窗口内睡眠只有 3 晚就是 3 晚，缺失计入 missing_pct，绝不插值。
- 缺失永远是 None：不 cast 成 0、不用邻值填充（metrics.py 同一原则）。
- min_obs 门槛：窗口有效样本不足时 status="insufficient"，统计字段为
  None，但 n / missing_pct 仍如实呈现——「数据少」本身是信息。
- 趋势是**中性描述**（后半窗均值 − 前半窗均值 + 方向），不判定好坏：
  睡眠、HRV、静息心率、压力各有自己的语义，统一的好坏方向会误导。
"""

import datetime
import statistics

from . import db, metrics

# (key, window_days, min_obs). window_days=None → 全部历史。
WINDOWS = [
    ("7d", 7, 5),
    ("28d", 28, 20),
    ("90d", 90, 45),
    ("365d", 365, 180),
    ("all", None, 30),
]

# 进入纵向分析的指标（key, label, unit, wake_day）。
# wake_day 与 quality.METRIC_ROWS 保持一致（该处是权威），此处只取
# 基线分析关心的子集。
BASELINE_METRICS = [
    ("sleep_total_min", "睡眠时长", "min", True),
    ("sleep_score", "睡眠分", "分", True),
    ("hrv_avg", "夜间HRV", "ms", True),
    ("rhr", "静息心率", "bpm", False),
    ("stress_avg", "平均压力", "分", False),
    ("steps", "步数", "步", False),
    ("exercise_min", "运动分钟", "min", False),
    ("load_short", "短期负荷", "负荷", False),
]


def _quantile(sorted_vals, q):
    """Linear-interpolated quantile on a pre-sorted list (q in [0,1])."""
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = q * (len(sorted_vals) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac


def _round_or_none(v, digits=2):
    return round(v, digits) if isinstance(v, (int, float)) else None


def window_slice(rows, window_days):
    """Trailing slice of the daily axis ending at the newest row."""
    if window_days is None or not rows:
        return list(rows)
    anchor = datetime.date.fromisoformat(rows[-1]["date"])
    start = (anchor - datetime.timedelta(days=window_days - 1)).isoformat()
    return [r for r in rows if r["date"] >= start]


def trend_of(slice_rows, values):
    """中性趋势：把窗口内有效值按日期均分前后两半，后半均值 − 前半均值。

    任一半不足 2 个有效样本 → None（不硬算）。
    """
    dated = [
        (r["date"], v)
        for r, v in zip(slice_rows, values)
        if metrics._is_num(v)
    ]
    if len(dated) < 4:
        return None
    half = len(dated) // 2
    early = statistics.fmean(v for _, v in dated[:half])
    late = statistics.fmean(v for _, v in dated[half:])
    delta = round(late - early, 2)
    return {
        "half_delta": delta,
        "direction": "up" if delta > 0 else ("down" if delta < 0 else "flat"),
        "early_mean": round(early, 2),
        "late_mean": round(late, 2),
    }


def baseline_28d_at(rows, values, date):
    """全轴 28 天个人基线在 date 当天的值（metrics.trailing_baseline 同源）。"""
    if not rows:
        return None
    base = metrics.trailing_baseline(values)
    try:
        i = [r["date"] for r in rows].index(date)
    except ValueError:
        return None
    return _round_or_none(base[i])


def metric_window_block(rows, key, label, unit, wake_day, window_days, min_obs):
    """One (metric, window) block — eight required fields + provenance."""
    sl = window_slice(rows, window_days)
    values = [r.get(key) for r in sl]
    valid = [v for v in values if metrics._is_num(v)]
    n = len(valid)
    total = len(sl)
    missing_pct = round(1 - n / total, 4) if total else None

    block = {
        "label": label,
        "unit": unit,
        "wake_day_indexed": wake_day,
        "window": window_days if window_days is not None else "all",
        "start": sl[0]["date"] if sl else None,
        "end": sl[-1]["date"] if sl else None,
        "days": total,
        "n": n,
        "missing_pct": missing_pct,
    }

    if n < min_obs:
        block["status"] = "no-data" if n == 0 else "insufficient"
        block.update(
            current=None,
            current_date=None,
            baseline_28d=None,
            delta_vs_baseline=None,
            mean=None,
            median=None,
            p05=None,
            p95=None,
            min=None,
            max=None,
            trend=None,
        )
        return block

    ordered = sorted(valid)
    mean = statistics.fmean(valid)
    med = statistics.median(valid)

    # 当前值 = 窗口内最后一个有效值（各指标语义不同，日期随值携带）。
    current_date = None
    block["current"] = None
    for r, v in zip(reversed(sl), reversed(values)):
        if metrics._is_num(v):
            current_date = r["date"]
            block["current"] = v
            break
    block["current_date"] = current_date

    full_values = [r.get(key) for r in rows]
    base28 = baseline_28d_at(rows, full_values, current_date) if current_date else None
    block["baseline_28d"] = base28
    block["delta_vs_baseline"] = (
        round(valid[-1] - base28, 2)
        if base28 is not None and metrics._is_num(valid[-1])
        else None
    )
    block["mean"] = _round_or_none(mean)
    block["median"] = _round_or_none(med)
    block["p05"] = _round_or_none(_quantile(ordered, 0.05))
    block["p95"] = _round_or_none(_quantile(ordered, 0.95))
    block["min"] = _round_or_none(ordered[0])
    block["max"] = _round_or_none(ordered[-1])
    block["trend"] = trend_of(sl, values)
    block["status"] = "ok"
    return block


def build(conn):
    """Assemble {metric_key: {window_key: block}} for the daily view."""
    rows = [db.decorate_row(dict(r)) for r in conn.execute("SELECT * FROM daily ORDER BY date")]
    out = {}
    for key, label, unit, wake_day in BASELINE_METRICS:
        out[key] = {
            "label": label,
            "unit": unit,
            "wake_day_indexed": wake_day,
            "windows": {
                window_key: metric_window_block(
                    rows, key, label, unit, wake_day, window_days, min_obs
                )
                for window_key, window_days, min_obs in WINDOWS
            },
        }
    return out
