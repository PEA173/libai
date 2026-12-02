"""网络来源清洗契约（引用来源诚实性）

背景（2026-10-20 用户反馈「AI 模型回答引用来源」）：
ai.py 里许多分支把「工具跑过」直接写成来源，例如
`{"type": "web", "url": "https://agent-reach", "title": "渠道诊断"}`
—— `agent-reach` 不是合法域名，用户点开必然打不开。这类死链必须在下发前端前清掉。
"""
from app.api.ai import _sanitize_web_sources


def test_丢弃无有效域名的死链():
    out = _sanitize_web_sources([
        {"type": "web", "url": "https://agent-reach", "title": "渠道诊断"},
        {"type": "web", "url": "https://", "title": "空主机"},
        {"type": "web", "url": "", "title": "空"},
        {"type": "web", "title": "没有 url"},
    ])
    assert out == []


def test_保留合法链接并按_url_去重():
    out = _sanitize_web_sources([
        {"type": "web", "url": "https://www.bilibili.com", "title": "B站官网"},
        {"type": "web", "url": "https://www.bilibili.com", "title": "重复"},
        {"type": "web", "url": "https://fanqienovel.com/rank", "title": "番茄榜单"},
    ])
    assert [s["url"] for s in out] == ["https://www.bilibili.com", "https://fanqienovel.com/rank"]
    assert out[0]["title"] == "B站官网", "去重时保留先出现的那条（标题更具体）"


def test_非_web_来源原样透传():
    """novel 来源由 _finalize_novel_sources 自己处理，清洗器不得越权删改。"""
    novel = {"type": "novel", "novel_id": "1", "chapters": [{"chapter": 3}]}
    out = _sanitize_web_sources([novel, {"type": "web", "url": "https://agent-reach"}])
    assert out == [novel]


def test_兼容大小写协议与带端口的主机():
    out = _sanitize_web_sources([
        {"type": "web", "url": "HTTP://Example.COM:8080/path", "title": "大写协议"},
    ])
    assert len(out) == 1
