"""
Agent 权限三档分层（global / incubation / creative）—— 层级不可配置，能力集只能在上限内收窄。

产品语义（用户已定，不可改）：
- 三档：global（全局 AI，系统级）> incubation（孵化 AI）＝ creative（创作 AI）
- 孵化与创作**同级**，都低于 global；任何一档都不能被提升到 global 同级
- 层级关系写死在代码里（本文件的 ceiling 常量）；每档的能力集可配置，但只能在该档
  ceiling 之内**收窄**，不能放开
- ceiling 只存在代码常量里，**不落库**（settings 表只存「收窄后的实际开关」）

runtime 校验入口：
  - `ceiling_for(tier)`            该档允许出现的键上限
  - `is_key_allowed(tier, key)`    单键是否在上限内
  - `validate_grants(...)`         把一份策略请求折算成逐项超限/未知键清单（供 400 响应体）

键名来源（T-013e 起以注册表为唯一真源；T-013f 起按业务域分集）：
  - 能力键取自 backend/app/api/settings.py 的 _DEFAULT_CAPABILITIES
  - 工具键不再手抄：由 registry_tool_index() 从 AgentToolRegistry 枚举
    「工具名 + permission_level」，再由规则表（SUBTIER_DENY_TOOLS /
    CREATIVE_WRITE_ALLOW / INCUBATION_WRITE_ALLOW / INCUBATION_ONLY_TOOL_KEYS /
    CREATIVE_ONLY_TOOL_KEYS / SHARED_CAPABILITY_TOOL_KEYS）决定落哪档
  - 孵化 AI 与创作 AI **同级不同集**（docs/改造执行方案.md D-08/D-09）：
    共有面 = 只读检索/查询，差异面由两张 ONLY 表逐条声明（每条带业务理由）
  - 覆盖率 100% / ghost = 0 / 双向差集非空 由
    tests/test_agent_tier_registry_alignment.py 棘轮钉住
"""
import importlib
import logging
import os
from enum import Enum
from typing import Dict, FrozenSet, Iterable, List, Optional, Tuple

TIER_ENV_HINT = "agent-tier"

logger = logging.getLogger(__name__)


class AgentTier(str, Enum):
    """三档分层。值即 API 查询参数（global|incubation|creative）。"""

    GLOBAL = "global"
    INCUBATION = "incubation"
    CREATIVE = "creative"

    @classmethod
    def parse(cls, value: Optional[str]) -> "AgentTier":
        """把外部字符串解析为档位；None / 空串按 global（向后兼容的默认档）。"""
        if value is None or str(value).strip() == "":
            return cls.GLOBAL
        normalized = str(value).strip().lower()
        for tier in cls:
            if tier.value == normalized:
                return tier
        raise ValueError(
            "非法档位 '%s'，允许值: %s" % (value, [t.value for t in cls])
        )


TIER_LABELS: Dict[AgentTier, str] = {
    AgentTier.GLOBAL: "全局 AI",
    AgentTier.INCUBATION: "孵化 AI",
    AgentTier.CREATIVE: "创作 AI",
}

TIER_DESCRIPTIONS: Dict[AgentTier, str] = {
    AgentTier.GLOBAL: "系统级最高档：全量工具与扩展能力，含插件安装、系统终端与外设操控",
    AgentTier.INCUBATION: "素材孵化域：只读检索 + 设定类写入，与创作 AI 同级，低于全局 AI",
    AgentTier.CREATIVE: "正文创作域：角色/大纲/伏笔/时间线等创作写入，与孵化 AI 同级，低于全局 AI",
}


class KeyKind(str, Enum):
    CAPABILITY = "capability"
    TOOL = "tool"


class KeyRisk(str, Enum):
    READ = "read"
    WRITE = "write"
    DESTRUCTIVE = "destructive"
    SYSTEM = "system"
    HIGH_PRIVILEGE = "high_privilege"


# ============================================================
# 能力键（与 settings.py 的 _DEFAULT_CAPABILITIES 同源）
# ============================================================

CAPABILITY_KEYS: Tuple[str, ...] = ("computer_use", "browser_control", "app_launch")


# ============================================================
# T-013e：三档 ceiling 以**运行时注册表**为唯一真源
# ------------------------------------------------------------
# 旧做法的问题（实测；face = 真实 startup 全量注册后的 169 个工具）：
#   · 键表是手抄的一代旧名，与注册表不同源 → 13 个键查不到同名工具；
#   · 41 个真实工具没被任何键登记，其中含创作域真正的写工具 add_outline /
#     save_chapter_content / update_character；
#   · 开闸后 creative 拒 126/169（创作直接残废）。
# 现在的做法：
#   1. registry_tool_index() 从 AgentToolRegistry 枚举「工具名 + permission_level」，
#      并补上 main.py startup 里**内联注册**、没有初始化函数可调的那几个；
#   2. 三档成员由规则生成（_build_tier_tool_keys）：规则里只写业务判断，不写名字全集，
#      名字一律来自注册表 → 新增工具不可能「查不到」，也不会漏登记；
#   3. LEGACY_TOOL_ALIASES 只承担「旧名 → 现名」迁移（本版为空，判明结论见其注释）；
#   4. 覆盖率 / ghost = 0 / 创作核心工具由 tests/test_agent_tier_registry_alignment.py
#      棘轮式钉住：谁的档位变了，测试先红。
# ============================================================

# 注册表引导：与 main.py startup 的注册顺序一致（只调用既有注册函数，不复制注册逻辑）。
REGISTRATION_HOOKS: Tuple[Tuple[str, str], ...] = (
    ("app.core.agent_tool_registry", "initialize_v10_tools"),
    ("app.core.frontend_action_tools", "initialize_frontend_action_tools"),
    ("app.api.plugins", "register_plugin_agent_tools"),
    ("app.core.ask_user_tool", "register_ask_user_tool"),
    ("app.core.sub_agent", "initialize_subagent_tools"),
    ("app.core.todo_tools", "register_todo_tools"),
    ("app.core.schedule_tools", "register_schedule_tools"),
    ("app.core.creative_crud_tools", "initialize_creative_crud_tools"),
    ("app.services.swe_agent_engine", "initialize_swe_agent_tools"),
    ("app.services.ai_capability_tools", "initialize_ai_capability_tools"),
    ("app.core.episodic_memory", "initialize_episodic_memory_tools"),
    ("app.core.mcp_resources", "initialize_mcp_resources_tools"),
    ("app.core.mcp_tools", "initialize_mcp_tools"),
    ("app.core.browser_action_tools", "initialize_browser_action_tools"),
    ("app.core.research_tools", "initialize_research_tools"),
    ("app.core.host_control_tools", "initialize_host_control_tools"),
)

# main.py startup 里内联 register_tool、没有初始化函数可调的工具（name → permission_level）。
# 出处：main.py:2377 swarm.delegate / main.py:2451 market.check_compatibility /
#       main.py:2497 a2ui.emit（三处 permission_level 均为 READ）。
MAIN_INLINE_TOOLS: Dict[str, str] = {
    "swarm.delegate": "READ",
    "market.check_compatibility": "READ",
    "a2ui.emit": "READ",
}

