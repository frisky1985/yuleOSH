# 桌面端 UI/UX 视觉优化 — 变更总结

**日期**：2026-12-03
**影响范围**：`frontend/src/app/desktop/page.tsx`、`frontend/src/components/desktop/governance-menu.tsx`
**验证状态**：TypeScript 零错误 · Jest 25 套件 / 207 测试全通过

---

## 1. 需求背景

桌面端（Electron 内嵌 Next.js）承担 **yuleOSH 所有操作功能**（Pipeline 运行、Gap 修复、证据生成、项目管理、追溯/基线/变更/合规等 9 项治理 Dialog）。本轮在完成 Web UI 向"只读治理看板"精简后，同步对桌面端做视觉强化和交互统一，确保操作入口的专业质感。

## 2. 设计原则

| 原则 | 说明 |
|---|---|
| **三区分离** | Header 明确划分 项目区 / 运行中心 / 工具区 三个视觉模块，降低认知负担 |
| **主题色体系** | 每组治理功能分配专属 accent 色（蓝/绿/黄/紫），视觉上快速定位 |
| **微交互统一** | 所有按钮/列表项的 hover、focus、active 动效遵循统一规范 |
| **渐变背景系统** | Header / Sidebar / Breadcrumb 采用统一渐变 `#0f1526 → #0d111f`，层次分明 |
| **零功能回退** | 所有 `data-testid` 属性保留，不破坏现有测试 |

## 3. 变更清单

### 3.1 Header — 三区分离

**文件**：`frontend/src/app/desktop/page.tsx` · `<header>` 块（约 L1320–L1433）

#### 改动前

```
┌──────────────────────────────────────────────────────────────────────────┐
│ yuleOSH Desktop │ [工程▼] [新建] ▼ │ [同步云端] [🔍] [治理工具▼] [运行流水线] [进度条] │
└──────────────────────────────────────────────────────────────────────────┘
```
所有元素挤在一行，运行状态和工具混在一起。

#### 改动后

```
┌─────────────────────┬──────────────────────┬───────────────────────────────┐
│ yuleOSH DESKTOP     │     [▶ 运行流水线]   │ 离线·同步·🔍·治理工具          │
│ [工程▼] [新建] ▼    │ 或 [运行中进度胶囊]   │                               │
└─────────────────────┴──────────────────────┴───────────────────────────────┘
     左区 · 项目区          中区 · 运行中心            右区 · 工具区
```

| 区域 | 内容 | 视觉处理 |
|---|---|---|
| **左区 · 项目区** | Branding + 项目切换 select + 新建 + ProjectActionsMenu | Logo 加 `DESKTOP` 标签（10px 灰色）· Select 限宽 `min-w-[140px] max-w-[200px]` · 统一 h-7 高度 |
| **中区 · 运行中心** | 运行流水线按钮 / 运行中进度胶囊 | 按钮突出（渐变 + shadow + `hover:scale-[1.02]` + `active:scale-[0.98]`）· 运行时显示胶囊容器（进度条 + 取消按钮）|
| **右区 · 工具区** | 后端离线状态 + 同步 + 命令面板 + 治理菜单 | 同步按钮简化为 32×32 图标按钮 · 工具组加 `h-5 w-px` 竖线分隔 · 离线状态 pulse 动画 |

**关键 CSS 变化**：

| 元素 | 改动前 | 改动后 |
|---|---|---|
| Header 背景 | `bg-[#0d111f]` | `bg-gradient-to-b from-[#0f1526] to-[#0d111f]` |
| Header padding | `px-4 py-3` | `px-4 py-2.5`（更紧凑）|
| 运行按钮 | 普通渐变按钮 | 渐变 + `shadow-lg shadow-[#722ed1]/20` + hover scale |
| 运行中进度条 | 独立 div 挤在右侧 | 封装为胶囊容器：`px-3 py-1.5 rounded-lg border-[#722ed1]/30 bg-[#722ed1]/10` |
| 离线状态图标 | `<Play>` 普通图标 | 加 `fill-current` 填充效果 |

### 3.2 侧边栏 — 视觉分隔增强

**文件**：`frontend/src/app/desktop/page.tsx` · `<aside>` 块

| 元素 | 改动前 | 改动后 |
|---|---|---|
| 分区标题 | 纯文字「产出物分区」| 加 `Layers` 图标（蓝色 `#1677ff`）+ 颜色化 |
| 侧边栏背景 | `bg-[#0d111f]` | `bg-gradient-to-b from-[#0f1526] to-[#0d111f]`（与 Header 呼应）|
| 工具栏与分区列表 | 无分隔 | 加 `border-b border-[#1e293b]/50` |
| 搜索框 | `text-xs` · `pl-7` · 无 focus 样式 | `text-[11px]` · `pl-6` · 加 `focus:ring-1 focus:ring-[#1677ff]/30` |
| Chevron 展开/折叠 | `{isOpen ? <ChevronDown /> : <ChevronRight />}` 两个独立图标 | 单一 `<ChevronDown>` + `transition-transform duration-200 ${isOpen ? "" : "-rotate-90"}` 旋转动画 |
| 流水线记录标题 | 纯文字 | 加 `Terminal` 图标（绿色 `#10b981`）|

