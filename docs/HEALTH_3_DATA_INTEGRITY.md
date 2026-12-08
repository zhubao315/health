# HEALTH 3.0 验收报告 ⑤ 数据完整性测试（Integrity & Reconciliation）

日期：2026-12-08 · 门禁：`scripts/verify_release.py`（15/15 PASS）+ `quality.py` §六核查 + pytest 135 例

## 一、三方对账（SQLite ↔ CSV ↔ data.json）——15/15 通过

| 检查 | 结果 |
|---|---|
| daily 行数：SQLite daily 视图 == data.json | 1060 == 1060 ✅ |
| daily 日期范围一致 | 2023-12-30 … 2026-12-02 ✅ |
| 逐字段抽样（首/中/末 15 行 × 44 列） | 0 不匹配 ✅ |
| activities CSV == SQLite | 3380 == 3380 ✅ |
| sleep / hrv / rhr / stress / load / body CSV | 1065/1048/1057/402/1068/216 全等 ✅ |
| baseline 全区块 DB 重算 == 存储值 | diffs=[] ✅ |
| relationships lag=1 原 5 组 == 旧引擎 | 逐字段相等（单引擎红线） ✅ |
| 公开包无私有键 | leaked=[]，exposure=public ✅ |
| data_quality 表计数 == SQLite | daily_health 1060 ✅ |

## 二、§六 质量核查（只报告，不插值不修数）

真实数据命中：

- **伪零**：NEVER_ZERO 8 指标全 0 命中 ✅
- **未佩戴**（夜间三件套全缺但行存在）：1 天（2024-04-18）——如实列出
- **传感器越界**（RHR 25–150 / HRV 5–300 / 步数非负等）：0 条
- **时区错位**（睡眠窗口起点落 08–17 点）：0 条
- **断档**：date_gaps 按表列出（同步断档可见）
- **环比突变线索**：HRV×5 / RHR×44（floor 8bpm）/ 步数×5 / 睡眠×14——仅提示人工核对
- **缺失率**：睡眠 0.38% / HRV 1.13% / RHR 0.28% / 步数 0%（全历史）；近 90 天全指标 0 缺失

## 三、测试矩阵（135 passed）

| 套件 | 例数 | 守护 |
|---|---|---|
| 既有回归 | 92 | 同步/构建/引擎不回归 |
| baseline（§二） | 12 | 窗口/min_obs/半窗趋势/醒日标志 |
| relationships（§三） | 11 | 族完整性/BH 全族/Δ 配对/单引擎红线 |
| publish（§五） | 10 | 泄漏扫描/聚合对账/稀疏不产聚合/输入不可变 |
| quality integrity（§六） | 10 | 四类核查 + audit 只读（total_changes 不变） |

## 四、CI 与部署门禁

- 单测在 sync job 强制跑（bot 数据提交亦跑）；
- smoke（full + 降级 + stale-build + phone pass）在 deploy 前跑；
- `verify_release.py` 可随时本地/CI 复跑，退出码即结论。

## 五、诚实边界

- 「异常」「突变」「未佩戴」均为**线索**而非结论——阈值（MAD×3.5 / 差分×5 / 生理区间）
  是提示器，不是诊断器；
- 所有缺失保持缺失：不插值、不填零、不前向填充（多处测试锁死）。
