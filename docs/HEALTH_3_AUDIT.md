# HEALTH 3.0 审计报告（先审计，后逐项开发）

审计日期：2026-12-08 · 基线：`70c4a8b`（工作树含 `dashboard/js/zhubao-analytics.js` 用户未提交改动，不动）
测试基线：`python3 -m pytest tests/` → **92 passed**（test_db / test_metrics / test_parse / test_quality / test_stats_rigor）。
技术架构约束保留：原生 JS + Chart.js + Python + SQLite + CSV + gzip，不迁移 React。

## 0. 数据面事实（审计实测）

| 表 | 行数 | 覆盖 |
|---|---|---|
| daily_health | 1,060 | 2023-12-30 → 2026-12-02 |
| sleep | 1,065 | 2024-01-01 → 2026-12-03 |
| hrv | 1,048 | 2024-01-01 → 2026-12-02 |
| rhr | 1,057 | 2024-01-01 → 2026-12-02 |
| stress_daily | 402 | **2025-10-27** → 2026-12-02（仅 ~6 周） |
| load | 1,068 | 2024-01-01 → 2026-12-03 |
| activities | 3,380 | 2024-01-02 → 2026-12-02 |
| body | 216 | 2018-08-02 → 2026-11-28 |
| snapshots | 38 | 2026-10-26 → 2026-12-02 |

`dashboard/data.json` = 1.16 MB，含全量 `daily` 1,060 行 + `activities_recent`(90d) + 全部序列块，随 Pages 公开。

## 1. 十五项现有功能盘点（不能重新开发，只增强）

| # | 功能 | 现状 | 证据（file:line） |
|---|---|---|---|
| 1 | 四问速览 | ✅ 状态/趋势/异常/下一步 四卡 | `dashboard/app.js:1256-1409`（execState/Trend/Anomaly/Next），`index.html:185` |
| 2 | 7 天平均 | ✅ 尾随 7d 滚动均值（min_obs=5），KPI/曲线都有 | `coros_health/metrics.py:39-44`，`analytics.py:53` |
| 3 | 28 天基线 | ✅ 尾随 28d 个人基线（min_obs=20）+ bullet 正常带（均值±1SD） | `metrics.py:55-56`，`analytics.py:54`，`app.js:834-872` |
| 4 | 健康异常 | ✅ 双层：质量审计滚动 MAD z>3.5 + exec 异常卡（≥30 天历史门槛） | `quality.py:64-79,132-148`，`app.js:1334-1366` |
| 5 | 睡眠结构 | ✅ 分期分钟（真实分钟→百分比推导→缺失标缺不画假 0）+ 完整率 | `db.py:463-487`（STAGE_SOURCES/derive_stage_min），`analytics.py:67-74`（deep_pct） |
| 6 | HRV | ✅ 夜间 HRV + 28d 个人基线偏差（与设备 hrv_baseline 并存不混） | `analytics.py:76-82`，`metrics.py:97-102`，`app.js:672` |
| 7 | 静息心率 | ✅ RHR + 7d 均值两周差趋势 | `analytics.py:84-88`，`metrics.py:105-117` |
| 8 | 压力 | ✅ 日均压力 + 分段分钟；**覆盖仅 2025-10-27 起**，365d 窗口对它天然受限 | `stress_daily` 表，`cli.py:113-114` |
| 9 | 步数 | ✅ 步数/卡路里/运动分钟 | `daily_health` 表，`db.py:149-155` |
| 10 | 训练负荷 | ✅ 短期/长期/负荷比 + 周训练量（SQLite 聚合全历史） | `load` 表，`db.py:713+`（training_weekly） |
| 11 | 相关性 | ✅ 5 组固定滞后相关（全部 lag=1），Pearson+Fisher CI+Spearman+双侧 p+BH-FDR+n<30 标记 | `db.py:596-612`（CORRELATION_SPECS），`stats_rigor.py` |
| 12 | 数据质量 | ✅ 缺失率(总/30d/90d)、日期断档、主键重复、伪零、异常值、同步新鲜度、部分失败告警 | `quality.py:105-191`，`dashboard/data_quality.json` |
| 13 | 身体成分 | ✅ 体重/体脂/BMI/肌肉/水分/骨量/蛋白（2018 起独立时间轴，最近实测值+缺失不按 0） | `body` 表，`analytics.py:90-107`，`app.js:1167-1253` |
| 14 | 日历 | ✅ 指标热力图 + `?date=` 深链（选格子写回地址栏） | `app.js:2145,2607-2608` |
| 15 | 数据导出 | ✅ 前端 CSV 下载（当前范围）+ 构建期全表 CSV 导出 | `app.js:2862-2866`，`cli.py:154-165` |

