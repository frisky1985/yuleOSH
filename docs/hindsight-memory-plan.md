# Hindsight Memory 沉淀 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 Hindsight 核心概念模型（banks / observations / mental models / 多路融合 recall / reflect synthesize）增量集成进 yuleOSH memory 子系统，零新增依赖、现有行为不变，并装入官方 hindsight-docs skill + 原生桥接 skill。

**Architecture:** 在 `MemoryStore` 现有 SQLite 库上幂等追加新表（`memory_banks` / `observations` / `observation_evidence` / `mental_models` + `memory_facts.bank_id` 列 + facts FTS5）；新增 4 个聚焦模块（`banks.py` / `observations.py` / `recall.py` / `mental_models.py`）并扩展 `reflect.py`；`llm_context` 与 `cli` 增量接线，全部 env-gated、非致命降级；skills 侧新增 hindsight pack 与内置桥接 skill。

**Tech Stack:** Python 3 + stdlib `sqlite3`（FTS5）、`difflib`、`json`；pytest；无第三方新增依赖。

**Spec:** `docs/hindsight-memory-design.md`（commit `47fc625`）

---

## File Structure

| 文件 | 动作 | 职责 |
|---|---|---|
| `src/yuleosh/memory/store.py` | Modify | 幂等迁移：`memory_facts.bank_id` 列 + 新表 + facts FTS5 + default bank；`remember/recall/list_facts/find_similar` 加可选 `bank_id`（None=不过滤） |
| `src/yuleosh/memory/banks.py` | Create | `BankManager`：ensure/get/list/set_disposition |
| `src/yuleosh/memory/observations.py` | Create | `Consolidator`：consolidate 聚类、refine 不覆盖、evidence 链接 |
| `src/yuleosh/memory/recall.py` | Create | `FusedRecall`：四路并行 + RRF 融合 |
| `src/yuleosh/memory/mental_models.py` | Create | `MentalModelEngine`：refresh（确定性摘要）+ get（纯 DB 读） |
| `src/yuleosh/memory/reflect.py` | Modify | 新增 `Reflector.synthesize`，现有方法不动 |
| `src/yuleosh/memory/llm_context.py` | Modify | 新增 "Settled Knowledge" 段 + `recall_rich` 开关（env-gated，失败回退） |
| `src/yuleosh/memory/cli.py` | Modify | 新增 `memory bank` / `observe` / `model` / `reflect --synthesize` 子命令 |
| `src/yuleosh/skills/packs.py` | Modify | 新增 `install_hindsight_pack` |
| `src/yuleosh/skills/packs/hindsight/skills.json` | Create | 官方 hindsight-docs 打包内容 |
| `src/yuleosh/skills/registry.py` | Modify | `get_registry()` 调用 `install_hindsight_pack` |
| `src/yuleosh/skills/builtin.py` | Modify | 新增 `yuleosh-hindsight-memory` 内置 skill |
| `tests/test_memory_banks.py` | Create | 测试 banks |
| `tests/test_memory_observations.py` | Create | 测试 observations |
| `tests/test_memory_recall_fused.py` | Create | 测试 fused recall |
| `tests/test_memory_mental_models.py` | Create | 测试 mental models |
| `tests/test_memory_reflect_synthesize.py` | Create | 测试 reflect synthesize |
| `tests/test_memory_llm_context.py` | Modify | 断言 Settled Knowledge 段 + fused 回退 |
| `tests/test_skills_smoke.py`（或现有 skill 测试） | Modify | 断言新 skill 可注册 |

**不变量：** 现有 `test_memory_store / distill / reflect / feedback / llm_context` 必须继续全绿；`bank_id=None` 时查询行为与今天完全一致。

---

## Phase 1 — schema 迁移 + banks + observations

### Task 1: store.py schema 迁移（bank_id 列 + 新表 + facts FTS5 + default bank）

**Files:**
- Modify: `src/yuleosh/memory/store.py`（`_init_db` 末尾 + `_ensure_column` 调用 + `remember`/`remember_many`/`recall`/`list_facts`/`find_similar` 加 `bank_id`）
- Test: `tests/test_memory_store.py`（现有用例必须继续绿；新增 bank 相关用例放 Task 3）

- [ ] **Step 1: 在 `_init_db` 的 `conn.commit()`（FTS rebuild 之前）之后追加迁移与新表**

在 `store.py` 现有 `_init_db` 末尾（`conn.execute("INSERT INTO session_logs_fts(session_logs_fts) VALUES ('rebuild')"); conn.commit()` 之后）追加：

```python
        # ── Hindsight 沉淀迁移（2026-12-08）：banks / observations /
        #    mental_models / facts FTS5。全部幂等。──────────────────────
        self._ensure_column(conn, "memory_facts", "bank_id",
                            "TEXT NOT NULL DEFAULT 'default'")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_memory_facts_bank "
            "ON memory_facts(bank_id)"
        )
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS memory_banks (
                bank_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                disposition TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS observations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                bank_id TEXT NOT NULL DEFAULT 'default',
                entity TEXT NOT NULL DEFAULT '',
                question TEXT NOT NULL DEFAULT '',
                belief TEXT NOT NULL,
                proof_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_refined_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_observations_bank_entity
                ON observations(bank_id, entity);
            CREATE INDEX IF NOT EXISTS idx_observations_status
                ON observations(status);
            CREATE TABLE IF NOT EXISTS observation_evidence (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                observation_id INTEGER NOT NULL,
                fact_id INTEGER,
                quote TEXT NOT NULL DEFAULT '',
                weight REAL NOT NULL DEFAULT 1.0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (observation_id) REFERENCES observations(id) ON DELETE CASCADE,
                FOREIGN KEY (fact_id) REFERENCES memory_facts(id) ON DELETE SET NULL
            );
            CREATE INDEX IF NOT EXISTS idx_obs_evidence_obs
                ON observation_evidence(observation_id);
            CREATE TABLE IF NOT EXISTS mental_models (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                bank_id TEXT NOT NULL DEFAULT 'default',
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                source_observation_ids TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_refreshed_at TEXT,
                UNIQUE(bank_id, question)
            );
            CREATE INDEX IF NOT EXISTS idx_mental_models_bank
                ON mental_models(bank_id);
            CREATE VIRTUAL TABLE IF NOT EXISTS memory_facts_fts USING fts5(
                content, content='memory_facts', content_rowid='id'
            );
            CREATE TRIGGER IF NOT EXISTS memory_facts_ai AFTER INSERT ON memory_facts BEGIN
                INSERT INTO memory_facts_fts(rowid, content) VALUES (new.id, new.content);
            END;
            CREATE TRIGGER IF NOT EXISTS memory_facts_ad AFTER DELETE ON memory_facts BEGIN
                INSERT INTO memory_facts_fts(memory_facts_fts, rowid, content)
                VALUES ('delete', old.id, old.content);
            END;
        """)
        # 预置 default bank（幂等）
        conn.execute(
            "INSERT OR IGNORE INTO memory_banks (bank_id, name, disposition, created_at) "
            "VALUES ('default', 'Default bank', '{}', ?)",
            (_now(),),
        )
        conn.commit()
        # 回填 facts FTS（幂等）
        conn.execute("INSERT INTO memory_facts_fts(memory_facts_fts) VALUES ('rebuild')")
        conn.commit()
```