# Agent-Reach 互联网能力：main.py:2320 逐条注册 REACH_TOOLS（定义可导入，名字/权限直接读）。
REACH_TOOL_SOURCE: Tuple[str, str] = ("app.services.agent_reach_bridge", "REACH_TOOLS")

# 判定「注册表已经像生产那样填满」的锚点工具：全在 → 不重复跑引导（避免每进程重复注册）。
_ANCHOR_TOOLS: Tuple[str, ...] = (
    "add_outline", "character.create", "plugin_list", "todo_write",
)

_BOOTSTRAP: Dict[str, object] = {"done": False, "failures": []}


class TierKeyConfigError(RuntimeError):
    """档位规则表引用了注册表里不存在的工具 → 配置错误（不降级、不静默）。"""


def _registered_tool_names() -> FrozenSet[str]:
    """当前注册表里的工具名；注册表模块尚未导入时返回空集（据此触发完整引导）。"""
    try:
        from app.core.agent_tool_registry import AgentToolRegistry

        return frozenset(AgentToolRegistry.get_tool_names())
    except Exception:
        return frozenset()


def _reach_tool_permissions() -> Dict[str, str]:
    """Agent-Reach 渠道的 name → permission_level；渠道缺席时返回空字典（可选能力）。"""
    module_name, attr = REACH_TOOL_SOURCE
    try:
        reach_module = importlib.import_module(module_name)
        return {
            str(tool_def.get("name")): str(tool_def.get("permission_level") or "READ").upper()
            for tool_def in getattr(reach_module, attr)
            if tool_def.get("name")
        }
    except Exception:
        return {}


def bootstrap_registry(force: bool = False) -> List[str]:
    """跑一遍 main.py startup 的注册函数（幂等）。返回失败项清单（正常为空）。

    只调既有注册函数：不复制注册逻辑、不改注册表模块；
    注册表已含全部锚点工具时直接跳过（生产进程 startup 已完成）。
    """
    if not force and _BOOTSTRAP["done"]:
        return list(_BOOTSTRAP["failures"])
    if not force and set(_ANCHOR_TOOLS) <= _registered_tool_names():
        _BOOTSTRAP["done"] = True
        return list(_BOOTSTRAP["failures"])
    failures: List[str] = []
    for module_name, func_name in REGISTRATION_HOOKS:
        try:
            module = importlib.import_module(module_name)
            getattr(module, func_name)()
        except Exception as exc:  # 环境缺依赖时记档，由影响清单打印
            failures.append("%s.%s → %s: %s" % (module_name, func_name, type(exc).__name__, exc))
    _BOOTSTRAP["done"] = True
    _BOOTSTRAP["failures"] = failures
    return list(failures)


_INDEX_CACHE: Dict[str, str] = {}


def registry_tool_index(force: bool = False) -> Dict[str, str]:
    """工具名 → permission_level（真实注册表 ∪ main.py 内联注册 ∪ Agent-Reach 渠道）。

    结果缓存；force=True 重读注册表（新增工具后用）。
    """
    if _INDEX_CACHE and not force:
        return dict(_INDEX_CACHE)
    bootstrap_registry(force=force)
    index: Dict[str, str] = {}
    try:
        from app.core.agent_tool_registry import AgentToolRegistry

        for meta in AgentToolRegistry.get_all_tools_metadata():
            name = meta.get("name")
            if name:
                index[str(name)] = str(meta.get("permission_level") or "READ").upper()
    except Exception as exc:
        raise TierKeyConfigError("读取 AgentToolRegistry 失败：%s: %s" % (type(exc).__name__, exc))
    for name, permission in _reach_tool_permissions().items():
        index.setdefault(name, permission)
    for name, permission in MAIN_INLINE_TOOLS.items():
        index.setdefault(name, permission)
    if not index:
        raise TierKeyConfigError(
            "注册表为空，无法生成三档 ceiling（引导失败项：%s）" % (_BOOTSTRAP["failures"] or "无")
        )
    _INDEX_CACHE.clear()
    _INDEX_CACHE.update(index)
    return dict(index)


# 「旧名 → 现名」别名映射。T-013e 逐个判明 74 个历史 ghost 键后结论：
#   · 53 个其实是真实注册工具（此前只跟 initialize_v10_tools 的 73 个工具比对，
#     creative_crud_tools / plugins / sub_agent / todo / episodic / mcp_resources /
#     browser / agent_reach 这批是 main.py 里另外注册的）→ 按注册表直接入档；
#   · 3 个是 main.py 内联注册（swarm.delegate / market.check_compatibility / a2ui.emit）
#     → 见 MAIN_INLINE_TOOLS；
#   · 10 个是已废工具（注册函数从未在 startup 调用：initialize_gepa_tools /
#     initialize_security_tools / initialize_token_budget_tools 全仓无调用点）→ 从 ceiling 删除：
#     gepa_start_trace、gepa_end_trace、gepa_suggest_skill、gepa_list_skills、
#     gepa_learning_stats、security_scan_command、security_scan_content、
#     security_check_path、token_budget_status、token_estimate；
#   · 0 个需要改名迁移 → 本映射表为空。机制保留：将来真有旧名要在别处继续生效时，
#     在这里写 old→current，ghost 测试会把别名当合法来源并打印映射。
LEGACY_TOOL_ALIASES: Dict[str, str] = {}


# ------------------------------------------------------------
# 业务规则表（唯一的「手写」部分：只写判断与理由，不写名字全集）
# ------------------------------------------------------------

