# 设计：把 Hindsight memory 机制沉淀进 yuleOSH

- 日期：2026-12-08
- 分支：`trae/agent-IL8jbt`
- 来源：`https://github.com/hindsightai/hindsight`（MIT）

## 1. 背景与目标

yuleOSH 已有一套 memory 子系统（`src/yuleosh/memory/`）：

- `store.py` — SQLite 事实库（`memory_facts`）+ FTS5 会话搜索（`session_logs`），提供 `remember / recall / forget / list / find_similar`。
- `distill.py` — 每日会话 → LLM 提炼 `fact/experience/lesson/correction` 四类候选 → 确定性去重 → 批量落库。
- `reflect.py` — 候选 vs 现有 facts 的冲突检测（数字/否定矛盾）+ 来源可靠性分级解决（human>external>llm）+ 过时归档。
- `feedback.py` — 注入埋点（`memory_usage_log`）+ 步骤结果回采调整 trust。
- `llm_context.py` — 把 facts+sessions 组装成 cap 上限的 context 块注入 LLM system prompt（非致命降级）。
- `cli.py` — `yuleosh memory remember|recall|...|distill|reflect|feedback` 子命令。

Hindsight 的核心 differentiator 是 yuleOSH 目前**没有**的：

| Hindsight 机制 | yuleOSH 现状 |
|---|---|
| Memory banks（严格隔离的存储，一用户/项目一脑） | 单库 `.yuleosh/memory.db`，无隔离 |
| Observations（相关事实合并为带证据 + proof count 的信念，refine 不覆盖） | distill 产扁平 fact；reflect 只做冲突/过时检测 |
| Mental models / Pages（问题→答案的常驻知识，后台重写，读取走 DB 不走 LLM） | 无 |
| Recall 四路并行（语义/BM25/实体图/时间）→ RRF 融合 + rerank | recall 仅 LIKE；sessions 有 FTS5 |
| Reflect 深度综合（建新连接、disposition 感知） | reflect 仅冲突解决 + 过时归档 |

**目标**：以**增量、零新增外部依赖、现有行为不变**为前提，把上述机制沉淀进 yuleOSH，并把 Hindsight 官方 `hindsight-docs` skill 装入 yuleOSH 技能库，同时新增一个原生桥接 skill 教 agent 用 `yuleosh memory` 命令实操。

## 2. 范围与不变量（硬约束）

- **保真度**：核心概念模型（banks / observations / mental models / 多路融合 recall / reflect synthesize）。
- **零新增依赖**：不引入 pgvector、embedding 模型、rerank 模型、decision model。语义用 FTS5 BM25 + `difflib` 归一化相似度（复用 `store.normalize_text` / `distill.similarity`）；实体图用同 `entity`/`category` 邻接；时间用 `created_at` 过滤；融合用 RRF（reciprocal rank fusion，纯 Python）。
- **现有行为完全不变**：
  - `MemoryStore` 所有现有方法签名、返回结构保持兼容；新增参数一律有默认值。
  - `memory_facts` 新增 `bank_id` 列默认 `'default'`；所有现有查询 `bank_id=None` 时**不加过滤**（=全库），保证历史数据与现有测试行为不变。
  - 现有 5 个 memory 测试文件（`test_memory_store / distill / reflect / feedback / llm_context`）必须继续全绿。
  - `llm_context` 新注入段与 `recall_rich` 切换均由 env 开关控制，默认开，任何失败非致命降级（回退原路径）。
- **不改动的文件/路径**：`assemble_pipeline_knowledge` 不动（已通过 `assemble_memory_context` 间接受益）；`distill.py` / `feedback.py` 主体逻辑不动，只在新模块里复用其产物。

## 3. 数据模型（新表 + 幂等迁移）

在 `MemoryStore._init_db` 末尾追加，复用现有 `_ensure_column(conn, table, column, ddl)` 幂等迁移模式：

1. `memory_facts` 加列：
   - `bank_id TEXT NOT NULL DEFAULT 'default'`
   - 索引 `idx_memory_facts_bank` ON `(bank_id)`