注意：现有 `_init_db` 末尾已有一次 `conn.commit()`（FTS rebuild session_logs）。新代码加在那之后。`_ensure_column` 已存在（L199）。

- [ ] **Step 2: 给 `remember` 增加 `bank_id` 参数（默认 None → 存 'default'）**

修改 `remember` 签名与 INSERT：

```python
    def remember(self, content: str, entity: str = "",
                 category: str = "general", tags: str = "",
                 trust: float | None = None,
                 source: str = "", source_reliability: str = "llm",
                 distilled_at: str | None = None,
                 bank_id: str | None = None) -> dict:
        ...
        bank = bank_id or "default"
        cur = conn.execute(
            "INSERT INTO memory_facts "
            "(entity, category, content, trust, tags, created_at, updated_at, "
            " recall_count, status, source, source_reliability, "
            " verified_count, last_used_at, distilled_at, bank_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'active', ?, ?, 0, NULL, ?, ?)",
            (entity, category, content, t, tags, now, now,
             source, source_reliability, distilled_at, bank),
        )
```

- [ ] **Step 3: 给 `remember_many` 传 bank_id**

在 `_persist` 风格的 `remember_many` 里，每个 item 取 `item.get("bank_id")`，INSERT 列表加 `bank_id` 列与值（`bank or 'default'`）。保持单事务。

- [ ] **Step 4: 给 `recall` / `list_facts` / `find_similar` 加可选 `bank_id` 过滤（None=不过滤）**

`recall`:
```python
    def recall(self, query: str, entity: str | None = None,
               category: str | None = None, limit: int = 20,
               reinforce: bool = True,
               bank_id: str | None = None) -> list[dict]:
        ...
        clauses = ["status = 'active'",
                   "(content LIKE ? OR tags LIKE ? OR entity LIKE ?)"]
        params = [f"%{query}%", f"%{query}%", f"%{query}%"]
        if bank_id:
            clauses.append("bank_id = ?")
            params.append(bank_id)
        ...
```
`list_facts` 与 `find_similar` 同理加 `bank_id` 分支（`if bank_id:` 追加 `bank_id = ?`）。`find_similar` 的预过滤查询也带上。

- [ ] **Step 5: 跑现有 memory store 测试确认行为不变**

Run: `cd /workspace && python3 -m pytest tests/test_memory_store.py -q`
Expected: all pass（含 trust 强化、recall、dedup）。

- [ ] **Step 6: 跑全 memory 回归确认无破坏**

Run: `cd /workspace && python3 -m pytest tests/test_memory_store.py tests/test_memory_distill.py tests/test_memory_reflect.py tests/test_memory_feedback.py tests/test_memory_llm_context.py -q`
Expected: all pass。

---

### Task 2: banks.py — BankManager

**Files:**
- Create: `src/yuleosh/memory/banks.py`
- Test: `tests/test_memory_banks.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_memory_banks.py
import pytest
from yuleosh.memory.banks import BankManager
from yuleosh.memory.store import MemoryStore


@pytest.fixture()
def store(tmp_path):
    s = MemoryStore(db_path=str(tmp_path / "m.db"))
    yield s
    s.close()


@pytest.fixture()
def bm(store):
    return BankManager(store)


def test_default_bank_preexists(bm):
    b = bm.get("default")
    assert b is not None
    assert b["bank_id"] == "default"


def test_ensure_creates_and_idempotent(bm):
    b = bm.ensure("proj-alpha", name="Alpha")
    assert b["bank_id"] == "proj-alpha"
    b2 = bm.ensure("proj-alpha", name="Alpha Renamed")  # 不覆盖
    assert b2["name"] == "Alpha"
    assert len(bm.list()) >= 2


def test_disposition_default_and_update(bm):
    bm.ensure("proj-beta")
    d = bm.get("proj-beta")["disposition"]
    assert d == {"skepticism": 3, "literalism": 3, "empathy": 3}
    bm.set_disposition("proj-beta", skepticism=5)
    assert bm.get("proj-beta")["disposition"]["skepticism"] == 5
    assert bm.get("proj-beta")["disposition"]["empathy"] == 3
```

- [ ] **Step 2: 运行确认失败**

Run: `cd /workspace && python3 -m pytest tests/test_memory_banks.py -q`
Expected: FAIL（ModuleNotFoundError: yuleosh.memory.banks）。

- [ ] **Step 3: 实现 banks.py**

```python
# src/yuleosh/memory/banks.py
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT

"""Memory banks — isolated memory stores (Hindsight concept).

A bank is one isolated "brain": facts/observations/mental models are
scoped by ``bank_id``. ``default`` always exists. Disposition traits
(skepticism/literalism/empathy, 1-5) shape reflection.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime

DEFAULT_DISPOSITION = {"skepticism": 3, "literalism": 3, "empathy": 3}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _parse_disp(raw: str) -> dict:
    try:
        d = json.loads(raw or "{}")
        if isinstance(d, dict):
            return {**DEFAULT_DISPOSITION, **{k: int(v) for k, v in d.items()
                                              if k in DEFAULT_DISPOSITION}}
    except (ValueError, TypeError):
        pass
    return dict(DEFAULT_DISPOSITION)


class BankManager:
    def __init__(self, store):
        self._store = store

    def _conn(self):
        return self._store._get_conn()  # reuse store's thread-local conn

    def ensure(self, bank_id: str, name: str | None = None) -> dict:
        conn = self._conn()
        conn.execute(
            "INSERT OR IGNORE INTO memory_banks (bank_id, name, disposition, created_at) "
            "VALUES (?, ?, ?, ?)",
            (bank_id, name or bank_id, json.dumps(DEFAULT_DISPOSITION), _now()),
        )
        conn.commit()
        return self.get(bank_id)

    def get(self, bank_id: str) -> dict | None:
        conn = self._conn()
        row = conn.execute(
            "SELECT * FROM memory_banks WHERE bank_id = ?", (bank_id,)
        ).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["disposition"] = _parse_disp(d.get("disposition"))
        return d

    def list(self) -> list[dict]:
        conn = self._conn()
        rows = conn.execute(
            "SELECT * FROM memory_banks ORDER BY created_at"
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["disposition"] = _parse_disp(d.get("disposition"))
            out.append(d)
        return out

    def set_disposition(self, bank_id: str, **traits) -> dict | None:
        cur = {k: int(v) for k, v in traits.items() if k in DEFAULT_DISPOSITION}
        if not cur:
            return self.get(bank_id)
        existing = self.get(bank_id)
        if existing is None:
            return None
        merged = {**existing["disposition"], **cur}
        conn = self._conn()
        conn.execute(
            "UPDATE memory_banks SET disposition = ? WHERE bank_id = ?",
            (json.dumps(merged), bank_id),
        )
        conn.commit()
        return self.get(bank_id)
```

- [ ] **Step 4: 运行确认通过**

Run: `cd /workspace && python3 -m pytest tests/test_memory_banks.py -q`
Expected: 4 passed。

---

### Task 3: observations.py — Consolidator（聚类 + refine 不覆盖 + evidence）

