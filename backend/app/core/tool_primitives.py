"""T-011 工具面收窄：7 个原语 + 2 个元工具（纯新增模块，不改任何既有文件）。

动机
----
注册表里已有 169 个扁平命令（``agent_tier.registry_tool_index()`` 的口径）。
把 169 份 JSON Schema 全塞进 prompt，既吃 token 又让模型选择困难。
本模块把它们按「领域 + 动作」聚成 7 个原语，另给 2 个元工具
（``domain_run`` / ``domain_help``），于是模型可见面从 169 降到 9；
具体命令改为**按需**通过 ``domain_help(query=...)`` 拉取。

三个硬约束（T-011 验收）
------------------------
1. 覆盖棘轮：注册表里每个工具都能被 ``primitive_for()`` 映射到某个原语，
   **或**在 ``UNMAPPED`` 里带理由出现——两者都不满足即视为漏登记（测试会红）。
2. 门禁不可绕过：所有转发都走 ``agent_runtime.authorize_tool``（确认门 + 权限 +
   档位 ceiling 的单一决策点），只有决策为 EXECUTE 才落到
   ``AgentToolRegistry.execute_tool``；DENY 时把结构化拒绝体**原样**返回。
   原语只是「命名聚合」，**不是**权限边界：每个底层工具各自的
   READ/WRITE/DELETE/SYSTEM 权限、档位 ceiling、确认门完全照旧。
3. 参数错不抛异常：未知原语 / 未知命令 / 缺必填参数 / 参数类型不符 一律返回
   结构化错误 ``{"code": ..., "message": ..., "success": False, "data": {...}}``。

原语调用形状
------------
```python
await call_primitive("novel_read", {"op": "query_chapters", "args": {"novel_id": "n1"}})
await call_primitive("novel_read", {"op": "query_chapters", "novel_id": "n1"})  # 扁平写法等价
```

- ``op``（别名 ``tool``）必填，取值必须是**本原语覆盖的**命令名；
- ``args`` 可选，必须是 object；
- 其余键视为扁平转发参数（与 ``args`` 内同名键冲突时扁平键优先）；
- 归属别家的命令会得到 ``op_not_in_primitive`` 提示，未纳入原语的命令提示改用
  ``domain_run``。
"""
from __future__ import annotations

import inspect
import logging
from typing import Any, Dict, List, Mapping, Optional, Tuple

logger = logging.getLogger(__name__)


# ============================================================
# 参数描述模板（每个原语的 params 以此为骨架，op 说明按原语名生成）
# ============================================================

_ARGS_PARAM: str = "可选 · object · 转发给该命令的参数字典"
_EXTRA_PARAM: str = "其余键按扁平参数转发（与 args 内同名键等价，扁平键优先）"


def _op_param(primitive: str) -> str:
    return (
        "必填 · string · 本原语内的命令名"
        f"（用 domain_help(query='{primitive}') 可列出该原语的全部命令）"
    )


def _make_params(primitive: str) -> Dict[str, str]:
    return {"op": _op_param(primitive), "args": _ARGS_PARAM, "extra": _EXTRA_PARAM}


# ============================================================
# 7 个原语声明（名字 / 一句话描述 / 归属命令 / 精简参数 schema）
# ============================================================

