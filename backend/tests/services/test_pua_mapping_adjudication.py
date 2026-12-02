# -*- coding: utf-8 -*-
"""
V22.5: 裁决键保护机制测试（防回归）

背景：番茄 PUA 字体不定时轮换，渲染解析对形近字误判率高（电/申、太/大），
且哈希字典存有被详情页明文证伪的错误候选（E408 'c'、E45A 's'、E496 'c'）。
曾导致每次同步把详情页裁决值（'o'/'S'/'s'）覆盖为解析错值，用户实测
"同一字符出现不同映射"。

本测试验证：
1. 非轮换（force_override=False）时，错误解析候选不得覆盖裁决键（含自愈）
2. 轮换（force_override=True）时，裁决键允许被新字体解析覆盖（待详情页重裁决），
   但跨字体稳定的白名单键仍无条件保护
3. 白名单键（VERIFIED_PUA_MAP）任何情况下不受解析候选影响

注意：测试会写 pua_mapping_dynamic.json（_sync_to_pua_dynamic_mapping 内部
硬编码路径），必须先备份，finally 恢复，防止污染真实映射表。
"""
import json
import shutil
from pathlib import Path

import pytest

from app.services.glyph_hash_engine import (
    ADJUDICATED_PUA_MAP,
    VERIFIED_PUA_MAP,
    GlyphHashEngine,
)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
_DYN_PATH = _PROJECT_ROOT / "pua_mapping_dynamic.json"
_BAK_PATH = _PROJECT_ROOT / "pua_mapping_dynamic.json.pytest_bak"

# 已知的错误解析候选（哈希字典错值/渲染形近误判/旧字体遗留值）
_BAD_CANDIDATES = {
    '\ue3e8': 'd',   # 错：详情页证实现为大写 'D'
    '\ue3fa': '了',  # 错：三源一致 'g'
    '\ue403': '年',  # 错：四源一致 '3'
    '\ue408': 'c',   # 错：哈希字典旧错值，详情页证实 'o'
    '\ue45a': 's',   # 错：哈希字典旧错值，详情页证实 'S'
    '\ue496': 'c',   # 错：哈希字典旧错值，详情页证实 's'
    '\ue52e': '平',  # 错：三源一致 'o'
    '\ue536': '.',   # 错：三源一致 '2'
    '\ue492': 'v',   # 白名单：错：应为 'x'
}


@pytest.fixture(autouse=True)
def _backup_mapping():
    assert _DYN_PATH.exists(), f"缺少动态映射表: {_DYN_PATH}"
    shutil.copy2(_DYN_PATH, _BAK_PATH)
    yield
    shutil.copy2(_BAK_PATH, _DYN_PATH)
    if _BAK_PATH.exists():
        _BAK_PATH.unlink()


def _read_dyn() -> dict:
    return json.loads(_DYN_PATH.read_text(encoding="utf-8"))


def test_adjudicated_map_key_values():
    """裁决键取值逐条钉住。

    原断言是 `len == 19`——V23.0 映射审计后表涨到 42 条，那个数字本身没有意义，
    只会让测试退化成一个必须随手改的魔数。改成钉住「每条的证据值」：
    新增条目不报错，改错某条立即失败。
    """
    assert ADJUDICATED_PUA_MAP['\ue408'] == 'o'
    assert ADJUDICATED_PUA_MAP['\ue45a'] == 'S'
    assert ADJUDICATED_PUA_MAP['\ue496'] == 's'
    assert ADJUDICATED_PUA_MAP['\ue3e8'] == 'D'
    assert ADJUDICATED_PUA_MAP['\ue403'] == '3'
    # 2026-09-23 事故回归：\ue52e 被「三源一致」（哈希/缓存/备份＝同一条链的副本）
    # 判成字母 'o'，实际是数字 '0'。证据：原始序列 收集\ue4a0\ue42d\ue52e\ue52e\ue4a8
    # = 「收集X100Y豪气值」，其中 \ue42d 已由 V23.0 渲染证据定为 '1'。
    assert ADJUDICATED_PUA_MAP['\ue52e'] == '0'


def test_merged_mapping_covers_all_digits():
    """解码真正使用的是「动态表 ∪ 裁决表」的合并结果，它的值域必须含 0-9。

    不变式挂在合并表上而不是裁决表上：裁决表只是人工确认过的子集，
    本来就不覆盖 4/7，拿它要求全数字是错的断言对象。
    缺哪个数字，就说明那个字形被形近字母吃掉了（0↔o、1↔l、5↔s）。
    """
    from app.services.glyph_hash_engine import audit_pua_mapping

    merged = dict(json.loads(_DYN_PATH.read_text(encoding="utf-8")))
    merged.update(ADJUDICATED_PUA_MAP)
    missing = audit_pua_mapping(merged)["missing_digits"]
    assert not missing, f"合并映射值域缺数字 {''.join(missing)}（形近误判会静默污染正文）"


def test_audit_detects_zero_as_letter_o():
    """audit_pua_mapping 必须能抓出这次事故的结构特征"""
    from app.services.glyph_hash_engine import audit_pua_mapping

    broken = {"\ue408": "o", "\ue52e": "o", "\ue42d": "1"}
    audit = audit_pua_mapping(broken)
    assert "0" in audit["missing_digits"], "0 被 o 吃掉时应报缺数字"
    assert audit["collisions"].get("o") == ["\ue408", "\ue52e"]
    assert audit["ok"] is False

    fixed = dict(broken, **{"\ue52e": "0"})
    assert "0" not in audit_pua_mapping(fixed)["missing_digits"]


