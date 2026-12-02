"""reach_github_view 链路闭环回归 — repo/URL 提取、序列化、极简污染控制。"""
import re
import pytest

from app.services.agent_reach_bridge import github_view
from app.api.ai import _is_minimal_context_request

def _extract_repo(msg: str) -> str:
    m = re.search(r'github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)', msg, flags=re.IGNORECASE)
    if m:
        return m.group(1).strip('.,;!?）)】"\'“”‘’，。、；：')
    m2 = re.search(r'([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)', msg)
    if m2:
        cand = m2.group(1).strip('.,;!?）)】"\'“”‘’，。、；：')
        if "/" in cand and not cand.startswith("http"):
            return cand
    return ""

# ── Gate 判定 ────────────────────────────────────────────

def test_is_minimal_github():
    assert _is_minimal_context_request("github psf/requests") is True
    assert _is_minimal_context_request("看一下 github https://github.com/psf/requests") is True
    assert _is_minimal_context_request("github.com/psf/requests") is True
    assert _is_minimal_context_request("打开 https://github.com/psf/requests/issues/1") is True
    # 白名单不极简
    assert _is_minimal_context_request("分析我的小说，结合 github psf/requests") is False


def test_extract_repo():
    assert _extract_repo("看一下 github psf/requests") == "psf/requests"
    assert _extract_repo("https://github.com/psf/requests") == "psf/requests"
    assert _extract_repo("https://github.com/psf/requests/issues/123") == "psf/requests"
    assert _extract_repo("github.com/psf/requests.") == "psf/requests"
    assert _extract_repo("github") == ""


# ── github_view 工具层 ──────────────────────────────────

@pytest.mark.asyncio
async def test_github_empty_repo():
    result = await github_view("")
    assert "[错误]" in result
    assert "不能为空" in result
    assert result.strip() != "{}"


@pytest.mark.asyncio
async def test_github_invalid_repo():
    # 不存在的仓库应返回错误或信息，但不为 {}
    result = await github_view("thisownerdoesnotexist12345/thisrepodoesnotexist67890")
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    # 可能是 [错误] 或 GitHub API 的 404
    assert len(result) > 5


@pytest.mark.asyncio
async def test_github_valid_repo():
    # 使用稳定的公开仓库 psf/requests
    result = await github_view("psf/requests")
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    if not result.startswith("[错误]"):
        # 成功时应含仓库信息
        assert "psf/requests" in result or "requests" in result.lower()
        # 应含链接或描述
        assert len(result) > 30


@pytest.mark.asyncio
async def test_github_never_returns_empty_dict():
    for repo in ["psf/requests", "octocat/Hello-World"]:
        res = await github_view(repo)
        assert res.strip() != "{}"
        assert res.strip() != ""


# ── 模拟 ai.py 流式 github 分支序列化 ───────────────────

@pytest.mark.asyncio
async def test_github_branch_serialization_simulated():
    user_message = "看一下 github https://github.com/psf/requests"
    m = re.search(r'github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)', user_message, flags=re.IGNORECASE)
    repo = m.group(1).strip('.,;!?）)】"\'“”‘’，。、；：') if m else ""
    assert repo == "psf/requests"
    tool_start_args = {"repo": repo}
    assert tool_start_args["repo"] == "psf/requests"
    result = await github_view(repo)
    preview = result[:8000]
    assert preview.strip() != ""
    assert preview.strip() != "{}"
    tool_result = {"tool": "github_view", "status": "success" if result and not result.startswith("[错误]") else "error", "result": preview, "arguments": tool_start_args}
    assert tool_result["arguments"]["repo"] == "psf/requests"
    # kb 注入模拟
    if result and not result.startswith("[错误]"):
        kb_block = f"【GitHub 仓库】（来源: https://github.com/{repo}）\n{result[:12000]}"
        assert f"https://github.com/{repo}" in kb_block
    else:
        kb_block = f"【GitHub】（{result}）\n来源: https://github.com/{repo}\n（用户请求：“{user_message}”）"
        assert f"https://github.com/{repo}" in kb_block
    source = {"type": "web", "url": f"https://github.com/{repo}", "title": f"GitHub:{repo}"}
    assert source["type"] == "web"
    assert _is_minimal_context_request(user_message) is True
    polluted = "小说标题：《别叫我恶魔》 AI 扫榜 TOP30"
    minimal_out = user_message if _is_minimal_context_request(user_message) else polluted + user_message
    assert "别叫我恶魔" not in minimal_out
