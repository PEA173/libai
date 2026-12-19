"""T-113：全局助手的引擎开关（legacy | dsh）＋ 内核能力闸门 ＋ 无自动回落。

这套用例钉六件事，一条都不许松：

① 缺省（不写开关）⇒ 按 dsh 走：内核恰好一次、旧循环零次；响应形状
   {code,message,data} 与 data 的字段集合逐位不变（前端不用改一行代码）；
② dsh ＋ 四项接线全通 ＋ 内核返回 ok ⇒ 真的由内核出答：run_dsh_task 恰好一次，
   摊平的 prompt 里 system 与 user 原文都在，结果仍落在同一套响应键里；
③ dsh ＋ 四项接线未接通 ⇒ **结构化错误**（status=capability_gap ＋ 四项逐项证据），
   不 spawn、**不回落 legacy**——回落会把「没切过去」伪装成成功；
④ dsh ＋ 接线全通但内核失败（timeout / not_configured / nonzero_exit / 空文本）⇒
   结构化错误（真实 status ＋ 可读原因），同样**不回落**；回滚只靠显式改开关；
⑤ 开关取值非法（含 T-297 删掉的历史取值）⇒ 按 dsh 运行 + 一条中性日志，绝不猜；
⑥ 响应体与日志不出现任何 sk- 形态的密钥串。

⚠️ ③④ 是**收紧**而非放水：改造前这两条写的是「失败就回落旧引擎」，
本次按裁定改成「失败就如实报错、旧引擎一次都不跑」。谁想加回来自动降级，
先读 docs/改造执行方案.md 的 T-113 裁定。
⚠️ T-297：引擎只剩 dsh 一条，⑤ 从「抛结构化配置错误」改成「回落 dsh + 一条
中性日志」——那个取值跑不起来，报错只会让人对着配置猜。
⚠️ T-304：那个配置异常类型与它的四个 except 守卫已删除（守卫不可达），棘轮见
test_base_cleanup_ratchet.py 的 g 组。
"""
import json
import logging
import re

import pytest

from app.api import ai as ai_api
from app.core import agent_tier, dsh_bridge

_SK_RE = re.compile(r"sk-[A-Za-z0-9_\-]{4,}")
_DSH_REPLY = "DSH 回复"
_FAKE_API_KEY = "sk-test-SECRET-1234"

_GATE_ITEMS = (
    ("tool_whitelist", "① 工具面白名单"),
    ("permission_gate", "② 权限档位与确认门"),
    ("domain_endpoints", "③ 领域工具端点"),
    ("credentials_routes", "④ 凭据注入与路由生成"),
)

_REQUEST = {
    "messages": [
        {"role": "system", "content": "你是梨最好食 AI 助手"},
        {"role": "user", "content": "你好"},
    ],
    "provider": "deepseek",
    "model": "deepseek-chat",
    "apiKey": _FAKE_API_KEY,
}


@pytest.fixture
def endpoint_isolation(monkeypatch):
    """隔离真实凭据刷新 / 质量门禁（质量门禁的 error 分支会改变键集，需固定）。"""
    monkeypatch.setattr(ai_api, "refresh_credentials", lambda *a, **k: None)

    async def _quality(user_message, answer):
        return {"available": False, "mode": "observe", "rewritten": False}

    monkeypatch.setattr(ai_api, "_assess_answer_quality", _quality)
    return True


@pytest.fixture
def dsh_calls(monkeypatch):
    """把 dsh_bridge.run_dsh_task 换成假实现，默认返回 ok。"""
    calls = []
    state = {"result": dsh_bridge.DshResult(ok=True, status="ok", text=_DSH_REPLY, exit_code=0)}

    async def _fake(prompt, *, timeout_s=180.0, profile=None, gate_profile=None, **_kw):
        # T-115：门禁身份（LZH_PROFILE）由 run_assistant_task 按档位算好后随 spawn 传下去，
        # 这里必须显式收下并记录 —— 否则「三档在内核里生效」这件事没有任何断言。
        calls.append({
            "prompt": prompt,
            "timeout_s": timeout_s,
            "profile": profile,
            "gate_profile": gate_profile,
        })
        return state["result"]

    monkeypatch.setattr(dsh_bridge, "run_dsh_task", _fake)
    return {"calls": calls, "state": state}


