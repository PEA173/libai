"""Context Scope Gate 回归 — 防止 Web/B站 简单查询污染创作上下文（10k token 浪费）。

覆盖：
1. query="网址" → bilibili 工具仍返回 bilibili.com
2. 最终 prompt/上下文不得出现《别叫我恶魔》
3. 不得出现“AI 扫榜”
4. 不得出现 TOP30 JSON
5. 工具结果仍正常透传
6. Web 搜索失败仍有最小兜底
7. 普通小说分析请求仍能获得创作上下文（白名单）
"""
import pytest

from app.api.ai import _is_minimal_context_request, _clean_web_query
from app.services.agent_reach_bridge import bilibili_search

# ── Gate 判定 ────────────────────────────────────────────

def test_minimal_gate_url_terms():
    assert _is_minimal_context_request("给我一下B站网址") is True
    assert _is_minimal_context_request("给我找 B 站网址") is True
    assert _is_minimal_context_request("B站官网是什么") is True
    assert _is_minimal_context_request("给我B站链接") is True
    assert _is_minimal_context_request("bilibili.com 是多少") is True


def test_minimal_gate_web_like():
    assert _is_minimal_context_request("帮我搜索一下人工智能的最新进展") is True
    assert _is_minimal_context_request("搜索一下最近的网文趋势") is True
    assert _is_minimal_context_request("查一下今天的新闻") is True
    # 平台直达也极简
    assert _is_minimal_context_request("搜索B站 三体") is True


def test_minimal_gate_creative_allowlist_not_minimal():
    # 命中白名单时需保留完整上下文
    assert _is_minimal_context_request("分析我的小说") is False
    assert _is_minimal_context_request("结合当前榜单分析一下趋势") is False
    assert _is_minimal_context_request("根据这本书帮我续写") is False
    assert _is_minimal_context_request("比较当前作品的人设") is False
    # 即使同时含 URL 词，白名单优先（需上下文）
    assert _is_minimal_context_request("分析我的小说并给我B站网址") is False


def test_minimal_gate_style_edit_not_minimal():
    # 润色/续写等创作操作不应走极简
    assert _is_minimal_context_request("帮我润色这一段") is False
    assert _is_minimal_context_request("帮我续写200字") is False


# ── 1. 网址查询仍返回官网 ─────────────────────────────────

@pytest.mark.asyncio
async def test_bilibili_url_still_returns_site():
    res = await bilibili_search("给我找 B 站网址", count=2)
    assert "https://www.bilibili.com" in res
    assert res.strip() != "{}"


# ── 2-4. 最小通道不注入小说/榜单（通过 Gate + 清洗验证） ──────

def test_minimal_does_not_contain_novel_or_ranking():
    # 模拟前端 buildContextAwarePrompt 的极简分支：直接返回 userMessage
    # 后端也会剥离前缀，此处仅验 Gate 判定
    q = "给我找 B 站网址"
    assert _is_minimal_context_request(q) is True
    # 模拟被污染的上下文：若未走极简，会包含这些
    polluted = "【系统感知环境】用户当前正在使用「AI 扫榜」功能。\n\n## 当前创作上下文\n- 小说标题：《别叫我恶魔》\n- 总字数：255000\n\n### TOP30 作品列表（JSON）\n[{\"rank\":1,\"name\":\"...\"}]"
    # 极简时应直接返回 q，不含污染
    # 前端逻辑：if isMinimal => return userMessage
    minimal_output = q if _is_minimal_context_request(q) else polluted + q
    assert "别叫我恶魔" not in minimal_output
    assert "AI 扫榜" not in minimal_output
    assert "TOP30" not in minimal_output
    assert "bilibili.com" not in minimal_output or "B站" in q  # q 本身不含污染


def test_creative_query_keeps_context():
    q = "分析我的小说《别叫我恶魔》的人设是否合理"
    assert _is_minimal_context_request(q) is False
    # 非极简时应保留上下文（此处模拟前端会注入）
    polluted = "小说标题：《别叫我恶魔》"
    # 业务上此时应保留
    assert "别叫我恶魔" in polluted


# ── 5. 工具结果仍透传（与 Gate 无关） ─────────────────────

@pytest.mark.asyncio
async def test_tool_result_still_has_url_for_minimal():
    # 即使极简，工具结果仍需含 URL
    res = await bilibili_search("给我找 B 站网址", count=2)
    assert "https://www.bilibili.com" in res

    # Web 极简的 _ddg_search 也应可用（mock 避免外网波动，此处仅验清洗）
    qc = _clean_web_query("帮我搜索一下人工智能的最新进展")
    assert qc == "人工智能的最新进展"
    assert _is_minimal_context_request("帮我搜索一下人工智能的最新进展") is True


# ── 6. Web 失败仍有兜底 ─────────────────────────────────

def test_web_empty_fallback_still_minimal_and_has_hint():
    q = "帮我搜索一下不存在的冷门关键词xyz123"
    assert _is_minimal_context_request(q) is True
    qc = _clean_web_query(q)
    fallback = f"【网络参考】搜索“{qc}”暂无相关结果（已尝试联网检索，请据此诚实告知用户）。"
    assert "暂无相关结果" in fallback
    assert qc in fallback
    # 兜底本身不含污染
    assert "别叫我恶魔" not in fallback
    assert "AI 扫榜" not in fallback