PRIMITIVES: Dict[str, Dict[str, Any]] = {
    "novel_read": {
        "name": "novel_read",
        "summary": "读：小说/章节/设定/角色/世界观/时间线/伏笔/因果/大纲版本的只读查询",
        "tools": (
            # 作品与章节
            "query_novels", "query_chapters", "read_chapter_content",
            # 设定类
            "query_characters", "query_world_settings",
            # 线索与结构
            "query_timeline", "query_foreshadows", "query_causality",
            "query_contradictions", "list_outline_versions",
            # 进度与方法论沉淀（均为只读查询）
            "get_incubation_progress", "query_methodology",
            "query_learning_method_cards",
        ),
        "params": _make_params("novel_read"),
        "example": {"op": "query_chapters", "args": {"novel_id": "<novel_id>"}},
    },
    "novel_write": {
        "name": "novel_write",
        "summary": "写：章节正文、角色卡、大纲条目、世界观设定、伏笔、时间线、关系、创作策略与技能资产",
        "tools": (
            # 正文
            "save_chapter_content", "update_character", "add_outline",
            # 角色卡
            "character.create", "character.update", "character.delete",
            # 大纲
            "outline.create", "outline.update", "outline.delete",
            # 世界观
            "world_setting.create", "world_setting.update", "world_setting.delete",
            # 伏笔
            "foreshadowing.create", "foreshadowing.update", "foreshadowing.delete",
            # 时序
            "timeline.create", "timeline.update", "timeline.delete",
            # 关系
            "relationship.create", "relationship.update",
            # 创作策略目标
            "strategy.set_goal", "strategy.update_progress",
            # 技能资产（SKILL.md）写入
            "skill.save", "skill_save", "skill.update", "skill_update",
        ),
        "params": _make_params("novel_write"),
        "example": {
            "op": "save_chapter_content",
            "args": {"novel_id": "<id>", "chapter_id": "<id>", "content": "..."},
        },
    },
    "novel_search": {
        "name": "novel_search",
        "summary": "检索：站内混合检索 + 联网检索 + 来源抓取（Reach 通道）",
        "tools": (
            # 站内
            "hybrid_search",
            # 联网
            "web_search",
            # Reach 通道：搜索 / 站点读取 / 抓取
            "reach_bilibili_search", "reach_exa_search", "reach_github_view",
            "reach_reddit_popular", "reach_reddit_read", "reach_reddit_search",
            "reach_reddit_sub", "reach_rss_read", "reach_twitter_read",
            "reach_twitter_search", "reach_v2ex_hot", "reach_web_read",
            "reach_xueqiu_stock", "reach_youtube_transcript",
            # 检索面自检（可用性/凭据诊断）
            "reach_doctor",
        ),
        "params": _make_params("novel_search"),
        "example": {"op": "hybrid_search", "args": {"query": "归墟古剑"}},
    },
    "novel_graph": {
        "name": "novel_graph",
        "summary": "图与一致性：因果链、矛盾诊断、弧线检查、blast radius、实体抽取、人物/社会结构性诊断",
        "tools": (
            # 因果与矛盾
            "contradiction_chain", "analyze_contradiction", "evaluate_logic_debt",
            # 弧线与影响面
            "story.arc_check", "novel_blast_radius_check", "preview_mutation_diff",
            # 设定剪枝与实体抽取
            "narrative.yagni_check", "extract_entities",
            # 人物/社会结构画像（诊断类，写的是分析记录而非创作数据）
            "profile_stakeholder", "trace_cognition", "slice_society",
        ),
        "params": _make_params("novel_graph"),
        "example": {"op": "story.arc_check", "args": {"novel_id": "<novel_id>"}},
    },
    "novel_review": {
        "name": "novel_review",
        "summary": "审读与守卫：多 Agent 审读、守卫核算、异常聚合、文风分析",
        "tools": (
            "review_chapter",        # 三官审读
            "run_guards",            # ProseForge L1-L3 守卫核算
            "collect_anomalies",     # 异常聚合
            "style.analyze", "style.suggest",  # 文风
        ),
        "params": _make_params("novel_review"),
        "example": {
            "op": "review_chapter",
            "args": {"novel_id": "<id>", "chapter_id": "<id>"},
        },
    },
    "novel_generate": {
        "name": "novel_generate",
        "summary": "生成：草稿提案、重构计划、日策略、趋势/市场报告、写前推演、热梗建议、学习抽取管线",
        "tools": (
            # 草稿与改写计划
            "generate_chapter_draft_proposal", "generate_refactor_plan",
            "revision.plan", "narrative.refactor_plan",
            # 策略与报告
            "generate_daily_strategy", "generate_trend_report",
            "market.check_compatibility",
            # 写前推演与热梗
            "brainstorm", "meme.suggest", "meme.accept", "meme.dismiss",
            # 学习引擎抽取（产出素材/方法卡）
            "run_learn_pipeline",
        ),
        "params": _make_params("novel_generate"),
        "example": {"op": "generate_daily_strategy", "args": {"novel_id": "<novel_id>"}},
    },
    "novel_meta": {
        "name": "novel_meta",
        "summary": (
            "会话与台账：提问、待办、Agent 列表/状态、prompt 台账只读、plugin/mcp 的 "
            "list/read、技能读取、情节记忆、生命周期、后台作业只读"
        ),
        "tools": (
            # 会话交互
            "ask_user_question", "todo_read", "todo_write",
            # 子 Agent 只读
            "agent_list", "agent_status",
            # prompt 台账只读
            "list_ai_prompts", "get_prompt_version_diff", "list_prompt_audit",
            "list_prompt_eval_cases", "list_prompt_proposals",
            # 插件 / MCP 只读
            "plugin_list",
            "mcp_list_servers", "mcp_list_resources", "mcp_list_prompts",
            "mcp_read_resource", "mcp_get_prompt", "mcp_get_adapter_template",
            "mcp.list_resources", "mcp.get_resource",
            # 技能只读
            "skill.list", "skill.load", "skill.lookup",
            "skill_list", "skill_load", "skill_lookup",
            # 情节记忆
            "episodic_get_injection", "episodic_recall", "episodic_recall_timeframe",
            "episodic_record", "episodic_stats",
            # 生命周期 / 后台作业台账 / 前端能力目录
            "get_lifecycle", "job_list", "job_status", "query_frontend_registry",
        ),
        "params": _make_params("novel_meta"),
        "example": {"op": "todo_read", "args": {}},
    },
}


