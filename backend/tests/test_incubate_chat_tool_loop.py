"""孵化 AI 对话（action=chat）：入口只走内核 + 只读子集本身的门禁语义。

T-310 重写说明：这个文件原来钉的是「孵化工具循环开关=1 走 Python 只读工具循环 /
=0 走 web_search 预取 + 单轮 call_llm」。T-297 把助手引擎收敛成只剩 dsh 之后，
**那两条路径都不存在了**（chat 整轮交给内核），开关与它驱动的循环实现也随本刀删除。
所以判据换成下面五条（强度不降：入口仍必须证明「把这一轮交给了谁、带了哪个档位」，
失败仍是「502 + 中性文案 + 不回落」）：

  ① chat 入口整轮只交内核一次：run_assistant_task 恰好一次，Python 侧工具循环一次都不建；
  ② 内核收到的档位是本入口登记值 incubation（不是 global，也不来自请求体）；
  ③ 白名单每一把工具在真实注册表里 permission_level == "READ"，且与
     agent_tier.READ_ONLY_RETRIEVAL_TOOL_KEYS 同源；清单逐项打印；
  ④ 白名单外工具（WRITE 级 / 档 ceiling 外 / 同档但不在本次白名单）一律被门禁拒，
     且真实执行从未发生（execute_tool 没被调用）——这条现在直接驱动只读子集本身；
  ⑤ 内核失败（失败状态 / 空文本）⇒ 502 + 中性文案，且**没有**单轮 call_llm 回退；
     循环内的工具报错仍然折叠回灌给模型，不让这一轮循环中断。
"""
import functools
import inspect
import json

import pytest
from fastapi import HTTPException

from app.core import assistant_tool_loop as atl
from app.core import dsh_bridge
from app.core import incubate_tool_subset as subset
from app.core.agent_tool_registry import AgentToolRegistry, initialize_v10_tools

LOOP_EVIDENCE_MARK = "工具检索结果"


def _refresh_tier_caches() -> None:
    """按生产 startup 全量注册重建三档 ceiling（注册表索引与 ceiling 都是进程级缓存）。

    本文件靠前的用例会把注册表 stub 成 5 个工具（stub_registry），那之后
    agent_tier._INDEX_CACHE / _TIER_KEY_CACHE 里只剩桩工具派生的档位；
    monkeypatch 只还原注册表本身，不会还原这两个缓存。因此凡是断言「真实注册表 /
    真实 ceiling」的用例，必须先把缓存重建回来，否则断言的是上一支用例的残留物。
    与 tests/test_agent_tier_registry_alignment.py 的 aligned_face fixture 同一手法。
    """
    from app.core import agent_tier

    agent_tier.refresh_ceilings(force=True)


# ============================================================
# 桩：注册表（真实 READ/WRITE 标注 + 真实执行记录）+ 两条 LLM 通道
# ============================================================

_STUB_TOOLS = {
    # 白名单内（READ，语义只读）
    "web_search": {"permission_level": "READ", "category": "search",
                   "parameters": {"type": "object", "properties": {"query": {"type": "string"}},
                                  "required": ["query"]}},
    "query_characters": {"permission_level": "READ", "category": "narrative",
                         "parameters": {"type": "object", "properties": {"novel_id": {"type": "string"}}}},
    # 白名单外但同档 ceiling 内（标 READ 却不只读，或语义为产出）
    "review_chapter": {"permission_level": "READ", "category": "editing",
                       "parameters": {"type": "object", "properties": {"chapter_id": {"type": "string"}}}},
    # 白名单外的 WRITE 级工具
    "save_chapter_content": {"permission_level": "WRITE", "category": "editing",
                             "parameters": {"type": "object", "properties": {"content": {"type": "string"}}}},
    # 白名单外 + 档 ceiling 之外（标 READ 实为删除）
    "delete_novel": {"permission_level": "READ", "category": "narrative",
                     "parameters": {"type": "object", "properties": {"novel_id": {"type": "string"}}}},
}


@pytest.fixture
def stub_registry(monkeypatch):
    """换成 5 个桩工具：记录每一次真实执行（= 副作用证据）。"""
    executed = []

    meta = [
        {"name": name, "description": name, "category": spec["category"],
         "parameters": spec["parameters"], "permission_level": spec["permission_level"]}
        for name, spec in _STUB_TOOLS.items()
    ]
    read_only = {n for n, s in _STUB_TOOLS.items() if s["permission_level"] == "READ"}
    monkeypatch.setattr(AgentToolRegistry, "get_all_tools_metadata", classmethod(lambda cls: meta))
    monkeypatch.setattr(AgentToolRegistry, "get_read_only_tool_names", classmethod(lambda cls: set(read_only)))
    monkeypatch.setattr(AgentToolRegistry, "get_tools_metadata_by_permission",
                        classmethod(lambda cls, level="READ": [m for m in meta if m["permission_level"] == level]))
    monkeypatch.setattr(AgentToolRegistry, "_registry", {
        n: {"name": n, "category": s["category"], "permission_level": s["permission_level"],
            "schema": s["parameters"]}
        for n, s in _STUB_TOOLS.items()
    })

    async def fake_execute(cls, name, arguments, preview_mode=False):
        executed.append((name, dict(arguments or {})))
        if name == "web_search":
            return {"success": True, "data": [
                {"title": "圣墟", "url": "https://example.com/shengxu", "snippet": "高武经典"},
            ]}
        return {"success": True, "data": {"ok": True}}

    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(fake_execute))
    yield executed
    _refresh_tier_caches()


def _tc(name, **args):
    return {"id": f"call_{name}", "name": name, "arguments": args or {"q": "x"}}


@pytest.fixture
def planner(monkeypatch):
    """call_llm_structured（工具循环的 planner）按脚本逐轮返回，并记录每轮看到的工具名。"""
    rounds = []
    calls = []

    async def fake_llm(messages, **kwargs):
        calls.append({
            "tools": [((t or {}).get("function") or {}).get("name") for t in (kwargs.get("tools") or [])],
            "messages": "\n".join(str(m.get("content") or "") for m in messages),
        })
        return rounds[min(len(calls) - 1, len(rounds) - 1)]

    monkeypatch.setattr("app.core.llm_helper.call_llm_structured", fake_llm)
    return {"rounds": rounds, "calls": calls}