@pytest.fixture
def kernel_ok(monkeypatch):
    """把**入口唯一的分流目标**（run_assistant_task）换成假件。

    这一层判的是「入口把这一轮交给了谁、带了什么」；内核内部的门禁/路由另有
    专门用例（⑧ 与 test_dsh_gate_address.py），本机 DSH_HOME 缺 profile 目录
    时那条链路会在写路由段时失败 —— 与本开关语义无关。
    """
    calls = []

    async def _fake(prompt, **kwargs):
        calls.append({"prompt": prompt, **kwargs})
        return dsh_bridge.DshResult(
            ok=True, status=dsh_bridge.STATUS_OK, text=_DSH_REPLY, exit_code=0, elapsed_s=0.01
        )

    monkeypatch.setattr(dsh_bridge, "run_assistant_task", _fake)
    return calls


@pytest.fixture
def closed_gate(monkeypatch):
    """把四项能力闸门改成「未接通」（T-021 接线前本仓的真实状态）。

    EV 批次之后四项在本机已真实接通（工具面 / 权限门 / 领域端点 / 凭据路由），
    但「闸门不过 ⇒ 结构化拒绝、不 spawn、不回落」这条路径仍必须被钉住，
    否则将来接线回退时没人发现。这里只替换判据，不替换任何下游实现。
    """
    caps = tuple(
        dsh_bridge.DshCapability(
            key,
            label,
            key != "tool_whitelist",
            "测试桩：未接通" if key == "tool_whitelist" else "测试桩：已接通",
        )
        for key, label in _GATE_ITEMS
    )
    monkeypatch.setattr(dsh_bridge, "assess_assistant_capabilities", lambda **kwargs: caps)
    return caps


@pytest.fixture
def open_gate(monkeypatch):
    """把四项能力闸门改成「全部接通」。

    为什么要这一层：闸门是「接线是否真的带走工具面/门禁/领域端点/凭据路由」的判据，
    而本仓今天四项都没接通（见 test_开关dsh_四项未接通时如实拒绝_不spawn不回落）。
    接线一旦接通的**下游行为**（摊平 prompt → spawn → 回文本）必须现在就被钉住，
    否则等 T-021 落地时无从判断 ai.py 这一层是不是对的。所以这里只替换「判据」，
    run_assistant_task → run_dsh_task 的真实链路一个字节都不替换。
    """
    caps = tuple(
        dsh_bridge.DshCapability(key, label, True, "测试桩：四项已接通")
        for key, label in _GATE_ITEMS
    )
    monkeypatch.setattr(dsh_bridge, "assess_assistant_capabilities", lambda **kwargs: caps)
    # T-130：闸门通过之后、spawn 之前还有一道「门禁自检」。这些用例判的是**下游行为**
    # （摊平 prompt → spawn → 回文本），探测本身另有专门用例
    # （tests/test_dsh_gate_address.py 里起真服务/真连不上的那几条），这里给可达桩。
    monkeypatch.setattr(dsh_bridge, "probe_gate_url", _reachable_probe)
    return caps


async def _reachable_probe(url: str = "", **_kwargs):
    """T-130 测试桩：宣称门禁可达（探测的真实行为在 test_dsh_gate_address.py 里钉）。"""
    resolved = url or "http://127.0.0.1:8000/api/agent/authorize"
    return dsh_bridge.GateProbe(
        url=resolved,
        base_url=resolved.rsplit("/api/", 1)[0],
        source="测试桩",
        reached=True,
        detail="测试桩：门禁可达",
    )


def _bomb_kernel(monkeypatch):
    """任何真启动内核的尝试都算失败（用于断言「本用例不该走内核」）。"""
    touched = []

    async def _no_spawn(prompt, **kwargs):
        touched.append(prompt)
        raise AssertionError("本用例不应真启动内核进程")

    monkeypatch.setattr(dsh_bridge, "run_dsh_task", _no_spawn)
    return touched


def _clear_switch(monkeypatch):
    """清空开关的全部输入：进程环境 + .env 兜底（否则用例依赖本机 backend/.env）。"""
    monkeypatch.delenv(dsh_bridge.ASSISTANT_ENGINE_ENV, raising=False)
    monkeypatch.setattr(agent_tier, "_DOTENV_CACHE", {}, raising=False)


