"""T-486：上游模型错误（额度/密钥/限流/模型不存在）必须变成可处置的结论。

背景（实机）：真模型探针里内核只留一句「子进程退出码 1」，stderr 里其实写着
`dsh: PI_AI_ERROR: 402: {"message":"积分不足…","code":402}`。这条信息被丢掉之后，
P1-1 / P1-6 的真模型项都查不动，用户看到的也只有「稍后再试」。

本文件钉三件事：
  ① 四类上游错误各自识别成独立 kind + 中性人话（不含 402 / PI_AI_ERROR 这类内部码）；
  ② 干净的 stderr（含偶发出现的数字）不许被误判；
  ③ stderr 必须有人读：子进程写满 64KB 也不许把内核卡死（原来只接 PIPE 不读）。
"""
from __future__ import annotations

import asyncio
import os
import sys
from collections import deque
from pathlib import Path

import pytest

from app.core.dsh_bridge import (
    FAILURE_KIND_INVALID_KEY,
    FAILURE_KIND_QUOTA,
    STATUS_PROVIDER_ERROR,
    _drain_stderr,
    classify_provider_error,
    failure_suggestion,
)

# 实机抓到的原文（探针 _tmp_probe/kernel_stderr.log）
REAL_402 = """[lzh-plugin] tool face = 17 tools (5 read / 2 write / 8 browser / 2 gateway)
dsh: PI_AI_ERROR: 402: {"message":"积分不足，可通过邀请他人/签到/工单获取更多余额","type":"ly_error","code":402}
"""


def test_402_识别为额度不足且给人话():
    hit = classify_provider_error(REAL_402)
    assert hit is not None
    kind, message = hit
    assert kind == FAILURE_KIND_QUOTA == "quota_exceeded"
    assert "额度不足" in message
    for internal in ("402", "PI_AI_ERROR", "ly_error"):
        assert internal not in message, f"人话里不许出现内部码 {internal}"
    assert "充值" in failure_suggestion(kind), "建议要能落到动作上（换模型/充值）"


@pytest.mark.parametrize("text, kind", [
    ('dsh: PI_AI_ERROR: 401: {"message":"invalid api key"}', FAILURE_KIND_INVALID_KEY),
    ("Error: Incorrect API key provided", FAILURE_KIND_INVALID_KEY),
    ('dsh: PI_AI_ERROR: 429: {"message":"rate limit exceeded"}', "rate_limited"),
    (
        'dsh: RATE_LIMIT: 429: {"message":"The daily usage limit for default has been reached.",'
        '"type":"group_daily_usage_limit","code":"group_daily_usage_limit_reached"}',
        "rate_limited",
    ),
    ("Error: model `foo` does not exist", "invalid_model"),
    ('{"error":{"code":"model_not_found"}}', "invalid_model"),
])
def test_各类上游错误分别识别(text, kind):
    hit = classify_provider_error(text)
    assert hit is not None and hit[0] == kind
    assert failure_suggestion(kind), "每个 kind 都必须有建议文案"


def test_新kind的建议不是兜底那句():
    generic = failure_suggestion("other")
    for kind in (FAILURE_KIND_QUOTA, FAILURE_KIND_INVALID_KEY):
        assert failure_suggestion(kind) != generic, f"{kind} 还在用兜底建议「稍后再试」"


@pytest.mark.parametrize("text", [
    "",
    "   \n  ",
    "[lzh-plugin] 联网守卫已常驻（每轮按 LZH_WEB_OFF 判定）：当前 novel=- web=on",
    "elapsed 402ms, retried 3 times",          # 偶发数字不许当状态码
    "dsh: warning: 2 entries did not activate",
])
def test_干净日志与偶发数字不误判(text):
    assert classify_provider_error(text) is None


def test_状态常量与错误分类配套():
    assert STATUS_PROVIDER_ERROR == "provider_error"
    assert STATUS_PROVIDER_ERROR != "nonzero_exit", "上游报错不能混进通用非零退出"


# ---------------------------------------------------------------- 额度不足要真的换模型
def test_额度不足继续回退链换下一条候选():
    """P2-B 实机：默认通道 402 积分不足时，回退链原来直接 break，别家能用的
    NVIDIA NIM 一次都没被试过。文案写着「换一个模型」，行为必须对齐。"""
    from app.core.dsh_bridge import classify_dsh_failure

    retryable, kind = classify_dsh_failure(
        STATUS_PROVIDER_ERROR,
        reason="当前模型的额度不足，请更换模型或稍后再试",
        stderr_tail=REAL_402,
    )
    assert retryable is True, "额度不足必须换下一条候选"
    assert kind == FAILURE_KIND_QUOTA


def test_额度不足候选要进短冷却():
    """换得动，但别在下一轮又拿这条没钱的模型先撞一次。"""
    from app.core.dsh_bridge import cooldown_class

    assert cooldown_class(FAILURE_KIND_QUOTA) == "rate_limited"


