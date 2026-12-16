"""pytest configuration for yuleOSH tests."""

import os
import shutil
import sys
import tempfile
import warnings
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Standard-fd guard (2026-12-16)
# ---------------------------------------------------------------------------
# CI 上出现过 ``pytest ... INTERNALERROR: OSError [Errno 9] Bad file descriptor``
# 直接终止整轮（terminalwriter.flush 时 fd 1 已被某个测试关掉，42% 处丢汇总）。
# 这里保留 fd 1/2 的启动副本：每个测试结束后若发现标准 fd 已被关闭，立即用
# 副本恢复，并把肇事用例名作为 warning 报出来（pytest 能继续跑完并给出汇总）。
_STD_FD_BACKUP: dict[int, int] = {}
for _fd in (1, 2):
    try:
        _STD_FD_BACKUP[_fd] = os.dup(_fd)
    except OSError:
        pass


def _repair_std_fds() -> list[int]:
    """恢复被测试误关的标准 fd，返回实际修复的 fd 列表。"""
    repaired = []
    for fd, backup in _STD_FD_BACKUP.items():
        try:
            os.fstat(fd)
            continue
        except OSError:
            pass
        try:
            os.dup2(backup, fd)
            repaired.append(fd)
        except OSError:
            pass
    if repaired:
        _STD_FD_REPAIRS.append(
            (os.environ.get("PYTEST_CURRENT_TEST", "<unknown>"), list(repaired))
        )
    return repaired


_STD_FD_REPAIRS: list[tuple[str, list[int]]] = []


def _report_std_fd_repairs() -> None:
    """会话末尾报告「哪些用例把标准 fd 关了」，方便后续从源头修掉。"""
    if not _STD_FD_REPAIRS:
        return
    print("\n" + "=" * 78)
    print(f"[std-fd-guard] 本次共恢复标准 fd {len(_STD_FD_REPAIRS)} 次：")
    for where, fds in _STD_FD_REPAIRS:
        print(f"  - fd {fds} @ {where}")
    print("  说明：有代码在用例内关闭了 stdout/stderr，已用启动副本恢复；"
          "CI 的 terminalwriter INTERNALERROR 即由此引发。")
    print("=" * 78)


_ORIG_OS_CLOSE = os.close


def _install_std_fd_close_guard() -> None:
    """拒绝关闭「真正的」0/1/2，并把调用栈记到临时日志。

    CI 三次死于 ``OSError: [Errno 9] Bad file descriptor``（terminalwriter /
    sys.stdout.flush，整轮汇总丢失、job 判红）。恢复（dup2）能救「已经关掉」的
    情况，但若关闭发生在某次 logreport flush 之前仍会崩；最稳的是不让它被关。
    只拦「仍指向启动时那份文件」的 fd：某个库用 open() 抢到空闲 fd 1 后再关闭
    自己打开的文件是合法的，不能误伤（见 safe_run._open_log_file）。
    """
    if getattr(os.close, "_yuleosh_std_fd_guard", False):
        return

    def _same_file(fd: int, backup: int) -> bool:
        try:
            a = os.fstat(fd)
            b = os.fstat(backup)
        except OSError:
            return False
        return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)

    def _close(fd, _orig=_ORIG_OS_CLOSE):
        backup = _STD_FD_BACKUP.get(fd)
        if fd in (0, 1, 2) and backup is not None and _same_file(fd, backup):
            try:
                log_path = Path(tempfile.gettempdir()) / "yuleosh-pytest-std-fd.log"
                with log_path.open("a", encoding="utf-8") as fh:
                    import traceback

                    fh.write(f"=== os.close({fd}) blocked ===\n")
                    fh.write("".join(traceback.format_stack()[-8:]))
            except OSError:
                pass
            try:
                warnings.warn(
                    f"有代码尝试 os.close({fd})（标准 fd），已拒绝；"
                    f"调用栈见 {tempfile.gettempdir()}/yuleosh-pytest-std-fd.log",
                    RuntimeWarning,
                    stacklevel=2,
                )
            except Exception:  # noqa: BLE001
                pass
            return None
        return _orig(fd)

    _close._yuleosh_std_fd_guard = True
    os.close = _close


