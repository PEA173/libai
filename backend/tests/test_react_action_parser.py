"""T-090：孵化工具面的「模型侧可见性」棘轮（react_action_parser._DOMAIN_TOOL_MAP）。

为什么需要这一层：孵化白名单（INCUBATE_READONLY_TOOL_NAMES）只决定**候选池**，模型真正拿到
的 tools 数组还要过 assistant_tool_loop 第 714 行的
    filter_tools_dynamically(picked, user_message, max_tools=16 if is_native_fc else 8)
该函数按 _DOMAIN_TOOL_MAP 的「场景绑定」把候选切成 matched / other 两堆：matched 先占位，
other 只填剩余名额 —— 于是**没绑场景的工具会排到末尾被整批切掉**。T-090 实测到的真实后果：
5 个领域读工具进了白名单，但其中 4 个在任何话术下都不可见（白名单加了名字，模型照样看不见）。

本文件钉五件事（全部走 run_assistant_tool_loop 的真实装配：production 注册表 + 孵化白名单 +
tier=incubation + allow_write=False；planner 是假 LLM，只记录它收到的 tools 数组）：
  ① 白名单每一项都必须有场景绑定（静态，往后加工具忘了绑，这条先红）；
  ② 白名单里不存在「在任何话术下都不可见」的工具（动态，T-090 之前那 4 个正是这么没的）；
  ③ T-090 的 5 个领域读工具在 editor / outline 话术下真实可见；
  ④ 场景绑定不得挤掉既有常用读能力（query_chapters / read_chapter_content /
     query_characters / list_outline_versions）；
  ⑤ 单轮 16 项上限仍在，且「全场景话术」下被切掉的只能是最低频的诊断尾巴。

关于 ⑤ 的口径说明（不是放宽，是算术）：白名单 20 项 > 单轮上限 16 项，
**任何**一条话术都不可能让 20 项同时出现在模型侧；能钉住的是「谁被切」必须由
INCUBATE_READONLY_TOOL_NAMES 的优先级顺序决定，且被切的必须是最低频的那 4 项、
绝不能是常用读能力。要让 20 项同屏，只能改 assistant_tool_loop 的上限或把硬切换成
相关度打分（两者都不在本任务边界内，见 T-090 报告）。
"""
import asyncio

from app.core import incubate_tool_subset as subset
from app.core import react_action_parser as rap
from app.core.assistant_tool_loop import AssistantToolOutcome, run_assistant_tool_loop

# assistant_tool_loop 第 714 行：native FC 的单轮硬上限
MAX_TOOLS = 16

# 每个场景一条「最小话术」，只命中该场景的关键字（关键字表见 filter_tools_dynamically）
CANONICAL_MESSAGES = {
    "editor": "帮我修改第3章的正文和字数",
    "outline": "帮我看看大纲和伏笔有没有问题",
    "web": "帮我搜一下最新的网址资料",
    "learning": "教我几个写法套路和方法卡",
    "ui": "把面板页面打开一下",
    "dev": "跑个 python 脚本命令",
}

# 一次命中全部六个场景的话术（用于钉单轮上限下的裁剪优先级）
ALL_DOMAIN_MESSAGE = (
    "把面板页面打开，跑个 python 脚本命令，搜一下最新网址链接资料，"
    "教我写法套路和方法卡，改第3章正文和字数，再看看大纲伏笔因果设定情节主线"
)

T090_TOOLS = ("novels.list", "chapters.list", "chapter.read", "outline.current", "characters.list")
EXISTING_COMMON = ("query_chapters", "read_chapter_content", "query_characters", "list_outline_versions")

# 白名单末位 4 项（低频诊断类）：单轮上限下允许被切的就是它们
LOW_PRIORITY_TAIL = (
    "query_contradictions",
    "contradiction_chain",
    "query_methodology",
    "query_learning_method_cards",
)


def _norm(name: str) -> str:
    """注册表键用点（novels.list），模型侧函数名用下划线（novels_list）。"""
    return str(name).replace(".", "_")


def _declared() -> list:
    return [_norm(n) for n in subset.INCUBATE_READONLY_TOOL_NAMES]