# 仅 global 的工具：危险 / 系统级 / 有外部副作用。
# 一半是注册表权限已挡住的（DELETE / SYSTEM / WRITE 默认不进低档），这里**再显式列一遍**
# 做纵深防御：万一有人把某工具权限改成 READ，低档也不会突然拿到它。
SUBTIER_DENY_TOOLS: Dict[str, str] = {
    # ① 不可逆删除（T-350 已修注册表：两者由 READ 改成 DELETE）
    #    改等级之后它们本来就进不了低档（DELETE 默认只有 global），这里继续显式
    #    列一遍是纵深防御：万一注册表被改回 READ，低档也不会突然拿到删除能力。
    "delete_novel": "删除小说，不可逆",
    "cleanup_test_novels": "批量清理测试小说，不可逆",
    # ② 运行时资源控制：后台作业 / 工作流 / 学习管线
    #    T-013h 核查结论（先查后放）：这三个是「按名字执行另一个工具」的入口，执行目标是
    #    AgentToolRegistry.execute_tool（job_runtime.py:83 / workflow_runtime.py:96），
    #    该函数是裸分发，**不过 agent_runtime.authorize_tool**，唯一过滤是
    #    get_read_only_tool_names()（T-350 前含 delete_novel / cleanup_test_novels；
    #    两者已改 DELETE 退出该集合，现在含 mcp_call_tool / browser.interact / agent_spawn）。
    #    放进低档 = 子档可用 job_start(tool="delete_novel") 打穿 SUBTIER_DENY_TOOLS → 开后门。
    #    故全部保持仅 global，等 entry 侧补门禁后再单独评审（见 T-013h 报告）。
    "job_start": "启动后台作业（内部 execute_tool 不过门禁 → 可代执行被禁工具）",
    "job_run_queued": "执行排队作业（同上：内部 execute_tool 不过门禁）",
    "job_cancel": "中止后台作业（运维面；与 job_start 同一族，门禁补齐前不放）",
    "job_list": "后台作业台账（运维面）",
    "job_status": "后台作业状态（运维面）",
    "job_progress": "更新后台作业执行进度（运维面；与 job_status 同一族）",
    "job_retry": "重试/恢复后台作业（运维面；与 job_start 同一族）",
    "workflow_run": "执行线性工作流（内部 execute_tool 不过门禁 → 可代执行被禁工具）",
    "run_learn_pipeline": "触发学习管线长任务并落库",
    # ③ 外部 MCP：副作用在第三方，不可控
    "mcp_call_tool": "调用外部 MCP 工具，副作用在第三方",
    "mcp_refresh_tools": "刷新外部 MCP 工具清单（改写注册表）",
    "mcp_add_server": "挂载外部 MCP 服务",
    "mcp_deploy_custom_server": "部署自定义 MCP 服务（装代码）",
    "mcp_remove_server": "移除 MCP 服务",
    # ④ 子 Agent 派生**不再**在这里（T-013h 核查后提到共有面）：
    #    agent_spawn / agent_spawn_and_wait / agent_cancel / agent_pause_all /
    #    agent_resume_all 的工具集来自按类型白名单（调用方无法指定），派生不出任意工具，
    #    → 见 SHARED_CAPABILITY_TOOL_KEYS 的 ③ 组与理由。
    # ⑤ 前端 / 浏览器操控：**动作面**（会改界面状态或驱动外设）仍只给 global。
    #    只读面（browser 只读 4 + UI 导航/只读 3）已按用户口径提到共有面（T-013h），
    #    见 SHARED_CAPABILITY_TOOL_KEYS 的 ①② 组；这里剩的是真正会改东西的那几个。
    "execute_page_action": "执行页面动作（改用户界面状态）",
    "insert_text": "向前端输入框写文本（改用户界面状态）",
    "fill_form": "填表并提交（把数据真的提交出去）",
    "push_notification": "主动向用户弹通知（打扰性，非只读）",
    "query_frontend_registry": "查询前端组件注册表（自省）",
    "browser.interact": "在页面上点击/输入/按键（真实外设动作，可能触发提交）",
    "browser.act": "在页面上执行动作（interact 的同形入口，同样可能触发提交/下载）",
    "browser.assert": "对页面执行断言等待（驱动浏览器轮询，属动作面）",
    "browser.close_tab": "关闭浏览器标签页（破坏用户浏览器会话状态）",
    # ⑥ 伪只读：标 READ 但会写记忆库
    "episodic_record": "写入情景记忆（伪只读）",
    # ⑦ 系统 / 宿主级（权限已是 SYSTEM/WRITE，此处纵深防御）
    "terminal": "宿主机终端",
    "system_install": "安装系统级依赖/软件",
    "plugin_install": "安装插件（可执行代码）",
    "plugin_enable": "启用插件",
    "plugin_disable": "停用插件",
    "plugin_create": "创建插件脚手架",
    "plugin_uninstall": "卸载插件",
}

# ------------------------------------------------------------
# T-013h：共有面里「产品决定从 global-only 抬上来」的显式声明
# ------------------------------------------------------------
# 结构不变：**共有面成员仍由规则派生**（READ + 不在 SUBTIER_DENY_TOOLS + 不被域专属表划走
# → 两档共有）。本表只承担两件事，不手抄名字全集：
#   1. 显式记录「这些键不再 deny，两档共有」这条产品决定 + 每条的归属理由；
#   2. 由 _domain_rule_conflicts / _build_tier_tool_keys 双向校验，防止三种漂移：
#      · 表里有、派生结果里没有（留在 deny 或被域专属划走）→ TierKeyConfigError；
#      · 同时出现在 SUBTIER_DENY_TOOLS 或域专属表 → TierKeyConfigError（不许重复声明）；
#      · 不是 READ 权限 → TierKeyConfigError（写工具仍必须走 CREATIVE_WRITE_ALLOW /
#        INCUBATION_WRITE_ALLOW，别拿这张表当后门）。
# 用户口径（T-013h 定调，不可改）：浏览器**只读给两子档、动作类仅 global**；
# UI 驱动拆成「导航/只读给两子档、写界面仅 global」。
SHARED_CAPABILITY_TOOL_KEYS: Dict[str, str] = {
    # ① 浏览器只读 4 个（口径：只读共有 / 动作仅 global）
    "browser.open_url": "打开网址或关键词：只新增标签页定位目标，不改页面内容与用户数据",
    "browser.read_page": "提取渲染正文/标题/纲要：纯读，供考据与大纲参照",
    "browser.snapshot": "取可交互元素快照（eN 引用）：只读观察，不产生点击",
    "browser.list_tabs": "列标签页清单：只读会话内省",
    # ② UI 导航 / 只读 3 个（口径：导航只读共有 / 写界面仅 global）
    "navigate_to_page": "前端路由跳转：只换视图，不落库、不改数据",
    "open_chapter_in_editor": "打开章节编辑器并定位章节：只定位，不改正文",
    "read_page_state": "读前端运行态：自省用，不驱动 UI",
    "ui_plan_workflow": "可视化 AI 自动操作：声明动态跨页操作步骤与进度",
    "ui_inspect_page": "可视化 AI 自动操作：动态扫描当前页面可交互元素",
    "ui_click_element": "可视化 AI 自动操作：高亮目标并滑入虚拟光标点击元素",
    "ui_type_text": "可视化 AI 自动操作：高亮输入框并滑入虚拟光标填入内容",
    "ui_finish_workflow": "可视化 AI 自动操作：结束接管态并关闭覆盖层",
    # ③ 子 Agent 派生与生命周期 5 个
    #    T-013h 核查（先查后放）：派生不出任意工具 ——
    #      · 工具集来自 AGENT_TYPE_TOOLS 按类型白名单（sub_agent.py:92-126）去掉
    #        SUBAGENT_DISALLOWED_TOOLS（sub_agent.py:84-89）；
    #      · 调用方无法传 allowed_tools（agent_spawn / _and_wait 的 schema 只收
    #        agent_type/task/max_iterations/novel_id）；
    #      · 白名单本身全是读/分析类（hybrid_search / query_* / run_guards /
    #        collect_anomalies / brainstorm），terminal / delete_novel / plugin_* /
    #        mcp_call_tool 一个都进不去；
    #      · 白名单在 ctx.allowed_tools 上**硬过滤**（creative_agent_loop.py:891-900 +
    #        agent_runtime.py:608），不是在 prompt 里劝。
    #    → 属「派生并管理自己派出的 agent」，不构成越权面。
    #    遗留缺陷（另案，不在本任务可改边界内）：子 Agent 的 tier 未从父上下文继承 ——
    #    agent_spawn 构造的 parent_context 不含 "tier"（sub_agent.py:960）→ 落到
    #    sub_agent.py:241-247 的 tier_for_entry("sub_agent")，即 ENTRY_TIERS 里的 global。
    #    冒泡面被上面的类型白名单挡住，仍建议后续把父 tier 显式传下去。
    "agent_spawn": "派生自己的子 Agent：工具集按类型白名单，派生不出任意工具",
    "agent_spawn_and_wait": "派生并等待自己的子 Agent：同上，白名单受限",
    "agent_cancel": "中止自己派出的子 Agent：生命周期管理",
    "agent_pause_all": "全局暂停子 Agent（管理面，只挂起不执行任何工具）",
    "agent_resume_all": "全局恢复子 Agent（管理面，只是让挂起的实例继续跑）",
}