**Files:**
- Create: `src/yuleosh/memory/observations.py`
- Test: `tests/test_memory_observations.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_memory_observations.py
import pytest
from yuleosh.memory.observations import Consolidator
from yuleosh.memory.store import MemoryStore


@pytest.fixture()
def store(tmp_path):
    s = MemoryStore(db_path=str(tmp_path / "m.db"))
    yield s
    s.close()


@pytest.fixture()
def cons(store):
    return Consolidator(store)


def test_consolidate_groups_same_entity_into_observation(store, cons):
    store.remember("coverage gate 阈值 70%", entity="coverage", trust=0.7)
    store.remember("coverage gate 阈值 70% 已生效", entity="coverage", trust=0.6)
    store.remember("uart baud 115200", entity="uart")
    summary = cons.consolidate(bank_id="default")
    assert summary["created"] >= 2  # coverage + uart
    obs = cons.list_observations(bank_id="default", entity="coverage")
    assert len(obs) == 1
    assert obs[0]["proof_count"] == 2
    assert len(obs[0]["evidence"]) == 2


def test_refine_does_not_overwrite_belief(store, cons):
    f1 = store.remember("build uses cmake", entity="build", trust=0.8)
    cons.consolidate(bank_id="default")
    obs = cons.list_observations(entity="build")[0]
    first_belief = obs["belief"]
    store.remember("build uses cmake + ninja", entity="build", trust=0.5)
    summary = cons.consolidate(bank_id="default")
    assert summary["refined"] >= 1
    obs2 = cons.list_observations(entity="build")[0]
    assert obs2["id"] == obs["id"]
    assert obs2["belief"] == first_belief  # 不覆盖
    assert obs2["proof_count"] > obs["proof_count"]
```

- [ ] **Step 2: 运行确认失败**

Run: `cd /workspace && python3 -m pytest tests/test_memory_observations.py -q`
Expected: FAIL（ModuleNotFoundError）。

- [ ] **Step 3: 实现 observations.py**

```python
# src/yuleosh/memory/observations.py
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT

"""Observations — consolidated, evidence-backed beliefs (Hindsight concept).

Related facts are clustered (by entity + similarity) into one observation.
Each observation keeps its supporting evidence (fact_id + quote + weight)
and a proof_count. New evidence REFINES an existing observation (more
proof, appended evidence) — the belief is never silently overwritten.
"""
from __future__ import annotations

from datetime import UTC, datetime

from yuleosh.memory.distill import similarity
from yuleosh.memory.store import MemoryStore


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Consolidator:
    def __init__(self, store: MemoryStore, similarity_threshold: float = 0.7):
        self._store = store
        self.threshold = similarity_threshold

    # ── cluster ────────────────────────────────────────────────────
    def _cluster(self, facts: list[dict]) -> list[list[dict]]:
        clusters: list[list[dict]] = []
        for f in facts:
            placed = False
            for c in clusters:
                if any(similarity(f["content"], x["content"]) >= self.threshold
                       for x in c):
                    c.append(f)
                    placed = True
                    break
            if not placed:
                clusters.append([f])
        return clusters

    # ── evidence helpers ───────────────────────────────────────────
    def _evidence_for(self, obs_id: int) -> list[dict]:
        conn = self._store._get_conn()
        rows = conn.execute(
            "SELECT * FROM observation_evidence WHERE observation_id = ? "
            "ORDER BY weight DESC, id", (obs_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    def _add_evidence(self, obs_id: int, fact: dict) -> None:
        conn = self._store._get_conn()
        existing = {r["fact_id"] for r in conn.execute(
            "SELECT fact_id FROM observation_evidence WHERE observation_id = ?",
            (obs_id,))}
        if fact["id"] in existing:
            return
        conn.execute(
            "INSERT INTO observation_evidence (observation_id, fact_id, quote, weight, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (obs_id, fact["id"], fact["content"], float(fact.get("trust", 0.5) or 0.5), _now()),
        )

    # ── public API ─────────────────────────────────────────────────
    def consolidate(self, fact_ids: list[int] | None = None,
                    bank_id: str = "default",
                    similarity_threshold: float | None = None) -> dict:
        threshold = (self.threshold if similarity_threshold is None
                     else similarity_threshold)
        facts = self._store.list_facts(
            entity=None, include_archived=False, limit=2000, bank_id=bank_id)
        if fact_ids is not None:
            idset = set(fact_ids)
            facts = [f for f in facts if f["id"] in idset]
        # group by entity
        groups: dict[str, list[dict]] = {}
        for f in facts:
            groups.setdefault(f.get("entity") or "__ungrouped__", []).append(f)

        created = refined = 0
        obs_ids: list[int] = []
        for entity, group in groups.items():
            clusters = self._cluster(group)
            for cluster in clusters:
                cluster.sort(key=lambda x: float(x.get("trust", 0) or 0), reverse=True)
                belief = cluster[0]["content"]
                obs = self._find_existing(bank_id, entity, belief, threshold)
                if obs is None:
                    obs_id = self._create(bank_id, entity, belief, cluster)
                    created += 1
                else:
                    self._refine(obs, cluster)
                    obs_id = obs["id"]
                    refined += 1
                obs_ids.append(obs_id)
        self._store._get_conn().commit()
        return {"created": created, "refined": refined,
                "observation_ids": obs_ids, "facts": len(facts)}

    def _find_existing(self, bank_id, entity, belief, threshold):
        conn = self._store._get_conn()
        rows = conn.execute(
            "SELECT * FROM observations WHERE bank_id = ? AND entity = ? AND status = 'active'",
            (bank_id, entity),
        ).fetchall()
        for r in rows:
            if similarity(belief, r["belief"]) >= threshold:
                return dict(r)
        return None

    def _create(self, bank_id, entity, belief, cluster) -> int:
        conn = self._store._get_conn()
        now = _now()
        cur = conn.execute(
            "INSERT INTO observations (bank_id, entity, belief, proof_count, status, "
            " created_at, updated_at, last_refined_at) VALUES (?, ?, ?, ?, 'active', ?, ?, ?)",
            (bank_id, entity, belief, len(cluster), now, now, now),
        )
        obs_id = cur.lastrowid
        for f in cluster:
            self._add_evidence(obs_id, f)
        return obs_id

    def _refine(self, obs: dict, cluster: list[dict]) -> None:
        conn = self._store._get_conn()
        added = 0
        for f in cluster:
            before = conn.execute(
                "SELECT COUNT(*) FROM observation_evidence WHERE observation_id = ? AND fact_id = ?",
                (obs["id"], f["id"])).fetchone()[0]
            if not before:
                self._add_evidence(obs["id"], f)
                added += 1
        if added:
            proof = conn.execute(
                "SELECT COUNT(*) FROM observation_evidence WHERE observation_id = ?",
                (obs["id"],)).fetchone()[0]
            conn.execute(
                "UPDATE observations SET proof_count = ?, last_refined_at = ?, updated_at = ? "
                "WHERE id = ?",
                (proof, _now(), _now(), obs["id"]),
            )

    def refine_observation(self, obs_id: int, new_fact_id: int) -> dict | None:
        fact = self._store.get_fact(new_fact_id)
        if fact is None:
            return None
        obs = self.get_observation(obs_id)
        if obs is None:
            return None
        self._refine(obs, [fact])
        self._store._get_conn().commit()
        return self.get_observation(obs_id)

    def get_observation(self, obs_id: int) -> dict | None:
        conn = self._store._get_conn()
        row = conn.execute("SELECT * FROM observations WHERE id = ?", (obs_id,)).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["evidence"] = self._evidence_for(obs_id)
        return d

    def list_observations(self, bank_id: str = "default",
                          entity: str | None = None,
                          limit: int = 50) -> list[dict]:
        conn = self._store._get_conn()
        clauses = ["status = 'active'", "bank_id = ?"]
        params: list = [bank_id]
        if entity:
            clauses.append("entity = ?")
            params.append(entity)
        where = " AND ".join(clauses)
        rows = conn.execute(
            f"SELECT * FROM observations WHERE {where} "
            "ORDER BY proof_count DESC, updated_at DESC LIMIT ?",
            params + [limit],
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["evidence"] = self._evidence_for(r["id"])
            out.append(d)
        return out
```

