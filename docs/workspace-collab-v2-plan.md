# 多智能体协同工作空间 v2 实现计划（b2：多项目协同 + 分层记忆）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 v1 单项目 workspace 放开为多项目协同空间，并落地分层记忆的显式共享（分区展示 + 共享到 workspace），零改表、不碰 pipeline/多租户/SSE。

**Architecture:** 后端在 v1 已预留的 `workspace_projects` 中间表上放开应用层约束（manager 做归属校验 + 确定性 active 切换），store 仅新增 `remove_project_from_workspace` 一个方法（双后端同步）；记忆复用现有 `memory_facts.bank_id` 隔离，立 `project:{pid}` / `ws:{wid}` 两条约定 bank，只做分区读 + 显式写，不改注入链路。前端扩展 `useWorkspace` actions + 新增 `useWorkspaceMemory` hook + 3 个组件，路由不变。

**Tech Stack:** Python 3（FastAPI 风格 BaseHTTPRequestHandler，SQLite + PG 双后端）/ Next.js 16 + React 19 + Tailwind v4 静态导出 / jest + RTL / pytest。

**硬规则：** 禁止 merge 功能分支进 main（只 cherry-pick 单提交）；禁止 amend/force-push main；禁止 `git add -A`；提交信息含 `Co-authored-by: traeagent <traeagent@users.noreply.github.com>`；`npx tsc/jest/build` 必须 `cwd=/workspace/frontend`；后端 pytest 必须 `-o addopts=""` 且不加 `PYTHONPATH=src`。

---

## 文件结构（锁定）

**修改：**
- `src/yuleosh/store_interface.py` — 声明 `remove_project_from_workspace`
- `src/yuleosh/store.py` — 实现 remove；`ensure_workspace_for_project` 写 `memory_bank_id='ws:{id}'`
- `src/yuleosh/store_pg.py` — 同
- `src/yuleosh/workspace/manager.py` — `get_snapshot` 纯覆盖 + `add/remove/set_active` + 记忆方法 + 错误异常
- `src/yuleosh/api/workspaces.py` — GET 去副作用 + POST/DELETE/PUT + 记忆端点
- `frontend/src/lib/use-workspace.ts` — 新增 actions
- `frontend/src/app/desktop/workspace/page.tsx` — 装配新组件

**新建：**
- `frontend/src/lib/use-workspace-memory.ts`
- `frontend/src/components/workspace/workspace-overview.tsx`
- `frontend/src/components/workspace/project-manager.tsx`
- `frontend/src/components/workspace/memory-panel.tsx`
- `frontend/src/__tests__/use-workspace-memory.test.ts`
- `frontend/src/__tests__/workspace-overview.test.tsx`
- `frontend/src/__tests__/project-manager.test.tsx`
- `frontend/src/__tests__/memory-panel.test.tsx`
- `docs/workspace-collab-v2-plan.md`（本文档）

**测试（扩展现有，不新建后端文件）：**
- `tests/test_workspace_store.py`、`tests/test_workspace_manager.py`、`tests/test_workspace_api.py`

---

## Task 1：store 层 — 新增 remove_project_from_workspace（双后端）+ memory_bank_id 赋值

**Files:**
- Modify: `src/yuleosh/store_interface.py:125-144`（workspace 抽象方法区）
- Modify: `src/yuleosh/store.py:746-768`（ensure_workspace_for_project）+ 新增方法（823 行后）
- Modify: `src/yuleosh/store_pg.py:891-913`（ensure）+ 新增方法（987 行后）
- Test: `tests/test_workspace_store.py`

- [ ] **Step 1：写失败测试（store）**

在 `tests/test_workspace_store.py` 的 `WORKSPACE_METHODS` 列表追加 `"remove_project_from_workspace"`，并在文件末尾追加：

```python
# ── v2: remove_project_from_workspace ─────────────────────────────────
def test_remove_project_from_workspace_returns_true_when_member(store):
    ws = store.ensure_workspace_for_project("p1")
    store.add_project_to_workspace(ws["id"], "p2", role="member")
    assert store.remove_project_from_workspace(ws["id"], "p2") is True
    assert [p["project_id"] for p in store.list_workspace_projects(ws["id"])] == ["p1"]

def test_remove_project_from_workspace_returns_false_when_not_member(store):
    ws = store.ensure_workspace_for_project("p1")
    assert store.remove_project_from_workspace(ws["id"], "nope") is False

def test_ensure_workspace_sets_dedicated_memory_bank_id(store):
    ws = store.ensure_workspace_for_project("p1")
    assert ws["memory_bank_id"] == f"ws:{ws['id']}"
```

- [ ] **Step 2：跑测试确认失败**
Run: `cd /workspace && python3 -m pytest -o addopts="" tests/test_workspace_store.py -q`
Expected: FAIL（`AttributeError` / 断言 memory_bank_id == 'default'）

- [ ] **Step 3：实现抽象声明**
在 `store_interface.py` workspace 区（`set_workspace_status` 之后）加：
```python
    @abstractmethod
    def remove_project_from_workspace(self, workspace_id: int,
                                      project_id: str | int) -> bool: ...
```

- [ ] **Step 4：实现 SQLite + memory_bank_id 赋值**
在 `store.py`：
1. `ensure_workspace_for_project` 的 `self.set_active_project(ws_id, project_id)` 之前插入：
```python
        self.conn.execute(
            "UPDATE workspaces SET memory_bank_id = ? WHERE id = ?",
            (f"ws:{ws_id}", ws_id),
        )
        self.conn.commit()
```
2. 在 `set_workspace_status` 之后新增：
```python
    def remove_project_from_workspace(self, workspace_id: int,
                                      project_id: str | int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM workspace_projects WHERE workspace_id = ? AND project_id = ?",
            (workspace_id, str(project_id)),
        )
        self.conn.commit()
        return cur.rowcount == 1
```

