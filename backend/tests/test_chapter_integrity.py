from app.services.chapter_integrity import build_chapter_integrity, visible_text_len


def test_short_story_partial_preview_is_marked_truncated():
    text = "一" * 2198
    info = build_chapter_integrity(text, 6653, source="online_live")
    assert info["expected_word_count"] == 6653
    assert info["content_chars"] == 2198
    assert info["is_truncated"] is True
    assert "2198" in info["integrity_notice"]
    assert "6653" in info["integrity_notice"]


def test_full_chapter_not_marked_truncated():
    info = build_chapter_integrity("字" * 100, 100)
    assert info["is_truncated"] is False
    assert info["integrity_notice"] == ""


def test_unknown_expected_count_does_not_claim_complete():
    info = build_chapter_integrity("正文", 0)
    assert info["expected_word_count"] is None
    assert info["is_truncated"] is None


def test_locked_chapter_always_notice():
    info = build_chapter_integrity("试读", 1000, locked=True)
    assert info["is_truncated"] is True
    assert "权限" in info["integrity_notice"]


def test_visible_len_ignores_html_and_whitespace():
    assert visible_text_len("<p>你好</p>\n\n<p>世界</p>") == 4
