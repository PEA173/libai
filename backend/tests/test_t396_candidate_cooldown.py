"""T-396 ②：失败候选冷却 —— 已经明确失败过的候选短时间内不再打头。

病（T-392 实测同一问题连发两次）：agnes 429 白等 30s、deepseek 410 白等 14.8s、
gemini 超时 88~93s。回退链只记「这一条这一次失败了」，下一轮请求仍然把它排在前面
先撞一次 —— 用户等的是"已经证明不通的那几条"。

本文件钉住的纪律：
  c.  某候选 429 ⇒ **下一次请求跳过它**（断言尝试顺序），冷却到期（假时钟）后恢复；
  d.  冷却**只影响失败过的**：没失败过的候选顺序不动、照样被尝试；
  e.  全员冷却时一条都不许丢（冷却只是"沉底"，不是"删掉"）；
  f.  业务拒绝 / 用户 abort / 认不出的失败**不进冷却**（那不是候选的错）；
  加：冷却状态只在内存 dict 里，不写任何配置文件。
"""

import asyncio
import time

import pytest

from app.core import dsh_bridge

CAPS = tuple(
    dsh_bridge.DshCapability(key, label, True, "测试桩：已接通")
    for key, label in (
        ("tool_whitelist", "① 工具面白名单"),
        ("permission_gate", "② 权限档位与确认门"),
        ("domain_endpoints", "③ 领域工具端点"),
        ("credentials_routes", "④ 凭据注入与路由生成"),
    )
)

CFG = {
    "models": [
        {"provider": "agnes", "modelId": "agnes-xl", "baseUrl": ""},
        {"provider": "gemini", "modelId": "gem-3", "baseUrl": ""},
    ],
    "fallbackChain": [{"provider": "gemini", "modelId": "gem-3", "baseUrl": ""}],
    "activeModelId": "agnes-xl",
}
# 429 的原文（上游 / 内核真实文案的形态）
RATE_LIMITED = "PI_AI_ERROR: 429 Too Many Requests (RATE_LIMIT)"


class Lab:
    """跑一次 run_assistant_task 的桩环境：真分类表 + 真排序，假 spawn。"""

    def __init__(self, monkeypatch, cfg=None):
        self.cfg = cfg or CFG
        self.calls: list[tuple[str, str]] = []
        self.behaviour: list[tuple[bool, str, str, float]] = []
        dsh_bridge.reset_cooldowns()
        monkeypatch.setattr(dsh_bridge, "assess_assistant_capabilities", lambda **kw: CAPS)
        monkeypatch.setattr(dsh_bridge, "_prepare_tier_profile", lambda name: (True, "桩"))
        monkeypatch.setattr(
            dsh_bridge, "_sync_profile_routes", lambda name, cand=None: (True, "桩")
        )
        monkeypatch.setattr(dsh_bridge, "_restore_selected_routes", lambda name: (True, "桩"))
        monkeypatch.setattr(dsh_bridge, "_access_mode_for_gate", lambda tier, mode: ("global", "桩"))
        monkeypatch.setattr(dsh_bridge, "_read_model_config", lambda: self.cfg)
        monkeypatch.setattr(
            dsh_bridge,
            "probe_gate_url",
            lambda *a, **kw: _reached_probe(),
        )
        monkeypatch.setattr(dsh_bridge, "run_dsh_task", self._fake_run)

    def plan(self, *steps):
        """每一步 = 该候选这一轮的 (ok, status, reason, sleep_s)。"""
        self.behaviour = list(steps)

    async def _fake_run(self, prompt, *, candidate=None, **kwargs):
        provider = (candidate or {}).get("provider", "?")
        model_id = (candidate or {}).get("modelId", "?")
        self.calls.append((provider, model_id))
        ok, status, reason, sleep_s = self.behaviour.pop(0)
        if sleep_s:
            await asyncio.sleep(sleep_s)  # 模拟"白等"
        if ok:
            return dsh_bridge.DshResult(ok=True, status=dsh_bridge.STATUS_OK, text="答完了")
        return dsh_bridge.DshResult(
            ok=False, status=status, text="", exit_code=1, reason=reason, stderr_tail=reason
        )

    def run(self, prompt="同一问题", **kwargs):
        self.calls.clear()
        result = asyncio.run(dsh_bridge.run_assistant_task(
            prompt, tier="global", timeout_s=30.0, **kwargs
        ))
        return result, list(self.calls)


async def _reached_probe(*args, **kwargs):
    return dsh_bridge.GateProbe(
        url="http://127.0.0.1:8000/api/agent/authorize",
        base_url="http://127.0.0.1:8000",
        source="settings.API_PORT",
        reached=True,
        detail="桩：HTTP 200",
    )


@pytest.fixture()
def lab(monkeypatch):
    yield Lab(monkeypatch)
    dsh_bridge.reset_cooldowns()


