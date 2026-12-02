"""来源提取（_collect_sources）契约

背景（2026-10-20 用户反馈「AI 模型回答引用来源」）：
用户看到徽标写着「已使用网络搜索」，下面却一条网络来源都没有。
后端排查结论：搜索本身诚实（空结果时文本被归一为「暂无相关结果」，确实没有 URL），
问题在 ① 前端把「调用过 web_search」当成「用了网络资料」；② 来源标题一律被写成工具名。

这里钉住后端的提取行为：
- JSON 结构里的 {url, title} 配对 → 用**真实标题**；
- markdown 链接 [标题](url) → 用链接文本当标题；
- 裸 URL → 标题退回工具名；
- **没有任何 URL 时必须返回空列表**（前端据此显示「已尝试网络搜索 · 无结果」而不是「已使用」）；
- 去重、条数封顶。
"""
from app.core.assistant_tool_loop import _MAX_SOURCES_PER_TOOL, _collect_sources


def test_json_结构用真实标题():
    text = (
        '{"results": [{"title": "圣墟 - 起点中文网", "url": "https://example.com/shengxu",'
        ' "snippet": "高武经典"}]}'
    )
    sources = _collect_sources("web_search", text)
    assert len(sources) == 1
    assert sources[0]["url"] == "https://example.com/shengxu"
    assert sources[0]["title"] == "圣墟 - 起点中文网"
    assert sources[0]["type"] == "web"


def test_markdown_链接用链接文本当标题():
    text = "参考 [番茄小说榜单](https://fanqienovel.com/rank) 的说明。"
    sources = _collect_sources("reach_web_read", text)
    assert sources[0]["url"] == "https://fanqienovel.com/rank"
    assert sources[0]["title"] == "番茄小说榜单"


def test_裸_URL_标题退回工具名():
    text = "抓取结果：https://example.com/plain 见正文。"
    sources = _collect_sources("browser_read", text)
    assert sources[0]["url"] == "https://example.com/plain"
    assert sources[0]["title"] == "browser_read"


def test_空结果文本必须返回空列表():
    """web_search 空结果会被归一成这句中文，里面没有 URL —— 绝不能凭空造来源。"""
    text = "搜索“今天有什么新闻”暂无相关结果（已尝试联网检索，请据此诚实告知用户）。"
    assert _collect_sources("web_search", text) == []


def test_去重与条数封顶():
    url = "https://example.com/dup"
    text = " ".join([f"[标题{i}]({url})" if i else f"({url})" for i in range(6)])
    sources = _collect_sources("web_search", text)
    assert len(sources) == 1, "同一个 URL 只能出现一次"

    many = " ".join(f"https://example.com/{i}" for i in range(10))
    capped = _collect_sources("web_search", many)
    assert len(capped) == _MAX_SOURCES_PER_TOOL


def test_忽略非_http_与脏结尾():
    text = "见 ftp://example.com/a 与 https://example.com/b。以及 https://example.com/c,"
    urls = [s["url"] for s in _collect_sources("web_search", text)]
    assert urls == ["https://example.com/b", "https://example.com/c"]