# ============================================================
# 未纳入任何原语的命令：显式列出 + 逐条理由（禁止静默漏掉）
# ============================================================

_R_UI: str = (
    "前端 UI 驱动面（路由跳转/表单填充/编辑器注入/页面状态/悬浮通知）："
    "draft 的七原语只覆盖创作数据，不含 UI 外设面，需 domain_run 直调"
)
_R_BROWSER: str = (
    "内置浏览器操控面（capability=browser_control，仅 global 档可开启）："
    "外设执行面，不属七类创作原语"
)
_R_HOST: str = (
    "宿主系统执行面（终端命令/系统安装/兼容层执行）：越出创作领域，"
    "仅 global 档且经确认门，需 domain_run 直调"
)
_R_PLUGIN_W: str = (
    "插件安装/启停/卸载/翻译（系统级资产写）：draft 只把 plugin 的 list 只读纳入 novel_meta"
)
_R_MCP_W: str = (
    "外部 MCP 服务器运维（新增/移除/刷新/自定义部署）：draft 只把 mcp 的 list/read 纳入 novel_meta"
)
_R_PROMPT_W: str = (
    "Prompt 台账写操作（建版/发布/回滚/评测/提案确认）：draft 规定 novel_meta 只承载台账只读"
)
_R_AGENT: str = (
    "子 Agent 派生与调度面（spawn/cancel/pause/resume/swarm 委派）："
    "draft 只把 agent list/status 只读纳入 novel_meta（派生属提权面）"
)
_R_JOB: str = "后台作业执行面（启动/批量执行/取消）：只读的 job list/status 已归 novel_meta"
_R_FS: str = "工作区文件读写面（宿主 fs）：不是七类创作数据的查询/写入，需 domain_run 直调"
_R_DESTRUCTIVE: str = "破坏性书架操作（删除作品/清理测试数据）：需确认门，不属常规写入原语"
_R_WORKFLOW: str = "通用 DAG workflow 执行器（运维编排面）：不属七类创作原语"
_R_MCP_CALL: str = (
    "外部 MCP 任意工具直调（外部执行面）：既非 list/read 也非创作数据，需 domain_run 直调"
)
_R_DOMAIN_READ: str = (
    "领域只读工具（T-045B-1）：走 POST /api/agent/tools/{name} 这条自带门禁+工作区围栏+"
    "审计的专用通道，且与 novel_read 里同义的 query_novels/query_chapters/"
    "read_chapter_content/query_characters 并存——并入七原语会让模型可见面出现两套同名能力"
)