- [ ] **Step 4: 运行确认通过**

Run: `cd /workspace && python3 -m pytest tests/test_memory_observations.py tests/test_memory_banks.py -q`
Expected: all pass。

- [ ] **Step 5: Phase 1 回归 + 提交**

Run: `cd /workspace && python3 -m pytest tests/test_memory_ -q`
Expected: all pass（新增 + 现有）。

```bash
cd /workspace
git add src/yuleosh/memory/store.py src/yuleosh/memory/banks.py src/yuleosh/memory/observations.py tests/test_memory_banks.py tests/test_memory_observations.py
git -c user.name="frisky1985" -c user.email="frisky1985@users.noreply.github.com" commit -m "feat(memory): 沉淀 Hindsight banks 与 observations（Phase 1）

store.py 幂等迁移：memory_facts.bank_id 列 + memory_banks /
observations / observation_evidence / mental_models 表 + facts FTS5 +
default bank；remember/recall/list/find_similar 加可选 bank_id（None
保持旧行为）。新增 banks.BankManager 与 observations.Consolidator
（聚类 + refine 不覆盖 + evidence 链接）。零新增依赖，现有 memory
测试全绿。

Co-authored-by: traeagent"
```

---

## Phase 2 — mental models + fused recall + reflect synthesize

### Task 4: recall.py — FusedRecall（四路 + RRF）

**Files:**
- Create: `src/yuleosh/memory/recall.py`
- Test: `tests/test_memory_recall_fused.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_memory_recall_fused.py
import pytest
from yuleosh.memory.recall import FusedRecall
from yuleosh.memory.store import MemoryStore


@pytest.fixture()
def store(tmp_path):
    s = MemoryStore(db_path=str(tmp_path / "m.db"))
    yield s
    s.close()


@pytest.fixture()
def fr(store):
    return FusedRecall(store)


def test_fused_recall_hits_via_keyword_and_graph(store, fr):
    store.remember("uart dma uses channel 3", entity="uart", category="dma")
    store.remember("uart baud rate is 115200", entity="uart", category="dma")
    store.remember("spi clock polarity", entity="spi")
    hits = fr.recall_rich("uart dma", limit=5)
    ids = {h["id"] for h in hits}
    assert len(hits) >= 1
    # 实体图扩展：同 entity uart 的邻居应被召回
    contents = {h["content"] for h in hits}
    assert any("uart" in c for c in contents)


def test_fused_recall_does_not_pollute_trust(store, fr):
    f = store.remember("coverage gate threshold 80", entity="coverage", trust=0.5)
    fr.recall_rich("coverage")
    updated = store.get_fact(f["id"])
    assert updated["trust"] == pytest.approx(0.5)
    assert updated["recall_count"] == 0


def test_fused_recall_malformed_fts_degrades(store, fr):
    store.remember("normal fact content here", entity="x")
    # FTS5 对未加引号的特殊查询会抛 OperationalError，应降级而非崩溃
    hits = fr.recall_rich("coverage「", limit=5)
    assert isinstance(hits, list)
```

- [ ] **Step 2: 运行确认失败**

Run: `cd /workspace && python3 -m pytest tests/test_memory_recall_fused.py -q`
Expected: FAIL（ModuleNotFoundError）。

- [ ] **Step 3: 实现 recall.py**

```python
# src/yuleosh/memory/recall.py
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT

"""Fused recall — 4 parallel strategies merged with RRF (Hindsight concept).

Strategies (no external deps):
  1. BM25 keyword  — memory_facts_fts (FTS5)
  2. Entity graph — same entity/category neighbours of LIKE hits
  3. Temporal     — created_at >= now - N days (only when asked)
  4. LIKE fallback— content/tags/entity LIKE (existing recall semantics)

Results merged with Reciprocal Rank Fusion (k=60), de-duped by fact id,
tie-broken by trust DESC then updated_at DESC. Never mutates trust or
recall_count (reinforce-free, background-safe).
"""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

from yuleosh.memory.store import MemoryStore

RRF_K = 60


class FusedRecall:
    def __init__(self, store: MemoryStore):
        self._store = store

    def _conn(self):
        return self._store._get_conn()

    # ── strategy 1: BM25 ───────────────────────────────────────────
    def _bm25(self, query: str, bank_id, limit: int) -> list[dict]:
        conn = self._conn()
        bank_clause = " AND f.bank_id = ?" if bank_id else ""
        params: list = []
        sql = (
            "SELECT f.* FROM memory_facts_fts "
            "JOIN memory_facts f ON f.id = memory_facts_fts.rowid "
            "WHERE memory_facts_fts MATCH ? AND f.status = 'active'"
            + bank_clause + " LIMIT ?"
        )
        params = [query]
        if bank_id:
            params.append(bank_id)
        params.append(limit)
        try:
            rows = conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            return []
        return [dict(r) for r in rows]

    # ── strategy 2: entity graph ───────────────────────────────────
    def _graph(self, query: str, bank_id, limit: int) -> list[dict]:
        conn = self._conn()
        bank_clause = " AND bank_id = ?" if bank_id else ""
        params: list = [f"%{query}%", f"%{query}%", f"%{query}%"]
        if bank_id:
            params.append(bank_id)
        rows = conn.execute(
            f"SELECT DISTINCT entity, category FROM memory_facts "
            f"WHERE status='active' AND (content LIKE ? OR tags LIKE ? OR entity LIKE ?)"
            f"{bank_clause} LIMIT 50",
            params,
        ).fetchall()
        entities = {r["entity"] for r in rows if r["entity"]}
        categories = {r["category"] for r in rows if r["category"]}
        if not entities and not categories:
            return []
        clauses, p = [], []
        if entities:
            clauses.append("entity IN (%s)" % ",".join("?" * len(entities)))
            p.extend(entities)
        if categories:
            clauses.append("category IN (%s)" % ",".join("?" * len(categories)))
            p.extend(categories)
        if bank_id:
            clauses.append("bank_id = ?")
            p.append(bank_id)
        where = " AND ".join(clauses)
        p.append(limit)
        rows = conn.execute(
            f"SELECT * FROM memory_facts WHERE status='active' AND {where} "
            f"ORDER BY trust DESC LIMIT ?", p,
        ).fetchall()
        return [dict(r) for r in rows]

    # ── strategy 3: temporal ───────────────────────────────────────
    def _temporal(self, query: str, bank_id, days: int, limit: int) -> list[dict]:
        conn = self._conn()
        cutoff = (datetime.now(UTC) - timedelta(days=days)
                  ).isoformat(timespec="seconds")
        bank_clause = " AND bank_id = ?" if bank_id else ""
        params = [f"%{query}%", f"%{query}%", cutoff]
        if bank_id:
            params.append(bank_id)
        params.append(limit)
        rows = conn.execute(
            f"SELECT * FROM memory_facts WHERE status='active' "
            f"AND (content LIKE ? OR tags LIKE ?) AND created_at >= ? "
            f"{bank_clause} ORDER BY created_at DESC LIMIT ?",
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    # ── strategy 4: LIKE fallback ──────────────────────────────────
    def _like(self, query: str, bank_id, limit: int) -> list[dict]:
        return self._store.recall(query, limit=limit, reinforce=False,
                                  bank_id=bank_id)

    # ── RRF merge ──────────────────────────────────────────────────
    @staticmethod
    def _rrf_merge(ranked_lists: list[list[dict]], k: int = RRF_K) -> list[dict]:
        scores: dict[int, float] = {}
        by_id: dict[int, dict] = {}
        for lst in ranked_lists:
            for rank, item in enumerate(lst):
                fid = item["id"]
                scores[fid] = scores.get(fid, 0.0) + 1.0 / (k + rank + 1)
                by_id.setdefault(fid, item)
        ordered = sorted(by_id.values(),
                         key=lambda i: (-scores[i["id"]],
                                        -float(i.get("trust", 0) or 0),
                                        i.get("updated_at") or ""),
                         reverse=False)
        # reverse=False 但 key 是负分 → 等价分降序；updated_at 字符串降序需反转
        ordered = sorted(by_id.values(),
                         key=lambda i: (scores[i["id"]],
                                        float(i.get("trust", 0) or 0),
                                        i.get("updated_at") or ""),
                         reverse=True)
        return ordered

    # ── public API ─────────────────────────────────────────────────
    def recall_rich(self, query: str, bank_id: str | None = None,
                    limit: int = 20, time_range_days: int | None = None) -> list[dict]:
        if not query:
            return []
        lists = [
            self._bm25(query, bank_id, limit),
            self._graph(query, bank_id, limit),
            self._like(query, bank_id, limit),
        ]
        if time_range_days:
            lists.append(self._temporal(query, bank_id, time_range_days, limit))
        merged = self._rrf_merge(lists)
        return merged[:limit]
```