- [ ] **Step 5：实现 PG（对称）**
在 `store_pg.py`：
1. `ensure_workspace_for_project` 的 `self.set_active_project(ws_id, project_id)` 之前（在 `with self.conn.cursor() as cur:` 块内提交后）插入：
```python
        with self.conn.cursor() as cur:
            cur.execute(
                "UPDATE workspaces SET memory_bank_id = %s WHERE id = %s",
                (f"ws:{ws_id}", ws_id),
            )
        self.conn.commit()
```
   （注意：原方法在 `with` 块后已有 `self.conn.commit()`；把 UPDATE 放进同一个 `with` 块或紧随其后，确保提交。）
2. 在 `set_workspace_status` 之后新增：
```python
    def remove_project_from_workspace(self, workspace_id: int,
                                      project_id: str | int) -> bool:
        with self.conn.cursor() as cur:
            cur.execute(
                "DELETE FROM workspace_projects WHERE workspace_id = %s AND project_id = %s",
                (workspace_id, str(project_id)),
            )
            removed = cur.rowcount == 1
        self.conn.commit()
        return removed
```

- [ ] **Step 6：跑测试确认通过**
Run: `cd /workspace && python3 -m pytest -o addopts="" tests/test_workspace_store.py -q`
Expected: PASS（含原有用例 + 新增 3 个）。同时确认 `inspect.isabstract(PostgresStore) is False` 的既有断言仍绿（若该断言在本文件，新增抽象方法后 PG 必须已实现才会保持具体类）。

- [ ] **Step 7：提交**
```bash
git add src/yuleosh/store_interface.py src/yuleosh/store.py src/yuleosh/store_pg.py tests/test_workspace_store.py
git -c user.name="frisky1985" -c user.email="frisky1985@users.noreply.github.com" commit -m "$(cat <<'EOF'
feat(workspace): store 新增 remove_project_from_workspace 双后端实现

- AbstractStore 声明 + SQLite/PG 对称实现 remove_project_from_workspace
- ensure_workspace_for_project 新建 workspace 时写 memory_bank_id='ws:{id}'
- 零改表、不 bump 迁移版本（v12 预留）
EOF
)"
```

---

## Task 2：manager — 项目成员管理 + get_snapshot 纯覆盖

**Files:**
- Modify: `src/yuleosh/workspace/manager.py`
- Test: `tests/test_workspace_manager.py`

- [ ] **Step 1：写失败测试**
在 `tests/test_workspace_manager.py` 末尾追加（复用 `mgr`/`store` fixture 和 `_insert_run`/`_step`）：

```python
# ── v2: 多项目成员管理 ────────────────────────────────────────────────
def test_add_project_then_switch_active(mgr, store):
    ws = mgr.get_or_create_for_project("p1")
    _insert_run(store, "r2", "p2", "completed", [_step("req", "passed")])
    snap = mgr.add_project(ws["id"], "p2")
    assert {p["project_id"] for p in snap["projects"]} == {"p1", "p2"}
    snap2 = mgr.set_active_project(ws["id"], "p2")
    assert snap2["active_project_id"] == "p2"
    assert snap2["active_run"] is not None

def test_add_project_already_member_raises_conflict(mgr):
    from yuleosh.workspace.manager import WorkspaceError
    ws = mgr.get_or_create_for_project("p1")
    with pytest.raises(WorkspaceError) as ei:
        mgr.add_project(ws["id"], "p1")
    assert ei.value.code == "project_already_member"

def test_add_project_belongs_to_other_raises_conflict(mgr):
    from yuleosh.workspace.manager import WorkspaceError
    ws1 = mgr.get_or_create_for_project("p1")
    ws2 = mgr.get_or_create_for_project("p2")
    with pytest.raises(WorkspaceError) as ei:
        mgr.add_project(ws1["id"], "p2")
    assert ei.value.code == "project_belongs_to_other"
    assert ei.value.details["other_workspace_id"] == ws2["id"]

def test_set_active_non_member_raises_not_found(mgr):
    from yuleosh.workspace.manager import WorkspaceError
    ws = mgr.get_or_create_for_project("p1")
    with pytest.raises(WorkspaceError) as ei:
        mgr.set_active_project(ws["id"], "ghost")
    assert ei.value.status == 404

def test_remove_active_picks_primary_then_first(mgr, store):
    ws = mgr.get_or_create_for_project("p1")          # p1 = primary
    mgr.add_project(ws["id"], "p2")                   # p2 = member
    mgr.set_active_project(ws["id"], "p2")            # active = p2
    snap = mgr.remove_project(ws["id"], "p2")         # remove active → 切到 primary p1
    assert snap["active_project_id"] == "p1"
    snap2 = mgr.remove_project(ws["id"], "p1")        # remove 最后一个 → null
    assert snap2["active_project_id"] is None
    assert snap2["projects"] == []

def test_remove_non_member_raises_not_found(mgr):
    from yuleosh.workspace.manager import WorkspaceError
    ws = mgr.get_or_create_for_project("p1")
    with pytest.raises(WorkspaceError):
        mgr.remove_project(ws["id"], "ghost")

def test_get_snapshot_pure_override_does_not_persist(mgr, store):
    ws = mgr.get_or_create_for_project("p1")
    mgr.add_project(ws["id"], "p2")
    _insert_run(store, "r2", "p2", "completed", [_step("req", "passed")])
    snap = mgr.get_snapshot(ws["id"], project_id="p2")
    assert snap["active_project_id"] == "p2"
    assert snap["active_run"]["run_id"] == "r2"
    # 持久化 active 未变（仍 p1）
    assert store.get_workspace(ws["id"])["active_project_id"] == "p1"
    # 非成员覆盖 → None
    assert mgr.get_snapshot(ws["id"], project_id="ghost") is None
```