def _cand(provider: str, model_id: str) -> dict:
    return {"provider": provider, "modelId": model_id, "baseUrl": "", "source": "fallback"}


# ---------------------------------------------------------------- c) 第二轮跳过坏候选

def test_c_429候选在下一轮被排到最后(lab):
    """同一问题连发两次：第二次不再在 429 的那条上白等，尝试顺序直接换人。"""
    lab.plan(
        (False, dsh_bridge.STATUS_NONZERO_EXIT, RATE_LIMITED, 0.25),  # 第 1 轮：agnes 429（白等）
        (True, dsh_bridge.STATUS_OK, "", 0.0),  # 第 1 轮：gemini 答完
        (True, dsh_bridge.STATUS_OK, "", 0.0),  # 第 2 轮：应当直接从 gemini 开始
    )
    first, first_calls = lab.run()
    assert first.ok, first.reason
    assert first_calls == [("agnes", "agnes-xl"), ("gemini", "gem-3")], "第一轮按原顺序试"
    assert dsh_bridge.cooldown_remaining(_cand("agnes", "agnes-xl")) > 0, "429 必须进冷却"

    second, second_calls = lab.run()
    assert second.ok, second.reason
    assert second_calls == [("gemini", "gem-3")], (
        f"第二轮仍在坏候选上打头：{second_calls}；冷却没有生效"
    )
    assert second.elapsed_s < first.elapsed_s, (
        f"第二轮没有变快：{second.elapsed_s:.3f}s vs {first.elapsed_s:.3f}s"
    )
    # 尝试顺序（engine.attempts）也必须是新的那条在最前
    assert [a.provider for a in second.attempts] == ["gemini"]


def test_非流式显式模型进入候选且备用应答有元数据(lab):
    lab.plan((True, dsh_bridge.STATUS_OK, "", 0.0))
    result, calls = lab.run(model_id="gem-3", provider="gemini")
    assert result.ok
    assert calls == [("gemini", "gem-3")], "显式 provider/model 必须成为首选，而非全局 agnes"
    assert result.model_fallback is None, "首选成功不应谎报发生了 fallback"

    # 首选失败后由另一条候选应答：结果必须带实际路由，不许静默换模型。
    lab.plan(
        (False, dsh_bridge.STATUS_NONZERO_EXIT, RATE_LIMITED, 0.0),
        (True, dsh_bridge.STATUS_OK, "", 0.0),
    )
    result2, calls2 = lab.run()
    assert result2.ok
    assert calls2 == [("agnes", "agnes-xl"), ("gemini", "gem-3")]
    assert result2.model_fallback is not None
    assert result2.model_fallback["to"] == "gemini/gem-3"
    assert result2.model_fallback["attempt_index"] == 2


def test_首选被冷却沉底时即使首试成功也披露fallback(lab):
    """请求 agnes-xl 但它冷却中、首条换成 gem；index==1 成功也必须披露。"""
    dsh_bridge.record_candidate_failure(
        _cand("agnes", "agnes-xl"), kind="rate_limited", reason=RATE_LIMITED
    )
    lab.plan((True, dsh_bridge.STATUS_OK, "", 0.0))
    result, calls = lab.run(model_id="agnes-xl", provider="agnes")
    assert result.ok
    assert calls == [("gemini", "gem-3")], "冷却候选应沉底，首条是 gem"
    assert result.model_fallback is not None, "首条不是请求模型时必须披露"
    assert result.model_fallback["from"] == "agnes/agnes-xl"
    assert result.model_fallback["to"] == "gemini/gem-3"
    assert result.model_fallback["reason_kind"] == "selected_model_unavailable"
    assert result.model_fallback["attempt_index"] == 1


def test_请求模型完全不在配置时披露fallback(lab):
    """点名 provider 查无此条 ⇒ requested_candidate 为 None，仍须披露换成了谁。"""
    lab.plan((True, dsh_bridge.STATUS_OK, "", 0.0))
    result, calls = lab.run(model_id="ghost-model", provider="nope")
    assert result.ok
    assert calls == [("gemini", "gem-3")]
    assert result.model_fallback is not None
    assert result.model_fallback["from"] == "nope/ghost-model"
    assert result.model_fallback["to"] == "gemini/gem-3"
    assert result.model_fallback["reason_kind"] == "selected_model_unavailable"