def test_real_dynamic_table_has_no_missing_digit():
    """真实 pua_mapping_dynamic.json 过一遍结构体检（防再次静默固化）"""
    from app.services.glyph_hash_engine import audit_pua_mapping

    mapping = json.loads(_DYN_PATH.read_text(encoding="utf-8"))
    audit = audit_pua_mapping(mapping)
    assert not audit["missing_digits"], (
        f"动态映射表值域缺数字 {''.join(audit['missing_digits'])}；"
        "错映射会把 100 写成 1oo 并直接进正文/拆书报告"
    )


# ───────────── 拆章解码链路（2026-09-23 事故：改了表却不生效） ─────────────

def test_chapter_decoder_uses_authoritative_table(monkeypatch):
    """拆章解码必须优先走按码点索引的权威表。

    事故链：novel_downloader.decode_pua_text 只用 PUA_CHARSET 位置表
    （2026-08-24 按当时字体烧进来的静态快照），而裁决/自愈维护的是另一套
    按码点索引的表——这条链路根本不读它，所以 \ue52e 修成 '0' 后正文照旧是 'o'。
    """
    from app.services import novel_downloader as nd

    monkeypatch.setattr(nd, "_authoritative_pua_map", lambda: {"\ue42d": "1", "\ue52e": "0"})
    assert nd.decode_pua_text("豪气值：\ue42d\ue52e\ue52e") == "豪气值：100"


def test_chapter_decoder_falls_back_to_position_table(monkeypatch):
    """权威表不可用（未初始化/读盘失败）时退回位置表，不能抛异常阻断下载"""
    from app.services import novel_downloader as nd

    monkeypatch.setattr(nd, "_authoritative_pua_map", lambda: {})
    ch = "\ue42d"
    assert nd.decode_pua_text(ch) == nd.PUA_CHARSET[ord(ch) - nd.PUA_CODE_START]


def test_real_table_decodes_one_hundred():
    """用真实表复现并锁死本次取证：\ue42d\ue52e\ue52e 必须解出 100"""
    from app.services.novel_downloader import decode_pua_text

    assert decode_pua_text("\ue42d\ue52e\ue52e") == "100"
    assert "o" not in decode_pua_text("\ue4a0\ue3f7\ue52e\ue52e")  # 「达到600」


def test_whitelist_unconditional_protection():
    """白名单键即使轮换（force_override=True）也绝不被解析候选覆盖"""
    engine = GlyphHashEngine()
    engine._sync_to_pua_dynamic_mapping(dict(_BAD_CANDIDATES), force_override=True)
    dyn = _read_dyn()
    for k, want in VERIFIED_PUA_MAP.items():
        assert dyn.get(k) == want, f"白名单 U+{ord(k):04X} 被轮换解析覆盖: {dyn.get(k)!r}"


def test_adjudicated_not_overwritten_when_not_rotated():
    """非轮换同步：错误解析候选不得覆盖裁决键"""
    engine = GlyphHashEngine()
    engine._sync_to_pua_dynamic_mapping(dict(_BAD_CANDIDATES), force_override=False)
    dyn = _read_dyn()
    for k, want in ADJUDICATED_PUA_MAP.items():
        assert dyn.get(k) == want, f"裁决键 U+{ord(k):04X} 被污染: {dyn.get(k)!r}"


def test_adjudicated_self_heal_after_pollution():
    """动态表被污染后，非轮换同步自愈恢复裁决值"""
    dyn = _read_dyn()
    dyn['\ue408'] = 'c'
    dyn['\ue45a'] = 's'
    dyn['\ue496'] = 'c'
    _DYN_PATH.write_text(json.dumps(dyn, ensure_ascii=False, indent=2), encoding="utf-8")

    engine = GlyphHashEngine()
    engine._sync_to_pua_dynamic_mapping({}, force_override=False)
    dyn2 = _read_dyn()
    assert dyn2['\ue408'] == 'o'
    assert dyn2['\ue45a'] == 'S'
    assert dyn2['\ue496'] == 's'


def test_adjudicated_overwritten_when_rotated_then_healed():
    """轮换允许覆盖裁决键（待详情页重裁决）；下一轮非轮换同步自愈恢复"""
    engine = GlyphHashEngine()
    engine._sync_to_pua_dynamic_mapping(dict(_BAD_CANDIDATES), force_override=True)
    dyn = _read_dyn()
    assert dyn['\ue408'] == 'c', "轮换时应允许新字体解析值覆盖裁决键"

    engine._sync_to_pua_dynamic_mapping(
        {k: _BAD_CANDIDATES[k] for k in ('\ue408', '\ue45a', '\ue496')},
        force_override=False,
    )
    dyn2 = _read_dyn()
    assert dyn2['\ue408'] == 'o'
    assert dyn2['\ue45a'] == 'S'
    assert dyn2['\ue496'] == 's'


def test_normal_key_still_written():
    """非裁决键在非轮换同步时仍正常写入动态表"""
    engine = GlyphHashEngine()
    engine._sync_to_pua_dynamic_mapping({'\ueabc': '新'}, force_override=False)
    dyn = _read_dyn()
    assert dyn.get('\ueabc') == '新'