_install_std_fd_close_guard()


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_logreport(report):
    """在 terminal 打印前修复标准 fd。

    CI 实测崩溃点：某个用例在 call 阶段关掉了 fd 1 → 紧接着
    ``call_and_report`` → ``terminal.pytest_runtest_logreport`` → ``flush()``
    抛 ``OSError: [Errno 9] Bad file descriptor``，整轮 INTERNALERROR。
    tryfirst 保证本钩子先于 terminal 插件执行。
    """
    repaired = _repair_std_fds()
    if repaired:
        try:
            warnings.warn(
                f"标准 fd {repaired} 在 {report.nodeid} 的 {report.when} 报告前已被关闭，"
                "已从启动副本恢复；请定位并修复关闭方",
                RuntimeWarning,
                stacklevel=1,
            )
        except Exception:  # noqa: BLE001
            pass


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item, nextitem):
    """跑完每个用例后修复被误关的标准 fd，并把肇事用例报成 warning。"""
    try:
        return (yield)
    finally:
        repaired = _repair_std_fds()
        if repaired:
            try:
                warnings.warn(
                    f"标准 fd {repaired} 在 {item.nodeid} 后被关闭，已从启动副本恢复；"
                    "请定位并修复关闭方（否则 CI terminalwriter.flush 会 INTERNALERROR）",
                    RuntimeWarning,
                    stacklevel=1,
                )
            except Exception:  # noqa: BLE001 — 诊断输出绝不能再让会话崩溃
                pass


# Require a test JWT secret so auth modules don't raise at import time.
# The exact value is irrelevant for tests; any non-empty string works.
os.environ.setdefault("YULEOSH_JWT_SECRET", "test-jwt-secret-for-ci-only-not-for-production")

# ---------------------------------------------------------------------------
# Auth config must be frozen in its default (enabled) state (2026-11-08)
# ---------------------------------------------------------------------------
# ``yuleosh/ui/auth.py`` reads YULEOSH_AUTH_DISABLED once at import time and
# exposes the boolean ``AUTH_ENABLED``; ``ui/server.py`` then copies it via
# ``from ... import AUTH_ENABLED``.  test_ui_server.py sets
# YULEOSH_AUTH_DISABLED=1 in an autouse fixture, so if that file happens to be
# the first to import the server module (random order), AUTH_ENABLED stays
# False for the whole session and every later "expect 401" test sees 200.
# Import the module here — before any test module — with the env neutralised.
# 注意：不再在此做 sys.path 引导（pytest.ini 已有 pythonpath=src，重复
# bootstrap 会被 test_v380_a5_cli_split 的残留守卫判红）。
os.environ.pop("YULEOSH_AUTH_DISABLED", None)
import yuleosh.ui.auth  # noqa: E402,F401  — freeze AUTH_ENABLED=True baseline

# 基线 API_KEY：autouse fixture 用它把 auth 模块恢复到会话初始值。
_BASELINE_API_KEY = yuleosh.ui.auth.API_KEY

# NOTE (v3.12.x CI 真跑修复): OSH_HOME 不在此全局设置。
# 曾尝试 per-process 隔离 (yuleosh-pytest-<pid>) 防 event_bus 污染 /tmp，
# 但副作用是 test_api.py 等模块用 setdefault 自己设 OSH_HOME=repo 根时
# 被 conftest 抢占，导致 docs/spec.md 相对解析失败（11 errors）。
# /tmp 污染的真正根因已在 loop_engine/event_bus.py 修复：
# EventQueuePersistence 默认路径改为 _default_persistence_path()
# （OSH_HOME 优先，否则 tempfile 隔离目录），不再裸写 /tmp/.yuleosh。


