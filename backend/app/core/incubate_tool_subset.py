"""孵化 AI 对话（POST /api/incubate/assistant, action=chat）工具循环的只读白名单。

T-013d：让孵化助手在「保留联网检索」的前提下拥有可审计、受三档权限约束的工具面。
本模块只做三件事，不含任何业务逻辑：

1. 声明孵化对话可用工具面（检索 / 查询 / 读取正文 / 列只读元数据），
   并在解析时逐个核对 AgentToolRegistry 的真实 permission_level——非 READ 一律剔除，
   绝不靠「名字看起来像只读」放行；
2. 把 registry 里标 READ 但语义含糊的键明确排除，并写明理由（见 INCUBATE_TOOLS_EXCLUDED），
   供人裁决，而不是默认收进来；
3. 把工具面收窄交给 run_assistant_tool_loop 的**正规入参**（tool_names / allow_write）。

T-013d2 为什么不再用「副本」：旧手法复制 run_assistant_tool_loop 函数对象、再改写它的
模块字典（ASSISTANT_TOOL_NAMES → 子集、ASSISTANT_WRITE_TOOL_NAMES → 空、
assistant_permission_mode → read-only）。那套做法有一个静默失效面——一旦
assistant_tool_loop.py 内部改名（常量改叫 ASSISTANT_TOOLS）或改为读别的符号，副本
会**照旧工作**却不生效：孵化 AI 悄悄拿回全部工具，没有任何报错。这是权限静默降级，
比崩溃更危险。改成入参之后，收窄要是失效只会立刻 TypeError（test_incubate_chat_tool_loop.py
里有一条签名棘轮钉住这两个参数存在），并发请求也天然互不干扰。
"""
import functools
import logging
from typing import Dict, List, Sequence, Tuple

logger = logging.getLogger(__name__)

# ============================================================
# 孵化对话只读工具白名单（显式声明，逐项可核）
# 判定口径：permission_level == "READ" 且语义为「检索 / 查询 / 读取 / 列出」，
# 不产生写入、不触发执行、不改变 UI 或外部系统状态。
# 与 backend/app/core/agent_tier.py 的 READ_ONLY_RETRIEVAL_TOOL_KEYS 同源（本名单 20 项，
# 全部落在该「两档共有只读检索面」里，其中 2 项属孵化域专属的只读键）。
# 该面由注册表惰性派生（agent_tier._read_only_split），T-090 的 5 个领域读工具
# 一登记进注册表就自动进面——所以本侧增删时**不需要**再手改 agent_tier 的键表，
# 但两侧关系仍被 tests/test_incubate_chat_tool_loop.py 的棘轮逐项钉住：
# 声明必须 ⊆（共有面 ∪ 仅孵化只读键），差异面逐项点名，越界即红。
# ============================================================
# 顺序不是装饰：assistant_tool_loop 的 filter_tools_dynamically 是**按候选顺序硬切**
# （matched_tools[:max_tools]，other 再填空位），所以本元组的先后就是「单轮 16 项上限
# 下谁先进模型」的优先级。约定：常用检索/结构查询/正文与大纲读取放前 16 位；
# 末尾 4 项是低频诊断类（矛盾/方法论/学习卡），只有在对应话术下才进来。
# 越这一条序（例如把新模式工具追加到末尾）＝白名单加了名字、模型照样看不见。
INCUBATE_READONLY_TOOL_NAMES: Tuple[str, ...] = (
    # 联网检索（开关打开时由模型按需调用，不再每轮预取）
    "web_search",
    # 作品内混合检索（需绑定 novel_id，未绑定时循环自动跳过）
    "hybrid_search",
    # 结构与设定查询
    "query_novels",
    "query_chapters",
    "query_characters",
    "query_world_settings",
    "query_timeline",
    "query_foreshadows",
    "query_causality",
    # 正文与大纲只读
    "read_chapter_content",
    "list_outline_versions",
    # T-090：T-045B-1 已登记进注册表、门禁也放行的 5 个领域只读工具。
    # 此前它们只在注册表里、不在本静态名单 ⇒ 孵化对话的模型根本看不见这 5 个能力。
    # 均为 permission_level=READ、语义=列出/读取，且都在 incubation 档 ceiling 内；
    # 同时必须在 react_action_parser._DOMAIN_TOOL_MAP 里有场景绑定（否则会被 16 项
    # 上限切掉，见 tests/test_react_action_parser.py 的可见性棘轮）。
    "novels.list",       # 列作品清单（只出元数据，不含正文）
    "chapters.list",     # 列章节清单（元数据，不含正文）
    "chapter.read",      # 读单章正文（按上限截断）
    "outline.current",   # 读当前大纲真身（OutlineManager 文件）
    "characters.list",   # 列人物设定
    # ↓ 低频诊断类：放末位，让 16 项上限优先切它们而不是常用读能力
    "query_contradictions",
    "contradiction_chain",
    "query_methodology",
    "query_learning_method_cards",
)

