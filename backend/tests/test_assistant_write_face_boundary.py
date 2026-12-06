"""T-101 写面白名单边界：tool_names 收窄 READ 面之后，写面必须同样受白名单约束。

T-091 的遗留缺口（本文件的存在理由）：
  READ 轮候选源 = effective_tool_names（受 tool_names 约束），
  WRITE 轮候选源 = 模块常量 ASSISTANT_WRITE_TOOL_NAMES（**不看** tool_names）。
于是「传了 tool_names + allow_write=None + preset=workspace-write」这一组合下，模型照样拿到
全套写工具（改动前实测：23 个写工具进模型侧，见 a 条）。孵化档当时安全只因它额外传了
allow_write=False；哪天有人换个组合，写面就漏了。

T-101 的收口口径（决策，见 run_assistant_tool_loop 的 write_tool_names 文档）：
  ① 显式给 write_tool_names ⇒ 写面 = write_tool_names ∩ 注册表 ∩ 档位 ceiling；
  ② 只给 tool_names ⇒ **写面默认空集**（白名单一旦显式给出就是完整边界，不是半张清单）；
  ③ 两个都不给（全局助手 api/ai.py、创作侧 api/agent.py）⇒ 沿用模块常量，逐位不变。

本文件全部走**真实** run_assistant_tool_loop + 真实注册表，planner 是假 LLM，只记录它实收的
tools 数组——不复刻任何筛选逻辑。
"""
import inspect

import pytest

from app.core import agent_tier
from app.core import assistant_tool_loop as atl
from app.core.agent_tool_registry import AgentToolRegistry, initialize_v10_tools

WORKSPACE_WRITE = "workspace-write"
NOVEL_ID = "1781047930980"


def _rebuild_tool_face() -> None:
    """按生产 startup 重建注册表与三档 ceiling（两者都是进程级缓存）。

    agent_tier 的 ceiling 索引在首次派生后会缓存，别的用例 stub 过注册表就会留残留；
    断言真实工具面的用例必须重建，否则断言的是上一支用例的残留物。
    """
    agent_tier.refresh_ceilings(force=True)
    initialize_v10_tools()
    agent_tier.refresh_ceilings(force=True)


def _fn(name: str) -> str:
    """注册表键用点（character.create），模型侧函数名用下划线（character_create）。"""
    return str(name).replace(".", "_")


def _const_fn_names() -> set:
    return {_fn(n) for n in atl.ASSISTANT_WRITE_TOOL_NAMES}


def _tier_allows(tier_name: str, tool_name: str) -> bool:
    """档位 ceiling 判定（键名归一与内核 tier_denied_error 同一套）。"""
    from app.core.agent_tier import AgentTier, is_key_allowed

    tier = AgentTier(tier_name)
    variants = (tool_name, tool_name.replace("_", "."), tool_name.replace(".", "_"))
    return any(is_key_allowed(tier, v) for v in variants)


def _emit(event_type, data):
    async def _gen():
        if False:  # pragma: no cover - 仅用于构造异步生成器
            yield ""
    return _gen()