# ---------------------------------------------------------------------------
# Sessions-root isolation (2026-09-23)
# ---------------------------------------------------------------------------
# 每次 pipeline run 会在 sessions 根下建一个目录。该根原为
# ``<OSH_HOME>/.osh/sessions``，而 test_api.py 在模块导入期就用 setdefault
# 把 OSH_HOME 钉到仓库根（进程级）—— 于是每个构造过 PipelineSession 的测试
# 都往仓库自己的 ``.osh/sessions`` 里漏一个目录。实测代价：3611 个残留目录，
# 占历史上出现过的全部 session 的 99.6%（字节数可忽略，但拖慢
# api/artifacts.py 的 O(N) 扫描）。
#
# 这里用 ``OSH_SESSIONS_DIR`` 单独重定向 sessions 根，**不动 OSH_HOME**，
# 所以 test_api.py 依赖的相对路径解析不受影响（上次直接抢占 OSH_HOME 的
# 尝试坏掉了 11 个测试）。临时根保持 ``<project>/.osh/sessions`` 的层级形态，
# 因为 PipelineSession.to_dict 会向上追溯三层反推 project_dir。
_SESSIONS_TMP: str | None = None
if not os.environ.get("OSH_SESSIONS_DIR", "").strip():
    _SESSIONS_TMP = tempfile.mkdtemp(prefix="yuleosh-pytest-sessions-")
    os.environ["OSH_SESSIONS_DIR"] = str(
        Path(_SESSIONS_TMP) / "project" / ".osh" / "sessions"
    )
    Path(os.environ["OSH_SESSIONS_DIR"]).mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Store DB isolation (2026-12-16)
# ---------------------------------------------------------------------------
# ``Store`` 默认把 SQLite 放在 ``<OSH_HOME>/.yuleosh/store.db``，而测试进程的
# OSH_HOME 会被 test_api.py 在模块导入期钉到仓库根（进程级）。结果是一次
# 跑测就把 provider 密钥类数据写进**仓库**的数据库，并跨文件互相污染：实测
# test_secrets / test_desktop_api 写入的 OpenAI 兼容端点配置，让后续
# provider_fallback 单测把 openai 当成「已配置可用」而绕过 mock 兜底
# （pytest-randomly 乱序时表现为随机红）。
#
# 这里把**默认** DB 指向会话级临时文件；显式 monkeypatch.setenv("YULEOSH_DB")
# 的测试不受影响（结束后自动恢复为这里设置的值）。
if not os.environ.get("YULEOSH_DB", "").strip():
    _STORE_TMP = tempfile.mkdtemp(prefix="yuleosh-pytest-store-")
    os.environ["YULEOSH_DB"] = str(Path(_STORE_TMP) / "store.db")


# ---------------------------------------------------------------------------
# Mock-path tripwire (2026-09-23)
# ---------------------------------------------------------------------------
# 背景：``api/pipeline.py::_run_orchestrator_job`` 把 project_dir 导出为
# **进程级** ``os.environ["OSH_HOME"]``。当 project_dir 来自被 patch 掉的
# ``yuleosh.api.pipeline.Path``（测试里常见写法 ``return_value=MagicMock()``）
# 时，它的 ``str()`` 就是 ``<MagicMock name='mock.resolve().parent.parent' id=...>``，
# 随后 ``store.py`` 的 ``Path(db).parent.mkdir(parents=True, exist_ok=True)``
# 会在 CWD 真建出同名目录。实测累计 **100+ 个**（仓库根 89 + projects/ 12），
# 污染 ``projects/`` 的项目发现与磁盘扫描，且随每次跑测试再生。
#
# 这里不改变任何测试行为，只**记录**「往真实文件系统写 MagicMock 路径」的调用，
# 并在会话末尾按测试归因打印，把静默污染变成可见信息。
# 设 ``OSH_ALLOW_MOCK_PATHS=1`` 可完全关闭（不包装，无开销）。
_MOCK_PATH_HITS: list = []
_MOCK_PATH_SILENT = bool(os.environ.get("OSH_ALLOW_MOCK_PATHS"))
_MOCK_PATH_ORIG: dict = {}


