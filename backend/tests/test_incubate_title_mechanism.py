"""T-199 起名机制改造的验收测试（a..l + m..q，全部真跑）。

覆盖五处改造：
1. 书名前移的钩子三问：缺项 title_ready=False、齐全 True，且三项**原样全给**进提示词；
2. 候选分两批：第一批 5 条精修，再补 7 条 —— 与已有去重且相似度低于闸门；
3. 参考书名槽：候选不得同名/一字之差，提示词里**一个字的原文都没有**（只有结构指纹）；
4. 改名不追问：只说「改书名」也给新值 + 非空依据；
5. 虚拟读者投票 + 融合：人设只能来自榜池语料，语料不够/模型不可用都显式 unavailable、不造票。

数据支撑纪律的测试（m..q）单独一组：榜池空/太小/太旧都必须明确不可用；
禁用列（weekly_clicks/heat/rating/collection_count 等自填假指标）不许参与人设与权重。
"""
import json
import re
import sqlite3
from typing import Any, Dict, List, Optional

import pytest
from unittest.mock import AsyncMock, patch

from app.api.incubate import (
    GenerateStageRequest,
    IncubateContext,
    TitleHook,
    TitleHookRequest,
    TitleRenameRequest,
    TitleVoteBrief,
    TitleVoteRequest,
    TitleVoterConfig,
    generate_stage,
    title_hook_check,
    title_rename,
    title_vote,
)
from app.services import title_review as tr
from app.services.title_hooks import (
    compose_rename_fallback,
    dedupe_against,
    hook_prompt_block,
    hook_state,
    normalize_reference_titles,
    reference_fingerprint,
)

CATEGORY = "都市高武"


# ---------- 夹具工具 ----------

def point_corpus(monkeypatch, path) -> None:
    """把商业基准层 + 人设层都指到某份 crawler.db（两处都按调用时读 paths）"""
    from app.core import paths

    monkeypatch.setattr(paths, "CRAWLER_DB_PATH", path)
    from app.services import commercial_benchmark as cb

    for name in ("_EVIDENCE_CACHE", "_BOARD_INTRO_CACHE", "_BOARD_TITLE_CACHE",
                 "_BOARD_EN_CACHE", "_VOICE_RATE_CACHE", "_TITLE_RATE_CACHE"):
        getattr(cb, name, {}).clear()
    if hasattr(cb, "_VOICE_SAMPLE_N"):
        cb._VOICE_SAMPLE_N[0] = 0


def make_pool(path, books: List[Dict[str, Any]]) -> None:
    """造一份最小可用的榜池（列与 snapshot 一致 + status/tags/gender，便于验证列纪律）"""
    con = sqlite3.connect(str(path))
    con.execute(
        "create table ranking_books (book_id text, rank integer, rank_type text, name text,"
        " category text, words integer, status text, tags text, gender text,"
        " description text, updated_at text)"
    )
    rows = []
    for i, b in enumerate(books, 1):
        rows.append((
            b.get("book_id") or "b%d" % i, b.get("rank", i), b.get("rank_type", "阅读榜"),
            b["name"], b.get("category", CATEGORY), b.get("words", 1_200_000),
            b.get("status", "连载中"), b.get("tags", "[]"), b.get("gender", "male"),
            b.get("description", ""), b.get("updated_at", "2026-10-28 10:00:00.000000"),
        ))
    con.executemany("insert into ranking_books values (%s)" % ",".join("?" * 11), rows)
    con.commit()
    con.close()


def _ctx(**kw) -> IncubateContext:
    bp = {"channel": "男频", "category": CATEGORY, "title": "旧书名", **kw}
    return IncubateContext(blueprint=bp)


def _cand(title: str, formula: str = "A 直球流", **kw) -> Dict[str, Any]:
    return {"title": title, "formula": formula, "hook": "钩子", "image": "", **kw}


