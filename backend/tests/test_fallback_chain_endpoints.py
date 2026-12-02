"""回退链里不许有"必然 429"的端点

为什么钉这条（2026-09-26 实测）：
- 孵化链路一次普通生成要等 4 分钟以上，日志显示 agnes 429 之后依次打
  nvidia（120s 超时 ×2）→ 最后落到 `https://ollama.com/v1/chat/completions`，
  照样 **429 Too Many Requests**，5 档全部耗尽 → 503。
- ollama.com 是云端推理端点，对本机而言长期限流：它留在链尾不会救场，
  只会把每一次失败拖成"把整条链跑完"，让上层分不清是模型不行还是根本没调到模型。
- 实测有一次 502 被我误读成"整篇切分失败"，其实就是这条链耗尽——
  端点没清干净，任何新架构的测试结论都不可信。
"""
import json
from urllib.parse import urlparse

import pytest

from app.core.paths import model_config_path

BANNED_HOSTS = {"ollama.com", "api.ollama.com"}


def _chain():
    """读当前生效的模型配置（唯一入口；conftest 已把它指到 tmp 副本）。"""
    cfg = json.loads(model_config_path().read_text(encoding="utf-8"))
    return cfg.get("fallbackChain") or []


def test_回退链不得包含必然限流的云端端点():
    bad = [
        (e.get("modelId"), urlparse(str(e.get("baseUrl") or "")).netloc)
        for e in _chain()
        if urlparse(str(e.get("baseUrl") or "")).netloc in BANNED_HOSTS
    ]
    assert bad == [], f"这些回退端点长期 429，留在链里只会把每次失败拖满整条链：{bad}"


def test_回退链条目必须字段齐全且带密钥():
    for e in _chain():
        assert e.get("provider") and e.get("modelId") and e.get("baseUrl"), e
        assert str(e.get("apiKey") or "").strip(), f"{e.get('modelId')} 没有可用密钥，等于空转一档"


def test_链不能空():
    assert len(_chain()) >= 1, "回退链清空后主模型一限流就直接 503"