def test_dsh_rate_limit_daily_usage_必须继续回退链():
    """2026-12-09 实机：内核 stderr 写 `dsh: RATE_LIMIT: 429 ... daily usage limit`，
    原分类只认 `PI_AI_ERROR: 429`，落成 other 后直接放弃换模型，用户看到「模型检测可用
    但对话失败」。这里钉住：必须识别为 rate_limited 且 retryable=True。"""
    from app.core.dsh_bridge import classify_dsh_failure

    stderr = (
        'dsh: RATE_LIMIT: 429: {"message":"The daily usage limit for default has been reached.",'
        '"type":"group_daily_usage_limit","code":"group_daily_usage_limit_reached"}'
    )
    hit = classify_provider_error(stderr)
    assert hit is not None and hit[0] == "rate_limited"
    retryable, kind = classify_dsh_failure(
        "nonzero_exit", reason="子进程退出码 1", stderr_tail=stderr
    )
    assert retryable is True
    assert kind == "rate_limited"


def test_偶发402毫秒日志不许被误判成额度不足():
    from app.core.dsh_bridge import classify_dsh_failure

    _, kind = classify_dsh_failure(
        "nonzero_exit",
        reason="子进程退出码 1",
        stderr_tail="[lzh-plugin] tool face = 20 tools\nelapsed 402ms, retried 3 times",
    )
    assert kind != FAILURE_KIND_QUOTA


def test_stderr被读干净且按行入环形缓冲():
    """回归：流式路径原来只给子进程接 stderr=PIPE 却不读，写满缓冲即阻塞。

    这里用一个假进程对象（`stderr` 是喂了 1MB 的 StreamReader）验证
    `_drain_stderr` 会一直读到 EOF 并按行入环形缓冲 —— 有人把这段删掉就会红。
    （不真起子进程：pytest 收尾时残留 transport 会污染事件循环，反而测不准。）
    """
    chunk = ("x" * 200 + "\n").encode()

    async def run():
        reader = asyncio.StreamReader(limit=8 * 1024 * 1024)
        for _ in range(5000):                     # ≈1MB / 每行 200 字节
            reader.feed_data(chunk)
        reader.feed_eof()

        class FakeProc:
            stderr = reader

        buf: deque = deque(maxlen=200)
        await asyncio.wait_for(_drain_stderr(FakeProc(), buf), 20)
        return buf

    buf = asyncio.run(run())
    assert buf, "stderr 一行都没读到"
    assert len(buf) == 200, f"环形缓冲应保留满 200 行，实际 {len(buf)}"
    assert all(len(line) == 200 for line in buf)


# ---------------------------------------------------------------- 路由闸门误报
def _write_managed_profile(block: str, profile: str = "lzh-brain-rw") -> Path:
    """把受管路由段写进隔离夹具给的临时 DSH_HOME。

    不再 monkeypatch 读取函数：真实 DSH 就是从 `$DSH_HOME/profiles/<name>/cordis.patch.yml`
    读配置的。测试把文件按真实形态落盘，再走真实读取/解析链路，才能验证「写进去 = 读回来」。
    """
    home = os.environ.get("DSH_HOME")
    assert home, "该用例需要 conftest 的隔离夹具提供临时 DSH_HOME（禁止写用户真实目录）"
    profile_dir = Path(home) / "profiles" / profile
    profile_dir.mkdir(parents=True, exist_ok=True)
    path = profile_dir / "cordis.patch.yml"
    path.write_text(block, encoding="utf-8")
    return path


def test_受管路由里的带引号模型名要剥引号():
    """T-486：profile 里 `model: "qwen2.5:7b"` 的引号不剥，闸门 ④ 会误判成「另一个模型」。

    含冒号的模型名（ollama tag、某些免费档）在 YAML 里必然被引起来，原样比较就永远不相等，
    结果是所有这种模型都被拒 spawn —— 与额度、密钥无关，纯字符串口径。
    """
    from app.core import dsh_bridge as b, dsh_profile

    block = dsh_profile.render_managed_block({
        "route": "ollama",
        "apiKeyEnv": "OLLAMA_API_KEY",
        "api": "openai-completions",
        "baseURL": "http://127.0.0.1:11434",
        "models": ["qwen2.5:7b"],
        "modelId": "qwen2.5:7b",
    })
    assert 'model: "qwen2.5:7b"' in block, block
    _write_managed_profile(block)

    provider, model, why = b._profile_default_model("lzh-brain-rw")
    assert why == ""
    assert (provider, model) == ("ollama", "qwen2.5:7b"), (
        f"引号没剥：{provider}/{model!r} 与模型管理里的 qwen2.5:7b 永远不相等"
    )


def test_带冒号模型名在路由段写入后能读回同一个值():
    """闭环判据：用真实渲染器写进去的 model == 从 DSH profile 读回来的 model。"""
    from app.core import dsh_bridge as b, dsh_profile

    picked = {"provider": "ollama", "modelId": "qwen2.5:7b", "baseUrl": "http://127.0.0.1:11434"}
    block = dsh_profile.render_managed_block({
        "route": picked["provider"],
        "apiKeyEnv": "OLLAMA_API_KEY",
        "api": "openai-completions",
        "baseURL": picked["baseUrl"],
        "models": [picked["modelId"]],
        "modelId": picked["modelId"],
    })
    _write_managed_profile(block)

    provider, model, _ = b._profile_default_model("lzh-brain-rw")
    assert (provider, model) == (picked["provider"], picked["modelId"])