def test_流式首选不可用先发model_switching再继续(monkeypatch):
    """流式入口在“请求模型没解析到”时必须先发可见切换帧，再继续用可用候选。"""
    import json
    from pathlib import Path

    cfg = {
        "models": [
            {"provider": "agnes", "modelId": "agnes-xl", "baseUrl": ""},
            {"provider": "gemini", "modelId": "gem-3", "baseUrl": ""},
        ],
        "fallbackChain": [{"provider": "gemini", "modelId": "gem-3", "baseUrl": ""}],
        "activeModelId": "agnes-xl",
    }
    monkeypatch.setattr(dsh_bridge, "assess_assistant_capabilities", lambda **kw: CAPS)
    monkeypatch.setattr(dsh_bridge, "assistant_capability_gap", lambda caps: None)
    monkeypatch.setattr(dsh_bridge, "kernel_run_profile", lambda profile, mode: "lzh-brain-rw")
    monkeypatch.setattr(dsh_bridge, "_prepare_tier_profile", lambda name: (True, "桩"))
    monkeypatch.setattr(dsh_bridge, "_access_mode_for_gate", lambda tier, mode: ("auto", "桩"))
    monkeypatch.setattr(dsh_bridge, "probe_gate_url", _reached_probe)
    monkeypatch.setattr(dsh_bridge, "_read_model_config", lambda: cfg)
    monkeypatch.setattr(dsh_bridge, "_sync_profile_routes", lambda name, cand=None: (True, "桩"))
    monkeypatch.setattr(
        dsh_bridge, "_build_env", lambda *a, **kw: ({"PYTHONIOENCODING": "utf-8"}, "桩")
    )
    monkeypatch.setattr(dsh_bridge, "_cli_entry", lambda: Path(__file__))

    class _FakeStream:
        def __init__(self, lines):
            self._lines = list(lines)

        async def readline(self):
            if self._lines:
                return (self._lines.pop(0) + "\n").encode("utf-8")
            return b""

    class _FakeProc:
        returncode = 0
        pid = 4242

        def __init__(self):
            self.stdout = _FakeStream([
                json.dumps({"type": "session", "sessionId": "session-t396"}),
                json.dumps({"type": "text", "text": "答完了"}),
                json.dumps({"type": "final", "text": "答完了"}),
            ])
            self.stderr = _FakeStream([])

        async def wait(self):
            return 0

        def kill(self):
            return None

    async def _fake_spawn(*_cmd, **_kwargs):
        return _FakeProc()

    monkeypatch.setattr(dsh_bridge.asyncio, "create_subprocess_exec", _fake_spawn)

    async def scenario():
        events = []
        async for evt in dsh_bridge.run_assistant_stream(
            "问题", tier="global", timeout_s=5.0,
            model_id="ghost-model", model_provider="nope",
        ):
            events.append(evt)
        return events

    events = asyncio.run(scenario())
    switching = [
        e for e in events
        if e.get("type") == "status" and e.get("phase") == dsh_bridge.MODEL_SWITCH_PHASE
    ]
    assert switching, [e.get("type") for e in events]
    assert switching[0]["reason_kind"] == "selected_model_unavailable"
    assert switching[0]["from_model"] == "nope/ghost-model"
    assert switching[0]["to_model"] == "gemini/gem-3"
    assert events[-1]["type"] == "done"


def test_c2_冷却到期后自动恢复_假时钟():
    """到期即恢复：不需要后台任务，也不用重启进程。"""
    now = 1000.0
    ttl = dsh_bridge.record_candidate_failure(
        _cand("agnes", "agnes-xl"), kind="rate_limited", reason=RATE_LIMITED, now=now
    )
    assert ttl == dsh_bridge.COOLDOWN_TTL_S["rate_limited"] > 0
    cands = [_cand("agnes", "agnes-xl"), _cand("gemini", "gem-3")]

    cooling = dsh_bridge.order_candidates_for_attempt(cands, now=now + ttl - 1)
    assert [c["provider"] for c in cooling] == ["gemini", "agnes"], "冷却期内必须沉底"

    restored = dsh_bridge.order_candidates_for_attempt(cands, now=now + ttl + 1)
    assert [c["provider"] for c in restored] == ["agnes", "gemini"], "到期后必须回到原顺序"
    assert dsh_bridge.cooldown_remaining(_cand("agnes", "agnes-xl"), now=now + ttl + 1) == 0
    assert dsh_bridge.cooldown_snapshot(now=now + ttl + 1) == {}, "到期条目要当场清掉，不许留垃圾"


# ---------------------------------------------------------------- d) 只影响失败过的

def test_d_冷却只把失败过的那条沉底且一条不删():
    now = 500.0
    a, b, c = _cand("agnes", "agnes-xl"), _cand("deepseek", "ds-v4"), _cand("gemini", "gem-3")
    dsh_bridge.record_candidate_failure(b, kind="model_unavailable", reason="PI_AI_ERROR: 410 Gone", now=now)
    ordered = dsh_bridge.order_candidates_for_attempt([a, b, c], now=now)
    assert [x["provider"] for x in ordered] == ["agnes", "gemini", "deepseek"], (
        "只该把 410 的那条沉底，其它候选相对顺序不许变"
    )
    assert len(ordered) == 3, "冷却不许把候选删掉"


