# -*- coding: utf-8 -*-
"""输出卫生层接入点回归：拆书引擎与融合服务的 JSON 解析结果不得残留内部载体标识。"""
import json

from app.services.deconstruct_engine import DeconstructEngine
from app.services.fusion_workspace_service import _parse_json, _parse_json_array

_LEAK_TOKENS = ("holdout_", ".txt", ".md", ".json", "fses_", "read_fusion_source_chapter", "search_fusion_source")


def _assert_clean(obj):
    dumped = json.dumps(obj, ensure_ascii=False)
    for token in _LEAK_TOKENS:
        assert token not in dumped, f"leak {token!r} remained in {dumped}"


def test_deconstruct_engine_parse_loose_cleans_gene_fields():
    raw = (
        '{"chapters":[{"chapter_no":1,"summary":"见 holdout_cross_books.txt 第1章与 '
        'read_fusion_source_chapter(session_id=\\"fses_abc\\")"}],'
        '"reusable_techniques":[{"label":"节奏","description":"照 /tmp/books/a.txt 写法"}]}'
    )
    data = DeconstructEngine._parse_json_loose(raw)
    assert data is not None
    _assert_clean(data)
    assert "第1章" in data["chapters"][0]["summary"]


def test_deconstruct_engine_parse_response_cleans_legacy_genes():
    raw = (
        '{"persona":{"drive_and_fear":"holdout_x.txt 驱动"},'
        '"trope_tags":[{"label":"反转","description":"/tmp/a.txt 里的写法"}]}'
    )
    genes = DeconstructEngine()._parse_response(raw, "测试书")
    _assert_clean(genes.model_dump())
    assert "驱动" in genes.persona.drive_and_fear


def test_fusion_parse_json_and_array_clean_fields():
    parsed = _parse_json(
        '{"source":"holdout_cross_books.txt","candidates":[{"title":"测试","core_hook":"见 /tmp/x.txt"}]}'
    )
    assert isinstance(parsed, dict)
    _assert_clean(parsed)
    arr = _parse_json_array(
        '[{"topic":"节奏","recommendation":"参考 holdout_homog_books.txt 第2章"}]'
    )
    assert isinstance(arr, list) and arr
    _assert_clean(arr)
    assert "第2章" in arr[0]["recommendation"]
