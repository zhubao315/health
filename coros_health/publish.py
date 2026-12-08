"""独立发布层 — 公开数据白名单的执行者（HEALTH 3.0 §五）.

从 dashboard/data.json + config/public_whitelist.json 派生公开包：
- private_raw / private_detail 档的键一律移除（逐日序列、身体成分、
  活动明细、设备快照）；
- public_trend 档由发布层**新派生**：周均值（图表数据源）与月聚合
  （均值/中位数/样本数/缺失比例）——粒度粗化就是隐私边界；
- 输出打 exposure="public" 标记，前端据此切换公开模式。

红线：只读。不碰 data/health.db、不碰 data/*.csv、不碰原始序列归档；
公开包写到独立文件，默认不落 Pages 的部署由调用方（workflow）决定。
"""

import datetime
import json
import statistics
from pathlib import Path

from . import metrics

WHITELIST_PATH = Path("config/public_whitelist.json")

# 周/月聚合覆盖的指标（与 baseline.BASELINE_METRICS 同源语义）。
TREND_METRICS = [
    "sleep_total_min",
    "sleep_score",
    "hrv_avg",
    "rhr",
    "stress_avg",
    "steps",
    "exercise_min",
    "load_short",
]


def load_whitelist(path=WHITELIST_PATH):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def removed_keys(whitelist):
    """私有档位（publish=false）下的全部键。"""
    keys = set()
    for category in whitelist["categories"].values():
        if not category.get("publish", False):
            keys.update(category.get("keys", []))
    return keys


def _mean_or_none(values):
    valid = metrics.valid(values)
    return round(statistics.fmean(valid), 2) if len(valid) >= 3 else None


def _median_or_none(values):
    valid = metrics.valid(values)
    return round(statistics.median(valid), 2) if len(valid) >= 3 else None


def weekly_rows(daily):
    """ISO 周均值序列：图表在公开模式下的唯一数据源。"""
    weeks = {}
    for row in daily:
        date = datetime.date.fromisoformat(row["date"])
        iso = date.isocalendar()
        key = f"{iso[0]}-W{iso[1]:02d}"
        weeks.setdefault(key, []).append(row)
    out = []
    for key in sorted(weeks):
        bucket = weeks[key]
        entry = {
            "week": key,
            "week_start": min(r["date"] for r in bucket),
            "days": len(bucket),
        }
        for metric in TREND_METRICS:
            entry[metric] = _mean_or_none([r.get(metric) for r in bucket])
        out.append(entry)
    return out


def monthly_rows(daily):
    """月聚合：均值/中位数/样本数/缺失比例——聚合指标档位。"""
    months = {}
    for row in daily:
        months.setdefault(row["date"][:7], []).append(row)
    out = []
    for month in sorted(months):
        bucket = months[month]
        entry = {"month": month, "days": len(bucket)}
        for metric in TREND_METRICS:
            values = [r.get(metric) for r in bucket]
            entry[metric] = {
                "mean": _mean_or_none(values),
                "median": _median_or_none(values),
                "n": len(metrics.valid(values)),
                "missing_pct": round(1 - len(metrics.valid(values)) / len(bucket), 4),
            }
        out.append(entry)
    return out


def build_public_payload(data, whitelist=None):
    """data.json 全量 payload → 公开 payload（纯函数，可单测）。"""
    whitelist = whitelist or load_whitelist()
    public = {k: v for k, v in data.items() if k not in removed_keys(whitelist)}
    daily = data.get("daily") or []
    public["daily_weekly"] = weekly_rows(daily)
    public["daily_monthly"] = monthly_rows(daily)
    public["exposure"] = "public"
    public["whitelist_version"] = whitelist.get("version")
    public["generated_at"] = datetime.datetime.now(
        datetime.timezone.utc
    ).isoformat(timespec="seconds")
    return public


def write_public(data, out_path="dashboard/public-data.json", whitelist=None):
    public = build_public_payload(data, whitelist)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(
        json.dumps(public, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return public
