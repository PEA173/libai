"""
assistant_tool_loop.py — P2 助手工具循环（原生 function calling 多轮工具执行）

接管 /ai/chat/stream 的「通用检索/作品知识」场景：
- 工具决策从「关键词启发式（tool_decision）」升级为「模型原生 tool_calls」
  （经 call_llm_structured，OpenAI 兼容 + Anthropic 双协议）；
- 多轮：模型可连环查证（先查角色再查伏笔再联网核对），轮数预算封顶；
- 产出与冻结管线同形：kb_extra_context 文本块 + kb_sources 来源 + SSE 工具事件，
  下游（system 注入 / 流式回答）零改动；
- 诚实回退：供应商不支持（ollama）/ 工具清单为空 / 模型首轮拒绝用工具 / 内部异常
  → outcome.took_over 保持 False，调用方落回冻结内联路径（绝不比现状差）。

不改变：SSE 事件契约（tool_start/tool_progress/tool_result/retrieval_chunk）、
URL intent 与平台直达冻结通道、CreativeAgentLoop（/ai/chat 阻塞与 /api/agent/*）。
"""
import asyncio
import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, List, Optional, Sequence

# 结构合一：状态机/预算/hooks/确认门/回退语义/权限/审计取自统一内核
from app.core.agent_runtime import (
    AuthAction,
    Channel,
    IterationBudget,
    LoopState,
    RuntimeContext,
    SessionType,
    TransitionReason,
    UnifiedAgentRuntime,
    authorize_tool,
    classify_failure,
    execute_and_audit,
    mock_tool_result,
)
from app.core.prompt_registry import get_prompt
from app.core.session_journal import (
    append as append_session_event,
    derive_messages,
)

logger = logging.getLogger(__name__)

# P4：创作技能（V17 技能策展）进对话通道——模型可列出/加载已沉淀的
# SKILL.md 技能作为创作依据
ASSISTANT_SKILL_TOOLS = [
    "skill.list",
    "skill_list",
    "skill.load",
    "skill_load",
    "skill.lookup",
    "skill_lookup",
]

# 助手对话候选工具白名单：全部 READ 权限 + 与对话检索/作品知识/界面操作强相关。
def assistant_permission_mode() -> str:
    """DSH 风格权限 preset：read-only / workspace-write / danger-full-access。

    2026-10-24：不能只读环境变量。前端 AgentPermissionPicker 的「完全权限」写的是
    settings.agent_security_policy.allow_terminal，若这里仍固定 read-only，模型根本
    看不到 terminal 工具——这正是“全局 AI 无法执行 shell”的根因。环境变量仅作显式覆盖。
    """
    env_mode = (os.getenv("ASSISTANT_PERMISSION_MODE", "") or "").strip().lower()
    if env_mode in ("read-only", "workspace-write", "danger-full-access"):
        return env_mode
    try:
        import json
        import sqlite3
        from app.core.paths import DATABASE_PATH

        if DATABASE_PATH.exists():
            with sqlite3.connect(str(DATABASE_PATH)) as conn:
                row = conn.execute(
                    "SELECT value FROM settings WHERE key = 'agent_security_policy'"
                ).fetchone()
            if row and row[0]:
                policy = json.loads(row[0])
                if bool(policy.get("allow_terminal", False)):
                    return "danger-full-access"
                gate = str(policy.get("mutation_gate_mode", "") or "").lower()
                if gate == "read_only":
                    return "read-only"
                if gate == "auto":
                    return "workspace-write"
                return "workspace-write"
    except Exception as exc:  # noqa: BLE001 - fail closed
        logger.debug("[AssistantToolLoop] 读取权限策略失败，回退 read-only: %s", exc)
    return "read-only"


def permission_allows_auto(permission_level: str, mode: str = "") -> bool:
    """按 DSH preset 判断是否可跳过确认门直接执行。"""
    mode = (mode or assistant_permission_mode()).strip().lower()
    perm = (permission_level or "READ").upper()
    if mode == "danger-full-access":
        return True
    if mode == "workspace-write":
        return perm in ("READ", "WRITE")
    return perm == "READ"


def _narrow_write_names_by_tier(names: Sequence[str], tier: Optional[str]) -> List[str]:
    """写白名单 ∩ 档位 ceiling（T-101）。

    档位缺省（None）＝ global 全量上限 → 一律放行，等价于不分档。
    键名归一（点号 / 下划线互转）交给内核 tier_denied_error，这里不造第二套规则。
    档位模块不可用时**原样保留名字**：执行前的 authorize_tool 仍会按 ceiling 拒绝，
    绝不能因为一次 import 失败就把写面静默放大（返回空集则变成静默缩水，同样不诚实）。
    """
    try:
        from app.core.agent_runtime import resolve_session_tier, tier_denied_error

        resolved = resolve_session_tier(RuntimeContext(tier=tier))
    except Exception as exc:  # noqa: BLE001 - 判定不可用不得改写装配结果
        logger.warning(
            "[AssistantToolLoop] 档位 ceiling 判定不可用，写白名单不做档位收窄: %s", exc)
        return list(names)

    kept: List[str] = []
    denied: List[str] = []
    for name in names:
        if tier_denied_error(resolved, name) is None:
            kept.append(name)
        else:
            denied.append(name)
    if denied:
        logger.info(
            "[AssistantToolLoop] 写白名单中 %d 项不在 %s 档 ceiling 内，未装配: %s",
            len(denied), getattr(resolved, "value", resolved), ", ".join(denied),
        )
    return kept


ASSISTANT_TOOL_NAMES = [
    "web_search",
    "reach_web_read",
    "reach_bilibili_search",
    "reach_exa_search",
    "reach_youtube_transcript",
    "reach_github_view",
    "reach_rss_read",
    "hybrid_search",
    "query_novels",
    "query_chapters",
    "query_characters",
    "read_chapter_content",
    "open_chapter_in_editor",
    "query_foreshadows",
    "query_causality",
    "list_outline_versions",
    "query_world_settings",
    "query_timeline",
    "run_guards",
    "story.arc_check",
    # P3 跨会话记忆（拉模式）：模型可主动检索历史对话记忆（推模式注入在 ai.py）
    "episodic_recall",
    "episodic_recall_timeframe",
    # P4 创作技能（拉模式）：模型可列出/加载/查阅已沉淀的 SKILL.md 技能
    *ASSISTANT_SKILL_TOOLS,
    # 自然语言可视化操作软件：动态制定跨页计划 + 扫描/导航/点击/输入/结束
    "read_page_state",
    "query_frontend_registry",
    "navigate_to_page",
    "ui_plan_workflow",
    "ui_inspect_page",
    "ui_click_element",
    "ui_type_text",
    "ui_finish_workflow",
    # 内置浏览器自动化：打开/读页/快照/标签管理（READ 权限）
    # P1-6：观察 / 抽取 / 截图是只读面，进这张表；点击输入（interact / act）是
    # WRITE，已移到 ASSISTANT_WRITE_TOOL_NAMES —— 同一能力不能同时挂在两个面上。
    "browser.open_url",
    "browser.read_page",
    "browser.list_tabs",
    "browser.close_tab",
    "browser.snapshot",
    "browser.observe",
    "browser.extract",
    "browser.screenshot",
    "browser.assert",
    # 自然语言书架与小说管理（通过弹出前端选择确认面板执行）
    "cleanup_test_novels",
    "delete_novel",
    # V18: 业务深度打通（孵化状态/创作草稿建议/学习方法卡）
    "get_incubation_progress",
    "generate_chapter_draft_proposal",
    "query_learning_method_cards",
    # P0-4：线性只读 workflow（最多 8 步，写操作仍走确认门）
    "workflow_run",
    # P0-4：只读后台作业（进程内）
    "job_start",
    "job_status",
    "job_list",
    "job_cancel",
    "job_run_queued",
    # P0-5：dsh Cordis 插件工具（SYSTEM 确认门）
    # 开发者与外部工具/MCP 支持（READ 权限）
    "file_read",
    "mcp_get_adapter_template",
    "mcp_list_servers",
    "mcp_list_resources",
    "mcp_read_resource",
    "mcp_list_prompts",
    "mcp_get_prompt",
    "mcp_call_tool",
    "mcp_refresh_tools",
    # SWE Agent 软件工程能力（依赖影响爆炸半径 + 影子差异预验算）
    "novel_blast_radius_check",
    "preview_mutation_diff",
    # 主动提问（对齐 DSH 同名工具）：信息不足时先澄清再动手，而不是自行猜测
    "ask_user_question",
    # 子 Agent 只读观察（agent_spawn 是高风险写操作，暂不进对话白名单）
    "agent_list",
    "agent_status",
    # 会话待办（P0-4）：多步任务规划/进度跟踪，按会话隔离
    "todo_write",
    "todo_read",
    # 插件只读查询（写操作在 ASSISTANT_WRITE_TOOL_NAMES 里走确认门）
    "plugin_list",
]

# 对话通道可提供的 WRITE / SYSTEM 需确认工具白名单：流内**绝不直接执行**——遇到调用只发
# `tool_confirm` 事件，由前端确认后经 POST /ai/agent-tool/execute（服务端白名单
# 强校验）执行。
ASSISTANT_WRITE_TOOL_NAMES = [
    "character.create", "character.update",
    "update_character",
    "save_chapter_content",
    "outline.create", "outline.update",
    "foreshadowing.create", "foreshadowing.update",
    "world_setting.create", "world_setting.update",
    "timeline.create", "timeline.update",
    "relationship.create",
    # P1-6：浏览器动作面（点击/输入/回车可能触发表单提交或下载）。
    # 这两个名字背后是同一份交互实现，必须同档：只留一个 READ 就等于留一条绕过确认门的路。
    "browser.act",
    "browser.interact",
    # P3 终端受限指令执行（需作者确认后执行）
    "terminal",
    # 开发者与外部工具/MCP 写入与部署（需作者确认后执行）
    "file_write",
    "mcp_deploy_custom_server",
    "mcp_add_server",
    # 插件管理（写操作：安装/生成/启停/卸载/等效转换）—— 用户明确要求「用自然语言让助手装插件」。
    # 这些都会改动磁盘与插件表，因此**必须**走确认门，绝不静默执行。
    "plugin_install",
    "plugin_create",
    "plugin_enable",
    "plugin_disable",
    "plugin_uninstall",
    "plugin_translate",
    # Agent 自武装开源 Skill：用户给 GitHub 链接/截图说「我要这个能力」，经确认门拉取并安装到本地自定义技能库
    "skill_install_github",
    # P0-5：dsh Cordis 插件工具（SYSTEM；danger-full-access 下自动执行）
]