# 创作正常流程的写工具：WRITE 默认只有 global，这些例外必须进 creative（否则创作残废）。
CREATIVE_WRITE_ALLOW: Dict[str, str] = {
    "character.create": "创作核心：新建角色卡",
    "character.update": "创作核心：改角色卡",
    "update_character": "创作核心：更新角色信息（v10 现役名，本任务点名放开）",
    "outline.create": "创作核心：新建大纲",
    "outline.update": "创作核心：改大纲",
    "foreshadowing.create": "创作核心：埋设伏笔",
    "foreshadowing.update": "创作核心：改伏笔",
    "world_setting.create": "创作核心：新建世界观设定",
    "world_setting.update": "创作核心：改世界观设定",
    "timeline.create": "创作核心：新建时间线事件",
    "timeline.update": "创作核心：改时间线事件",
    "relationship.create": "创作核心：新建人物关系",
    "relationship.update": "创作核心：改人物关系",
    "meme.accept": "创作流程分支：采纳 AI 提议",
    "meme.dismiss": "创作流程分支：丢弃 AI 提议",
    "save_chapter_content": "创作核心：保存章节正文（v10 现役名，本任务点名放开）",
    "file_write": "成果物落盘（创作产物导出）",
    "strategy.set_goal": "创作流程：设定创作目标",
    "strategy.update_progress": "创作流程：更新创作进度",
    "skill.save": "创作知识沉淀：保存技能",
}

# 孵化域允许的写工具：只看「立项/前期策划真要落库的东西」。
# T-013f 按业务域重判：伏笔 / 时间线（foreshadowing.* / timeline.*）是**正文推进时**的动作，
# 已移出孵化（见 CREATIVE_ONLY_TOOL_KEYS），孵化期只做设定录入与技能沉淀。
INCUBATION_WRITE_ALLOW: Dict[str, str] = {
    "world_setting.create": "孵化域：录入世界观设定（立项期把设定落库）",
    "world_setting.update": "孵化域：修订世界观设定",
    "skill.save": "孵化域：方法论沉淀为技能",
}


# ------------------------------------------------------------
# T-013f：孵化域 / 创作域 —— 同级不同集（D-08 / D-09）
# ------------------------------------------------------------
# 问题：T-013e 把两档都做成「READ 全进 + 写工具白名单」，于是 incubation ⊊ creative
# （孵化 95 键 / 创作 108 键，孵化没有任何专属键）——「分域」退化成「同一档挂两个名字」，
# 用户在设置里没法表达「孵化助手别碰正文/守卫」。设计守卫（test_agent_policy_tier 的双向
# 差集断言 incubation-creative）因此变红，它红是对的。本节把两档按业务域拆开，
# 成员仍由注册表 + 规则派生，且只做单向收窄（不新增任何一档的能力）。
#
# 归属口径（只写判断，不写名字全集）：
#   a. 只读检索/查询（query_* / read_chapter_content / list_* / web_search /
#      hybrid_search / reach_* / mcp 读面 / episodic 读面 / skill 读面）→ 两档共有；
#   b. 写作/审读/守卫/章节/伏笔/因果/改写/进度 → 仅创作（正文生产链）；
#   c. 立项/阶段/来源分析/大纲生成/世界观与角色初稿/方法论/学习卡 → 仅孵化；
#   d. 危险类（删除 / 终端 / 插件安装 / 外部 MCP / workflow / job_*）→ SUBTIER_DENY_TOOLS，
#      两档都不进（域专属表不得与它重叠，_domain_rule_conflicts 会把冲突报成配置错误）；
#   e. 判不准 → 两档共有（宁可共有，也不要凭空发明归属）。
#
# 两条不变量（测试钉住）：两档都 ⊂ global；两档互不包含（双向差集都非空）。
# a/b 对同一把工具冲突时按「语义更具体的 b/c 优先」处理：例如
#   · add_outline 标 READ 却能写大纲 → 孵化生成大纲、创作修订大纲，落「共有」；
#   · run_guards / review_chapter / story.arc_check 标 READ 却是审读动作 → 仅创作；
#   · character.create/update 是角色卡落库（rule c 的「初稿生成」在孵化期由只读提案承担，
#     runtime gate 测试也钉住「孵化档拒 character.create」）→ 仅创作。
INCUBATION_ONLY_TOOL_KEYS: Dict[str, str] = {
    "get_incubation_progress": "立项阶段：孵化进度与设定完成度（含下一步建议），正文生产不用",
    "query_methodology": "方法论诊断台账（立场画像/认知轨迹/社会切片），前期分析产物",
    "query_learning_method_cards": "学习卡：技法+实操动作+检查提问，属孵化期方法论资产",
    "generate_trend_report": "来源分析：排行榜趋势穿透，供选题与定位，不是正文动作",
    "brainstorm": "写前认知推演（角色认知差/压力状态）：前期策划，不是正文生产",
    "narrative.yagni_check": "设定剪枝（YAGNI）：世界观立项期判断新设定是否冗余",
}

CREATIVE_ONLY_TOOL_KEYS: Dict[str, str] = {
    # ① 章节 / 守卫 / 审读 / 诊断（标 READ，但产出是「正文生产链的结论」）
    "review_chapter": "多Agent质控审读（避雷/逻辑/文风）：正文生产链",
    "run_guards": "ProseForge L1-L3 守卫质量核算：正文生产链的质量门",
    "story.arc_check": "跨章节弧线一致性检查（物理/情绪/道具/承诺/线索）：正文审读",
    "collect_anomalies": "诊断异常聚合（Story Health+伏笔+守卫）：正文审读面",
    "style.analyze": "文风特征分析（句长/对话占比/节奏）：正文审读",
    "style.suggest": "基于文风差异生成改进建议：正文改写面",
    # ② 改写 / 重构
    "revision.plan": "章节修订计划（分析原文+修改步骤）：改写链第一步",
    "narrative.refactor_plan": "剧情重构计划（影响范围+步骤）：改写链",
    "generate_refactor_plan": "剧情重构计划（另一注册名，同改写链）",
    "generate_chapter_draft_proposal": "章节修改草稿提案（PROPOSAL_ONLY）：正文生产",
    "evaluate_logic_debt": "创意修改的逻辑债务评估（因果断裂代价）：改写前校验",
    # ③ 章节正文 / 角色卡 / 伏笔 / 时序 / 关系 / 策略（写工具，白名单先已放行）
    "save_chapter_content": "章节正文落库：正文生产的核心写动作",
    "character.create": "角色卡新建：正文生产（孵化期的角色初稿只做只读提案）",
    "character.update": "角色卡维护：正文生产",
    "update_character": "角色信息维护（v10 现役名）：正文生产",
    "outline.create": "大纲条目落库：创作期修订大纲（孵化期用只读 add_outline 生成）",
    "outline.update": "大纲条目修订：创作期",
    "foreshadowing.create": "埋设伏笔：随章节推进的正文动作，不属立项",
    "foreshadowing.update": "伏笔回收/调整优先级：随正文推进",
    "timeline.create": "剧情时序事件落库：随正文推进",
    "timeline.update": "剧情时序事件修订：随正文推进",
    "relationship.create": "角色关系落库：角色卡维护",
    "relationship.update": "角色关系修订：角色卡维护",
    "meme.accept": "采纳热梗（写使用日志）：创作期取梗",
    "meme.dismiss": "丢弃热梗（写忽略原因）：创作期取梗",
    "strategy.set_goal": "设定创作目标（字数/完成日期/风格）：正文生产进度面",
    "strategy.update_progress": "更新创作进度：正文生产进度面",
    "file_write": "成果物落盘：正文产出导出",
}


