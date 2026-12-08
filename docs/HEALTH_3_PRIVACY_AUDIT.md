# HEALTH 3.0 验收报告 ③ 隐私审计（Whitelist Publication Layer）

日期：2026-12-08 · 交付：`config/public_whitelist.json` + `coros_health/publish.py` + workflow 开关

## 一、发布前事实（审计基线）

- Pages 公开 `dashboard/data.json`（≈1.16 MB，daily 全量 1060 行 × 44 列），
  含逐日序列、身体成分逐次测量（`body`）、近 90 天活动明细（`activities_recent`，
  含城市级位置字段）、设备快照（`snapshot`）。
- `docs/DATA_PUBLICATION.md` 声明健康数据「有意公开」——该姿态**依然有效**：
  白名单层是新增的可选档位，不推翻既有声明，切换由仓库变量控制。

## 二、四级白名单

| 档位 | 发布 | 内容 |
|---|---|---|
| private_raw | ✗ | 逐日原始序列（daily/body/snapshot/series） |
| private_detail | ✗ | 近 90 天活动明细（含城市级位置） |
| public_aggregate | ✓ | 最新值、覆盖、相关族、基线窗口、训练量、洞察 |
| public_trend | ✓ | 周均值（发布层派生）+ 月聚合（均值/中位数/n/缺失比例） |

改档位 = 改 JSON 配置 + 重跑发布，不动数据管道。

## 三、独立发布层红线（已实现并测试）

- **只读**：不碰 `data/health.db`、不碰 `data/*.csv`、不碰原始序列归档
  （`tests/test_publish.py` 锁死输入 payload 不可变；`verify_release.py` 锁 CSV/SQLite 计数）。
- 公开包打 `exposure="public"` + `whitelist_version` 溯源标记。
- 泄漏扫描：private 档全部键在公开包中不存在（测试 + verify_release 双检，leaked=[]）。
- 粒度粗化即隐私边界：周/月聚合最小样本 3，稀疏序列**不产聚合**（None 而非 0）。

## 四、开关与前端姿态

- 仓库变量 `HEALTH_PUBLIC_MODE=true` → deploy 时 Pages 只发白名单包；
  未设置 → 维持现行全量公开（与 §1 声明一致）。开关只影响部署产物，不改仓库与 Git 历史。
- 前端公开模式**如实声明**而非静默：日历/日明细/活动/体成分区块显示
  「未发布（隐私白名单 private_raw/private_detail）」；图表回落周聚合，
  逐日字段（偏差/规律性/设备基线）全 null——不伪造。
- 本地双模式端到端验证：full 与 public 双 smoke 均 OK、0 pageerror、
  public 模式 14 canvas 零降级。

## 五、遗留（需用户决策，不在本次范围）

- 历史已发布的 data.json 在 Git 历史中**不可撤回**（DATA_PUBLICATION §4 已声明）；
  白名单只收紧未来部署。
- `HEALTH_PUBLIC_MODE` 当前未在任何仓库设置——是否启用由用户决定。
