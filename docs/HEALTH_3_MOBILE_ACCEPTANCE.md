# HEALTH 3.0 验收报告 ④ 移动端验收（Phone-First Table Mode）

日期：2026-12-08 · 交付：每日数据行卡模式 + 44px 触控目标 + smoke phone pass

## 一、专用表格模式（非缩小桌面表）

- ≤767px 或粗指针设备：`#daily-cards` 行卡替代宽表——每卡**关键 6 项**
  （睡眠/HRV±偏差/静息/压力/步数/负荷比），其余 8 字段折叠进「详情」。
- `dl/dt/dd` 语义结构 + 原生 `<button>` + `aria-expanded`：键盘 Tab 可达、
  触屏可点、屏幕阅读器可完整朗读每一个字段（含折叠区）。
- 卡片视图隐藏横滑提示（无横向表 → 无 swipe hint）；跨断点实时切换
  （`matchMedia` change → 重渲染）。
- 全部主控件（range/导航/工具/下拉）统一 `min-height: 44px`。

## 二、实测结果（Playwright，390×844 触屏模拟）

| 项目 | 结果 |
|---|---|
| 行卡渲染 | 30 卡，宽表 0 单元格 ✅ |
| 详情展开 | tap → `aria-expanded=true`、折叠区可见 ✅ |
| 触控目标 | 详情钮 45×44px（≥44 达标） ✅ |
| 横向溢出 | scrollWidth−clientWidth = 0px ✅ |
| 图表 tooltip | 触屏点按 → chart-tip opacity=1 ✅ |
| 自定义日期筛选 | 390px 折行、无溢出 ✅ |
| 公开模式 | 显示如实门槛提示，不渲染假卡片 ✅ |
| 运行时错误 | 0 pageerror / 0 console.error ✅ |

以上全部固化进 `scripts/smoke_dashboard.js` phone pass（每次 CI 部署前跑）。

## 三、无障碍口径

- 卡片展开状态由 aria-expanded 驱动（读屏可感知折叠语义）；
- `role="list"/"listitem"` 声明卡片列表结构；
- 颜色语义（cell-warn/cell-good）同时有文本/符号冗余，不单靠颜色传达。
