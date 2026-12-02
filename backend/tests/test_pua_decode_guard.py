"""下载正文的 PUA 映射硬修复与已知错串。"""
from __future__ import annotations

from app.services.novel_downloader import decode_pua_text, _authoritative_pua_map


def test_e52e_is_zero_not_letter_o():
    assert _authoritative_pua_map().get("\ue52e") == "0"
    assert decode_pua_text("归\ue52e") == "归0"
    assert decode_pua_text("\ue52e.00006") == "0.00006"


def test_known_wrong_phrases_are_repaired():
    assert "活下夫" not in decode_pua_text("活下夫")
    assert decode_pua_text("活下夫") == "活下去"
    assert decode_pua_text("看上夫") == "看上了"


def test_digit_context_o_is_still_repaired():
    assert decode_pua_text("1oo") == "100"
    assert decode_pua_text("第3o章") == "第30章"