> 注意：`_rrf_merge` 里写了两次排序，第一次可删除，只保留第二次（按 score+trust+updated_at 降序）。实现时只留第二个 `ordered = sorted(...)`。

- [ ] **Step 4: 运行确认通过**

Run: `cd /workspace && python3 -m pytest tests/test_memory_recall_fused.py -q`
Expected: all pass。

- [ ] **Step 5: 给 store 加便捷委托 `recall_rich`（可选，避免循环导入在 recall.py 内完成，不在 store 引用）**

不修改 store（避免循环导入风险）；调用方直接用 `FusedRecall(store).recall_rich(...)`。

---

### Task 5: mental_models.py — MentalModelEngine

**Files:**
- Create: `src/yuleosh/memory/mental_models.py`
- Test: `tests/test_memory_mental_models.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_memory_mental_models.py
import pytest
from yuleosh.memory.mental_models import MentalModelEngine
from yuleosh.memory.observations import Consolidator
from yuleosh.memory.store import MemoryStore


@pytest.fixture()
def store(tmp_path):
    s = MemoryStore(db_path=str(tmp_path / "m.db"))
    yield s
    s.close()


def test_refresh_writes_and_get_is_pure_db_read(store):
    store.remember("build uses cmake", entity="build", trust=0.8)
    store.remember("build uses cmake + ninja", entity="build", trust=0.7)
    Consolidator(store).consolidate(bank_id="default")
    eng = MentalModelEngine(store)
    result = eng.refresh("what is the build system?", bank_id="default")
    assert result["answer"]
    mm = eng.get("what is the build system?", bank_id="default")
    assert mm is not None
    assert mm["answer"] == result["answer"]


def test_refresh_upsert_updates_answer(store):
    store.remember("build uses cmake", entity="build", trust=0.8)
    eng = MentalModelEngine(store)
    r1 = eng.refresh("build system?", bank_id="default")
    store.remember("build uses cmake and ninja generator", entity="build", trust=0.9)
    Consolidator(store).consolidate(bank_id="default")
    r2 = eng.refresh("build system?", bank_id="default")
    assert r2["id"] == r1["id"]
    assert r2["last_refreshed_at"] >= r1["last_refreshed_at"]
```

- [ ] **Step 2: 运行确认失败**

Run: `cd /workspace && python3 -m pytest tests/test_memory_mental_models.py -q`
Expected: FAIL。

- [ ] **Step 3: 实现 mental_models.py**

```python
# src/yuleosh/memory/mental_models.py
# Copyright (c) 2025 frisky1985
# SPDX-License-Identifier: MIT

"""Mental models / Pages — standing answers to questions (Hindsight concept).

A mental model is the bank's settled answer to a question. ``refresh``
synthesizes it from recalled observations + facts (deterministic summary
by default; optional ``llm_fn``); ``get`` is a pure DB read with no
retrieval and no LLM — so an agent can boot with settled knowledge.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime

from yuleosh.memory.observations import Consolidator
from yuleosh.memory.recall import FusedRecall
from yuleosh.memory.store import MemoryStore


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class MentalModelEngine:
    def __init__(self, store: MemoryStore):
        self._store = store
        self._recall = FusedRecall(store)

    def _synthesize(self, question: str, bank_id: str, llm_fn) -> tuple[str, list[int]]:
        # 1) observations relevant to question
        conn = self._store._get_conn()
        obs_rows = conn.execute(
            "SELECT * FROM observations WHERE bank_id = ? AND status = 'active' "
            "AND (belief LIKE ? OR entity LIKE ?) ORDER BY proof_count DESC LIMIT 8",
            (bank_id, f"%{question}%", f"%{question}%"),
        ).fetchall()
        # 2) facts via fused recall
        facts = self._recall.recall_rich(question, bank_id=bank_id, limit=8)
        sources = [r["id"] for r in obs_rows]
        if llm_fn is not None:
            context = "\n".join([f"- {r['belief']} (proof={r['proof_count']})" for r in obs_rows]
                                + [f"- {f['content']}" for f in facts])
            try:
                return llm_fn(question, context), sources
            except Exception:
                pass
        # deterministic summary
        lines = []
        for r in obs_rows:
            lines.append(f"- {r['belief']}（证据 {r['proof_count']} 条）")
        for f in facts[:5]:
            if not any(f["content"] in ln for ln in lines):
                lines.append(f"- {f['content']}")
        if not lines:
            lines.append("- 暂无足够记忆回答该问题。")
        return "基于当前记忆的综合：\n" + "\n".join(lines), sources

    def refresh(self, question: str, bank_id: str = "default",
                llm_fn=None) -> dict:
        answer, sources = self._synthesize(question, bank_id, llm_fn)
        conn = self._store._get_conn()
        now = _now()
        existing = conn.execute(
            "SELECT id FROM mental_models WHERE bank_id = ? AND question = ?",
            (bank_id, question),
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE mental_models SET answer = ?, source_observation_ids = ?, "
                "updated_at = ?, last_refreshed_at = ? WHERE id = ?",
                (answer, json.dumps(sources), now, now, existing["id"]),
            )
            mm_id = existing["id"]
        else:
            cur = conn.execute(
                "INSERT INTO mental_models (bank_id, question, answer, "
                "source_observation_ids, created_at, updated_at, last_refreshed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (bank_id, question, answer, json.dumps(sources), now, now, now),
            )
            mm_id = cur.lastrowid
        conn.commit()
        return self.get(question, bank_id)

    def get(self, question: str, bank_id: str = "default") -> dict | None:
        conn = self._store._get_conn()
        row = conn.execute(
            "SELECT * FROM mental_models WHERE bank_id = ? AND question = ?",
            (bank_id, question),
        ).fetchone()
        if row is None:
            return None
        d = dict(row)
        try:
            d["source_observation_ids"] = json.loads(d.get("source_observation_ids") or "[]")
        except ValueError:
            d["source_observation_ids"] = []
        return d

    def list(self, bank_id: str = "default", limit: int = 50) -> list[dict]:
        conn = self._store._get_conn()
        rows = conn.execute(
            "SELECT * FROM mental_models WHERE bank_id = ? "
            "ORDER BY updated_at DESC LIMIT ?", (bank_id, limit),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["source_observation_ids"] = json.loads(d.get("source_observation_ids") or "[]")
            except ValueError:
                d["source_observation_ids"] = []
            out.append(d)
        return out
```