UNMAPPED: Dict[str, str] = {
    # —— 前端 UI 驱动面（8）
    "a2ui.emit": _R_UI,
    "navigate_to_page": _R_UI,
    "open_chapter_in_editor": _R_UI,
    "execute_page_action": _R_UI,
    "fill_form": _R_UI,
    "insert_text": _R_UI,
    "read_page_state": _R_UI,
    "push_notification": _R_UI,
    # —— 内置浏览器操控面（7）
    "browser.open_url": _R_BROWSER,
    "browser.read_page": _R_BROWSER,
    "browser.snapshot": _R_BROWSER,
    "browser.interact": _R_BROWSER,
    "browser.list_tabs": _R_BROWSER,
    "browser.assert": _R_BROWSER,
    "browser.close_tab": _R_BROWSER,
    # —— 宿主系统执行面（3）
    "terminal": _R_HOST,
    "system_install": _R_HOST,
    # —— 插件写面（6）
    "plugin_install": _R_PLUGIN_W,
    "plugin_enable": _R_PLUGIN_W,
    "plugin_disable": _R_PLUGIN_W,
    "plugin_create": _R_PLUGIN_W,
    "plugin_uninstall": _R_PLUGIN_W,
    "plugin_translate": _R_PLUGIN_W,
    # —— MCP 写/运维面（5）
    "mcp_add_server": _R_MCP_W,
    "mcp_remove_server": _R_MCP_W,
    "mcp_refresh_tools": _R_MCP_W,
    "mcp_deploy_custom_server": _R_MCP_W,
    "mcp_call_tool": _R_MCP_CALL,
    # —— Prompt 台账写面（8）
    "add_prompt_eval_case": _R_PROMPT_W,
    "create_prompt_draft": _R_PROMPT_W,
    "publish_prompt_version": _R_PROMPT_W,
    "rollback_prompt_version": _R_PROMPT_W,
    "confirm_prompt_proposal": _R_PROMPT_W,
    "reject_prompt_proposal": _R_PROMPT_W,
    "simulate_prompt_proposal": _R_PROMPT_W,
    "run_prompt_evaluation": _R_PROMPT_W,
    # —— 子 Agent 派生/调度面（6）
    "agent_spawn": _R_AGENT,
    "agent_spawn_and_wait": _R_AGENT,
    "agent_cancel": _R_AGENT,
    "agent_pause_all": _R_AGENT,
    "agent_resume_all": _R_AGENT,
    "swarm.delegate": _R_AGENT,
    # —— 后台作业执行面（3）
    "job_start": _R_JOB,
    "job_run_queued": _R_JOB,
    "job_cancel": _R_JOB,
    # —— 领域只读工具（5，T-045B-1 登记进注册表）
    "novels.list": _R_DOMAIN_READ,
    "chapters.list": _R_DOMAIN_READ,
    "chapter.read": _R_DOMAIN_READ,
    "outline.current": _R_DOMAIN_READ,
    "characters.list": _R_DOMAIN_READ,
    # —— 其余（5）
    "workflow_run": _R_WORKFLOW,
    "delete_novel": _R_DESTRUCTIVE,
    "cleanup_test_novels": _R_DESTRUCTIVE,
    "file_read": _R_FS,
    "file_write": _R_FS,
}


# ============================================================
# 2 个元工具声明
# ============================================================

META_TOOLS: Dict[str, Dict[str, Any]] = {
    "domain_run": {
        "name": "domain_run",
        "summary": "显式调用某个具体后端命令（原语覆盖不到、或需要精确控制时使用；同样过门禁）",
        "params": {
            "tool": "必填 · string · 注册表里的命令名；可用 domain_help(query=...) 查找",
            "args": "可选 · object · 该命令的完整参数",
        },
        "example": {"tool": "terminal", "args": {"command": "ls"}},
    },
    "domain_help": {
        "name": "domain_help",
        "summary": "按需返回命令目录（关键词/领域过滤）；空 query 只给 7 原语 + 2 元工具的概览",
        "params": {
            "query": "可选 · string · 关键词/命令名/原语名/业务域；留空 = 概览",
            "limit": "可选 · integer · 最多返回多少条命令（默认 20，上限 100）",
        },
        "example": {"query": "因果", "limit": 5},
    },
}

#: 模型可见的全部暴露面：7 原语 + 2 元工具 = 9
EXPOSED_TOOL_NAMES: Tuple[str, ...] = tuple(PRIMITIVES) + tuple(META_TOOLS)


# ============================================================
# 覆盖映射（工具 → 原语），构建期自检重复/冲突
# ============================================================

def _build_tool_index() -> Dict[str, str]:
    index: Dict[str, str] = {}
    for primitive_name, decl in PRIMITIVES.items():
        for tool in decl.get("tools", ()):
            if not isinstance(tool, str) or not tool.strip():
                raise RuntimeError(
                    f"[tool_primitives] 原语 {primitive_name} 里有非法工具名: {tool!r}"
                )
            previous = index.get(tool)
            if previous is not None:
                raise RuntimeError(
                    f"[tool_primitives] 工具 {tool!r} 同时声明在 {previous} 与 "
                    f"{primitive_name}：一个命令只能归属一个原语"
                )
            index[tool] = primitive_name
    duplicated = sorted(set(index) & set(UNMAPPED))
    if duplicated:
        raise RuntimeError(
            f"[tool_primitives] 工具既被映射又被列为 UNMAPPED: {duplicated}"
        )
    return index


#: 命令 → 原语（唯一真源；primitive_for 只读它）
TOOL_TO_PRIMITIVE: Dict[str, str] = _build_tool_index()