async def _run_title(cands, ctx: Optional[IncubateContext] = None, **req_kw) -> Dict[str, Any]:
    async def fake(messages, **kwargs):
        return json.dumps(cands, ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        res = await generate_stage(
            GenerateStageRequest(stage="title", context=ctx or _ctx(), **req_kw)
        )
    return res["data"]


class AskRecorder:
    """投票桩：按人设自己的偏好挑一个候选，并把收到的 messages 记下来"""

    def __init__(self, picker=None):
        self.calls: List[List[Dict[str, str]]] = []
        self.picker = picker

    def __call__(self, messages, **kwargs):
        self.calls.append(messages)
        return self.picker(messages) if self.picker else _default_pick(messages)


def _persona_line(messages) -> str:
    text = messages[-1]["content"]
    m = re.search(r"阅读偏好（来自榜池真实分布）：(.+?)。", text)
    return m.group(1) if m else "未知"


def _candidates_in_prompt(messages):
    return re.findall(r"^候选 (\d+)：《(.+?)》(?:｜简介：(.+))?$", messages[-1]["content"], re.M)


def _default_pick(messages) -> str:
    cands = _candidates_in_prompt(messages)
    taste = _persona_line(messages)
    idx = len(taste) % max(1, len(cands))
    return json.dumps({"chosenIndex": int(cands[idx][0]),
                       "reason": "我常看%s，这条最对我口味" % taste.split("、")[0]},
                      ensure_ascii=False)


async def _run_vote(monkeypatch, tmp_path, candidates, picker=None, **kw) -> Dict[str, Any]:
    rec = AskRecorder(picker)
    with patch("app.api.incubate._call_llm_active", new=AsyncMock(side_effect=rec)):
        res = await title_vote(TitleVoteRequest(
            candidates=candidates,
            brief=TitleVoteBrief(category=CATEGORY, channel="男频",
                                 sell_point="开局签到就能把功法卖钱",
                                 core_conflict="凡人靠卖功法对抗世家",
                                 hook_world="高武都市的武考与武馆"),
            **kw,
        ))
    res["data"]["_ask_calls"] = rec.calls
    return res["data"]


# ---------- a. 钩子三问 ----------

@pytest.mark.asyncio
async def test_a_钩子缺项则title_ready_false_齐全则true():
    part = await title_hook_check(TitleHookRequest(
        context=IncubateContext(blueprint={}),
        title_hook=TitleHook(stage="高武都市的武考", hook="能把功法挂到交易行卖钱"),
    ))
    assert part["data"]["title_ready"] is False
    assert part["data"]["missing"] == ["核心对立或卖点"]

    full = await title_hook_check(TitleHookRequest(
        title_hook=TitleHook(stage="高武都市的武考", hook="能把功法挂到交易行卖钱",
                             conflict="凡人卖功法对抗世家垄断"),
    ))
    assert full["data"]["title_ready"] is True
    assert full["data"]["missing"] == []

    # 生成侧也要带这个状态（不是只有那个查询端点知道）
    data = await _run_title([_cand("开局卖功法，世家跪着求我")],
                            title_hook=TitleHook(stage="武考", hook="", conflict=""))
    assert data["title_ready"] is False
    assert data["title_hook_missing"] == ["能力或资源钩子", "核心对立或卖点"]


@pytest.mark.asyncio
async def test_a2_钩子三项原样全给不截断():
    long_conflict = "凡人只能靠把功法卖给世家换取武考名额" * 20
    block = hook_prompt_block({"stage": "高武都市", "hook": "功法交易行", "conflict": long_conflict})
    assert long_conflict in block, "钩子被截断了：书名会落不到卖点上"
    captured: List[str] = []

    async def fake(messages, **kwargs):
        captured.append(messages[-1]["content"])
        return json.dumps([_cand("开局卖功法换武考名额")], ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        await generate_stage(GenerateStageRequest(
            stage="title", context=_ctx(),
            title_hook=TitleHook(stage="高武都市", hook="功法交易行", conflict=long_conflict),
        ))
    assert long_conflict in captured[0]


# ---------- b. 候选分两批 ----------

@pytest.mark.asyncio
async def test_b_第一批五条_补七条与已有去重且相似度低于闸门():
    nine = [_cand("开局卖功法，第%d天买下武馆" % i) for i in range(1, 10)]
    # T-248：分批是调用方显式要的，不传 title_batch 时返回完整集（见 test_r_*），
    # 所以这里必须显式带 title_batch="first" 才走第一批收口。
    first = await _run_title(nine, title_batch="first")
    assert first["title_batch"] == "first"
    assert first["title_batch_count"] == 5
    assert len(first["candidates"]) == 5
    assert len(first["batch_dropped"]) == 4

    existing = [c["title"] for c in first["candidates"]]
    supplement_payload = [
        _cand(existing[0]),                     # 同名
        _cand(existing[1][:-1] + "关"),          # 一字之差（同长度只改一个字）
        _cand("开局卖功法，第9天买下武馆"),        # 与 existing[0] 高度相似
        _cand("我把武考名额挂到交易行卖了三百万"),
        _cand("凡人武考：卖功法卖到世家破产"),
        _cand("功法回收：武馆老板跪求我别卖了"),
        _cand("武考倒计时七天，我把功法卖成霸权"),
        _cand("开局一座功法铺，武考状元来进货"),
        _cand("卖功法换武馆：江城世家的噩梦"),
        _cand("武馆拍卖会：我拿功法当筹码"),
    ]
    second = await _run_title(supplement_payload, title_batch="supplement",
                              existing_titles=existing)
    assert second["title_batch"] == "supplement"
    kept = [c["title"] for c in second["candidates"]]
    assert len(kept) == 7, "补批最多 7 条：%r" % kept
    assert not (set(kept) & set(existing)), "补批不许与已有候选同名"
    dropped_titles = {d["title"] for d in second["batch_dropped"]}
    assert existing[0] in dropped_titles and existing[1][:-1] + "关" in dropped_titles
    for i in range(len(kept)):
        for j in range(i + 1, len(kept)):
            assert tr.similarity(kept[i], kept[j]) < tr.REF_CLASH_THRESHOLD


def test_b2_补批去重口径_同名一字之差高度相似都丢():
    existing = ["开局卖功法，第1天买下武馆"]
    payload = [
        _cand("开局卖功法，第1天买下武馆"),
        _cand("开局卖功法，第1天买下武关"),
        _cand("我把武考名额挂到交易行卖了三百万"),
    ]
    out = dedupe_against(existing, payload)
    assert [c["title"] for c in out["kept"]] == ["我把武考名额挂到交易行卖了三百万"]
    assert {d["reason"] for d in out["dropped"]} == {"同名", "一字之差"}


# ---------- c. 参考书名槽 ----------

@pytest.mark.asyncio
async def test_c_参考书名只进指纹_不进提示词原文():
    refs = ["开局签到：我在末世杀疯了", "我把宗门藏进深山里"]
    captured: List[str] = []

    async def fake(messages, **kwargs):
        captured.append(messages[-1]["content"])
        return json.dumps([_cand("开局卖功法，第3天买下武馆")], ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        data = await generate_stage(GenerateStageRequest(
            stage="title", context=_ctx(), reference_titles=refs,
        ))
    prompt = captured[0]
    for ref in refs:
        assert ref not in prompt, "参考书名原文进了提示词：%r" % ref
        assert ref.replace("：", "") not in prompt
    assert "参考书名结构指纹" in prompt and "只给数字" in prompt
    fp = data["data"]["reference_fingerprint"]
    assert fp["available"] is True and fp["count"] == 2
    assert fp["length"]["p50"] > 0

    # 硬闸门：同名 / 一字之差 / 换皮都不许过
    guards = tr.guards_report(
        [_cand(refs[0]), _cand("我把宗门藏进深山外"), _cand("开局签到：我在末世杀掉了神")],
        refs, [],
    )
    kinds = {h["kind"] for h in guards["dup_hit"]}
    assert "同名" in kinds and "一字之差" in kinds


def test_c2_参考书名归一与指纹口径():
    assert normalize_reference_titles(["《开局签到》", "开局签到", "", "  我把宗门藏进深山  "]) == [
        "开局签到", "我把宗门藏进深山"]
    fp = reference_fingerprint(["开局签到" * 3])
    assert fp["count"] == 1 and fp["length"]["p50"] == 12


# ---------- d. 改名不追问 ----------

@pytest.mark.asyncio
async def test_d_改名未给值_不追问且给新名与非空依据():
    async def fake(messages, **kwargs):
        return json.dumps({"title": "武考倒计时：我把功法卖成硬通货",
                           "basis": "按类型「都市高武」与核心对立「凡人卖功法对抗世家」自拟，保留卖功法这个爽点。"},
                          ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        res = await title_rename(TitleRenameRequest(
            context=IncubateContext(
                blueprint={"category": CATEGORY, "title": "旧书名",
                           "title_hook": {"stage": "武考", "hook": "功法交易行", "conflict": "世家垄断"},
                           "one_line": "凡人靠卖功法换武考名额"},
                stage_contents={"outline": {"fields": {"core_conflict": "凡人卖功法对抗世家垄断"}}},
            ),
            current_title="旧书名",
            instruction="改书名",  # 只说这一句，没有目标值
        ))
    data = res["data"]
    assert data["asked_question"] is False
    assert data["title"] and data["title"] != "旧书名"
    assert data["basis"].strip()
    assert "？" not in data["basis"], "依据里不许出现追问口吻"


@pytest.mark.asyncio
async def test_d2_改名模型不可用也要给可用值():
    with patch("app.api.incubate._call_llm_active",
               new=AsyncMock(side_effect=RuntimeError("model down"))):
        res = await title_rename(TitleRenameRequest(
            context=IncubateContext(
                blueprint={"category": CATEGORY, "title": "旧书名",
                           "one_line": "凡人靠卖功法换武考名额"},
                stage_contents={"outline": {"fields": {"core_conflict": "凡人卖功法对抗世家垄断"}}},
            ),
            current_title="旧书名",
            instruction="改书名",
        ))
    data = res["data"]
    assert data["title"] and data["basis"].strip()
    assert data["source"] == "local"


def test_d3_改名本地兜底产出可读值():
    fb = compose_rename_fallback({"category": "都市高武", "core_conflict": "凡人卖功法对抗世家垄断",
                                  "current_title": "旧书名"})
    assert fb["title"] and len(fb["title"]) <= 15
    assert "都市高武" in fb["basis"]


# ---------- e/f/g. 投票本体（用真榜快照语料） ----------

@pytest.mark.asyncio
async def test_e_vote六个选民各有票与理由_tally合计等于六(board_corpus_path, monkeypatch, tmp_path):
    point_corpus(monkeypatch, board_corpus_path)
    data = await _run_vote(monkeypatch, tmp_path, [
        _cand("开局卖功法，第3天买下武馆"),
        _cand("武考倒计时：我把功法卖成硬通货"),
        _cand("凡人武馆，我靠卖功法横推江城"),
    ])
    assert data["unavailable"] is None
    assert len(data["voters"]) == 6
    for v in data["voters"]:
        assert isinstance(v["chosenIndex"], int)
        assert v["reason"].strip()
    assert sum(t["votes"] for t in data["tally"]) == 6
    assert set(data["guards"]) >= {"dup_hit", "similarity", "quota_check"}
    assert data["weights"]["w_local"] == 0.6 and data["weights"]["w_vote"] == 0.4
    assert data["persona_source"]["kind"] == "board_corpus"
    assert data["persona_source"]["pool_size"] == 2210
    assert "画像抽样" in data["disclaimer"] and "不是真实读者" in data["disclaimer"]


@pytest.mark.asyncio
async def test_f_可重复性_同一批候选与固定人设两次票数差不超过一(board_corpus_path, monkeypatch, tmp_path):
    point_corpus(monkeypatch, board_corpus_path)
    cands = [
        _cand("开局卖功法，第3天买下武馆"),
        _cand("武考倒计时：我把功法卖成硬通货"),
        _cand("凡人武馆，我靠卖功法横推江城"),
    ]
    a = await _run_vote(monkeypatch, tmp_path, cands)
    b = await _run_vote(monkeypatch, tmp_path, cands)
    tally_a = {t["index"]: t["votes"] for t in a["tally"]}
    tally_b = {t["index"]: t["votes"] for t in b["tally"]}
    for idx in set(tally_a) | set(tally_b):
        assert abs(tally_a.get(idx, 0) - tally_b.get(idx, 0)) <= 1

    # 一个选民翻票：票数差同样必须 <=1（不能因为一次抖动整榜重排）
    seen = {"n": 0}

    def flip(messages):
        cands_in = _candidates_in_prompt(messages)
        taste = _persona_line(messages)
        seen["n"] += 1
        idx = len(taste) % max(1, len(cands_in))
        if seen["n"] == 1:                      # 只让一个选民改主意
            idx = (idx + 1) % max(1, len(cands_in))
        return json.dumps({"chosenIndex": int(cands_in[idx][0]),
                           "reason": "我常看%s，翻票" % taste.split("、")[0]}, ensure_ascii=False)

    c = await _run_vote(monkeypatch, tmp_path, cands, picker=flip)
    tally_c = {t["index"]: t["votes"] for t in c["tally"]}
    for idx in set(tally_a) | set(tally_c):
        assert abs(tally_a.get(idx, 0) - tally_c.get(idx, 0)) <= 1


@pytest.mark.asyncio
async def test_g_title_intro权重_书名差简介好的不该被选中(board_corpus_path, monkeypatch, tmp_path):
    point_corpus(monkeypatch, board_corpus_path)
    cands = [
        {"title": "浮世清欢", "intro": "开局满级，百倍返还，杀疯了，碾压全场，全网震惊", "formula": "A"},
        {"title": "开局满级：我64天赚够百亿", "intro": "他开了家小店。", "formula": "C"},
    ]

    def reader(weights):
        def pick(messages):
            blocks = _candidates_in_prompt(messages)
            best, best_score = 0, -999
            for idx, title, intro in blocks:
                t_score = 0
                if re.search(r"\d", title):
                    t_score += 2
                if re.search(r"开局|满级|百亿|系统", title):
                    t_score += 2
                if re.search(r"清欢|浮世|微光|岁月|归途", title):
                    t_score -= 3
                i_score = sum(1 for w in ("满级", "百亿", "杀疯", "碾压", "震惊") if w in (intro or ""))
                score = weights[0] * t_score + weights[1] * i_score
                if score > best_score:
                    best, best_score = int(idx), score
            return json.dumps({"chosenIndex": best, "reason": "我常看都市高武，选这条"},
                              ensure_ascii=False)
        return pick

    async def run(weights, mode):
        rec = AskRecorder(reader(weights))
        with patch("app.api.incubate._call_llm_active", new=AsyncMock(side_effect=rec)):
            res = await title_vote(TitleVoteRequest(
                candidates=cands,
                brief=TitleVoteBrief(category=CATEGORY, channel="男频"),
                mode=mode,
            ))
        return res["data"], rec.calls

    data, calls = await run((3, 1), "title_intro")
    assert "书名吸引力 > 简介吸引力 > 类型偏好" in calls[0][-1]["content"]
    assert all(v["chosenIndex"] == 1 for v in data["voters"]), "书名优先时不该选中书名差的那条"

    # 夹具自检：把权重翻成简介优先，同一个读者就会选那条"书名差简介好"的 —— 说明这条测试有区分力
    swapped, _ = await run((1, 3), "title_intro")
    assert all(v["chosenIndex"] == 0 for v in swapped["voters"])

    only, calls_only = await run((3, 1), "title_only")
    assert "简介" not in calls_only[0][-1]["content"].split("候选项：")[-1]


# ---------- h. 模型不可用 ----------

@pytest.mark.asyncio
async def test_h_模型不可用_显式unavailable且不造票(board_corpus_path, monkeypatch, tmp_path):
    point_corpus(monkeypatch, board_corpus_path)

    async def boom(messages, **kwargs):
        raise RuntimeError("nvidia 429 quota exceeded")

    with patch("app.api.incubate._call_llm_active", new=AsyncMock(side_effect=boom)):
        res = await title_vote(TitleVoteRequest(
            candidates=[_cand("开局卖功法，第3天买下武馆"), _cand("武考倒计时：我把功法卖成硬通货")],
            brief=TitleVoteBrief(category=CATEGORY, channel="男频"),
        ))
    data = res["data"]
    assert data["unavailable"]["reason"] == "model_unavailable"
    assert "429" in data["unavailable"]["detail"] or "quota" in data["unavailable"]["detail"]
    assert data["tally"] == [] and data["fusion"] == []
    assert all(v["chosenIndex"] is None for v in data["voters"])


# ---------- i. 融合可复算 ----------

@pytest.mark.asyncio
async def test_i_fusion可用公式复算(board_corpus_path, monkeypatch, tmp_path):
    point_corpus(monkeypatch, board_corpus_path)
    data = await _run_vote(monkeypatch, tmp_path, [
        _cand("开局卖功法，第3天买下武馆"),
        _cand("武考倒计时：我把功法卖成硬通货"),
        _cand("凡人武馆，我靠卖功法横推江城"),
    ])
    local = {row["index"]: row for row in data["local_scores"]}
    votes = {t["index"]: t["votes"] for t in data["tally"]}
    max_votes = max(votes.values()) if votes else 0
    for row in data["fusion"]:
        if not row["admitted"]:
            continue
        i = row["index"]
        l_score = round(local[i]["score"] / local[i]["max_score"], 4)
        v_norm = round(votes.get(i, 0) / max_votes, 4) if max_votes else 0.0
        assert row["local_score"] == l_score
        assert row["vote_norm"] == v_norm
        assert row["final"] == round(0.6 * l_score + 0.4 * v_norm, 4)
        assert "0.6" in row["why"] and "0.4" in row["why"]
    assert data["weights"]["formula"] == "final = w_local * local_score + w_vote * vote_norm"


# ---------- j. 榜单书不许混进候选 ----------

@pytest.mark.asyncio
async def test_j_榜单书不得混进候选(board_corpus_path, monkeypatch, tmp_path):
    point_corpus(monkeypatch, board_corpus_path)
    from app.services.commercial_benchmark import board_title_pool

    pool = board_title_pool(CATEGORY)
    assert pool, "语料里该分类必须有在榜书名"
    board_title = pool[0]
    data = await _run_vote(monkeypatch, tmp_path, [
        _cand(board_title),                       # 直接把榜书当候选 = 抄榜
        _cand("开局卖功法，第3天买下武馆"),
    ])
    blocked = data["guards"]["blocked_indexes"]
    assert 0 in blocked, "榜书必须被闸门判负"
    assert any(h["kind"] == "同名" and "榜书" in h["against"] for h in data["guards"]["dup_hit"])
    row0 = next(r for r in data["fusion"] if r["index"] == 0)
    assert row0["admitted"] is False and row0["final"] is None
    # 榜池只做判负与基线：投票提示词里只有用户给的候选，没有别的榜书
    prompt = data["_ask_calls"][0][-1]["content"]
    assert board_title in prompt  # 用户自己把它当候选传进来了
    others = [t for t in pool[1:6] if t != board_title]
    assert all(t not in prompt for t in others), "榜池书名不许被自动塞进候选列表"


# ---------- k. 既有闸门不回归 ----------

@pytest.mark.asyncio
async def test_k_既有撞梗闸门不回归_换皮候选不进推荐(board_corpus_path, monkeypatch):
    point_corpus(monkeypatch, board_corpus_path)
    from app.services.commercial_benchmark import board_title_pool

    pool = board_title_pool("都市高武")
    exact = pool[0]
    clone = exact[:-1] + ("关" if exact[-1] != "关" else "口")   # 换皮：改一个字
    data = await _run_title([_cand(exact), _cand(clone), _cand("开局卖功法，第3天买下武馆")])
    by_title = {c["title"]: c for c in data["candidates"]}
    assert by_title[exact]["recommended"] is False, "榜书原文当候选必须判负（抄榜）"
    assert by_title[clone]["recommended"] is False, "换皮候选必须判负（既有闸门不回归）"
    assert any("撞梗" in d for d in by_title[exact]["missing_detail"])


# ---------- m/n. 语料不足 ----------

@pytest.mark.asyncio
async def test_m_榜池为空_unavailable_pool_empty_且无票(monkeypatch, tmp_path):
    empty = tmp_path / "empty.db"
    make_pool(empty, [])
    point_corpus(monkeypatch, empty)
    data = await _run_vote(monkeypatch, tmp_path, [_cand("开局卖功法，第3天买下武馆")])
    assert data["unavailable"]["reason"] == "pool_empty"
    assert data["voters"] == [] and data["tally"] == [] and data["fusion"] == []
    assert data["personas"] == []


@pytest.mark.asyncio
async def test_n_榜池太小_too_small_补到31本才投票(monkeypatch, tmp_path):
    small = tmp_path / "small.db"
    make_pool(small, [{"name": "榜书%02d号" % i, "category": "都市高武" if i % 2 else "东方仙侠"}
                      for i in range(10)])
    point_corpus(monkeypatch, small)
    data = await _run_vote(monkeypatch, tmp_path, [_cand("开局卖功法，第3天买下武馆")])
    assert data["unavailable"]["reason"] == "pool_too_small"
    assert data["unavailable"]["pool_size"] == 10
    assert data["tally"] == []

    grown = tmp_path / "grown.db"
    make_pool(grown, [{"name": "榜书%02d号" % i,
                       "category": ["都市高武", "东方仙侠", "科幻末世"][i % 3],
                       "rank": i + 1} for i in range(31)])
    point_corpus(monkeypatch, grown)
    data2 = await _run_vote(monkeypatch, tmp_path, [_cand("开局卖功法，第3天买下武馆")])
    assert data2["unavailable"] is None
    assert len(data2["voters"]) == 6
    assert sum(t["votes"] for t in data2["tally"]) == 6


# ---------- o. 固定 seed 完全一致 ----------

@pytest.mark.asyncio
async def test_o_固定seed两次人设与票数完全一致(board_corpus_path, monkeypatch, tmp_path):
    point_corpus(monkeypatch, board_corpus_path)
    cands = [_cand("开局卖功法，第3天买下武馆"), _cand("武考倒计时：我把功法卖成硬通货")]
    a = await _run_vote(monkeypatch, tmp_path, cands)
    b = await _run_vote(monkeypatch, tmp_path, cands)
    assert a["personas"] == b["personas"]
    assert a["tally"] == b["tally"]
    assert a["persona_source"]["seed"] == b["persona_source"]["seed"]


# ---------- p. 禁用列 ----------

@pytest.mark.asyncio
async def test_p_人设与权重不读取自填假指标列(board_corpus_path, monkeypatch, tmp_path):
    point_corpus(monkeypatch, board_corpus_path)
    statements: List[str] = []
    real_connect = sqlite3.connect

    def traced(*args, **kwargs):
        con = real_connect(*args, **kwargs)
        con.set_trace_callback(lambda sql: statements.append(sql))
        return con

    monkeypatch.setattr(sqlite3, "connect", traced)
    await _run_vote(monkeypatch, tmp_path, [_cand("开局卖功法，第3天买下武馆")])
    joined = "\n".join(statements).lower()
    assert "ranking_books" in joined
    for forbidden in tr.FORBIDDEN_COLUMNS:
        assert forbidden not in joined, "禁列 %s 出现在查询里：%s" % (forbidden, forbidden)
    assert "select *" not in joined


# ---------- q. 理由必须落到人设约束上 ----------

@pytest.mark.asyncio
async def test_q_每个选民的理由命中它自己的约束(board_corpus_path, monkeypatch, tmp_path):
    point_corpus(monkeypatch, board_corpus_path)
    data = await _run_vote(monkeypatch, tmp_path, [
        _cand("开局卖功法，第3天买下武馆"),
        _cand("武考倒计时：我把功法卖成硬通货"),
        _cand("凡人武馆，我靠卖功法横推江城"),
    ])
    by_id = {p["id"]: p for p in data["personas"]}
    for v in data["voters"]:
        persona = by_id[v["voter"]]
        assert v["grounded"] is True
        assert any(tok in v["reason"] for tok in persona["constraints"]), v

    # 空话理由要被标出来（不替模型编理由，也不静默当合格）
    async def empty_reason(messages, **kwargs):
        return json.dumps({"chosenIndex": 0, "reason": "这个更吸引我"}, ensure_ascii=False)

    votes = await tr.collect_votes(
        [_cand("开局卖功法，第3天买下武馆")], data["personas"], empty_reason, {}, "title_only")
    assert all(v["grounded"] is False for v in votes["valid"])

# ---------- r. 分批必须是调用方显式要的（T-248 修 T-199 的回归） ----------
# 回归事实：StageAiGenerateButton.tsx 从不发 title_batch，而 _apply_title_batch 无条件
# 硬截 cand_list[:TITLE_BATCH_FIRST]，于是整段提交后用户从「最多 12 条候选」变成「最多 5 条」。

# 12 条两两不撞梗的候选（实测 similarity < 0.38 且无"一字之差"），
# 这样补批用例只需验证"剩余 7 条拿得到"，不被去重规则干扰。
_DISTINCT_12 = [
    "开局卖功法，世家跪求我",
    "武考名额挂到交易行卖",
    "凡人武考，卖功法破产",
    "功法回收，老板跪求别卖",
    "武考倒计时，卖成霸权",
    "开局功法铺，状元来进货",
    "卖功法换武馆，世家噩梦",
    "武馆拍卖会，拿功法当筹码",
    "签到一天，功法卖出天价",
    "高武年代，菜市场卖宗师",
    "一本功法换下整条街",
    "武考没及格，卖功法登顶",
]


def _twelve() -> List[Dict[str, Any]]:
    return [_cand(title) for title in _DISTINCT_12]


@pytest.mark.asyncio
async def test_r_不传title_batch_返回完整候选十二条而不是五条():
    captured: List[str] = []

    async def fake(messages, **kwargs):
        captured.append(messages[-1]["content"])
        return json.dumps(_twelve(), ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        res = await generate_stage(GenerateStageRequest(stage="title", context=_ctx()))
    data = res["data"]
    assert len(data["candidates"]) == 12, "不传 title_batch 必须是完整集，实际 %d 条" % len(
        data["candidates"]
    )
    assert data["title_batch_count"] == 12
    assert data["title_batch"] == "", "没分批时状态字段不该谎报 first"
    assert data["batch_dropped"] == [], "没分批就不许丢候选"
    assert data["title_total_target"] == 12
    # 提示词层面也不许留第一批收口：模型看见「只要 5 条」就自己只交 5 条
    assert "本轮是第一批" not in captured[0] and "只要 5 条" not in captured[0]


@pytest.mark.asyncio
async def test_r2_传title_batch五_第一批五条且补批能拿到剩余七条():
    captured: List[str] = []

    async def fake(messages, **kwargs):
        captured.append(messages[-1]["content"])
        return json.dumps(_twelve(), ensure_ascii=False)

    with patch("app.api.incubate.call_llm", new=AsyncMock(side_effect=fake)):
        first = (await generate_stage(GenerateStageRequest(
            stage="title", context=_ctx(), title_batch="5",   # 数字口径也认
        )))["data"]
    assert first["title_batch"] == "first"
    assert first["title_batch_count"] == 5 and len(first["candidates"]) == 5
    assert len(first["batch_dropped"]) == 7
    assert "本轮是第一批" in captured[0]

    # 补批：把整轮剩下的 7 条再发一次（每批都是独立的模型输出）
    rest = [_cand(c["title"]) for c in first["candidates"]] + _twelve()[5:]
    existing = [c["title"] for c in first["candidates"]]
    second = await _run_title(rest, title_batch="supplement", existing_titles=existing)
    kept = [c["title"] for c in second["candidates"]]
    assert len(kept) == 7, "补批必须拿得到剩余 7 条：%r" % kept
    assert set(existing) | set(kept) and len(set(existing) | set(kept)) == 12
    assert not (set(kept) & set(existing))


@pytest.mark.asyncio
async def test_r3_阈值本身_五条刚好六条截一条四条不动且常量就是闸门(monkeypatch):
    from app.api import incubate as inc

    assert inc.TITLE_BATCH_FIRST == 5, "第一批阈值就是 5，测试对着这个数写死"
    assert inc.TITLE_TOTAL == 12

    async def five():
        return await _run_title([_cand("开局卖功法，第%d天买下武馆" % i) for i in range(1, 6)],
                                title_batch="first")

    d5 = await five()
    assert len(d5["candidates"]) == 5 and d5["batch_dropped"] == [], "恰好 5 条：可生成、不丢"

    d6 = await _run_title([_cand("开局卖功法，第%d天买下武馆" % i) for i in range(1, 7)],
                          title_batch="first")
    assert len(d6["candidates"]) == 5 and len(d6["batch_dropped"]) == 1, "6 条截 1 条"

    d4 = await _run_title([_cand("开局卖功法，第%d天买下武馆" % i) for i in range(1, 5)],
                          title_batch="first")
    assert len(d4["candidates"]) == 4 and d4["batch_dropped"] == [], "不足 5 条不触发截断"

    # 闸门必须是常量，不是散落的字面量 5：把阈值改成 3，4 条就该被截成 3 条
    monkeypatch.setattr(inc, "TITLE_BATCH_FIRST", 3)
    d3 = await _run_title([_cand("开局卖功法，第%d天买下武馆" % i) for i in range(1, 5)],
                          title_batch="first")
    assert len(d3["candidates"]) == 3 and len(d3["batch_dropped"]) == 1


def test_r4_分批开关宽容解析_None与0与空串都不分批():
    from app.api.incubate import _normalize_batch_flag

    for raw in (None, "", "  ", "0", 0, "false", "none", "off"):
        assert _normalize_batch_flag(raw) == "", " %r 不应算要分批" % (raw,)
    for raw in ("first", "5", 5, "true", "yes"):
        assert _normalize_batch_flag(raw) == "first"
    assert _normalize_batch_flag("supplement") == "supplement"
    assert _normalize_batch_flag("SUPPLEMENT") == "supplement"


def test_r5_死参已清_手法分布改用request本体的existing_formulas():
    import inspect

    from app.api import incubate as inc

    params = list(inspect.signature(inc._title_formula_mix).parameters)
    assert params == ["request"], "existing 是死参：留着会让人以为手法分布来自那里"
    req = GenerateStageRequest(stage="title", existing_formulas=["A", "A", "C", ""])
    assert inc._title_formula_mix(req) == {"A": 2, "C": 1}