def _shape(obj):
    """递归取「键集 + 叶子类型」，用于逐键比对（不比对具体值）。"""
    if isinstance(obj, dict):
        return {k: _shape(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_shape(v) for v in obj]
    return type(obj).__name__


# 前端契约键集：改造前后不许增删。
_CONTRACT_DATA_KEYS = {
    "response", "model", "provider", "sources", "tool_decision", "quality_gate",
    "engine", "usage", "context",
}
# T-467/T-477 之后响应体固定多出记忆台账两个键（本轮注入/落库了哪几条，可核对）。
# 前端不读也不分支，属于「只可加不可删」的附加键；除此之外仍然逐键锁定。
_ADDITIVE_DATA_KEYS = {"memory_recall", "memory_written"}


def _assert_data_keys(data: dict) -> None:
    keys = set(data)
    assert keys >= _CONTRACT_DATA_KEYS, f"前端契约键缺了：{sorted(_CONTRACT_DATA_KEYS - keys)}"
    extra = keys - _CONTRACT_DATA_KEYS - _ADDITIVE_DATA_KEYS
    assert not extra, f"契约外多出来的键：{sorted(extra)}"




# ============================================================
# ① 缺省（不写开关）→ 按 dsh 走：内核恰好一次，结构逐位不变
# ============================================================

@pytest.mark.asyncio
async def test_开关缺省时按dsh走且响应形状不变(
    monkeypatch, endpoint_isolation, kernel_ok
):
    _clear_switch(monkeypatch)
    monkeypatch.setenv(dsh_bridge.FALLBACK_ENABLED_ENV, "0")

    assert dsh_bridge.assistant_engine() == dsh_bridge.ASSISTANT_ENGINE_DSH

    resp = await ai_api.ai_chat(dict(_REQUEST))

    assert len(kernel_ok) == 1, "缺省态必须走内核（T-297：引擎只剩 dsh）"
    # 外三层：与改造前逐键相同
    assert set(resp) == {"code", "message", "data"}
    assert resp["code"] == 0 and resp["message"] == "success"
    # data 字段集：前端契约，不许增删（仅放行记忆台账这两个附加键）
    _assert_data_keys(resp["data"])
    assert resp["data"]["response"] == _DSH_REPLY
    assert resp["data"]["engine"] == "dsh"
    # 内核不回传用量 → None（不是全 0 的假数据）
    assert resp["data"]["usage"] is None


# ============================================================
# ② dsh + 四项接通 + 内核 ok → 真的由内核出答
# ============================================================

@pytest.mark.asyncio
async def test_开关dsh_入口把摊平prompt交给内核(
    monkeypatch, endpoint_isolation, kernel_ok
):
    _clear_switch(monkeypatch)
    monkeypatch.setenv(dsh_bridge.ASSISTANT_ENGINE_ENV, "dsh")
    monkeypatch.setenv(dsh_bridge.FALLBACK_ENABLED_ENV, "0")
    dsh_resp = await ai_api.ai_chat(dict(_REQUEST))

    assert len(kernel_ok) == 1, "开关为 dsh 时必须由内核出答"
    call = kernel_ok[0]
    assert "你是梨最好食 AI 助手" in call["prompt"], "system 提示不得丢失"
    assert "你好" in call["prompt"], "用户消息不得丢失"
    # 超时按投喂体量自适应（短 180s / 中 240s / 超长 300s），上限不得越过前端 aiClient 的 300s
    assert call["timeout_s"] <= 300.0, "超时不得越过前端 aiClient 的 300s"
    assert call["tier"] == "global", "档位按入口取（ai_chat → global）"

    assert dsh_resp["data"]["response"] == _DSH_REPLY
    assert dsh_resp["data"]["engine"] == "dsh"
    # DSH 不回传用量 → None（不是全 0 的假数据）
    assert dsh_resp["data"]["usage"] is None
    # 键集是前端契约：前端不用做分支（仅放行记忆台账这两个附加键）
    assert set(dsh_resp) == {"code", "message", "data"}
    _assert_data_keys(dsh_resp["data"])


# ============================================================
# ③ dsh + 四项未接通 → 如实拒绝（不 spawn、不回落）
# ============================================================

@pytest.mark.asyncio
async def test_开关dsh_四项未接通时如实拒绝_不spawn不回落(
    monkeypatch, endpoint_isolation, closed_gate
):
    """闸门未接通（桩）时，dsh 开关必须**什么都没发生**：不 spawn、不回落。"""
    _clear_switch(monkeypatch)
    monkeypatch.setenv(dsh_bridge.ASSISTANT_ENGINE_ENV, "dsh")
    touched = _bomb_kernel(monkeypatch)

    resp = await ai_api.ai_chat(dict(_REQUEST))

    assert touched == [], "闸门不过时绝不允许启动内核"
    assert resp["success"] is False
    assert resp["data"] is None
    engine = resp["engine"]
    assert engine["status"] == dsh_bridge.STATUS_CAPABILITY_GAP
    assert engine["reason"].strip(), "失败原因必须可读，不能只有状态码"
    # 四项逐项证据都在（缺哪一项、为什么缺，运维要能直接读）
    assert [c["key"] for c in engine["capabilities"]] == [k for k, _ in _GATE_ITEMS]
    assert any(c["ok"] is False for c in engine["capabilities"])
    assert all(c["evidence"].strip() for c in engine["capabilities"])
    # 界面文案纪律：中性人话，不回显开关名 / 状态码 / 端点名
    for leak in ("ASSISTANT_ENGINE", "capability_gap", "profile", "T-0"):
        assert leak not in resp["msg"], "面向用户的 msg 不得回显内部标识：" + leak


# ============================================================
# ④ dsh + 四项接通 + 内核失败 → 结构化错误，不回落 legacy
# ============================================================

@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["timeout", "not_configured", "nonzero_exit"])
async def test_开关dsh_内核失败时返回结构化错误且不回落(
    monkeypatch, endpoint_isolation, dsh_calls, open_gate, caplog, status
):
    """收紧：改造前这里是「失败就回落 legacy 并正常回复」，现在必须如实报错。

    T-129 起多了一条默认开启的模型回退链：本用例钉的是「单次尝试的透传语义」
    （status/reason 原样上抛、日志留痕、不回落 legacy），所以显式关掉回退，
    否则 timeout 会被认成模型级故障、真的去试第 2、3 条候选。
    回退链本身由 tests/test_dsh_fallback_chain.py 负责。
    """
    _clear_switch(monkeypatch)
    monkeypatch.setenv(dsh_bridge.ASSISTANT_ENGINE_ENV, "dsh")
    monkeypatch.setenv(dsh_bridge.FALLBACK_ENABLED_ENV, "0")
    dsh_calls["state"]["result"] = dsh_bridge.DshResult(
        ok=False, status=status, text="", exit_code=None, reason="fake-" + status + "-reason"
    )

    with caplog.at_level(logging.WARNING, logger="app.api.ai"):
        resp = await ai_api.ai_chat(dict(_REQUEST))

    assert len(dsh_calls["calls"]) == 1, "失败也必须真的试过内核（否则不是「切过去了」）"
    assert resp["success"] is False
    assert resp["data"] is None
    assert resp["engine"]["status"] == status
    assert "fake-" + status + "-reason" in resp["engine"]["reason"]
    # 日志里也要留下 status 与 reason，但绝不记 prompt 全文
    assert status in caplog.text
    assert "fake-" + status + "-reason" in caplog.text
    assert "你是梨最好食 AI 助手" not in caplog.text


