"""spec 的接口契约与状态所有权（确定性解析，2026-12-31）。

为什么需要这一层：之前所有"接口"信息都只存在于模型脑子里 —— 头文件由模型
写、目录由模型定，于是出现两类只能靠 repair 打磨的故障：

* **签名漂移**：同一模块在不同轮次/不同切片写出互相冲突的原型；
* **布局漂移**：实测把 ``SCM_Platform.c`` 直接丢在生成根目录，模块结构随机。

把接口与状态所有权搬进 spec（``### INTERFACE: <Module>`` + 所有权表格）后，
这两件事可以**确定性生成**：

1. 头文件由本模块按原型表渲染，模型只实现 ``.c``，签名没有漂移空间；
2. 文件布局由模块名决定（``<Module>/<Module>.h``），不再由模型即兴发挥；
3. 状态归属写在 spec 里，可审计"同一状态是否被多个模块各存一份"。

解析与渲染全为纯函数，无 LLM 参与，因此可复现、可单测。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

REQ_ID_RE = re.compile(r"\b[A-Za-z]{2,8}(?:-[A-Za-z]{2,8})?-\d+(?:\.\d+)?\b")

_INTERFACE_HEADING_RE = re.compile(
    r"^#{2,4}\s*(?:INTERFACE|接口契约?|接口)\s*[:：]\s*(?P<module>[A-Za-z_]\w*)\s*$",
    re.IGNORECASE,
)
# 仓库既有约定（spec_contracts.py 的抽取器只认这个）：`### <name>.h` + ```c```。
# 两套写法必须都能解析，否则会出现"spec 声明了契约、抽取到 0 个头"的自相矛盾。
_HEADER_HEADING_RE = re.compile(r"^#{2,4}\s+(?P<module>[A-Za-z0-9_]+)\.h\s*$")
_OWNERSHIP_HEADING_RE = re.compile(
    r"^#{2,4}\s*(?:.*(?:状态所有权|所有权|ownership).*)$", re.IGNORECASE
)
_ANY_HEADING_RE = re.compile(r"^#{1,4}\s")
_FENCE_RE = re.compile(r"^\s*```")
_REQ_COMMENT_RE = re.compile(r"@req\s*[:：]?\s*(?P<ids>[A-Za-z0-9\-.,\s]+)")
_PROTO_NAME_RE = re.compile(r"\b(?P<name>[A-Za-z_]\w*)\s*\(")


@dataclass
class Interface:
    """一个模块对外暴露的原型集合（来自 spec，不来自模型）。"""

    module: str
    prototypes: list[str] = field(default_factory=list)
    requirement_ids: list[str] = field(default_factory=list)

    @property
    def header_name(self) -> str:
        return f"{self.module}.h"

    def header_path(self) -> str:
        """``<Module>/<Module>.h`` —— 布局由模块名决定，不由模型决定。"""
        return f"{self.module}/{self.header_name}"

    def to_dict(self) -> dict:
        return {
            "module": self.module,
            "header_path": self.header_path(),
            "prototypes": list(self.prototypes),
            "requirement_ids": list(self.requirement_ids),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Interface":
        return cls(
            module=str(data.get("module", "")),
            prototypes=[str(p) for p in data.get("prototypes") or []],
            requirement_ids=[str(r) for r in data.get("requirement_ids") or []],
        )


@dataclass
class OwnedState:
    """一个状态的归属声明：只允许 ``owner`` 模块持有并修改它。"""

    state: str
    type: str
    owner: str
    initial: str = ""
    requirement_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "state": self.state,
            "type": self.type,
            "owner": self.owner,
            "initial": self.initial,
            "requirement_ids": list(self.requirement_ids),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "OwnedState":
        return cls(
            state=str(data.get("state", "")),
            type=str(data.get("type", "")),
            owner=str(data.get("owner", "")),
            initial=str(data.get("initial", "")),
            requirement_ids=[str(r) for r in data.get("requirement_ids") or []],
        )


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _req_ids(text: str) -> list[str]:
    ids: list[str] = []
    for match in REQ_ID_RE.finditer(text or ""):
        rid = match.group(0).upper()
        if rid not in ids:
            ids.append(rid)
    return ids


def _is_prototype(line: str) -> bool:
    body = line.strip()
    if not body or body.startswith(("#", "//", "/*", "*", "}")):
        return False
    if not body.endswith(";"):
        return False
    if "(" not in body:
        return False
    lowered = body.lower()
    return not lowered.startswith(("typedef", "struct", "union", "enum"))


def parse_interfaces(spec_content: str) -> list[Interface]:
    """解析 ``### INTERFACE: <Module>`` 段落里的 C 原型列表。

    ``// @req <ID>`` 注释紧邻其后的原型即归属该原型；整段内的 ``@req``
    也会并入模块级需求集合（便于切片归属）。
    """
    interfaces: dict[str, Interface] = {}
    current: Interface | None = None
    in_fence = False
    pending_reqs: list[str] = []

    for raw in (spec_content or "").splitlines():
        line = raw.rstrip()
        heading = _INTERFACE_HEADING_RE.match(line.strip())
        header_heading = _HEADER_HEADING_RE.match(line.strip())
        if heading or header_heading:
            module = (
                heading.group("module") if heading else header_heading.group("module")
            )
            current = interfaces.setdefault(module, Interface(module=module))
            in_fence, pending_reqs = False, []
            continue
        if current is None:
            continue
        if _ANY_HEADING_RE.match(line):
            current, in_fence, pending_reqs = None, False, []
            continue
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            # 段内的注释同样可以声明模块级需求
            for rid in _req_ids(line):
                if rid not in current.requirement_ids:
                    current.requirement_ids.append(rid)
            pending_reqs = []
            continue
        match = _REQ_COMMENT_RE.search(line)
        if match:
            pending_reqs = _req_ids(match.group("ids"))
            for rid in pending_reqs:
                if rid not in current.requirement_ids:
                    current.requirement_ids.append(rid)
            continue
        if _is_prototype(line):
            current.prototypes.append(_norm(line.split("//")[0]))
            for rid in pending_reqs:
                if rid not in current.requirement_ids:
                    current.requirement_ids.append(rid)
            pending_reqs = []

    return [iface for iface in interfaces.values() if iface.prototypes]


def parse_ownership(spec_content: str) -> list[OwnedState]:
    """解析状态所有权表格。

    期望列：``状态 | 类型 | 所有者 | 初值 | 需求``（列名可缺省"需求"）。
    """
    states: list[OwnedState] = []
    in_section = False
    for raw in (spec_content or "").splitlines():
        line = raw.strip()
        if _OWNERSHIP_HEADING_RE.match(line):
            in_section = True
            continue
        if not in_section:
            continue
        if _ANY_HEADING_RE.match(line):
            in_section = False
            continue
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 3:
            continue
        if all(re.fullmatch(r":?-{2,}:?", c or "-") for c in cells):
            continue
        if cells[0].lower() in ("状态", "state", "状态名"):
            continue
        state, type_, owner = cells[0], cells[1], cells[2]
        initial = cells[3] if len(cells) > 3 else ""
        reqs = _req_ids(cells[4] if len(cells) > 4 else "")
        if not re.fullmatch(r"[A-Za-z_]\w*", state or ""):
            continue
        if not re.fullmatch(r"[A-Za-z_]\w*", owner or ""):
            continue
        states.append(
            OwnedState(
                state=state,
                type=re.sub(r"\s+", " ", type_) or "void",
                owner=owner,
                initial=initial,
                requirement_ids=reqs,
            )
        )
    return states


def _guard_name(module: str) -> str:
    snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", module).upper()
    return f"{snake}_H"


def _camel_to_dir(module: str) -> str:
    return module


def render_header(iface: Interface, *, include_std_types: bool = True) -> str:
    """按原型表渲染头文件（确定性，逐字节可复现）。"""
    guard = _guard_name(iface.module)
    # ``<stddef.h>``：生成实现里 ``ptr == NULL`` 是最自然的写法，而 ``NULL``
    # 由 stddef/stdio 提供 —— 契约头只 include <stdint.h> 时，一份正确实现会
    # 直接编译失败（实测 ScmPwr.c: `'NULL' undeclared`，还连带阻断依赖它的
    # 4 个切片）。契约头负责把"写代码必需的基础定义"带齐。
    includes = ["#include <stdint.h>", "#include <stddef.h>"]
    if include_std_types:
        includes.append('#include "Std_Types.h"')
    body: list[str] = [
        "/**",
        f" * @file {iface.header_name}",
        f" * @brief {iface.module} 接口契约（由 spec 确定性生成，禁止手改）",
        " *",
        " * 本文件由 yuleosh 依据 spec 的 `### INTERFACE:` 段落生成；",
        " * 模型只实现对应 .c，签名以此为准，不得新增/修改原型。",
        " */",
        f"#ifndef {guard}",
        f"#define {guard}",
        "",
        *includes,
        "",
    ]
    if iface.requirement_ids:
        body.append("// @req " + ", ".join(iface.requirement_ids))
        body.append("")
    for proto in iface.prototypes:
        body.append(proto)
    body.extend(["", f"#endif /* {guard} */", ""])
    return "\n".join(body)


def write_headers(
    interfaces: Sequence[Interface],
    code_root: Path,
    *,
    include_std_types: bool = True,
) -> dict[str, str]:
    """把确定性头文件落到 ``<code_root>/<Module>/<Module>.h``。

    Returns ``{相对路径: 内容}`` —— 调用方据此做"生成后是否被改写"的冻结校验。
    """
    written: dict[str, str] = {}
    for iface in interfaces:
        content = render_header(iface, include_std_types=include_std_types)
        target = Path(code_root) / iface.header_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        written[iface.header_path()] = content
    return written


def audit_headers(
    interfaces: Sequence[Interface], code_root: Path
) -> tuple[list[str], dict[str, str]]:
    """校验头文件仍在原位、且每个原型都在。

    Returns ``(errors, current_contents)``；``current_contents`` 用于冻结
    校验（与写入时的内容比对，发现被模型改写即失败）。
    """
    errors: list[str] = []
    contents: dict[str, str] = {}
    for iface in interfaces:
        path = Path(code_root) / iface.header_path()
        if not path.exists():
            errors.append(f"接口契约头文件缺失: {iface.header_path()}")
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        contents[iface.header_path()] = text
        flat = _norm(text)
        for proto in iface.prototypes:
            if _norm(proto) not in flat:
                errors.append(
                    f"接口契约被改写: {iface.header_path()} 缺少原型 `{_norm(proto)}`"
                )
    return errors, contents


def audit_layout(interfaces: Sequence[Interface], code_root: Path) -> list[str]:
    """每个接口模块必须有 ``<Module>/<Module>.h`` 且该目录下至少一个 .c。"""
    errors: list[str] = []
    for iface in interfaces:
        module_dir = Path(code_root) / _camel_to_dir(iface.module)
        # 冻结头被另存一份到根目录：生成代码会按不同相对路径 include 到两个
        # 版本的同一个头，签名一旦分歧就是编译器救不了的漂移。
        stray = Path(code_root) / iface.header_name
        if stray.exists():
            errors.append(
                f"布局漂移: {iface.header_name} 被额外写到生成根目录"
                f"（应在 {iface.module}/ 下，且只此一份）"
            )
        if not module_dir.is_dir():
            errors.append(f"布局漂移: 缺少模块目录 {iface.module}/")
            continue
        if not any(p.suffix == ".c" for p in module_dir.iterdir()):
            errors.append(
                f"布局漂移: {iface.module}/ 下没有实现文件（.c），"
                f"接口 {iface.header_name} 无人实现"
            )
    return errors


def _module_of(path: Path, code_root: Path) -> str:
    try:
        rel = path.relative_to(code_root)
    except ValueError:  # pragma: no cover - defensive
        return ""
    return rel.parts[0] if len(rel.parts) > 1 else ""


def _state_pattern(state: str) -> "re.Pattern[str]":
    """状态名的匹配模式：允许前缀与下划线风格的差异。

    spec 里写 ``platform_mode``，而 C 里几乎一定写成 ``Scm_Platform_Mode``
    或 ``s_platform_mode``。要求逐字符一致会把正常实现判成"未落实"，
    所以这里按"分词后允许任意前缀、分隔符可有可无、大小写不敏感"匹配：

    * ``platform_mode``       → 命中
    * ``Scm_Platform_Mode``   → 命中（前缀 + 驼峰）
    * ``ScmPlatform_Mode``    → 命中（前缀不带下划线，实测模型常这么写）
    * ``s_platform_mode``     → 命中
    * ``platform_mode_cnt``   → 不命中（尾部还有词，是另一种状态）
    """
    words = [w for w in re.split(r"[_\W]+", state) if w]
    if not words:
        return re.compile(rf"\b{re.escape(state)}\b")
    body = r"_?".join(re.escape(w) for w in words)
    return re.compile(rf"\b(?:[A-Za-z]\w*)?{body}\b", re.IGNORECASE)


def audit_ownership(
    states: Sequence[OwnedState], code_root: Path
) -> list[str]:
    """状态只允许出现在其所有者模块里（跨模块各存一份是最隐蔽的重复实现）。"""
    errors: list[str] = []
    sources = [
        p for p in Path(code_root).rglob("*.c") if p.is_file()
    ]
    if not sources:
        return errors
    texts = {
        p: p.read_text(encoding="utf-8", errors="ignore") for p in sources
    }
    for state in states:
        token = _state_pattern(state.state)
        owners = [
            p for p, text in texts.items()
            if token.search(text) and _module_of(p, code_root) == state.owner
        ]
        intruders = [
            p for p, text in texts.items()
            if token.search(text) and _module_of(p, code_root) != state.owner
        ]
        if not owners:
            errors.append(
                f"状态所有权未落实: `{state.state}` 应属于 {state.owner}，"
                f"但该模块的实现里找不到它"
            )
        elif intruders:
            names = ", ".join(
                p.relative_to(code_root).as_posix() for p in intruders[:3]
            )
            errors.append(
                f"状态被多个模块持有: `{state.state}` 属于 {state.owner}，"
                f"但 {names} 里也出现了它（跨切片重复实现）"
            )
    return errors


def select_contracts(
    interfaces: Sequence[Interface],
    states: Sequence[OwnedState],
    requirement_ids: Iterable[str],
) -> tuple[list[Interface], list[OwnedState]]:
    """按需求 ID 选出属于某切片的接口与状态（确定性归属）。"""
    wanted = {rid.upper() for rid in requirement_ids}
    picked_ifaces = [
        iface for iface in interfaces
        if wanted & {r.upper() for r in iface.requirement_ids}
    ]
    picked_states = [
        state for state in states
        if wanted & {r.upper() for r in state.requirement_ids}
    ]
    return picked_ifaces, picked_states


def render_contract_section(
    interfaces: Sequence[Interface],
    states: Sequence[OwnedState],
    *,
    include_std_types: bool = True,
) -> str:
    """子 spec 里的冻结契约段落（模型只看不写）。"""
    if not interfaces and not states:
        return ""
    lines = [
        "## 5. 已冻结的接口契约（工具已生成头文件，禁止修改）",
        "",
        "以下头文件在生成前已由工具按本 spec 的接口契约写出，位于对应模块"
        "目录下。**不要输出这些 .h**，不要修改任何原型；只需实现匹配的 .c。",
        "",
    ]
    for iface in interfaces:
        lines.append(f"### {iface.header_path()}（冻结）")
        lines.extend(["", "```c", render_header(
            iface, include_std_types=include_std_types
        ).rstrip(), "```", ""])
    if states:
        lines.extend([
            "### 状态所有权（同一状态只能由所有者模块持有）",
            "",
            "| 状态 | 类型 | 所有者 | 初值 |",
            "| --- | --- | --- | --- |",
        ])
        for state in states:
            lines.append(
                f"| {state.state} | {state.type} | {state.owner} | "
                f"{state.initial or '-'} |"
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