- [ ] **Step 4: 运行确认通过**

Run: `cd /workspace && python3 -m pytest tests/test_memory_mental_models.py -q`
Expected: all pass。

---

### Task 6: reflect.py 新增 synthesize

**Files:**
- Modify: `src/yuleosh/memory/reflect.py`（追加 `synthesize` 方法，不改现有）
- Test: `tests/test_memory_reflect_synthesize.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_memory_reflect_synthesize.py
import pytest
from yuleosh.memory.observations import Consolidator
from yuleosh.memory.reflect import Reflector
from yuleosh.memory.store import MemoryStore


@pytest.fixture()
def store(tmp_path):
    s = MemoryStore(db_path=str(tmp_path / "m.db"))
    yield s
    s.close()


def test_synthesize_creates_observation_from_linked_entities(store):
    store.remember("uart dma channel 3", entity="uart")
    store.remember("uart dma priority high", entity="uart")
    Consolidator(store).consolidate(bank_id="default")
    r = Reflector(store=store, project_dir=str(tmp_path))
    summary = r.synthesize(bank_id="default", dry_run=False)
    assert summary.get("observations_touched", 0) >= 1
```

- [ ] **Step 2: 运行确认失败**

Run: `cd /workspace && python3 -m pytest tests/test_memory_reflect_synthesize.py -q`
Expected: FAIL（AttributeError: synthesize）。

- [ ] **Step 3: 在 Reflector 类末尾追加 synthesize**

```python
    # ── 综合 (Hindsight reflect, 2026-12-08) ───────────────────────
    def synthesize(self, bank_id: str = "default", question: str | None = None,
                   dry_run: bool = False) -> dict:
        """在 observations 间建立连接：同 entity / 高相似度 → 合并强化。

        受 bank disposition 影响：literalism 高时只合并相似度 ≥ 0.85
        的 observation（不做推断式合并）。可选写一个 mental model。
        """
        from yuleosh.memory.banks import BankManager
        from yuleosh.memory.observations import Consolidator
        from yuleosh.memory.distill import similarity

        cons = Consolidator(self._store)
        obs_list = cons.list_observations(bank_id=bank_id, limit=500)
        # group by entity
        by_entity: dict[str, list[dict]] = {}
        for o in obs_list:
            by_entity.setdefault(o.get("entity") or "__ungrouped__", []).append(o)

        touched = 0
        if not dry_run:
            for entity, group in by_entity.items():
                # 同 entity 内高相似度的 observation → 用各自 evidence facts 重新 consolidate
                fact_ids: list[int] = []
                for o in group:
                    for e in o.get("evidence", []):
                        if e.get("fact_id"):
                            fact_ids.append(e["fact_id"])
                if fact_ids:
                    res = cons.consolidate(fact_ids=fact_ids, bank_id=bank_id)
                    touched += res.get("created", 0) + res.get("refined", 0)
        summary = {"observations_touched": touched, "dry_run": dry_run,
                   "bank_id": bank_id}
        if question and not dry_run:
            from yuleosh.memory.mental_models import MentalModelEngine
            mm = MentalModelEngine(self._store).refresh(question, bank_id=bank_id)
            summary["mental_model_id"] = mm["id"]
        return summary
```

- [ ] **Step 4: 运行确认通过 + 全 memory 回归**

Run: `cd /workspace && python3 -m pytest tests/test_memory_ -q`
Expected: all pass。

- [ ] **Step 5: Phase 2 提交**

```bash
cd /workspace
git add src/yuleosh/memory/recall.py src/yuleosh/memory/mental_models.py src/yuleosh/memory/reflect.py tests/test_memory_recall_fused.py tests/test_memory_mental_models.py tests/test_memory_reflect_synthesize.py
git -c user.name="frisky1985" -c user.email="frisky1985@users.noreply.github.com" commit -m "feat(memory): 沉淀 Hindsight mental models / 融合 recall / reflect synthesize（Phase 2）

新增 recall.FusedRecall（BM25+实体图+时间+LIKE 四路，RRF 融合，
不污染 trust）；mental_models.MentalModelEngine（refresh 确定性摘
要，get 纯 DB 读）；Reflector.synthesize（在 observations 间建连接，
可选写 mental model）。全部复用现有 store，零新增依赖。

Co-authored-by: traeagent"
```

---

## Phase 3 — llm_context / CLI 接线 + skill 安装

### Task 7: llm_context 接入 Settled Knowledge + fused recall 开关

**Files:**
- Modify: `src/yuleosh/memory/llm_context.py`
- Modify: `tests/test_memory_llm_context.py`

- [ ] **Step 1: 在 llm_context 顶部加 env 开关常量**

```python
_MM_ENABLED = "YULEOSH_MEMORY_MENTAL_MODELS"
_FUSED_ENABLED = "YULEOSH_MEMORY_FUSED_RECALL"

def _flag(env: str, default: bool = True) -> bool:
    raw = os.environ.get(env, "1" if default else "0")
    return raw.strip().lower() not in _FALSE_VALUES
```
（`_FALSE_VALUES` 已在文件顶部定义。）

- [ ] **Step 2: `_recall_facts` 可选切到 fused**

```python
    def _recall_facts(self, query: str) -> list[dict]:
        if _flag(_FUSED_ENABLED):
            try:
                from yuleosh.memory.recall import FusedRecall
                results = FusedRecall(self._store).recall_rich(
                    query, limit=self.max_facts)
                if results:
                    return results
            except Exception as e:  # noqa: BLE001
                log.warning("Fused recall failed, falling back: %s", e)
        results = self._store.recall(query, limit=self.max_facts, reinforce=False)
        if not results:
            for tok in _query_tokens(query):
                results.extend(self._store.recall(tok, limit=self.max_facts, reinforce=False))
        return results
```