def _registry_is_complete(index: Dict[str, str]) -> bool:
    """注册表是否已像生产 startup 那样填满（锚点工具全在，与 bootstrap_registry 同一判据）。"""
    return all(name in index for name in _ANCHOR_TOOLS)


def _assert_rule_sources_exist(
    index: Dict[str, str], rules: Dict[str, str], rule_name: str, strict: bool = True
) -> List[str]:
    """规则表只许引用注册表里真实存在的工具 —— 返回查不到的键（空 = 全部可解析）。

    两张口径，按规则的**安全语义**分（不是按表名随手分）：

      · strict=True（收紧 / 禁止类：SUBTIER_DENY_TOOLS、*_ONLY_TOOL_KEYS）：
        引用了不存在的工具 = 本该拦住的东西没拦住（工具改名后旧禁名失效），
        注册表完整时**必须**抛 TierKeyConfigError，不许静默。
      · strict=False（放开类：*_WRITE_ALLOW、SHARED_CAPABILITY_TOOL_KEYS）：
        引用了不存在的工具只是一个「死条目」—— 该工具根本不在注册表里，
        放也放不出越权；注册表完整时降级为 warning 并继续派生。
        实测事故（v1.0.62）：CREATIVE_WRITE_ALLOW 留了历史别名 skill_save
        （现役名只有 skill.save），一条死键让 GET /api/settings/agent-policy
        整页 500，「模型与设置」打不开 —— 放开类表不该有这种杀伤力。

    T-013g 容错：注册表**未完整引导**时（单测 stub、某注册模块缺依赖、startup 未跑完），
    两类都退化为 warning 并继续派生：建 ceiling 是门禁的前置依赖，抛出去会顺着
    agent_runtime.authorize_tool → 工具循环一路冒泡，把整条对话打挂。
    键源齐全性由 tests/test_agent_tier_registry_alignment.py 的覆盖率棘轮负责。
    """
    unknown = sorted(name for name in rules if name not in index)
    if not unknown:
        return unknown
    message = "%s 引用了注册表里不存在的工具：%s（注册表 %d 个工具）" % (
        rule_name, "、".join(unknown), len(index),
    )
    if strict and _registry_is_complete(index):
        raise TierKeyConfigError(message)
    logger.warning(
        "[AgentTier] %s；%s",
        message,
        "注册表未完整引导（缺锚点工具），本次跳过该校验，键源齐全性由 "
        "tests/test_agent_tier_registry_alignment.py 覆盖度棘轮负责"
        if strict
        else "放开类表中的死条目已忽略（该工具不存在，放不出越权）；"
        "请顺手从表里删掉，覆盖率棘轮会盯着",
    )
    return unknown


def _domain_rule_conflicts(index: Dict[str, str]) -> List[str]:
    """域专属表的一致性检查：重叠 / 与危险表冲突 / 写工具漏白名单，一律报配置错误。

    只判**注册表里真实存在**的键：缺席的键已由 _assert_rule_sources_exist 记账，
    否则「注册表没引导全」会被误报成「域专属表配置冲突」。
    """
    conflicts: List[str] = []
    both = sorted(set(INCUBATION_ONLY_TOOL_KEYS) & set(CREATIVE_ONLY_TOOL_KEYS))
    if both:
        conflicts.append("同时声明为「仅孵化」和「仅创作」：%s" % "、".join(both))
    denied = sorted(
        (set(INCUBATION_ONLY_TOOL_KEYS) | set(CREATIVE_ONLY_TOOL_KEYS)) & set(SUBTIER_DENY_TOOLS)
    )
    if denied:
        conflicts.append("域专属表与 SUBTIER_DENY_TOOLS 冲突（危险键必须两档都拒）：%s" % "、".join(denied))
    for name in INCUBATION_ONLY_TOOL_KEYS:
        if name in index and index[name] != "READ" and name not in INCUBATION_WRITE_ALLOW:
            conflicts.append("仅孵化写工具 %s 不在 INCUBATION_WRITE_ALLOW" % name)
    for name in CREATIVE_ONLY_TOOL_KEYS:
        if name in index and index[name] != "READ" and name not in CREATIVE_WRITE_ALLOW:
            conflicts.append("仅创作写工具 %s 不在 CREATIVE_WRITE_ALLOW" % name)
    # T-013h：共有面声明表的三条硬约束（宁可报配置错误，也不要「说共有实际仍被拒」）
    shared = set(SHARED_CAPABILITY_TOOL_KEYS)
    still_denied = sorted(shared & set(SUBTIER_DENY_TOOLS))
    if still_denied:
        conflicts.append(
            "SHARED_CAPABILITY_TOOL_KEYS 与 SUBTIER_DENY_TOOLS 重复声明（抬共有就要从 deny 删掉）：%s"
            % "、".join(still_denied)
        )
    still_domain = sorted(shared & (set(INCUBATION_ONLY_TOOL_KEYS) | set(CREATIVE_ONLY_TOOL_KEYS)))
    if still_domain:
        conflicts.append(
            "SHARED_CAPABILITY_TOOL_KEYS 与域专属表重复声明（共有 vs 仅一档）：%s" % "、".join(still_domain)
        )
    not_read = sorted(
        name for name in shared
        if name in index and index[name] != "READ"
        and name not in CREATIVE_WRITE_ALLOW and name not in INCUBATION_WRITE_ALLOW
    )
    if not_read:
        conflicts.append(
            "SHARED_CAPABILITY_TOOL_KEYS 里的非 READ 工具必须先过写工具白名单"
            "（CREATIVE_WRITE_ALLOW / INCUBATION_WRITE_ALLOW）：%s" % "、".join(not_read)
        )
    return conflicts


def resolve_ceiling_key(key: str) -> Optional[str]:
    """ceiling 键 → 它对应的真实注册工具名（直接命中 / 别名目标 / 内联注册）；查不到 = None。"""
    index = registry_tool_index()
    if key in index:
        return key
    target = LEGACY_TOOL_ALIASES.get(key)
    if target and target in index:
        return target
    return None


