"""
T-035 智能体权限档（access_mode）+ 工作区两层围栏 —— 纯函数模块（穷举测试友好）。

产品语义（用户已定，写死）：
  read_only        仅可查看：只有 permission_level == READ 的**作品数据**工具；
                   文件类工具一律拒（连读文件都拒，因为本档语义是"仅可查看作品数据"）；
                   terminal / browser.interact / insert_text / fill_form /
                   execute_page_action / job_start / workflow_run / plugin_install /
                   mcp_call_tool 全部拒。
  workspace_write  工作区内修改：READ + WRITE 放行；SYSTEM / DESTROY 拒；
                   terminal 仅在配置了工作区根目录时放行（为空 → 拒，理由"未设置工作区"）；
                   plugin_install / mcp_call_tool / workflow_run / job_start 仍拒。
  full             完全权限：按档位 ceiling + 用户策略放行（即 T-035 之前的行为），
                   但文件类工具**仍受目录围栏约束**（完全权限放开的是系统级能力，
                   不是"可以跳出工作区改任意文件"）。

生效方式 = 档位 ceiling ∩ 用户策略 ∩ access_mode（任一不放行即拒）。
兜底规则（T-177）分两层，别混：
  · **策略行整行缺失**（settings 表里根本没有 ::incubation / ::creative）→ 用该档内置默认：
    global=full、incubation=workspace_write、creative=workspace_write
    （见 TIER_DEFAULT_ACCESS_MODE；理由写在那个常量上方）；
  · **行里缺 access_mode 字段**（T-035 之前存下的老 JSON）→ full，向后兼容不静默收紧。

工作区两层（用户已定）：
  ① 作品范围 workspace_novel_id（数据层）：带 novel_id 参数的域工具，值不一致 →
     code="workspace_scope_denied"；工具不带 novel_id（无法判定）→ 放行并记 warning。
     T-089：领域读端点在孵化/创作两档上把 fence 调成**必需**（scope_required=True）——
     该档没有可验证的"当前项目"就拒（code="workspace_scope_required"），绝不因为
     "判定不了"而默认不设限。global 档不传 scope_required，行为逐位不变。
     T-098：围栏防的是"读**别的作品的内容**"，不是"知道有哪些书"——纯元数据清单类工具
     （METADATA_ONLY_DOMAIN_TOOLS，当前只有 novels.list）在低档拿不到围栏时**仍放行**，
     否则孵化第一步（还没有作品）AI 连书架都读不到。
  ② 目录范围 workspace_root（文件层）：参数里的路径（path / file_path / cwd /
     command 里解析出的路径）经 os.path.realpath（解符号链接）后必须落在
     realpath(workspace_root) 之下，否则 code="workspace_denied"；命令里含无法
     静态解析的路径片段（变量 / 通配符）→ 按最保守处理，直接拒。
     workspace_root 为空 → 文件类工具一律拒，code="workspace_not_configured"。
     默认目录 backend/data/ai-workspace（不存在则创建）。
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ============================================================
# 四档权限（T-346：全系统唯一的权限取值域 + 唯一的判定函数）
# ------------------------------------------------------------
# 四档 = 用户能选的**全部**权限，别无第二个开关：
#   read_only       仅可查看     读可以；任何写 / 命令 / 网络一律拒
#   workspace_write 工作区内修改 工作区内写与命令**逐次确认**；工作区外写拒
#   auto            自动执行     工作区内写与命令免确认（每次都留审计）；
#                                工作区外写仍拒
#   full            完全权限     连工作区外写也放行（进档前二次确认，逐次留审计）
# 判定只由 judge_action() 做 —— ai_write_permission 与 agent_runtime 都调它。
# ============================================================

ACCESS_MODE_READ_ONLY = "read_only"
ACCESS_MODE_WORKSPACE_WRITE = "workspace_write"
ACCESS_MODE_AUTO = "auto"
ACCESS_MODE_FULL = "full"

# 由窄到宽。冲突迁移时取更窄的一档（宁严不乱，见 resolve_stored_access_mode）
ACCESS_MODE_ORDER: Tuple[str, ...] = (
    ACCESS_MODE_READ_ONLY,
    ACCESS_MODE_WORKSPACE_WRITE,
    ACCESS_MODE_AUTO,
    ACCESS_MODE_FULL,
)
ACCESS_MODES: Tuple[str, ...] = ACCESS_MODE_ORDER
ACCESS_MODE_RANK: Dict[str, int] = {m: i for i, m in enumerate(ACCESS_MODE_ORDER)}

ACCESS_MODE_LABELS: Dict[str, str] = {
    ACCESS_MODE_READ_ONLY: "仅可查看",
    ACCESS_MODE_WORKSPACE_WRITE: "工作区内修改",
    ACCESS_MODE_AUTO: "自动执行",
    ACCESS_MODE_FULL: "完全权限",
}

# 四档各一句人话（中性、无内部术语；前端 plainCopy.PERMISSION_TIER_DESCRIPTIONS 与此逐字一致）
ACCESS_MODE_DESCRIPTIONS: Dict[str, str] = {
    ACCESS_MODE_READ_ONLY: "只能查看与检索，不改动任何内容",
    ACCESS_MODE_WORKSPACE_WRITE: "可以改项目内容，每次改动前先问你；项目外只读",
    ACCESS_MODE_AUTO: "项目内改动直接执行，每次都有记录；项目外只读",
    ACCESS_MODE_FULL: "项目内外都能改，执行前会再次确认",
}

# 旧值 → 四档（旧三档 ai_write_permission：read_only / confirm / auto）
LEGACY_THREE_TIER: Dict[str, str] = {
    "read_only": ACCESS_MODE_READ_ONLY,
    "confirm": ACCESS_MODE_WORKSPACE_WRITE,
    "auto": ACCESS_MODE_AUTO,
}

# 旧值 → 四档（旧四档选择器：read_only / workspace / auto / full，另兼容 workspace_write 别名）
LEGACY_FOUR_TIER: Dict[str, str] = {
    "read_only": ACCESS_MODE_READ_ONLY,
    "workspace": ACCESS_MODE_WORKSPACE_WRITE,
    "workspace_write": ACCESS_MODE_WORKSPACE_WRITE,
    "auto": ACCESS_MODE_AUTO,
    "full": ACCESS_MODE_FULL,
}

# 任何输入 → 四档；认不出来返回空串（要不要兜底由调用方决定，不在这里悄悄放宽）
def _canonical_or_empty(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in ACCESS_MODES:
        return text
    return LEGACY_FOUR_TIER.get(text) or LEGACY_THREE_TIER.get(text) or ""

# ============================================================
# T-177：三档各自的**内置默认值** + 兜底规则（策略行缺失时用哪一档）
# ------------------------------------------------------------
# 缺口（T-174 实测）：入口档位接线是对的（ai_chat→global / incubate_assistant→incubation /
# agent_run→creative），但本机 settings 表里只有 global 一行，孵化 / 创作两档没有行。
# 旧兜底是「缺失 access_mode ⇒ full」，于是默认状态下孵化页、创作页的 AI 拿到的是
# **完全权限**——用户从没选过"完全权限"，那是缺失被解释成了最宽。
#
# 新规则：**策略行缺失 ⇒ 用该档的内置默认**，三档各一个值：
#   global      → full            系统级助手：原版能做到的都要能做到（D-23 既有裁定）
#   incubation  → workspace_write 孵化页是改稿的地方，但只能在当前作品 / 工作区内
#   creative    → workspace_write 创作页同理：正文写动作必须放行，系统级能力不放
#
# 为什么"缺行 = 工作区内修改"，而不是"缺行 = 完全权限"：
#   ① 缺行是**发行状态**，不是用户的选择。把"用户没配过"读成"用户可以装插件、跑终端、
#      调外部 MCP"是把沉默当授权；界面/策略页一个字都没说过这件事，等于撒谎。
#   ② 低档的系统面本来就被档位 ceiling 挡死（agent_tier.SUBTIER_DENY_TOOLS）。硬把它们的
#      默认档位写成 full，只会让 access_mode 这一层对孵化 / 创作恒等于"没有判定"——
#      这一层连同它的拒绝理由一起形同虚设。
#   ③ workspace_write 正是这两页的业务语义：改稿要写正文（READ + WRITE 放行），而装插件 /
#      裸终端 / MCP 调用不是"写小说"。默认该拒；要放开必须用户自己选，并逐档进审计流水。
#   ④ global 保持 full 是三档里唯一有历史包袱的：T-035 承诺"不静默收紧老用户"，而老用户
#      唯一用过的那一行就是 global。
TIER_DEFAULT_ACCESS_MODE: Dict[str, str] = {
    "global": ACCESS_MODE_FULL,
    "incubation": ACCESS_MODE_WORKSPACE_WRITE,
    "creative": ACCESS_MODE_WORKSPACE_WRITE,
}

# 策略字段名（settings 表 value 里的键）
# 唯一真源的存储键：settings 表这一行 JSON 里的 access_mode 字段（T-346）
POLICY_STORAGE_KEY = "agent_security_policy"
POLICY_ACCESS_MODE = "access_mode"
POLICY_WORKSPACE_ROOT = "workspace_root"
POLICY_WORKSPACE_NOVEL_ID = "workspace_novel_id"

# 拒绝体 code（结构化，前端与测试按此断言）
CODE_ACCESS_MODE_DENIED = "access_mode_denied"
CODE_WORKSPACE_DENIED = "workspace_denied"
CODE_WORKSPACE_NOT_CONFIGURED = "workspace_not_configured"
CODE_WORKSPACE_SCOPE_DENIED = "workspace_scope_denied"
# T-089：低档（孵化/创作）在领域读端点上的围栏是"必需"的两种失败形态
CODE_WORKSPACE_SCOPE_REQUIRED = "workspace_scope_required"      # 拿不到可信的当前项目
CODE_WORKSPACE_SCOPE_UNVERIFIED = "workspace_scope_unverified"  # 调用方声明的 scope 不是本用户数据


# D-26（用户裁定，2026-10-27）：低档（孵化 / 创作）的作品范围围栏**只约束写**。
#   用户原话：「孵化 ai 只能改孵化项目内容，孵化项目以外的只能查看」。
# 所以「当前项目」这一层的语义从"连读都只能读本项目"改成：
#   · 读（permission_level == READ）→ **跨项目允许**：别的作品可以查看，不做作品范围围栏；
#   · 写（WRITE / DELETE / SYSTEM / 未知等级）→ 只能落在当前孵化 / 创作的那一部作品里；
#   写项目外 ⇒ workspace_scope_denied（理由说人话："只能改当前孵化项目的内容"）；
#   连"当前项目"都无法确认 + 是写动作 ⇒ workspace_scope_required（fail-closed）。
# 判不准权限等级时按"要围栏"处理 —— 宁静放宽比漏挡危险。
READ_PERMISSION_LEVEL = "READ"


def scope_fences_tool(permission_level: Any) -> bool:
    """该权限等级的工具是否受作品范围围栏约束（D-26：只有写受约束）。"""
    return str(permission_level or "").strip().upper() != READ_PERMISSION_LEVEL


# T-098：纯元数据型工具（只返回清单信息：书名/作者/题材/字数/章节数，不含任何正文）。
# 低档即使拿不到可验证的"当前项目"也放行——围栏要挡的是"读别的作品的内容"，
# 不是"知道用户有哪些书"（孵化第一步还没有作品，此时书架是唯一可用的上下文）。
METADATA_ONLY_DOMAIN_TOOLS = frozenset({"novels.list"})


# 默认工作区目录名（backend/data/ai-workspace）
DEFAULT_WORKSPACE_DIRNAME = "ai-workspace"

# 权限级别集合（注册表 permission_level 的既有取值：READ / WRITE / DELETE / SYSTEM，
# 兼容 DESTROY / ADMIN / EXECUTE 等同类高危叫法）
WORKSPACE_WRITE_PERMISSIONS = frozenset({"READ", "WRITE"})

# 终端 / 命令执行类工具（read_only 一律拒；workspace_write 需工作区目录）
TERMINAL_TOOL_NAMES = frozenset({
    "terminal", "terminal_execute", "bash", "shell", "cmd", "powershell",
    "run_command", "execute_command", "sh", "zsh",
})

# workspace_write 仍然拒的系统级工具（按名判定，避免被注册成 READ/WRITE 就混过去）
WORKSPACE_WRITE_DENY_TOOLS = frozenset({
    "plugin_install", "mcp_call_tool", "workflow_run", "job_start",
})

# read_only 额外按名拒绝的工具（即使注册表把它们标成 READ 也不放行）
READ_ONLY_EXTRA_DENY_TOOLS = frozenset({
    "browser.interact", "browser_interact", "browser.assert", "browser_assert",
    # P1-6：act 是动作面（点击/输入/回车可能触发提交），只读档一律拒；
    # 下划线写法一并登记 —— 注册表被别的通道按 snake_case 注册时同样不该漏。
    "browser.act", "browser_act",
    "insert_text", "fill_form", "execute_page_action",
    "job_start", "workflow_run", "plugin_install", "mcp_call_tool",
})

# 名称里出现这些词元 → 视为文件类工具（含路径参数的工具同样视为文件类）
FILE_TOOL_TOKENS = frozenset({
    "file", "files", "fs", "dir", "dirs", "directory", "folder",
    "path", "paths", "terminal", "bash", "shell", "cmd", "command", "workspace",
})

PATH_ARG_KEYS = frozenset({
    "path", "file_path", "filepath", "file", "filename", "dir", "dir_path",
    "directory", "folder", "cwd", "workdir", "working_dir", "base_dir",
    "target_path", "output_path", "output_dir", "source_path", "dest_path",
    "destination", "save_path", "workspace_path", "root_dir", "full_path",
})

COMMAND_ARG_KEYS = frozenset({
    "command", "cmd", "script", "shell_command", "bash_command", "commands",
})

# 命令里出现这些字符 → 路径无法静态验证（变量 / 通配符 / 命令替换）
_UNVERIFIABLE_CHARS = ("$", "%", "*", "?", "`", "{", "}")

_TOKEN_SPLIT = re.compile(r"""[\s|;&<>()`'"]+""")
_URL_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*://")


# ============================================================
# access_mode 归一 / 校验
# ============================================================

def normalize_tier_name(tier: Any) -> str:
    """档位名 → global|incubation|creative；未知 / 空 / None 一律 global（不抛，与 parse 同口径）。

    不反向依赖 agent_tier：本模块是 access_mode 取值域的唯一真源，被 agent_tier 的使用者
    引用（agent_runtime / settings / dsh_bridge），反向 import 会造出循环依赖。
    接受 AgentTier 枚举成员（它是 str 子类，取底层字符串值即 "creative"）。
    """
    if isinstance(tier, str):
        candidate = tier.strip().lower()
        if candidate in TIER_DEFAULT_ACCESS_MODE:
            return candidate
    return "global"


def default_access_mode_for_tier(tier: Any = None) -> str:
    """该档在**策略行缺失**时的内置默认值（三档各有各的，不是统一的 full）。"""
    return TIER_DEFAULT_ACCESS_MODE[normalize_tier_name(tier)]


def access_mode_from_policy(policy: Any, tier: Any = None) -> str:
    """一条策略（可能整行不存在 / 可能缺字段 / 可能是垃圾值）→ 该档生效的权限档位。

    优先级固定为：策略里的**合法** access_mode > 该档内置默认。
    缺失与非法都落到内置默认，绝不"缺了就取最宽"（T-177）。
    """
    if isinstance(policy, dict):
        raw = policy.get(POLICY_ACCESS_MODE)
        if is_valid_access_mode(raw):
            # 旧字面量（confirm / workspace）在这里就要折成四档，否则调用方会拿旧值比对
            return normalize_access_mode(raw)
    return default_access_mode_for_tier(tier)


def normalize_access_mode(value: Any) -> str:
    """**单个字段值** → 四档之一（旧三档 / 旧四档字面量一并映射）。

    缺失 / 空串 / 非法 / 非字符串 一律视为 full：这是字段级归一，老策略 JSON 里
    没这个键时按 full 读（T-035 承诺不静默收紧）；**策略行整行缺失**的口径不在这里，
    由 default_access_mode_for_tier / access_mode_from_policy 按档位给内置默认。
    """
    return _canonical_or_empty(value) or ACCESS_MODE_FULL


def is_valid_access_mode(value: Any) -> bool:
    """POST 校验用：四档字面量 + 旧值别名合法（不做"非法即 full"的宽容）。"""
    return isinstance(value, str) and bool(_canonical_or_empty(value))


def access_mode_label(value: Any) -> str:
    return ACCESS_MODE_LABELS[normalize_access_mode(value)]


def access_mode_description(value: Any) -> str:
    return ACCESS_MODE_DESCRIPTIONS[normalize_access_mode(value)]


def derive_legacy_policy_fields(access_mode: Any) -> Dict[str, Any]:
    """四档 → 旧执行字段的**派生镜像**（写策略时一起落库，老调用方读到的仍是同一结论）。

    这两个字段（mutation_gate_mode / allow_terminal）只允许由档位派生，不再是独立开关：
      read_only        → always_ask（另由 access_mode 判死）+ 终端关
      workspace_write  → always_ask（逐次确认）+ 终端关
      auto             → auto（免确认）+ 终端开
      full             → auto（免确认）+ 终端开（工作区外另由档位放行）
    """
    mode = normalize_access_mode(access_mode)
    if mode == ACCESS_MODE_READ_ONLY:
        return {"mutation_gate_mode": "always_ask", "allow_terminal": False}
    if mode == ACCESS_MODE_WORKSPACE_WRITE:
        return {"mutation_gate_mode": "always_ask", "allow_terminal": False}
    return {"mutation_gate_mode": "auto", "allow_terminal": True}


def legacy_three_tier_to_mode(value: Any) -> str:
    """旧三档（read_only / confirm / auto）→ 四档；认不出来返回空串。"""
    return LEGACY_THREE_TIER.get(str(value or "").strip().lower(), "")


def resolve_stored_access_mode(
    policy: Any,
    legacy_three_tier: Any = None,
) -> str:
    """从"可能是历史数据的存储"里定出四档：**唯一真源的读时迁移规则**。

    三路证据（都可能是老版本写下的）：
      ① 旧三档 settings 键 ai_write_permission（read_only / confirm / auto）；
      ② 同一策略行里的旧执行字段（allow_terminal / mutation_gate_mode，旧四档选择器写的）；
      ③ 策略行自己的 access_mode 字段（四档或旧四档字面量）。
    规则：**能读出几个候选档位就取最窄的那个**（宁严不乱）。

    为什么取更窄：旧版本的两个控件各写一半，谁也说不清"最后一次点击"落在哪一路；
    取更窄保证过去的选择至少不会被放松（"我上次明明选了需确认，怎么变成完全权限了"
    这类投诉的唯一正确方向），而用户真想要更宽时，界面上点一次就生效。
    """
    candidates: List[str] = []
    from_legacy = legacy_three_tier_to_mode(legacy_three_tier)
    if from_legacy:
        candidates.append(from_legacy)
    if isinstance(policy, dict):
        gate = str(policy.get("mutation_gate_mode") or "").strip().lower()
        terminal = bool(policy.get("allow_terminal", False))
        stored_mode = _canonical_or_empty(policy.get(POLICY_ACCESS_MODE))
        # ① 旧执行字段（旧四档选择器 = 用户当时在面板上看到的那一档）
        if terminal:
            # 旧编码下 auto 与 full 都写 allow_terminal=True：access_mode 说得清就信它
            candidates.append(
                stored_mode if stored_mode in (ACCESS_MODE_AUTO, ACCESS_MODE_FULL)
                else ACCESS_MODE_FULL
            )
        elif gate == "read_only":
            candidates.append(ACCESS_MODE_READ_ONLY)
        elif gate == "auto":
            candidates.append(ACCESS_MODE_AUTO)
        elif gate:
            candidates.append(ACCESS_MODE_WORKSPACE_WRITE)
        # ② 策略行自己的 access_mode
        if stored_mode:
            candidates.append(stored_mode)
    if not candidates:
        return ACCESS_MODE_WORKSPACE_WRITE
    return min(candidates, key=lambda m: ACCESS_MODE_RANK[m])


# ============================================================
# 工具分类（纯名字判定，不看参数）
# ============================================================

def _name_variants(tool_name: str) -> Tuple[str, ...]:
    raw = str(tool_name or "").strip()
    if not raw:
        return ()
    return (raw, raw.replace("_", "."), raw.replace(".", "_"), raw.replace("-", "_"))


def is_terminal_tool(tool_name: Any) -> bool:
    """terminal / bash / shell / cmd / xterm.terminal 一类命令执行工具。"""
    for variant in _name_variants(tool_name):
        low = variant.lower()
        if low in TERMINAL_TOOL_NAMES:
            return True
        if low.rsplit(".", 1)[-1] in TERMINAL_TOOL_NAMES:
            return True
        if low.endswith((".terminal", "_terminal", ".bash", "_bash", ".shell", "_shell")):
            return True
    return False


def is_file_tool(tool_name: Any, arguments: Any = None) -> bool:
    """文件类工具：名字命中文件词元，或参数里带路径 / 命令参数。"""
    name = str(tool_name or "").strip()
    if name:
        if is_terminal_tool(name):
            return True
        for variant in _name_variants(name):
            low = variant.lower()
            if low in FILE_TOOL_TOKENS:
                return True
            for token in re.split(r"[._\-/]+", low):
                if token and token in FILE_TOOL_TOKENS:
                    return True
    if isinstance(arguments, dict):
        for key in arguments:
            normalized = str(key).strip().lower()
            if normalized in PATH_ARG_KEYS or normalized in COMMAND_ARG_KEYS:
                return True
    return False


def _matches_any(tool_name: str, table: frozenset) -> bool:
    for variant in _name_variants(tool_name):
        low = variant.lower()
        if low in table or low.rsplit(".", 1)[-1] in table:
            return True
    return False


# ============================================================
# 核心：access_mode × permission_level × 工具名 → 放行/拒绝（纯函数）
# ============================================================

# ------------------------------------------------------------
# T-346：六类动作 + 四档 × 六类的唯一判定表
# ------------------------------------------------------------

ACTION_READ = "read"
ACTION_WRITE_INSIDE = "write_inside"
ACTION_WRITE_OUTSIDE = "write_outside"
ACTION_COMMAND = "command"
ACTION_DELETE = "delete"
ACTION_NETWORK = "network"

ACTIONS: Tuple[str, ...] = (
    ACTION_READ,
    ACTION_WRITE_INSIDE,
    ACTION_WRITE_OUTSIDE,
    ACTION_COMMAND,
    ACTION_DELETE,
    ACTION_NETWORK,
)

# 联网 / 外部系统直连调用（只有完全权限放行：直连任意 URL / 外部系统天然越过"当前项目"边界；
# 纯搜索引擎只读查询 web_search 由会话联网开关独立管控，不在此拦截，确保创作 AI / 孵化 AI 正常查资料）
NETWORK_TOOL_NAMES = frozenset({
    "web_fetch", "fetch_url", "http_request", "http_get", "http_post",
    "mcp_call_tool", "browser_open", "browser_navigate", "browser_click", "browser_type",
    "download", "curl",
})

# 判定表：(是否放行, 是否需人工确认)。四档 × 六类 = 24 格，逐格钉死（tests/test_t346）。
# "要二次确认"的格：需确认档的写/命令/删除、自动执行档的**越界写**、两档的越界写。
# 完全权限只在"工作区外写"这一格要二次确认 —— 那是四档里唯一的例外出口；
# 自动执行档与它的差别只有一处：危险命令（见 assess_command）也要确认，完全权限不问。
JUDGMENT_TABLE: Dict[str, Dict[str, Tuple[bool, bool]]] = {
    ACCESS_MODE_READ_ONLY: {
        ACTION_READ: (True, False),
        ACTION_WRITE_INSIDE: (False, False),
        ACTION_WRITE_OUTSIDE: (False, False),
        ACTION_COMMAND: (False, False),
        ACTION_DELETE: (False, False),
        ACTION_NETWORK: (False, False),
    },
    ACCESS_MODE_WORKSPACE_WRITE: {
        ACTION_READ: (True, False),
        ACTION_WRITE_INSIDE: (True, True),
        ACTION_WRITE_OUTSIDE: (False, False),
        ACTION_COMMAND: (True, True),
        ACTION_DELETE: (True, True),
        ACTION_NETWORK: (False, False),
    },
    # T-439（D1-3）：自动执行档的"工作区外写"从 (拒) 改成 (放行 + 需确认)。
    # 依据是本体同名档的定义：permission-presets 的 auto = (danger-full-access, ask)
    # —— 沙箱放开、审批仍在（K:packages/interaction/permission-presets/src/index.ts:81-92）。
    # 原来这一格是"直接拒"，配上内核侧被压成 never 的审批，用户看到的是
    # "自动执行 = 无脑执行"：越界一句都不问。现在这一格走工单（梨侧审批卡）。
    ACCESS_MODE_AUTO: {
        ACTION_READ: (True, False),
        ACTION_WRITE_INSIDE: (True, False),
        ACTION_WRITE_OUTSIDE: (True, True),
        ACTION_COMMAND: (True, False),
        ACTION_DELETE: (True, False),
        ACTION_NETWORK: (False, False),
    },
    ACCESS_MODE_FULL: {
        ACTION_READ: (True, False),
        ACTION_WRITE_INSIDE: (True, False),
        ACTION_WRITE_OUTSIDE: (True, True),
        ACTION_COMMAND: (True, False),
        ACTION_DELETE: (True, False),
        ACTION_NETWORK: (True, False),
    },
}


def judge_table_cell(access_mode: Any, action: Any) -> Tuple[bool, bool]:
    """判定表的一格 → (allowed, requires_confirmation)。参数非法一律按最窄处理。"""
    mode = normalize_access_mode(access_mode)
    kind = str(action or "").strip().lower()
    row = JUDGMENT_TABLE.get(mode) or JUDGMENT_TABLE[ACCESS_MODE_READ_ONLY]
    return row.get(kind, (False, False))


@dataclass(frozen=True)
class PermissionDecision:
    """一次权限裁决。**唯一**的裁决结果类型（api / 内核 / 测试都只认它）。"""

    mode: str
    action: str
    allowed: bool
    requires_confirmation: bool
    code: str
    reason: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "access_mode": self.mode,
            "access_mode_label": ACCESS_MODE_LABELS[self.mode],
            "action": self.action,
            "allowed": self.allowed,
            "requires_confirmation": self.requires_confirmation,
            "reason_code": self.code,
            "reason": self.reason,
        }


def is_network_tool(tool_name: Any) -> bool:
    """联网 / 外部系统调用类工具。"""
    for variant in _name_variants(str(tool_name or "")):
        low = variant.lower()
        if low in NETWORK_TOOL_NAMES or low.rsplit(".", 1)[-1] in NETWORK_TOOL_NAMES:
            return True
    return False


# ------------------------------------------------------------
# T-439（D1-3）：危险命令识别
# ------------------------------------------------------------
# 为什么要有这一段：判定表按"动作类型"分格，而"命令"这一格在自动执行档是
# (放行, 免确认) —— 于是 `rm -rf /` 与 `dir` 在自动执行档里一模一样。本体那一侧的
# 危险动作是**沙箱 + 动作级审批**两道（K:packages/sandbox/sandbox/src/escalation.ts），
# 我们的沙箱在 auto/full 档放开（D2-3 的既定理由），所以第二道必须落到这里：
# 命令文本本身进判定，危险的按"要确认"处理。
#
# 口径：只认**明确破坏性**的写法，不做"危险度打分"。宁可少拦（漏掉的花式写法由
# 用户自己看得见的工单兜住），也不要多拦（把 `ls` 判成危险会让用户把 autо 档关掉）。
DANGEROUS_COMMAND_RULES: tuple = (
    # 下载即执行：把远端内容直接喂给解释器
    (r"(?i)\b(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z|k|da)?sh\b",
     "把网上下载的内容直接交给 shell 执行"),
    (r"(?i)\b(?:curl|wget|iwr|invoke-webrequest)\b[^\n|]*\|\s*(?:iex|invoke-expression|powershell|pwsh)\b",
     "把网上下载的内容直接交给 PowerShell 执行"),
    (r"(?i)\b(?:iex|invoke-expression)\b", "把字符串当命令执行（内容不可读）"),
    (r"(?i)\bpowershell(?:\.exe)?\b[^\n]*\s-e(?:nc|ncodedcommand)?\s", "PowerShell 编码命令（内容不可读）"),
    # 递归/强制删除系统级落点
    (r"(?i)\brm\s+(?:-[a-zA-Z]*\s+)*-[a-zA-Z]*r[a-zA-Z]*\s+(?:/\*?|~/?\*?|[a-zA-Z]:[\\/]\*?)\s*$",
     "递归删除根目录 / 整个磁盘"),
    (r"(?i)\b(?:del|erase)\b[^\n]*(?:/[fsq]\b[^\n]*){2}", "强制递归删除"),
    (r"(?i)\b(?:rd|rmdir)\b[^\n]*/s\b", "递归删除目录"),
    # 磁盘 / 引导 / 账户 / 关机
    (r"(?i)\bformat\s+[a-zA-Z]:", "格式化磁盘"),
    (r"(?i)\b(?:mkfs(?:\.\w+)?|diskpart|bcdedit)\b", "改分区表 / 引导记录"),
    (r"(?i)\bdd\s+if=", "按块覆写设备"),
    (r"(?i)\b(?:shutdown|reboot|poweroff|halt)\b", "关机 / 重启本机"),
    (r"(?i)\breg\s+(?:delete|add)\b", "改注册表"),
    (r"(?i)\bnet\s+(?:user|localgroup)\b", "改系统账户 / 组"),
    # 提权
    (r"(?i)\b(?:sudo|runas)\b", "以更高权限执行"),
)


@dataclass(frozen=True)
class CommandVerdict:
    """一条命令的判定结果：危险与否 + 为什么（人话，给工单/日志看）。"""

    dangerous: bool
    reasons: Tuple[str, ...] = ()

    def summary(self) -> str:
        return "；".join(self.reasons)


def assess_command(command: Any, *, truncated: bool = False) -> CommandVerdict:
    """命令文本 → 危险与否。

    两个事实来源：
      · 命中 DANGEROUS_COMMAND_RULES 的写法；
      · 命令被截断（门禁只收到头尾，见内核 LZH_GATE_ARG_MAX）⇒ 无法确认全貌，
        一律按危险处理（fail-closed 的方向是"多问一次"，不是"直接放行"）。
    """
    text = str(command or "")
    reasons = [
        why for pattern, why in DANGEROUS_COMMAND_RULES
        if re.search(pattern, text)
    ]
    if truncated:
        reasons.append("命令过长，只收到头尾，无法确认全貌")
    return CommandVerdict(dangerous=bool(reasons), reasons=tuple(reasons))


def command_from_arguments(arguments: Any) -> Tuple[str, bool]:
    """门禁请求里的真实参数 → (命令文本, 是否被截断)。

    T-443（D1-4）：内核 P-05 现在把 **判定所需的真实参数** 随门禁请求发来
    （path / cwd / command，见 K:packages/core/tools/src/types.ts 的 lzhGateArguments）。
    这里只读命令那两个字段，**不拼别的入参**：文件正文永远不进判定，也不进日志。

    截断口径：内核超长时把头尾拼起来，并把被截断的字段名放进 arguments_truncated。
    那个事实必须带进判定 —— 「只看到半条命令」不能当「命令就是这半条」放行。
    """
    args = arguments if isinstance(arguments, dict) else {}
    text = args.get("command")
    if not isinstance(text, str) or not text.strip():
        alt = args.get("cmd")
        text = alt if isinstance(alt, str) else ""
    marks = args.get("arguments_truncated")
    cut = False
    if isinstance(marks, (list, tuple, set)):
        cut = any(str(item).strip().lower() in {"command", "cmd"} for item in marks)
    elif marks is True:
        cut = True
    return str(text or ""), bool(cut)


def classify_action(
    permission_level: Any,
    tool_name: Any,
    *,
    outside_workspace: bool = False,
) -> str:
    """工具 + 权限等级 + 落点 → 判定表的六类动作之一。

    顺序：联网 > 工作区外写 > 命令 > 删除 > 工作区内写 > 读。
    """
    name = str(tool_name or "").strip()
    level = str(permission_level or "").strip().upper()
    if is_network_tool(name):
        return ACTION_NETWORK
    if outside_workspace and level != READ_PERMISSION_LEVEL:
        return ACTION_WRITE_OUTSIDE
    if is_terminal_tool(name):
        return ACTION_COMMAND
    if level == "DELETE" or _matches_any(name, _DELETE_TOOL_NAMES):
        return ACTION_DELETE
    if level != READ_PERMISSION_LEVEL:
        return ACTION_WRITE_INSIDE
    return ACTION_READ


_DELETE_TOOL_NAMES = frozenset({
    "delete", "remove", "rm", "rmdir", "unlink", "delete_file", "delete_dir",
    "novels.delete", "chapters.delete",
})

# 系统级权限等级：工作区内修改 / 自动执行两档一律不放（只有完全权限放）
SYSTEM_PERMISSION_LEVELS = frozenset({"SYSTEM", "DESTROY", "ADMIN", "EXECUTE", "INSTALL"})


def judge_action(
    access_mode: Any,
    *,
    action: Any = None,
    permission_level: Any = READ_PERMISSION_LEVEL,
    tool_name: Any = "",
    workspace_root: Any = None,
    outside_workspace: bool = False,
    command: Any = "",
    command_truncated: bool = False,
) -> PermissionDecision:
    """**全系统唯一的权限判定函数**（T-346）。

    ai_write_permission.decide_write（写门禁）与 agent_runtime（工具门禁）都只调它，
    不允许任何模块自己再写一张 if/else 权限表。

    参数 action 为空时由 classify_action 从工具名 / 权限等级 / 落点推出来。
    返回 PermissionDecision：allowed 表示"这档允许做这件事"，requires_confirmation
    表示"要做，但必须先问用户"（仅可查看档永不要求确认，因为它直接拒）。

    唯一的附加条件：命令执行类在 workspace_write / auto 档要求已配置工作区目录
    （终端没有工作区就是全域执行，这两档不放）。

    T-439：命令文本与"是否被截断"这两个事实也进判定 —— 判定表只按动作类型分格，
    而"命令"这一格在自动执行档是免确认的；危险命令（assess_command）与越界写
    （outside_workspace）一样，在自动执行档要**先问一次**（本体 auto = ask）。
    """
    mode = normalize_access_mode(access_mode)
    kind = str(action or "").strip().lower()
    if kind not in ACTIONS:
        kind = classify_action(permission_level, tool_name, outside_workspace=outside_workspace)

    allowed, needs_confirm = judge_table_cell(mode, kind)

    if allowed and kind == ACTION_COMMAND and mode in (
        ACCESS_MODE_WORKSPACE_WRITE, ACCESS_MODE_AUTO,
    ) and not str(workspace_root or "").strip():
        return PermissionDecision(
            mode=mode, action=kind, allowed=False, requires_confirmation=False,
            code=CODE_WORKSPACE_NOT_CONFIGURED,
            reason=(
                f"当前权限档为{ACCESS_MODE_LABELS[mode]}：未设置工作区目录"
                f"（workspace_root 为空），命令 '{str(tool_name or '')}' 不放行"
            ),
        )

    system_grade = str(permission_level or "").strip().upper() in SYSTEM_PERMISSION_LEVELS
    # 系统级等级只在"工作区内写入"这一类上加严；命令 / 删除 / 网络各自按判定表的列走
    if allowed and system_grade and mode != ACCESS_MODE_FULL and kind == ACTION_WRITE_INSIDE:
        return PermissionDecision(
            mode=mode, action=kind, allowed=False, requires_confirmation=False,
            code=CODE_ACCESS_MODE_DENIED,
            reason=(
                f"当前权限档为{ACCESS_MODE_LABELS[mode]}：'{str(tool_name or '')}' "
                "属系统级操作，本档不放行"
            ),
        )

    if not allowed:
        return PermissionDecision(
            mode=mode, action=kind, allowed=False, requires_confirmation=False,
            code=CODE_ACCESS_MODE_DENIED, reason=_deny_reason(mode, kind, tool_name),
        )

    if kind == ACTION_WRITE_OUTSIDE and allowed and needs_confirm:
        # T-439：auto 与 full 的越界写都落到这里（两档的差别在"要不要问"，
        # 而那由判定表的 requires_confirmation 说，不再写死 mode == full）。
        return PermissionDecision(
            mode=mode, action=kind, allowed=True, requires_confirmation=True,
            code="outside_workspace_confirmed",
            reason=(
                f"当前权限档为{ACCESS_MODE_LABELS[mode]}：这一步写到当前项目之外，"
                "会先问你一次并留下记录"
            ),
        )

    if kind == ACTION_COMMAND and allowed and mode == ACCESS_MODE_AUTO:
        verdict = assess_command(command, truncated=command_truncated)
        if verdict.dangerous:
            return PermissionDecision(
                mode=mode, action=kind, allowed=True, requires_confirmation=True,
                code="dangerous_command_confirm",
                reason=(
                    f"当前权限档为{ACCESS_MODE_LABELS[mode]}：这条命令可能改动系统"
                    f"（{verdict.summary()}），会先问你一次"
                ),
            )

    return PermissionDecision(
        mode=mode, action=kind, allowed=True, requires_confirmation=needs_confirm,
        code="needs_confirmation" if needs_confirm else "allowed", reason="",
    )


def _deny_reason(mode: str, kind: str, tool_name: Any) -> str:
    label = ACCESS_MODE_LABELS[mode]
    name = str(tool_name or "").strip()
    if kind == ACTION_WRITE_OUTSIDE:
        return f"当前权限档为{label}：只能改当前项目里的内容，项目外不放行（工具 '{name}'）"
    if mode == ACCESS_MODE_READ_ONLY:
        if kind == ACTION_READ:
            return (
                f"当前权限档为仅可查看：文件类 / 终端类工具一律不放行，"
                f"只能查看作品数据（工具 '{name}'）"
            )
        return (
            f"当前权限档为仅可查看：'{name}' 属修改 / 系统级操作，本档不放行"
            "（只能读取，不能替你改任何内容）"
        )
    if kind == ACTION_NETWORK:
        return (
            f"当前权限档为{label}：'{name}' 属联网 / 外部系统操作，本档不放行"
            "（外部访问只在完全权限下开放）"
        )
    return f"当前权限档为{label}：'{name}' 不在本档放行范围"


def access_mode_allows(
    access_mode: Any,
    permission_level: Any,
    tool_name: Any,
    workspace_root: Any = None,
) -> Tuple[bool, str]:
    """兼容层：judge_action 的 (放行?, 拒绝理由) 两元组视图。

    "要确认"不算拒绝 —— 确认由门禁 / 工单那一层处理；这里只回答"这档允许做吗"。
    """
    mode = normalize_access_mode(access_mode)
    name = str(tool_name or "").strip()
    level = str(permission_level or "").strip().upper()

    # 仅可查看档的两条既有附加拒（文件 / 终端类连读都不放）
    if mode == ACCESS_MODE_READ_ONLY and level == READ_PERMISSION_LEVEL:
        if is_terminal_tool(name):
            return False, f"当前权限档为仅可查看：终端与系统命令一律不放行（工具 '{name}'）"
        if is_file_tool(name):
            return False, (
                f"当前权限档为仅可查看：文件类工具一律不放行，"
                f"连读取文件也不允许，只能查看作品数据（工具 '{name}'）"
            )
        if _matches_any(name, READ_ONLY_EXTRA_DENY_TOOLS):
            return False, f"当前权限档为仅可查看：'{name}' 属交互 / 系统级操作，本档不放行"
    if mode == ACCESS_MODE_WORKSPACE_WRITE and _matches_any(name, WORKSPACE_WRITE_DENY_TOOLS):
        return False, (
            f"当前权限档为工作区内修改：'{name}' 属系统级操作"
            "（插件安装 / MCP 调用 / 工作流 / 后台任务），本档不放行"
        )

    decision = judge_action(
        mode, permission_level=level, tool_name=name,
        workspace_root=workspace_root, outside_workspace=False,
    )
    return (True, "") if decision.allowed else (False, decision.reason)


# ============================================================
# 结构化拒绝体
# ============================================================

def denial(code: str, message: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """统一拒绝体：{code, success, error_code, message, data}（与 tier_denied 同形）。"""
    return {
        "code": code,
        "success": False,
        "error_code": code,
        "message": message,
        "data": dict(data),
    }


def access_mode_denial(
    access_mode: Any,
    tool_name: Any,
    permission_level: Any,
    reason: str,
) -> Dict[str, Any]:
    mode = normalize_access_mode(access_mode)
    label = ACCESS_MODE_LABELS[mode]
    data = {
        "access_mode": mode,
        "access_mode_label": label,
        "tool": str(tool_name or ""),
        "required_permission": str(permission_level or "").strip().upper() or "UNKNOWN",
        "reason": reason,
    }
    return denial(
        CODE_ACCESS_MODE_DENIED,
        f"权限档「{label}」（{mode}）拒绝工具 '{tool_name}'：{reason}",
        data,
    )


# ============================================================
# 工作区目录（文件层围栏）
# ============================================================

def _paths():
    """延迟导入：既避免循环依赖，也让测试 monkeypatch 的 DATA_DIR 生效。"""
    from app.core import paths as _paths_module
    return _paths_module


def default_workspace_root() -> str:
    """默认工作区目录绝对路径 = **软件根目录**（不创建）。

    T-346：改这里的原因 —— 原来默认是 backend/data/ai-workspace，而 DSH 内核真围栏取的是
    cwd=软件根，两套不同源（T-344 审计）。现在两边读同一个值：软件根。
    用户要更窄就在设置页把它改成任意子目录（改动立刻生效，见 agent_runtime 的围栏）。
    """
    return os.path.realpath(str(Path(_paths().REPO_ROOT)))


def legacy_default_workspace_root() -> str:
    """T-346 **之前**的内置默认（backend/data/ai-workspace）。

    只用于识别老库里存下的那一个值：它与 DSH 内核围栏（spawn cwd = 软件根，见
    dsh_bridge._workspace_root）不同源，不改掉就是两套围栏（T-344 审计）。
    """
    return os.path.realpath(str(Path(_paths().DATA_DIR) / DEFAULT_WORKSPACE_DIRNAME))


def _unify_legacy_default(real_path: str) -> str:
    """老默认值（backend/data/ai-workspace）→ 软件根；其它路径原样返回。

    "用户没改过"和"用户要求收紧到 data/ai-workspace"在库里的样子完全一样，
    所以统一按前者处理（宁可与内核围栏对齐，也不留两套不同的根）。真要更窄，
    在设置页里选任意子目录 —— 那是明确的选择，不会被这里的迁移覆盖。
    """
    try:
        if os.path.normcase(real_path) == os.path.normcase(legacy_default_workspace_root()):
            return default_workspace_root()
    except OSError:  # pragma: no cover - 路径不可归一时按原值
        return real_path
    return real_path


def workspace_root_configured(workspace_root: Any) -> bool:
    return bool(str(workspace_root or "").strip())


def _absolutize(raw: str) -> Path:
    candidate = Path(os.path.expanduser(raw))
    if not candidate.is_absolute():
        candidate = Path(_paths().REPO_ROOT) / candidate
    return candidate


def resolve_workspace_root(workspace_root: Any) -> Optional[str]:
    """策略值 → 绝对 realpath；空 → None（未设置）。不创建目录。"""
    raw = str(workspace_root or "").strip()
    if not raw:
        return None
    try:
        return _unify_legacy_default(os.path.realpath(str(_absolutize(raw))))
    except OSError as exc:
        logger.warning("[AccessMode] 工作区路径无法归一: %s (%s)", raw, exc)
        return None


def _materialize(target: Path) -> Optional[str]:
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("[AccessMode] 工作区目录不可用/无法创建: %s (%s)", target, exc)
        return None
    if not target.is_dir():
        logger.warning("[AccessMode] 工作区路径不是目录: %s", target)
        return None
    return _unify_legacy_default(os.path.realpath(str(target)))


def ensure_workspace_dir(workspace_root: Any) -> Optional[str]:
    """按策略里配的路径建目录（不做默认回退）→ 绝对 realpath；空 / 不可用 → None。

    空值语义是"未设置"，**绝不**在围栏处偷偷回退到默认目录：否则用户清空
    workspace_root 后文件类工具仍会被默认目录放行，等于配置不生效。
    """
    raw = str(workspace_root or "").strip()
    if not raw:
        return None
    return _materialize(_absolutize(raw))


def ensure_default_workspace_root() -> Optional[str]:
    """默认工作区目录（T-346 起 = 软件根，与内核围栏同一个值）：不存在则创建 → realpath。"""
    return _materialize(Path(default_workspace_root()))


def path_within(root_real: Any, candidate: Any) -> bool:
    """candidate 的 realpath 是否落在 root_real 之内（解符号链接 + 大小写归一）。"""
    root_raw = str(root_real or "").strip()
    cand_raw = str(candidate or "").strip()
    if not root_raw or not cand_raw:
        return False
    root = os.path.normcase(os.path.realpath(root_raw).rstrip("\\/"))
    target = os.path.normcase(os.path.realpath(cand_raw).rstrip("\\/"))
    if not root or not target:
        return False
    if target == root:
        return True
    return target.startswith(root + os.sep) or target.startswith(root + "/")


def _candidate_real(root_real: str, token: str) -> str:
    expanded = os.path.expanduser(str(token))
    if not os.path.isabs(expanded):
        expanded = os.path.join(root_real, expanded)
    return os.path.realpath(expanded)


def _command_tokens(value: Any) -> List[str]:
    if isinstance(value, (list, tuple)):
        raw = " ".join(str(item) for item in value)
    else:
        raw = str(value or "")
    tokens: List[str] = []
    for chunk in _TOKEN_SPLIT.split(raw):
        token = chunk.strip().strip(",")
        if not token:
            continue
        if token.startswith("-"):
            token = token.lstrip("-")
            if "=" in token:
                token = token.split("=", 1)[1]
        elif "=" in token:
            token = token.split("=", 1)[1]
        token = token.strip().strip(",")
        if not token:
            continue
        if _URL_PATTERN.match(token):
            continue
        if "/" not in token and "\\" not in token and not token.startswith("~"):
            continue
        tokens.append(token)
    return tokens


def _path_candidates(tool_name: str, arguments: Dict[str, Any]) -> Tuple[List[str], str]:
    """从参数里抽出所有"看起来是路径"的片段；返回 (路径列表, 无法验证的原因)。"""
    candidates: List[str] = []
    for key, value in arguments.items():
        normalized = str(key).strip().lower()
        if normalized in COMMAND_ARG_KEYS:
            for token in _command_tokens(value):
                if any(ch in token for ch in _UNVERIFIABLE_CHARS):
                    return [], f"命令片段 '{token}' 含变量或通配符，无法静态验证其落点"
                candidates.append(token)
            continue
        if normalized not in PATH_ARG_KEYS:
            continue
        values = value if isinstance(value, (list, tuple)) else [value]
        for item in values:
            text = str(item or "").strip()
            if not text:
                continue
            if any(ch in text for ch in _UNVERIFIABLE_CHARS):
                return [], f"路径参数 '{text}' 含变量或通配符，无法静态验证其落点"
            candidates.append(text)
    return candidates, ""


# ============================================================
# 工作区两层围栏（需要工具参数，故与 access_mode 层分开）
# ============================================================

def session_scope_required_denial(tool_name: Any) -> Dict[str, Any]:
    """低档拿不到"当前项目"时的拒绝体：范围无法确认 ⇒ 不读，而不是默认不设限。"""
    name = str(tool_name or "").strip()
    reason = (
        f"只能修改当前项目的内容：本次会话没有可验证的项目归属，"
        f"'{name}' 会改到哪一部作品无法确认（读别的作品不受此限）"
    )
    return denial(CODE_WORKSPACE_SCOPE_REQUIRED, reason, {
        "workspace_novel_id": "",
        "tool": name,
        "scope_required": True,
        "reason": reason,
    })


def scope_unverified_denial(tool_name: Any, scope: Any) -> Dict[str, Any]:
    """调用方显式声明的 scope 不属于本用户数据时的拒绝体（声明为假 → 不放行）。"""
    name = str(tool_name or "").strip()
    value = str(scope or "").strip()
    reason = (
        f"只能修改当前项目的内容：调用方声明的项目 {value} 不在本机作品库里，"
        f"'{name}' 要改的那一部无法验证"
    )
    return denial(CODE_WORKSPACE_SCOPE_UNVERIFIED, reason, {
        "workspace_novel_id": value,
        "tool": name,
        "scope_required": True,
        "reason": reason,
    })


def check_workspace_fences(
    tool_name: Any,
    arguments: Any,
    *,
    access_mode: Any = None,
    workspace_root: Any = None,
    workspace_novel_id: Any = None,
    scope_required: bool = False,
    scope_source: str = "",
    permission_level: Any = None,
    scope_write_only: bool = False,
) -> Optional[Dict[str, Any]]:
    """工作区两层围栏：放行 → None；拒绝 → 结构化拒绝体。

    ① 作品范围（数据层）：novel_id 不一致 → workspace_scope_denied；
       工具不带 novel_id → 放行 + warning（不因"判定不了"拒掉全部）。
       scope_required=True（T-089 孵化/创作两档的领域读端点）时语义收紧：
       没有可验证的 scope → workspace_scope_required；带 novel_id 的工具一律要求
       值等于 scope（"判定不了"只剩「本身不带 novel_id」，且该情形由调用方按档过滤结果）。
       T-098 例外：METADATA_ONLY_DOMAIN_TOOLS（纯清单类）不因"没有 scope"被拒——
       它们不读正文，没有"越界读内容"可言。
       D-26（scope_write_only=True）：**只有写**受这一层约束。permission_level == READ
       的工具可跨项目读 —— 数据层围栏整层跳过（novels.list 这类本来就在例外里，
       现在是"所有读"都适用）；写动作的判定与拒绝文案一字不变。
    ② 目录范围（文件层）：realpath 必须落在 realpath(workspace_root) 之下。
       D-26 不影响这一层：读工具在 read_only / workspace_write 档的文件面本就由
       access_mode 层判死，目录围栏只对真正会碰文件的工具生效。
    """
    mode = normalize_access_mode(access_mode)
    args = arguments if isinstance(arguments, dict) else {}
    name = str(tool_name or "").strip()

    scope = str(workspace_novel_id or "").strip()
    # D-26：读可跨项目 ⇒ 数据层围栏对 READ 工具整层跳过
    if scope_write_only and not scope_fences_tool(permission_level):
        scope = ""
        scope_required = False
    if not scope and scope_required and name not in METADATA_ONLY_DOMAIN_TOOLS:
        return session_scope_required_denial(name)
    if scope:
        raw_novel = args.get("novel_id")
        if raw_novel is None or str(raw_novel).strip() == "":
            logger.warning(
                "[AccessMode] 工具 %s 不带 novel_id，无法判定作品归属；按放行处理（工作区限定=%s）",
                name, scope,
            )
        elif str(raw_novel).strip() != scope:
            reason = (
                f"只能修改当前项目的内容：当前孵化 / 创作的是作品 {scope}，"
                f"'{name}' 试图修改作品 {raw_novel}（读别的作品不受此限）"
            )
            return denial(CODE_WORKSPACE_SCOPE_DENIED, reason, {
                "workspace_novel_id": scope,
                "scope_source": scope_source,
                "tool": name,
                "novel_id": str(raw_novel),
                "reason": reason,
            })

    # read_only 在 access_mode 层已整体拒绝文件类工具，这里无需重复
    if mode == ACCESS_MODE_READ_ONLY:
        return None
    if not is_file_tool(name, args):
        return None

    root_real = ensure_workspace_dir(workspace_root)
    if not root_real:
        reason = (
            f"未设置工作区目录（workspace_root 为空）：'{name}' 属文件类工具，"
            "必须先设置工作区才能执行"
        )
        return denial(CODE_WORKSPACE_NOT_CONFIGURED, reason, {
            "workspace_root": "",
            "tool": name,
            "access_mode": mode,
            "reason": reason,
        })

    candidates, unverifiable = _path_candidates(name, args)
    if unverifiable:
        reason = f"该命令含路径，无法验证是否在工作区内（工作区：{root_real}）：{unverifiable}"
        return denial(CODE_WORKSPACE_DENIED, reason, {
            "workspace_root": root_real,
            "tool": name,
            "path": "",
            "access_mode": mode,
            "reason": reason,
        })

    for token in candidates:
        real = _candidate_real(root_real, token)
        if not path_within(root_real, real):
            reason = (
                f"路径越界：'{token}'（归一后 {real}）不在工作区目录 {root_real} 之内"
            )
            return denial(CODE_WORKSPACE_DENIED, reason, {
                "workspace_root": root_real,
                "tool": name,
                "path": real,
                "raw_path": token,
                "access_mode": mode,
                "reason": reason,
            })
    return None