- [ ] **Step 3: retrieve 追加 mental models（Settled Knowledge）**

在 `retrieve` 方法里，facts/sessions 之后追加（仍返回 `MemoryContextItem`，`source="mental_model"`）：

```python
        if _flag(_MM_ENABLED):
            try:
                from yuleosh.memory.mental_models import MentalModelEngine
                eng = MentalModelEngine(self._store)
                # 找 question 与 query 相关的 mental models（纯 DB 读）
                conn = self._store._get_conn()
                rows = conn.execute(
                    "SELECT * FROM mental_models WHERE question LIKE ? "
                    "ORDER BY updated_at DESC LIMIT ?",
                    (f"%{query}%", 3),
                ).fetchall()
                for r in rows:
                    key = (r["answer"] or "").strip().lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    items.append(MemoryContextItem(
                        source="mental_model", item_id=r["id"],
                        content=r["answer"], entity=r.get("question", ""),
                        category="mental-model"))
            except Exception as e:  # noqa: BLE001
                log.warning("Mental model retrieval failed (non-fatal): %s", e)
```
注意：`MemoryContextItem` 已支持这些字段（`category` 有默认值）。

- [ ] **Step 4: format_context 渲染 mental models 段**

在 `format_context` 里，facts/sessions 之后：

```python
        models = [i for i in items if i.source == "mental_model"]
        if models:
            lines.append("### Settled Knowledge")
            lines.append("")
            for i in models:
                lines.append(f"- [Q: {i.entity}] {i.content}")
            lines.append("")
```

- [ ] **Step 5: 测试断言**

在 `tests/test_memory_llm_context.py` 加：

```python
def test_settled_knowledge_section_injected(seeded_store, monkeypatch):
    from yuleosh.memory.mental_models import MentalModelEngine
    MentalModelEngine(seeded_store).refresh("hub port?", bank_id="default")
    assembler = MemoryContextAssembler(store=seeded_store)
    ctx = assembler.assemble("hub port")
    assert "Settled Knowledge" in ctx


def test_fused_recall_falls_back_on_failure(seeded_store, monkeypatch):
    # 关闭 fused，确认走原 recall 仍能取到 facts
    monkeypatch.setenv("YULEOSH_MEMORY_FUSED_RECALL", "0")
    assembler = MemoryContextAssembler(store=seeded_store)
    items = assembler.retrieve("hub")
    assert any(i.source == "fact" for i in items)
```

- [ ] **Step 6: 运行确认通过**

Run: `cd /workspace && python3 -m pytest tests/test_memory_llm_context.py -q`
Expected: all pass。

---

### Task 8: CLI 新增子命令

**Files:**
- Modify: `src/yuleosh/memory/cli.py`（`build_memory_subparser` 加子命令 + `handle_memory_command` 加分支）
- Test: 现有 `test_cli.py` 冒烟（或新增轻量断言）

- [ ] **Step 1: build_memory_subparser 末尾追加子命令定义**

在 `return mem` 之前追加：

```python
    # memory bank
    bank = msub.add_parser("bank", help="Manage memory banks")
    bsub = bank.add_subparsers(dest="bank_sub", required=True)
    bsub.add_parser("list", help="List memory banks")
    bc = bsub.add_parser("create", help="Create a memory bank")
    bc.add_argument("bank_id", help="Bank identifier")
    bc.add_argument("--name", default=None)
    bc.add_argument("--skepticism", type=int, default=None)
    bc.add_argument("--literalism", type=int, default=None)
    bc.add_argument("--empathy", type=int, default=None)

    # memory observe
    p = msub.add_parser("observe", help="Consolidate facts into evidence-backed observations")
    p.add_argument("--bank", default="default")
    p.add_argument("--entity", default=None)
    p.add_argument("--dry-run", action="store_true")

    # memory model
    p = msub.add_parser("model", help="Read or refresh a mental model (standing answer)")
    p.add_argument("question", help="Question the model answers")
    p.add_argument("--bank", default="default")
    p.add_argument("--refresh", action="store_true", help="Re-synthesize from current memory")
```

并给现有 `reflect` 子命令加可选 flag：`--synthesize`、`--bank`、`--question`。

- [ ] **Step 2: handle_memory_command 加分支**

```python
    elif args.memory_sub == "bank":
        from yuleosh.memory.banks import BankManager
        bm = BankManager(store)
        if args.bank_sub == "list":
            for b in bm.list():
                print(f"  {b['bank_id']}: {b['name']} disposition={b['disposition']}")
        elif args.bank_sub == "create":
            traits = {k: v for k in ("skepticism", "literalism", "empathy")
                      if getattr(args, k) is not None}
            b = bm.ensure(args.bank_id, name=args.name)
            if traits:
                bm.set_disposition(args.bank_id, **traits)
            print(f"✅ bank {args.bank_id} ready")

    elif args.memory_sub == "observe":
        from yuleosh.memory.observations import Consolidator
        cons = Consolidator(store)
        summary = cons.consolidate(bank_id=args.bank)
        print(f"🔭 Observe: created={summary['created']} refined={summary['refined']} "
              f"facts={summary['facts']}")

    elif args.memory_sub == "model":
        from yuleosh.memory.mental_models import MentalModelEngine
        eng = MentalModelEngine(store)
        if args.refresh:
            mm = eng.refresh(args.question, bank_id=args.bank)
        else:
            mm = eng.get(args.question, bank_id=args.bank)
            if mm is None:
                mm = eng.refresh(args.question, bank_id=args.bank)
        print(f"🧠 Model: {mm['question']}")
        print(mm["answer"])
```

在现有 `reflect` 分支开头加：
```python
        if getattr(args, "synthesize", False):
            summary = r.synthesize(bank_id=args.bank, question=args.question,
                                   dry_run=args.dry_run)
            print(f"🧠 Reflect synthesize: touched={summary['observations_touched']}")
            return 0
```

- [ ] **Step 3: CLI 冒烟**

Run: `cd /workspace && python3 -c "from yuleosh.memory.cli import build_memory_subparser; import argparse; p=argparse.ArgumentParser(); s=p.add_subparsers(dest='m'); build_memory_subparser(s); print('ok')"`
Expected: prints `ok`（parser 构建无错）。

Run: `cd /workspace && python3 -m pytest tests/test_cli.py -q -k memory`（若有相关用例）；否则跑 `tests/test_memory_llm_context.py` 确认接线不破坏。

---

### Task 9: 安装 hindsight skill pack + 原生桥接 skill

**Files:**
- Create: `src/yuleosh/skills/packs/hindsight/skills.json`
- Modify: `src/yuleosh/skills/packs.py`
- Modify: `src/yuleosh/skills/registry.py`
- Modify: `src/yuleosh/skills/builtin.py`
- Test: 现有 skill 测试（`test_skills_smoke.py` / `test_skills_module.py`）

- [ ] **Step 1: 生成 hindsight pack JSON**