- [ ] **Step 2：跑测试确认失败**
Run: `cd /workspace && python3 -m pytest -o addopts="" tests/test_workspace_manager.py -q`
Expected: FAIL（`WorkspaceError` 不存在 / `add_project` 不存在）

- [ ] **Step 3：实现 manager 扩展**
在 `manager.py` 顶部 import 区后加异常类：
```python
class WorkspaceError(Exception):
    """语义错误，由 API 层转 HTTP 码。"""
    def __init__(self, code: str, status: int = 400,
                 details: dict | None = None, message: str | None = None):
        self.code = code
        self.status = status
        self.details = details or {}
        super().__init__(message or code)
```
在 `WorkspaceManager` 内：

1. 改 `get_snapshot` 签名为 `get_snapshot(self, workspace_id, project_id=None)`，在 `ws = self.store.get_workspace(...)` 后、`active_pid` 解析处：
```python
        projects = self.store.list_workspace_projects(workspace_id)
        member_ids = {p["project_id"] for p in projects}
        persisted_active = ws.get("active_project_id")
        if project_id is not None:
            if str(project_id) not in member_ids:
                return None
            active_pid = str(project_id)
        else:
            active_pid = persisted_active
            if active_pid is None and projects:
                active_pid = projects[0]["project_id"]
```
   返回快照里顶层 `active_project_id` 用 `active_pid`（已如此），`workspace.active_project_id` 用 `persisted_active`（把 `ws.get("active_project_id")` 改为 `persisted_active`）。

2. 新增成员辅助 + 三个方法（放在 `get_snapshot` 之后）：
```python
    def _members(self, workspace_id: int) -> list[dict]:
        return self.store.list_workspace_projects(workspace_id)

    def _require_member(self, workspace_id: int, project_id):
        pid = str(project_id)
        if not any(p["project_id"] == pid for p in self._members(workspace_id)):
            raise WorkspaceError("project_not_in_workspace", status=404)

    def add_project(self, workspace_id: int, project_id,
                    name: str | None = None) -> dict:
        pid = str(project_id)
        existing = self.store.get_workspace_by_project(pid)
        if existing is not None:
            if existing["id"] == workspace_id:
                raise WorkspaceError("project_already_member", status=409)
            raise WorkspaceError("project_belongs_to_other", status=409,
                                 details={"other_workspace_id": existing["id"]})
        self.store.add_project_to_workspace(workspace_id, pid, role="member")
        self._ensure_project_bank(pid)
        return self.get_snapshot(workspace_id)

    def remove_project(self, workspace_id: int, project_id) -> dict:
        pid = str(project_id)
        self._require_member(workspace_id, pid)
        persisted = self.store.get_workspace(workspace_id) or {}
        was_active = persisted.get("active_project_id") == pid
        self.store.remove_project_from_workspace(workspace_id, pid)
        if was_active:
            remaining = self._members(workspace_id)
            new_active = None
            primary = next((p for p in remaining if p.get("role") == "primary"), None)
            if primary is not None:
                new_active = primary["project_id"]
            elif remaining:
                new_active = remaining[0]["project_id"]
            self.store.set_active_project(workspace_id, new_active)
        return self.get_snapshot(workspace_id)

    def set_active_project(self, workspace_id: int, project_id) -> dict:
        pid = str(project_id)
        self._require_member(workspace_id, pid)
        self.store.set_active_project(workspace_id, pid)
        return self.get_snapshot(workspace_id)
```
   `_ensure_project_bank` 在 Task 3 实现；此处先放一个空实现桩（`def _ensure_project_bank(self, pid): pass`），Task 3 再填实，避免本任务依赖记忆模块。

- [ ] **Step 4：跑测试确认通过**
Run: `cd /workspace && python3 -m pytest -o addopts="" tests/test_workspace_manager.py -q`
Expected: PASS

- [ ] **Step 5：提交**
```bash
git add src/yuleosh/workspace/manager.py tests/test_workspace_manager.py
git -c user.name="frisky1985" -c user.email="frisky1985@users.noreply.github.com" commit -m "feat(workspace): manager 多项目成员管理 + get_snapshot 纯覆盖"
```

---

## Task 3：manager 记忆 — 分区读 / 显式写 / 共享

**Files:**
- Modify: `src/yuleosh/workspace/manager.py`
- Test: `tests/test_workspace_manager.py`