@pytest.fixture
def kernel(monkeypatch):
    """T-310：chat 入口**唯一的分流目标**（dsh_bridge.run_assistant_task）换成假件。

    只替换这一个函数：判的是「这一轮交给了谁、带了哪个档位」，不是内核内部的闸门/路由。
    """
    calls = []
    state = {"text": "这是主编回复。", "result": None}

    async def fake_run(prompt, **kwargs):
        calls.append({"prompt": prompt, **kwargs})
        if state["result"] is not None:
            return state["result"]
        return dsh_bridge.DshResult(
            ok=True, status=dsh_bridge.STATUS_OK, text=state["text"], exit_code=0, elapsed_s=0.01
        )

    monkeypatch.setattr(dsh_bridge, "run_assistant_task", fake_run)
    return {"calls": calls, "state": state}


@pytest.fixture
def no_single_round(monkeypatch):
    """单轮 call_llm 已无入口：真被调用就红（下刀不许悄悄把回退加回来）。"""
    async def _bomb(messages, **kwargs):
        raise AssertionError("chat 已只剩内核一条路，单轮 call_llm 不该被调用")

    monkeypatch.setattr("app.api.incubate._call_llm_active", _bomb)
    return True



def _chat_request(**overrides):
    from app.api.incubate import AssistantRequest

    # T-364：web_search 恢复三态语义，缺省必须是 None（自判）。默认写 True 会让
    # 「自判」档被当成「强制」，还让每条用例都去真的联网检索一次。
    payload = dict(stage="source", content="帮我看看高武题材在榜趋势", action="chat",
                   web_search=None, novel_id="", model_id="")
    payload.update(overrides)
    return AssistantRequest(**payload)


def _fail_if_built(monkeypatch):
    """chat 入口不许再建 Python 侧工具循环（它已随引擎枚举一起删除）。"""
    built = []

    def build(tool_names):
        built.append(list(tool_names))
        raise AssertionError("chat 入口已只剩内核一条路，绝不允许创建 Python 工具循环")

    monkeypatch.setattr(subset, "build_readonly_tool_loop", build)
    return built


async def _drive_loop(tool_names, script, *, tier="incubation", planner=None):
    """直接驱动只读子集（不经过 chat 入口），返回 (events, outcome)。

    chat 入口已只剩内核，但子集本身的门禁/白名单/折叠语义仍是活代码（内核工具面走
    同一张注册表），所以这部分判据保留，只换驱动方式。
    """
    from app.core.assistant_tool_loop import AssistantToolOutcome
    from tests.llm.test_assistant_tool_loop import _make_emit

    if planner is not None:
        planner["rounds"][:] = list(script)
        planner["calls"].clear()
    events, outcome = [], AssistantToolOutcome()
    async for _ in subset.build_readonly_tool_loop(tool_names)(
        user_message="查一下角色", history_messages=[], novel_id="1",
        emit=_make_emit(events), outcome=outcome,
        provider="deepseek", api_key="k", base_url="https://api.test/v1", model="m",
        max_rounds=3, tier=tier,
    ):
        pass
    return events, outcome



# ============================================================
# ① chat 入口整轮只交内核一次（旧单轮 / 旧工具循环都不存在了）
# ============================================================

@pytest.mark.asyncio
async def test_chat入口整轮只交内核一次(monkeypatch, stub_registry, kernel, no_single_round):
    built = _fail_if_built(monkeypatch)

    from app.api.incubate import assistant

    data = await assistant(_chat_request())

    assert len(kernel["calls"]) == 1, "chat 必须整轮交给内核（且只交一次）"
    assert built == [], "Python 侧工具循环已删除，绝不允许再被创建"
    assert stub_registry == [], "入口不再预取 web_search（检索由内核在工具面里发起）"
    # 响应形状逐键不变，只是 engine 现在如实是 dsh
    assert data["code"] == 0 and data["message"] == "success"
    assert set(data["data"]) == {"reply", "action", "engine"}
    assert data["data"]["action"] == "chat"
    assert data["data"]["reply"] == "这是主编回复。"
    assert data["data"]["engine"] == "dsh"


# ============================================================
# ② 档位随本轮进内核：只由入口名决定，不读请求体
# ============================================================

@pytest.mark.asyncio
async def test_chat入口把本入口档位incubation交给内核(
    monkeypatch, stub_registry, kernel, no_single_round
):
    from app.api.incubate import assistant

    data = await assistant(_chat_request())

    call = kernel["calls"][0]
    assert call["tier"] == "incubation", "档位只由入口名决定（INCUBATE_ENTRY → incubation）"
    assert call["timeout_s"] <= 120.0, "超时不得越过前端 aiClient 的 300s"
    # 上下文只做形状转换：用户这句话原样进摊平后的 prompt
    assert "帮我看看高武题材在榜趋势" in call["prompt"]
    assert data["data"]["engine"] == "dsh"


@pytest.mark.asyncio
async def test_chat的web_search三态只改prompt不改路径(
    monkeypatch, stub_registry, kernel, no_single_round
):
    """T-364：三态（自判 / 强制 / 关）都只有内核一条路，差别只在进内核的 prompt。

    检索本体在本文件的姊妹文件（test_incubate_web_search_t364.py）里单独测；
    这里只钉「三态怎么落到 prompt 上」——强制注入来源块、关闭注入禁用指令、自判两样都不加。
    """
    from app.api import incubate as inc
    from app.api.incubate import assistant

    async def fake_evidence(query: str) -> str:
        assert query.strip(), "强制档必须拿用户这句话去检索"
        return "\n\n【联网检索结果】强制档证据块"

    monkeypatch.setattr(inc, "_forced_web_evidence", fake_evidence)

    off = await assistant(_chat_request(web_search=False))
    on = await assistant(_chat_request(web_search=True))
    auto = await assistant(_chat_request(web_search=None))

    assert len(kernel["calls"]) == 3, "三态都只有一条路径：内核"
    assert stub_registry == [], "任何取值下入口都不自己执行工具"
    assert off["data"]["action"] == on["data"]["action"] == auto["data"]["action"] == "chat"
    assert off["data"]["engine"] == on["data"]["engine"] == auto["data"]["engine"] == "dsh"

    p_off, p_on, p_auto = (c["prompt"] for c in kernel["calls"])
    assert "【联网检索结果】" in p_on, "强制档必须把检索来源带进 prompt"
    assert "【本轮联网已关闭】" in p_off, "关闭档必须带一条禁用联网的指令"
    assert "【联网检索结果】" not in p_off
    assert "【联网检索结果】" not in p_auto and "【本轮联网已关闭】" not in p_auto, (
        "自判档一个字都不加：检索交给内核工具面按需发起"
    )