def _install_mock_path_tripwire() -> None:
    """Wrap FS-creating calls so a MagicMock-derived path is never silent."""
    if _MOCK_PATH_SILENT:
        return

    import functools
    import pathlib
    import traceback

    orig_mkdir = pathlib.Path.mkdir
    if getattr(orig_mkdir, "_yuleosh_mock_guard", False):
        return
    orig_touch = pathlib.Path.touch
    orig_makedirs = os.makedirs
    _MOCK_PATH_ORIG.update(mkdir=orig_mkdir, touch=orig_touch, makedirs=orig_makedirs)

    def _note(target, kind: str) -> None:
        frames = [
            f for f in traceback.format_stack()[:-3]
            if "/tests/" in f or "/src/" in f
        ]
        _MOCK_PATH_HITS.append(
            (
                os.environ.get("PYTEST_CURRENT_TEST", "<no-test>").split(" (")[0],
                f"[{kind}] {target}",
                "".join(frames[-3:]),
            )
        )

    @functools.wraps(orig_mkdir)
    def _mkdir(self, *a, **k):
        if "<MagicMock" in str(self):
            _note(self, "Path.mkdir")
        return orig_mkdir(self, *a, **k)

    @functools.wraps(orig_touch)
    def _touch(self, *a, **k):
        if "<MagicMock" in str(self):
            _note(self, "Path.touch")
        return orig_touch(self, *a, **k)

    @functools.wraps(orig_makedirs)
    def _makedirs(name, *a, **k):
        if "<MagicMock" in str(name):
            _note(name, "os.makedirs")
        return orig_makedirs(name, *a, **k)

    _mkdir._yuleosh_mock_guard = True
    pathlib.Path.mkdir = _mkdir
    pathlib.Path.touch = _touch
    os.makedirs = _makedirs


def _report_mock_path_hits() -> None:
    """Print (and warn about) MagicMock paths that reached the real FS."""
    if _MOCK_PATH_ORIG.get("mkdir") is not None:
        import pathlib

        pathlib.Path.mkdir = _MOCK_PATH_ORIG["mkdir"]
        pathlib.Path.touch = _MOCK_PATH_ORIG["touch"]
        os.makedirs = _MOCK_PATH_ORIG["makedirs"]

    if not _MOCK_PATH_HITS:
        return
    by_test: dict = {}
    for tid, path, stack in _MOCK_PATH_HITS:
        by_test.setdefault(tid, []).append((path, stack))

    # 收尾阶段 stdout 的 fd 可能已被 capture 插件关闭，print 会抛
    # OSError: Bad file descriptor。诊断输出绝不能让整个 pytest 会话崩溃
    # （CI 上表现为 exit code 120 且丢失全部汇总）。
    try:
        _emit_mock_path_report(by_test)
    except (OSError, ValueError):
        pass


def _emit_mock_path_report(by_test: dict) -> None:
    """打印 mock-path 命中报告；调用方负责兜住 stdout 不可写的异常。"""
    print("\n" + "=" * 78)
    print(f"[mock-path] 检测到 {len(_MOCK_PATH_HITS)} 次「MagicMock 路径落盘」"
          f"，来自 {len(by_test)} 个测试")
    print("=" * 78)
    for tid, entries in sorted(by_test.items()):
        print(f"\n● {tid}  ({len(entries)} 次)")
        seen = set()
        for path, _ in entries:
            if path in seen:
                continue
            seen.add(path)
            print(f"    {path}")
        print("    调用栈:")
        for line in entries[0][1].strip().splitlines():
            print("      " + line.strip())
    print("\n修法见 tests/conftest.py 注释；确需静默：OSH_ALLOW_MOCK_PATHS=1")
    print("=" * 78)


_install_mock_path_tripwire()