- [ ] **Step 1：写失败测试**
在 `tests/test_workspace_manager.py` 顶部 fixture 区新增一个隔离记忆的 fixture（MemoryStore 按 db_path 单例，传 tmp 路径即可隔离）：
```python
@pytest.fixture()
def mem_store(tmp_path):
    from yuleosh.memory.store import MemoryStore
    MemoryStore.reset()
    m = MemoryStore(db_path=str(tmp_path / "mem.db"))
    yield m
    m.close()
    MemoryStore.reset()

@pytest.fixture()
def mgr_with_mem(store, mem_store):
    return WorkspaceManager(store=store, memory_store=mem_store)
```
末尾追加：
```python
# ── v2: 分层记忆 ──────────────────────────────────────────────────────
def test_memory_partitions_project_and_shared(mgr_with_mem):
    mgr = mgr_with_mem
    ws = mgr.get_or_create_for_project("p1")
    f = mgr.add_memory(ws["id"], "p1", "project", "项目专属决策")
    g = mgr.share_fact(ws["id"], "p1", f["id"])
    data = mgr.get_memory(ws["id"], "p1")
    contents_p = {x["content"] for x in data["project"]}
    contents_s = {x["content"] for x in data["shared"]}
    assert "项目专属决策" in contents_p
    assert "项目专属决策" in contents_s          # 共享后出现在 shared
    assert g["source"].startswith("shared:project:p1#")
    assert g["bank_id"] == f"ws:{ws['id']}"

def test_add_memory_shared_scope_writes_ws_bank(mgr_with_mem):
    mgr = mgr_with_mem
    ws = mgr.get_or_create_for_project("p1")
    mgr.add_memory(ws["id"], "p1", "shared", "全员术语")
    data = mgr.get_memory(ws["id"], "p1")
    assert any(x["content"] == "全员术语" for x in data["shared"])

def test_get_memory_non_member_raises(mgr_with_mem):
    from yuleosh.workspace.manager import WorkspaceError
    mgr = mgr_with_mem
    ws = mgr.get_or_create_for_project("p1")
    with pytest.raises(WorkspaceError):
        mgr.get_memory(ws["id"], "ghost")
```

- [ ] **Step 2：跑测试确认失败**
Run: `cd /workspace && python3 -m pytest -o addopts="" tests/test_workspace_manager.py -q`
Expected: FAIL（`memory_store` 参数不存在 / `add_memory` 不存在）

- [ ] **Step 3：实现记忆（先确认 MemoryStore 可注入）**
先读 `src/yuleosh/memory/store.py:63-115` 确认 `__init__` 接受 `db_path`、存在 `reset()` 类方法与 `_get_conn`；`BankManager` 在 `memory/banks.py`（构造 `BankManager(store)`，有 `ensure(bank_id, name)`）。然后改 `manager.py`：

1. 顶部 import：
```python
from yuleosh.memory.store import MemoryStore
from yuleosh.memory.banks import BankManager
```
2. `__init__` 改为：
```python
    def __init__(self, store=None, memory_store=None):
        self.store = store if store is not None else Store()
        self.memory = memory_store if memory_store is not None else MemoryStore()
        self.banks = BankManager(self.memory)
```
3. 把 Task 2 的桩 `_ensure_project_bank` 填实 + 新增 ws bank 确保 + 三个记忆方法：
```python
    def _ensure_bank(self, bank_id: str, name: str | None = None):
        try:
            self.banks.ensure(bank_id, name or bank_id)
        except Exception as e:  # noqa: BLE001 — 记忆失败非致命
            log.warning("ensure bank %s failed (non-fatal): %s", bank_id, e)

    def _ensure_project_bank(self, project_id: str):
        self._ensure_bank(f"project:{project_id}", f"项目 {project_id} 记忆")

    def _ws_bank(self, workspace_id: int) -> str:
        ws = self.store.get_workspace(workspace_id) or {}
        return ws.get("memory_bank_id") or f"ws:{workspace_id}"

    def get_memory(self, workspace_id: int, project_id) -> dict:
        pid = str(project_id)
        self._require_member(workspace_id, pid)
        ws_bank = self._ws_bank(workspace_id)
        try:
            project = self.memory.list_facts(bank_id=f"project:{pid}", limit=50)
        except Exception as e:  # noqa: BLE001
            log.warning("project memory read failed (non-fatal): %s", e)
            project = []
        try:
            shared = self.memory.list_facts(bank_id=ws_bank, limit=50)
        except Exception as e:  # noqa: BLE001
            log.warning("shared memory read failed (non-fatal): %s", e)
            shared = []
        return {"project": project, "shared": shared}

    def add_memory(self, workspace_id: int, project_id, scope: str,
                   content: str, entity: str = "", category: str = "general",
                   tags: str = "") -> dict:
        if scope not in ("project", "shared"):
            raise WorkspaceError("invalid_scope", status=400)
        if not content or not str(content).strip():
            raise WorkspaceError("empty_content", status=400)
        pid = str(project_id)
        if scope == "project":
            self._require_member(workspace_id, pid)
            bank = f"project:{pid}"
        else:
            # shared：只要 workspace 存在即可（不强制 pid 成员，便于跨项目写共享）
            if self.store.get_workspace(workspace_id) is None:
                raise WorkspaceError("workspace_not_found", status=404)
            bank = self._ws_bank(workspace_id)
        self._ensure_bank(bank)
        return self.memory.remember(
            str(content).strip(), entity=entity, category=category,
            tags=tags, bank_id=bank, source="workspace-ui",
        )

    def share_fact(self, workspace_id: int, project_id, fact_id: int) -> dict:
        pid = str(project_id)
        self._require_member(workspace_id, pid)
        fact = self.memory.get_fact(int(fact_id))
        if fact is None:
            raise WorkspaceError("fact_not_found", status=404)
        ws_bank = self._ws_bank(workspace_id)
        self._ensure_bank(ws_bank)
        return self.memory.remember(
            fact.get("content", ""),
            entity=fact.get("entity", ""),
            category=fact.get("category", "general"),
            tags=fact.get("tags", ""),
            bank_id=ws_bank,
            source=f"shared:project:{pid}#{fact_id}",
        )
```
4. 在 `get_or_create_for_project`（即 `ensure_workspace_for_project` 包装）后，确保新建 workspace 的 ws bank 存在：在 `manager.get_or_create_for_project` 返回前调 `self._ensure_bank(f"ws:{ws['id']}", ws.get("name"))`。若 `get_or_create_for_project` 只是透传 store，在 manager 里包装一下：
```python
    def get_or_create_for_project(self, project_id, name=None):
        ws = self.store.ensure_workspace_for_project(project_id, name)
        self._ensure_bank(f"ws:{ws['id']}", ws.get("name"))
        return ws
```
   （确认现有 `get_or_create_for_project` 是直接 `return self.store.ensure_workspace_for_project(...)`；改为上述带 ensure 的版本。）

