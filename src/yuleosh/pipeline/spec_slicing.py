"""把长 spec 拆成"最小单元"子 spec（2026-12-29）。

动机：单份 spec 需求越多，单次 LLM 任务的输入与输出越容易触顶。把 spec
按**可独立交付的功能切片**拆开，每次只完成一份子 spec，可以把单次任务量
压到恒定大小；同时每份子 spec 都是可追溯凭证（父需求 ID + 绑定场景）。

两个容易被忽略的前提，本模块显式处理：

1. **横切关注点必须先切出来**：CAN 命令/状态、电源状态、诊断与 DEM 上报、
   平台初始化是所有功能共用的。若把它们和功能混在一起切，每个功能切片
   都会重复实现一份，集成时互相冲突。因此含 ``PLAT/CAN/PWR/DIAG/COMM``
   中段的需求先归入 ``00-contracts`` 切片。
2. **依赖必须拓扑排序**：功能切片默认依赖契约切片；记忆功能额外依赖位置
   切片（记忆的是位置坐标）。乱序执行会让后一个切片反复回改前一个。

拆分完全确定性（无 LLM），因此可审计、可复现；只把"实现"交给 LLM。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

log = logging.getLogger("pipeline.spec_slicing")

# 横切关注点：这些中段的需求归入契约切片
CONTRACT_SEGMENTS = {"PLAT", "CAN", "PWR", "DIAG", "COMM", "SYS", "DEM", "MCU"}
# 功能切片之间的额外依赖（中段 → 依赖的中段）
FEATURE_DEPS = {"MEM": ["POS"]}
# 切片标题（未列出的中段回退为「功能 <SEG>」）
SEGMENT_TITLES = {
    "POS": "位置调节",
    "CMF": "舒适功能",
    "MEM": "记忆功能",
    "SAF": "安全与防夹",
    "CAN": "通信契约",
    "PWR": "电源管理",
    "PLAT": "平台契约",
    "DIAG": "诊断契约",
}
CONTRACTS_SLICE_ID = "00-contracts"

_REQ_HEADING_RE = re.compile(
    r"^#{2,4}\s+(?P<id>[A-Za-z]{2,8}(?:-[A-Za-z]{2,8})?-\d+(?:\.\d+)?)\b"
)
_SCENARIO_HEADING_RE = re.compile(r"^#{2,4}\s+Scenario\s*[:：]\s*(?P<title>.+)$",
                                  re.IGNORECASE)


def requirement_headings(text: str) -> list[tuple[int, str]]:
    """``[(原文偏移, 需求 ID)]``，按出现顺序。

    只认 ``##/###/#### <ID>: <title>`` 形式的需求标题（``SCM-PLAT-001`` 这类
    域前缀 ID 也算）；``### Scenario: ...`` 之类标题不产生条目。
    """
    headings: list[tuple[int, str]] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        match = _REQ_HEADING_RE.match(line.strip())
        if match:
            headings.append((offset, match.group("id").upper()))
        offset += len(line)
    return headings


@dataclass
class SubSpec:
    """One independently deliverable slice of the parent spec."""

    slice_id: str
    title: str
    kind: str  # contracts | feature
    requirement_ids: list[str] = field(default_factory=list)
    scenarios: list[str] = field(default_factory=list)
    depends_on: list[str] = field(default_factory=list)
    needs_interfaces: list[str] = field(default_factory=list)
    # 契约归属（2026-12-31）：本切片负责冻结哪些模块头、持有哪些状态
    interfaces: list[str] = field(default_factory=list)
    owned_states: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "slice_id": self.slice_id,
            "title": self.title,
            "kind": self.kind,
            "requirement_ids": self.requirement_ids,
            "scenarios": self.scenarios,
            "depends_on": self.depends_on,
            "needs_interfaces": self.needs_interfaces,
            "interfaces": self.interfaces,
            "owned_states": self.owned_states,
        }


def _segment_of(req_id: str) -> str:
    """``SCM-POS-001`` → ``POS``；``SR-001`` → ``""``."""
    parts = [p for p in req_id.split("-") if p]
    if len(parts) >= 3:
        return parts[-2].upper()
    return ""


def _is_contract(segment: str, text: str) -> bool:
    if segment in CONTRACT_SEGMENTS:
        return True
    if segment:
        return False
    # 无中段（SR-001）：用关键词兜底，避免整类需求被误判成功能
    keywords = ("CAN", "诊断", "UDS", "DTC", "DEM", "电源", "power", "看门狗",
                "watchdog", "初始化", "通信")
    return any(k in text for k in keywords)


def extract_blocks(spec_content: str) -> tuple[dict[str, str], dict[str, str]]:
    """Return ``({req_id: block_text}, {scenario_title: block_text})``."""
    requirements: dict[str, str] = {}
    scenarios: dict[str, str] = {}
    lines = spec_content.splitlines()
    mode: str | None = None
    key = ""
    buffer: list[str] = []

    def _flush() -> None:
        if mode == "req" and key:
            requirements[key.upper()] = "\n".join(buffer).strip()
        elif mode == "scenario" and key:
            scenarios[key] = "\n".join(buffer).strip()

    for line in lines:
        req_match = _REQ_HEADING_RE.match(line.strip())
        scen_match = _SCENARIO_HEADING_RE.match(line.strip())
        if req_match:
            _flush()
            mode, key, buffer = "req", req_match.group("id"), [line]
        elif scen_match:
            _flush()
            mode, key, buffer = "scenario", scen_match.group("title").strip(), [line]
        elif line.startswith("## ") or line.startswith("# "):
            _flush()
            mode, key, buffer = None, "", []
        elif mode:
            buffer.append(line)
    _flush()
    return requirements, scenarios


def classify_requirements(
    requirements: Sequence[dict], spec_content: str
) -> dict[str, str]:
    """Map ``req_id → "contracts" | "feature:<SEG>"`` (deterministic)."""
    blocks, _ = extract_blocks(spec_content)
    mapping: dict[str, str] = {}
    for req in requirements or ():
        rid = str((req or {}).get("name", "")).strip().upper()
        if not rid:
            continue
        text = blocks.get(rid, "") + " " + " ".join(
            (req or {}).get("shall_statements", []) or []
        )
        segment = _segment_of(rid)
        if _is_contract(segment, text):
            mapping[rid] = "contracts"
        else:
            mapping[rid] = f"feature:{segment or 'GEN'}"
    return mapping


def render_slice_plan(spec_path: str | Path) -> str:
    """渲染确定性的切片计划（供架构 prompt 注入，2027-01-02 Phase 2）。

    架构文档过去只看到 spec 原文，Design Units 的模块划分全凭模型即兴；而
    代码生成阶段是按**切片**跑的，两侧模块命名一旦不一致，架构与实现就各
    说各话。这里把切片计划（切片 → 需求 → 冻结头 → 拥有状态 → 依赖）以确定
    性文本喂给架构，让架构按切片组织，而不是事后对齐。

    任何解析失败都返回空串：注入是增强，不是硬依赖。
    """
    try:
        slices, _req_blocks, _scen_blocks = slice_spec(spec_path)
        raw = Path(spec_path).read_text(encoding="utf-8")
        from yuleosh.pipeline.spec_contract import (
            parse_interfaces,
            parse_ownership,
            select_contracts,
        )

        interfaces = parse_interfaces(raw)
        states = parse_ownership(raw)
    except Exception as exc:  # noqa: BLE001 — 注入失败不影响架构生成
        log.warning("切片计划渲染失败（跳过注入）: %s", exc)
        return ""

    lines: list[str] = []
    for spec in slices:
        picked_ifaces, picked_states = select_contracts(
            interfaces, states, spec.requirement_ids
        )
        headers = ", ".join(i.header_name for i in picked_ifaces) or "-"
        owned = ", ".join(s.state for s in picked_states) or "-"
        deps = ", ".join(spec.depends_on) or "-"
        lines.append(
            f"- {spec.slice_id}「{spec.title}」(kind={spec.kind})："
            f"需求 {', '.join(spec.requirement_ids)}；"
            f"冻结头 {headers}；拥有状态 {owned}；依赖 {deps}"
        )
    return "\n".join(lines)


def build_slices(
    requirements: Sequence[dict], spec_content: str
) -> list[SubSpec]:
    """Build topologically ordered slices from parsed requirements."""
    mapping = classify_requirements(requirements, spec_content)
    order = [str(r.get("name", "")).strip().upper() for r in requirements or ()]
    order = [rid for rid in order if rid in mapping]

    by_group: dict[str, list[str]] = {}
    for rid in order:
        by_group.setdefault(mapping[rid], []).append(rid)

    slices: list[SubSpec] = []
    if "contracts" in by_group:
        contract_ids = by_group.pop("contracts")
        # 契约切片再按中段细分（PLAT / CAN / PWR / DIAG 各自一份）：
        # 5 条横切需求混在一个切片里会膨胀到 10+ 文件，单次 codegen 任务
        # 仍然过大（实测 repair 轮反复漂移）。按模块拆开后每份 2~4 文件。
        seg_groups: dict[str, list[str]] = {}
        for rid in contract_ids:
            seg_groups.setdefault(_segment_of(rid) or "GEN", []).append(rid)
        if len(seg_groups) == 1:
            seg, ids = next(iter(seg_groups.items()))
            slices.append(
                SubSpec(
                    slice_id=CONTRACTS_SLICE_ID,
                    title=f"{SEGMENT_TITLES.get(seg, seg)}契约（横切）",
                    kind="contracts",
                    requirement_ids=ids,
                )
            )
        else:
            base_id: str | None = None
            for i, (seg, ids) in enumerate(seg_groups.items()):
                slice_id = f"{i:02d}-{seg.lower()}-contract"
                slices.append(
                    SubSpec(
                        slice_id=slice_id,
                        title=SEGMENT_TITLES.get(seg, seg),
                        kind="contracts",
                        requirement_ids=ids,
                        depends_on=[base_id] if base_id else [],
                    )
                )
                base_id = base_id or slice_id

    contract_slice_ids = [s.slice_id for s in slices if s.kind == "contracts"]

    index = len(slices) + 1
    feature_slices: dict[str, SubSpec] = {}
    for group, ids in by_group.items():
        segment = group.split(":", 1)[1]
        title = SEGMENT_TITLES.get(segment, f"功能 {segment}")
        spec = SubSpec(
            slice_id=f"{index:02d}-{segment.lower()}",
            title=title,
            kind="feature",
            requirement_ids=ids,
            depends_on=list(contract_slice_ids),
        )
        feature_slices[segment] = spec
        slices.append(spec)
        index += 1

    # 功能切片之间的额外依赖（拓扑排序：只支持一层，足够覆盖当前需求）
    for segment, deps in FEATURE_DEPS.items():
        target = feature_slices.get(segment)
        if not target:
            continue
        for dep in deps:
            dep_slice = feature_slices.get(dep)
            if dep_slice and dep_slice.slice_id not in target.depends_on:
                target.depends_on.append(dep_slice.slice_id)
        target.needs_interfaces = [
            d for d in target.depends_on if d not in set(contract_slice_ids)
        ]

    return _topological_order(slices)


def _topological_order(slices: list[SubSpec]) -> list[SubSpec]:
    """Stable topological sort by ``depends_on`` (cycles are broken by order)."""
    remaining = {s.slice_id: s for s in slices}
    ordered: list[SubSpec] = []
    while remaining:
        progressed = False
        for slice_id in list(remaining):
            spec = remaining[slice_id]
            if all(dep not in remaining for dep in spec.depends_on):
                ordered.append(spec)
                remaining.pop(slice_id)
                progressed = True
        if not progressed:  # 环：按声明顺序兜底，避免死循环
            ordered.extend(remaining.values())
            break
    return ordered


def attach_scenarios(
    slices: Sequence[SubSpec], scenarios: dict[str, str]
) -> list[str]:
    """Attach each scenario to the first slice mentioning its requirement IDs.

    Returns the list of scenarios that could not be attributed — they are
    reported in the index instead of being silently dropped.
    """
    unattributed: list[str] = []
    for title, block in scenarios.items():
        assigned = False
        for spec in slices:
            if any(rid.upper() in block.upper() for rid in spec.requirement_ids):
                spec.scenarios.append(title)
                assigned = True
                break
        if not assigned:
            unattributed.append(title)
    return unattributed


def render_subspec(
    spec: SubSpec,
    *,
    parent_spec_name: str,
    requirements: dict[str, str],
    scenarios: dict[str, str],
    all_ids: Sequence[str],
    interfaces: Sequence = (),
    states: Sequence = (),
    include_std_types: bool = True,
) -> str:
    """Render one sub-spec as a self-contained task sheet."""
    dep_line = ", ".join(spec.depends_on) or "（无）"
    others = [rid for rid in all_ids if rid not in spec.requirement_ids]

    lines = [
        f"# 子 Spec：{spec.title}",
        "",
        f"> 父 Spec: {parent_spec_name} | 切片: {spec.slice_id} | 类型: {spec.kind}",
        f"> 依赖切片: {dep_line}",
        f"> 本切片需求: {', '.join(spec.requirement_ids) or '（无）'}",
        "",
        "## 1. 本切片需求（逐条实现，不得删减）",
        "",
    ]
    for rid in spec.requirement_ids:
        block = requirements.get(rid, "")
        if block.lstrip().startswith("#"):
            lines.append(block)  # 原段落自带标题，避免重复
        else:
            lines.append(f"### {rid}: {spec.title}")
            lines.append(block)
        lines.append("")

    lines.extend(["## 2. 绑定的验收场景", ""])
    if spec.scenarios:
        for title in spec.scenarios:
            lines.append(scenarios.get(title, f"### Scenario: {title}"))
            lines.append("")
    else:
        lines.extend(["（本切片没有直接绑定的场景）", ""])

    lines.extend([
        "## 3. 依赖的接口契约（只能引用，禁止重定义）",
        "",
        f"依赖切片: {dep_line}。这些切片导出的函数/类型/宏只可**引用**，"
        "不得在本切片重复定义；若缺少必要接口，请在实现中显式标注 "
        "`/* NEEDS: <interface> */`，不要自行新增同名符号。",
        "",
    ])
    for dep in spec.needs_interfaces:
        lines.append(f"- {dep}：见该切片已生成的头文件声明")
    if not spec.needs_interfaces:
        lines.append("- （本切片无功能间接口依赖）")

    lines.extend([
        "",
        "## 4. 不实现范围（本切片禁止实现）",
        "",
        "以下需求属于其它切片，禁止在本切片实现或修改其代码：",
        "",
        *(f"- {rid}" for rid in others[:60]),
        "",
    ])
    if len(others) > 60:
        lines.append(f"- ……其余 {len(others) - 60} 条见 subspecs/index.json")
        lines.append("")

    # 冻结契约段（2026-12-31）：头文件由工具按 spec 的 INTERFACE 段落生成，
    # 模型只实现 .c —— 签名与目录布局不再由模型即兴决定。
    if interfaces or states:
        from yuleosh.pipeline.spec_contract import render_contract_section

        lines.append(render_contract_section(
            interfaces, states, include_std_types=include_std_types
        ))
    return "\n".join(lines).rstrip() + "\n"


def slice_spec(spec_path: str) -> tuple[list[SubSpec], dict[str, str], dict[str, str]]:
    """Parse a spec file and return ``(slices, requirement_blocks, scenario_blocks)``."""
    from yuleosh.pipeline.stages import _parse_spec

    content = Path(spec_path).read_text(encoding="utf-8")
    parsed = _parse_spec(spec_path)
    requirements = parsed.get("requirements", [])
    req_blocks, scen_blocks = extract_blocks(content)
    slices = build_slices(requirements, content)
    attach_scenarios(slices, scen_blocks)
    _assert_full_coverage(slices, [r.get("name", "") for r in requirements])
    return slices, req_blocks, scen_blocks


def _assert_full_coverage(slices: Sequence[SubSpec], requirement_ids: Iterable[str]) -> None:
    """Every parent requirement must land in exactly one slice."""
    seen: dict[str, str] = {}
    for spec in slices:
        for rid in spec.requirement_ids:
            key = rid.upper()
            if key in seen:
                raise ValueError(
                    f"需求 {rid} 同时出现在切片 {seen[key]} 与 {spec.slice_id} —— "
                    "切片必须互斥"
                )
            seen[key] = spec.slice_id
    missing = [
        rid for rid in requirement_ids
        if rid and rid.upper() not in seen
    ]
    if missing:
        raise ValueError(f"以下需求没有被分配到任何切片: {', '.join(missing)}")


def _assert_module_owned_by_one_slice(
    slices, interfaces, owned_states, select_contracts
) -> None:
    """同一模块（头文件）只能被一个切片持有（2027-01-02）。

    为什么要在切片阶段拦：切片的接口归属按``@req``反查，一个头文件里如果混
    了另一个域的需求（如 ``ScmCan.h`` 同时挂 SCM-CAN-001 与 SCM-DIAG-001），
    切片就会让两个切片都"拥有" ScmCan —— 各自生成一份实现，链接期直接
    ``multiple definition``。实测 03-diag 生成 ScmDiag.c 重复定义
    ScmCan_ReportDtc，整条链路在这里才炸，代价是十几分钟生成。

    这里提前给出可执行的报错：把跨域的原型拆到自己的头文件里
    （如 ``ScmDiag.h``），让"一个模块 = 一个切片"成立。
    """
    owners: dict[str, list[str]] = {}
    for spec in slices:
        picked, _states = select_contracts(
            interfaces, owned_states, spec.requirement_ids
        )
        for iface in picked:
            owners.setdefault(iface.module, []).append(spec.slice_id)
    conflicts = {m: ids for m, ids in owners.items() if len(ids) > 1}
    if conflicts:
        detail = "; ".join(
            f"{module}.h 被 {', '.join(ids)} 同时持有"
            for module, ids in sorted(conflicts.items())
        )
        raise ValueError(
            "切片归属冲突：一个头文件不得跨切片归属（否则会生成两份实现并"
            f"在链接期重定义）—— {detail}。请把混在同一个头文件里的跨域原型"
            "拆到各自模块的头文件（例如诊断接口单独 ScmDiag.h）。"
        )


def write_subspecs(
    project_dir: str | Path,
    spec_path: str,
    *,
    out_dir: str = "subspecs",
    include_std_types: bool | None = None,
) -> dict:
    """Write ``<out_dir>/NN-xxx/spec.md`` plus an auditable ``index.json``."""
    if include_std_types is None:
        # 与 runner 落盘时的判断保持一致：工程里有 BSW 的 Std_Types.h 才 include，
        # 否则子 spec 里贴的头文件与磁盘版本会不一致。
        include_std_types = (
            Path(project_dir) / "src" / "bsw" / "Std_Types.h"
        ).exists()
    from yuleosh.pipeline.spec_contract import (
        parse_interfaces,
        parse_ownership,
        select_contracts,
    )

    root = Path(project_dir) / out_dir
    slices, req_blocks, scen_blocks = slice_spec(spec_path)
    all_ids = [rid for spec in slices for rid in spec.requirement_ids]
    raw_spec = Path(spec_path).read_text(encoding="utf-8")
    interfaces = parse_interfaces(raw_spec)
    owned_states = parse_ownership(raw_spec)
    _assert_module_owned_by_one_slice(slices, interfaces, owned_states, select_contracts)

    root.mkdir(parents=True, exist_ok=True)
    for spec in slices:
        target = root / spec.slice_id
        target.mkdir(parents=True, exist_ok=True)
        sliced_ifaces, sliced_states = select_contracts(
            interfaces, owned_states, spec.requirement_ids
        )
        spec.interfaces = [i.module for i in sliced_ifaces]
        spec.owned_states = [s.state for s in sliced_states]
        (target / "spec.md").write_text(
            render_subspec(
                spec,
                parent_spec_name=Path(spec_path).name,
                requirements=req_blocks,
                scenarios=scen_blocks,
                all_ids=all_ids,
                interfaces=sliced_ifaces,
                states=sliced_states,
                include_std_types=include_std_types,
            ),
            encoding="utf-8",
        )

    unattributed = [
        title for title, _ in scen_blocks.items()
        if not any(title in s.scenarios for s in slices)
    ]
    index = {
        "parent_spec": str(spec_path),
        "slice_count": len(slices),
        "requirement_count": len(all_ids),
        "slices": [spec.to_dict() for spec in slices],
        "unattributed_scenarios": unattributed,
        "order": [spec.slice_id for spec in slices],
        # 接口契约与状态所有权：供 subspec_runner 确定性落头文件、做审计
        "interfaces": [i.to_dict() for i in interfaces],
        "ownership": [s.to_dict() for s in owned_states],
    }
    (root / "index.json").write_text(
        json.dumps(index, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    log.info(
        "spec slicing: %d 个切片，覆盖 %d 条需求（未归属场景 %d 个）",
        len(slices), len(all_ids), len(unattributed),
    )
    return index