# ============================================================
# ③ 白名单正确性（真实注册表）
# ============================================================

def test_只读白名单全部为READ并逐项打印():
    _refresh_tier_caches()
    initialize_v10_tools()
    meta = {m["name"]: str(m.get("permission_level") or "READ").upper()
            for m in AgentToolRegistry.get_all_tools_metadata()}
    names, dropped = subset.resolve_readonly_tool_names()

    print("\n最终只读白名单（permission_level 取自 AgentToolRegistry 真实注册结果）：")
    for name in names:
        print("  %-28s %s" % (name, meta[name]))
    for name, why in dropped:
        print("  [剔除] %-24s %s" % (name, why))

    assert names, "白名单不能为空"
    non_read = [(n, meta[n]) for n in names if meta.get(n) != "READ"]
    assert non_read == [], f"白名单混入非 READ 工具: {non_read}"
    assert set(names) == set(subset.INCUBATE_READONLY_TOOL_NAMES), "白名单与声明不一致（注册表缺失即须显式可见）"
    assert not (set(names) & set(subset.INCUBATE_TOOLS_EXCLUDED)), "已显式排除的键不得出现在白名单里"


def test_白名单与孵化档ceiling同源():
    """孵化白名单必须整体落在「两档共有的只读检索面」里，且逐项过孵化档 ceiling。

    口径修正（T-013g）：READ_ONLY_RETRIEVAL_TOOL_KEYS 自 T-013e 起是**两档共有的
    只读检索面**（70 项），T-013f 又把「仅孵化」键从共有面划走，于是孵化对话白名单
    （20 项）＝ 共有面里的 18 项 ＋ 仅孵化的只读 2 项（query_methodology /
    query_learning_method_cards）。旧断言「两者相等」把这个「子集＋域专属」关系
    错钉成「相等」，扩面后必然假红；现在钉的是更具体的事实，任何一条破了都红：
      ① 20 项 ⊆ 共有检索面 ∪ 仅孵化的只读工具（无第三种来源），且差异面逐项点名；
      ② 20 项**逐个** is_key_allowed(INCUBATION, key) —— 看得见的工具不会被门禁拒；
      ③ 20 项在真实注册表里全为 READ，且不含任何仅创作 / 危险键（T-013f 的分域边界）；
      ④ 白名单与 INCUBATE_READONLY_TOOL_NAMES 声明同集；若将来 agent_tier 侧再存
         一份同名常量，则强制两侧同名同集（自动收紧）。
    """
    # 先按生产注册重建 ceiling（进程级缓存），**再**取惰性常量：
    # READ_ONLY_RETRIEVAL_TOOL_KEYS 是 agent_tier.__getattr__ 现算的（取值来自
    # registry_tool_index 缓存），先取后刷会拿到上一支用例桩注册表时的旧值。
    _refresh_tier_caches()

    from app.core import agent_tier
    from app.core.agent_tier import (
        AgentTier,
        CREATIVE_ONLY_TOOL_KEYS,
        INCUBATION_ONLY_TOOL_KEYS,
        READ_ONLY_RETRIEVAL_TOOL_KEYS,
        SUBTIER_DENY_TOOLS,
        is_key_allowed,
        registry_tool_index,
    )

    names, dropped = subset.resolve_readonly_tool_names()

    declared = set(subset.INCUBATE_READONLY_TOOL_NAMES)
    assert set(names) == declared, (
        "解析结果与声明不一致（注册表缺项或 ceiling 收窄须显式可见）: 声明-%s 解析=%s 剔除=%s"
        % (sorted(declared - set(names)), sorted(declared), dropped)
    )
    index = registry_tool_index()
    non_read = sorted(n for n in declared if index.get(n) != "READ")
    assert non_read == [], f"白名单混入非 READ 工具（注册表真源）: {non_read}"
    # 只读面 = 两档共有检索面（face）∪ 仅孵化的只读工具（INCUBATION_ONLY 里的 READ 键）
    face = set(READ_ONLY_RETRIEVAL_TOOL_KEYS)
    incubation_only_reads = {
        k for k in INCUBATION_ONLY_TOOL_KEYS if index.get(k, "").upper() == "READ"
    }
    outside = sorted(declared - face - incubation_only_reads)
    assert outside == [], f"孵化白名单里有既非共有检索面、也非仅孵化只读的工具: {outside}"
    # 差异面逐项钉住（T-013f 把「仅孵化」键从共有面划走，两者不再是同一集合）
    assert sorted(declared - face) == ["query_learning_method_cards", "query_methodology"], (
        "孵化白名单里超出共有检索面的键发生了变化（须显式评审）: %s" % sorted(declared - face)
    )
    # 创作域键 / 危险键绝不许混进孵化白名单（这正是 T-013f 判定 review_chapter 等归创作的原因）
    leaked_creative = sorted(declared & (set(CREATIVE_ONLY_TOOL_KEYS) | set(SUBTIER_DENY_TOOLS)))
    assert leaked_creative == [], f"仅创作/危险工具混进孵化白名单: {leaked_creative}"
    out_of_ceiling = sorted(n for n in declared if not is_key_allowed(AgentTier.INCUBATION, n))
    assert out_of_ceiling == [], f"白名单里出现 incubation 档将拒绝的工具: {out_of_ceiling}"
    # 白名单不得包含本模块已显式排除（伪只读 / 产出 / 破坏性）的键
    leaked = sorted(declared & set(subset.INCUBATE_TOOLS_EXCLUDED))
    assert leaked == [], f"已显式排除的键混进白名单: {leaked}"
    # 同源：agent_tier 若也声明了同名常量，必须与孵化白名单逐项相同（否则先红）
    twin = getattr(agent_tier, "INCUBATE_READONLY_TOOL_NAMES", None)
    if twin is not None:
        assert set(twin) == declared, f"agent_tier 与 incubate 侧白名单不同源: {sorted(set(twin) ^ declared)}"


