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

    def run(self, prompt="同一问题"):
        self.calls.clear()
        result = asyncio.run(dsh_bridge.run_assistant_task(prompt, tier="global", timeout_s=30.0))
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