def _build_tier_tool_keys(force: bool = False) -> Dict[AgentTier, FrozenSet[str]]:
    """按注册表 + 规则生成三档工具键集。

    规则（与需求一一对应）：
      a. permission_level == READ 且不属任一域专属表 → 两档共有（两域都要检索）
      b. CREATIVE_ONLY_TOOL_KEYS → 仅创作；INCUBATION_ONLY_TOOL_KEYS → 仅孵化
         （域专属表对 READ / WRITE 同样生效：READ 从另一档摘掉，WRITE 落到该档）
      c. WRITE / SYSTEM / DELETE → 默认只有 global；写工具必须先进
         CREATIVE_WRITE_ALLOW / INCUBATION_WRITE_ALLOW 才能进低档
      d. 危险工具（含 main.py 内联的系统面）保持 global-only，域专属表不得覆盖
    """
    index = registry_tool_index(force=force)
    # 收紧 / 禁止类引用了不存在的工具 → 报错（本该拦住的能力可能漏了）。
    for rule_name in (
        "SUBTIER_DENY_TOOLS", "INCUBATION_ONLY_TOOL_KEYS", "CREATIVE_ONLY_TOOL_KEYS",
    ):
        _assert_rule_sources_exist(index, globals()[rule_name], rule_name)
    # 放开类引用了不存在的工具 → 只记警告（死条目，放不出越权；不因此打挂设置页/对话）。
    for rule_name in (
        "CREATIVE_WRITE_ALLOW", "INCUBATION_WRITE_ALLOW", "SHARED_CAPABILITY_TOOL_KEYS",
    ):
        _assert_rule_sources_exist(index, globals()[rule_name], rule_name, strict=False)
    conflicts = _domain_rule_conflicts(index)
    if conflicts:
        raise TierKeyConfigError("域专属表配置冲突：%s" % "；".join(conflicts))

    global_keys = set(index) | set(LEGACY_TOOL_ALIASES)
    incubation: set = set()
    creative: set = set()
    for name, permission in index.items():
        if name in SUBTIER_DENY_TOOLS:
            continue
        if permission == "READ":
            tiers = {AgentTier.INCUBATION, AgentTier.CREATIVE}
        elif permission == "WRITE":
            tiers = set()
            if name in CREATIVE_WRITE_ALLOW:
                tiers.add(AgentTier.CREATIVE)
            if name in INCUBATION_WRITE_ALLOW:
                tiers.add(AgentTier.INCUBATION)
        else:
            continue  # DELETE / SYSTEM / 任何未知等级 → 仅 global（不猜）
        if name in INCUBATION_ONLY_TOOL_KEYS:
            tiers = {AgentTier.INCUBATION}
        elif name in CREATIVE_ONLY_TOOL_KEYS:
            tiers = {AgentTier.CREATIVE}
        if AgentTier.INCUBATION in tiers:
            incubation.add(name)
        if AgentTier.CREATIVE in tiers:
            creative.add(name)
    # T-013h：共有面声明表必须真的兑现 —— 声明了共有却只落一档/一档都没落，
    # 说明有人把它又塞回 deny 或塞进域专属表（上面已报冲突），或者权限规则变了；
    # 一律抛配置错误，不要让「说共有、实际被拒」静默存在。
    #    只判注册表里**真实存在**的键：缺席键已由 _assert_rule_sources_exist 记账、
    #    由覆盖率棘轮兜底；否则「注册表没引导全」（单测 stub / 缺依赖模块）会被误判成
    #    「共有面没兑现」而抛配置错误，顺着 authorize_tool 把整条对话打挂（T-013g 同理）。
    not_shared = sorted(
        name for name in SHARED_CAPABILITY_TOOL_KEYS
        if name in index and not (name in incubation and name in creative)
    )
    if not_shared:
        raise TierKeyConfigError(
            "SHARED_CAPABILITY_TOOL_KEYS 声明为两档共有，但派生结果里没落到共有面：%s"
            % "、".join(not_shared)
        )
    return {
        AgentTier.GLOBAL: frozenset(global_keys),
        AgentTier.INCUBATION: frozenset(incubation),
        AgentTier.CREATIVE: frozenset(creative),
    }


_TIER_KEY_CACHE: Dict[AgentTier, FrozenSet[str]] = {}


def tool_keys_for(tier: AgentTier, force: bool = False) -> FrozenSet[str]:
    """一档的工具键集（首次访问时从注册表生成并缓存；force=True 重新生成）。"""
    if force or not _TIER_KEY_CACHE:
        if force:
            _TIER_KEY_CACHE.clear()
        _TIER_KEY_CACHE.update(_build_tier_tool_keys(force=force))
    return _TIER_KEY_CACHE[tier]


def _global_tool_keys() -> FrozenSet[str]:
    return tool_keys_for(AgentTier.GLOBAL)


def domain_tool_split() -> Dict[str, FrozenSet[str]]:
    """按业务域切三组：仅孵化 / 仅创作 / 两档共有（从两档 ceiling 派生，不另立清单）。

    同一份 ceiling 的三种视角，保证「设置页展示的差异」与「门禁实际判定」不出二源：
      incubation_only = incubation.tools - creative.tools
      creative_only   = creative.tools - incubation.tools
      shared          = incubation.tools & creative.tools
    """
    incubation = tool_keys_for(AgentTier.INCUBATION)
    creative = tool_keys_for(AgentTier.CREATIVE)
    return {
        "incubation_only": frozenset(incubation - creative),
        "creative_only": frozenset(creative - incubation),
        "shared": frozenset(incubation & creative),
    }


def _read_only_split() -> Tuple[FrozenSet[str], FrozenSet[str]]:
    """注册表 READ 工具的两种去向：两档共用的检索/知识键 vs 不进共用面的键。

    T-013f 起「共用面」才是只读检索键的本义：被 SUBTIER_DENY_TOOLS 挡掉的伪只读键，
    以及被域专属表划走的键（如 run_guards / review_chapter 归创作）都不算共用检索面。
    """
    index = registry_tool_index()
    domain_exclusive = set(INCUBATION_ONLY_TOOL_KEYS) | set(CREATIVE_ONLY_TOOL_KEYS)
    allowed = frozenset(
        name for name, permission in index.items()
        if permission == "READ"
        and name not in SUBTIER_DENY_TOOLS
        and name not in domain_exclusive
    )
    excluded = frozenset(
        name for name, permission in index.items()
        if permission == "READ" and name not in allowed
    )
    return allowed, excluded


def __getattr__(name: str):
    """惰性常量：名字保持向后兼容，值由注册表在首次访问时派生（不在 import 期碰业务模块）。"""
    if name == "GLOBAL_TOOL_KEYS":
        return tool_keys_for(AgentTier.GLOBAL)
    if name == "INCUBATION_TOOL_KEYS":
        return tool_keys_for(AgentTier.INCUBATION)
    if name == "CREATIVE_TOOL_KEYS":
        return tool_keys_for(AgentTier.CREATIVE)
    if name == "SHARED_TOOL_KEYS":
        return domain_tool_split()["shared"]
    if name == "READ_ONLY_RETRIEVAL_TOOL_KEYS":
        return _read_only_split()[0]
    if name == "READ_ONLY_RETRIEVAL_EXCLUDED":
        return _read_only_split()[1]
    raise AttributeError("module %r has no attribute %r" % (__name__, name))



GLOBAL_CAPABILITY_KEYS: FrozenSet[str] = frozenset(CAPABILITY_KEYS)
# 孵化 / 创作两档同级：capability 键（外设操控、浏览器驱动、拉起第三方软件）一律不放行
SUBTIER_CAPABILITY_KEYS: FrozenSet[str] = frozenset()