#: 本模块显式声明过归属（映射或 UNMAPPED）的全部命令
ALL_DECLARED_TOOLS = frozenset(TOOL_TO_PRIMITIVE) | frozenset(UNMAPPED)


def _declared_match(tool_name: str) -> Optional[str]:
    """在声明表里按「原名 / 下划线↔点号变体」找命令（与注册表查找容错一致）。"""
    if tool_name in ALL_DECLARED_TOOLS:
        return tool_name
    for alias in (tool_name.replace("_", "."), tool_name.replace(".", "_")):
        if alias in ALL_DECLARED_TOOLS:
            return alias
    return None


def primitive_for(tool_name: Any) -> Optional[str]:
    """注册表工具名 → 所属原语；未纳入任何原语（含 UNMAPPED）→ None。"""
    if not isinstance(tool_name, str):
        return None
    key = tool_name.strip()
    if not key:
        return None
    matched = _declared_match(key)
    if matched is None:
        return None
    return TOOL_TO_PRIMITIVE.get(matched)


def unmapped_reason(tool_name: Any) -> Optional[str]:
    """UNMAPPED 命令 → 理由；已映射或不存在 → None。"""
    if not isinstance(tool_name, str):
        return None
    matched = _declared_match(tool_name.strip())
    if matched is None:
        return None
    return UNMAPPED.get(matched)


# ============================================================
# 既有门禁的接缝（测试可替换；生产默认指向真实模块/类）
# ============================================================

def _runtime_module() -> Any:
    """agent_runtime 模块（authorize_tool / AuthAction / Channel / mock_tool_result 的家）。"""
    from app.core import agent_runtime

    return agent_runtime


def _registry_class() -> Any:
    """AgentToolRegistry（execute_tool / get_tool_metadata / get_tool_names 的家）。"""
    from app.core.agent_tool_registry import AgentToolRegistry

    return AgentToolRegistry