def test_收窄走正规入参而非函数副本():
    """T-013d2 棘轮：收窄只能是入参，函数副本/全局改写手法必须彻底消失。

    旧副本手法的静默失效面：assistant_tool_loop.py 内部一改名（常量改叫别的、
    或改为读别的符号），副本会**照旧工作却不生效** → 孵化 AI 悄悄拿回全部工具，
    没有任何报错。这是权限静默降级。这里把「入参」这件事钉死两层：
      ① 绑定的调用器确实是 run_assistant_tool_loop + tool_names/allow_write 两个关键字；
      ② 本模块源码里不得再出现 FunctionType / __globals__（副本手法已删除）。
    """
    origin_names = list(atl.ASSISTANT_TOOL_NAMES)
    origin_write = list(atl.ASSISTANT_WRITE_TOOL_NAMES)

    loop = subset.build_readonly_tool_loop(["web_search"])

    assert isinstance(loop, functools.partial), "收窄必须是入参绑定，不是函数副本"
    assert loop.func is atl.run_assistant_tool_loop, "必须直接调用真实工具循环（不复制函数对象）"
    assert loop.keywords["tool_names"] == ["web_search"]
    assert loop.keywords["allow_write"] is False
    # 关键：被保护的模块常量一律没被改写（并发请求互不干扰）
    assert atl.ASSISTANT_TOOL_NAMES == origin_names
    assert atl.ASSISTANT_WRITE_TOOL_NAMES == origin_write
    source = inspect.getsource(subset)
    assert "FunctionType" not in source, "副本手法必须彻底删除"
    assert "__globals__" not in source, "禁止再靠改写模块全局收窄工具面"


# ============================================================
# ④ 白名单外工具被拒 + 无副作用
# ============================================================

