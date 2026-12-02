"""reach_youtube_transcript 链路闭环回归 — URL/字幕提取、序列化、极简污染控制。"""
import re
import pytest

from app.services.agent_reach_bridge import youtube_transcript
from app.api.ai import _is_minimal_context_request

# ── Gate 判定 ────────────────────────────────────────────

def test_is_minimal_youtube():
    assert _is_minimal_context_request("youtube https://www.youtube.com/watch?v=dQw4w9WgXcQ") is True
    assert _is_minimal_context_request("油管 字幕 https://youtu.be/dQw4w9WgXcQ") is True
    assert _is_minimal_context_request("给我提取一下 youtube 字幕 https://youtube.com/watch?v=123") is True
    # 白名单不极简
    assert _is_minimal_context_request("分析我的小说，结合 youtube 字幕") is False


def test_extract_youtube_url():
    def extract(msg: str) -> str:
        m = re.search(r'https?://\S+', msg)
        return m.group(0).strip('.,;!?）)】"\'“”‘’，。、；：') if m else ""
    assert extract("youtube https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert extract("油管 https://youtu.be/dQw4w9WgXcQ.") == "https://youtu.be/dQw4w9WgXcQ"
    assert extract("youtube 无链接") == ""


def test_extract_lang():
    def get_lang(msg: str) -> str:
        m = re.search(r'lang\s*[:=]\s*(\w{2})', msg, flags=re.IGNORECASE)
        if m:
            return m.group(1).lower()[:2]
        if " lang " in msg.lower():
            maybe = msg.strip().split()[-1].lower()
            if maybe in ["zh", "en", "ja", "ko"]:
                return maybe
        return "zh"
    assert get_lang("youtube https://... lang=en") == "en"
    assert get_lang("youtube https://... lang:ja") == "ja"
    assert get_lang("youtube https://...") == "zh"


# ── youtube_transcript 工具层 ────────────────────────────

@pytest.mark.asyncio
async def test_youtube_empty_url():
    result = await youtube_transcript("", lang="zh")
    assert "[错误]" in result
    assert "不能为空" in result
    assert result.strip() != "{}"


@pytest.mark.asyncio
async def test_youtube_invalid_url_returns_not_empty():
    # 无 yt-dlp 时会尝试 python -m yt_dlp，若无则返回错误或信息，但不为 {}
    result = await youtube_transcript("https://www.youtube.com/watch?v=invalid123", lang="zh")
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    # 可能是错误（无字幕）或需要安装提示，均非空
    assert len(result) > 5


@pytest.mark.asyncio
async def test_youtube_never_returns_empty_dict():
    for url in ["https://www.youtube.com/watch?v=dQw4w9WgXcQ", "https://youtu.be/dQw4w9WgXcQ"]:
        res = await youtube_transcript(url, lang="zh")
        assert res.strip() != "{}"
        assert res.strip() != ""


# ── 模拟 ai.py 流式 youtube 分支序列化 ───────────────────

@pytest.mark.asyncio
async def test_youtube_branch_serialization_simulated():
    # 模拟 ai.py 中 youtube 分支的序列化透传
    user_message = "youtube https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    # 提取 URL 与 lang
    m = re.search(r'https?://\S+', user_message)
    yt_url = m.group(0).strip('.,;!?）)】"\'“”‘’，。、；：') if m else ""
    yt_lang = "zh"
    assert yt_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    tool_start_args = {"url": yt_url, "lang": yt_lang}
    assert tool_start_args["url"] == yt_url
    # 调用工具（即使失败也应有结果）
    result = await youtube_transcript(yt_url, lang=yt_lang)
    preview = result[:8000]
    assert preview.strip() != ""
    assert preview.strip() != "{}"
    tool_result = {"tool": "youtube_transcript", "status": "success" if result and not result.startswith("[错误]") else "error", "result": preview, "arguments": tool_start_args}
    assert tool_result["arguments"]["url"] == yt_url
    # kb 注入模拟
    if result and not result.startswith("[错误]"):
        kb_block = f"【YouTube 字幕】（来源: {yt_url} lang={yt_lang}）\n{result[:12000]}"
        assert yt_url in kb_block
    else:
        kb_block = f"【YouTube 字幕】（{result}）\n来源: {yt_url}\n（用户请求：“{user_message}”）"
        assert yt_url in kb_block
    source = {"type": "web", "url": yt_url, "title": "YouTube 字幕"}
    assert source["type"] == "web"
    # 极简污染控制
    assert _is_minimal_context_request(user_message) is True
    polluted = "小说标题：《别叫我恶魔》 AI 扫榜 TOP30"
    minimal_out = user_message if _is_minimal_context_request(user_message) else polluted + user_message
    assert "别叫我恶魔" not in minimal_out