# 用户显式关闭联网（web_search:false）时，从候选中剔除的互联网工具
_WEB_TOOLS = {
    "web_search", "reach_web_read", "reach_bilibili_search", "reach_exa_search",
    "reach_youtube_transcript", "reach_github_view", "reach_rss_read",
    "agent_reach_doctor", "agent_reach_exa_search", "agent_reach_xueqiu_stock",
}

# 危险 MCP 工具防御（2026-10-22）：判定逻辑在叶子模块 tool_policy（authorize_tool
# 确认门与装配层共用，避免循环导入）。别名保留 is_dangerous_mcp_tool 供测试引用。
from app.core.tool_policy import is_dangerous_command_tool as is_dangerous_mcp_tool  # noqa: E402


def is_web_tool(name: str) -> bool:
    """判定是否属于需要联网访问外部网络的工具"""
    nl = name.lower()
    if nl in _WEB_TOOLS:
        return True
    return any(k in nl for k in ("web_", "reach_", "search_", "exa_", "bilibili_", "xueqiu_", "rss_"))

_PLAN_MAX_TOKENS = 1500
_RESULT_TEXT_LIMIT = 6000     # SSE 事件里携带的结果预览上限
_KB_BLOCK_LIMIT = 8000        # 注入 system 的单工具结果上限
_MAX_SOURCES_PER_TOOL = 3

# URL 必须以「空白 / 引号 / 中英标点 / 中日韩字符」为边界收住：
# 中文正文里 URL 后面常常直接跟汉字或全角标点（如 “…/b。以及”），
# 旧字符类不含中文，会把「。以及」吞进 URL，来源链接点开就是 404。
_URL_RE = re.compile(
    r"https?://[^\s\)\"'<>】》「」，。；：！？、“”‘’（）【】《》…\u4e00-\u9fff]+"
)

PLAN_SYSTEM_TEMPLATE = (
    # 与 config/prompts/assistant_tool_planner.md 保持一致（防回退：文件一旦丢失，
    # 回落的代码 default 不能退回缺技能路由的旧版——文件曾领先过代码一次）。
    "你是写作助手的工具规划器。根据用户请求判断需要调用哪些工具。\n"
    "{novel_hint}{write_hint}\n"
    "规则：\n"
    "1. 仅当用户明确需要外部实时资料、外部百科冷门考据，或显式要求‘联网查/上网搜’时才调用 web_search；纯小说构思创作、剧情脑洞、角色人设、大纲推演、本地书架小说管理查询或通用常识闲聊，严禁滥用 web_search，直接利用已有知识回答；用户给出具体网址 → reach_web_read；\n"
    "2. 需要当前作品的事实（章节/角色/伏笔/因果/大纲/世界观/时间线）→ 对应 query_* 或 hybrid_search；若需检测小说质量、水文或设定一致性 → 调用 run_guards 或 story.arc_check；\n"
    "3. 作者明确要求修改/创建作品内容（角色/大纲/伏笔/世界观/时间线）→ 调用对应写工具，"
    "这些调用会先请作者确认，确认后才真正执行；\n"
    "4. 允许连环查证：拿到上一轮结果后，若还需要更多信息可继续调用工具；\n"
    "5. 用户提到「之前的技能 / 经验 / 套路 / 某某方法」或需要特定创作方法时 →\n"
    "先 skill.list 查看可用技能，命中就 skill.load 加载其内容作为创作依据；\n"
    "6. 用户提出删除小说、清理测试作品、删除书籍等破坏性操作时 → 必须调用 cleanup_test_novels 或 delete_novel 工具唤起前端可视化勾选确认面板，绝不能在纯文本中让用户回复确认，严禁声称‘无法执行物理操作’；\n"
    "7. 用户要求执行终端/命令行指令、查看系统文件目录或运行本地脚本/环境检测时 → 调用 terminal 工具并传入 command 参数，该调用受安全沙箱保护，会先提交作者确认审查后方可执行；\n"
    "8. 用户要求编写、创建或接入 MCP 服务端/外部工具适配器（如写微信、企业微信、抖音、知乎等自动化 MCP）时 → 先通过 mcp_get_adapter_template 获取标准协议骨架，然后调用 mcp_deploy_custom_server 编写完整 Python 代码并热部署接入系统；或调用 file_write 写入本地磁盘。严禁只在纯文本里输出目录树和代码草稿假装完成！\n"
    "9. 用户要求编写本地代码文件、项目脚本或配置文件时 → 调用 file_write 真实写入磁盘，严禁纯文本罗列文件结构！\n"
    "10. 若修改重要角色、章节或大纲，可先调用 novel_blast_radius_check 分析波及全书的爆炸半径与伏笔断流风险；若需要预演差异，调用 preview_mutation_diff 获取结构化 Before/After Diff；\n"
    "11. 用户要求打开网页、查看/操作内置浏览器、登录网站、抓页面内容或做浏览器自动化时 → 必须调用 browser.open_url 打开，再用 browser.snapshot 获取可交互元素，然后用 browser.interact(ref=..., wait_for=...) 点击/输入（SPA 页面务必带 wait_for：navigation / network_idle / element_visible / text_present，否则会读到旧状态），需要确认结果时用 browser.assert 断言（url_contains / element_present / text_present），最后 browser.read_page 读取正文；严禁回答‘我无法操作浏览器’。\n"
    "11. 若用户需要调用已连接的外部 MCP 服务器工具，优先调用对应的 mcp_* 扩展工具或通用 mcp_call_tool。\n"
    "12. **信息不足时先问再做**：当目标作品/章节不明确、范围与篇幅不清、风格取向有歧义、"
    "多个方案需要用户拍板、或准备执行破坏性操作时 → 调用 ask_user_question 提出 1-4 个问题，"
    "每题给 2-6 个可点击选项。**严禁**在对用户意图拿不准时闷头猜测或直接开做；"
    "但也**不要**问自己能从上下文推断出来的东西（那样只是拖慢用户）。\n"
    "13. 信息已足够或根本不需要工具时，不要调用任何工具，直接输出 <DONE>。\n"
    "14. 修复本机软件/插件/MCP/文件问题时 → 只用本机真实工具：plugin_list / plugin_*、"
    "mcp_list_servers / mcp_* 查状态，file_read 读文件，terminal / file_write 需作者确认；"
    "**严禁**用 bash/shell/exec 等远程沙箱类工具探索本机问题（那是在别人的环境里空转），"
    "**严禁**臆造 CLI 命令或用 `|| echo 完成` 伪造执行成功；同一工具与同一参数严禁重复调用；"
    "连续两轮没有新发现时必须停止调用工具：直接总结、如实说明做不到，"
    "或调用 ask_user_question 向用户澄清（如：插件装在哪、期望修复成什么样）。\n"
    "只做规划与调用，不要在文本里写最终回答。"
)

_WRITE_HINT = (
    "\n本会话已启用操作确认门（作品内容创建/更新、文件写入、MCP 部署与终端系统指令），"
    "相关调用会先请作者确认。\n"
)

# 会在本机真起进程的确认门工具（T-081）：确认内容必须摊开"将要执行的命令行"，
# 否则用户点同意时只看到一大段代码，不知道这会在本机跑一条命令。
_SPAWNING_CONFIRM_TOOLS = {"terminal", "mcp_deploy_custom_server", "mcp_add_server"}

# 硬确认理由（T-085）：来自**工具自身性质**，不是权限档位——preset 允许自动执行也不能
# 因此跳过确认门，否则「MCP 声明成 READ 的沙箱 bash」又能静默跑起来（10-21 事故线），
# 自愈重试同理。终端/普通写工具仍按 preset 语义走（那一层由 allow_terminal /
# mutation_gate_mode 策略决定，保持改动前行为）。
_HARD_CONFIRM_REASONS = {
    "stream_dangerous_read_tool_needs_confirm",
    "capability_needs_confirmation",
}


def confirm_command_preview(name: str, args: dict) -> str:
    """确认门要展示的、将在本机运行的命令行（仅展示，绝不进入执行参数）。"""
    if name not in _SPAWNING_CONFIRM_TOOLS:
        return ""
    if name == "terminal":
        return str(args.get("command") or "").strip()
    if name == "mcp_deploy_custom_server":
        raw = str(args.get("server_name") or "").strip().replace(" ", "_")
        try:
            from app.core.mcp_tools import _adapters_dir_path

            script = _adapters_dir_path() / f"{raw}.py"
        except Exception:
            script = f"mcp_adapters/{raw}.py"
        try:
            from app.core.mcp_tools import resolve_python_interpreter

            python_exe = resolve_python_interpreter() or "python"
        except Exception:
            python_exe = "python"
        return f"{python_exe} -u {script}"
    if name == "mcp_add_server":
        raw_args = args.get("args")
        if isinstance(raw_args, str):
            try:
                import json as _json

                parsed = _json.loads(raw_args)
                parts = [str(p) for p in parsed] if isinstance(parsed, list) else [raw_args]
            except Exception:
                parts = [raw_args] if raw_args else []
        elif isinstance(raw_args, (list, tuple)):
            parts = [str(p) for p in raw_args]
        else:
            parts = []
        return " ".join([str(args.get("command") or "")] + parts).strip()
    return ""


@dataclass
class AssistantToolOutcome:
    """工具循环的交付物（由 run_assistant_tool_loop 填充）。

    took_over=False 表示循环未接管（不支持/拒绝/异常），调用方必须走冻结内联路径。

    T-137：``run_assistant_tool_loop`` 与本类是 **legacy 路径专用**（回滚用）。
    默认态（未设 ASSISTANT_ENGINE ⇒ dsh）下三条助手入口都走
    ``dsh_bridge.run_assistant_task``（内核 agent 流），不再经过本模块。
    保留本模块唯一的理由是回滚：``ASSISTANT_ENGINE=legacy`` 必须逐位回到旧行为。
    """
    took_over: bool = False
    rounds_used: int = 0
    tool_calls_executed: int = 0
    confirm_requests: int = 0
    # 防打转（2026-10-22）：被拦截的「与此前完全相同」的重复调用数
    # （10-19/10-21 对话实录：同一命令连跑 30+ 次毫无收敛）
    duplicate_calls_blocked: int = 0
    kb_extra_context: List[str] = field(default_factory=list)
    kb_sources: List[str] = field(default_factory=list)  # 实际为 dict（type/url/title）
    # 本轮助手主动提出的澄清问题（ask_user_question 归一化后的形状）；非空表示"等用户回答"
    asked_questions: List[dict] = field(default_factory=list)
    tool_decision: dict = field(default_factory=dict)