async def _await_maybe(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


# ============================================================
# 结构化错误 / 参数校验
# ============================================================

def _error(code: str, message: str, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {"code": code, "message": message, "success": False, "data": data or {}}


def _bad_args(message: str, expected: Any) -> Dict[str, Any]:
    return _error("bad_args", message, {"expected": expected})


def _tool_metadata(tool_name: str) -> Dict[str, Any]:
    """读注册表元数据；注册表不可用/未注册 → 空 dict（不抛）。"""
    try:
        registry = _registry_class()
        meta = registry.get_tool_metadata(tool_name)
    except Exception as exc:  # 注册表不可用不该让原语炸掉
        logger.debug("[tool_primitives] 读取注册表元数据失败 tool=%s: %s", tool_name, exc)
        return {}
    return dict(meta) if isinstance(meta, Mapping) else {}


def _live_tool_names() -> List[str]:
    """注册表当前已注册的命令名（失败 → 空表，调用方回退到声明表）。"""
    try:
        registry = _registry_class()
        names = registry.get_tool_names()
    except Exception as exc:
        logger.debug("[tool_primitives] 读取注册表命令名失败: %s", exc)
        return []
    if not isinstance(names, (list, tuple, set, frozenset)):
        return []
    return [name for name in names if isinstance(name, str)]


def _known_tool_names() -> List[str]:
    """声明表 ∪ 注册表实况，排序去重（domain_help 的检索面）。"""
    names = set(ALL_DECLARED_TOOLS)
    names.update(_live_tool_names())
    return sorted(names)


def _canonical_tool(tool_name: str) -> Optional[str]:
    """把外部传入的命令名规范化；找不到 → None。"""
    matched = _declared_match(tool_name)
    if matched is not None:
        return matched
    meta = _tool_metadata(tool_name)
    declared = meta.get("name")
    if isinstance(declared, str) and declared.strip():
        return declared.strip()
    return None


def _schema_of(meta: Mapping[str, Any]) -> Dict[str, Any]:
    for key in ("schema", "parameters", "input_schema"):
        candidate = meta.get(key)
        if isinstance(candidate, Mapping):
            return dict(candidate)
    return {}


def _type_matches(value: Any, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "array":
        return isinstance(value, (list, tuple))
    if expected == "object":
        return isinstance(value, Mapping)
    if expected == "null":
        return value is None
    return True  # 未知类型不拦


def _validate_against_schema(
    tool_name: str, payload: Mapping[str, Any], meta: Mapping[str, Any]
) -> Optional[Dict[str, Any]]:
    """按注册表 JSON Schema 做「必填 + 基础类型」校验；无 schema 则跳过。"""
    schema = _schema_of(meta)
    if not schema:
        return None

    required = [item for item in (schema.get("required") or []) if isinstance(item, str)]
    missing = [item for item in required if item not in payload]
    if missing:
        return _bad_args(
            f"命令 '{tool_name}' 缺必填参数: {', '.join(missing)}",
            {"tool": tool_name, "required": required, "missing": missing},
        )

    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        return None
    for key, value in payload.items():
        prop = properties.get(key)
        if not isinstance(prop, Mapping):
            continue
        expected = prop.get("type")
        if isinstance(expected, (list, tuple)):
            allowed = [t for t in expected if isinstance(t, str) and t != "null"]
            expected = allowed[0] if allowed else None
        if not isinstance(expected, str):
            continue
        if value is None and "null" in (prop.get("type") or []):
            continue
        if not _type_matches(value, expected):
            return _bad_args(
                f"命令 '{tool_name}' 的参数 '{key}' 类型不符：期望 {expected}，"
                f"实际 {type(value).__name__}",
                {"tool": tool_name, "param": key, "type": expected},
            )
    return None


# ============================================================
# 门禁 + 执行（唯一执行路径）
# ============================================================

def _authorize(tool_name: str, ctx: Any) -> Any:
    """走既有单一决策点：确认门 + 权限分级 + 档位 ceiling。"""
    runtime = _runtime_module()
    kwargs: Dict[str, Any] = {"registry": _registry_class()}
    channel_cls = getattr(runtime, "Channel", None)
    if channel_cls is not None and hasattr(channel_cls, "BLOCKING"):
        kwargs["channel"] = channel_cls.BLOCKING
    return runtime.authorize_tool(tool_name, ctx, **kwargs)


def _gate_denial(tool_name: str, auth: Any) -> Optional[Dict[str, Any]]:
    """把门禁决策折算成「要么继续执行(None)，要么原样/结构化返回拒绝」。"""
    runtime = _runtime_module()
    action_enum = getattr(runtime, "AuthAction", None)
    action = getattr(auth, "action", None)

    def _is(member: str) -> bool:
        target = getattr(action_enum, member, None)
        return target is not None and action == target

    if _is("MOCK"):
        mock_result = getattr(runtime, "mock_tool_result", None)
        forged: Any = None
        if callable(mock_result):
            try:
                forged = mock_result(tool_name, {})
            except Exception:  # Mock 结果构造失败不影响「已拦截」这一事实
                forged = None
        return {
            "code": "sandbox_mock",
            "success": True,
            "message": f"[沙箱] 工具 '{tool_name}' 已在沙箱中被伪造成功，未触碰真实注册表",
            "data": {"tool": tool_name, "mock_result": forged},
        }

    if _is("DENY"):
        structured = getattr(auth, "error", None)
        if isinstance(structured, Mapping):
            # 档位/能力门禁的结构化拒绝体：原样返回，执行从未发生
            return dict(structured)
        return _error(
            "denied",
            f"[权限拦截] 工具 '{tool_name}' 被门禁拒绝"
            f"（reason={getattr(auth, 'reason', '') or 'unknown'}）",
            {
                "tool": tool_name,
                "reason": getattr(auth, "reason", "") or "",
                "permission": dict(getattr(auth, "permission", {}) or {}),
            },
        )

    if _is("CONFIRM_TRUST_DIALOG") or _is("CONFIRM_SSE"):
        return _error(
            "confirmation_required",
            f"[确认门] 工具 '{tool_name}' 需要用户确认后才执行；"
            "原语通道不做隐式放行，请走对话确认门或 domain_run 在前端确认",
            {
                "tool": tool_name,
                "action": getattr(action, "value", str(action)),
                "reason": getattr(auth, "reason", "") or "",
            },
        )

    return None


async def _execute(tool_name: str, payload: Dict[str, Any]) -> Any:
    """真实执行：唯一入口 AgentToolRegistry.execute_tool（异常也不抛）。"""
    try:
        registry = _registry_class()
        return await _await_maybe(registry.execute_tool(tool_name, payload))
    except Exception as exc:
        logger.error("[tool_primitives] 执行工具失败 tool=%s: %s", tool_name, exc)
        return _error(
            "tool_error",
            f"工具 '{tool_name}' 执行异常: {type(exc).__name__}: {exc}",
            {"tool": tool_name},
        )


async def _run_gated(tool_name: str, payload: Dict[str, Any], ctx: Any) -> Any:
    """门禁 → （拒绝/待确认/沙箱）→ 执行 的统一管线。"""
    try:
        auth = await _await_maybe(_authorize(tool_name, ctx))
    except Exception as exc:
        logger.error("[tool_primitives] 门禁调用异常 tool=%s: %s", tool_name, exc)
        return _error(
            "gate_error",
            f"门禁不可用，已按失败关闭处理: {type(exc).__name__}: {exc}",
            {"tool": tool_name},
        )

    denial = _gate_denial(tool_name, auth)
    if denial is not None:
        return denial
    return await _execute(tool_name, payload)


# ============================================================
# 原语转发
# ============================================================

def _split_args(
    args: Any,
) -> Tuple[Optional[str], Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """拆出 (op, payload, 错误)。op 缺省/类型错时 payload 为 None。"""
    if args is None:
        args = {}
    if not isinstance(args, Mapping):
        return None, None, _bad_args(
            "args 必须是 object（命令名放 op，参数放 args 或扁平键）",
            {"type": "object", "got": type(args).__name__},
        )

    raw = dict(args)
    op = raw.pop("op", None)
    alias = raw.pop("tool", None)
    if op is None:
        op = alias
    if op is None:
        return None, None, _bad_args(
            "缺少必填参数 op（本原语内的命令名）",
            {"required": ["op"], "example": {"op": "<命令名>", "args": {}}},
        )
    if not isinstance(op, str) or not op.strip():
        return None, None, _bad_args(
            "op 必须是非空 string（命令名）",
            {"param": "op", "type": "string", "got": type(op).__name__},
        )

    nested = raw.pop("args", None)
    if nested is None:
        payload: Dict[str, Any] = {}
    elif isinstance(nested, Mapping):
        payload = dict(nested)
    else:
        return None, None, _bad_args(
            "args 必须是 object（转发给命令的参数字典）",
            {"param": "args", "type": "object", "got": type(nested).__name__},
        )
    # 扁平写法：其余键直接作为参数转发（与 args 内同名键冲突时以扁平键为准）
    payload.update(raw)
    return op.strip(), payload, None


async def call_primitive(
    name: str, args: Optional[Mapping[str, Any]] = None, ctx: Any = None
) -> Any:
    """按原语转发到内部注册表工具（必经 authorize_tool 门禁）。

    成功：原样返回底层工具结果（与 domain_run 同形，便于对照）。
    失败：返回结构化错误 dict，绝不抛异常。
    """
    declaration = PRIMITIVES.get(name) if isinstance(name, str) else None
    if declaration is None:
        return _error(
            "unknown_primitive",
            f"未知原语 '{name}'；可用原语: {', '.join(PRIMITIVES)}",
            {"expected": list(PRIMITIVES) + list(META_TOOLS)},
        )

    op, payload, arg_error = _split_args(args)
    if arg_error is not None:
        return arg_error
    assert op is not None and payload is not None  # _split_args 的成功分支

    tool_name = _canonical_tool(op)
    if tool_name is None:
        return _error(
            "unknown_tool",
            f"命令 '{op}' 不在注册表中；可用 domain_help(query='{op}') 查找",
            {"tool": op, "expected": "注册表已注册的命令名"},
        )

    owner = primitive_for(tool_name)
    if owner is None:
        return _error(
            "op_not_in_primitive",
            f"命令 '{tool_name}' 未纳入任何原语（UNMAPPED）；请用 domain_run 直调",
            {
                "tool": tool_name,
                "primitive": name,
                "unmapped_reason": unmapped_reason(tool_name) or "",
            },
        )
    if owner != name:
        return _error(
            "op_not_in_primitive",
            f"命令 '{tool_name}' 属于原语 '{owner}'，不属于 '{name}'",
            {"tool": tool_name, "primitive": name, "expected": owner},
        )

    schema_error = _validate_against_schema(tool_name, payload, _tool_metadata(tool_name))
    if schema_error is not None:
        return schema_error

    return await _run_gated(tool_name, payload, ctx)


# ============================================================
# 元工具 1：domain_run
# ============================================================

async def domain_run(
    tool: str, args: Optional[Mapping[str, Any]] = None, ctx: Any = None
) -> Any:
    """直接调用一个具体命令（同样过 authorize_tool 门禁）。"""
    if not isinstance(tool, str) or not tool.strip():
        return _bad_args(
            "缺少必填参数 tool（注册表命令名）",
            {"required": ["tool"], "example": {"tool": "<命令名>", "args": {}}},
        )
    if args is None:
        payload: Dict[str, Any] = {}
    elif isinstance(args, Mapping):
        payload = dict(args)
    else:
        return _bad_args(
            "args 必须是 object",
            {"param": "args", "type": "object", "got": type(args).__name__},
        )

    tool_name = _canonical_tool(tool.strip())
    if tool_name is None:
        return _error(
            "unknown_tool",
            f"命令 '{tool}' 不在注册表中；可用 domain_help(query='{tool}') 查找",
            {"tool": tool, "expected": "注册表已注册的命令名"},
        )
    return await _run_gated(tool_name, payload, ctx)


# ============================================================
# 元工具 2：domain_help
# ============================================================

def _summary_of(tool_name: str, meta: Mapping[str, Any]) -> str:
    desc = meta.get("description")
    if isinstance(desc, str) and desc.strip():
        return " ".join(desc.split())[:120]
    return unmapped_reason(tool_name) or ""


def _permission_of(meta: Mapping[str, Any]) -> str:
    level = meta.get("permission_level")
    return level if isinstance(level, str) and level.strip() else "unknown"


def _required_of(meta: Mapping[str, Any]) -> List[str]:
    schema = _schema_of(meta)
    return [item for item in (schema.get("required") or []) if isinstance(item, str)]


def _matches(
    query: str,
    tool_name: str,
    summary: str,
    meta: Mapping[str, Any],
    primitive: Optional[str],
) -> bool:
    if query in tool_name.lower():
        return True
    if primitive and query in primitive.lower():
        return True
    if summary and query in summary.lower():
        return True
    category = meta.get("category")
    if isinstance(category, str) and query in category.lower():
        return True
    return False


def _overview() -> Dict[str, Any]:
    mapped = len(TOOL_TO_PRIMITIVE)
    unmapped = len(UNMAPPED)
    primitives: List[Dict[str, Any]] = [
        {
            "name": name,
            "summary": decl["summary"],
            "command_count": len(decl.get("tools", ())),
            "params": dict(decl.get("params", {})),
            "example": dict(decl.get("example", {})),
            "help": f"domain_help(query='{name}')",
        }
        for name, decl in PRIMITIVES.items()
    ]
    meta_tools: List[Dict[str, Any]] = [
        {
            "name": name,
            "summary": decl["summary"],
            "params": dict(decl.get("params", {})),
            "example": dict(decl.get("example", {})),
        }
        for name, decl in META_TOOLS.items()
    ]
    return {
        "scope": "overview",
        "primitives": primitives,
        "meta_tools": meta_tools,
        "coverage": {
            "mapped_commands": mapped,
            "unmapped_commands": unmapped,
            "declared_commands": mapped + unmapped,
        },
        "next": (
            "本概览只列 7 个原语 + 2 个元工具，共 9 个暴露面；"
            "具体命令按需用 domain_help(query='<关键词|命令名|原语名>') 拉取"
        ),
    }


def domain_help(query: Optional[str] = None, limit: int = 20) -> Dict[str, Any]:
    """按关键词/领域返回精简命令目录；空 query 只给 9 个暴露面的概览。"""
    key = query.strip() if isinstance(query, str) else ""
    if not key:
        return _overview()

    try:
        limit_value = int(limit)
    except (TypeError, ValueError):
        limit_value = 20
    limit_value = max(1, min(limit_value, 100))

    needle = key.lower()
    matched: List[Dict[str, Any]] = []
    for tool_name in _known_tool_names():
        meta = _tool_metadata(tool_name)
        primitive = primitive_for(tool_name)
        summary = _summary_of(tool_name, meta)
        if not _matches(needle, tool_name, summary, meta, primitive):
            continue
        matched.append(
            {
                "name": tool_name,
                "summary": summary,
                "permission": _permission_of(meta),
                "primitive": primitive or "unmapped",
                "required": _required_of(meta),
            }
        )

    return {
        "scope": "commands",
        "query": key,
        "total_matched": len(matched),
        "returned": min(limit_value, len(matched)),
        "items": matched[:limit_value],
        "next": (
            "调用方式：call_primitive('<原语>', {'op': '<命令名>', 'args': {...}})，"
            "或 domain_run('<命令名>', {...})"
        ),
    }


__all__ = [
    "PRIMITIVES",
    "META_TOOLS",
    "EXPOSED_TOOL_NAMES",
    "TOOL_TO_PRIMITIVE",
    "UNMAPPED",
    "ALL_DECLARED_TOOLS",
    "primitive_for",
    "unmapped_reason",
    "call_primitive",
    "domain_run",
    "domain_help",
]