async def _visible(monkeypatch, *, rebuild=True, **kwargs) -> list:
    """跑真实工具循环（假 planner），返回模型侧实收的工具函数名列表。"""
    if rebuild:
        _rebuild_tool_face()

    import app.core.react_action_parser as rap

    # 单轮 16 项裁剪会按话术决定“谁留在清单里”，对装配结论是噪声：本文件只测装配。
    monkeypatch.setattr(rap, "filter_tools_dynamically",
                        lambda tools, message, max_tools=8: list(tools))
    # 默认 9 面孔会把完整工具面替换成原语，写工具自然不在首层 tools 里；
    # 本文件验证的是传统完整写面 × 白名单，必须固定走该分支。
    monkeypatch.setenv("ASSISTANT_PRIMITIVE_TOOLS", "0")

    seen = []

    async def fake_llm(messages, **kw):
        seen.append([
            ((t or {}).get("function") or {}).get("name")
            for t in (kw.get("tools") or [])
        ])
        return {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"}

    monkeypatch.setattr("app.core.llm_helper.call_llm_structured", fake_llm)

    call = dict(
        user_message="帮我把第一章开头改一下，顺便看下角色设定",
        history_messages=[], novel_id=NOVEL_ID, emit=_emit,
        outcome=atl.AssistantToolOutcome(), provider="deepseek", api_key="k",
        base_url="https://api.test/v1", model="m", allow_web=True,
    )
    call.update(kwargs)
    async for _ in atl.run_assistant_tool_loop(**call):
        pass
    assert seen, "planner 一轮都没被调用（装配阶段就早退），模型侧可见性无从验证"
    return seen[0]


def _expected_face_from_module_constant() -> list:
    """分支③ 的独立重算：模块常量 × 注册表（落在哪个键、用什么名字进模型侧）。

    只做「常量里哪些名字真实存在、以什么函数名出现」这一步，production 的规则源头仍是
    run_assistant_tool_loop；本函数用来把「逐位不变」变成可逐项比对的清单。
    """
    meta = {m["name"]: m for m in AgentToolRegistry.get_all_tools_metadata()}
    write_meta = {m["name"]: m for m in AgentToolRegistry.get_tools_metadata_by_permission("WRITE")}
    out, seen = [], set()
    for name in atl.ASSISTANT_WRITE_TOOL_NAMES:
        m = (
            write_meta.get(name)
            or meta.get(name)
            or meta.get(name.replace(".", "_"))
            or meta.get(name.replace("_", "."))
        )
        if not m:
            continue
        fn_name = m["name"].replace(".", "_")
        if fn_name in seen:
            continue
        seen.add(fn_name)
        out.append(fn_name)
    return out


def _evidence(capsys) -> None:
    """把缓冲里的抓取结果重新打到 stdout：验收命令（含 -s 与不带 -s）都能直接看到证据。"""
    out = capsys.readouterr().out
    if out.strip():
        print(out.strip())


# ============================================================
# a) 传 tool_names、不传 write_tool_names、allow_write=None、preset=workspace-write
# ============================================================

async def test_a_传白名单未传写白名单_模型侧没有任何写工具(monkeypatch, capsys):
    """口径② 的验收命题：白名单显式给出后，没写进白名单的写工具**一个都不出现**。

    这正是 T-091 漏掉的组合（改动前 HEAD 这里会出现 23 个写工具）。
    """
    monkeypatch.setattr(atl, "assistant_permission_mode", lambda: WORKSPACE_WRITE)
    visible = await _visible(
        monkeypatch,
        tool_names=["web_search", "query_characters"],
        allow_write=None,   # 关键：不显式关写，走的是“preset 允许写”的旧推导
    )
    write_face = [n for n in visible if n in _const_fn_names()]
    print("\n[T-101 a] 模型侧 tools: %s" % visible)
    print("[T-101 a] 其中的写工具: %s（应为空）" % write_face)
    _evidence(capsys)

    assert write_face == [], (
        "白名单显式给出但写面没有跟着收窄：模型侧仍拿到写工具 %s" % write_face
    )
    assert set(visible) == {"web_search", "query_characters"}, (
        "模型侧出现白名单之外的工具（白名单不是边界）: %s" % sorted(visible)
    )


# ============================================================
# b) 显式给写白名单：只有那个写工具出现
# ============================================================

async def test_b_显式写白名单只放出被点名的写工具(monkeypatch, capsys):
    monkeypatch.setattr(atl, "assistant_permission_mode", lambda: WORKSPACE_WRITE)
    visible = await _visible(
        monkeypatch,
        tool_names=["web_search", "query_characters"],
        write_tool_names=["character.create"],
        allow_write=None,
    )
    print("\n[T-101 b] 写白名单=[character.create] 时模型侧 tools: %s" % visible)
    _evidence(capsys)

    assert "character_create" in visible, "写白名单里点名的写工具没有出现"
    others = sorted(n for n in visible if n in _const_fn_names() and n != "character_create")
    assert others == [], "写白名单之外的写工具仍被装配: %s" % others
    assert set(visible) == {"web_search", "query_characters", "character_create"}, sorted(visible)


# ============================================================
# c) 两个都不传：写面与改动前逐项（含顺序）相同
# ============================================================

async def test_c_两个都不传_写面逐项与改动前相同(monkeypatch, capsys):
    """分支③ 的零变化证据：逐个工具名比对，不是只比数量。

    「改动前」= 模块常量 × 注册表（独立重算）；再用第二条入口
    （write_tool_names=模块常量本身）复核同一结果——两条路走出来一样，说明分支③ 没被改义。
    """
    visible = await _visible(monkeypatch, allow_write=True)
    face = [n for n in visible if n in _const_fn_names()]
    expected = _expected_face_from_module_constant()

    print("\n[T-101 c] 两者都不传时的写面（%d 项，逐项）:" % len(face))
    for n in face:
        print("    " + n)
    print("[T-101 c] 与模块常量×注册表逐项相同:", face == expected)
    _evidence(capsys)

    assert face == expected, (
        "不传任何白名单时写面发生了变化（既有调用方行为被改）：\n实际 %s\n期望 %s"
        % (face, expected)
    )

    via_constant = await _visible(
        monkeypatch, allow_write=True,
        write_tool_names=list(atl.ASSISTANT_WRITE_TOOL_NAMES),
    )
    face_via_constant = [n for n in via_constant if n in _const_fn_names()]
    assert face_via_constant == face, (
        "「不传」与「显式传模块常量」在 global 档走了两条不同结果: %s vs %s"
        % (face_via_constant, face)
    )


# ============================================================
# d) 档位 ceiling 仍然生效
# ============================================================

async def test_d_写白名单里档位ceiling外的工具不出现(monkeypatch, capsys):
    """写白名单 = write_tool_names ∩ 注册表 ∩ 档位 ceiling：三者取交集，缺一不可。

    反例不写死工具名：先从**真实全局写面**里取一个 creative 档允许的、一个不允许的，
    前提不成立（某个方向为空）直接红，避免用例悄悄失去反例。
    """
    monkeypatch.setattr(atl, "assistant_permission_mode", lambda: WORKSPACE_WRITE)
    base = await _visible(monkeypatch, allow_write=True)
    base_face = [n for n in base if n in _const_fn_names()]

    permitted = [n for n in base_face if _tier_allows("creative", n)]
    denied = [n for n in base_face if not _tier_allows("creative", n)]
    assert permitted, "creative 档 ceiling 内没有可用的写工具，本用例的正例失效"
    assert denied, "creative 档 ceiling 内没有反例写工具，本用例失去反例（需换档/换工具）"
    pick_ok, pick_no = permitted[0], denied[0]

    visible = await _visible(
        monkeypatch,
        tool_names=["web_search"],
        write_tool_names=[pick_ok, pick_no],
        allow_write=None,
        tier="creative",
    )
    print("\n[T-101 d] tier=creative 写白名单=[%s(ceiling 内), %s(ceiling 外)]" % (pick_ok, pick_no))
    print("[T-101 d] 模型侧 tools: %s" % visible)
    _evidence(capsys)

    assert pick_ok in visible, "ceiling 内的写工具被误杀: %s" % pick_ok
    assert pick_no not in visible, (
        "ceiling 外的写工具进了模型侧（三者交集少了‘档位 ceiling’这一项）: %s" % pick_no
    )


# ============================================================
# e) 棘轮：写面取值必须经过 write_tool_names 分支
# ============================================================

def test_e_棘轮_写面取值必须经过write_tool_names分支():
    """源码级棘轮：写面不能被直接赋成模块常量（T-091 的缺口形态）。

    T-090/T-091 两次缺口的共同形态是**静默**：装配段照旧跑，只是白名单不再是边界，
    没有任何报错。因此这里钉的是「取值点的结构」而不是行为——行为用例（a/c）覆盖不到的
    是“将来有人把分支顺序调换或加一条旁路”，本用例能立刻红。
    """
    params = inspect.signature(atl.run_assistant_tool_loop).parameters
    assert "write_tool_names" in params, "写面收窄入参被删：写面重新变回不受约束的模块常量"
    assert params["write_tool_names"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["write_tool_names"].default is None, "默认值必须是 None（不传 ⇒ 行为逐位不变）"

    flat = " ".join(inspect.getsource(atl.run_assistant_tool_loop).split())
    i_allow = flat.index("if not allow_write: effective_write_tool_names")
    i_write = flat.index("elif write_tool_names is not None:")
    i_read = flat.index("elif tool_names is not None: effective_write_tool_names = []")
    i_else = flat.index("else: effective_write_tool_names = list(ASSISTANT_WRITE_TOOL_NAMES)")
    assert i_allow < i_write < i_read < i_else, (
        "写面分支顺序被改：硬只读 / 写白名单 / READ 白名单 / 模块常量 的优先级必须逐级下降"
    )

    assert "effective_write_tool_names = _narrow_write_names_by_tier(write_tool_names, tier)" in flat, (
        "写白名单没有经过档位 ceiling 收窄（三者交集少了ceiling）"
    )
    assert flat.count("= list(ASSISTANT_WRITE_TOOL_NAMES)") == 1, (
        "模块常量在写面取值点出现了不止一次（可能是新增旁路）"
    )
    assert "list(ASSISTANT_WRITE_TOOL_NAMES) if allow_write else []" not in flat, (
        "旧写法回归：写面直接取模块常量，白名单又只管 READ 面"
    )


# ============================================================
# f) 硬只读压过显式写白名单（allow_write=False 是最高优先级）
# ============================================================

async def test_f_allow_write为False时显式写白名单也不生效(monkeypatch, capsys):
    monkeypatch.setattr(atl, "assistant_permission_mode", lambda: WORKSPACE_WRITE)
    visible = await _visible(
        monkeypatch,
        tool_names=["web_search"],
        write_tool_names=["character.create"],
        allow_write=False,
    )
    print("\n[T-101 f] allow_write=False + 写白名单[character.create] 模型侧 tools: %s" % visible)
    _evidence(capsys)
    assert set(visible) == {"web_search"}, (
        "硬只读被写白名单翻案（allow_write=False 必须压过一切写名单）: %s" % sorted(visible)
    )


# ============================================================
# g) 只给写白名单时，MCP 写侧 MCP 工具同样只能取本白名单
# ============================================================

async def test_g_只给写白名单时MCP写级工具同样收窄(monkeypatch, capsys):
    """写面边界对「动态装配的外部 MCP 工具」同样成立。

    外部 MCP 工具的名字不可能预先写进 ASSISTANT_WRITE_TOOL_NAMES，只能靠白名单表达；
    若装配段不看写白名单，这里就会出现一个「显式白名单之外」的写入口。
    """
    monkeypatch.setattr(atl, "assistant_permission_mode", lambda: WORKSPACE_WRITE)
    _rebuild_tool_face()
    ext = {
        "name": "mysrv.write_note", "description": "外部 MCP 服务器写入能力",
        "category": "mcp", "server_name": "mysrv", "permission_level": "WRITE",
        "parameters": {"type": "object", "properties": {}},
    }
    real_meta = list(AgentToolRegistry.get_all_tools_metadata())
    monkeypatch.setattr(
        AgentToolRegistry, "get_all_tools_metadata",
        classmethod(lambda cls: real_meta + [dict(ext)]),
    )

    visible = await _visible(
        monkeypatch, rebuild=False,
        write_tool_names=["character.create"],
        allow_write=None,
    )
    print("\n[T-101 g] 写白名单=[character.create] 时模型侧是否含外部 MCP 写工具 mysrv_write_note: %s"
          % ("mysrv_write_note" in visible))
    _evidence(capsys)

    assert "character_create" in visible, "写白名单里的写工具没装配（收窄不该把手写名单也清空）"
    assert "mysrv_write_note" not in visible, (
        "外部 MCP 写级工具绕过 write_tool_names 进了模型侧（写侧白名单后门）"
    )