# ---------------------------------------------------------------------------
# Evidence-pack leak guard (2026-09-23)
# ---------------------------------------------------------------------------
# 背景：``OSH_HOME`` 在同一进程里有**两份真值** —— 模块级常量（import 期快照）
# 与 ``os.environ["OSH_HOME"]``（运行时可改）。dashboard 的证据生成把 bundle
# 位置交给 ``dashboard.OSH_HOME``、把写入目标交给 ``api.OSH_HOME``，两个快照
# 一旦分叉，测试隔离就失效：生成的证据包落进**仓库**。实测两处落点：
#
#   - ``.osh/evidence/``      ：env 指向仓库根时（收集期 test_api.py 会这样钉）
#   - ``src/.osh/evidence/``  ：env 未设时（``api.PROJECT_ROOT`` 实为 ``src``）
#
# 累计 46 个空壳包（174B / ~890B）外加 ``compliance-pack.zip``；``src`` 那处
# 自 09-02 起漏了两周。根因已在 ``yuleosh.api.resolve_osh_home`` 修掉（隔离
# 现在真正生效），这里只再加一道**自愈网**：会话开始记录两处目录的包集合，
# 结束时把**本会话新增**的包清掉并逐条打印。
#
# 判据是「跑测试期间新出现在源码仓库里的 compliance-pack」—— 合法证据包只会
# 落在项目目录或服务端 OSH_HOME，不可能在跑测试时落进源码树。设
# ``OSH_ALLOW_EVIDENCE_WRITES=1`` 可关闭（不记录、不清扫，零开销）。
_REPO_ROOT_DIR = Path(__file__).resolve().parent.parent
_EVIDENCE_ROOTS = (
    _REPO_ROOT_DIR / ".osh" / "evidence",
    _REPO_ROOT_DIR / "src" / ".osh" / "evidence",
)
_EVIDENCE_GUARD_OFF = bool(os.environ.get("OSH_ALLOW_EVIDENCE_WRITES"))
_EVIDENCE_BEFORE: dict = {}


def _snapshot_repo_evidence() -> dict:
    return {
        root: ({p.name for p in root.glob("compliance-pack*.zip")} if root.is_dir() else set())
        for root in _EVIDENCE_ROOTS
    }


def pytest_configure(config):
    """Record the repo's evidence-pack inventory before any test runs."""
    if not _EVIDENCE_GUARD_OFF:
        _EVIDENCE_BEFORE.update(_snapshot_repo_evidence())


def _sweep_evidence_leaks() -> list:
    """Delete packs that *this session* wrote into the source tree."""
    if _EVIDENCE_GUARD_OFF or not _EVIDENCE_BEFORE:
        return []
    removed = []
    for root, before in _EVIDENCE_BEFORE.items():
        for name in sorted(_snapshot_repo_evidence().get(root, set()) - before):
            try:
                (root / name).unlink()
                removed.append(str((root / name).relative_to(_REPO_ROOT_DIR)))
            except OSError:
                pass
    return removed


def _sweep_mock_path_pollution() -> int:
    """删除本会话（及历史遗留）落在仓库里的 ``<MagicMock ...>`` 目录。

    只匹配名字以 ``<MagicMock`` 开头的目录，且限定在仓库根与 ``projects/``
    两处（实测只有这两处出现过）。这是**自愈**措施：即便某个测试仍然把
    Mock 的 repr 当路径落盘，跑完也不会留在仓库里。
    """
    if _MOCK_PATH_SILENT:
        return 0
    repo_root = Path(__file__).resolve().parent.parent
    removed = 0
    for parent in (repo_root, repo_root / "projects"):
        if not parent.is_dir():
            continue
        for child in parent.glob("<MagicMock*"):
            if child.name.startswith("<MagicMock") and child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
    return removed


def pytest_sessionfinish(session, exitstatus):
    """Drop the throwaway sessions root once the run is over."""
    _repair_std_fds()  # 先修复标准 fd，否则下面的诊断也写不出去
    _report_std_fd_repairs()
    _report_mock_path_hits()
    swept = _sweep_mock_path_pollution()
    if swept:
        print(f"[mock-path] 已自动清扫 {swept} 个 <MagicMock ...> 污染目录")
    leaked = _sweep_evidence_leaks()
    if leaked:
        print(f"[evidence-leak] 已自动清扫 {len(leaked)} 个漏进仓库的证据包：" + ", ".join(leaked))
    if _SESSIONS_TMP:
        shutil.rmtree(_SESSIONS_TMP, ignore_errors=True)


def pytest_unconfigure(config):
    """会话收尾：pytest 在 ``_console_main`` 里 flush stdout，先确保 fd 可用。"""
    _repair_std_fds()


