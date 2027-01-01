"""架构文档定点补写（Phase 1.3，2027-01-02）。

确定性验证判红时**整篇重写**代价高，还会把已经通过的部分写坏（模型对同一
spec 的重写结果不稳定）。这里只补验证指出的最小缺口：

* **缺章节** → 逐章生成后追加（一次短输出，不会被 ``max_tokens`` 截断）；
* **Design Units 表缺行 / 缺需求覆盖 / 列名不合规** → 只让模型重出这一张
  表，再由本模块**确定性渲染并替换**。不能追加第二张表：``_parse_table_under``
  只读标题下第一张表，追加等于没写。
* **设计单元 ID 不合法** → 先按约定归一（重编 ``DES-<域>-<序号>``），仍不
  合法的行丢弃，不让一行脏数据把整张表判红。

补完后重新跑同一个确定性验证；仍失败就原样交回上层 fail-closed —— 绝不写
「看起来补过」的假绿。
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Sequence

from yuleosh.pipeline.session import PipelineSession

log = logging.getLogger("pipeline.doc_repair")

#: Design Units 表的规范列（渲染时逐字使用，避免列名漂移）
DESIGN_UNIT_COLUMNS = ("DES-ID", "Module", "Satisfies", "Interfaces")

#: 验证失败里与 Design Units 表相关的检查项
_DESIGN_UNIT_CHECKS = frozenset({
    "design_units_table_columns",
    "design_rows_complete",
    "design_units_unique",
    "design_units_present",
    "all_requirements_covered",
    "no_unknown_requirements",
})

#: 表结构最多请求两次：第一次全量重出，第二次只针对仍未覆盖的需求
MAX_DESIGN_UNIT_CALLS = 2
#: 补写轮数：一轮足够，多轮会变成「反复猜测」而不是定点修复
MAX_REPAIR_ROUNDS = 1
#: 缺失章节上限。超过这个数量说明产物压根不是架构文档（整篇重写才是对的），
#: 定点补写只会把一堆空章节拼在一起 —— 交回上层失败/重试路径。
MAX_MISSING_SECTIONS = 2

_REQ_TOKEN_RE = re.compile(r"\b[A-Za-z]{2,8}(?:-[A-Za-z]{2,8})?-\d+(?:\.\d+)?\b")
_SEPARATOR_CELL_RE = re.compile(r"^:?-{2,}:?$")
_DESIGN_ID_RE = re.compile(r"^DES-(?:[A-Z0-9]+-)*\d{3}$")

_DESIGN_UNIT_RULES = (
    "1. 只输出一张 Markdown 表，不要标题、解释、代码块或前后缀文字；\n"
    "2. 表头必须逐字为：| DES-ID | Module | Satisfies | Interfaces |；\n"
    "3. 每行一个设计单元；DES-ID 形如 DES-<域>-<三位序号>，例如 DES-POS-001；\n"
    "4. Satisfies 列用逗号分隔需求 ID，**只能**取用下方清单里的 ID，不得发明；\n"
    "5. 清单里的每一条需求 ID 都必须至少出现在某一行的 Satisfies 中；\n"
    "6. 单元格内不要使用反引号、粗体、换行或竖线。\n"
)


def _strip_cell(cell: str) -> str:
    """去掉单元格里的行内标记：反引号 / 粗体 / 斜体。"""
    text = cell.strip().replace("`", "")
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"__(.+?)__", r"\1", text)
    return text.strip()


def _section_present(text: str, keyword: str) -> bool:
    key = keyword.lower()
    return any(
        key in line.strip().lower()
        for line in text.splitlines()
        if re.match(r"^#{1,6}\s+", line.strip())
    )


def _parse_markdown_table(text: str) -> list[list[str]]:
    """Parse the first table found in ``text`` into rows of stripped cells."""
    rows: list[list[str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [_strip_cell(c) for c in stripped.strip("|").split("|")]
        if cells and all(_SEPARATOR_CELL_RE.match(c or "-") for c in cells):
            continue  # 表头分隔行
        rows.append(cells)
    return rows


def _ids_in(cell: str) -> list[str]:
    return [m.group(0).upper() for m in _REQ_TOKEN_RE.finditer(cell or "")]


def _render_table(rows: Sequence[Sequence[str]]) -> str:
    header = "| " + " | ".join(DESIGN_UNIT_COLUMNS) + " |"
    separator = "|" + "|".join(["---"] * len(DESIGN_UNIT_COLUMNS)) + "|"
    body = [
        "| " + " | ".join(cell for cell in row) + " |"
        for row in rows
    ]
    return "\n".join([header, separator, *body])


def _normalize_rows(
    raw_rows: Sequence[Sequence[str]],
    allowed_ids: Sequence[str],
    contract_modules: Sequence[str] = (),
) -> list[list[str]]:
    """Web 模型输出 → 能通过 ``verify_architecture`` 的规范行。

    ``contract_modules`` 非空时（spec 声明了接口契约），Module 只能取契约里
    声明的模块，Interfaces 列必须写出对应头文件 —— 架构与契约同名是确定性
    事实，不该交给模型猜。
    """
    allowed = {rid.upper() for rid in allowed_ids if rid}
    declared = [m for m in contract_modules if m]
    declared_set = set(declared)
    normalized: list[list[str]] = []
    used: set[str] = set()
    for cells in raw_rows:
        padded = [_strip_cell(c) for c in cells] + [""] * (
            len(DESIGN_UNIT_COLUMNS) - len(cells)
        )
        des_id, module, satisfies, interfaces = (
            padded[0].upper(), padded[1], padded[2], padded[3]
        )
        if not des_id or "DES" not in des_id:
            continue  # 表头 / 噪声行
        if not _DESIGN_ID_RE.match(des_id):
            des_id = f"DES-{len(normalized) + 1:03d}"
        if des_id in used:
            continue
        known = [rid for rid in _ids_in(satisfies) if rid in allowed]
        if not known:
            continue  # 没有可追溯需求的孤儿行，留着也会判 no_unknown_requirements
        module = module.strip() or _declared_module_in(interfaces, declared) or _domain_of(des_id)
        if declared_set and module not in declared_set:
            recovered = _declared_module_in(interfaces, declared)
            if not recovered:
                continue  # 契约里没有的模块，落盘时根本没有头文件可编译
            module = recovered
        interfaces = _ensure_header(module, interfaces, declared_set)
        used.add(des_id)
        normalized.append([des_id, module, ", ".join(known), interfaces])
    return normalized


def _declared_module_in(cell: str, declared: Sequence[str]) -> str:
    """单元格里提到的契约模块（``ScmPwr.h`` → ``ScmPwr``）。"""
    for module in declared:
        if re.search(rf"\b{re.escape(module)}(?:\.h)?\b", cell or ""):
            return module
    return ""


def _ensure_header(module: str, interfaces: str, declared: set[str]) -> str:
    """Interfaces 列必须出现 ``<Module>.h``（契约贯通的最小证据）。"""
    if module not in declared:
        return interfaces
    header = f"{module}.h"
    if header in interfaces:
        return interfaces
    return f"{header} {interfaces}".strip()


def _domain_of(des_id: str) -> str:
    parts = des_id.split("-")
    return parts[1].lower() if len(parts) > 2 else "general"


def _contract_modules(spec_content: str) -> list[str]:
    """spec 声明的接口模块（无契约时为空，补写就不受契约约束）。"""
    try:
        from yuleosh.pipeline.spec_contract import parse_interfaces

        return [iface.module for iface in parse_interfaces(spec_content or "")]
    except Exception:  # noqa: BLE001 - 契约解析失败按"无契约"处理
        return []


def _covered_by(rows: Sequence[Sequence[str]]) -> set[str]:
    covered: set[str] = set()
    for row in rows:
        covered.update(_ids_in(row[2]))
    return covered


def _current_table(text: str, keyword: str) -> str:
    """Return the first table under a heading containing ``keyword`` (raw text)."""
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^#{1,6}\s+", line) and keyword.lower() in line.lower():
            start = i + 1
            break
    if start is None:
        return ""
    collected: list[str] = []
    for i in range(start, len(lines)):
        if lines[i].lstrip().startswith("|"):
            collected.append(lines[i])
        elif collected:
            break
    return "\n".join(collected)


def _replace_table_under(text: str, keyword: str, table: str) -> str:
    """把 ``keyword`` 标题下的第一张表换成 ``table``；没有表就插到标题后；
    连标题都没有就追加一个新章节。"""
    lines = text.splitlines()
    heading_idx = None
    for i, line in enumerate(lines):
        if re.match(r"^#{1,6}\s+", line) and keyword.lower() in line.lower():
            heading_idx = i
            break
    if heading_idx is None:
        return (
            text.rstrip("\n")
            + f"\n\n## {keyword.title()}\n\n{table}\n"
        )

    table_start = None
    for i in range(heading_idx + 1, len(lines)):
        if lines[i].lstrip().startswith("|"):
            table_start = i
            break
        if re.match(r"^#{1,6}\s+", lines[i]):
            break  # 下一个标题前没有表 —— 插在标题后

    if table_start is None:
        new_lines = lines[: heading_idx + 1] + [""] + table.splitlines() + [""] + lines[heading_idx + 1:]
    else:
        table_end = table_start
        while table_end < len(lines) and lines[table_end].lstrip().startswith("|"):
            table_end += 1
        new_lines = lines[:table_start] + table.splitlines() + lines[table_end:]
    return "\n".join(new_lines).rstrip("\n") + "\n"


def _design_units_request(
    session: PipelineSession,
    spec_content: str,
    requirement_ids: Sequence[str],
    current_table: str,
    focus_ids: Sequence[str],
    system_prompt: str,
    contract_modules: Sequence[str] = (),
    *,
    call_llm,
) -> list[list[str]]:
    focus = ""
    if focus_ids:
        focus = (
            "\n## 上一版仍遗漏的需求（必须逐条落进 Satisfies）\n"
            + "\n".join(f"- {rid}" for rid in focus_ids)
            + "\n"
        )
    contract = ""
    if contract_modules:
        contract = (
            "\n## 模块与头文件（Module 列只能取这些值，Interfaces 列必须写对应头文件）\n"
            + "\n".join(f"- {m} → {m}.h" for m in contract_modules)
            + "\n"
        )
    prompt = (
        "## 需求清单（Satisfies 只能取用这些 ID）\n"
        + "\n".join(f"- {rid}" for rid in requirement_ids)
        + "\n\n## 当前 Design Units 表（可复用，但必须补全）\n"
        + (current_table or "（当前没有表）")
        + "\n"
        + contract
        + focus
        + "\n## 本次任务：重出 Design Units 表\n"
        + _DESIGN_UNIT_RULES
    )
    if spec_content:
        prompt = "## 需求文档摘要\n```\n" + spec_content[:6000] + "\n```\n\n" + prompt
    result = call_llm(session, system_prompt, prompt, max_tokens=6000)
    return _parse_markdown_table(str((result or {}).get("content", "") or ""))


def _repair_design_units(
    session: PipelineSession,
    text: str,
    spec_content: str,
    requirement_ids: Sequence[str],
    system_prompt: str,
    contract_modules: Sequence[str] = (),
    *,
    call_llm,
) -> str:
    """让模型重出 Design Units 表并确定性替换；返回新的文档文本。"""
    current = _current_table(text, "design units")
    focus: list[str] = []
    rows: list[list[str]] = []
    for attempt in range(MAX_DESIGN_UNIT_CALLS):
        raw = _design_units_request(
            session, spec_content, requirement_ids, current, focus, system_prompt,
            contract_modules, call_llm=call_llm,
        )
        rows = _normalize_rows(raw, requirement_ids, contract_modules)
        missing = [rid for rid in requirement_ids if rid not in _covered_by(rows)]
        if rows and not missing:
            break
        focus = missing
        log.warning(
            "doc_repair: Design Units 第 %d 次重出后仍缺 %d 条需求（%s）",
            attempt + 1, len(missing), ", ".join(missing[:8]) or "-",
        )
    if not rows:
        log.warning("doc_repair: Design Units 重出后没有可用行 — 保留原表")
        return text
    return _replace_table_under(text, "design units", _render_table(rows))


def _append_missing_sections(
    session: PipelineSession,
    text: str,
    missing: Sequence[str],
    system_prompt: str,
    user_prompt: str,
    *,
    call_llm,
) -> str:
    """逐章补写缺失的必备章节（短输出，不会被截断）。"""
    from yuleosh.pipeline.sectioned import generate_section

    done = [
        line.strip().lstrip("#").strip()
        for line in text.splitlines()
        if re.match(r"^#{1,6}\s+", line.strip())
    ]
    patched = text
    for section in missing:
        body = generate_section(
            session,
            "architecture",
            system_prompt,
            user_prompt,
            title=section,
            detail=f"补齐架构文档的 {section} 章节（与既有章节口径一致，不重复）",
            done_titles=done,
            max_tokens=6000,
            call_llm=call_llm,
        )
        if not body:
            log.warning("doc_repair: 章节「%s」补写为空 — 跳过", section)
            continue
        patched = patched.rstrip("\n") + "\n\n" + body.strip() + "\n"
        done.append(section)
    return patched


def repair_architecture_document(
    session: PipelineSession,
    doc_path,
    *,
    call_llm,
    system_prompt: str = "",
    user_prompt: str = "",
    max_rounds: int = MAX_REPAIR_ROUNDS,
) -> dict:
    """按验证结论定点补写 architecture.md，返回补写后的验证结果。

    只补确定性能指出的缺口；补不动就原样返回失败结论（上层 fail-closed）。
    """
    from yuleosh.pipeline.internal_verification import (
        ARCH_REQUIRED_SECTIONS,
        _MOCK_PLACEHOLDER,
        _verification_spec,
        verify_architecture,
    )

    verdict = verify_architecture(session, doc_path)
    if verdict.get("status") == "passed":
        return verdict

    path = Path(doc_path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return verdict
    if _MOCK_PLACEHOLDER in text:
        return verdict

    spec_content, requirement_ids, _scenarios = _verification_spec(session)
    contract_modules = _contract_modules(spec_content)

    missing_at_start = [
        section for section in ARCH_REQUIRED_SECTIONS
        if not _section_present(text, section)
    ]
    if len(missing_at_start) > MAX_MISSING_SECTIONS:
        log.warning(
            "doc_repair: 缺 %d/%d 个必备章节（%s）— 产物不成形，交给上层重试而不是拼凑",
            len(missing_at_start), len(ARCH_REQUIRED_SECTIONS),
            ", ".join(missing_at_start),
        )
        return verdict

    for round_idx in range(max(1, max_rounds)):
        failing = {
            check["name"] for check in verdict.get("checks", [])
            if not check.get("passed")
        }
        repaired = text

        if failing & _DESIGN_UNIT_CHECKS:
            repaired = _repair_design_units(
                session, repaired, spec_content, requirement_ids,
                system_prompt, contract_modules, call_llm=call_llm,
            )

        missing_sections = [
            section for section in ARCH_REQUIRED_SECTIONS
            if not _section_present(repaired, section)
        ]
        if missing_sections:
            repaired = _append_missing_sections(
                session, repaired, missing_sections, system_prompt, user_prompt,
                call_llm=call_llm,
            )

        if repaired == text:
            log.warning("doc_repair: 第 %d 轮无可补内容 — 保持原文档", round_idx + 1)
            break

        path.write_text(repaired, encoding="utf-8")
        text = repaired
        verdict = verify_architecture(session, doc_path)
        log.info(
            "doc_repair: 第 %d 轮补写后验证 %s",
            round_idx + 1, verdict.get("status"),
        )
        if verdict.get("status") == "passed":
            break

    return verdict