def _fresh_registry() -> None:
    """按生产 startup 重建注册表与档位 ceiling（两者都是进程级缓存）。"""
    from app.core import agent_tier
    from app.core.agent_tool_registry import initialize_v10_tools

    agent_tier.refresh_ceilings(force=True)
    initialize_v10_tools()


def _model_visible_tools(monkeypatch, user_message: str) -> list:
    """跑**真实**工具循环（假 planner），返回模型侧实际收到的工具函数名列表。"""
    seen = []

    async def fake_llm(messages, **kwargs):
        seen.append([
            ((t or {}).get("function") or {}).get("name")
            for t in (kwargs.get("tools") or [])
        ])
        return {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"}

    monkeypatch.setattr("app.core.llm_helper.call_llm_structured", fake_llm)

    def emit(event_type, data):
        async def _gen():
            if False:  # pragma: no cover - 仅用于构造异步生成器（循环按 async for 消费）
                yield ""
        return _gen()

    names, dropped = subset.resolve_readonly_tool_names()
    assert names, f"孵化白名单解析为空，可见性无从谈起: {dropped}"
    outcome = AssistantToolOutcome()

    async def _run():
        async for _ in run_assistant_tool_loop(
            user_message=user_message,
            history_messages=[],
            novel_id="1781047930980",
            emit=emit,
            outcome=outcome,
            provider="deepseek",
            api_key="k",
            base_url="https://api.test/v1",
            model="m",
            tool_names=names,
            allow_write=False,
            allow_web=True,
            tier="incubation",
        ):
            pass

    asyncio.run(_run())
    assert seen, "planner 一轮都没被调用（装配阶段就早退了），模型侧可见性无从验证"
    return seen[0]


# ============================================================
# ① 静态：白名单每一项都必须有场景绑定
# ============================================================

def test_孵化白名单每一项都必须绑定场景():
    """_DOMAIN_TOOL_MAP 是筛选器的相关性真源；没绑 = 排到 other 末尾被 16 项上限切掉。"""
    bound = set()
    for names in rap._DOMAIN_TOOL_MAP.values():
        bound |= {_norm(n) for n in names}

    unbound = sorted(set(_declared()) - bound)
    assert unbound == [], (
        "以下孵化白名单工具没有任何场景绑定，会被 filter_tools_dynamically 的 "
        "max_tools 切片整批切掉（白名单加了名字、模型照样看不见）: %s" % unbound
    )


# ============================================================
# ② 动态：不存在「任何话术下都不可见」的工具
# ============================================================

def test_孵化白名单不存在任何话术下都看不见的工具(monkeypatch):
    _fresh_registry()
    visible_any = set()
    per_message = {}
    for label, message in CANONICAL_MESSAGES.items():
        got = set(_model_visible_tools(monkeypatch, message))
        per_message[label] = sorted(got)
        visible_any |= got

    print("\n[场景话术 → 模型侧可见工具（真实装配 + max_tools=%d）]" % MAX_TOOLS)
    for label, got in per_message.items():
        print("  %-9s %s" % (label, got))

    invisible = sorted(set(_declared()) - visible_any)
    assert invisible == [], (
        "以下工具在任何场景话术下都进不了模型侧（等同不存在）: %s" % invisible
    )


# ============================================================
# ③ T-090 的 5 个领域读工具：绑了场景，且相关话术下真实可见
# ============================================================

def test_T090五个领域读工具绑场景且相关话术下可见(monkeypatch):
    # 静态：必须真的写进对应场景（editor 读正文/章节/人物，outline 读当前大纲）
    editor_bound = {_norm(n) for n in rap._DOMAIN_TOOL_MAP["editor"]}
    outline_bound = {_norm(n) for n in rap._DOMAIN_TOOL_MAP["outline"]}
    expect_editor = {"novels_list", "chapters_list", "chapter_read", "characters_list"}
    assert expect_editor <= editor_bound, (
        "editor 场景缺少领域读工具绑定（会被上限切掉）: %s" % sorted(expect_editor - editor_bound)
    )
    assert "outline_current" in outline_bound, "outline 场景缺少 outline_current 绑定"

    # 动态：真实装配后模型侧确实看得见
    _fresh_registry()
    editor_visible = set(_model_visible_tools(monkeypatch, CANONICAL_MESSAGES["editor"]))
    outline_visible = set(_model_visible_tools(monkeypatch, CANONICAL_MESSAGES["outline"]))
    print("\n[editor 话术可见] %s" % sorted(editor_visible))
    print("[outline 话术可见] %s" % sorted(outline_visible))

    missing = {
        "novels.list": "novels_list" not in editor_visible,
        "chapters.list": "chapters_list" not in editor_visible,
        "chapter.read": "chapter_read" not in editor_visible,
        "characters.list": "characters_list" not in editor_visible,
        "outline.current": "outline_current" not in outline_visible,
    }
    assert not any(missing.values()), f"T-090 工具在相关话术下仍不可见: {missing}"


# ============================================================
# ④ 绑定不得挤掉既有常用读能力
# ============================================================

def test_绑定不得挤掉既有常用读能力(monkeypatch):
    _fresh_registry()
    editor_visible = set(_model_visible_tools(monkeypatch, CANONICAL_MESSAGES["editor"]))
    outline_visible = set(_model_visible_tools(monkeypatch, CANONICAL_MESSAGES["outline"]))
    union = editor_visible | outline_visible

    lost = sorted(n for n in EXISTING_COMMON if n not in union)
    assert lost == [], f"既有常用工具被挤出模型侧: {lost}（新增绑定不得挤掉它们）"
    assert "list_outline_versions" in outline_visible
    assert "read_chapter_content" in editor_visible

    # 每个场景话术下也不得突破单轮上限
    for label, message in CANONICAL_MESSAGES.items():
        got = _model_visible_tools(monkeypatch, message)
        assert 0 < len(got) <= MAX_TOOLS, f"{label} 话术下可见工具数越界: {len(got)}"


# ============================================================
# ⑤ 单轮 16 项上限仍在；全场景话术下被切的只能是低频诊断尾巴
# ============================================================

def test_单轮上限16下被切的只能是最低频的尾巴(monkeypatch):
    """白名单 20 项 > 上限 16 项：全场景话术一次命中全部 20 项，必切 4 项。

    钉的是「切谁」：被切的必须是白名单末位那 4 项低频诊断，绝不能是 T-090 的 5 个
    领域读工具或既有常用工具；且可见集合恰为白名单前 16 项（顺序即优先级）。
    """
    _fresh_registry()
    declared = _declared()
    assert len(declared) == 20, f"白名单条数变了（当前 {len(declared)}），本用例的算术前提需重评"

    visible = _model_visible_tools(monkeypatch, ALL_DOMAIN_MESSAGE)
    print("\n[全场景话术 → 模型侧可见 %d 项]" % len(visible))
    print("  可见: %s" % visible)
    print("  被切: %s" % sorted(set(declared) - set(visible)))

    assert len(visible) <= MAX_TOOLS, f"突破单轮上限: {len(visible)} > {MAX_TOOLS}"
    assert len(visible) == MAX_TOOLS, "全场景话术应把 16 个名额占满（说明上限确实生效）"
    assert set(visible) == set(declared[:MAX_TOOLS]), (
        "全场景话术下可见集合必须恰为白名单前 %d 项（顺序=优先级）: 差异=%s"
        % (MAX_TOOLS, sorted(set(visible) ^ set(declared[:MAX_TOOLS])))
    )
    assert set(declared[MAX_TOOLS:]) == {_norm(n) for n in LOW_PRIORITY_TAIL}, (
        "白名单末位 4 项应是低频诊断类，实际: %s" % declared[MAX_TOOLS:]
    )
    cut = set(declared) - set(visible)
    assert cut == {_norm(n) for n in LOW_PRIORITY_TAIL}, f"被切的不是约定的低频尾巴: {sorted(cut)}"

    # T-090 的 5 个工具与既有常用工具，在「最难」的全场景话术下也必须还在
    for name in T090_TOOLS:
        assert _norm(name) in visible, f"全场景话术下 {name} 被切掉（优先级放错了）"
    for name in EXISTING_COMMON:
        assert name in visible, f"全场景话术下既有工具 {name} 被切掉"