@pytest.fixture(autouse=True)
def _isolate_auth_module_state():
    """每个测试前把鉴权模块恢复到默认（fail-closed）状态。

    背景（2026-11-08 全量随机序）:
    - test_v370_track1_track4 的 reload 用例在 YULEOSH_AUTH_DISABLED=1 下
      ``importlib.reload(yuleosh.ui.auth/server)``，测试结束只由 monkeypatch
      恢复 env，模块级 ``AUTH_ENABLED`` 仍是 False。
    - 之后的 401 用例（test_coverage_phase2/3_lowcov、test_v380_a3_routes_unify
      等）于是拿到 local-dev 用户，断言 404/200 == 401 失败。
    这里在每个测试前重置模块级常量；测试内部若自行 reload/patch 不受影响。
    """
    import sys

    from yuleosh.ui import auth as auth_mod

    auth_mod.AUTH_ENABLED = True
    auth_mod.API_KEY = _BASELINE_API_KEY
    for module_name in ("yuleosh.ui.server", "yuleosh.api.middleware"):
        module = sys.modules.get(module_name)
        if module is not None:
            module.AUTH_ENABLED = True
    yield


_ENV_BASELINE: dict | None = None


@pytest.fixture(autouse=True)
def _isolate_process_state():
    """每个测试前后恢复进程级状态（env / cwd），防止跨测试泄漏。

    背景:
    - 部分用例直接 ``os.environ["OSH_HOME"] = ...``，异常路径或提前返回时
      未恢复 → 后续 test_api.py 把 docs/spec.md 解析到 /tmp（11 errors），
      Store 单例指向残留临时库。
    - 后台线程（api/pipeline.py 的 orchestrator job）会在测试结束后才写
      ``OSH_HOME``，因此**用例开始前也要纠正一次**，否则泄漏恰好落进下一个
      用例（实测让 run_c_test_suite / test_api 随机红）。
    - 少数用例 ``os.chdir`` 后未恢复 → 相对路径解析错位。

    这里以「收集期结束后的进程环境」为基线做全量快照/恢复，不改变单个测试
    内部行为（用例内 monkeypatch / 直接赋值仍然照常生效）。
    """
    global _ENV_BASELINE
    if _ENV_BASELINE is None:
        _ENV_BASELINE = dict(os.environ)
    baseline = _ENV_BASELINE

    def _restore_env() -> None:
        for k in set(os.environ) - set(baseline):
            os.environ.pop(k, None)
        for k, v in baseline.items():
            if os.environ.get(k) != v:
                os.environ[k] = v

    _restore_env()  # 先纠正上一个用例 / 后台线程留下的泄漏
    saved_cwd = os.getcwd()
    try:
        yield
    finally:
        _restore_env()
        try:
            os.chdir(saved_cwd)
        except OSError:  # 目录在测试中被删除时忽略
            pass
        # 清理测试内新建的 KG store 缓存（OSH_HOME 变化后模块级单例仍指向
        # 旧临时目录，导致 step_merge_gate 等拿到脏路径）。
        #
        # 注意: yuleosh.pipeline.session._store 是**导入期创建**的单例
        # （session.py:34-45，全模块无懒加载入口），不能放进这里删除 ——
        # 一旦 delattr，后续所有 _save() 调用永久 NameError，
        # 且 mock.patch("yuleosh.pipeline.session._store") 在 setup 阶段即
        # AttributeError。2026-11-08 曾误加入，导致 CI 22 failed + 73 errors。
        from yuleosh.knowledge_graph import store as _kg_store

        for attr in ("_store", "_session", "_instance", "_current_session"):
            if hasattr(_kg_store, attr):
                try:
                    delattr(_kg_store, attr)
                except Exception:
                    pass