2. 新表 `memory_banks`：
   - `bank_id TEXT PRIMARY KEY, name TEXT NOT NULL, disposition TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL`
   - `disposition` 存 JSON：`{"skepticism":3,"literalism":3,"empathy":3}`（1-5）
   - 启动时确保 `default` bank 存在（`INSERT OR IGNORE`）。
3. 新表 `observations`：
   - `id INTEGER PK, bank_id TEXT NOT NULL DEFAULT 'default', entity TEXT NOT NULL DEFAULT '', question TEXT NOT NULL DEFAULT '', belief TEXT NOT NULL, proof_count INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'active', created_at, updated_at, last_refined_at TEXT`
   - 索引 `(bank_id, entity)`、`(status)`。
4. 新表 `observation_evidence`：
   - `id INTEGER PK, observation_id INTEGER NOT NULL, fact_id INTEGER, quote TEXT NOT NULL DEFAULT '', weight REAL NOT NULL DEFAULT 1.0, created_at TEXT`
   - FK `observation_id → observations(id) ON DELETE CASCADE`，`fact_id → memory_facts(id) ON DELETE SET NULL`。
5. 新表 `mental_models`：
   - `id INTEGER PK, bank_id TEXT NOT NULL DEFAULT 'default', question TEXT NOT NULL, answer TEXT NOT NULL, source_observation_ids TEXT NOT NULL DEFAULT '[]', created_at, updated_at, last_refreshed_at TEXT`
   - 唯一约束 `UNIQUE(bank_id, question)`；索引 `(bank_id)`。
6. 新 FTS5 虚表 `memory_facts_fts`（external content over `memory_facts`，content=`content`，content_rowid=`id`）+ INSERT/DELETE 触发器，使 facts 支持 BM25 检索（与现有 `session_logs_fts` 同构）。建表后 `INSERT ... VALUES('rebuild')` 回填。

> 迁移幂等：所有 `CREATE TABLE IF NOT EXISTS` / `CREATE INDEX IF NOT EXISTS`；`_ensure_column` 只在列缺失时 `ALTER TABLE`；预置 `default` bank 用 `INSERT OR IGNORE`。对已有库（含列）不报错、不丢数据。

## 4. 新模块（`src/yuleosh/memory/`，单一职责）

### 4.1 `banks.py` — `BankManager`
- `ensure(bank_id, name=None) -> dict`：不存在则创建（含默认 disposition）。
- `get(bank_id) -> dict | None`、`list() -> list[dict]`。
- `set_disposition(bank_id, **traits) -> dict`：只更新传入的 trait，其余保留。
- `default` bank 在 `MemoryStore._init_db` 阶段由 `BankManager(store).ensure('default','Default bank')` 保证。

### 4.2 `observations.py` — `Consolidator`
- `consolidate(self, fact_ids: list[int] | None = None, bank_id='default', similarity_threshold=0.75) -> dict`：
  - 取 active facts（可指定 ids），按 `entity` 分组（entity 空的归入 `'__ungrouped__'`）。
  - 组内用 `distill.similarity` 聚类（≥阈值归同簇）。
  - 每簇 → 一个 observation：`belief` = 簇内最高 trust fact 的 content；`proof_count` = 簇大小；`evidence` = 每条 fact 的 `(fact_id, quote=content, weight=trust)`。
  - 已存在同 `(bank_id, entity, belief≈)` 的 observation → **refine**：`proof_count += 新增`、追加新 evidence、`last_refined_at=now`、`updated_at=now`；belief 不变（不覆盖已有信念，只强化/扩展证据）。
  - 返回 `{created, refined, observation_ids}`。
- `refine_observation(obs_id, new_fact_id) -> dict | None`：单条新证据强化。
- `list_observations(bank_id, entity=None, limit=50) -> list[dict]`（含 evidence）。

### 4.3 `mental_models.py` — `MentalModelEngine`
- `refresh(question, bank_id='default', llm_fn=None) -> dict`：
  - 用 question 对 observations + facts 做 `recall_rich` 召回 top-k。
  - 综合 answer：默认**确定性摘要**（把命中的 belief/content 用规则拼接成 bullets，无 LLM 也可用）；若传 `llm_fn` 则走 LLM 综合（与 distill 的 `llm_fn` 注入模式一致）。
  - upsert 到 `mental_models`（`UNIQUE(bank_id, question)` → 存在则更新 answer + `last_refreshed_at`）。