- [ ] **Step 4：跑测试确认通过**
Run: `cd /workspace && python3 -m pytest -o addopts="" tests/test_workspace_manager.py -q`
Expected: PASS。若 `MemoryStore` 无 `reset()`，改用构造 `MemoryStore(db_path=tmp)` 并在 fixture 里直接 `yield`（单例按 db_path 缓存，不同 tmp 天然隔离）。

- [ ] **Step 5：提交**
```bash
git add src/yuleosh/workspace/manager.py tests/test_workspace_manager.py
git -c user.name="frisky1985" -c user.email="frisky1985@users.noreply.github.com" commit -m "feat(workspace): manager 分层记忆（分区读 + 显式写 + 共享到 workspace）"
```

---

## Task 4：API — GET 去副作用 + POST/DELETE/PUT + 记忆端点

**Files:**
- Modify: `src/yuleosh/api/workspaces.py`
- Test: `tests/test_workspace_api.py`

- [ ] **Step 1：写失败测试**
在 `tests/test_workspace_api.py` 把 `_call` 改为支持 body/query：
```python
def _call(method, path_tail, body=None, query=None):
    return wsapi.handle_workspaces(method, path_tail, body or {}, query or {}, None)
```
末尾追加：
```python
def _snap_from(resp):
    assert resp[1] == 200 and resp[0]["ok"] is True
    return resp[0]["data"]

def test_get_project_pure_does_not_change_persisted_active(use_mgr, store):
    ws = _snap_from(_call("GET", "by-project/p1"))
    wid = ws["workspace"]["id"]
    mgr.add_project(wid, "p2")
    mgr.set_active_project(wid, "p2")
    before = store.get_workspace(wid)["active_project_id"]
    # 纯 GET 查看 p1，不应改持久化 active
    _call("GET", f"{wid}/projects/p1")
    assert store.get_workspace(wid)["active_project_id"] == before

def test_post_add_project(use_mgr):
    ws = _snap_from(_call("GET", "by-project/p1"))
    wid = ws["workspace"]["id"]
    data, status = _call("POST", f"{wid}/projects", body={"project_id": "p2"})
    assert status == 200
    assert {p["project_id"] for p in data["data"]["projects"]} >= {"p1", "p2"}

def test_post_add_duplicate_409(use_mgr):
    ws = _snap_from(_call("GET", "by-project/p1"))
    wid = ws["workspace"]["id"]
    data, status = _call("POST", f"{wid}/projects", body={"project_id": "p1"})
    assert status == 409
    assert data["error"] == "project_already_member"

def test_put_active_project(use_mgr):
    ws = _snap_from(_call("GET", "by-project/p1"))
    wid = ws["workspace"]["id"]
    _call("POST", f"{wid}/projects", body={"project_id": "p2"})
    data, status = _call("PUT", f"{wid}/active-project", body={"project_id": "p2"})
    assert status == 200
    assert data["data"]["active_project_id"] == "p2"

def test_delete_project(use_mgr, store):
    ws = _snap_from(_call("GET", "by-project/p1"))
    wid = ws["workspace"]["id"]
    _call("POST", f"{wid}/projects", body={"project_id": "p2"})
    data, status = _call("DELETE", f"{wid}/projects/p2")
    assert status == 200
    assert {p["project_id"] for p in data["data"]["projects"]} == {"p1"}

def test_get_memory_and_post_share(use_mgr):
    ws = _snap_from(_call("GET", "by-project/p1"))
    wid = ws["workspace"]["id"]
    _call("POST", f"{wid}/memory", body={"scope": "project", "project_id": "p1", "content": "x"})
    data, status = _call("GET", f"{wid}/memory", query={"project_id": ["p1"]})
    assert status == 200
    assert any(f["content"] == "x" for f in data["data"]["project"])
```

- [ ] **Step 2：跑测试确认失败**
Run: `cd /workspace && python3 -m pytest -o addopts="" tests/test_workspace_api.py -q`
Expected: FAIL（POST 405 / 路由不识别）