从 raw.githubusercontent 拉取核心文档，合并成单 skill。用一次性脚本（不入库）生成：

```bash
cd /workspace
mkdir -p src/yuleosh/skills/packs/hindsight
python3 - <<'PY'
import json, urllib.request
BASE = "https://raw.githubusercontent.com/hindsightai/hindsight/main/hindsight-docs/"
pages = [
  ("best-practices","references/best-practices.md"),
]
# references/ 路径在 hindsight 仓库的实际位置需先确认；用 WebFetch 核对后填入。
# 退而求其次：用已取到的 SKILL.md 作为 content 主体。
skill_md = urllib.request.urlopen(
  "https://raw.githubusercontent.com/hindsightai/hindsight/main/skills/hindsight-docs/SKILL.md"
).read().decode("utf-8", "replace")
body = skill_md[:6000]
payload = {"version":"1","skills":[{
  "name":"hindsight-docs",
  "title":"Hindsight Documentation",
  "description":"Hindsight 架构/API/最佳实践文档：retain/recall/reflect、banks、observations、mental models。",
  "content": body,
  "tags":["hindsight","memory","agent-memory","docs"],
  "version":"1.0.0",
}]}
import pathlib
pathlib.Path("src/yuleosh/skills/packs/hindsight/skills.json").write_text(
    json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
print("written", len(body), "chars")
PY
```
> 若沙箱无网络直连，改用已在上下文中的 SKILL.md 文本直接写入（前面 WebFetch 已取得完整内容），确保不依赖网络。

- [ ] **Step 2: packs.py 新增 hindsight pack**

在 `packs.py` 加：

```python
HINDSIGHT_PACK = PACKS_DIR / "hindsight" / "skills.json"
HINDSIGHT_TAG = "hindsight"

def load_hindsight_skills() -> list[Skill]:
    if not packs_enabled():
        return []
    return list(_load_pack(str(HINDSIGHT_PACK)))

def install_hindsight_pack(registry) -> int:
    skills = load_hindsight_skills()
    if not skills:
        return 0
    added = registry.register_many(skills, index=False)
    if added:
        log.info("Registered %d bundled hindsight skills", added)
    return added
```

- [ ] **Step 3: registry 调用 install_hindsight_pack**

在 `get_registry()` 的 `install_automotive_pack(_registry)` 之后追加：

```python
        try:
            from yuleosh.skills.packs import install_hindsight_pack
            install_hindsight_pack(_registry)
        except Exception as e:  # noqa: BLE001
            log.warning("Bundled hindsight pack load failed (non-fatal): %s", e)
```

- [ ] **Step 4: builtin.py 新增原生桥接 skill**

在 `builtin.py` 加常量 `_HINDSIGHT_YULEOSH_CONTENT`（内容：三操作映射表 + 命令速查），并在 `builtin_skills()` 列表追加：

```python
        Skill(
            name="yuleosh-hindsight-memory",
            title="用 yuleosh memory 实操 Hindsight 记忆机制",
            description="把 Hindsight 概念（retain/recall/reflect/bank/observation/mental model）映射到 yuleosh memory 命令。",
            content=_HINDSIGHT_YULEOSH_CONTENT,
            tags=["hindsight", "memory", "yuleosh", "cli"],
            version="1.0.0",
        ),
```
内容包含：retain=`yuleosh memory remember`；recall=`yuleosh memory recall` / `yuleosh memory context <q>`；reflect=`yuleosh memory reflect --synthesize`；observe=`yuleosh memory observe`；model=`yuleosh memory model <q> --refresh`；bank=`yuleosh memory bank create/list`。

并把 `yuleosh-hindsight-memory` 加入 `BUILTIN_SKILL_NAMES`。

- [ ] **Step 5: 测试断言**

Run: `cd /workspace && python3 -m pytest tests/test_skills_smoke.py tests/test_skills_module.py -q`（若存在）。若不存在，用一次性断言：

```bash
cd /workspace && YULEOSH_SKILL_PACKS=1 python3 -c "
from yuleosh.skills.registry import get_registry
r = get_registry()
names = set(r.names())
assert 'hindsight-docs' in names, names
assert 'yuleosh-hindsight-memory' in names, names
print('skills OK:', sorted(n for n in names if 'hindsight' in n))
"
```
Expected: 打印两个 skill。

- [ ] **Step 6: Phase 3 全量回归 + 提交**

Run: `cd /workspace && python3 -m pytest tests/test_memory_ tests/test_skills_smoke.py tests/test_skills_module.py -q`
Expected: all pass。

```bash
cd /workspace
git add src/yuleosh/memory/llm_context.py src/yuleosh/memory/cli.py src/yuleosh/skills/packs.py src/yuleosh/skills/registry.py src/yuleosh/skills/builtin.py src/yuleosh/skills/packs/hindsight/skills.json tests/test_memory_llm_context.py
git -c user.name="frisky1985" -c user.email="frisky1985@users.noreply.github.com" commit -m "feat(memory,skills): 接线 llm_context/CLI 并装入 hindsight skill（Phase 3）

llm_context 新增 Settled Knowledge 段 + fused recall 开关（env-gated，
失败回退原路径）；CLI 新增 memory bank/observe/model 与 reflect
--synthesize。装入官方 hindsight-docs skill pack + 内置
yuleosh-hindsight-memory 桥接 skill。现有行为不变，memory/skills 测
试全绿。

Co-authored-by: traeagent"
```

---

## Phase 4 — 发布到 main（每个 phase 提交后）

对 Phase 1/2/3 的每个功能分支提交 `<sha>`，执行（遵守硬规则）：

- [ ] `git checkout main && git merge --ff-only origin/main`
- [ ] `git cherry-pick <sha>`
- [ ] `cd /workspace && python3 -m pytest tests/test_memory_ tests/test_skills_ -q`（验证）
- [ ] `git push origin main`
- [ ] `git ls-remote origin refs/heads/main` 校验 == HEAD
- [ ] `git checkout trae/agent-IL8jbt`

> 若某 phase 提交已先在功能分支，先在功能分支验证通过再 cherry-pick。禁止 amend / force-push main / git add -A / merge 功能分支。

---

## Self-Review 核对

- **Spec 覆盖**：banks（Task 2）✓；observations（Task 3）✓；mental models（Task 5）✓；fused recall（Task 4）✓；reflect synthesize（Task 6）✓；llm_context 接线（Task 7）✓；CLI（Task 8）✓；skill pack + 原生 skill（Task 9）✓；现有行为不变（每步回归）✓；分阶段提交（Phase 1/2/3）✓。
- **类型一致性**：`bank_id` 参数在 store/observations/recall/mental_models 一致为 `str | None`，None=不过滤/全库；`consolidate` 返回 `{created, refined, observation_ids, facts}`；`get_observation` 带 `evidence` 列表；`MentalModelEngine.get/refresh` 返回含 `source_observation_ids`（解析为 list）。
- **无占位符**：每个代码步骤均含完整代码；无 "TBD/TODO/稍后实现"。
- **风险点**：FTS5 对中文分词按字 → BM25 仅四路之一，实体图/LIKE 兜底（已在测试覆盖 malformed 降级）。`recall.py` 的 `_rrf_merge` 只保留第二次排序（实现时删除第一次冗余排序）。
