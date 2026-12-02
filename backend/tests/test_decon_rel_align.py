"""
test_decon_rel_align.py — P2 关系实体对齐（审计属实项：关系无实体对齐）

模型写关系端点时同一人物会出现「苏烬」「苏」「苏烬大人」多种写法，
关系网按端点字符串聚合 → 同一人物裂成多个端点、产生孤儿端点。
修复：_align_relation_endpoints 精确命中 → 唯一包含匹配（候选 ≥2 字）→
歧义/未知保留原样；改写后统一再去重、丢自环；须在 [:80] 截断前执行。
"""
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.services.deconstruct_engine import (  # noqa: E402
    DeconstructEngine,
    get_deconstruct_engine,
)

_entities = ["苏烬", "林羽"]


def _align(rels):
    return DeconstructEngine._align_relation_endpoints(rels, _entities)


def _rel(f, typ, t, desc=""):
    return {"from": f, "type": typ, "to": t, "description": desc}


def test_exact_match_untouched():
    rels = [_rel("苏烬", "盟友", "林羽")]
    assert _align(rels) == rels


def test_unique_short_alias_canonicalized():
    out = _align([_rel("苏", "盟友", "林羽")])
    assert out[0]["from"] == "苏烬"  # 「苏」唯一指向「苏烬」


def test_honorific_variant_canonicalized():
    out = _align([_rel("苏烬大人", "敌对", "林羽")])
    assert out[0]["from"] == "苏烬"  # 端点含实体名 → 收敛


def test_ambiguous_endpoint_kept():
    # 「烬」同时被 苏烬/叶烬 包含 → 歧义不改写（宁可保留不误伤）
    rels = [_rel("烬", "敌对", "林羽")]
    out = DeconstructEngine._align_relation_endpoints(rels, ["苏烬", "叶烬", "林羽"])
    assert out[0]["from"] == "烬"


def test_unknown_endpoint_kept():
    # 势力名/未入榜配角不在实体表 → 零候选保留（对齐不是过滤）
    out = _align([_rel("血衣楼", "敌对", "苏烬")])
    assert out[0]["from"] == "血衣楼"


def test_single_char_entity_name_excluded_from_fuzzy_match():
    # 单字实体名不参与模糊匹配（防「叶子」「叶」误配），精确命中仍放行
    out = DeconstructEngine._align_relation_endpoints(
        [_rel("叶子", "盟友", "苏烬"), _rel("叶", "盟友", "林羽")], ["叶", "苏烬", "林羽"]
    )
    by_from = {r["from"] for r in out}
    assert "叶子" in by_from  # 模糊候选被 len>=2 挡掉 → 保留
    assert "叶" in by_from    # 精确命中 → 原样


def test_self_loop_dropped_after_rewrite():
    out = _align([_rel("苏烬大人", "盟友", "苏烬")])  # 对齐后两端同为苏烬
    assert out == []


def test_post_rewrite_dedupe():
    out = _align([
        _rel("苏", "盟友", "林羽", "别名对"),
        _rel("苏烬", "盟友", "林羽", "正名对"),
    ])
    assert len(out) == 1
    assert out[0]["from"] == "苏烬"


def test_empty_entities_returns_relations_untouched():
    rels = [_rel("苏", "盟友", "林羽")]
    out = DeconstructEngine._align_relation_endpoints(rels, [])
    assert out == rels


# ───────────────────────── 管线级：接线真的生效（防「写了 helper 忘了调」） ─────────────────────────


def _chapter_text(chapters: int) -> str:
    return "".join(
        f"第{i}章 情节{i}\n" + (f"林羽走进大厅{i}。" * 800) + "\n\n"
        for i in range(1, chapters + 1)
    )


@pytest.mark.asyncio
async def test_pipeline_aligns_and_dedupes_relations(monkeypatch):
    engine = get_deconstruct_engine()

    async def fake_call(system_prompt, user_prompt, on_thinking=None):
        if "剧情事件卡" in (system_prompt or ""):
            return {"cards": []}
        return {
            "segment_summary": "s",
            "chapters": [{"chapter_no": 1, "title": "t", "summary": "x"}],
            "entities": [
                {"name": "苏烬", "kind": "角色", "note": ""},
                {"name": "林羽", "kind": "角色", "note": ""},
            ],
            "relations": [
                _rel("苏", "盟友", "林羽", "别名对"),
                _rel("苏烬", "盟友", "林羽", "正名对"),  # 与上一条对齐后撞重
                _rel("苏烬大人", "敌对", "血衣楼", "含敬称"),
            ],
            "foreshadows": [], "character_appearances": [],
            "factions": [], "world_rules": [], "weird_plots": [],
        }

    monkeypatch.setattr(engine, "_call_json", fake_call)
    _, pipeline = await engine._deconstruct_chunked(
        book_name="P2对齐书",
        author="佚名",
        category="都市",
        full_text=_chapter_text(8),
        active_prompt="sys",
        chunk_chars=8000,
        chunk_concurrency=1,
        force_refresh=True,
        should_cancel=lambda: False,
    )
    triples = {(r["from"], r["type"], r["to"]) for r in pipeline["relations"]}
    # 「苏」对齐成苏烬后与正名对撞重 → 只剩一条盟友对；敬称收敛；未知势力保留
    assert triples == {
        ("苏烬", "盟友", "林羽"),
        ("苏烬", "敌对", "血衣楼"),
    }
    assert len(pipeline["relations"]) == 2