### 3.3 主编辑区 — Breadcrumb + 空状态

**文件**：`frontend/src/app/desktop/page.tsx` · `<main>` Breadcrumb 块

| 元素 | 改动前 | 改动后 |
|---|---|---|
| Breadcrumb 背景 | `bg-[#0d111f]` | `bg-gradient-to-b from-[#0f1526] to-[#0d111f]` |
| 路径分隔符 | 字符 `/` | `<ChevronRight>` 图标（`text-[#334155]`）|
| 文件路径 | 普通 span | 加 `font-mono` 等宽字体 |
| 空状态引导文案 | `emoji 📂 + "展开左侧「...」分区，点击文件查看内容"` | 圆角卡片（Folder 图标 + 边框）+ `"从左侧选择文件"` · `"或直接拖拽 .md 文件到窗口"` |
| 运行状态徽章 | Badge variant | 胶囊 pill 样式（passed 绿底 / failed 红底）+ CheckCircle2 / XCircle 图标 |

### 3.4 治理菜单 — 分组主题色

**文件**：`frontend/src/components/desktop/governance-menu.tsx`

#### 新增字段

```typescript
export interface GovernanceGroup {
  label: string;
  accent: string;   // ← 新增：分组主题色
  items: GovernanceItem[];
}
```

#### 主题色分配

| 分组 | accent 色 | 覆盖入口 |
|---|---|---|
| 追溯与变更 | `#1677ff`（Ant Design Blue）| 追溯矩阵、基线、变更请求 |
| 质量与合规 | `#10b981`（Emerald）| 质量门禁、合规检查、评审中心 |
| 问题与审计 | `#faad14`（Gold）| 问题追踪、QA 审计 |
| 项目管理 | `#722ed1`（Purple）| 风险与里程碑 |

#### 视觉效果

- 分组标题文字 → 使用 accent 色
- 每组图标 → 使用 accent 色（原来统一灰色 `text-[#64748b]`）
- 菜单弹层 → 增加 `ring-1 ring-black/40` 外发光效果（原来只有 `shadow-xl`）

### 3.5 Import 变更

**文件**：`frontend/src/app/desktop/page.tsx`

新增 import：`Layers`（lucide-react），用于侧边栏分区标题图标。

## 4. 设计 Token 汇总

本轮优化中使用的统一设计令牌：

| 令牌 | 值 | 用途 |
|---|---|---|
| `bg-gradient-to-b` | `from-[#0f1526] to-[#0d111f]` | Header / Sidebar / Breadcrumb 背景 |
| 边框 | `border-[#1e293b]` | 所有卡片分隔线 |
| 高亮蓝 | `#1677ff` | Focus ring、追溯类图标 |
| 成功绿 | `#10b981` | 运行通过、质量类图标、流水线记录图标 |
| 警告黄 | `#faad14` | 问题追踪图标、过期状态 |
| 紫色 | `#722ed1` | 运行流水线按钮渐变起始色、项目管理图标 |
| 危险红 | `#ef4444` | 后端离线、运行失败 |
| Focus ring | `ring-1 ring-[#1677ff]/30` | 所有输入框 focus 态 |
| Hover 过渡 | `transition-colors` / `transition-all` | 按钮/列表项 |
| 微交互 scale | `hover:scale-[1.02]` `active:scale-[0.98]` | 运行流水线按钮 |
| 展开/折叠 | `transition-transform duration-200` | Chevron 旋转动画 |

## 5. 验证结果

| 检查项 | 结果 |
|---|---|
| `npx tsc --noEmit` | ✅ 零错误 |
| `npx jest --passWithNoTests --no-coverage` | ✅ 25 套件 / 207 测试全通过 |
| ESLint（未使用 import）| ✅ 无新增 warning |
| `data-testid` 保留 | ✅ 所有测试锚点属性原样保留 |

## 6. 影响范围

**不涉及**：
- Electron 主进程 / preload / tray / updater 等 Node 侧
- Python 后端 API 调用（纯前端视觉）
- Web UI（dashboard/page.tsx）
- 任何治理 Dialog 内部实现（traceability/baseline/compliance 等）
- 状态管理 / SSE / 轮询逻辑

**仅涉及**：
- 桌面工作台主页 HTML 结构（布局重组 + CSS 类名更新）
- 治理菜单组件（新增 accent 字段 + 渲染逻辑）

## 7. 后续可迭代方向

1. **运行时胶囊组件** 独立抽取为 `components/desktop/running-pill.tsx`，支持更多状态（paused / resumed）
2. **深浅色主题切换** 当前全量硬编码深色 token，可引入 CSS Variables 实现一键切换
3. **键盘导航** Command Palette 中增加「Go to Section」快捷跳转
4. **空状态引导 CTA** 增加「新建示例项目」按钮
5. **治理入口角标** 各治理 Dialog 打开时显示当前待处理数（问题数 / 待评审 / 变更请求）

---

**文档维护者**：yuleOSH 前端团队
**下次审核**：下一轮桌面端功能迭代前