- `get(question, bank_id='default') -> dict | None`：**纯 DB 读**，不触发召回/LLM（hindsight "boot with settled knowledge"）。
- `list(bank_id, limit=50) -> list[dict]`。

### 4.4 `recall.py` — `FusedRecall`
- `recall_rich(self, query, bank_id=None, limit=20, time_range_days=None) -> list[dict]`：
  - 四路并行（同一 `query`）：
    1. **BM25**：`memory_facts_fts MATCH query`（malformed → 降级跳过）。
    2. **实体图**：先 LIKE 命中 facts 的 `entity`/`category`，再取同 entity/category 的邻居 facts。
    3. **时间**：`created_at >= now - time_range_days`（仅当传参）。
    4. **LIKE 兜底**：现有 `content/tags/entity LIKE %query%`（与 `store.recall` 同语义，但不写库、不 reinforce）。
  - 融合：RRF（k=60），按 `sum(1/(k+rank))` 降序；同 id 去重取最高融合分。
  - 二次排序 tie-break：`trust DESC, updated_at DESC`。
  - 不修改 trust / recall_count（reinforce=False 语义，背景检索不污染分数）。
- `store` 可选新增 `recall_rich` 便捷方法委托到 `FusedRecall`（避免循环导入，在 `recall.py` 内完成）。

### 4.5 `reflect.py` 增强 — 新增 `synthesize`
- 保留现有 `Reflector` 全部方法与行为不变。
- 新增 `synthesize(self, bank_id='default', question=None, dry_run=False) -> dict`：
  - 对 bank 的 observations 做实体图连接（同 entity / 高相似度），产出"新连接"候选 → 调用 `Consolidator` 合并或新建 observation。
  - 可选写一个 mental model（若给了 question）。
  - 读取 bank disposition：`skepticism` 高 → 在 synthesis 输出标注置信度；`literalism` 高 → 不做推断式合并（只合并相似度≥0.85 的）。纯参数化，不引入新依赖。

## 5. 接入点（增量、行为不变）

### 5.1 `llm_context.py`
- `MemoryContextAssembler.assemble()` 在现有 facts/sessions 之后新增 **"## Settled Knowledge"** 段：
  - 取该 query 相关的 mental models（`MentalModelEngine` 纯 DB 读，按 question LIKE），最多 `max_models=3`，char 计入 `max_chars`。
  - env `YULEOSH_MEMORY_MENTAL_MODELS`（默认 `1`）控制；`0/false/off` 关闭。
- facts 检索：env `YULEOSH_MEMORY_FUSED_RECALL`（默认 `1`）时，`_recall_facts` 改用 `FusedRecall.recall_rich`；失败或关闭时回退现有 `store.recall`。`recall_rich` 不 reinforce，与原 `reinforce=False` 一致。
- 全部 try/except 非致命降级，失败记 warning 后返回空段。

### 5.2 CLI（`memory/cli.py`，新增子命令，不改现有）
- `yuleosh memory bank list`、`yuleosh memory bank create <bank_id> [--name] [--skepticism N] ...`
- `yuleosh memory observe [--bank B] [--entity E] [--dry-run]` → `Consolidator.consolidate`
- `yuleosh memory model <question> [--bank B] [--refresh]` → 读或 refresh mental model
- `yuleosh memory reflect --synthesize [--bank B] [--question Q] [--dry-run]`（现有 `reflect` 增加可选 flag，不传则行为同今）

### 5.3 pipeline 接入
`assemble_pipeline_knowledge` 不改；其 `_assemble_memory` 调用 `assemble_memory_context`，后者自动包含新段与 fused recall（受 env 控制）。

## 6. Skill 安装

### 6.1 官方 hindsight-docs 打包
- 新建 `src/yuleosh/skills/packs/hindsight/skills.json`：从 `https://raw.githubusercontent.com/hindsightai/hindsight/main/` 拉取核心文档并合并为 1 个 skill（name=`hindsight-docs`），控制体积（取 best-practices / core-concepts / retain / recall / reflect / banks / observations / mental-models 关键篇，每篇截断到合理长度）。
- `packs.py` 新增 `load_hindsight_skills()` / `install_hindsight_pack(registry)`，`PACKS_DIR/"hindsight"/"skills.json"`。
- `registry.get_registry()` 中在 `install_automotive_pack` 后调用 `install_hindsight_pack`（`try/except` 非致命）。受 `YULEOSH_SKILL_PACKS` 总开关控制。
- 不污染：`index=False`（bulk），不触发 knowledge-index hook。