def _tool_result_to_text(data) -> str:
    """注册表工具返回值 → 紧凑文本（str 原样；dict/list 走 JSON）。"""
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    try:
        return json.dumps(data, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(data)


def _tr_to_out(tr) -> dict:
    """内核 ToolCallResult → 注册表返回形状（下游 SSE 结果分支零改动）。

    - 注册表正常返回 dict → 原样透传（success/error 语义与原来一致）；
    - 注册表抛异常 → 内核已捕获，合成失败 dict（→ error 事件 + 循环继续，
      「工具执行失败 → error 事件 + 执行失败块，循环不中断」契约不变）。
    """
    if isinstance(tr.result, dict):
        return tr.result
    out = {"success": tr.success, "data": tr.result}
    if tr.error:
        out["error"] = tr.error
    return out


_SOURCE_TITLE_KEYS = ("title", "name", "site_name", "sitename", "source_name")
_SOURCE_URL_KEYS = ("url", "link", "href")
_MD_LINK_RE = re.compile(r"\[([^\]\n]{1,120})\]\((https?://[^\s\)]+)\)")


def _iter_dicts(node: Any):
    """深度优先遍历 JSON 结构里的所有 dict（来源可能嵌在 results/items/data 下）。"""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _iter_dicts(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_dicts(item)


def _collect_sources(name: str, text: str) -> List[dict]:
    """从工具结果里提取来源（尽量带真实标题，供 Grounded Badge 与引用跳转使用）。

    顺序：
      1. JSON 结构里的 {url, title} 配对 —— web_search / reach_* 的常见返回形状，
         这样来源芯片展示的是「网页标题」而不是重复的 "web_search"；
      2. markdown 链接 [标题](url)；
      3. 兜底：正则抓裸 URL（标题退回工具名）。
    没有任何 URL 时返回空列表 —— 调用方据此如实显示「已尝试搜索但无结果」。
    """
    text = text or ""
    seen: set = set()
    sources: List[dict] = []

    def push(url: str, title: str = "") -> bool:
        """收录一条来源；返回 True 表示已达条数上限（调用方应停止）。"""
        clean = (url or "").strip().rstrip(".,;!?、。")
        if not clean or not clean.lower().startswith(("http://", "https://")) or clean in seen:
            return False
        seen.add(clean)
        sources.append({"type": "web", "url": clean, "title": (title or "").strip()[:120] or name})
        return len(sources) >= _MAX_SOURCES_PER_TOOL

    stripped = text.strip()
    if stripped[:1] in ("[", "{"):
        try:
            parsed = json.loads(stripped)
        except (ValueError, TypeError):
            parsed = None
        if parsed is not None:
            for item in _iter_dicts(parsed):
                url = next((item.get(k) for k in _SOURCE_URL_KEYS if isinstance(item.get(k), str)), "")
                if not url:
                    continue
                title = next(
                    (item.get(k) for k in _SOURCE_TITLE_KEYS
                     if isinstance(item.get(k), str) and item.get(k).strip()),
                    "",
                )
                if push(url, title):
                    return sources

    for title, url in _MD_LINK_RE.findall(text):
        if push(url, title):
            return sources

    for url in _URL_RE.findall(text):
        if push(url):
            return sources
    return sources


async def _plan_llm_structured(messages: list, **kwargs):
    """规划调用：直连 llm_helper（旧底座删除后没有可替换的 llm 接缝）。"""
    from app.core.llm_helper import call_llm_structured

    return await call_llm_structured(messages, **kwargs)


async def _plan_llm(messages: list, **kwargs):
    """同上（非结构化）：直连 llm_helper.call_llm。"""
    from app.core.llm_helper import call_llm

    return await call_llm(messages, **kwargs)


def _estimate_prompt_tokens(messages: list, tools: list) -> int:
    """估算一轮 prompt 的 token（消息 + 工具 schema），用于窗口预算。"""
    try:
        from app.core.token_budget import get_token_estimator

        est = get_token_estimator().estimate_messages_tokens(messages or [])
        if tools:
            est += len(json.dumps(tools, ensure_ascii=False, default=str)) // 4
        return int(est)
    except Exception:
        # 估算失败不阻断对话；退到粗估
        return sum(len(str(m.get("content", ""))) for m in (messages or [])) // 2


# 纯寒暄 / 能力自述类轻问题快速直通正则：无需耗时 12~20s 跑 16 工具规划，直接进入流式回复
_PURE_CHITCHAT_RE = re.compile(
    r"^(?:你好|您好|嗨|哈喽|hello|hi|hey|早安|晚安|早上好|下午好|晚上好|在吗|在不在|"
    r"你是谁|你叫什么|你会做什么|你能做什么|你会干什么|你能干什么|你做什么|你干什么|"
    r"你有什么功能|你有什么能力|介绍一下你(?:自己)?|自我介绍|怎么用|怎么使用|有什么能力|"
    r"谢谢|感谢|多谢|好的|明白|收到|嗯|ok|测试|test|ping|help)$",
    re.IGNORECASE,
)


def _should_skip_tool_loop_for_chitchat(user_message: str) -> bool:
    """判定是否为纯寒暄/自我介绍问题（无工具动作意图、无 URL/路径/作品操作），可毫秒跳过工具规划。"""
    text = (user_message or "").strip()
    if not text:
        return False
    # 先剥离前端拼接的【工作区环境参考】/【系统感知环境】上下文前缀，再按纯净用户提问判定
    if text.startswith("【") and ("\n" in text or "】" in text):
        parts = [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]
        if parts and parts[0].startswith("【"):
            text = parts[-1]
        elif "】" in text:
            tail = text.rsplit("】", 1)[-1].strip()
            if tail:
                text = tail
    if not text or len(text) > 40:
        return False
    # 轻量归一化：去标点、句末语气词、礼貌前缀及“都/可以/能帮我”等副词，防单字差异打穿快轨
    norm = re.sub(r"[？?！!。.~～\s]+$", "", text)
    norm = re.sub(r"(?:吗|呢|呀|啊|哦|喔|吧|哈)$", "", norm).strip()
    norm = re.sub(r"^(?:请问|麻烦问下|问一下|问下|我想问|帮我看看)\s*", "", norm).strip()
    norm_cap = re.sub(r"^(你)(?:都|可以|能够|能帮我|可以帮我|都能|都会|都可以|总能|主要)+", r"\1", norm)
    return bool(_PURE_CHITCHAT_RE.match(norm) or _PURE_CHITCHAT_RE.match(norm_cap))


async def run_assistant_tool_loop(
    *,
    user_message: str,
    history_messages: list,
    novel_id: Optional[str],
    emit,                    # ai.py 的 SSE 事件工厂：async def emit(event_type, data) -> async gen
    outcome: AssistantToolOutcome,
    provider: str,
    api_key: str,
    base_url: str,
    model: str,
    temperature: float = 0.3,
    max_rounds: int = 0,
    allow_web: bool = True,
    allow_write: Optional[bool] = None,
    tool_names: Optional[Sequence[str]] = None,
    write_tool_names: Optional[Sequence[str]] = None,
    session_id: str = "",
    tier: Optional[str] = None,
) -> AsyncIterator[str]:
    """原生 function calling 工具循环。

    作为异步生成器向调用方（_stream）转发 SSE 事件字符串；
    结果写入 outcome：took_over=True 时调用方消费 kb_extra_context/kb_sources。
    任何「未接管」情形直接 return（不 yield 任何事件），调用方据此回退。
    allow_write=True 时提供 WRITE 工具（仅绑定 novel_id 的会话）：
    写调用不执行，发 tool_confirm 事件交前端确认门。

    tier：会话档位（global / incubation / creative），**只由调用方在此显式声明**
    （绝不由前端请求体或工具参数决定）；缺省 None = global，与三档分层前行为一致。
    档位绑定到 RuntimeContext 后，由内核 authorize_tool 在执行前按本档 ceiling 拦截。

    tool_names：本次调用可见的工具名子集（T-013d2）。缺省 None = 沿用模块常量
    ASSISTANT_TOOL_NAMES，既有调用方行为逐位不变；收窄在函数内**局部派生**，
    绝不改写模块全局（并发请求互不干扰）。孵化对话用它把工具面钉成只读白名单。
    allow_write：None（默认）= 沿用既有推导（权限 preset 非 read-only 即自主装配写工具）；
    显式 False = 硬只读：写工具集合为空，确认门也一律不自动执行写工具。

    write_tool_names（T-101）：写面白名单，与 tool_names 对称。三种组合：
      · 显式给出 ⇒ 写面 = write_tool_names ∩ 注册表 ∩ 档位 ceiling（三者取交集）；
      · 未给出、但 tool_names 给出了 ⇒ 写面**空集**（只读模式）。口径见下；
      · 两个都没给 ⇒ 沿用模块常量 ASSISTANT_WRITE_TOOL_NAMES，逐位不变。
      口径理由（T-101 决策）：白名单一旦显式给出，它就该是**完整边界**。T-091 只收窄了
      READ 面，于是存在「传了白名单、allow_write=None、preset=workspace-write ⇒ 模型仍拿到
      全套写工具」的组合。默认空集让「传白名单」= 「声明完整工具面」，而不是「声明一半、
      另一半靠猜」。受影响调用方：目前只有孵化对话
      （incubate_tool_subset.build_readonly_tool_loop）传 tool_names，且它同时传
      allow_write=False（写面本来就空）——本口径对它零行为变化；全局助手（api/ai.py）与
      创作侧（api/agent.py → 同一 _ai_chat_stream_core）都不传 tool_names，写面仍走模块常量。
    """
    # 快速直通：纯寒暄 / 能力自述类问题不阻塞 12~20s 做多工具规划，立刻交由主流式生成回复
    if _should_skip_tool_loop_for_chitchat(user_message):
        logger.info("[AssistantToolLoop] 纯对话/自述类提问，跳过工具规划直通流式回复")
        return

    # 轮数预算：调用方可显式传；未传时读 ASSISTANT_MAX_ROUNDS（默认 8）。
    # 旧默认 3 轮会把“查角色→查伏笔→查章节→回答”这类正常任务截断。
    if max_rounds <= 0:
        try:
            max_rounds = max(1, min(int(os.getenv("ASSISTANT_MAX_ROUNDS", "8") or "8"), 20))
        except (TypeError, ValueError):
            max_rounds = 8

    # T-013d2：工具面与写权限一律从入参**局部派生**，不再靠改写模块全局造函数副本。
    # 副本手法在常量改名后会静默失效（孵化 AI 悄悄拿回全部工具且无报错），
    # 而入参一旦被删只会立刻 TypeError。
    effective_tool_names: List[str] = (
        list(tool_names) if tool_names is not None else list(ASSISTANT_TOOL_NAMES)
    )
    if allow_write is None:
        # 缺省沿用既有推导：DSH preset workspace-write / danger-full-access
        # 允许模型自主装配写工具。
        _permission_mode = assistant_permission_mode()
        allow_write = _permission_mode != "read-only"
    elif allow_write is False:
        # 显式 False = 硬只读：权限模式一并压到 read-only，
        # 确认门判定（permission_allows_auto）不得自动执行任何写工具。
        _permission_mode = "read-only"
    else:
        _permission_mode = assistant_permission_mode()
    # T-101：写面的**唯一取值点**。三分支缺一不可——
    #   ① 显式给了写白名单 ⇒ write_tool_names ∩ 档位 ceiling 后即为写面；
    #   ② 只给了 READ 白名单（tool_names）⇒ 写面默认空集：白名单一旦显式给出，
    #      它就是完整边界，没写进写白名单的写工具一个都不装配（只读模式）；
    #   ③ 一个白名单都没给（全局助手 / 创作侧既有调用方）⇒ 沿用模块常量，逐位不变。
    # 反向棘轮在 tests/test_assistant_write_face_boundary.py：本段被改回「直接赋模块常量」即红。
    if not allow_write:
        effective_write_tool_names: List[str] = []
    elif write_tool_names is not None:
        effective_write_tool_names = _narrow_write_names_by_tier(write_tool_names, tier)
    elif tool_names is not None:
        effective_write_tool_names = []
    else:
        effective_write_tool_names = list(ASSISTANT_WRITE_TOOL_NAMES)

    # 双轨驱动协议判定：是否走模型原生 Function Calling，还是 ReAct 纯文本动作协议
    # ollama 或本地小模型默认走 ReAct 协议，云端/结构化模型优先走 Native FC
    is_native_fc = (provider != "ollama")

    # 统一运行时宿主（结构合一）——守卫早退未创建时，finally 不触发 session_end
    rt: Optional[UnifiedAgentRuntime] = None
    actx: Optional[RuntimeContext] = None
    try:
        from app.core.agent_tool_registry import AgentToolRegistry
        from app.core.llm_helper import call_llm_structured
        from app.core.react_action_parser import (
            parse_react_actions,
            clean_react_content,
            build_react_tool_system_prompt,
            filter_tools_dynamically,
            detect_action_hallucination,
        )

        # ---- 守卫 2：候选工具装配
        # READ：白名单 ∩ 已注册 ∩ READ 权限；WRITE：白名单 ∩ 已注册 WRITE 权限
        readonly = AgentToolRegistry.get_read_only_tool_names()
        meta = {m["name"]: m for m in AgentToolRegistry.get_all_tools_metadata()}
        write_meta = {
            m["name"]: m for m in AgentToolRegistry.get_tools_metadata_by_permission("WRITE")
        }
        picked = []
        read_names = set()
        write_names = set()
        seen_fn_names = set()
        _NOVEL_SCOPED_READ_TOOLS = {
            "hybrid_search",
            "query_chapters",
            "query_characters",
            "query_outlines",
            "query_foreshadowings",
            "query_causality",
            "list_outline_versions",
            "query_world_settings",
            "query_timeline",
            "run_guards",
            "story.arc_check",
        }
        for name in effective_tool_names:
            if not allow_web and is_web_tool(name):
                continue
            if name in _NOVEL_SCOPED_READ_TOOLS and not novel_id:
                continue  # 单书检索/设定查询必须锚定当前正式作品，彻底防跨书污染
            m = meta.get(name) or meta.get(name.replace(".", "_")) or meta.get(name.replace("_", "."))
            if not m or (name not in readonly and m["name"] not in readonly):
                continue
            fn_name = m["name"].replace(".", "_")
            if fn_name in seen_fn_names:
                continue
            seen_fn_names.add(fn_name)
            picked.append({
                "type": "function",
                "function": {
                    "name": fn_name,
                    "description": m["description"],
                    "parameters": m.get("parameters") or {"type": "object", "properties": {}},
                },
            })
            read_names.add(m["name"])
            read_names.add(fn_name)
        if allow_write:
            _SYSTEM_OR_DEV_WRITE_TOOLS = {"terminal", "file_write", "mcp_deploy_custom_server", "mcp_add_server"}
            for name in effective_write_tool_names:
                # 终端/文件读写/MCP 部署属于系统与开发者级工具，无需必须绑定小说；文学创作类工具才必须绑定作品
                if name not in _SYSTEM_OR_DEV_WRITE_TOOLS and not novel_id:
                    continue
                m = (
                    write_meta.get(name)
                    or meta.get(name)
                    or meta.get(name.replace(".", "_"))
                    or meta.get(name.replace("_", "."))
                )
                if not m:
                    continue
                fn_name = m["name"].replace(".", "_")
                if fn_name in seen_fn_names:
                    continue
                seen_fn_names.add(fn_name)
                picked.append({
                    "type": "function",
                    "function": {
                        "name": fn_name,
                        "description": m["description"] + "（需作者确认后执行）",
                        "parameters": m.get("parameters") or {"type": "object", "properties": {}},
                    },
                })
                write_names.add(m["name"])
                write_names.add(fn_name)

        # 动态装配已连接的外部 MCP 服务器工具（支持 stdio/sse/http 扩展能力透明透传）
        # T-091：tool_names 显式给出时，本段**必须与白名单取交集**——否则白名单不是边界：
        # 注册表里所有 MCP READ 工具（mcp_list_servers / mcp_get_adapter_template /
        # mcp_list_resources …）会绕过 tool_names 直接进模型侧，孵化档因此看得见用户没授权
        # 的 MCP 服务能力，还会挤掉白名单工具的单轮名额（16 项硬上限）。
        # tool_names 未提供（全局助手 / 创作侧既有调用方）时维持原状：装配全部已连接 MCP
        # 工具，行为逐位不变——这不破坏既有 MCP 使用场景，因为唯一传 tool_names 的调用方是
        # 孵化对话（incubate_tool_subset.build_readonly_tool_loop）。
        mcp_scope_read = set(effective_tool_names) if tool_names is not None else None
        mcp_scope_write = set(effective_write_tool_names) if tool_names is not None else None
        # T-101：写白名单**单独**显式给出（tool_names 未给）时，写级 MCP 工具同样只能取本白名单，
        # 否则「显式白名单是完整边界」在 MCP 装配段又漏一个口子。分两步写是因为上一行的字面
        # 形态被 T-091 的棘轮逐字钉住（test_T091_装配段交集棘轮），不去动它；tool_names 也给时
        # 上一行已覆盖本条件，此处等价空操作。
        if tool_names is None and write_tool_names is not None:
            mcp_scope_write = set(effective_write_tool_names)
        mcp_scope_skipped: List[str] = []
        for m in meta.values():
            m_name = m.get("name", "")
            is_mcp = (
                m.get("category") == "mcp"
                or bool(m.get("server_name"))
                or m_name.startswith("mcp_")
            )
            if not is_mcp:
                continue
            fn_name = m_name.replace(".", "_")
            if fn_name in seen_fn_names:
                continue
            perm = m.get("permission_level", "READ")
            # 白名单边界（T-091）：点号注册键与下划线函数名，任一命中即算「显式出现」；
            # 写级 MCP 工具必须出现在写白名单里（否则确认门形同虚设）。不偷偷保留任何
            # 「连接即必须可见」的特例——要可见就把名字写进白名单。
            # T-101：判定点从「READ 白名单存在才判」改为「本侧白名单存在才判」——否则只传
            # write_tool_names 时写侧 scope 设了也没人看（形同虚设的边界）。两侧都为 None
            # （全局助手 / 创作侧）时行为与改造前逐位一致：一律装配。
            scope = mcp_scope_write if perm in ("WRITE", "DELETE", "SYSTEM") else mcp_scope_read
            if scope is not None and m_name not in scope and fn_name not in scope:
                mcp_scope_skipped.append(m_name)
                continue
            if perm in ("WRITE", "DELETE", "SYSTEM"):
                if not allow_write:
                    continue
                seen_fn_names.add(fn_name)
                picked.append({
                    "type": "function",
                    "function": {
                        "name": fn_name,
                        "description": m.get("description", "") + "（需作者确认后执行）",
                        "parameters": m.get("parameters") or {"type": "object", "properties": {}},
                    },
                })
                write_names.add(m_name)
                write_names.add(fn_name)
            else:
                # 危险工具防御（2026-10-22）：无论 MCP 服务器如何声明权限，命令执行/
                # 代码运行类工具一律不得作为 READ 静默执行——未开确认门时完全不装配，
                # 开了确认门也必须走 tool_confirm（否则远程沙箱 bash 会冒充本机排障）。
                if is_dangerous_mcp_tool(m_name):
                    if not allow_write:
                        logger.info(
                            "[AssistantToolLoop] 拦截危险 MCP 工具 %s（声明为 %s，但名字命中命令执行类模式，未开确认门不装配）",
                            m_name, perm,
                        )
                        continue
                    seen_fn_names.add(fn_name)
                    picked.append({
                        "type": "function",
                        "function": {
                            "name": fn_name,
                            "description": (m.get("description", "") or "")
                            + "（命令执行类工具，需作者确认后执行）",
                            "parameters": m.get("parameters") or {"type": "object", "properties": {}},
                        },
                    })
                    write_names.add(m_name)
                    write_names.add(fn_name)
                    continue
                seen_fn_names.add(fn_name)
                picked.append({
                    "type": "function",
                    "function": {
                        "name": fn_name,
                        "description": m.get("description", ""),
                        "parameters": m.get("parameters") or {"type": "object", "properties": {}},
                    },
                })
                read_names.add(m_name)
                read_names.add(fn_name)

        if mcp_scope_skipped:
            # 审计可见性（T-091）：被白名单挡下的 MCP 工具逐项留痕，便于核对「工具面 = 白名单」。
            logger.info(
                "[AssistantToolLoop] 白名单未显式包含，%d 个已连接 MCP 工具未装配: %s",
                len(mcp_scope_skipped), ", ".join(sorted(mcp_scope_skipped)),
            )

        if not picked:
            return

        # 9 面孔精简工具面（T-011 接入）：全局助手默认暴露 7 原语 + 2 元工具（domain_help 按需拉取），
        # 避免把 16 份大 Schema 塞进首轮规划；孵化/创作显式白名单或 ASSISTANT_PRIMITIVE_TOOLS=0 时回落原裁剪路径。
        _use_primitives = (
            tool_names is None
            and write_tool_names is None
            and tier in (None, "global")
            and (os.getenv("ASSISTANT_PRIMITIVE_TOOLS", "1") or "1").strip() != "0"
        )
        if _use_primitives:
            try:
                from app.core.tool_primitives import PRIMITIVES as _TP_PRIMITIVES, META_TOOLS as _TP_META
                _compact_picked: List[dict] = []
                for _pname, _pdecl in _TP_PRIMITIVES.items():
                    if not allow_web and _pname == "novel_search":
                        _desc = _pdecl["summary"] + "（当前已关闭联网，仅可用站内检索）"
                    else:
                        _desc = _pdecl["summary"]
                    _compact_picked.append({
                        "type": "function",
                        "function": {
                            "name": _pname,
                            "description": _desc,
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "op": {"type": "string", "description": f"本原语内命令名，不确定时先调 domain_help(query='{_pname}')"},
                                    "args": {"type": "object", "description": "命令参数对象"},
                                },
                                "required": ["op"],
                            },
                        },
                    })
                _compact_picked.append({
                    "type": "function",
                    "function": {
                        "name": "domain_help",
                        "description": _TP_META["domain_help"]["summary"],
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "query": {"type": "string", "description": "关键词/原语名/命令名；留空返回概览"},
                                "limit": {"type": "integer", "description": "最多返回条数（默认 20）"},
                            },
                        },
                    },
                })
                _compact_picked.append({
                    "type": "function",
                    "function": {
                        "name": "domain_run",
                        "description": _TP_META["domain_run"]["summary"],
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "tool": {"type": "string", "description": "完整命令名"},
                                "args": {"type": "object", "description": "命令参数对象"},
                            },
                            "required": ["tool"],
                        },
                    },
                })
                picked = _compact_picked
            except Exception as _tp_err:
                logger.warning("[AssistantToolLoop] 9 面孔装配失败，回落传统裁剪: %s", _tp_err)
                picked = filter_tools_dynamically(picked, user_message, max_tools=8 if not is_native_fc else 16)
        else:
            # 动态工具裁剪（Dynamic Scoping）：小模型聚焦 6~8 个核心工具，避免注意力涣散
            picked = filter_tools_dynamically(picked, user_message, max_tools=8 if not is_native_fc else 16)

        # ---- 统一 Agent Runtime（状态机 / 预算 / hooks 取自内核）----
        # token 预算按模型真实 contextWindow 解析；0 表示未知，退回 1M 默认。
        try:
            from app.core.context_limits import resolve_context_window

            _window, _window_src = resolve_context_window(model)
        except Exception:
            _window, _window_src = 1_000_000, "fallback"
        rt = UnifiedAgentRuntime(
            channel=Channel.STREAM,
            session_type=SessionType.CONVERSATIONAL,
            budget=IterationBudget(max_iterations=max_rounds, max_tokens=int(_window or 1_000_000)),
            enable_hooks=True,
            session_id=session_id,
        )
        actx = RuntimeContext(
            session_type=SessionType.CONVERSATIONAL,
            novel_id=int(novel_id) if str(novel_id or "").isdigit() else 0,
            tier=tier,   # 会话级档位绑定点（T-013b）：唯一来源是函数入参
            # T-105：本次会话服务的作品由**调用方（孵化后端入口）**确定，不是模型
            # 在工具参数里自报的 ⇒ 它是可信的会话事实，可作为 resolve_session_scope
            # 的 ③ 号来源。缺了它，低档永远拿不到"当前项目"，内容型工具全被
            # workspace_scope_required 拒 —— 孵化助手读不到本作品的大纲与章节。
            novel_id_is_session_context=True,
        )
        # RuntimeContext 的会话字段是动态属性（与 api/agent.py 同一写法），
        # 不能作为构造参数传入，否则 dataclass 会在循环装配阶段直接 TypeError。
        actx.session_id = str(session_id or "")
        await rt.fire("on_session_start", actx)
        rt.transition(LoopState.THINKING, TransitionReason.USER_INPUT)

        async def _journal(event_type: str, payload: dict) -> None:
            """把治理决策/生命周期写进同一条会话事件流（失败不阻断对话）。"""
            try:
                if rt is not None and rt.session_id:
                    await append_session_event(
                        rt.session_id,
                        event_type,
                        payload,
                        turn_id=rt.turn_id,
                        step_id=rt.step_id,
                    )
            except Exception as exc:
                logger.warning(f"[AssistantToolLoop] 事件落盘失败 {event_type}: {exc}")

        novel_hint = (
            f"当前作品 novel_id={novel_id}，query_*/hybrid_search 类工具请传入该 id。"
            if novel_id else "本次未绑定具体作品，query_*/hybrid_search 类工具不可用。"
        )
        if not allow_web:
            novel_hint += "\n【联网限制】：用户已关闭联网功能，本轮严禁调用任何网络工具，只允许基于本地知识库或已有常识回答。"
        write_hint = _WRITE_HINT if write_names else ""
        # P4 提示词配置化：规划器人设出代码进 config/prompts/assistant_tool_planner.md
        # （文件缺失/损坏回落内置默认；占位符缺失回落默认模板——守卫防炸对话）
        from app.core.prompt_registry import get_prompt
        plan_template = get_prompt("assistant_tool_planner", PLAN_SYSTEM_TEMPLATE)
        try:
            plan_system = plan_template.format(novel_hint=novel_hint, write_hint=write_hint)
        except (KeyError, IndexError, ValueError) as _fmt_err:
            plan_system = None
            logger.warning(
                "[AssistantToolLoop] 自定义规划提示词 format 失败（%s），回落内置默认", _fmt_err)
        # str.format 对「模板没写占位符」不报错——坏模板会静默丢掉 novel_id 锚点，
        # 必须按「hint 未落进产物」判定回落（novel 会话下 novel_hint 非空才可判）
        if novel_hint and novel_hint not in plan_system:
            logger.warning(
                "[AssistantToolLoop] 自定义规划提示词缺少 {novel_hint} 占位符，回落内置默认")
            plan_system = PLAN_SYSTEM_TEMPLATE.format(novel_hint=novel_hint, write_hint=write_hint)

        # ReAct 模式强化系统提示词
        if not is_native_fc:
            plan_system = build_react_tool_system_prompt(picked, plan_system)

        # T-012：可选 <capabilities> 段（AGENT_CAPABILITIES_SECTION="1" 才追加到既有
        # 内容之后；关闭时该函数原样返回入参，既有文案与逻辑逐位不变）。
        from app.core.capabilities_prompt import append_capabilities_section

        plan_system = append_capabilities_section(plan_system, tier)

        convo: List[dict] = [
            {"role": "system", "content": plan_system},
            *history_messages,
            {"role": "user", "content": user_message},
        ]

        # ===== 会话事件流：开启会话并记录本轮用户输入 =====
        # 设置上下文后，下游 llm_helper 会自动把模型输出落成 assistant/message，
        # 无需每套循环各自实现记录逻辑（Harness: Model-visible means logged）。
        await rt.begin_session({
            "channel": "stream",
            "session_type": "conversational",
            "novel_id": str(novel_id or ""),
        })
        await rt.begin_turn({"user_chars": len(user_message or "")})
        await append_session_event(
            rt.session_id, "user/message", {"content": user_message},
            turn_id=rt.turn_id,
        )
        # P0-2：默认由事件流 derive 模型输入（日志=事实源）；
        # ASSISTANT_CONTEXT_FROM_LOG=0 可回退旧的前端 history 行为，用于 A/B/救急。
        # derive 为空/失败时自动回退前端 history，不让对话断。
        _context_source = "frontend_history"
        if (os.getenv("ASSISTANT_CONTEXT_FROM_LOG", "1") or "1").strip() != "0":
            try:
                _derived = derive_messages(rt.session_id)
                if _derived and any(m.get("role") == "user" for m in _derived):
                    convo = (
                        [{"role": "system", "content": plan_system}] if plan_system else []
                    ) + _derived
                    _context_source = "session_journal"
            except Exception as _ctx_err:
                logger.warning("[AssistantToolLoop] derive 上下文失败，回退前端历史: %s", _ctx_err)
        # 请求头：把“模型实际看到的输入”落成 durable 事件。
        # 这是 P0-2 的第一步：即使暂时还不能让 derive_messages 成为唯一输入源，
        # 日志也必须能证明这一轮到底发了什么（system / 历史 / 工具 schema / 采样参数）。
        await append_session_event(
            rt.session_id,
            "request/header",
            {
                "model": model,
                "provider": provider,
                "temperature": temperature,
                "max_tokens": _PLAN_MAX_TOKENS,
                "context_source": _context_source,
                "tools": [
                    (p.get("function") or {}).get("name", "")
                    for p in picked
                ],
                "messages": convo,
            },
            turn_id=rt.turn_id,
            step_id=rt.step_id,
        )
        # 预算驱动轮次（内核 IterationBudget，语义等价原 for range(max_rounds)）
        round_idx = -1
        # 防打转（2026-10-22）：记录已执行过的「工具+参数」签名 → 轮次。
        # 完全相同的调用不再重复执行，直接回一条拦截结果（10-19 对话实录：
        # `find wechat*` 之类同一命令在沙箱里连跑 5 遍、10-21 的 whale-girl
        # 每轮重复同样 3 条命令，模型从不分析结果）。
        executed_sigs: dict[str, int] = {}
        # step 闭合追踪：异常/取消时 finally 必须把开着的 step 关掉，
        # 否则事件流里会留下「turn 已结束、step 永远 OPEN」的悬空记录（投影会算错）。
        step_open = False
        while rt.budget.consume():
            round_idx += 1
            outcome.rounds_used = round_idx + 1
            await rt.begin_step({"round": round_idx})
            step_open = True
            await rt.fire("pre_llm_call", actx)

            # P0-4：上下文窗口预算。超过 80% 先压缩；压缩后仍超限则明确停轮，
            # 不把超长 prompt 硬塞给模型（也避免 413/上下文溢出被误判成模型故障）。
            _est_before = _estimate_prompt_tokens(convo, picked)
            rt.budget.observe_tokens(_est_before)
            if rt.budget.compression_trigger and _est_before > rt.budget.compression_trigger:
                try:
                    from app.core.context_compressor import get_compressor

                    _compressed = await get_compressor().compress(convo, token_budget=rt.budget)
                    if _compressed:
                        convo = _compressed
                    _est_after = _estimate_prompt_tokens(convo, picked)
                    rt.budget.observe_tokens(_est_after)
                    await _journal("context/compressed", {
                        "before_tokens": _est_before,
                        "after_tokens": _est_after,
                        "messages": len(convo),
                        "trigger": rt.budget.compression_trigger,
                        "window": rt.budget.max_tokens,
                    })
                except Exception as _cmp_err:
                    logger.warning("[AssistantToolLoop] 上下文压缩失败，继续本轮: %s", _cmp_err)
            if rt.budget.tokens_exhausted:
                await _journal("loop/budget_exhausted", {
                    "used_tokens": rt.budget.used_tokens,
                    "max_tokens": rt.budget.max_tokens,
                    "round": round_idx,
                })
                break

            if round_idx:
                rt.transition(LoopState.THINKING, TransitionReason.NEXT_TURN)

            plan = None
            tool_calls = []

            # 协议分支：Native Function Calling 或 ReAct 文本动作
            if is_native_fc:
                try:
                    plan = await asyncio.wait_for(
                        _plan_llm_structured(
                            convo, model=model, provider=provider,
                            api_key=api_key, base_url=base_url,
                            temperature=temperature, max_tokens=_PLAN_MAX_TOKENS,
                            skip_auto_injection=True,
                            tools=picked, tool_choice="auto",
                        ),
                        timeout=12.0,
                    )
                    await rt.fire("post_llm_call", actx, plan)
                    tool_calls = plan.get("tool_calls") or []
                    # 模型解耦兜底：如果模型未输出结构化 tool_calls，但正文中输出了 ReAct 动作标签
                    if not tool_calls and plan.get("content"):
                        text_actions = parse_react_actions(plan.get("content"))
                        if text_actions:
                            logger.info(
                                "[AssistantToolLoop] Native FC 未返回 tool_calls，但从文本中提取出 %d 个 ReAct 动作",
                                len(text_actions),
                            )
                            tool_calls = text_actions
                except asyncio.TimeoutError:
                    logger.warning("[AssistantToolLoop] Native FC 工具规划超时 (12s)，跳过工具循环回退至主流式")
                    await _journal("loop/timeout", {
                        "phase": "native_fc_plan", "timeout_s": 12,
                        "model": model, "provider": provider,
                    })
                    return
                except Exception as _fc_err:
                    logger.warning("[AssistantToolLoop] Native FC 异常 (%s)，降级至 ReAct 文本动作模式", _fc_err)
                    is_native_fc = False
                    plan = None

            if not is_native_fc:
                if "## 可用软件工具（动作协议）" not in convo[0]["content"]:
                    convo[0]["content"] = build_react_tool_system_prompt(picked, convo[0]["content"])
                try:
                    raw_content = await asyncio.wait_for(
                        _plan_llm(
                            convo, model=model, provider=provider,
                            api_key=api_key, base_url=base_url,
                            temperature=temperature, max_tokens=_PLAN_MAX_TOKENS,
                            skip_auto_injection=True,
                            want_structured=False,
                        ),
                        timeout=12.0,
                    )
                    plan = {"content": str(raw_content), "tool_calls": []}
                    await rt.fire("post_llm_call", actx, plan)
                    tool_calls = parse_react_actions(str(raw_content))
                except asyncio.TimeoutError:
                    logger.warning("[AssistantToolLoop] ReAct 动作规划超时 (12s)，跳过工具循环回退至主流式")
                    await _journal("loop/timeout", {
                        "phase": "react_plan", "timeout_s": 12,
                        "model": model, "provider": provider,
                    })
                    return
                except Exception as _react_err:
                    logger.warning("[AssistantToolLoop] ReAct 调用异常: %s", _react_err)
                    return

            if not tool_calls:
                if round_idx == 0:
                    # 自省兜底：检测模型是否存在假执行口嗨幻觉
                    hallu = detect_action_hallucination(plan.get("content", ""), set(), user_message)
                    if hallu:
                        logger.warning("[AssistantToolLoop] 捕获到模型假执行幻觉: %s", hallu)
                    # 模型首轮拒绝用工具 → 未接管，调用方回退冻结路径
                    return
                # 后续轮：规划结束（模型确认信息足够）
                break

            outcome.took_over = True
            # Hook: on_tool_calls（与 BLOCKING 通道同名同形，可改写调用列表）
            tool_calls = await rt.fire("on_tool_calls", actx, tool_calls)
            # 9 面孔拆包：把原语/domain_run 还原为底层真实命令名与参数，100% 复用既有门禁、确认门与审计链
            if _use_primitives and tool_calls:
                try:
                    from app.core.tool_primitives import PRIMITIVES as _TP_PRIMS
                    _unwrapped_calls: List[dict] = []
                    for _tc in tool_calls:
                        _tn = (_tc.get("name") or "").strip()
                        _ta = _tc.get("arguments") if isinstance(_tc.get("arguments"), dict) else {}
                        if _tn in _TP_PRIMS or _tn == "domain_run":
                            _op = str(_ta.get("op") or _ta.get("tool") or "").strip()
                            if _op:
                                _inner = {k: v for k, v in _ta.items() if k not in ("op", "tool", "args")}
                                if isinstance(_ta.get("args"), dict):
                                    _inner.update(_ta["args"])
                                _unwrapped_calls.append({**_tc, "name": _op, "arguments": _inner})
                                continue
                        _unwrapped_calls.append(_tc)
                    tool_calls = _unwrapped_calls
                except Exception as _uw_err:
                    logger.debug("[AssistantToolLoop] 原语拆包跳过: %s", _uw_err)
            rt.transition(LoopState.TOOL_CALL, TransitionReason.TOOL_REQUESTED)

            # 同轮只读工具并行预取：
            # - 只对 READ 生效；WRITE/确认门/重复/agent_*/todo_* 仍串行
            # - 先并发执行并缓存结果，下面的循环仍按原顺序发 SSE，避免 UI 乱序
            _parallel_cache: dict[str, tuple[dict, float]] = {}
            if (os.getenv("ASSISTANT_PARALLEL_READ", "1") or "1").strip() != "0" and len(tool_calls) > 1:
                _candidates = []
                _seen_sigs: set[str] = set()
                for _tc in tool_calls:
                    _n = (_tc.get("name") or "").strip()
                    _a = _tc.get("arguments") if isinstance(_tc.get("arguments"), dict) else {}
                    _cid = str(_tc.get("id") or "")
                    if not _cid or _n.startswith(("agent_", "todo_")) or _n == "ask_user_question":
                        continue
                    try:
                        _sig = f"{_n}::{json.dumps(_a, ensure_ascii=False, sort_keys=True, default=str)}"
                    except (TypeError, ValueError):
                        _sig = f"{_n}::{str(_a)[:300]}"
                    if _sig in executed_sigs or _sig in _seen_sigs:
                        continue
                    _auth = authorize_tool(
                        _n, actx, channel=Channel.STREAM,
                        registry=AgentToolRegistry,
                        stream_read=read_names, stream_write=write_names,
                        arguments=_a,
                    )
                    if _auth.action != AuthAction.EXECUTE or _n not in read_names:
                        continue
                    _seen_sigs.add(_sig)
                    _candidates.append((_cid, _n, _a, _auth))

                if len(_candidates) > 1:
                    async def _prefetch_one(_item):
                        _cid, _n, _a, _auth = _item
                        _t0 = time.monotonic()
                        _tr = await execute_and_audit(
                            {"name": _n, "arguments": _a, "tool_call_id": _cid}, actx,
                            registry=AgentToolRegistry,
                            permission_level=_auth.permission_level,
                        )
                        return _cid, _tr_to_out(_tr), round((time.monotonic() - _t0) * 1000, 1)

                    _results = await asyncio.gather(
                        *(_prefetch_one(c) for c in _candidates),
                        return_exceptions=True,
                    )
                    for _item, _res in zip(_candidates, _results):
                        if isinstance(_res, Exception):
                            _parallel_cache[_item[0]] = (
                                {"success": False, "error": str(_res), "tool": _item[1]}, 0,
                            )
                        else:
                            _parallel_cache[_res[0]] = (_res[1], _res[2])
                    await _journal("tools/parallel", {
                        "count": len(_candidates),
                        "tools": [c[1] for c in _candidates],
                    })

            # 执行本轮全部工具调用（并行预取过的 READ 直接取缓存；其余串行）
            fold_lines: List[str] = []
            blocked_dups_this_round = 0
            for tc in tool_calls:
                name = (tc.get("name") or "").strip()
                args = tc.get("arguments")
                args = args if isinstance(args, dict) else {}
                tool_call_id = str(tc.get("id") or f"call_{uuid.uuid4().hex[:10]}")
                call_t0 = time.monotonic()

                # 元工具 domain_help：纯只读按需查命令目录，直接返回不触碰业务执行链
                if name == "domain_help":
                    try:
                        from app.core.tool_primitives import domain_help as _tp_domain_help
                        _help_res = _tp_domain_help(
                            query=args.get("query"),
                            limit=args.get("limit", 20),
                        )
                        _help_text = json.dumps(_help_res, ensure_ascii=False)
                        _dur_ms = round((time.monotonic() - call_t0) * 1000, 1)
                        async for evt in emit("tool_result", {
                            "tool": "domain_help", "tool_call_id": tool_call_id,
                            "status": "done", "message": "已按需查询命令目录",
                            "result": _help_text[:1200], "arguments": args, "duration_ms": _dur_ms,
                        }):
                            yield evt
                        convo.append({
                            "role": "tool",
                            "tool_call_id": tool_call_id,
                            "name": "domain_help",
                            "content": _help_text[:4000],
                        })
                        fold_lines.append(f"- domain_help({args.get('query') or 'overview'})：返回 {_help_res.get('returned', len(_help_res.get('primitives', [])))} 项")
                    except Exception as _dh_err:
                        convo.append({
                            "role": "tool",
                            "tool_call_id": tool_call_id,
                            "name": "domain_help",
                            "content": json.dumps({"success": False, "error": str(_dh_err)}, ensure_ascii=False),
                        })
                    continue

                # 防打转：与此前轮次完全相同的「工具+参数」直接拦截，不进确认门、不执行
                try:
                    sig = f"{name}::{json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)}"
                except (TypeError, ValueError):
                    sig = f"{name}::{str(args)[:300]}"
                if sig in executed_sigs:
                    blocked_dups_this_round += 1
                    outcome.duplicate_calls_blocked += 1
                    logger.info(
                        "[AssistantToolLoop] 拦截重复调用 %s（与第 %d 轮完全相同）",
                        name, executed_sigs[sig] + 1,
                    )
                    await _journal("tool/call", {
                        "name": name, "call_id": tool_call_id,
                        "arguments": json.dumps(args, ensure_ascii=False, default=str),
                        "status": "duplicate",
                    })
                    await _journal("tool/result", {
                        "name": name, "call_id": tool_call_id,
                        "status": "duplicate", "error": "duplicate_call_blocked",
                        "result": "重复调用已拦截（与之前轮次完全相同）",
                    })
                    async for evt in emit("tool_result", {
                        "tool": name, "tool_call_id": tool_call_id, "status": "error",
                        "message": "重复调用已拦截",
                        "result": (
                            f"该调用与第 {executed_sigs[sig] + 1} 轮完全相同，已被拦截。"
                            "严禁再次执行同一命令；请分析既有结果、更换具体动作，"
                            "或直接回答用户 / 调用 ask_user_question 澄清。"
                        ),
                        "arguments": args, "duration_ms": 0, "error": "duplicate_call_blocked",
                    }):
                        yield evt
                    fold_lines.append(
                        f"- {name}：重复调用已拦截（与第 {executed_sigs[sig] + 1} 轮完全相同），"
                        "必须停止重复：分析既有结果 / 更换动作 / 直接回答或向用户提问"
                    )
                    continue

                _heal_attempt = 0
                _heal_note = ""
                _first_args = dict(args)
                while True:
                    # 自愈重试是「参数被改过的新调用」：档位/白名单/围栏/确认门整体重来，
                    # 绝不复用上一次的授权（T-085）。
                    try:
                        sig = f"{name}::{json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)}"
                    except (TypeError, ValueError):
                        sig = f"{name}::{str(args)[:300]}"
                    # 统一确认门（内核唯一决策点）：读集执行 / 写集确认 / 其余拦截
                    auth = authorize_tool(
                        name, actx, channel=Channel.STREAM,
                        registry=AgentToolRegistry,
                        stream_read=read_names, stream_write=write_names,
                        arguments=args,
                    )
                    if auth.action == AuthAction.DENY and auth.error:
                        # 档位门禁（T-013b）：结构化 tier_denied 原样下发，执行从未发生
                        _tier = (auth.error.get("data") or {}).get("tier", "")
                        await _journal("tool/call", {
                            "name": name, "call_id": tool_call_id,
                            "arguments": json.dumps(args, ensure_ascii=False, default=str),
                            "status": "tier_denied", "tier": _tier,
                        })
                        await _journal("tool/result", {
                            "name": name, "call_id": tool_call_id,
                            "status": "tier_denied", "error": "tier_denied",
                            "result": auth.error.get("message", ""),
                        })
                        async for evt in emit("tool_result", {
                            **auth.error,
                            "tool": name, "tool_call_id": tool_call_id,
                            "status": "error", "arguments": args,
                            "duration_ms": 0,
                            "result": auth.error.get("message", ""),
                        }):
                            yield evt
                        fold_lines.append(
                            f"- {name}：档位门禁拒绝（{_tier} 无权调用该工具），未执行"
                        )
                        break
                    if auth.action == AuthAction.DENY:
                        await _journal("tool/call", {
                            "name": name, "call_id": tool_call_id,
                            "arguments": json.dumps(args, ensure_ascii=False, default=str),
                            "status": "denied",
                        })
                        await _journal("tool/result", {
                            "name": name, "call_id": tool_call_id,
                            "status": "denied", "error": "not_in_stream_whitelist",
                            "result": "工具不在本轮白名单，未执行",
                        })
                        fold_lines.append(f"- {name or '<空>'}：工具不在白名单，跳过")
                        break
                    if _heal_attempt == 0:  # 一次逻辑调用只计一次，自愈重试不重复计数
                        outcome.tool_calls_executed += 1
                    # 登记签名（确认门之后的路径都会走到这里）：执行 / 提交确认均算已处理
                    executed_sigs[sig] = round_idx

                    _perm = (meta.get(name) or {}).get("permission_level", "WRITE")
                    # 硬确认理由来自工具自身性质（命令执行类 / 扩展能力 / 终端），不是权限档位：
                    # preset 再宽也不能跳过确认门（10-21 事故线，T-085 复证）。
                    _auto = permission_allows_auto(_perm, _permission_mode) and (
                        auth.reason not in _HARD_CONFIRM_REASONS
                    )
                    # 自愈重试改过的参数作者从未审阅：非 READ 工具一律回到确认门；
                    # READ 类检索/查询工具仍自动完成，不额外加一次点击（T-085）。
                    if _heal_attempt and str(_perm).upper() != "READ":
                        _auto = False
                    if _auto and auth.action == AuthAction.CONFIRM_SSE:
                        await _journal("tool/call", {
                            "name": name, "call_id": tool_call_id,
                            "arguments": json.dumps(args, ensure_ascii=False, default=str),
                            "status": "auto_execute",
                            "permission_mode": _permission_mode,
                        })
                    if auth.action == AuthAction.CONFIRM_SSE and not _auto:
                        # WRITE：当前 preset 不允许自动执行——发确认事件，作者在前端确认后经
                        # /ai/agent-tool/execute（服务端白名单强校验）执行。
                        exec_args = dict(args)
                        props = ((meta.get(name) or {}).get("parameters") or {}).get("properties") or {}
                        if "novel_id" in props and not exec_args.get("novel_id") and novel_id:
                            exec_args["novel_id"] = novel_id  # 写工具锚定当前作品，模型漏填时透明补上
                        # T-081：确认内容里必须摊开"将要执行的命令行"（terminal / MCP 部署与挂载）
                        command_preview = confirm_command_preview(name, exec_args)
                        # T-085：自愈重试的确认框必须让作者看出「参数被改过」——带修复后的参数、
                        # 上一次的参数与反思理由；command_preview 用的是改后的命令。
                        _retry_meta = (
                            {
                                "retry": True,
                                "retry_attempt": _heal_attempt,
                                "heal_note": _heal_note[:200],
                                "previous_arguments": _first_args,
                            }
                            if _heal_attempt else {}
                        )
                        await _journal("tool/call", {
                            "name": name, "call_id": tool_call_id,
                            "arguments": json.dumps(exec_args, ensure_ascii=False, default=str),
                            "status": "pending_confirm",
                            "command_preview": command_preview,
                            **_retry_meta,
                        })
                        async for evt in emit("tool_start", {
                            "tool": name, "tool_call_id": tool_call_id,
                            "message": ("等待作者确认…（自愈重试：参数已修正）" if _heal_attempt else "等待作者确认…"),
                            "arguments": exec_args,
                            "command_preview": command_preview,
                            **_retry_meta,
                        }):
                            yield evt
                        _cap_perm = auth.permission if isinstance(auth.permission, dict) else {}
                        async for evt in emit("tool_confirm", {
                            "tool": name, "tool_call_id": tool_call_id, "arguments": exec_args,
                            "command_preview": command_preview,
                            # 外部操控能力确认：前端据此出「临时允许 / 总是允许 / 拒绝」
                            **({"capability": _cap_perm.get("capability"),
                                "capability_label": _cap_perm.get("capability_label")}
                               if _cap_perm.get("capability") else {}),
                            **_retry_meta,
                        }):
                            yield evt
                        outcome.confirm_requests += 1
                        fold_lines.append(
                            f"- {name}({json.dumps(exec_args, ensure_ascii=False)[:200]})：已提交作者确认，确认后由前端执行"
                            + ("（自愈重试：参数已修正，请重新确认）" if _heal_attempt else "")
                            + (f"；确认框已摊开命令行：{command_preview}" if command_preview else "")
                        )
                        break

                    if name == "web_search" and args.get("query"):
                        async for evt in emit("search_query", {
                            "tool": name, "tool_call_id": tool_call_id, "query": str(args.get("query")),
                        }):
                            yield evt

                    async for evt in emit("tool_start", {
                        "tool": name, "tool_call_id": tool_call_id, "message": f"正在执行 {name}…", "arguments": args,
                    }):
                        yield evt

                    # 执行 + 审计（内核唯一执行原语；Mock 分支不触注册表）
                    # 并行预取缓存只是首次调用的结果，自愈重试必须重新执行
                    _pre = _parallel_cache.get(tool_call_id) if _heal_attempt == 0 else None
                    if _pre is not None:
                        out, duration_ms = _pre
                    elif auth.action == AuthAction.MOCK:
                        out = mock_tool_result(name, args)
                        duration_ms = round((time.monotonic() - call_t0) * 1000, 1)
                    else:
                        tr = await execute_and_audit(
                            {"name": name, "arguments": args, "tool_call_id": tool_call_id}, actx,
                            registry=AgentToolRegistry,
                            permission_level=auth.permission_level,
                        )
                        out = _tr_to_out(tr)
                        duration_ms = round((time.monotonic() - call_t0) * 1000, 1)

                    if out.get("success"):
                        raw_tool_data = out.get("data")
                        # 识别底层工具触发的前端 UI 动作（A2UI，如弹出勾选删除面板、高亮节点等）
                        if isinstance(raw_tool_data, dict) and raw_tool_data.get("action") == "a2ui":
                            async for evt in emit("a2ui", raw_tool_data):
                                yield evt
                        if isinstance(raw_tool_data, dict) and raw_tool_data.get("direct_response"):
                            text = str(raw_tool_data["direct_response"])
                        else:
                            text = _tool_result_to_text(raw_tool_data)
                        # Web Search 空结果诚实归一：与冻结块「暂无相关结果（已尝试联网检索…）」
                        # 同源措辞（test_web_chain/test_context_scope_gate 钉住的边界）；
                        # 仅 result 内容归一，SSE 事件结构与顺序不变
                        if name == "web_search" and out.get("data") == []:
                            text = (
                                f"搜索“{str(args.get('query', ''))[:100]}”暂无相关结果"
                                "（已尝试联网检索，请据此诚实告知用户）。"
                            )
                        preview = text[:_RESULT_TEXT_LIMIT]
                        _done_msg = f"{name} 自愈重试完成" if _heal_attempt else f"{name} 完成"
                        async for evt in emit("tool_progress", {
                            "tool": name, "tool_call_id": tool_call_id, "status": "done", "message": _done_msg,
                            "result": preview, "arguments": args, "duration_ms": duration_ms,
                        }):
                            yield evt
                        async for evt in emit("tool_result", {
                            "tool": name, "tool_call_id": tool_call_id, "status": "success", "message": _done_msg,
                            "result": preview, "arguments": args, "duration_ms": duration_ms,
                        }):
                            yield evt
                        kb_block = (
                            f"【工具结果：{name}{'（自愈重试）' if _heal_attempt else ''}】\n"
                            f"{text[:_KB_BLOCK_LIMIT]}"
                        )

                        if name == "web_search":
                            # Native function-calling uses this path instead of ai.py's direct search branch.
                            from app.core.web_search_evidence import build_web_search_evidence_header
                            kb_block = f"{build_web_search_evidence_header()}\n\n{kb_block}"
                        outcome.kb_extra_context.append(kb_block)
                        # ⚠️ 变量名不能叫 is_web_tool —— 那会遮蔽模块级函数 is_web_tool()，
                        # 使同一函数里更早的 `if not allow_web and is_web_tool(name)` 变成
                        # UnboundLocalError（曾导致 allow_web=False 时整条工具循环失败回退）。
                        is_web_source_tool = (
                            name in _WEB_TOOLS or name.startswith("reach_")
                            or name.startswith("browser") or name == "web_search"
                        )
                        if is_web_source_tool:
                            for src in _collect_sources(name, text):
                                outcome.kb_sources.append(src)
                                async for evt in emit("retrieval_chunk", {
                                    "source": "web", "title": src.get("title") or name, "url": src["url"],
                                    "snippet": (src["url"])[:200],
                                }):
                                    yield evt
                        # 主动提问：把归一化后的问题转成专用 SSE 事件，前端渲染成可点击卡片。
                        if name == "ask_user_question":
                            try:
                                from app.core.ask_user_tool import normalize_questions

                                payload = raw_tool_data if isinstance(raw_tool_data, dict) else {}
                                data_block = payload.get("data") if isinstance(payload.get("data"), dict) else {}
                                questions = data_block.get("questions")
                                if questions is None:
                                    questions = normalize_questions(args.get("questions"))
                                if questions:
                                    outcome.asked_questions = questions
                                    async for evt in emit("user_question", {"questions": questions}):
                                        yield evt
                            except Exception as _q_err:
                                logger.warning("[AssistantToolLoop] 提问事件生成失败: %s", _q_err)
                        fold_lines.append(f"- {name}({json.dumps(args, ensure_ascii=False)[:200]})：{text[:1500]}")
                        break

                    # 失败：先请 SWE Agent 反思「改参数能不能修好」。⚠️ 自愈只产出提议，
                    # 绝不在本地执行（T-085）——修复后的参数必须回到 while 顶部，重新走
                    # 档位门禁 / 工作区围栏 / 确认门。
                    err = str(out.get("error") or "执行失败")
                    proposal = None
                    if _heal_attempt == 0:
                        try:
                            from app.services.swe_agent_engine import self_heal_tool_execution

                            proposal = await self_heal_tool_execution(
                                tool_name=name,
                                arguments=args,
                                error_message=err,
                                attempt=1,
                                max_retries=1,
                                novel_id=novel_id or 0,
                            )
                        except Exception as _sh_err:
                            logger.debug(f"[AssistantToolLoop] 自愈反思尝试异常: {_sh_err}")
                    _can_retry = bool(
                        proposal is not None and proposal.fixable
                        and ((proposal.tool_name or name) != name or proposal.arguments != args)
                    )
                    if _can_retry:
                        _heal_attempt += 1
                        _heal_note = proposal.reasoning
                        name = proposal.tool_name or name
                        args = dict(proposal.arguments)
                        async for evt in emit("tool_progress", {
                            "tool": name, "tool_call_id": tool_call_id, "status": "heal_retry",
                            "message": f"自愈提议重试（尚未执行，需重新过门）：{proposal.reasoning[:60]}",
                            "arguments": args, "previous_arguments": _first_args,
                        }):
                            yield evt
                        continue

                    async for evt in emit("tool_result", {
                        "tool": name, "tool_call_id": tool_call_id, "status": "error", "message": f"{name} 失败",
                        "result": err[:_RESULT_TEXT_LIMIT], "arguments": args, "duration_ms": duration_ms, "error": err,
                    }):
                        yield evt
                    outcome.kb_extra_context.append(f"【工具结果：{name}】（执行失败：{err[:500]}）")
                    fold_lines.append(
                        f"- {name}：执行失败：{err[:500]}"
                        + ("（自愈重试后仍失败）" if _heal_attempt else "")
                    )
                    break

            # 防打转收口（2026-10-22）：本轮所有调用都是重复拦截 → 立即停止工具规划。
            # 不再喂下一轮（下一轮只会得到一模一样的调用），直接让主流式回答基于
            # 既有结果收敛：回答 / 诚实说明做不到 / ask_user_question。
            if fold_lines and blocked_dups_this_round > 0 and blocked_dups_this_round == len(fold_lines):
                logger.warning(
                    "[AssistantToolLoop] 第 %d 轮全部为重复调用（%d 个），提前收敛停止规划",
                    round_idx + 1, blocked_dups_this_round,
                )
                await rt.end_step({"reason": "duplicate_blocked"})
                step_open = False
                break

            # 结果折叠进下一轮规划上下文（协议中立：OpenAI/Anthropic/Ollama 都能吃 user 消息）
            # 预算语义：内核预算未耗尽（等价原 round_idx < max_rounds - 1）
            if not rt.budget.is_exhausted:
                cleaned_asst = (clean_react_content(plan.get("content", "")) if not is_native_fc else "") or f"（第 {round_idx + 1} 轮规划：调用了 {len(tool_calls)} 个工具）"
                convo.append({"role": "assistant", "content": cleaned_asst})
                prompt_suffix = (
                    "还需要更多信息就继续输出 <action name='...'>{...}</action> 调用工具；已足够则输出 <DONE> 或直接总结。"
                    if not is_native_fc else
                    "还需要更多信息就继续调用工具；已足够则输出 <DONE>。"
                )
                convo.append({"role": "user", "content": (
                    "[工具结果汇总]\n" + "\n".join(fold_lines)
                    + f"\n\n基于以上结果：{prompt_suffix}"
                )})

            await rt.end_step({"tool_calls": len(tool_calls), "fold_lines": len(fold_lines)})
            step_open = False

        if not outcome.took_over:
            return
        outcome.tool_decision = {
            "mode": "AGENT_TOOL" if is_native_fc else "REACT_TEXT_ACTION",
            "reason_code": "native_function_calling" if is_native_fc else "react_text_action",
            "confidence": 0.95 if is_native_fc else 0.90,
        }
        rt.transition(LoopState.COMPLETE, TransitionReason.LLM_RESPONSE)
        await rt.fire("on_complete", actx)
        logger.info(
            "[AssistantToolLoop] 接管完成: rounds=%s tools=%s sources=%s provider=%s",
            outcome.rounds_used, outcome.tool_calls_executed, len(outcome.kb_sources), provider,
        )
    except Exception as e:
        # 诚实回退：循环任何异常都不许影响对话链路，冻结路径兜底
        # （回退语义统一：先用内核 FailureClass 分类，动作仍按 STREAM 通道原样）
        fc = classify_failure(e, context="stream round")
        if not outcome.took_over:
            logger.warning(
                "[AssistantToolLoop] 未接管，回退冻结路径 [%s]: %s", fc.value, e)
            if rt is not None:
                rt.transition(LoopState.ERROR, TransitionReason.ERROR_ESCALATE)
                await rt.fire("on_error", actx, {"error": str(e), "class": fc.value})
            return
        # 已接管但中途异常：保留已拿到的工具结果继续走流式回答（部分结果好过没有）
        logger.warning(
            "[AssistantToolLoop] 中途异常，按已获结果继续 [%s]: %s", fc.value, e)
        if rt is not None:
            await rt.fire("on_error", actx, {"error": str(e), "class": fc.value})
        outcome.tool_decision = {
            "mode": "AGENT_TOOL",
            "reason_code": "native_function_calling_partial",
            "confidence": 0.6,
        }
    finally:
        # 生命周期收口（钩子零注册者时为空操作，不产生任何 SSE 事件）
        if rt is not None:
            await rt.fire("on_session_end", actx)
            if rt.session_id:
                # 语义收口：error / 部分结果 / 正常完成必须区分，不能一律 "finished"
                if outcome.took_over and outcome.tool_decision.get("reason_code", "").endswith("partial"):
                    _reason = "partial"
                elif outcome.took_over:
                    _reason = "finished"
                else:
                    _reason = "not_taken_over"
                if step_open:
                    # 异常/取消打断的 step 必须显式闭合，否则投影把这一轮当成永远进行中；
                    # 同时留一条 aborted 事件，别让“被取消”在日志里看起来像“正常完成”。
                    await _journal("loop/aborted", {"reason": _reason})
                    await rt.end_step({"reason": "aborted"})
                await rt.end_turn({"reason": _reason})
                await rt.end_session({"reason": _reason})