@pytest.mark.asyncio
async def test_开关dsh_内核空文本算失败而不是空回复(
    monkeypatch, endpoint_isolation, dsh_calls, open_gate
):
    """进程成功退出但没正文：DSH 不报错，助手不能把它当成一句空回复。"""
    _clear_switch(monkeypatch)
    monkeypatch.setenv(dsh_bridge.ASSISTANT_ENGINE_ENV, "dsh")
    dsh_calls["state"]["result"] = dsh_bridge.DshResult(
        ok=True, status=dsh_bridge.STATUS_OK, text="   \n ", exit_code=0
    )

    resp = await ai_api.ai_chat(dict(_REQUEST))

    assert resp["success"] is False
    assert resp["engine"]["status"] == dsh_bridge.STATUS_EMPTY_REPLY
    assert resp["engine"]["reason"].strip()
    assert resp["engine"]["status"] != dsh_bridge.STATUS_OK


# ============================================================
# ⑤ 开关非法值 → 按 dsh 运行 + 一条中性日志（T-297：不再炸、不再猜）
# ============================================================

@pytest.mark.asyncio
async def test_开关非法值时按dsh运行_不猜不回落也不崩(
    monkeypatch, endpoint_isolation, closed_gate, caplog
):
    _clear_switch(monkeypatch)
    monkeypatch.setenv(dsh_bridge.ASSISTANT_ENGINE_ENV, "xxx")
    touched = _bomb_kernel(monkeypatch)

    with caplog.at_level(logging.INFO):
        resp = await ai_api.ai_chat(dict(_REQUEST))

    assert touched == [], "闸门不过时既不 spawn 也不猜"
    # 真实闸门当前未接通 ⇒ 结构化失败（这就是 dsh 的行为，非法值不再是另一条路）
    assert resp["success"] is False
    assert resp["engine"]["status"] == dsh_bridge.STATUS_CAPABILITY_GAP
    fallback = [r for r in caplog.records if "按 dsh 运行" in r.getMessage()]
    assert len(fallback) == 1, "回落只许记一条日志"
    assert "xxx" in fallback[0].getMessage()