def test_d2_可用候选仍被尝试(lab):
    """冷却不能让"没失败过"的候选被跳过：第一轮两条都试，第二轮也仍有可试的。"""
    lab.plan(
        (False, dsh_bridge.STATUS_NONZERO_EXIT, RATE_LIMITED, 0.0),
        (True, dsh_bridge.STATUS_OK, "", 0.0),
        (True, dsh_bridge.STATUS_OK, "", 0.0),
    )
    _, calls = lab.run()
    assert calls == [("agnes", "agnes-xl"), ("gemini", "gem-3")], "没失败过的候选必须照样被试"
    _, calls2 = lab.run()
    assert len(calls2) == 1 and calls2[0][0] == "gemini"


def test_e_全员冷却时仍全部保留(lab):
    """三条都进冷却 ⇒ 顺序不变、数量不变（宁可再撞一次，也不许报"没有可用模型"）。"""
    cands = [_cand("agnes", "a"), _cand("gemini", "g"), _cand("deepseek", "d")]
    now = 100.0
    for cand in cands:
        dsh_bridge.record_candidate_failure(cand, kind="timeout", reason="超时", now=now)
    ordered = dsh_bridge.order_candidates_for_attempt(cands, now=now)
    assert len(ordered) == 3
    assert {x["provider"] for x in ordered} == {"agnes", "gemini", "deepseek"}


# ---------------------------------------------------------------- f) 不该冷却的失败

@pytest.mark.parametrize(
    "status,reason",
    [
        (dsh_bridge.STATUS_NONZERO_EXIT, "DENY(gate) 未执行：被权限档拒绝"),
        (dsh_bridge.STATUS_NONZERO_EXIT, "用户取消（aborted）"),
        (dsh_bridge.STATUS_NONZERO_EXIT, "PI_AI_ERROR: 未知故障"),
    ],
)
def test_f_业务拒绝与认不出的失败不进冷却(status, reason):
    dsh_bridge.reset_cooldowns()
    ttl = dsh_bridge.record_candidate_failure(
        _cand("agnes", "agnes-xl"), kind=dsh_bridge.classify_dsh_failure(status, reason=reason)[1],
        reason=reason,
    )
    assert ttl == 0.0
    assert dsh_bridge.cooldown_snapshot() == {}


def test_g_冷却分类按时长分档():
    """三类各有自己的时长（数字写进 docs/T-396-门禁端口与失败冷却.md §3）。"""
    ttl = dsh_bridge.COOLDOWN_TTL_S
    assert ttl["rate_limited"] < ttl["model_gone"], "410/模型下线要冷得比 429 久"
    assert ttl["timeout"] <= ttl["rate_limited"], "偶发超时不该比限流更久"
    assert ttl["auth"] > 0
    kind_429 = dsh_bridge.classify_dsh_failure(dsh_bridge.STATUS_NONZERO_EXIT, reason=RATE_LIMITED)[1]
    assert dsh_bridge.cooldown_class(kind_429) == "rate_limited"
    kind_410 = dsh_bridge.classify_dsh_failure(
        dsh_bridge.STATUS_NONZERO_EXIT, reason="PI_AI_ERROR: 410 Gone: reached its end of life"
    )[1]
    assert dsh_bridge.cooldown_class(kind_410) == "model_gone"
    kind_timeout = dsh_bridge.classify_dsh_failure(dsh_bridge.STATUS_TIMEOUT, reason="超时 90s")[1]
    assert dsh_bridge.cooldown_class(kind_timeout) == "timeout"
    # 401 走 config_error 分类，冷却必须认成 auth（而不是"我们自己的配置错"）
    kind_auth = dsh_bridge.classify_dsh_failure(
        dsh_bridge.STATUS_NONZERO_EXIT, reason="PI_AI_ERROR: 401 Unauthorized (AUTH)"
    )[1]
    assert kind_auth == "config_error"
    assert dsh_bridge.cooldown_class(kind_auth, "PI_AI_ERROR: 401 Unauthorized") == "auth"
    # 路由/凭据配置错（不是候选的锅）不进冷却
    assert dsh_bridge.cooldown_class("config_error", "profile 目录不存在") == ""


def test_h_冷却状态只在内存里():
    """不许落盘：记录一次失败之后，backend 目录下不许多出任何冷却文件。"""
    backend_dir = __import__("pathlib").Path(__file__).resolve().parents[1]
    before = {p.name for p in backend_dir.iterdir()}
    dsh_bridge.record_candidate_failure(_cand("agnes", "agnes-xl"), kind="rate_limited")
    after = {p.name for p in backend_dir.iterdir()}
    assert after == before
    assert isinstance(dsh_bridge._COOLDOWN_UNTIL, dict)