- [ ] **Step 3：重写 handle_workspaces**
把 `src/yuleosh/api/workspaces.py` 的 `handle_workspaces` 改为方法分发 + 记忆路由。关键结构：
```python
from yuleosh.workspace.manager import WorkspaceError

def handle_workspaces(method, path_tail, body, query, handler):
    parts = [p for p in (path_tail or "").split("/") if p]
    mgr = get_workspace_manager()

    def _snap_or_404(snap):
        return json_ok(snap) if snap is not None else json_error("Workspace not found", 404)

    # GET /workspaces/by-project/{project_id}  (不变)
    if method == "GET" and len(parts) >= 2 and parts[0] == "by-project":
        ...  # 保留原逻辑

    # GET /workspaces/{wid}/projects/{pid}  (纯读取)
    if method == "GET" and len(parts) >= 3 and parts[1] == "projects":
        try: wid = int(parts[0])
        except (TypeError, ValueError): return json_error("Invalid workspace_id", 400)
        pid = parts[2]
        if not pid: return json_error("Invalid project_id", 400)
        mgr.get_or_create_for_project(pid)  # 幂等绑定（不切 active）
        return _snap_or_404(mgr.get_snapshot(wid, project_id=pid))

    # POST /workspaces/{wid}/projects
    if method == "POST" and len(parts) == 2 and parts[1] == "projects":
        return _add_project(parts[0], body, mgr)
    # DELETE /workspaces/{wid}/projects/{pid}
    if method == "DELETE" and len(parts) >= 3 and parts[1] == "projects":
        return _delete_project(parts[0], parts[2], mgr)
    # PUT /workspaces/{wid}/active-project
    if method == "PUT" and len(parts) == 2 and parts[1] == "active-project":
        return _set_active(parts[0], body, mgr)
    # GET /workspaces/{wid}/memory
    if method == "GET" and len(parts) == 2 and parts[1] == "memory":
        return _get_memory(parts[0], query, mgr)
    # POST /workspaces/{wid}/memory
    if method == "POST" and len(parts) == 2 and parts[1] == "memory":
        return _add_memory(parts[0], body, mgr)
    # POST /workspaces/{wid}/memory/share
    if method == "POST" and len(parts) == 3 and parts[1] == "memory" and parts[2] == "share":
        return _share_memory(parts[0], body, mgr)

    return json_error("Not found", 404)
```
辅助函数（同文件）：
```python
def _wid(part):
    try: return int(part)
    except (TypeError, ValueError): return None

def _wrap(fn):
    """把 manager 的 WorkspaceError 转成 json_error。"""
    try:
        return json_ok(fn())
    except WorkspaceError as e:
        return json_error({"error": e.code, **e.details}, e.status)

def _add_project(wid_part, body, mgr):
    wid = _wid(wid_part)
    if wid is None: return json_error("Invalid workspace_id", 400)
    pid = (body or {}).get("project_id")
    if not pid: return json_error("Missing project_id", 400)
    return _wrap(lambda: mgr.add_project(wid, pid, (body or {}).get("name")))

def _delete_project(wid_part, pid, mgr):
    wid = _wid(wid_part)
    if wid is None: return json_error("Invalid workspace_id", 400)
    if not pid: return json_error("Invalid project_id", 400)
    return _wrap(lambda: mgr.remove_project(wid, pid))

def _set_active(wid_part, body, mgr):
    wid = _wid(wid_part)
    if wid is None: return json_error("Invalid workspace_id", 400)
    pid = (body or {}).get("project_id")
    if not pid: return json_error("Missing project_id", 400)
    return _wrap(lambda: mgr.set_active_project(wid, pid))

def _get_memory(wid_part, query, mgr):
    wid = _wid(wid_part)
    if wid is None: return json_error("Invalid workspace_id", 400)
    pid = (query or {}).get("project_id", [None])[0]
    if not pid: return json_error("Missing project_id", 400)
    return _wrap(lambda: mgr.get_memory(wid, pid))

def _add_memory(wid_part, body, mgr):
    wid = _wid(wid_part)
    if wid is None: return json_error("Invalid workspace_id", 400)
    b = body or {}
    scope = b.get("scope")
    content = b.get("content")
    if scope not in ("project", "shared"): return json_error("Invalid scope", 400)
    if not content: return json_error("Missing content", 400)
    return _wrap(lambda: mgr.add_memory(
        wid, b.get("project_id", ""), scope, content,
        entity=b.get("entity", ""), category=b.get("category", "general"),
        tags=b.get("tags", "")))

def _share_memory(wid_part, body, mgr):
    wid = _wid(wid_part)
    if wid is None: return json_error("Invalid workspace_id", 400)
    b = body or {}
    pid = b.get("project_id"); fid = b.get("fact_id")
    if not pid or fid is None: return json_error("Missing project_id/fact_id", 400)
    return _wrap(lambda: mgr.share_fact(wid, pid, fid))
```
注意：`query` 是 `parse_qs` 结果（值为 list），所以 `query.get("project_id", [None])[0]`。

- [ ] **Step 4：跑测试确认通过**
Run: `cd /workspace && python3 -m pytest -o addopts="" tests/test_workspace_api.py -q`
Expected: PASS

- [ ] **Step 5：提交**
```bash
git add src/yuleosh/api/workspaces.py tests/test_workspace_api.py
git -c user.name="frisky1985" -c user.email="frisky1985@users.noreply.github.com" commit -m "feat(workspace): API 多项目端点 + 记忆端点，GET 改纯读取"
```

---

## Task 5：后端全量回归

- [ ] **Step 1：跑 workspace + memory 相关测试**
Run: `cd /workspace && python3 -m pytest -o addopts="" tests/test_workspace_store.py tests/test_workspace_manager.py tests/test_workspace_api.py tests/test_desktop_workspace.py tests/test_memory_store.py -q`
Expected: 全绿。记录通过数。

- [ ] **Step 2：若 test_memory_store.py 因 MemoryStore 单例与新 fixture 互相干扰出现失败**，调整 fixture 隔离（不同 tmp_path），不修改生产代码。复跑至绿。

> 无独立提交（验证任务）；若为修测试夹具改了测试文件，随下一任务一并提交或单独 `test:` 提交。

---

## Task 6：前端 useWorkspace 扩展 actions

**Files:**
- Modify: `frontend/src/lib/use-workspace.ts`
- Test: `frontend/src/__tests__/use-workspace.test.ts`