移动端已有基础：6 个断点 media query（`style.css:2391-2825`）、DOM 玻璃 tooltip 替代 canvas（`app.js:144-146,264-547`）、同步十字准星插件（`app.js:485-547`）。

## 2. 与 HEALTH 3.0 目标的差距（逐项开发清单）

### 二、Personal Baseline Intelligence（缺）
- 现状只有 7d/28d 滚动值 + 「最近 7 天 vs 前 28 天」假设卡（`analytics.py:155-178`）。
- 缺：5 窗口（7/28/90/365/全部）× 每指标 8 元组（当前值/对比基线/均值/中位数/波动范围/样本数/缺失比例/变化趋势）。
- 关键语义：睡眠/HRV 按**醒来日**索引，RHR/压力/步数/负荷按**自然日**索引（`quality.py:36-47` 的 wake_day 列是唯一权威），窗口裁剪必须尊重各自语义。
- 计划：新 `coros_health/baseline.py`（纯函数，复用 metrics.py 谓词，不建第二套统计引擎）+ `analysis/` 输出 + UI 区块 + 单测。

### 三、Sleep & Training Relationship（部分）
- 现状：仅 5 组 lag=1 固定对比（`db.py:597-603`），无 lag 0/2/3，无运动时长→睡眠、跑步/骑行→睡眠、长距离恢复、睡眠规律性→日常指标。
- 醒来日/自然日配对语义已在 `_pairs`（`db.py:536-541`）实现但只有一处使用，需在新分析中显式复用并文档化。
- 计划：扩展 CORRELATION_SPECS 族（lag 0/1/2/3 × 新对比组），activities 表按 sport 分组进入配对；BH-FDR 在**新全族**上重算；沿用 Spearman/p/n<30 门槛；每新分析配单测；文案保持「探索性相关，非因果非诊断」。

### 四、移动端 UI（半）
- 缺：移动端专用表格模式（关键列保留、其余折叠/详情）、顶栏导航触屏优化、图表 tooltip 触屏行为验收、CSV 下载与质量报告的移动端可达性；键盘 + 屏幕阅读器覆盖需系统过一遍。
- 计划：长表移动端行卡模式（非缩小桌面表）、nav/日期筛选触控目标 ≥44px、tooltip 触屏 tap 行为、a11y 属性补齐。

### 五、隐私体系（需升级，与现行公开姿态相关）
- 现状：`docs/DATA_PUBLICATION.md` 声明健康日汇总为**主动公开**；`data.json` 全量 daily 上 Pages。
- 新目标：公开数据白名单四级（私有原始 / 私有明细分析 / 可公开聚合 / 可公开长期趋势）；**原始序列支持不发布**；独立发布层，不改 SQLite/CSV。
- 计划：新 `scripts/publish_public.py` 按 `config/public_whitelist.json` 生成 `dashboard/public-data.json`；app 按发布层选择数据源（本地全量 / 公开白名单）；默认档位由配置决定；隐私审计报告重出。

### 六、数据质量（增强）
- 已有：伪零、缺失、MAD 突变、断档、重复键、同步新鲜度。
- 缺：**时区错位**检查（hrv_series/stress_series 有 timezone 列但未审计）、**设备未佩戴**启发（HRV 缺 + 睡眠窗异常 + 静息缺失组合）、**传感器异常**（min/max HR 不合理组合）。
- 红线：不得插值伪造历史（现有 null-保留原则贯彻，`metrics.py:5-8`）。

### 七、验收（对账）
- 保留 92 项既有测试；新增：baseline 单测、扩展相关单测、发布层单测、前端数据处理/联动测试（扩展 `scripts/smoke_dashboard.js`，Node + playwright-core 已可用）。
- 对账：baseline/相关性/发布层输出必须与 SQLite、`data/*.csv`、`dashboard/data.json` 同源对账（同一引擎函数，禁止第二套统计）。

## 3. 结论

十五项功能全部在位且质量门槛（min_obs、null≠0、缺失显式、探索性标注）已经存在，HEALTH 3.0 的工作是**扩窗口、扩对比族、扩移动/隐私能力**，不是重建。开发顺序按任务书二→三→四→五→六，最后统一验收出五份报告。
