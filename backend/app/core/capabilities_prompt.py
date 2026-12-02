"""<capabilities> 段：把「本会话真正能用什么」压成 system prompt 里的一小段话。

为什么不加这段会出事：模型默认假设自己没有上限，档位拒绝（tier_denied）发生后才
知道自己无权，于是先编造「已执行」再被打回。本模块把「当前档位真实可用的原语 / op /
被禁能力」一次性写进 prompt，让模型不必靠试探得知边界。

三条硬约束（backend/tests/test_capabilities_prompt.py 逐条钉住）：
1. 不说谎：段里宣称「本档可用」的每个 op 都同时满足 agent_tier.is_key_allowed(tier, op)
   与 tool_primitives.TOOL_TO_PRIMITIVE 映射成功；反向亦然——ceiling_for(tier) 内每个
   已映射工具都被「列出 + 计数」覆盖，漏一个即红。计数一律现算，不写死。
2. 体量有界：len(section) <= max_chars。压缩阶梯确定（每原语列前 K 个 op →
   前 4 个 → 前 2 个 → 0 个；被禁组同理），压缩后计数仍真实（「另 N 个」）。
3. 确定性：同一输入产出逐位相同的字符串（所有集合先排序再拼接）。

开关：环境变量 AGENT_CAPABILITIES_SECTION（"0"/"1"，默认 "0"）。
"0" 时 append_capabilities_section 原样返回入参（同一对象），调用方行为逐位不变。
"""
import os
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from app.core.agent_tier import (
    AgentTier,
    TIER_LABELS,
    is_key_allowed,
)
from app.core.tool_primitives import (
    META_TOOLS,
    PRIMITIVES,
    TOOL_TO_PRIMITIVE,
    UNMAPPED,
)

#: 注入开关（"0"/"1"；默认 "0" = 不注入，行为与未引入本模块时逐位一致）
CAPABILITIES_ENV: str = "AGENT_CAPABILITIES_SECTION"

#: 段体量上限的默认值（字符数）
DEFAULT_MAX_CHARS: int = 4000

#: 压缩阶梯：每个原语最多列多少个 op / 每个被禁组最多列多少个名字
_OPS_LADDER: Tuple[int, ...] = (6, 4, 2, 0)
_NAMES_LADDER: Tuple[int, ...] = (12, 8, 4, 0)

#: 被禁原因分类（固定顺序 = 段落顺序 = 确定性的一部分）
REASON_HIGHER_TIER: str = "higher_tier"
REASON_GLOBAL_ONLY: str = "global_only"
REASON_DOMAIN_RUN: str = "domain_run"

_REASON_ORDER: Tuple[str, ...] = (
    REASON_HIGHER_TIER,
    REASON_GLOBAL_ONLY,
    REASON_DOMAIN_RUN,
)

_REASON_LABELS: Dict[str, str] = {
    REASON_HIGHER_TIER: "更高档",
    REASON_GLOBAL_ONLY: "危险仅全局",
    REASON_DOMAIN_RUN: "未映射需 domain_run",
}

_REASON_DETAIL: Dict[str, str] = {
    REASON_HIGHER_TIER: "该命令属于更高档（全局 AI），本档只能收窄不能放开",
    REASON_GLOBAL_ONLY: "宿主/外设执行面，仅全局 AI 可用且需过确认门",
    REASON_DOMAIN_RUN: "未纳入七原语，只能 domain_run 直调；本档 ceiling 不含它，直调同样会被门禁拒",
}

#: 宿主/外设执行面：危险到只可能在 global 档，且要过确认门
_HOST_ONLY_TOOLS: FrozenSet[str] = frozenset({"terminal", "system_install"})
_BROWSER_PREFIX: str = "browser."
_HOST_ONLY_CAPABILITIES: Tuple[str, ...] = ("app_launch", "browser_control", "computer_use")


# ============================================================
# 开关
# ============================================================

def capabilities_section_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    """AGENT_CAPABILITIES_SECTION == "1" 才注入；缺省/空/其他值一律视为关闭。"""
    source = os.environ if env is None else env
    return str(source.get(CAPABILITIES_ENV, "0") or "0").strip() == "1"


# ============================================================
# 事实层：本档可用 / 被禁（只读 live 真源，不写死任何名字）
# ============================================================

def _parse_tier(tier: Any) -> AgentTier:
    """接受 AgentTier 或 "global"/"incubation"/"creative"；None → global（与 runtime 一致）。"""
    if isinstance(tier, AgentTier):
        return tier
    return AgentTier.parse(None if tier is None else str(tier))


def _universe(registry_index: Optional[Mapping[str, Any]]) -> Optional[FrozenSet[str]]:
    """registry_index 给出时，宣称面收窄为「该映射里真实存在」的命令集合。"""
    if registry_index is None:
        return None
    return frozenset(str(name) for name in registry_index)