# 注册表里 permission_level == "READ" 但**不进本白名单**的键（理由逐组给出）。
# 「标 READ」不等于「只读」：本表是这层事实的显式留痕，也是后续用户裁决的清单。
INCUBATE_TOOLS_EXCLUDED: Dict[str, str] = {
    # ① 标 READ 却有副作用 / 破坏性（权限标注与语义冲突）
    "delete_novel": "语义为删除作品（破坏性），标 READ 属标注失真",
    "cleanup_test_novels": "语义为批量清理测试作品（破坏性），标 READ 属标注失真",
    "add_outline": "语义为写入大纲版本（写库），标 READ 属标注失真",
    "push_notification": "语义为向前端推送通知（外部副作用）",
    "navigate_to_page": "语义为界面跳转（改前端状态）",
    "open_chapter_in_editor": "语义为打开编辑器（改前端状态）",
    "execute_page_action": "语义为执行前端动作（改前端状态）",
    "insert_text": "语义为写入输入框（改前端状态）",
    "fill_form": "语义为填表并提交（改前端状态）",
    "job_start": "语义为启动后台作业（产生执行）",
    "job_run_queued": "语义为运行排队作业（产生执行）",
    "job_cancel": "语义为取消作业（改状态）",
    "workflow_run": "语义为跑多步 workflow，可能含写动作（含义含糊 → 不加）",
    "mcp_call_tool": "会调用第三方 MCP 工具，副作用在外部不可控（含义含糊 → 不加）",
    "mcp_refresh_tools": "语义为刷新 MCP 工具表（改状态）",
    # ② 生成 / 评估 / 诊断类：是「产出」而不是「检索」
    "brainstorm": "生成候选点子，不是检索",
    "generate_chapter_draft_proposal": "生成章节草案，不是检索",
    "generate_refactor_plan": "生成改写计划，不是检索",
    "generate_daily_strategy": "生成策略，不是检索",
    "generate_trend_report": "生成趋势报告，不是检索",
    "extract_entities": "抽取并产出实体，不是检索",
    "review_chapter": "跑审读产出评审结论，不是检索",
    "run_guards": "跑守卫产出检查结论，不是检索",
    "evaluate_logic_debt": "评估并产出逻辑债评分，不是检索",
    "collect_anomalies": "收集并产出异常清单，不是检索",
    "run_learn_pipeline": "跑学习管线（产生执行），不是检索",
    # ③ 与孵化对话无关的自省类（保留在总线上，但不进孵化工具面）
    "read_page_state": "前端界面自省，与孵化检索无关",
    "query_frontend_registry": "前端注册表自省，与孵化检索无关",
    "get_lifecycle": "进程生命周期状态查询，与孵化检索无关",
    "get_incubation_progress": "孵化进度状态查询；且当前不在 incubation 档 ceiling 内，纳进来只会被档位门禁拒绝",
}


def resolve_readonly_tool_names() -> Tuple[List[str], List[Tuple[str, str]]]:
    """按真实注册表核定白名单。

    返回 (可用工具名, 被剔除的 [(名, 理由)])。三次过滤，任一不过即剔除：
      ① 未注册（本次运行不可见）→ 不进白名单；
      ② permission_level != READ → 不进白名单（硬约束，绝不例外）；
      ③ 不在 incubation 档 ceiling 内 → 不进白名单（否则模型看得见却永远被门禁拒）。
    """
    names: List[str] = []
    dropped: List[Tuple[str, str]] = []
    try:
        from app.core.agent_tool_registry import AgentToolRegistry

        metadata = AgentToolRegistry.get_all_tools_metadata() or []
    except Exception as exc:  # noqa: BLE001 - 注册表不可用不允许影响对话
        logger.warning("[IncubateToolSubset] 读取工具注册表失败，本次不提供任何工具: %s", exc)
        return [], [(n, "registry_unavailable") for n in INCUBATE_READONLY_TOOL_NAMES]

    levels: Dict[str, str] = {}
    for meta in metadata:
        name = str(meta.get("name") or "")
        if name:
            levels[name] = str(meta.get("permission_level") or "READ").upper()

    for name in INCUBATE_READONLY_TOOL_NAMES:
        level = levels.get(name)
        if level is None:
            dropped.append((name, "未注册（本次运行不可见）"))
            continue
        if level != "READ":
            dropped.append((name, "permission_level=%s（非 READ，禁止进白名单）" % level))
            continue
        names.append(name)

    try:
        from app.core.agent_tier import AgentTier, is_key_allowed

        outside = [n for n in names if not is_key_allowed(AgentTier.INCUBATION, n)]
    except Exception as exc:  # noqa: BLE001 - 档位模块不可用时按 READ 白名单放行
        logger.debug("[IncubateToolSubset] 档位 ceiling 交叉核对跳过: %s", exc)
        outside = []
    if outside:
        logger.warning(
            "[IncubateToolSubset] 以下工具不在 incubation 档 ceiling 内，已从白名单剔除: %s", outside,
        )
        dropped.extend((n, "不在 incubation 档 ceiling 内（会被档位门禁拒绝）") for n in outside)
        names = [n for n in names if n not in set(outside)]

    return names, dropped


def readonly_tool_report(names: Sequence[str] = ()) -> str:
    """人类可读的白名单清单（工具名 + permission_level 证据 + 注册表来源）。"""
    lines = []
    for name in (names or INCUBATE_READONLY_TOOL_NAMES):
        lines.append("%-28s permission_level=READ  (AgentToolRegistry)" % name)
    return "\n".join(lines)


def build_readonly_tool_loop(tool_names: Sequence[str]):
    """返回「只看得见 tool_names，且强制只读」的 run_assistant_tool_loop 调用器。

    收窄两处，缺一不可，且都走入参（T-013d2 起不再有函数副本）：
      - tool_names=显式子集：候选 READ 工具面的唯一来源；
      - allow_write=False：写工具集合为空，且权限模式一并压到 read-only——否则预设
        一旦是 workspace-write/danger-full-access，循环会自行装配写工具，把角色/章节
        写入工具塞进孵化对话（这正是「只读」要求必须守住的边界）。

    调用方（api/incubate.py）按原样 async for 消费；functools.partial 让调用时的
    同名关键字覆盖这里的默认值，其余参数零改动。
    """
    from app.core.assistant_tool_loop import run_assistant_tool_loop

    return functools.partial(
        run_assistant_tool_loop,
        tool_names=list(tool_names),
        allow_write=False,
    )
