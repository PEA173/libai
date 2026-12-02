from app.services.cloud_text_cleaner import clean_cloud_text


def test_html_entity_and_pua_are_cleaned():
    raw = "<p>归&#xE52E;</p><p>活下夫</p>"
    out = clean_cloud_text(raw)
    assert "归0" in out["text"]
    assert "活下夫" not in out["text"]  # 下载链路已知错串修复
    assert out["pua_before"] == 1
    assert out["pua_after"] == 0


def test_nfkc_and_zero_width():
    out = clean_cloud_text("Ａ\u200bＢ")
    assert out["text"] == "AB"


def test_residual_pua_is_flagged():
    out = clean_cloud_text("正常文本" * 10 + "\ue123")
    assert out["quality_flags"]