@pytest.fixture(autouse=True)
def _isolate_sys_align_strict(monkeypatch):
    """P1 收口后 SYS→SWE 对齐默认开启阻断 —— 测试集统一与对齐解耦。

    背景: ``PipelineSession`` 默认 ``project_dir=cwd``（仓库根, 自带真实
    ``docs/system-requirements.md`` 含 SYS-REQ-001..006）。P1 把对齐改为
    默认强制后, 任何从仓库根跑 spec-check / 全管线的测试都会误命中仓库根
    SYS 需求而失败（假绿→真阻断的测试环境副作用）。

    对策: 除专属对齐测试 ``test_sys_req002_strict_align.py``（其用例用
    ``monkeypatch.delenv`` 显式清除 env 以验证默认开启行为）外, 全测试集
    统一置 ``OSH_SYS_ALIGN_STRICT=0`` 临时放行, 使对齐默认开启的真实行为
    仅由该专属测试覆盖, 不污染其它功能测试。

    注意: 这不改变产品默认（仍默认开启）; 仅隔离测试对仓库根文档的继承。
    """
    monkeypatch.setenv("OSH_SYS_ALIGN_STRICT", "0")


@pytest.fixture(autouse=True)
def _isolate_global_registries():
    """每个测试后恢复单例注册表，防跨测试污染（2026-08-19）。

    背景：RulesetRegistry / ScannerRegistry 是模块级单例，测试内
    register(make_default=True) 会永久改写 _default / _registry，
    泄漏到后续测试。实证案例：test_rulesets.py::test_make_default_overrides
    注册 Second 为默认 → review_misra 的 GSCR 翻译拿到无
    translate_violations 的实例 → gscr-report.json 静默缺失
    （全量回归 -x 才暴露，单独跑单文件全绿）。

    恢复策略：
    - ScannerRegistry：自带 reset()（清空 + 重建 5 个内置适配器）。
    - RulesetRegistry：_instance=None 重建后是空注册表（内置注册只在
      registry.py 模块导入时执行一次），必须显式重注册 4 个内置规则集，
      与 registry.py 模块级 _registry 一致。
    """
    yield
    from yuleosh.ci.rulesets import (
        GscCppRuleSet,
        GscCRuleSet,
        GscrCompositeRuleSet,
        MisraC2023RuleSet,
        RulesetRegistry,
    )
    from yuleosh.ci.scanners import ScannerRegistry

    ScannerRegistry().reset()
    RulesetRegistry._instance = None
    _reg = RulesetRegistry()
    _reg.register(MisraC2023RuleSet)
    _reg.register(GscCRuleSet)
    _reg.register(GscCppRuleSet)
    _reg.register(GscrCompositeRuleSet, make_default=True)

    # Store / KGStore 单例清理（2026-08-25）: 单例 key 是 db_path 或 "default"，
    # db 路径来自 OSH_HOME env。全量随机序下，其他测试写入 OSH_HOME 后
    # Store() 会缓存指向临时 db 的实例，泄漏到后续测试（实证:
    # test_v380_a6_dashboard_f2 全量失败、单独通过）。此处每测试后重置，
    # 与 test_coverage_phase9_billing_user.py 的手动清理模式一致。
    try:
        from yuleosh.store import Store
        Store._instances = {}
    except Exception:  # noqa: BLE001 — store 可选，清理失败不阻断
        pass
    try:
        from yuleosh.knowledge_graph.store import KGStore
        KGStore._instances = {}
    except Exception:  # noqa: BLE001
        pass


def pytest_collection_modifyitems(config, items):
    """Skip perf-marked tests unless explicitly requested.

    Perf tests (test_kg_performance, test_perf_baseline, test_kb_dedup_perf)
    run benchmarks against the real 28MB knowledge-graph DB and can take
    minutes. They are isolated behind the ``perf`` marker:

      - Default suite:        perf tests are skipped (fast, no hang)
      - Explicit perf run:    pytest -m perf tests/test_kg_performance.py
                              or RUN_PERF=1 pytest tests/...
    """
    if os.environ.get("RUN_PERF"):
        return
    marker_expr = config.getoption("-m", default="")
    if "perf" in (marker_expr or "").split():
        return
    skip_perf = __import__("pytest").mark.skip(
        reason="perf/benchmark test — run with '-m perf' or RUN_PERF=1"
    )
    for item in items:
        if "perf" in item.keywords:
            item.add_marker(skip_perf)
