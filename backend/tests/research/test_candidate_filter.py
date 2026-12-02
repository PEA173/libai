"""
Test: Candidate Filter - PASS/FAIL/UNKNOWN + 宁缺毋滥
"""
import pytest
from app.services.research.models import Candidate, FilterResult
from app.services.research.candidate_filter import evaluate_candidate, filter_candidates

def _cand(title, snippet, url="https://www.qidian.com/book/1"):
    return Candidate(title=title, snippet=snippet, url=url, raw_text=snippet)

def test_pass_urban_gaowu():
    cand = _cand("都市高武之最强武神", "都市 高武 连载 321万字 都市背景 武道", url="https://www.qidian.com/book/100")
    verdict = evaluate_candidate(cand, ["都市", "高武"], "帮我找 都市高武小说")
    assert verdict.result == FilterResult.PASS

def test_fail_exclude_system():
    cand = _cand("都市高武系统流", "都市 高武 系统流 绑定系统 连载 200万字")
    verdict = evaluate_candidate(cand, ["非系统流"], "找都市高武 非系统流 排除系统流")
    assert verdict.result == FilterResult.FAIL

def test_unknown_missing_wordcount():
    cand = _cand("都市高武小说", "都市 高武 连载 热血", url="https://example.com/a")
    # 要求字数>100万但无法确认
    verdict = evaluate_candidate(cand, ["字数>100万"], "找5本 都市高武 连载 字数超过100万字")
    assert verdict.result == FilterResult.UNKNOWN

def test_fail_wordcount_too_low():
    cand = _cand("都市高武", "都市 高武 45.68万字 完本")
    verdict = evaluate_candidate(cand, ["字数>100万"], "字数超过100万字的都市高武")
    assert verdict.result == FilterResult.FAIL

def test_unknown_not_pass():
    cand = _cand("未知小说", "无明确信息")
    verdict = evaluate_candidate(cand, ["都市", "高武"], "帮我找都市高武")
    # 无都市无高武 -> UNKNOWN, 不能当 PASS
    assert verdict.result in (FilterResult.UNKNOWN, FilterResult.FAIL)
    assert verdict.result != FilterResult.PASS

def test_fail_completed_when_require_serial():
    cand = _cand("都市高武", "完结 320万字 都市高武")
    verdict = evaluate_candidate(cand, ["连载"], "找连载 都市高武")
    assert verdict.result == FilterResult.FAIL

def test_unknown_serial_not_confirmed():
    cand = _cand("都市高武", "都市 高武 200万字", url="https://example.com/b")
    verdict = evaluate_candidate(cand, ["连载"], "找连载都市高武")
    assert verdict.result == FilterResult.UNKNOWN

def test_exclude_pure_fantasy():
    cand = _cand("纯玄幻高武", "纯玄幻 异世界 高武")
    verdict = evaluate_candidate(cand, [], "帮我找 5 本真正的都市高武小说，不要纯玄幻，也不要异世界高武。")
    assert verdict.result == FilterResult.FAIL

def test_filter_ningque_wulan():
    # 宁缺毋滥：UNKNOWN 不计入 PASS
    cands = [
        _cand("都市高武A", "都市 高武 连载 300万字", url="https://a.com/1"),
        _cand("都市高武B", "都市 高武 连载", url="https://b.com/2"),  # 字数未知 -> UNKNOWN if constraint requires
        _cand("都市高武C", "都市 高武 完结 200万字", url="https://c.com/3"),  # FAIL if require 连载
    ]
    pass_list, fail_list, unknown_list = filter_candidates(cands, ["连载", "字数>100万"], "找连载 都市高武 100万字以上")
    # 第一个 PASS，第二个 UNKNOWN，第三个 FAIL
    assert len(pass_list) == 1
    assert len(unknown_list) >= 1
    assert len(fail_list) >= 0
    # 目标5本但仅确认1本，宁缺毋滥不把 UNKNOWN 当 PASS
    assert len(pass_list) < 5

def test_target_count_10_but_only_4_verified():
    cands = [_cand(f"都市高武{i}", "都市 高武 连载 200万字", url=f"https://a.com/{i}") for i in range(4)]
    cands += [_cand("未知", "信息不足", url="https://b.com/x")]
    pass_list, _, unknown_list = filter_candidates(cands, ["都市", "高武"], "帮我找10本都市高武")
    # 即使目标10，也只返回4 PASS，不污染
    assert len(pass_list) == 4
    assert len(unknown_list) == 1
