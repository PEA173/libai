# -*- coding: utf-8 -*-
"""批2C 状态说谎·孵化/熔炼/灵感域后端回归（2026-12-19 全修）。

- 熔炼融合方式/拆法英文枚举不原样拼进 prompt，给模型人话；
- 灵感双搜索合并：列表一个搜索框，语义就绪时按意思相近也命中。
"""
import asyncio

import pytest

from app.services import fusion_workspace_service as fsvc
from app.services import inspiration_box_service as insp


def run(coro):
    return asyncio.run(coro)


def test_operator_template_prompt_text_is_human():
    for code in ("skin_swap", "collision", "inversion", "cross_grafting"):
        text = fsvc.operator_prompt_text(code)
        assert code not in text and any("\u4e00" <= ch <= "\u9fff" for ch in text)
    for code in ("double_deep", "triple_puzzle", "one_deep_one_skin"):
        text = fsvc.template_prompt_text(code)
        assert code not in text and any("\u4e00" <= ch <= "\u9fff" for ch in text)
    # 未知英文码不透传
    assert "bogus_code" not in fsvc.operator_prompt_text("bogus_code")
    assert "bogus_code" not in fsvc.template_prompt_text("bogus_code")


@pytest.fixture()
def box(tmp_path, monkeypatch):
    db_path = tmp_path / "app.db"
    monkeypatch.setattr(insp, "DATABASE_PATH", db_path)
    monkeypatch.setattr(insp, "_SCHEMA_READY_FOR", None)
    return db_path


def test_list_keyword_search_includes_semantic_when_ready(box, monkeypatch):
    oid = run(insp.create_inspiration("海底古城的钟声", run_interpret=False))["id"]
    # 关键词字面不命中（FTS/LIKE 都找不到），语义通道就绪时应被并入
    monkeypatch.setattr(insp, "_SEM_INIT_STATE", "ok")

    async def fake_semantic(query):
        return {oid: 0.9}

    monkeypatch.setattr(insp, "_safe_semantic_search", fake_semantic)
    items = run(insp.list_inspirations(keyword="沉没城市"))["items"]
    assert any(i["id"] == oid for i in items)