class TierCeiling:
    """一档的键上限：该档允许出现的能力键与工具键。"""

    __slots__ = ("tier", "capabilities", "tools")

    def __init__(self, tier: AgentTier, capabilities: FrozenSet[str], tools: FrozenSet[str]):
        self.tier = tier
        self.capabilities = capabilities
        self.tools = tools

    def allows(self, key: str, kind: KeyKind) -> bool:
        return key in (self.capabilities if kind is KeyKind.CAPABILITY else self.tools)

    def to_dict(self) -> Dict[str, List[str]]:
        return {
            "capabilities": sorted(self.capabilities),
            "tools": sorted(self.tools),
        }


_CEILINGS: Dict[AgentTier, TierCeiling] = {}


def ceiling_for(tier: AgentTier) -> TierCeiling:
    """tier → ceiling。层级关系不可配置：没有写入入口；工具键由注册表派生后缓存。"""
    if not _CEILINGS:
        for each in AgentTier:
            capabilities = (
                GLOBAL_CAPABILITY_KEYS if each is AgentTier.GLOBAL else SUBTIER_CAPABILITY_KEYS
            )
            _CEILINGS[each] = TierCeiling(each, capabilities, tool_keys_for(each))
    return _CEILINGS[tier]


def refresh_ceilings(force: bool = False) -> Dict[AgentTier, TierCeiling]:
    """重算三档 ceiling（注册表变了之后用；force=True 连注册表引导一起重跑）。"""
    _CEILINGS.clear()
    if force:
        _INDEX_CACHE.clear()
        _TIER_KEY_CACHE.clear()
    tool_keys_for(AgentTier.GLOBAL, force=force)
    for each in AgentTier:
        ceiling_for(each)
    return dict(_CEILINGS)


def higher_tier_granting(key: str, kind: KeyKind) -> Optional[AgentTier]:
    """返回授予该键的最高档；未知键返回 None。用于「属于哪个更高档」的解释。"""
    if ceiling_for(AgentTier.GLOBAL).allows(key, kind):
        return AgentTier.GLOBAL
    return None


def key_kind(key: str) -> Optional[KeyKind]:
    if key in CAPABILITY_KEYS:
        return KeyKind.CAPABILITY
    if key in _global_tool_keys():
        return KeyKind.TOOL
    return None


def is_key_allowed(tier: AgentTier, key: str) -> bool:
    kind = key_kind(key)
    if kind is None:
        return False
    return ceiling_for(tier).allows(key, kind)


def _denial_reason(tier: AgentTier, key: str, kind: KeyKind) -> Dict[str, str]:
    higher = higher_tier_granting(key, kind)
    label = TIER_LABELS[tier]
    if higher is None:
        return {
            "key": key,
            "kind": kind.value,
            "reason": "'%s' 不是已注册的能力/工具键（登记于 agent_tier.GLOBAL_TOOL_KEYS / CAPABILITY_KEYS）" % key,
            "granted_by": "",
        }
    return {
        "key": key,
        "kind": kind.value,
        "reason": "'%s' 属于%s（%s）档能力，%s 只能在本档上限内收窄，不能放开"
                  % (key, TIER_LABELS[higher], higher.value, label),
        "granted_by": higher.value,
    }


def validate_grants(
    tier: AgentTier,
    capabilities: Optional[Dict[str, object]] = None,
    tools: Optional[Iterable[str]] = None,
    allow_terminal: bool = False,
) -> List[Dict[str, str]]:
    """把一份策略请求折算成逐项超限清单（空列表 = 全部在上限内）。

    只校验「放开」方向（capabilities 值为真的键、白名单工具、allow_terminal），
    关闭动作永远合法 —— 收窄不受限。
    """
    ceiling = ceiling_for(tier)
    violations: List[Dict[str, str]] = []

    for key, value in (capabilities or {}).items():
        if not bool(value):
            continue
        if key not in CAPABILITY_KEYS:
            item = _denial_reason(tier, key, KeyKind.CAPABILITY)
            item["field"] = "capabilities"
            violations.append(item)
            continue
        if key not in ceiling.capabilities:
            item = _denial_reason(tier, key, KeyKind.CAPABILITY)
            item["field"] = "capabilities"
            violations.append(item)

    seen = set()
    for raw in (tools or []):
        key = str(raw)
        if key in seen:
            continue
        seen.add(key)
        if key not in _global_tool_keys():
            item = _denial_reason(tier, key, KeyKind.TOOL)
            item["field"] = "autonomous_whitelist"
            violations.append(item)
            continue
        if key not in ceiling.tools:
            item = _denial_reason(tier, key, KeyKind.TOOL)
            item["field"] = "autonomous_whitelist"
            violations.append(item)

    if allow_terminal and "terminal" not in ceiling.tools:
        item = _denial_reason(tier, "terminal", KeyKind.TOOL)
        item["field"] = "allow_terminal"
        violations.append(item)

    return violations


# ============================================================
# 风险分级（只用于把 ceiling 切成三档预设，不参与权限判定）
# ============================================================

# T-350 已把这两个在注册表里的等级从 READ 改成 DELETE（删档与语义一致）。
# 本表保留为纵深防御：注册表若将来又被改回 READ，风险分级仍按语义纠正为 DESTRUCTIVE，
# 不至于因为一行登记把删除类工具当只读（T-013e 同源校验的兜底）。
_READ_MISLABELED_DESTRUCTIVE: FrozenSet[str] = frozenset({
    "delete_novel", "cleanup_test_novels",
})

# 注册表权限 → 风险等级（不再手抄风险清单：改注册表权限即自动同步）
_PERMISSION_TO_RISK: Dict[str, KeyRisk] = {
    "READ": KeyRisk.READ,
    "WRITE": KeyRisk.WRITE,
    "DELETE": KeyRisk.DESTRUCTIVE,
    "SYSTEM": KeyRisk.SYSTEM,
}


def risk_of(key: str) -> KeyRisk:
    if key in CAPABILITY_KEYS:
        return KeyRisk.HIGH_PRIVILEGE
    if key in _READ_MISLABELED_DESTRUCTIVE:
        return KeyRisk.DESTRUCTIVE
    if key in SUBTIER_DENY_TOOLS:
        # 伪只读 / 外设面 / 运维面：语义上按系统级对待（不只读无风险）
        return KeyRisk.SYSTEM
    permission = registry_tool_index().get(key)
    return _PERMISSION_TO_RISK.get(str(permission or ""), KeyRisk.WRITE)


def presets_for(tier: AgentTier) -> Dict[str, Dict[str, object]]:
    """该档 ceiling 内的三档预设：保守（只读）/ 推荐（只读+普通写入）/ 宽松（本档全量）。"""
    ceiling = ceiling_for(tier)
    read_keys = sorted(k for k in ceiling.tools if risk_of(k) is KeyRisk.READ)
    safe_write_keys = sorted(
        k for k in ceiling.tools if risk_of(k) in (KeyRisk.READ, KeyRisk.WRITE)
    )
    return {
        "conservative": {"capabilities": [], "tools": read_keys},
        "recommended": {"capabilities": [], "tools": safe_write_keys},
        "loose": {
            "capabilities": sorted(ceiling.capabilities),
            "tools": sorted(ceiling.tools),
        },
    }