def _in_universe(name: str, universe: Optional[FrozenSet[str]]) -> bool:
    return universe is None or name in universe


def _primitive_ops(
    tier: AgentTier,
    primitive: str,
    universe: Optional[FrozenSet[str]] = None,
) -> Tuple[List[str], List[str]]:
    """→ (本档可用 op 升序, 该原语声明全集)。可用 = 档位放行 + 映射成功 + 在宣称面内。"""
    declared = [str(t) for t in PRIMITIVES[primitive].get("tools", ())]
    usable = sorted(
        op
        for op in declared
        if TOOL_TO_PRIMITIVE.get(op) == primitive
        and is_key_allowed(tier, op)
        and _in_universe(op, universe)
    )
    return usable, declared


def _allowed_unmapped(tier: AgentTier, universe: Optional[FrozenSet[str]] = None) -> List[str]:
    """本档放行、但没有纳入任何原语的命令（不经原语，只能 domain_run 直调）。"""
    return sorted(
        name
        for name in UNMAPPED
        if is_key_allowed(tier, name) and _in_universe(name, universe)
    )


def _priority_key(name: str) -> Tuple[int, str]:
    """宿主/终端类排前面：被禁名单被截断时，最该警告的名字不能被截掉。"""
    return (0 if name in _HOST_ONLY_TOOLS else 1, name)


def _denied_buckets(
    tier: AgentTier,
    universe: Optional[FrozenSet[str]] = None,
) -> Dict[str, List[str]]:
    """被禁命令按原因分桶（升序；global 档三桶全空）。"""
    mapped = sorted(
        name
        for name in TOOL_TO_PRIMITIVE
        if is_key_allowed(AgentTier.GLOBAL, name)
        and not is_key_allowed(tier, name)
        and _in_universe(name, universe)
    )
    global_only: List[str] = []
    domain_run: List[str] = []
    for name in UNMAPPED:
        if is_key_allowed(tier, name) or not _in_universe(name, universe):
            continue
        if name in _HOST_ONLY_TOOLS or name.startswith(_BROWSER_PREFIX):
            global_only.append(name)
        else:
            domain_run.append(name)
    global_only.extend(
        key
        for key in _HOST_ONLY_CAPABILITIES
        if is_key_allowed(AgentTier.GLOBAL, key) and not is_key_allowed(tier, key)
    )
    return {
        REASON_HIGHER_TIER: mapped,
        REASON_GLOBAL_ONLY: sorted(global_only, key=_priority_key),
        REASON_DOMAIN_RUN: sorted(domain_run),
    }


def denied_summary(tier: Any, limit: int = 12) -> List[Dict[str, Any]]:
    """该档被禁命令按原因归类（固定顺序 higher_tier → global_only → domain_run）。

    每项：reason / label / count（真实总数，不受 limit 影响）/ tools（最多 limit 个
    名字；limit <= 0 表示不截断）/ granted_by / detail。
    """
    parsed = _parse_tier(tier)
    buckets = _denied_buckets(parsed)
    if not any(buckets.values()):
        return []
    result: List[Dict[str, Any]] = []
    for reason in _REASON_ORDER:
        names = buckets[reason]
        result.append(
            {
                "reason": reason,
                "label": _REASON_LABELS[reason],
                "count": len(names),
                "tools": list(names) if limit <= 0 else list(names[:limit]),
                "granted_by": "global" if reason in (REASON_HIGHER_TIER, REASON_GLOBAL_ONLY) else "",
                "detail": _REASON_DETAIL[reason],
            }
        )
    return result


# ============================================================
# 渲染层（纯字符串；所有计数现算）
# ============================================================

def _ops_line(primitive: str, usable: List[str], total: int, ops_limit: int) -> str:
    head = "- %s（本档可用 %d / 该原语共 %d）：" % (primitive, len(usable), total)
    if not usable:
        return head + "本档无可用 op（该原语下的命令全部超出本档上限）"
    if ops_limit <= 0 or len(usable) <= ops_limit:
        shown = usable
        tail = ""
    else:
        shown = usable[:ops_limit]
        tail = "；另 %d 个用 domain_help(query='%s') 查" % (len(usable) - len(shown), primitive)
    return head + ", ".join(shown) + tail


def _denied_lines(summary: Sequence[Dict[str, Any]], names_limit: int) -> List[str]:
    lines: List[str] = []
    for group in summary:
        names = list(group["tools"]) if names_limit <= 0 else list(group["tools"])[:names_limit]
        listed = ", ".join(names) if names else "（无）"
        more = ""
        if names_limit > 0 and len(names) < group["count"]:
            more = " 等 %d 项" % (group["count"] - len(names))
        lines.append(
            "- %s（%d 项）：%s%s；原因：%s"
            % (group["label"], group["count"], listed, more, group["detail"])
        )
    return lines