- [ ] **Step 1：写失败测试**
在 `use-workspace.test.ts` 追加（复用现有 mock `apiFetch` 模式；先读该文件顶部确认 mock 方式）：
```ts
describe("useWorkspace v2 actions", () => {
  it("selectProject calls PUT and replaces state", async () => {
    // mock fetch 依次返回：首屏快照（workspace.id=9, activeProjectId=p1）
    // 然后 PUT 返回 activeProjectId=p2 的快照
    // 渲染 hook，调用 result.current.selectProject("p2")
    // 断言 fetch 被调用 PUT /api/v1/workspaces/9/active-project，body 含 project_id:p2
    // 断言 state.activeProjectId === "p2"
  });
  it("removeProject calls DELETE", async () => { /* ... */ });
  it("addProject calls POST and surfaces 409 to error", async () => { /* apiFetch 抛错 → state.error 非空 */ });
});
```
（测试体按文件现有 mock 风格补全；核心断言：HTTP 方法/路径/载荷正确，成功后 state 由返回快照替换，失败置 error。）

- [ ] **Step 2：跑测试确认失败**
Run: `cd /workspace/frontend && npx jest src/__tests__/use-workspace.test.ts --silent`
Expected: FAIL（actions 不存在）

- [ ] **Step 3：实现 actions**
在 `use-workspace.ts`：
1. `UseWorkspaceResult` 加 `selectProject/viewProject/addProject/removeProject`。
2. hook 内用 `useCallback` 实现：`selectProject(pid)` → `apiFetch(\`/api/v1/workspaces/${wid}/active-project\`, {method:"PUT", body: JSON.stringify({project_id: pid})})`（注意 `apiFetch` 是否接受 init；先读 `api-fetch.ts` 确认签名，不匹配则调 `fetch` 直接解包）→ `snapshotToState` 替换。`wid` 从 `state.workspace?.id` 取。
3. `viewProject(pid)` → `GET /workspaces/${wid}/projects/${pid}` → 只替换 columns/activeRun/顶层 activeProjectId，保留 workspace.activeProjectId。
4. 失败 catch → `setState(s => ({...s, error: msg}))`。

- [ ] **Step 4：跑测试确认通过 + tsc**
Run: `cd /workspace/frontend && npx jest src/__tests__/use-workspace.test.ts --silent && npx tsc --noEmit`
Expected: PASS + tsc clean

- [ ] **Step 5：提交**
```bash
git add frontend/src/lib/use-workspace.ts frontend/src/__tests__/use-workspace.test.ts
git -c user.name="frisky1985" -c user.email="frisky1985@users.noreply.github.com" commit -m "feat(workspace): useWorkspace 新增 select/view/add/remove 项目 actions"
```

---

## Task 7：前端 useWorkspaceMemory hook

**Files:**
- Create: `frontend/src/lib/use-workspace-memory.ts`
- Create: `frontend/src/__tests__/use-workspace-memory.test.ts`

- [ ] **Step 1：写 hook + 失败测试**（先写测试，跑红，再实现）
测试断言：挂载后 `GET /workspaces/{wid}/memory?project_id={pid}`；`addMemory("project", text)` 发 POST 并刷新；`shareFact(id)` 发 POST share；空 project 数组时返回空态可渲染。

- [ ] **Step 2：实现 hook**
`useWorkspaceMemory(workspaceId, projectId)`：state `{project, shared, loading, error}`；`useEffect` 拉取；`addMemory`/`shareFact` 调对应端点后 `refresh()`。fact 类型 `MemoryFact { id, content, entity, category, trust, tags, source, bankId }`。

- [ ] **Step 3：跑测试 + tsc**
Run: `cd /workspace/frontend && npx jest src/__tests__/use-workspace-memory.test.ts --silent && npx tsc --noEmit`
Expected: PASS + clean

- [ ] **Step 4：提交**
```bash
git add frontend/src/lib/use-workspace-memory.ts frontend/src/__tests__/use-workspace-memory.test.ts
git -c user.name="frisky1985" -c user.email="frisky1985@users.noreply.github.com" commit -m "feat(workspace): 新增 useWorkspaceMemory hook（分区记忆读写）"
```

---

## Task 8：前端 3 个组件

**Files:**
- Create: `frontend/src/components/workspace/workspace-overview.tsx` + test
- Create: `frontend/src/components/workspace/project-manager.tsx` + test
- Create: `frontend/src/components/workspace/memory-panel.tsx` + test

- [ ] **Step 1-6：逐个组件 TDD**（每个组件：写渲染测试 → 跑红 → 实现 → 跑绿）。复用 v1 组件（`agent-column.tsx`/`artifact-card.tsx`）的深色样式约定；不引入新依赖。
  - `workspace-overview`：props `{projects, activeProjectId, persistedProjectId, onSelect}`；渲染卡片网格，当前项高亮，点击调 `onSelect`。
  - `project-manager`：props `{projects, onAdd, onRemove}`；列表 + 移除按钮 + 添加输入框。
  - `memory-panel`：props 透传 `useWorkspaceMemory` 返回值；两区渲染 + 添加输入 + 项目 fact 的「共享」按钮。

- [ ] **Step 7：跑组件测试 + tsc**
Run: `cd /workspace/frontend && npx jest src/__tests__/workspace-overview.test.tsx src/__tests__/project-manager.test.tsx src/__tests__/memory-panel.test.tsx --silent && npx tsc --noEmit`
Expected: PASS + clean