### 6.2 原生桥接 skill
- `skills/builtin.py` 新增内置 skill `yuleosh-hindsight-memory`：内容教 agent ——
  - 三操作语义：retain=`yuleosh memory remember`、recall=`yuleosh memory recall` / `memory context`、reflect=`yuleosh memory reflect --synthesize`。
  - 沉淀：`yuleosh memory observe` 合并证据为 observations；`yuleosh memory model <q>` 取常驻知识。
  - banks：`memory bank create` 隔离不同项目/用户记忆。
  - 与 hindsight 概念的映射表（bank / observation / mental model / reflect）。

## 7. 测试

- 新增：
  - `tests/test_memory_banks.py` — ensure/get/list/disposition、default bank 预置、幂等。
  - `tests/test_memory_observations.py` — consolidate 聚类、refine 不覆盖、proof_count 累加、evidence 链接、dry-run。
  - `tests/test_memory_mental_models.py` — refresh（确定性摘要无 LLM）、get 纯 DB 读、upsert、列表。
  - `tests/test_memory_recall_fused.py` — 四路命中、RRF 排序、malformed FTS 降级、不污染 trust。
  - `tests/test_memory_reflect_synthesize.py` — synthesize 建连接、disposition 参数化（可用已装的 mock/distill 模式）。
  - skill：`tests/test_skills_smoke.py` 或现有 skill 测试里断言 `hindsight-docs` 与 `yuleosh-hindsight-memory` 可注册。
- 回归：现有 `test_memory_*` 5 文件 + `test_knowledge_indexer`（memory remember hook）全绿。
- CLI 冒烟：`test_cli.py` 里覆盖 `memory bank/observe/model` 子命令存在且不报错（用 tmp DB）。

## 8. 分阶段提交（遵守规则）

规则（前序上下文，仍有效）：禁止 merge 进 main（只 cherry-pick 单提交）；禁止 amend/force-push main；禁止 `git add -A`；提交含 `Co-authored-by: traeagent`；发布走 feature 提交 → checkout main → ff-only → cherry-pick → 验证 → push → 校验 ls-remote → checkout 回分支。

- **Phase 1**：schema 迁移（`store._init_db` + `_ensure_column`）+ `banks.py` + `observations.py` + 对应测试。提交 1 个 → cherry-pick main。
- **Phase 2**：`mental_models.py` + `recall.py`（FusedRecall）+ `reflect.synthesize` + 测试。提交 1 个 → cherry-pick main。
- **Phase 3**：`llm_context` 接线 + CLI 新子命令 + skill pack（hindsight-docs 打包 + 原生 skill）+ 测试。提交 1 个 → cherry-pick main。
- 每个 phase 内：先写失败测试 → 实现 → 跑 memory 全量 pytest → 提交 → cherry-pick → push → 切回分支。

## 9. 风险与回退

- 风险：FTS5 对中文分词不完美（SQLite FTS5 默认 unicode61 对 CJK 按字切分）。缓解：BM25 只是四路之一，LIKE/实体图兜底；中文 recall 主要靠实体图 + LIKE，可接受。
- 风险：新增列 `bank_id` 对超大库的 `ALTER TABLE`。缓解：SQLite ADD COLUMN 是元数据操作，秒级；且只在缺失时执行。
- 回退：所有新能力 env-gated；如出问题，`YULEOSH_MEMORY_MENTAL_MODELS=0` / `YULEOSH_MEMORY_FUSED_RECALL=0` 即回到原行为；新表不影响旧查询。

## 10. 不做（YAGNI）

- 不做向量 embedding / pgvector / cross-encoder rerank / decision model（属"全功能对齐"档，用户已选核心模型）。
- 不做多 bank 跨库查询（hindsight 本身也要求 client-side 编排，YAGNI）。
- 不改 `assemble_pipeline_knowledge` 主流程。