def _render(
    tier: AgentTier,
    *,
    ops_limit: int,
    names_limit: int,
    universe: Optional[FrozenSet[str]],
) -> str:
    lines: List[str] = [
        '<capabilities tier="%s" label="%s">' % (tier.value, TIER_LABELS[tier])
    ]

    per_primitive: List[Tuple[str, List[str], int]] = []
    for primitive in PRIMITIVES:
        usable, declared = _primitive_ops(tier, primitive, universe)
        per_primitive.append((primitive, usable, len(declared)))
    total_usable = sum(len(usable) for _, usable, _ in per_primitive)
    active = sum(1 for _, usable, _ in per_primitive if usable)
    unmapped_ok = _allowed_unmapped(tier, universe)

    lines.append(
        "本档可用面：%d 个原语（其中 %d 个本档有可用 op，共 %d 个命令 / 注册表已映射 %d 个）"
        "+ %d 个元工具（%s）；详细命令与参数一律用 domain_help 查。"
        % (
            len(PRIMITIVES),
            active,
            total_usable,
            len(TOOL_TO_PRIMITIVE),
            len(META_TOOLS),
            " / ".join(META_TOOLS),
        )
    )
    for primitive, usable, total in per_primitive:
        lines.append(_ops_line(primitive, usable, total, ops_limit))

    if unmapped_ok:
        shown = unmapped_ok if names_limit <= 0 else unmapped_ok[:names_limit]
        more = ""
        if len(shown) < len(unmapped_ok):
            more = " 等 %d 个" % (len(unmapped_ok) - len(shown))
        lines.append(
            "另有 %d 个未映射命令本档可用（不经原语，需 domain_run 直调）：%s%s"
            % (len(unmapped_ok), ", ".join(shown), more)
        )

    summary = denied_summary(tier, limit=0)
    total_denied = sum(group["count"] for group in summary)
    if total_denied == 0:
        lines.append("本档被禁能力：无（本档 ceiling 与注册表同宽）。")
    else:
        lines.append(
            "本档被禁能力（共 %d 项，需要时请如实告知用户你无法执行）：" % total_denied
        )
        lines.extend(_denied_lines(summary, names_limit))

    lines.append(
        "规则：只能调用上面列出的 op 与计数内的其余 op；参数用 domain_help 查；"
        "被禁能力不要假装已执行，直接说明本档无权。"
    )
    lines.append("</capabilities>")
    return "\n".join(lines)


def _render_minimal(tier: AgentTier, universe: Optional[FrozenSet[str]]) -> str:
    """最后一级压缩：只留真实计数，不再列任何名字（最短形态）。"""
    usable_total = sum(len(_primitive_ops(tier, p, universe)[0]) for p in PRIMITIVES)
    denied_total = sum(group["count"] for group in denied_summary(tier, limit=0))
    return (
        '<capabilities tier="%s" label="%s">\n本档可用命令 %d 个（%d 原语 + %d 元工具），'
        "被禁 %d 项；具体命令用 domain_help 查，被禁能力不要假装已执行。\n</capabilities>"
        % (
            tier.value,
            TIER_LABELS[tier],
            usable_total,
            len(PRIMITIVES),
            len(META_TOOLS),
            denied_total,
        )
    )


def build_capabilities_section(
    *,
    tier: Any,
    registry_index: Optional[Mapping[str, Any]] = None,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> str:
    """产出 <capabilities> 段（确定、有界、不说谎）。

    tier：档位（AgentTier 或 "global"/"incubation"/"creative"）。
    registry_index：可选的注册表索引（工具名 → 元信息，取自
        agent_tier.registry_tool_index()）；给出时只宣称该映射里存在的命令。
    max_chars：段体量上限。超限按固定阶梯压缩（先少列 op，再少列被禁名字），
        计数始终真实；连计数形态都塞不下时退到最后一级（不列名字）。
    """
    parsed = _parse_tier(tier)
    universe = _universe(registry_index)
    for ops_limit in _OPS_LADDER:
        for names_limit in _NAMES_LADDER:
            text = _render(
                parsed,
                ops_limit=ops_limit,
                names_limit=names_limit,
                universe=universe,
            )
            if len(text) <= max_chars:
                return text
    return _render_minimal(parsed, universe)


def append_capabilities_section(system_prompt: str, tier: Any) -> str:
    """开关关 → 原样返回同一对象（调用方逐位不变）；开 → 追加在既有内容之后。"""
    if not capabilities_section_enabled():
        return system_prompt
    try:
        section = build_capabilities_section(tier=tier)
    except Exception:  # 段生成失败绝不能炸对话
        return system_prompt
    return "%s\n\n%s" % (system_prompt or "", section)