# ============================================================
# ⑥ 开关解析：只剩 dsh 一个合法值 / 未知值回落 dsh / .env 兜底
# ============================================================

@pytest.mark.parametrize("env,expected", [
    ({}, "dsh"),
    ({dsh_bridge.ASSISTANT_ENGINE_ENV: ""}, "dsh"),
    ({dsh_bridge.ASSISTANT_ENGINE_ENV: "dsh"}, "dsh"),
    ({dsh_bridge.ASSISTANT_ENGINE_ENV: " DSH "}, "dsh"),
    ({dsh_bridge.ASSISTANT_ENGINE_ENV: "legacy"}, "dsh"),
])
def test_开关解析_合法值映射(env, expected):
    assert dsh_bridge.assistant_engine(env) == expected


@pytest.mark.parametrize("raw", ["xxx", "dshh", "1", "true"])
def test_开关解析_未知值一律回落dsh(raw, caplog):
    """T-297：跑不起来的取值不再当配置错误炸掉 —— 按 dsh 运行 + 一条中性日志。"""
    with caplog.at_level(logging.INFO, logger="app.core.dsh_bridge"):
        assert dsh_bridge.assistant_engine({dsh_bridge.ASSISTANT_ENGINE_ENV: raw}) == "dsh"
    payload = [r for r in caplog.records if "按 dsh 运行" in r.getMessage()]
    assert len(payload) == 1 and raw in payload[0].getMessage()


def test_env文件里的开关能生效且进程环境优先(monkeypatch):
    """本仓无 load_dotenv：写进 backend/.env 的开关必须被读到，否则静默失效。"""
    monkeypatch.delenv(dsh_bridge.ASSISTANT_ENGINE_ENV, raising=False)
    monkeypatch.setattr(
        agent_tier, "_DOTENV_CACHE", {dsh_bridge.ASSISTANT_ENGINE_ENV: "dsh"}, raising=False
    )
    assert dsh_bridge.assistant_engine() == "dsh"
    # os.environ 优先级更高：显式写下已删除的历史值，压过 .env 后仍按 dsh 走
    monkeypatch.setenv(dsh_bridge.ASSISTANT_ENGINE_ENV, "legacy")
    assert dsh_bridge.assistant_engine() == "dsh"


@pytest.mark.asyncio
async def test_env文件里的dsh开关能真正切到dsh(
    monkeypatch, endpoint_isolation, dsh_calls, open_gate
):
    """.env 兜底不是摆设：只靠 .env（进程环境为空）也必须切到内核路径。"""
    monkeypatch.delenv(dsh_bridge.ASSISTANT_ENGINE_ENV, raising=False)
    monkeypatch.setattr(
        agent_tier, "_DOTENV_CACHE", {dsh_bridge.ASSISTANT_ENGINE_ENV: "dsh"}, raising=False
    )

    resp = await ai_api.ai_chat(dict(_REQUEST))

    assert len(dsh_calls["calls"]) == 1
    assert resp["data"]["response"] == _DSH_REPLY


# ============================================================
# ⑦ 能力闸门本体：四项、顺序、证据、取第一项
# ============================================================

def test_能力闸门恰好四项且逐项带证据():
    caps = dsh_bridge.assess_assistant_capabilities(tier="global")
    assert [c.key for c in caps] == [k for k, _ in _GATE_ITEMS]
    assert [c.label for c in caps] == [label for _, label in _GATE_ITEMS]
    for cap in caps:
        assert cap.ok in (True, False)
        assert cap.evidence.strip(), cap.label + " 未通过却不给证据，等于没说"


