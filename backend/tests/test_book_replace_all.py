"""全书查找替换：只换正文文字不碰排版标记，计数与本章查找同口径。"""
from app.api.novel import _count_and_replace_in_text_nodes as f


def test_counts_text_only_not_tags():
    content = "<p>诡语者说诡语，你说谎。</p><p><strong>诡</strong>语跨标记，谎言。</p>"
    assert f(content, "诡语", "真言") == (
        "<p>真言者说真言，你说谎。</p><p><strong>诡</strong>语跨标记，谎言。</p>", 2)
    assert f(content, "p", "x")[1] == 0
    assert f(content, "strong", "x")[1] == 0
    assert f(content, "谎", "真")[1] == 2


def test_plain_text_and_empty():
    assert f("诡语诡语", "诡语", "") == ("", 2)
    assert f("", "诡语", "x") == ("", 0)
    assert f("<p>abc</p>", "", "x") == ("<p>abc</p>", 0)
