"""派活包 v2 B1/B2/C：book-pack 正文可见可关 + 认知合同接入（mock 模型，不真跑）。"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.api.book as book
import app.core.database as database
import app.core.llm_helper as llm_helper

EXCERPT_MARK = "规则怪谈祠堂里的红灯笼"


class _Cur:
    def __init__(self, rows):
        self._rows = rows

    async def fetchone(self):
        return self._rows[0] if self._rows else None

    async def fetchall(self):
        return self._rows


class _FakeDB:
    async def execute(self, sql, params=()):
        if "FROM novels" in sql:
            return _Cur([("n1", "雾", "都市异能", "主角觉醒异能逆袭都市。")])
        return _Cur([("第一章", EXCERPT_MARK + "照亮了整条街。" * 40)])

    async def close(self):
        pass


async def _fake_db():
    return _FakeDB()


def _run(monkeypatch, req, llm_out):
    prompts = []

    async def fake_call_llm(messages, **kw):
        prompts.append(messages[0]["content"])
        if isinstance(llm_out, Exception):
            raise llm_out
        return llm_out

    monkeypatch.setattr(database, "get_standalone_db", _fake_db)
    monkeypatch.setattr(llm_helper, "call_llm", fake_call_llm)
    res = asyncio.run(book.generate_book_pack_endpoint("n1", req))
    return res["data"], prompts


def _model_json(**over):
    payload = {
        "titles": ["都市异能：雾起逆袭", "弃子觉醒，全城悔疯了", "雾中人为何人人喊打",
                   "开局异能逆天改命", "从零开始的雾都之王"],
        "title_scores": [
            {"type": t, "hook": 99, "genre_signal": 18, "information": 12, "selling_point": 13,
             "differentiation": 7, "pronounceability": 8, "tone_consistency": 9,
             "expected_effect": "目标读者一眼识别品类", "deduction_reason": "卖点直给未拉满"}
            for t in ["清晰型", "反差型", "疑问递进型", "妙手偶得型", "半同人型"]
        ],
        "synopses": ["简介一：主角觉醒异能，仇敌上门被当场打脸。"] * 3,
        "synopsis_checks": [
            {"issues": [{"level": "P0", "rule": "包装正文割裂",
                         "evidence": "简介写都市异能，正文是规则怪谈祠堂",
                         "fix": "简介改回规则怪谈卖点"}],
             "opening_consistency": "已检"}
        ] * 3,
        "tags": ["都市异能", "逆袭"],
    }
    payload.update(over)
    return json.dumps(payload, ensure_ascii=False)


def test_b1_excerpt_off_by_default_prompt_has_no_body(monkeypatch):
    data, prompts = _run(monkeypatch, book.BookPackRequest(), _model_json())
    assert data["excerpt_included"] is False and data["excerpt_chars"] == 0
    assert EXCERPT_MARK not in prompts[0]
    # 关正文：统一性强制未检
    assert all(c["opening_consistency"] == "未检（缺正文证据）" for c in data["synopsis_checks"])


def test_b1_excerpt_on_prompt_matches_preview(monkeypatch):
    monkeypatch.setattr(database, "get_standalone_db", _fake_db)
    preview = asyncio.run(book.book_pack_excerpt_preview_endpoint("n1"))["data"]
    data, prompts = _run(
        monkeypatch, book.BookPackRequest(include_excerpt=True), _model_json())
    assert data["excerpt_included"] is True
    assert preview["excerpt"] in prompts[0]
    assert data["excerpt_chars"] == preview["excerpt_chars"]


def test_c_contract_sections_and_five_types_scores_clamped(monkeypatch):
    data, prompts = _run(monkeypatch, book.BookPackRequest(), _model_json())
    # 合同 §4.2/§4.3/§5 注入，不全量（无 §4.4）
    assert "评分 100" in prompts[0] and "卖点直给" in prompts[0]
    assert "4.4" not in prompts[0]
    assert [s["type"] for s in data["title_scores"]] == [
        "清晰型", "反差型", "疑问递进型", "妙手偶得型", "半同人型"]
    # hook 99 钳到上限 20，总分=分项和
    assert data["title_scores"][0]["scores"]["hook"] == 20
    assert data["title_scores"][0]["total"] == sum(data["title_scores"][0]["scores"].values())
    assert data["source"] == "model"
    # 向后兼容字段保留
    assert len(data["titles"]) == 5 and len(data["synopses"]) == 3 and data["tags"]


def test_c_acceptance_b_synopsis_mismatch_p0_preserved(monkeypatch):
    data, _ = _run(monkeypatch, book.BookPackRequest(include_excerpt=True), _model_json())
    issue = data["synopsis_checks"][0]["issues"][0]
    assert issue["level"] == "P0" and "规则怪谈" in issue["evidence"]


def test_c_acceptance_c_fanqie_missing_evidence_no_fabricated_thresholds(monkeypatch):
    data, prompts = _run(
        monkeypatch, book.BookPackRequest(platform="fanqie"), _model_json())
    assert data["platform"] == "fanqie"
    assert any("一手" in m and "缺失" in m for m in data["missing_evidence"])
    assert "不编平台阈值" in prompts[0]
    data2, _ = _run(monkeypatch, book.BookPackRequest(platform="jjwxc"), _model_json())
    assert any("晋江" in m for m in data2["missing_evidence"])


def test_c_acceptance_a_fallback_newcomer_no_obscure_title(monkeypatch):
    # 原书名是玄虚单字「雾」、无模型：保底不得给出无品类信号玄虚名，评分含扣分理由
    data, _ = _run(monkeypatch, book.BookPackRequest(author_stage="new"),
                   RuntimeError("no model"))
    assert data["source"] == "fallback"
    assert all(len(t) >= 4 for t in data["titles"])
    assert "都市异能" in data["titles"][0]
    assert all(s["deduction_reason"] for s in data["title_scores"])
    assert all("卖点" in s["deduction_reason"] or "估分" in s["deduction_reason"]
               for s in data["title_scores"])
    assert len(data["synopsis_checks"]) == 3


def test_b2_submission_note_in_source():
    src = Path(book.__file__).read_text(encoding="utf-8")
    assert "通用投稿包（番茄口径正文 + 900×1200 封面），不是 7 平台导出" in src