@pytest.mark.asyncio
@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name,fn_name", [
    ("review_chapter", "review_chapter"),        # 标 READ 但语义为产出，档外
    ("save_chapter_content", "save_chapter_content"),  # WRITE 级
    ("delete_novel", "delete_novel"),            # 标 READ 实为删除，且档外
])
async def test_白名单外工具被门禁拒且无副作用(
    monkeypatch, stub_registry, planner, tool_name, fn_name,
):
    """档位门禁本身：拒发生在执行之前，且拒绝结论回灌给模型换路子。"""
    events, outcome = await _drive_loop(
        ["web_search", "query_characters"],
        [
            {"content": "", "tool_calls": [_tc(fn_name, q="x")], "finish_reason": "tool_calls"},
            {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
        ],
        tier="incubation",
        planner=planner,
    )

    # ① 无副作用：注册表一次都没被执行（被拒发生在任何执行/预览/审计之前）
    assert stub_registry == [], f"{tool_name} 被拒后绝不允许真实执行（副作用）"
    # ② 拒绝链路完整：拒绝结论回灌给模型（下一轮折叠汇总里点名）
    assert len(planner["calls"]) >= 2, f"{tool_name} 被拒后循环未继续给模型一次改路子的机会"
    assert "门禁拒绝" in planner["calls"][-1]["messages"], planner["calls"][-1]["messages"][-400:]
    # ③ 拒绝确实来自**孵化档门禁**（结构化 tier_denied，恰好 1 条）
    denials = [d for (t, d) in events if t == "tool_result" and d.get("error_code") == "tier_denied"]
    assert len(denials) == 1, f"缺少结构化 tier_denied（恰好 1 条）: {events}"
    assert denials[0].get("tool") == tool_name, denials[0]
    assert (denials[0].get("data") or {}).get("tier") == "incubation", denials[0]
    assert (denials[0].get("data") or {}).get("tool") == tool_name, denials[0]
    # ④ 执行链路从未开始：连 tool_start 都不该发（tool_start 只在确认门之后）
    assert "tool_start" not in [t for (t, _d) in events], f"{tool_name} 被拒却进入了执行链路"
    assert outcome.tool_calls_executed == 0



@pytest.mark.asyncio
async def test_只读子集在白名单层生效_global档对照(monkeypatch, stub_registry, planner):
    """白名单收窄本身（不依赖档位）：同一 READ 工具，进子集就执行、不进子集就被拒。"""
    from app.core.assistant_tool_loop import AssistantToolOutcome
    from tests.llm.test_assistant_tool_loop import _make_emit

    async def run(tool_names, fn_name):
        planner["rounds"][:] = [
            {"content": "", "tool_calls": [_tc(fn_name, novel_id="1")], "finish_reason": "tool_calls"},
            {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
        ]
        planner["calls"].clear()
        events, outcome = [], AssistantToolOutcome()
        async for _ in subset.build_readonly_tool_loop(tool_names)(
            user_message="查一下角色", history_messages=[], novel_id="1",
            emit=_make_emit(events), outcome=outcome,
            provider="deepseek", api_key="k", base_url="https://api.test/v1", model="m",
            max_rounds=2,  # 不传 tier = global：挡下它只能是本次白名单，而不是档位
        ):
            pass
        return outcome

    executed_inside = await run(["web_search", "query_characters"], "query_characters")
    assert executed_inside.tool_calls_executed == 1
    assert [n for n, _ in stub_registry] == ["query_characters"]

    stub_registry.clear()
    executed_outside = await run(["web_search"], "query_characters")
    assert executed_outside.tool_calls_executed == 0
    assert stub_registry == [], "白名单外的工具绝不允许真实执行"
    assert "不在白名单" in planner["calls"][-1]["messages"], planner["calls"][-1]["messages"][-300:]


# ============================================================
# ⑤ 失败语义：内核失败 ⇒ 502 + 中性文案，没有单轮回退
# ============================================================

@pytest.mark.asyncio
async def test_内核失败返回502中性文案(monkeypatch, stub_registry, kernel):
    kernel["state"]["result"] = dsh_bridge.DshResult(
        ok=False, status=dsh_bridge.STATUS_CAPABILITY_GAP, text="",
        exit_code=None, reason="假机：工具面白名单未接通",
    )

    from app.api.incubate import assistant

    with pytest.raises(HTTPException) as exc:
        await assistant(_chat_request())

    assert exc.value.status_code == 502
    detail = str(exc.value.detail)
    # 界面文案纪律：中性人话，不回显开关名 / 状态码 / 端点名 / 内部原因
    for leak in ("capability_gap", "dsh", "ASSISTANT_ENGINE", "profile", "假机", "reason"):
        assert leak not in detail, "面向用户的 detail 不得回显内部标识：" + leak
    assert "请稍后再试" in detail


@pytest.mark.asyncio
async def test_内核空文本也算失败且同样502(monkeypatch, stub_registry, kernel, no_single_round):
    """进程成功退出但没正文：内核不报错，入口不能把它当成一句空回复。"""
    kernel["state"]["result"] = dsh_bridge.DshResult(
        ok=True, status=dsh_bridge.STATUS_OK, text="   \n ", exit_code=0
    )

    from app.api.incubate import assistant

    with pytest.raises(HTTPException) as exc:
        await assistant(_chat_request(web_search=False))

    assert exc.value.status_code == 502
    assert "请稍后再试" in str(exc.value.detail)


@pytest.mark.asyncio
async def test_工具报错不让整轮对话失败(monkeypatch, stub_registry, planner):
    """工具执行抛异常 ⇒ 折叠成结构化失败回灌模型，循环继续（不抛到入口）。"""

    async def boom(cls, name, arguments, preview_mode=False):
        raise RuntimeError("模拟 query_characters 后端 500")

    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(boom))

    events, outcome = await _drive_loop(
        ["web_search", "query_characters"],
        [
            {"content": "", "tool_calls": [_tc("query_characters", novel_id="1")], "finish_reason": "tool_calls"},
            {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
        ],
        tier="incubation",
        planner=planner,
    )

    # 报错被折叠回灌：循环没在第 1 轮就死掉，模型拿到失败说明后还有一轮规划机会
    assert len(planner["calls"]) >= 2, "工具报错后循环未继续，模型拿不到失败原因"
    assert "执行失败" in planner["calls"][-1]["messages"], planner["calls"][-1]["messages"][-400:]
    assert "模拟 query_characters 后端 500" in planner["calls"][-1]["messages"]
    assert outcome is not None

# ============================================================
# ⑥ T-013d2：收窄入参（tool_names / allow_write）+ 签名棘轮
# ============================================================

def test_签名棘轮_工具循环必须暴露tool_names与allow_write():
    """签名棘轮：两个收窄入参一旦被删，孵化对话立刻变成「全工具面」而无人知晓。

    副本手法失效是静默的（副本照旧跑，只是收窄不生效）；入参失效是响的
    （TypeError + 本用例红）。默认值必须仍是 None，否则既有调用方（api/ai.py）
    的工具面会被悄悄改动。
    """
    params = inspect.signature(atl.run_assistant_tool_loop).parameters
    for name in ("tool_names", "allow_write"):
        assert name in params, (
            "run_assistant_tool_loop 缺少收窄入参 %r：副本已删，缺它即权限静默降级" % name
        )
        assert params[name].kind is inspect.Parameter.KEYWORD_ONLY, f"{name} 必须是关键字参数"
        assert params[name].default is None, f"{name} 默认值必须是 None（既有调用方行为不变）"
    # 绑定器只传这两个关键字，别的参数一律由调用方给（签名变化不会让收窄悄悄漂移）
    assert set(subset.build_readonly_tool_loop([]).keywords) == {"tool_names", "allow_write"}


@pytest.mark.asyncio
async def test_入参tool_names收窄工具面_子集外被拒且无副作用(
    monkeypatch, stub_registry, planner,
):
    """直传 tool_names=子集：子集内可执行，子集外连装配都不出现、更不会执行。"""
    from app.core.assistant_tool_loop import AssistantToolOutcome
    from tests.llm.test_assistant_tool_loop import _make_emit

    async def run(names, fn_name):
        planner["rounds"][:] = [
            {"content": "", "tool_calls": [_tc(fn_name, novel_id="1")], "finish_reason": "tool_calls"},
            {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
        ]
        planner["calls"].clear()
        events, outcome = [], AssistantToolOutcome()
        async for _ in atl.run_assistant_tool_loop(
            user_message="查一下角色", history_messages=[], novel_id="1",
            emit=_make_emit(events), outcome=outcome,
            provider="deepseek", api_key="k", base_url="https://api.test/v1", model="m",
            max_rounds=2, tool_names=names,   # 不传 tier = global：挡下它的只能是本参数
        ):
            pass
        return outcome

    inside = await run(["web_search", "query_characters"], "query_characters")
    assert inside.tool_calls_executed == 1
    assert [n for n, _ in stub_registry] == ["query_characters"]
    assert set(planner["calls"][0]["tools"]) == {"web_search", "query_characters"}

    stub_registry.clear()
    outside = await run(["web_search"], "query_characters")
    assert outside.tool_calls_executed == 0
    assert stub_registry == [], "tool_names 子集外的工具绝不允许真实执行"
    assert set(planner["calls"][0]["tools"]) == {"web_search"}, "子集外工具不得出现在可用工具清单里"
    assert "不在白名单" in planner["calls"][-1]["messages"], planner["calls"][-1]["messages"][-300:]


@pytest.mark.asyncio
async def test_入参allow_write_显式False压到只读_None沿用既有推导(
    monkeypatch, stub_registry, planner,
):
    """allow_write=False 是硬只读：连 workspace-write 预设都翻不了案；None 才沿用旧推导。"""
    from app.core.assistant_tool_loop import AssistantToolOutcome
    from tests.llm.test_assistant_tool_loop import _make_emit

    async def run(**kwargs):
        planner["rounds"][:] = [
            {"content": "", "tool_calls": [_tc("save_chapter_content", novel_id="1", content="新正文")],
             "finish_reason": "tool_calls"},
            {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
        ]
        planner["calls"].clear()
        stub_registry.clear()
        events, outcome = [], AssistantToolOutcome()
        async for _ in atl.run_assistant_tool_loop(
            user_message="改一下章节", history_messages=[], novel_id="1",
            emit=_make_emit(events), outcome=outcome,
            provider="deepseek", api_key="k", base_url="https://api.test/v1", model="m",
            max_rounds=2, allow_web=False, **kwargs,
        ):
            pass
        return outcome, events

    # 预设故意设为 workspace-write：旧副本手法必须压掉它，否则写工具会被自动装配并执行
    monkeypatch.setattr(atl, "assistant_permission_mode", lambda: "workspace-write")

    # ① allow_write=False（孵化对话用的就是这个）→ 写工具不装配、不执行、不进确认门
    outcome, events = await run(allow_write=False)
    assert "save_chapter_content" not in planner["calls"][0]["tools"], "硬只读下写工具不得出现在可用清单"
    assert stub_registry == [], "硬只读下写工具绝不允许执行"
    assert [d for t, d in events if t == "tool_confirm"] == []
    assert outcome.confirm_requests == 0 and outcome.tool_calls_executed == 0
    assert "不在白名单" in planner["calls"][-1]["messages"] or "档位门禁" in planner["calls"][-1]["messages"]

    # ② allow_write=None → 沿用既有推导：workspace-write 下照旧装配写工具（行为与改造前一致）
    outcome2, events2 = await run()
    assert "save_chapter_content" in planner["calls"][0]["tools"]
    assert outcome2.tool_calls_executed == 1

    # ③ allow_write=None + read-only 预设 → 与改造前一致：写工具不装配
    monkeypatch.setattr(atl, "assistant_permission_mode", lambda: "read-only")
    outcome3, events3 = await run()
    assert "save_chapter_content" not in planner["calls"][0]["tools"]
    assert stub_registry == []
    assert outcome3.tool_calls_executed == 0


def test_缺省不传两个参数时工具面仍是模块常量():
    """不传 tool_names / allow_write：候选源仍是 ASSISTANT_TOOL_NAMES（逐位不变）。

    「行为与改造前一致」由既有用例全覆盖（llm/test_assistant_tool_loop.py 8 条 +
    本文件 ①②），这里只钉住「缺省值 None 且模块常量未被污染」这一静态前提。
    """
    params = inspect.signature(atl.run_assistant_tool_loop).parameters
    assert params["tool_names"].default is None and params["allow_write"].default is None
    assert isinstance(atl.ASSISTANT_TOOL_NAMES, list) and atl.ASSISTANT_TOOL_NAMES, "模块常量必须仍在"
    assert isinstance(atl.ASSISTANT_WRITE_TOOL_NAMES, list) and atl.ASSISTANT_WRITE_TOOL_NAMES


def test_孵化子集模块不再有副本手法():
    """grep 断言：孵化子集模块里不得残留 types.FunctionType / __globals__。"""
    source = inspect.getsource(subset)
    assert "FunctionType" not in source
    assert "__globals__" not in source
    assert "import types" not in source


# ============================================================
# ⑥ T-090：5 个领域只读工具接入孵化工具面
# ============================================================
# 背景：T-045B-1 已把 novels.list / chapters.list / chapter.read / outline.current /
# characters.list 登记进注册表、门禁也放行，但孵化对话的工具面是**静态白名单**
# （INCUBATE_READONLY_TOOL_NAMES），没写进名单 ⇒ 孵化对话里模型根本看不见它们。
# 「门禁放行」≠「模型可见」：本组用例把两件事分别钉死，任一条被撤回都会红。

DOMAIN_READ_TOOL_NAMES_T090 = (
    "novels.list",
    "chapters.list",
    "chapter.read",
    "outline.current",
    "characters.list",
)


def test_T090_孵化白名单显式包含5个领域只读工具且总数为20():
    """静态名单必须显式写进这 5 个名字（改写门禁/注册表都不算「可见」）。"""
    declared = subset.INCUBATE_READONLY_TOOL_NAMES
    missing = [n for n in DOMAIN_READ_TOOL_NAMES_T090 if n not in declared]
    assert missing == [], f"5 个领域只读工具未进孵化白名单: {missing}（当前 {len(declared)} 项）"
    assert len(declared) == 20, (
        f"孵化白名单应为 20 项（T-090 前 15 项 + 本次 5 项），实际 {len(declared)}: {list(declared)}"
    )
    assert len(set(declared)) == len(declared), "孵化白名单存在重复项"
    # 分域边界不变：这 5 个是「两档共有」的只读检索键，不得被挪进孵化域专属表
    from app.core.agent_tier import INCUBATION_ONLY_TOOL_KEYS

    sneaked = sorted(set(DOMAIN_READ_TOOL_NAMES_T090) & set(INCUBATION_ONLY_TOOL_KEYS))
    assert sneaked == [], f"共有只读键不得被划成孵化域专属（会动档位语义）: {sneaked}"


def test_T090_孵化侧工具列举输出含5个领域只读工具(capsys):
    """真实列举：孵化 API 用的就是 resolve_readonly_tool_names()，逐项打印 + 断言在列。"""
    _refresh_tier_caches()
    initialize_v10_tools()
    names, dropped = subset.resolve_readonly_tool_names()
    dropped_map = dict(dropped)

    print("\n孵化对话工具面（resolve_readonly_tool_names() 真实输出，共 %d 项）:" % len(names))
    print(subset.readonly_tool_report(names))
    out = capsys.readouterr().out

    for name in DOMAIN_READ_TOOL_NAMES_T090:
        assert dropped_map.get(name) is None, f"{name} 被白名单剔除: {dropped_map.get(name)}"
        assert name in names, f"{name} 不在孵化工具面里（模型仍看不见）"
        assert name in out, f"{name} 不在人类可读清单输出里"
    assert sorted(names) == sorted(subset.INCUBATE_READONLY_TOOL_NAMES), (
        f"解析结果与声明不一致: 缺-{sorted(set(subset.INCUBATE_READONLY_TOOL_NAMES) - set(names))}"
    )


def test_T090_两档同源_创作侧自动可见不靠静态名单():
    """棘轮：创作侧工具面由注册表派生（无静态名单），孵化侧的 5 项必须同源可见。

    钉三件事，任一破了都红：
      ① 注册表 READ 枚举（创作侧 allowed_tools 的唯一来源）含这 5 个；
      ② agent_tier.READ_ONLY_RETRIEVAL_TOOL_KEYS（两档共有只读检索面，注册表派生）
         含这 5 个 —— 所以本侧扩面不需要手改 agent_tier 键表，也不许改成手写表；
      ③ creative_agent_loop 的只读集仍来自 get_read_only_tool_names()，不是静态名单。
    """
    _refresh_tier_caches()
    initialize_v10_tools()

    from app.core import agent_tier
    from app.core import creative_agent_loop

    registry_reads = AgentToolRegistry.get_read_only_tool_names()
    absent_registry = sorted(set(DOMAIN_READ_TOOL_NAMES_T090) - set(registry_reads))
    assert absent_registry == [], f"注册表 READ 枚举缺这 5 个（创作侧也就看不见）: {absent_registry}"

    face = set(agent_tier.READ_ONLY_RETRIEVAL_TOOL_KEYS)
    absent_face = sorted(set(DOMAIN_READ_TOOL_NAMES_T090) - face)
    assert absent_face == [], f"共有只读检索面缺这 5 个（棘轮两侧不同源）: {absent_face}"

    src = inspect.getsource(creative_agent_loop)
    assert "AgentToolRegistry.get_read_only_tool_names()" in src, (
        "创作侧只读集必须仍从注册表派生；若改成静态名单，本用例必须重写并显式记录"
    )
    assert "ctx.allowed_tools = read_only_tools" in src, "创作侧白名单装配点变了（须重评可见性）"


# ============================================================
# ⑦ T-091：MCP 动态装配段必须受 tool_names 约束（白名单才是边界）
# ============================================================
# 缺口（T-090 实测，本组用例的前身就是那段实测）：assistant_tool_loop 里「动态装配已连接
# 的外部 MCP 服务器工具」一段**不看 tool_names**，按注册表把所有 MCP 工具塞进 picked。
# dev 话术下孵化档模型侧真实出现 mcp_list_servers / mcp_get_adapter_template /
# mcp_list_resources —— 三个都不在孵化白名单里，于是：
#   ① 「孵化工具面 = 白名单」不成立；② 模型看得见用户没授权的 MCP 服务能力；
#   ③ 它们还挤掉白名单工具的单轮名额（native FC 硬上限 16 项）。
# 现在的口径：tool_names 显式给出 ⇒ MCP 装配段与白名单**取交集**（READ 工具对 tool_names，
# WRITE/DELETE/SYSTEM 级对写白名单）；tool_names 未提供 ⇒ 原逻辑逐位不变（全局助手/
# 创作侧既有调用方不传该参数，行为不受影响）。
# 全部用例走真实装配（production 注册表 + 真实 run_assistant_tool_loop），planner 是假 LLM，
# 只记录它实收的 tools 数组——不复刻任何筛选逻辑。

MCP_BUILTIN_READ_TOOLS = (
    "mcp_list_servers", "mcp_get_adapter_template", "mcp_list_resources",
)
DEV_MESSAGE = "帮我看看 mcp 服务适配器代码和接口部署"
MAX_TOOLS_SINGLE_ROUND = 16


def _norm(name: str) -> str:
    """注册表键用点（mcp.list_resources），模型侧函数名用下划线（mcp_list_resources）。"""
    return str(name).replace(".", "_")


async def _visible_tools(
    monkeypatch, *, tool_names, tier=None, allow_write=False,
    user_message=DEV_MESSAGE, extra_meta=None, isolate_trim=False,
):
    """跑**真实**工具循环（假 planner），返回模型侧实收的工具函数名列表。

    extra_meta：追加一条“已连接外部 MCP 服务器”的注册表条目（真实装配读的就是这张表）。
    isolate_trim：关掉单轮裁剪。裁剪上限 16 会按话术决定“谁留在清单里”，
      对本组用例是噪声（会被误读成装配结论）；装配段才是被测面。
    """
    _refresh_tier_caches()
    initialize_v10_tools()

    if extra_meta is not None:
        real_meta = list(AgentToolRegistry.get_all_tools_metadata())
        monkeypatch.setattr(
            AgentToolRegistry, "get_all_tools_metadata",
            classmethod(lambda cls: list(real_meta) + [dict(extra_meta)]),
        )
    if isolate_trim:
        import app.core.react_action_parser as rap

        monkeypatch.setattr(
            rap, "filter_tools_dynamically",
            lambda tools, message, max_tools=8: list(tools),
        )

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
            if False:  # pragma: no cover - 仅用于构造异步生成器
                yield ""
        return _gen()

    kwargs = dict(
        user_message=user_message, history_messages=[], novel_id="1781047930980",
        emit=emit, outcome=atl.AssistantToolOutcome(), provider="deepseek",
        api_key="k", base_url="https://api.test/v1", model="m",
        allow_write=allow_write, allow_web=True,
    )
    if tool_names is not None:
        kwargs["tool_names"] = list(tool_names)
    if tier is not None:
        kwargs["tier"] = tier

    async for _ in atl.run_assistant_tool_loop(**kwargs):
        pass
    assert seen, "planner 一轮都没被调用（装配阶段就早退），模型侧可见性无从验证"
    return seen[0]


@pytest.mark.asyncio
async def test_T091_孵化档白名单不含MCP工具_模型侧不出现任何MCP工具(
    monkeypatch, capsys, caplog,
):
    """a) 孵化档 + 白名单不含 MCP 工具 ⇒ 模型侧一个 MCP 工具都没有。

    断言方向取「模型侧 ⊆ 白名单」而不是「MCP 不在」，因为前者才是本任务的验收命题
    （白名单是边界，不是参考清单）：任何绕过 tool_names 注入的工具都会让它红。
    """
    _refresh_tier_caches()
    initialize_v10_tools()   # 注册表是进程级缓存：先按生产 startup 注册，再解析白名单
    names, dropped = subset.resolve_readonly_tool_names()
    assert names, f"孵化白名单解析为空: {dropped}"

    with caplog.at_level("INFO", logger="app.core.assistant_tool_loop"):
        visible = await _visible_tools(
            monkeypatch, tool_names=names, tier="incubation",
        )

    print("\n[T-091 a] 孵化档模型侧 tools（dev 话术，实收 %d 项）: %s"
          % (len(visible), sorted(visible)))
    out = capsys.readouterr().out
    assert out  # 证据要落在 stdout 上（验收命令能直接看到）
    print(out.strip())  # 读掉 capsys 缓冲后再打一遍：-s 运行也能看到抓取结果

    mcp_like = sorted(n for n in visible if n.startswith("mcp") or "mcp_" in n or "_mcp" in n)
    assert mcp_like == [], f"孵化白名单外的 MCP 工具出现在模型侧: {mcp_like}"

    allowed = {_norm(n) for n in subset.INCUBATE_READONLY_TOOL_NAMES}
    outside = sorted(set(visible) - allowed)
    assert outside == [], f"模型侧出现白名单之外的工具（tool_names 不是边界）: {outside}"

    # 名额方向：MCP 影子工具腾出的槽位回到白名单工具身上（白名单 20 项 > 单轮 16 项上限）
    if len(allowed) > MAX_TOOLS_SINGLE_ROUND:
        assert len(visible) == MAX_TOOLS_SINGLE_ROUND, (
            "单轮上限没被白名单工具填满，说明仍有非白名单工具在白名单之外占位: %s" % sorted(visible)
        )

    # 审计留痕：被白名单挡下的 MCP 工具逐项进日志（可见性统计不再被影子工具污染）
    skipped_logs = [r.getMessage() for r in caplog.records if "MCP 工具未装配" in r.getMessage()]
    assert skipped_logs, "白名单挡下的 MCP 工具没有留痕（审计与可见性统计会被污染）"
    assert "mcp_list_servers" in skipped_logs[0], skipped_logs[0]


@pytest.mark.asyncio
async def test_T091_孵化档白名单显式包含MCP工具_只出现该工具(monkeypatch):
    """b) 白名单显式写了某个 MCP 工具 ⇒ 它出现，其余 MCP 工具仍不出现。

    「连接即必须可见」的特例一律不保留：要看见就写进白名单（可评审的一步），
    而不是靠装配段绕过 tool_names 偷偷注入。
    """
    visible = await _visible_tools(
        monkeypatch,
        tool_names=["web_search", "query_characters", "mcp_list_servers"],
        tier="incubation",
    )
    print("\n[T-091 b] 显式白名单后的模型侧 tools: %s" % sorted(visible))
    assert set(visible) == {"web_search", "query_characters", "mcp_list_servers"}, (
        "白名单显式包含的 MCP 工具没有出现，或多装配了白名单外的工具: %s" % sorted(visible)
    )
    others = [n for n in MCP_BUILTIN_READ_TOOLS if n != "mcp_list_servers"]
    assert [n for n in others if n in visible] == [], f"未写进白名单的 MCP 工具仍被装配: {others}"


@pytest.mark.asyncio
async def test_T091_外部MCP服务器工具同样受白名单约束(monkeypatch):
    """b2) 真·外部 MCP 服务器工具（category=mcp + server_name，动态注册）同一把尺子。

    这是装配段存在的理由（stdio/sse/http 扩展能力透明透传），也是最容易被绕过的一类：
    它们的名字不可能预先写进 ASSISTANT_TOOL_NAMES，只能靠 tool_names 表达。
    """
    ext = {
        "name": "mysrv.read_thing", "description": "外部 MCP 服务器只读能力",
        "category": "mcp", "server_name": "mysrv", "permission_level": "READ",
        "parameters": {"type": "object", "properties": {}},
    }
    not_whitelisted = await _visible_tools(
        monkeypatch, tool_names=["web_search", "query_characters"],
        tier="incubation", extra_meta=ext,
    )
    assert "mysrv_read_thing" not in not_whitelisted, (
        "外部 MCP 服务器工具绕过 tool_names 进了模型侧: %s" % sorted(not_whitelisted)
    )
    assert set(not_whitelisted) == {"web_search", "query_characters"}, sorted(not_whitelisted)

    whitelisted = await _visible_tools(
        monkeypatch, tool_names=["web_search", "query_characters", "mysrv.read_thing"],
        tier="incubation", extra_meta=ext,
    )
    print("\n[T-091 b2] 外部 MCP 工具写进白名单后的模型侧 tools: %s" % sorted(whitelisted))
    assert set(whitelisted) == {"web_search", "query_characters", "mysrv_read_thing"}, (
        "白名单里的外部 MCP 工具没有出现（点号注册键也算显式出现）: %s" % sorted(whitelisted)
    )


@pytest.mark.asyncio
async def test_T091_不传tool_names_全局助手MCP装配行为不变(monkeypatch):
    """c) 不传 tool_names（全局助手路径）⇒ MCP 工具仍按原逻辑装配，行为逐位不变。

    证据取两层：① module 常量里那 3 个 MCP 内置工具照旧可见；
    ② 动态注册的外部 MCP 服务器工具（不可能在 ASSISTANT_TOOL_NAMES 里）照旧可见
    —— 这条才是「既有 MCP 使用场景不被破坏」的硬证据。
    """
    ext = {
        "name": "mysrv.read_thing", "description": "外部 MCP 服务器只读能力",
        "category": "mcp", "server_name": "mysrv", "permission_level": "READ",
        "parameters": {"type": "object", "properties": {}},
    }
    # isolate_trim：全局助手候选约 60 项，单轮 16 项裁剪会按话术决定谁留下；
    # 这里要答的是「装配段是否照旧装配外部 MCP 工具」，不是裁剪结果。
    visible = await _visible_tools(
        monkeypatch, tool_names=None, extra_meta=ext, isolate_trim=True,
    )
    print("\n[T-091 c] 全局助手（不传 tool_names）模型侧 MCP tools: %s"
          % sorted(n for n in visible if n.startswith("mcp") or n.startswith("mysrv")))

    absent_builtin = [n for n in MCP_BUILTIN_READ_TOOLS if n not in visible]
    assert absent_builtin == [], f"全局助手丢了既有 MCP 内置工具（行为回退）: {absent_builtin}"
    assert "mysrv_read_thing" in visible, (
        "不传 tool_names 时外部 MCP 服务器工具未被装配——既有 MCP 使用场景被破坏"
    )


@pytest.mark.asyncio
async def test_T091_写级MCP工具也必须出现在写白名单(monkeypatch):
    """写级 MCP 工具同口径：白名单给出时必须出现在**写白名单**里才装配。

    否则「取交集」会留下一个写侧后门：READ 白名单收窄了，WRITE/确认门那条路照旧把所有
    MCP 写工具塞给模型（危险 MCP 防御也是在这一段里判的）。
    """
    fake_write = {
        "name": "mysrv.write_note", "description": "外部 MCP 服务器写入能力",
        "category": "mcp", "server_name": "mysrv", "permission_level": "WRITE",
        "parameters": {"type": "object", "properties": {}},
    }
    monkeypatch.setattr(atl, "assistant_permission_mode", lambda: "workspace-write")

    narrowed = await _visible_tools(
        monkeypatch, tool_names=["web_search"], tier="incubation",
        allow_write=None, extra_meta=fake_write, isolate_trim=True,
    )
    assert "mysrv_write_note" not in narrowed, (
        "写级 MCP 工具未出现在写白名单里却被装配（写侧后门）: %s" % sorted(narrowed)
    )
    # 白名单内工具照旧在（收窄不是把工具面清空）
    assert "web_search" in narrowed

    un_narrowed = await _visible_tools(
        monkeypatch, tool_names=None, allow_write=None,
        extra_meta=fake_write, isolate_trim=True,
    )
    assert "mysrv_write_note" in un_narrowed, (
        "不传 tool_names 时写级 MCP 工具未被装配——既有行为被破坏"
    )


def test_T091_装配段交集棘轮():
    """棘轮：装配段的「取交集」一旦被悄悄改回「不看 tool_names」，本用例先红。

    T-090 那次缺口就是静默的：装配段照旧跑，只是白名单不再是边界，没有报错。
    """
    src = inspect.getsource(atl.run_assistant_tool_loop)
    assert "mcp_scope_read = set(effective_tool_names) if tool_names is not None else None" in src, (
        "MCP 装配段与 tool_names 取交集的锚点消失：白名单重新变成「参考清单」而非边界"
    )
    assert "mcp_scope_write = set(effective_write_tool_names) if tool_names is not None else None" in src, (
        "MCP 写侧未与写白名单取交集"
    )
    assert "mcp_scope_skipped" in src, "被白名单挡下的 MCP 工具不再留痕（审计不可见）"