def test_能力闸门取第一项未接通():
    caps = (
        dsh_bridge.DshCapability("tool_whitelist", "① 工具面白名单", True, "ok"),
        dsh_bridge.DshCapability("permission_gate", "② 权限档位与确认门", False, "缺"),
        dsh_bridge.DshCapability("domain_endpoints", "③ 领域工具端点", False, "缺"),
        dsh_bridge.DshCapability("credentials_routes", "④ 凭据注入与路由生成", True, "ok"),
    )
    gap = dsh_bridge.assistant_capability_gap(caps)
    assert gap is not None and gap.key == "permission_gate"
    all_ok = tuple(
        dsh_bridge.DshCapability(c.key, c.label, True, c.evidence) for c in caps
    )
    assert dsh_bridge.assistant_capability_gap(all_ok) is None


def test_闸门在本仓库当前工具面下四项均已接通():
    """EV 批次后四项已在本机真实接通（工具面 19 个提供方 / 10 条领域工具 /
    权限门 / 凭据路由 agnes），闸门必须如实放行且每项带证据。"""
    caps = dsh_bridge.assess_assistant_capabilities(tier="global")
    gap = dsh_bridge.assistant_capability_gap(caps)
    assert gap is None, f"四项应已接通，却报未接通：{gap and (gap.key, gap.evidence)}"
    assert all(c.ok for c in caps)
    for cap in caps:
        assert cap.evidence.strip(), cap.label + " 接通了却不给证据，等于没说"


def test_只读档写面为空_权限项无需确认门():
    """孵化只读档没有写面，「无确认执行危险工具」这个风险不存在，故该项天然通过。"""
    cap = dsh_bridge._check_permission_gate("lzh-assistant", "incubation")
    assert cap.key == "permission_gate"
    assert cap.ok is True
    assert "只读档" in cap.evidence


# ============================================================
# ⑧ run_assistant_task：闸门不过不 spawn；通过则把明细随结果带回
# ============================================================

@pytest.mark.asyncio
async def test_run_assistant_task_闸门不过时不spawn(monkeypatch, closed_gate):
    touched = _bomb_kernel(monkeypatch)
    result = await dsh_bridge.run_assistant_task("你好", tier="global", timeout_s=5.0)
    assert touched == []
    assert result.ok is False
    assert result.status == dsh_bridge.STATUS_CAPABILITY_GAP
    assert len(result.capabilities) == len(_GATE_ITEMS)


@pytest.mark.asyncio
async def test_run_assistant_task_闸门通过时把四项明细随结果带回(
    monkeypatch, dsh_calls, open_gate
):
    result = await dsh_bridge.run_assistant_task("你好", tier="global", timeout_s=5.0)
    assert result.ok is True
    assert [c.key for c in result.capabilities] == [k for k, _ in _GATE_ITEMS]
    assert all(c.ok for c in result.capabilities)
    assert len(dsh_calls["calls"]) == 1
    # T-115：档位必须变成内核的门禁身份（映射的唯一真源是 api/agent.py 的 PROFILE_TIERS）
    assert dsh_calls["calls"][0]["gate_profile"] == "lzh-assistant"


@pytest.mark.asyncio
async def test_run_assistant_task_孵化档把门禁身份换成孵化profile(
    monkeypatch, dsh_calls, open_gate
):
    """三档在内核里生效的前提：孵化档的 spawn 带的是 lzh-incubate，而不是全局身份。"""
    result = await dsh_bridge.run_assistant_task("你好", tier="incubation", timeout_s=5.0)
    assert result.ok is True
    assert dsh_calls["calls"][0]["gate_profile"] == "lzh-incubate"


# ============================================================
# ⑨ 响应体 / 日志不出现 sk- 形态密钥
# ============================================================

@pytest.mark.asyncio
@pytest.mark.parametrize("engine", ["legacy", "dsh"])
async def test_响应与日志不泄漏密钥(
    monkeypatch, endpoint_isolation, dsh_calls, open_gate, caplog, engine
):
    _clear_switch(monkeypatch)
    monkeypatch.setenv(dsh_bridge.ASSISTANT_ENGINE_ENV, engine)

    with caplog.at_level(logging.DEBUG):
        resp = await ai_api.ai_chat(dict(_REQUEST))

    body = json.dumps(resp, ensure_ascii=False, default=str)
    for text, label in ((body, "响应体"), (caplog.text, "日志")):
        found = _SK_RE.findall(text)
        assert not found, label + "里出现了密钥串: " + str(found)
        assert _FAKE_API_KEY not in text, label + "里出现了明文 apiKey"