PRESET_LABELS: Dict[str, str] = {
    "conservative": "保守",
    "recommended": "推荐",
    "loose": "宽松",
}


def describe_tier(tier: AgentTier) -> Dict[str, object]:
    """档位元信息 + ceiling + 本档内被锁（显示但禁用）的键清单。"""
    ceiling = ceiling_for(tier)
    locked: List[Dict[str, str]] = []
    if tier is not AgentTier.GLOBAL:
        for key in CAPABILITY_KEYS:
            if key not in ceiling.capabilities:
                item = _denial_reason(tier, key, KeyKind.CAPABILITY)
                locked.append(item)
    return {
        "tier": tier.value,
        "label": TIER_LABELS[tier],
        "description": TIER_DESCRIPTIONS[tier],
        "ceiling": ceiling.to_dict(),
        "locked_capabilities": locked,
        "presets": presets_for(tier),
        "preset_labels": dict(PRESET_LABELS),
    }


# ============================================================
# 入口开关与入口 → 档位映射（T-013c）
# ------------------------------------------------------------
# 三档门禁（T-013b）已就位，但「水源」在调用方：只有入口在建立会话时显式声明
# tier，authorize_tool 才看得到档位。本段是唯一阀门：
#   tier_enforcement_enabled()  开关解析（纯函数，env 可注入 → 可单测）
#   ENTRY_TIERS                 入口名 → 档位（登记在案；未登记一律 global）
#   resolve_entry_tier(entry)   入口 → AgentTier
#   tier_for_entry(entry)       入口 → 传给 run_*_loop 的 tier 实参（开关关 → None）
# 开关默认 "0"（关闭）：一律 global，线上行为与三档分层前逐位一致。
# ============================================================

TIER_ENFORCEMENT_ENV = "AGENT_TIER_ENFORCEMENT"

_TRUTHY_ENV_VALUES: FrozenSet[str] = frozenset({"1", "true", "yes", "on"})


_DOTENV_CACHE: Optional[Dict[str, str]] = None


def _dotenv_lookup(key: str) -> Optional[str]:
    """从 backend/.env 读一个键（进程环境拿不到时的兜底）。

    只在本模块的开关解析里使用：本仓没有 load_dotenv，写进 .env 的变量不会进
    os.environ，若只读 os.environ 会让"写进 .env 的开关"静默失效。
    优先级始终是 os.environ > .env。解析失败只告警并返回 None。
    """
    global _DOTENV_CACHE
    if _DOTENV_CACHE is None:
        values: Dict[str, str] = {}
        try:
            from pathlib import Path

            path = Path(__file__).resolve().parents[2] / ".env"
            if path.is_file():
                for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    values[k.strip()] = v.strip().strip(chr(34)).strip(chr(39))
        except Exception as exc:  # noqa: BLE001 - 兜底读取不该影响门禁开关
            logger.warning("[AgentTier] 读取 .env 失败，按未设置处理: %s", exc)
        _DOTENV_CACHE = values
    return _DOTENV_CACHE.get(key)


def tier_enforcement_enabled(env: Optional[Dict[str, str]] = None) -> bool:
    """AGENT_TIER_ENFORCEMENT 开关解析（纯函数；env 参数仅为单测注入，缺省读进程环境）。

    默认关闭：未设置 / "0" / 空串 / 任何非真值 → False。
    关闭态 = 一律 global（与三档分层前逐位一致）；只有显式 "1"/true/yes/on 才生效。
    """
    source = os.environ if env is None else env
    raw = source.get(TIER_ENFORCEMENT_ENV)
    if raw is None and env is None:
        # 本仓没有 load_dotenv（backend/app 内零引用），pydantic 读 .env 并不会写进
        # os.environ —— 所以直接读 .env 兜底，否则写进 .env 的开关会静默失效。
        raw = _dotenv_lookup(TIER_ENFORCEMENT_ENV)
    return str(raw or "0").strip().lower() in _TRUTHY_ENV_VALUES


# T-013o：创作 AI 面板是否切到「服务端固定 creative 档」的新入口（默认 "0" = 走老路径）。
# 与 AGENT_TIER_ENFORCEMENT 正交：这个开关只决定前端调哪个入口，不参与档位判定本身。
CREATIVE_AI_TIER_ENTRY_ENV = "CREATIVE_AI_TIER_ENTRY"


def creative_ai_tier_entry_enabled(env: Optional[Dict[str, str]] = None) -> bool:
    """CREATIVE_AI_TIER_ENTRY 开关解析（纯函数；env 参数仅为单测注入）。

    默认关闭：未设置 / "0" / 空串 / 任何非真值 → False，前端仍走 /api/ai/chat/stream，
    行为与今天逐位一致；只有显式 "1"/true/yes/on 才切到 /api/agent/chat*（creative 档）。
    真值表与 .env 兜底和 tier_enforcement_enabled 完全一致，避免两个开关口径分叉。
    """
    source = os.environ if env is None else env
    raw = source.get(CREATIVE_AI_TIER_ENTRY_ENV)
    if raw is None and env is None:
        raw = _dotenv_lookup(CREATIVE_AI_TIER_ENTRY_ENV)
    return str(raw or "0").strip().lower() in _TRUTHY_ENV_VALUES


# 入口名 → 档位。**只登记已核实归属的入口**；未登记入口一律 global（不猜、不放宽）。
ENTRY_TIERS: Dict[str, AgentTier] = {
    # /api/ai/*：全局 AI 助手（对话 / 流式工具循环 / 抽卡对比上下文增强）
    "ai_chat": AgentTier.GLOBAL,
    "ai_chat_stream": AgentTier.GLOBAL,
    "ai_draw_card_compare": AgentTier.GLOBAL,
    # 孵化域：/api/incubate/assistant（今天只 call_llm + 单次 web_search，不走工具循环，
    # 此处为接线预留；一旦该入口改为工具循环，传入本键即得 incubation）
    "incubate_assistant": AgentTier.INCUBATION,
    # 创作域：creative_agent_loop 阻塞通道（/api/agent/run 等）
    "agent_run": AgentTier.CREATIVE,
    "agent_blocking_loop": AgentTier.CREATIVE,
    # 子 Agent：由父会话派生，父档位未接线前按 global
    "sub_agent": AgentTier.GLOBAL,
}


def resolve_entry_tier(entry: str) -> AgentTier:
    """入口名 → 档位。未登记入口一律 global（默认档即全量上限，不会误伤）。"""
    return ENTRY_TIERS.get(str(entry or "").strip(), AgentTier.GLOBAL)


def tier_for_entry(entry: str) -> Optional[str]:
    """入口 → 传给 run_assistant_tool_loop / CreativeAgentLoop.run 的 tier 实参。

    开关关闭 → None（= global，与今天逐位一致）；开关开启 → 该入口登记的档位字符串。
    只返回字符串，不做任何运行时门禁判断（门禁仍在 agent_runtime.authorize_tool）。
    """
    if not tier_enforcement_enabled():
        return None
    return resolve_entry_tier(entry).value

