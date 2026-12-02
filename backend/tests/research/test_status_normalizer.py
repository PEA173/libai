"""
Test: Status Normalizer V3 — 跨平台状态标准化
"""
import pytest
from app.services.research.status_normalizer import normalize_status, NormalizedStatus
from app.services.research.structured_extractor import extract_structured_metadata

def test_active_lianzai():
    norm, raw = normalize_status("状态：连载")
    assert norm == NormalizedStatus.ACTIVE
    assert raw == "连载"

def test_active_lianzaizhong():
    norm, raw = normalize_status("连载中 · 321万字")
    assert norm == NormalizedStatus.ACTIVE
    assert "连载" in raw

def test_active_update_to_chapter():
    norm, raw = normalize_status("更新至第105章")
    assert norm == NormalizedStatus.ACTIVE
    assert "更新至" in raw

def test_active_lianzai_to_chapter():
    norm, raw = normalize_status("连载至第200章")
    assert norm == NormalizedStatus.ACTIVE

def test_active_gengxin_to_chapter_number():
    norm, raw = normalize_status("更新至105章")
    assert norm == NormalizedStatus.ACTIVE

def test_completed_wanjie():
    norm, raw = normalize_status("状态：完结")
    assert norm == NormalizedStatus.COMPLETED
    assert raw == "完结"

def test_completed_yiwanjie():
    norm, raw = normalize_status("已完结 · 完结作品")
    assert norm == NormalizedStatus.COMPLETED

def test_paused_zanting():
    norm, raw = normalize_status("暂停")
    assert norm == NormalizedStatus.PAUSED

def test_paused_tinggeng():
    norm, raw = normalize_status("作者 停更 中")
    assert norm == NormalizedStatus.PAUSED

def test_paused_zanting_update():
    norm, raw = normalize_status("暂停更新")
    assert norm == NormalizedStatus.PAUSED

def test_unknown_empty():
    norm, raw = normalize_status("")
    assert norm == NormalizedStatus.UNKNOWN
    assert raw is None

def test_unknown_unrelated():
    norm, raw = normalize_status("暂无信息 热门推荐")
    assert norm == NormalizedStatus.UNKNOWN

def test_last_occurrence_priority():
    # 同时含 连载 和 完结，以最后出现为准
    norm, raw = normalize_status("连载 中 … 已完结")
    assert norm == NormalizedStatus.COMPLETED
    norm2, raw2 = normalize_status("已完结 … 又开始 连载中")
    assert norm2 == NormalizedStatus.ACTIVE

def test_platform_qidian_lianzai():
    content = "分类：都市高武 作者：测试 状态：连载中 321.9万字"
    meta = extract_structured_metadata("https://www.qidian.com/book/1", content, "Test")
    assert meta["normalized_status"] == "ACTIVE"
    assert meta["status"] == "连载"
    assert meta["status_raw"] in ["连载中", "连载"]

def test_platform_fanqie_update():
    content = "番茄小说 都市高武 更新至第105章 作者：xxx"
    meta = extract_structured_metadata("https://fanqienovel.com/page/123", content, "Test")
    assert meta["normalized_status"] == "ACTIVE"

def test_platform_qimao_completed():
    content = "七猫小说 已完结 194万字"
    meta = extract_structured_metadata("https://www.qimao.com/shuku/1", content, "Test")
    assert meta["normalized_status"] == "COMPLETED"
    assert meta["status"] == "完结"

def test_platform_paused():
    content = "暂停更新 作者：xxx"
    meta = extract_structured_metadata("https://www.qidian.com/book/1", content, "Test")
    assert meta["normalized_status"] == "PAUSED"
    assert meta["status"] == "暂停"

def test_unknown_not_inferred_as_active():
    # UNKNOWN 禁止推断成 ACTIVE
    from app.services.research.models import Candidate, FilterResult, FilterVerdict
    from app.services.research.candidate_filter import evaluate_candidate
    cand = Candidate(title="都市高武A", snippet="都市 高武 小说", url="https://www.qidian.com/book/1", metadata={"normalized_status": "UNKNOWN", "has_structured": True, "original_page": "暂无状态"})
    verdict = evaluate_candidate(cand, ["连载"], "找 连载 都市高武")
    assert verdict.result.value == "UNKNOWN"
    assert verdict.result.value != "PASS"

def test_filter_active_pass_paused_fail():
    from app.services.research.models import Candidate
    from app.services.research.candidate_filter import evaluate_candidate
    # ACTIVE → PASS
    cand_active = Candidate(title="A", snippet="都市 高武", url="https://www.qidian.com/book/1", metadata={"normalized_status": "ACTIVE", "has_structured": True, "original_page": "连载中", "status": "连载", "status_raw": "连载中"})
    v1 = evaluate_candidate(cand_active, ["连载"], "找 连载 都市高武")
    assert v1.result.value == "PASS"
    # PAUSED → FAIL
    cand_paused = Candidate(title="B", snippet="都市 高武", url="https://www.qidian.com/book/2", metadata={"normalized_status": "PAUSED", "has_structured": True, "original_page": "暂停更新", "status": "暂停", "status_raw": "暂停"})
    v2 = evaluate_candidate(cand_paused, ["连载"], "找 连载 都市高武")
    assert v2.result.value == "FAIL"
    # COMPLETED → FAIL
    cand_comp = Candidate(title="C", snippet="都市 高武", url="https://www.qidian.com/book/3", metadata={"normalized_status": "COMPLETED", "has_structured": True, "original_page": "已完结"})
    v3 = evaluate_candidate(cand_comp, ["连载"], "找 连载 都市高武")
    assert v3.result.value == "FAIL"

def test_accuracy_overall():
    cases = [
        ("连载中", "ACTIVE"),
        ("连载", "ACTIVE"),
        ("更新至第105章", "ACTIVE"),
        ("连载至第200章", "ACTIVE"),
        ("完结", "COMPLETED"),
        ("已完结", "COMPLETED"),
        ("暂停", "PAUSED"),
        ("停更", "PAUSED"),
        ("暂停更新", "PAUSED"),
        ("未知文案", "UNKNOWN"),
        ("", "UNKNOWN"),
        ("更新至105章", "ACTIVE"),
        ("已完本", "COMPLETED"),
        ("暂停连载", "PAUSED"),
    ]
    correct = 0
    for raw, expected in cases:
        norm, _ = normalize_status(raw)
        if norm.value == expected:
            correct += 1
    assert correct / len(cases) >= 0.95