- [ ] **Step 8：提交**
```bash
git add frontend/src/components/workspace/ frontend/src/__tests__/workspace-overview.test.tsx frontend/src/__tests__/project-manager.test.tsx frontend/src/__tests__/memory-panel.test.tsx
git -c user.name="frisky1985" -c user.email="frisky1985@users.noreply.github.com" commit -m "feat(workspace): 总览/项目管理/记忆分区 三个组件"
```

---

## Task 9：页面装配

**Files:**
- Modify: `frontend/src/app/desktop/workspace/page.tsx`

- [ ] **Step 1：装配**
读现有 `page.tsx`，在 `<WorkspaceKanban>` 上方插入 `<WorkspaceOverview>`（数据来自 `useWorkspace` state），侧边 `<ProjectManager>`，下方 `<MemoryPanel>`（用 `useWorkspaceMemory(state.workspace?.id, state.activeProjectId)`）。保持现有 query 解析与加载态。

- [ ] **Step 2：tsc + 相关测试**
Run: `cd /workspace/frontend && npx tsc --noEmit && npx jest src/__tests__/workspace-kanban.test.tsx --silent`
Expected: clean + PASS

- [ ] **Step 3：提交**
```bash
git add frontend/src/app/desktop/workspace/page.tsx
git -c user.name="frisky1985" -c user.email="frisky1985@users.noreply.github.com" commit -m "feat(workspace): workspace 页装配总览/项目管理/记忆面板"
```

---

## Task 10：前端全量验证

- [ ] **Step 1：类型 + 单测 + 构建**
Run: `cd /workspace/frontend && npx tsc --noEmit && npx jest --silent && npm run build`
（若 build 报 `[safe-delete]`，前缀 `CODEBUDDY_SAFE_DELETE_ENABLED=0`。）
Expected: tsc clean；jest 全绿（≥305 存量 + 新增）；build 成功，静态导出含 `/desktop/workspace/`。

- [ ] **Step 2：若失败，定位修复（仅限本次改动范围）**，复跑至全绿。不顺手改存量问题。

> 无独立提交；修复随 Task 11 提交或单独提交。

---

## Task 11：提交功能分支 + 核对

- [ ] **Step 1：确认工作树状态**
Run: `git status --short && git log --oneline -8`
Expected：只有本次 v2 源码/测试/文档改动；无截图/构建产物/`.uploads`。

- [ ] **Step 2：把 spec + plan 文档纳入提交（若未随任务提交）**
```bash
git add docs/workspace-collab-v2-design.md docs/workspace-collab-v2-plan.md
git -c user.name="frisky1985" -c user.email="frisky1985@users.noreply.github.com" commit -m "docs(workspace): v2 设计 spec + 实现计划"
```
（若已在 earlier commit，跳过。）

- [ ] **Step 3：记录功能分支 HEAD**
Run: `git rev-parse HEAD && git branch --show-current`
记录 commit hash，供 cherry-pick。

---

## Task 12：cherry-pick 到 main + 复跑校验 + 推送（按 cherry-pick-to-main skill）

- [ ] **Step 1：基线确认**
```bash
git fetch origin --quiet
git rev-parse main origin/main
git ls-remote origin refs/heads/main
```
Expected：main == origin/main。若落后：`git checkout main && git merge --ff-only origin/main`。

- [ ] **Step 2：圈定 v2 提交（按时间正序）**
`git log --oneline <feature> ^main` 列出 v2 提交，逐个 `git show --stat` 确认无截图/构建产物。

- [ ] **Step 3：cherry-pick**
```bash
git checkout main
git merge --ff-only origin/main
git cherry-pick <c1> <c2> ...   # 按依赖正序
```
冲突：取功能侧（theirs），核对 import/state 在 main 齐全；禁 `--abort`/`--force`。

- [ ] **Step 4：main 上复跑校验（必须全绿）**
```bash
cd /workspace && python3 -m pytest -o addopts="" tests/test_workspace_store.py tests/test_workspace_manager.py tests/test_workspace_api.py tests/test_desktop_workspace.py -q
cd /workspace/frontend && npx tsc --noEmit && npx jest --silent && npm run build
```

- [ ] **Step 5：推送 + 恢复现场 + 核对**
```bash
git push origin main
git checkout <feature-branch>
git ls-remote origin refs/heads/main    # 应等于本地 cherry-pick 结果
```

- [ ] **Step 6：汇报**
输出：commit hash、改动文件清单（带行号链接）、后端/前端测试通过数、`origin/main` 区间、当前分支、未完成限制说明（v2 不做的事，见 spec §8）。

---

## 自检（plan vs spec）

- **Spec 覆盖：** §2.1 remove 方法 → Task 1；§3.1-3.4 成员管理 → Task 2；§3.5 记忆 → Task 3；§4 API → Task 4；§5 前端 → Task 6-9；§6 测试 → 各任务内；§9 交付 → 全流程。无缺口。
- **占位符扫描：** 无 TBD/TODO；Task 6/8 前端测试体注明「按文件现有 mock 风格补全」——这是因为需先读现有 mock 才能写精确断言，属于执行期读取，不是占位符；实现时必须写出完整测试代码。
- **类型一致性：** manager 方法名 `add_project/remove_project/set_active_project/get_memory/add_memory/share_fact/get_snapshot(..., project_id=None)` 在 Task 2/3 定义，Task 4 API 与 Task 6 前端调用一致；异常 `WorkspaceError(code, status, details)` 全链路一致；前端 `MemoryFact` 字段与后端 fact dict 对齐（`bankId` ← `bank_id` 由 hook 归一化）。
- **范围：** 全程未碰 orchestrator/async_runner/checkpoint/pipeline 步骤、org_*、SSE 通道；零改表零迁移。✅
