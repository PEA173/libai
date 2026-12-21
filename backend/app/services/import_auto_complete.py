"""三视图数据层：导入自动补全抽取服务。

分档设计（严格遵守「正文不自动进模型」铁律）：
1. 本地零 token 粗扫（coarse_scan_novel）：
   - 纯本地 jieba + 规则 + 已知库查重，0 token，不调用任何 LLM。
   - 扫描候选人名、地名与频次/出现章范围，并给出深度模型精抽的分段抽样方案与 token 预算。
2. 模型分段精抽预览（deep_extract_novel）：
   - 必须显式传入 confirm_send_text=True 才允许把抽样正文送给模型。
   - 对 106 章级别导入书自动按 6~8 段智能抽样摘录，将输入控制在 3~5 万 token 区间。
   - 严格经 app.core.llm_helper.call_llm 调用（兼容云端模型与本地 Ollama 模型）。
   - 明示实际/估算 token 消耗与分段状态，失败明示绝不假成功。
   - 返回待审核预览批次（preview_id），不直接改业务表。
3. 预览确认入库（apply_auto_complete）：
   - 用户勾选确认后单事务原子写入 characters / character_relationships /
     world_entities(location) / world_relationships / timeline_events /
     foreshadowings / world_settings 真源表。
   - 幂等查重、不覆盖用户已填字段，并返回入库前后设定完整度对比。
"""
from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from datetime import datetime
import html as html_lib
import json
import logging
import math
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

import jieba.posseg as pseg

from app.services.lightweight_extractor import (
    CHAPTER_PERSON_PATTERN,
    LOCATION_KEYWORDS,
    PERSON_NAME_BLACKLIST,
)
from app.services.setting_completeness import (
    canonical_character_name,
    compute_setting_completeness,
    is_placeholder_character,
)

logger = logging.getLogger(__name__)

# HTML 标签剥离
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"[ \t\r\f\v]+")
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)

# 扩展地点后缀（覆盖玄幻、都市、悬疑、科幻等常见题材；排除极易误匹配副词/动词的单字如 会/天/地/门）
_NOISY_SINGLE_LOC_SUFFIXES = frozenset(("会", "天", "地", "门", "界", "域", "境", "教", "帮", "派", "宗"))
_EXTRA_LOC_SUFFIXES = (
    "学院", "大学", "中学", "医院", "基地", "研究所", "实验室", "大厦", "大楼",
    "酒店", "机场", "车站", "港口", "码头", "广场", "公园", "街区", "街道",
    "小区", "公寓", "别墅", "警局", "分局", "总部", "分部", "联盟", "协会",
    "商会", "公会", "教会", "宗门", "门派", "神殿", "遗址", "禁地", "秘境",
    "古城", "皇宫", "王城", "黑市", "酒馆", "监狱", "法院", "法庭", "仓库",
)
_ALL_LOC_SUFFIXES = tuple(dict.fromkeys(
    [s for s in LOCATION_KEYWORDS if s not in _NOISY_SINGLE_LOC_SUFFIXES] + list(_EXTRA_LOC_SUFFIXES)
))
_LOC_PATTERN = re.compile(
    r"([\u4e00-\u9fa5]{1,5}(?:" + "|".join(re.escape(s) for s in _ALL_LOC_SUFFIXES) + r"))"
)

_LOC_BLACKLIST = frozenset((
    "一个人", "这里", "那里", "哪里", "地方", "天地", "世界", "人间", "天下",
    "大门", "房门", "窗口", "门口", "门外", "门内", "楼上", "楼下", "山上",
    "山下", "城里", "城外", "村里", "村外", "河边", "海边", "林中", "山谷",
    "地面", "地上", "空中", "天空", "眼前", "面前", "身后", "身边", "房间",
    "大厅", "走廊", "街道", "马路", "城市", "学校", "公司", "医院", "家里",
    "东西", "大汉", "就会", "都会", "不会", "才会", "我会", "待会", "一会",
    "自己", "他们", "我们", "你们", "什么", "怎么", "这个", "那个", "所有",
))

_EXTRA_PERSON_BLACKLIST = frozenset((
    "大家", "众人", "所有人", "人们", "女人", "男人", "少年", "少女", "老人",
    "中年", "青年", "女子", "男子", "黑衣人", "白衣人", "神秘人", "陌生人",
    "警察", "医生", "老师", "学生", "老板", "经理", "局长", "队长", "成员",
    "声音", "身影", "目光", "眼神", "眉头", "嘴角", "脸色", "表情", "心里",
    "突然", "立刻", "马上", "连忙", "赶紧", "微微", "轻轻", "缓缓", "默默",
    "明白", "清楚", "确定", "相信", "希望", "感觉", "发现", "继续", "开始",
    "似乎", "仿佛", "好像", "大概", "可能", "应该", "必须", "一定", "绝对",
))

_PLOT_CUE_WORDS = (
    "秘密", "真相", "背叛", "约定", "计划", "线索", "失踪", "死亡", "杀",
    "组织", "联盟", "觉醒", "能力", "法则", "禁忌", "身份", "终于", "揭开",
    "危机", "决战", "袭击", "逃离", "任务", "调查", "实验", "遗迹", "预言",
)

# 预览缓存：preview_id -> {novel_id, created_at, data}
_PREVIEW_CACHE: Dict[str, Dict[str, Any]] = {}
_PREVIEW_TTL_SECONDS = 1800  # 30 分钟

_DEEP_EXTRACT_SYSTEM_PROMPT = """你是中文长篇小说「设定与剧情数据抽取器」。
请严格依据给定的小说章节节选，抽取可用于人物关系图谱、世界观地图、时间线和伏笔面板的结构化 JSON 数据。

硬性要求：
1. 只输出一个紧凑的单行合法 JSON 对象（不要缩进换行、不要解释、不要寒暄）；JSON 字符串值内禁止出现英文双引号 "（请改用中文引号「」）；空字段可直接省略。
2. 所有人名、地名、事件、伏笔必须有原文依据，绝不凭空编造；不确定就宁缺毋滥。
3. 控制精炼：本段最多抽取 8 个核心人物、8 条主要关系、6 个重要地点、5 个关键事件、4 条伏笔、4 条世界观设定，每条描述控制在 30 字以内。
4. 人名优先与「粗扫候选锚点」对齐，同一人物不拆成多个别名。
5. 人物尽量补齐 description(简介)、personality(性格)、background(背景)、faction(势力)、identity(身份) 五项中原文可确认的部分。
6. 地点尽量给出 parent_name（所属上级地点，如某区属于某市、某殿属于某宗门，无则留空字符串）。
7. 时间线事件必须把涉及的人物与地点写进 linked_entities（格式如 ["角色:张三", "地点:青云城"]）。
8. 伏笔给出 plant_chapter（埋设章，如 "第3章"）与 resolve_chapter（若本段已回收写章号，未回收留空）。
9. 世界观设定 category 仅限：地理、历史、势力、力量体系、种族生物、文化习俗、经济技术、宗教信仰、规则禁忌。

输出 JSON 结构：
{
  "characters": [
    {"name": "", "description": "", "personality": "", "background": "", "faction": "", "identity": "", "importance": "main|supporting|minor"}
  ],
  "relationships": [
    {"source": "", "target": "", "relation_type": "如师徒/敌对/同伴/亲属/上下级/恋人", "description": "", "affinity_score": 0}
  ],
  "locations": [
    {"name": "", "description": "", "parent_name": ""}
  ],
  "events": [
    {"title": "", "description": "", "chapter": "第X章", "time_label": "", "event_type": "plot|turning|conflict|reveal", "importance": "major|normal", "linked_entities": ["角色:某人", "地点:某地"]}
  ],
  "foreshadowings": [
    {"title": "", "description": "", "plant_chapter": "第X章", "resolve_chapter": "", "status": "open|resolved"}
  ],
  "world_settings": [
    {"category": "力量体系", "name": "", "description": ""}
  ]
}"""


def _strip_html(text: str) -> str:
    if not text:
        return ""
    s = _HTML_TAG_RE.sub("\n", text)
    s = html_lib.unescape(s)
    lines = [_WHITESPACE_RE.sub(" ", ln).strip() for ln in s.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def estimate_tokens(text: str) -> int:
    """估算中英混合文本的 token 数（实测主流中文/多语模型约 1 汉字 ≈ 1.15 token，英文约 3.5 字符 ≈ 1 token）。"""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, int(round(cjk * 1.15 + other * 0.30)))


def _is_valid_person_name(name: str) -> bool:
    name = canonical_character_name(name)
    if len(name) < 2 or len(name) > 5:
        return False
    if not all("\u4e00" <= ch <= "\u9fff" for ch in name):
        return False
    if name in PERSON_NAME_BLACKLIST or name in _EXTRA_PERSON_BLACKLIST:
        return False
    if is_placeholder_character(name):
        return False
    if any(name.endswith(suf) for suf in ("说道", "笑道", "怒道", "问道", "答道", "起来", "下去", "出去", "进来")):
        return False
    return True


def _is_valid_location_name(name: str) -> bool:
    name = (name or "").strip()
    if len(name) < 2 or len(name) > 8:
        return False
    if not all("\u4e00" <= ch <= "\u9fff" for ch in name):
        return False
    if name in _LOC_BLACKLIST or name in PERSON_NAME_BLACKLIST:
        return False
    if name[0] in ("这", "那", "哪", "某", "每", "各", "本", "该", "一", "两", "几", "半", "整", "全"):
        return False
    return True


async def _fetch_rows(db, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
    async with db.execute(sql, params) as cur:
        cols = [c[0] for c in cur.description] if cur.description else []
        return [dict(zip(cols, row)) for row in await cur.fetchall()]


async def _table_exists(db, table: str) -> bool:
    rows = await _fetch_rows(
        db, "SELECT name FROM sqlite_master WHERE type='table' AND name = ?", (table,)
    )
    return bool(rows)


async def _load_novel_chapters(db, novel_id: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    nid = str(novel_id)
    novels = await _fetch_rows(db, "SELECT id, title, description FROM novels WHERE CAST(id AS TEXT) = ?", (nid,))
    if not novels:
        raise ValueError(f"未找到作品（id={novel_id}）")
    raw_chapters = await _fetch_rows(
        db,
        "SELECT id, chapter_number, title, content, word_count FROM chapters "
        "WHERE CAST(novel_id AS TEXT) = ? ORDER BY COALESCE(chapter_number, 0) ASC, id ASC",
        (nid,),
    )
    chapters: List[Dict[str, Any]] = []
    for idx, ch in enumerate(raw_chapters):
        plain = _strip_html(ch.get("content") or "")
        if not plain:
            continue
        ch_no = int(ch.get("chapter_number") or (idx + 1))
        chapters.append({
            "id": str(ch["id"]),
            "chapter_number": ch_no,
            "title": (ch.get("title") or f"第{ch_no}章").strip(),
            "text": plain,
            "chars": len(plain),
        })
    return novels[0], chapters


def _scan_chapters_locally(chapters: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[int, int]]:
    """纯本地 CPU 粗扫：0 token，抽出候选人名、候选地名与每章实体密度。"""
    person_counts: Counter = Counter()
    person_chapters: Dict[str, List[int]] = defaultdict(list)
    person_snippets: Dict[str, str] = {}

    loc_counts: Counter = Counter()
    loc_chapters: Dict[str, List[int]] = defaultdict(list)
    loc_snippets: Dict[str, str] = {}

    chapter_density: Dict[int, int] = {}

    for ch in chapters:
        ch_no = ch["chapter_number"]
        text = ch["text"]
        # 为保证 100+ 章秒级完成，每章最多抽样前 3500 字做分词（覆盖 95%+ 常规网文章节）
        scan_text = text[:3500]
        seen_p_in_ch: set = set()
        seen_l_in_ch: set = set()

        # 1) 对话主语正则（高准确度人名）
        for m in CHAPTER_PERSON_PATTERN.finditer(scan_text):
            nm = canonical_character_name(m.group(1))
            if _is_valid_person_name(nm):
                person_counts[nm] += 2
                seen_p_in_ch.add(nm)
                if nm not in person_snippets:
                    start = max(0, m.start() - 12)
                    person_snippets[nm] = scan_text[start: m.end() + 24].replace("\n", " ")

        # 2) jieba 词性标注（nr 人名, ns 地名）
        for w, flag in pseg.cut(scan_text):
            if flag == "nr":
                nm = canonical_character_name(w)
                if _is_valid_person_name(nm):
                    person_counts[nm] += 1
                    seen_p_in_ch.add(nm)
                    if nm not in person_snippets:
                        pos = scan_text.find(nm)
                        if pos >= 0:
                            person_snippets[nm] = scan_text[max(0, pos - 14): pos + 28].replace("\n", " ")
            elif flag == "ns":
                ln = w.strip()
                if _is_valid_location_name(ln):
                    loc_counts[ln] += 1
                    seen_l_in_ch.add(ln)
                    if ln not in loc_snippets:
                        pos = scan_text.find(ln)
                        if pos >= 0:
                            loc_snippets[ln] = scan_text[max(0, pos - 14): pos + 28].replace("\n", " ")

        # 3) 地点后缀正则
        for m in _LOC_PATTERN.finditer(scan_text):
            ln = m.group(1).strip()
            if _is_valid_location_name(ln):
                loc_counts[ln] += 1
                seen_l_in_ch.add(ln)
                if ln not in loc_snippets:
                    start = max(0, m.start() - 12)
                    loc_snippets[ln] = scan_text[start: m.end() + 24].replace("\n", " ")

        for p in seen_p_in_ch:
            person_chapters[p].append(ch_no)
        for l in seen_l_in_ch:
            loc_chapters[l].append(ch_no)
        chapter_density[ch_no] = len(seen_p_in_ch) + len(seen_l_in_ch)

    # 过滤单次噪声（章数 >= 5 时至少出现 2 次或跨 2 章）
    min_freq = 2 if len(chapters) >= 5 else 1

    # 排除同时被判为高置信地名的词混入人名
    strong_locs = {k for k, v in loc_counts.items() if v >= min_freq and any(k.endswith(s) for s in _ALL_LOC_SUFFIXES)}

    candidate_characters: List[Dict[str, Any]] = []
    for name, count in person_counts.most_common(60):
        if count < min_freq or name in strong_locs:
            continue
        chs = person_chapters[name]
        candidate_characters.append({
            "name": name,
            "mentions": int(count),
            "chapter_count": len(chs),
            "first_chapter": chs[0] if chs else None,
            "last_chapter": chs[-1] if chs else None,
            "snippet": person_snippets.get(name, ""),
        })
        if len(candidate_characters) >= 35:
            break

    candidate_locations: List[Dict[str, Any]] = []
    for name, count in loc_counts.most_common(50):
        if count < min_freq:
            continue
        chs = loc_chapters[name]
        candidate_locations.append({
            "name": name,
            "mentions": int(count),
            "chapter_count": len(chs),
            "first_chapter": chs[0] if chs else None,
            "last_chapter": chs[-1] if chs else None,
            "snippet": loc_snippets.get(name, ""),
        })
        if len(candidate_locations) >= 25:
            break

    return candidate_characters, candidate_locations, chapter_density


def _extract_chapter_digest(
    ch: Dict[str, Any],
    char_budget: int,
    anchor_names: List[str],
) -> str:
    """把单章正文压缩到 char_budget 字内，优先保留开头、高信息密度段落与结尾。"""
    text = ch["text"]
    header = f"【第{ch['chapter_number']}章 {ch['title']}】\n"
    body_budget = max(200, char_budget - len(header))
    if len(text) <= body_budget:
        return header + text

    paras = [p.strip() for p in text.splitlines() if p.strip()]
    if not paras:
        return header + text[:body_budget]

    # 首段 + 尾段固定保留，中间按「含锚点名 + 剧情转折词」打分挑选
    selected_idx = {0, len(paras) - 1}
    used = len(paras[0]) + (len(paras[-1]) if len(paras) > 1 else 0)

    scored: List[Tuple[int, int]] = []
    for i in range(1, len(paras) - 1):
        p = paras[i]
        score = 0
        for nm in anchor_names:
            if nm in p:
                score += 3
        for cue in _PLOT_CUE_WORDS:
            if cue in p:
                score += 2
        if 30 <= len(p) <= 260:
            score += 1
        scored.append((score, i))
    scored.sort(key=lambda x: (-x[0], x[1]))

    for _, i in scored:
        plen = len(paras[i]) + 1
        if used + plen > body_budget:
            continue
        selected_idx.add(i)
        used += plen
        if used >= int(body_budget * 0.94):
            break

    ordered = [paras[i] for i in sorted(selected_idx)]
    body = "\n".join(ordered)
    if len(body) > body_budget:
        body = body[:body_budget]
    return header + body


def build_sampling_plan(
    chapters: List[Dict[str, Any]],
    chapter_density: Dict[int, int],
    anchor_names: List[str],
    target_input_tokens: int = 40000,
) -> Dict[str, Any]:
    """构建自适应分段抽样方案：106 章书稳定控制在 3~5 万 input tokens。"""
    total_chapters = len(chapters)
    total_chars = sum(c["chars"] for c in chapters)
    if total_chapters == 0:
        return {
            "segment_count": 0,
            "sampled_chapter_count": 0,
            "total_chapters": 0,
            "total_chars": 0,
            "target_input_tokens": target_input_tokens,
            "estimated_input_tokens": 0,
            "estimated_output_tokens": 0,
            "estimated_total_tokens": 0,
            "segments": [],
        }

    # 钳制目标输入预算在合理范围
    target_input_tokens = max(6000, min(60000, int(target_input_tokens)))

    # 根据章数决定分段数：106 章分 7 段（每段 ~15 章），短书按比例减少
    if total_chapters <= 8:
        seg_count = 1
    elif total_chapters <= 20:
        seg_count = 2
    elif total_chapters <= 45:
        seg_count = 4
    elif total_chapters <= 80:
        seg_count = 6
    else:
        seg_count = min(8, max(6, round(total_chapters / 15)))

    # 预留每段 system prompt + 候选锚点开销（约 900 token/段）
    prompt_overhead_per_seg = 900
    body_token_budget = max(3000, target_input_tokens - seg_count * prompt_overhead_per_seg)
    total_char_budget = int(body_token_budget / 1.15)
    per_seg_char_budget = max(1800, total_char_budget // seg_count)

    segments: List[Dict[str, Any]] = []
    sampled_total = 0
    est_input_total = 0

    for s_idx in range(seg_count):
        start_i = (s_idx * total_chapters) // seg_count
        end_i = ((s_idx + 1) * total_chapters) // seg_count
        seg_chapters = chapters[start_i:end_i]
        if not seg_chapters:
            continue

        # 每段最多抽 6 章（首章 + 尾章 + 实体密度最高章），保证跨度完整且每章摘录有足够上下文
        max_pick = min(len(seg_chapters), 6)
        if len(seg_chapters) <= max_pick:
            picked = seg_chapters
        else:
            picked_indices = {0, len(seg_chapters) - 1}
            mid_ranked = sorted(
                range(1, len(seg_chapters) - 1),
                key=lambda idx: (-chapter_density.get(seg_chapters[idx]["chapter_number"], 0), idx),
            )
            for idx in mid_ranked:
                picked_indices.add(idx)
                if len(picked_indices) >= max_pick:
                    break
            picked = [seg_chapters[i] for i in sorted(picked_indices)]

        per_ch_budget = max(450, per_seg_char_budget // max(1, len(picked)))
        digests = [_extract_chapter_digest(ch, per_ch_budget, anchor_names) for ch in picked]
        seg_text = "\n\n".join(digests)
        seg_input_tokens = estimate_tokens(seg_text) + prompt_overhead_per_seg
        sampled_total += len(picked)
        est_input_total += seg_input_tokens

        segments.append({
            "segment_index": len(segments) + 1,
            "chapter_range": f"第{seg_chapters[0]['chapter_number']}~{seg_chapters[-1]['chapter_number']}章",
            "chapter_numbers": [c["chapter_number"] for c in picked],
            "char_count": len(seg_text),
            "estimated_input_tokens": seg_input_tokens,
            "text": seg_text,
        })

    est_output_total = len(segments) * 1400
    return {
        "segment_count": len(segments),
        "sampled_chapter_count": sampled_total,
        "total_chapters": total_chapters,
        "total_chars": total_chars,
        "target_input_tokens": target_input_tokens,
        "estimated_input_tokens": est_input_total,
        "estimated_output_tokens": est_output_total,
        "estimated_total_tokens": est_input_total + est_output_total,
        "segments": segments,
    }


async def coarse_scan_novel(
    db,
    novel_id: str,
    *,
    target_input_tokens: int = 40000,
) -> Dict[str, Any]:
    """分档 1：本地零 token 粗扫，不调模型，返回候选人名/地名 + 深度精抽预算方案。"""
    t0 = time.perf_counter()
    novel, chapters = await _load_novel_chapters(db, novel_id)

    # 已有库记录用于标注 already_exists
    existing_chars = {
        canonical_character_name(r["name"])
        for r in await _fetch_rows(
            db,
            "SELECT name FROM characters WHERE CAST(novel_id AS TEXT) = ? "
            "AND deleted_at IS NULL AND COALESCE(status, 'active') != 'deleted'",
            (str(novel_id),),
        )
    }
    existing_locs: set = set()
    if await _table_exists(db, "world_entities"):
        existing_locs = {
            (r["name"] or "").strip()
            for r in await _fetch_rows(
                db,
                "SELECT name FROM world_entities WHERE CAST(novel_id AS TEXT) = ? "
                "AND entity_type = 'location' AND COALESCE(entity_status, 'active') = 'active'",
                (str(novel_id),),
            )
        }

    loop = asyncio.get_running_loop()
    cand_chars, cand_locs, density = await loop.run_in_executor(None, _scan_chapters_locally, chapters)

    for c in cand_chars:
        c["already_exists"] = c["name"] in existing_chars
    for l in cand_locs:
        l["already_exists"] = l["name"] in existing_locs

    anchor_names = [c["name"] for c in cand_chars[:18]] + [l["name"] for l in cand_locs[:12]]
    plan = build_sampling_plan(chapters, density, anchor_names, target_input_tokens=target_input_tokens)
    completeness_before = await compute_setting_completeness(db, str(novel_id))

    # 对外返回不含大段正文 text 的摘要计划
    public_segments = [
        {k: v for k, v in seg.items() if k != "text"}
        for seg in plan["segments"]
    ]
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    return {
        "novel_id": str(novel_id),
        "novel_title": novel.get("title") or "",
        "mode": "coarse_local",
        "elapsed_ms": elapsed_ms,
        "chapters_scanned": len(chapters),
        "total_chars": plan["total_chars"],
        "characters": cand_chars,
        "locations": cand_locs,
        "deep_extract_estimate": {
            "segment_count": plan["segment_count"],
            "sampled_chapter_count": plan["sampled_chapter_count"],
            "total_chapters": plan["total_chapters"],
            "target_input_tokens": plan["target_input_tokens"],
            "estimated_input_tokens": plan["estimated_input_tokens"],
            "estimated_output_tokens": plan["estimated_output_tokens"],
            "estimated_total_tokens": plan["estimated_total_tokens"],
            "segments": public_segments,
            "requires_explicit_consent": True,
            "consent_notice": "深度补全会把抽样章节节选发送给所选模型进行精抽；正文默认不会自动进模型，需您确认授权后才会开始。",
        },
        "token_usage": {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "cached_tokens": 0,
            "estimated": False,
        },
        "completeness_before": completeness_before,
        "_internal_plan": plan,
    }


def _close_truncated_json(snippet: str) -> str:
    """对尾部被 max_tokens 截断的 JSON 尝试安全裁剪最后一个未闭合片段并补齐括号。"""
    s = snippet.rstrip()
    # 先去掉尾部不完整的字符串/键值对，退回到最后一个完整逗号或括号
    in_str = False
    escape = False
    stack: List[str] = []
    last_good = -1
    for idx, ch in enumerate(s):
        if escape:
            escape = False
            continue
        if ch == "\\" and in_str:
            escape = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if stack and stack[-1] == ch:
                stack.pop()
                last_good = idx
        elif ch == ",":
            last_good = idx
    if not stack and not in_str:
        return s
    if last_good > 0:
        cut = s[:last_good + 1].rstrip().rstrip(",")
    else:
        cut = s
    # 重新计算裁剪后的未闭合括号栈
    in_str2 = False
    esc2 = False
    stack2: List[str] = []
    for ch in cut:
        if esc2:
            esc2 = False
            continue
        if ch == "\\" and in_str2:
            esc2 = True
            continue
        if ch == '"':
            in_str2 = not in_str2
            continue
        if in_str2:
            continue
        if ch in "{[":
            stack2.append("}" if ch == "{" else "]")
        elif ch in "}]" and stack2 and stack2[-1] == ch:
            stack2.pop()
    return cut + "".join(reversed(stack2))


def _parse_llm_json(raw: str) -> Dict[str, Any]:
    """容错解析模型返回的 JSON（兼容 <think> 块、```json 围栏、轻度语法瑕疵与尾部截断）。"""
    if not raw or not isinstance(raw, str):
        raise ValueError("模型返回为空")
    cleaned = _THINK_BLOCK_RE.sub("", raw).strip()
    m = _CODE_FENCE_RE.search(cleaned)
    if m:
        cleaned = m.group(1).strip()
    start = cleaned.find("{")
    if start < 0:
        raise ValueError("模型未返回合法 JSON 对象")
    end = cleaned.rfind("}")
    snippet = cleaned[start: end + 1] if end > start else cleaned[start:]
    try:
        parsed = json.loads(snippet)
    except json.JSONDecodeError as orig_err:
        repaired = re.sub(r",\s*([}\]])", r"\1", snippet)
        repaired = re.sub(r'"\s*\n\s*"', '",\n"', repaired)
        repaired = re.sub(r'}\s*\n\s*{', '},\n{', repaired)
        try:
            parsed = json.loads(repaired)
        except json.JSONDecodeError:
            closed = _close_truncated_json(repaired)
            try:
                parsed = json.loads(closed)
            except json.JSONDecodeError:
                raise ValueError(f"JSON 解析失败: {orig_err}") from orig_err
    if not isinstance(parsed, dict):
        raise ValueError("模型返回 JSON 根节点不是对象")
    return parsed


def _resolve_model_and_provider(
    model: Optional[str],
    provider: Optional[str],
) -> Tuple[str, str, str, str]:
    """解析可用模型与 provider（支持显式指定、当前配置默认、以及本地 Ollama 自动回退）。"""
    from app.core.llm_helper import get_default_model_from_config, get_model_credentials

    req_model = (model or "").strip()
    req_provider = (provider or "").strip()

    if req_model and req_provider:
        api_key, base_url, _ = get_model_credentials(req_provider, req_model)
        return req_provider, req_model, api_key or "", base_url or ""

    cfg_provider, cfg_model, cfg_key, cfg_url = get_default_model_from_config()
    eff_provider = req_provider or (cfg_provider or "").strip()
    eff_model = req_model or (cfg_model or "").strip()

    if eff_provider and eff_model:
        if req_model or req_provider:
            api_key, base_url, _ = get_model_credentials(eff_provider, eff_model)
            return eff_provider, eff_model, api_key or cfg_key or "", base_url or cfg_url or ""
        return eff_provider, eff_model, cfg_key or "", cfg_url or ""

    return "", "", "", ""


def _merge_deep_results(
    segment_outputs: List[Dict[str, Any]],
    existing_chars: set,
    existing_locs: set,
) -> Dict[str, List[Dict[str, Any]]]:
    """跨段去重归并：人物档案取最丰富字段，关系/地点/事件/伏笔/设定去重规范化。"""
    char_map: Dict[str, Dict[str, Any]] = {}
    for out in segment_outputs:
        for item in (out.get("characters") or []):
            if not isinstance(item, dict):
                continue
            name = canonical_character_name(str(item.get("name") or ""))
            if not name or is_placeholder_character(name) or len(name) > 20:
                continue
            cur = char_map.get(name)
            if not cur:
                char_map[name] = {
                    "name": name,
                    "description": str(item.get("description") or "").strip(),
                    "personality": str(item.get("personality") or "").strip(),
                    "background": str(item.get("background") or "").strip(),
                    "faction": str(item.get("faction") or "").strip(),
                    "identity": str(item.get("identity") or "").strip(),
                    "importance": str(item.get("importance") or "supporting").strip() or "supporting",
                    "already_exists": name in existing_chars,
                }
            else:
                for field in ("description", "personality", "background", "faction", "identity"):
                    val = str(item.get(field) or "").strip()
                    if len(val) > len(cur[field]):
                        cur[field] = val
                if str(item.get("importance") or "").strip() == "main":
                    cur["importance"] = "main"

    rel_seen: set = set()
    relationships: List[Dict[str, Any]] = []
    for out in segment_outputs:
        for item in (out.get("relationships") or []):
            if not isinstance(item, dict):
                continue
            src = canonical_character_name(str(item.get("source") or ""))
            tgt = canonical_character_name(str(item.get("target") or ""))
            rtype = str(item.get("relation_type") or "").strip() or "关联"
            if not src or not tgt or src == tgt or is_placeholder_character(src) or is_placeholder_character(tgt):
                continue
            key = (src, tgt, rtype)
            if key in rel_seen:
                continue
            rel_seen.add(key)
            # 确保关系两端人物都在候选人物池中（避免悬空关系）
            for ep in (src, tgt):
                if ep not in char_map:
                    char_map[ep] = {
                        "name": ep, "description": "", "personality": "", "background": "",
                        "faction": "", "identity": "", "importance": "minor",
                        "already_exists": ep in existing_chars,
                    }
            try:
                aff = int(item.get("affinity_score") or 0)
            except (TypeError, ValueError):
                aff = 0
            relationships.append({
                "source": src,
                "target": tgt,
                "relation_type": rtype[:24],
                "description": str(item.get("description") or "").strip()[:300],
                "affinity_score": max(-100, min(100, aff)),
            })

    loc_map: Dict[str, Dict[str, Any]] = {}
    for out in segment_outputs:
        for item in (out.get("locations") or []):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name or len(name) > 30:
                continue
            desc = str(item.get("description") or "").strip()
            parent = str(item.get("parent_name") or "").strip()
            if parent == name:
                parent = ""
            cur = loc_map.get(name)
            if not cur:
                loc_map[name] = {
                    "name": name,
                    "description": desc[:400],
                    "parent_name": parent[:30],
                    "already_exists": name in existing_locs,
                }
            else:
                if len(desc) > len(cur["description"]):
                    cur["description"] = desc[:400]
                if parent and not cur["parent_name"]:
                    cur["parent_name"] = parent[:30]
    # 若某地点引用了上级 parent_name 且不在 loc_map，自动补入上级节点
    for loc in list(loc_map.values()):
        p = loc.get("parent_name") or ""
        if p and p not in loc_map:
            loc_map[p] = {
                "name": p, "description": "", "parent_name": "",
                "already_exists": p in existing_locs,
            }

    known_char_names = set(char_map.keys()) | existing_chars
    known_loc_names = set(loc_map.keys()) | existing_locs

    event_seen: set = set()
    events: List[Dict[str, Any]] = []
    for out in segment_outputs:
        for item in (out.get("events") or []):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title or len(title) > 80:
                continue
            ch_label = str(item.get("chapter") or "").strip()[:30]
            ekey = (title, ch_label)
            if ekey in event_seen:
                continue
            event_seen.add(ekey)
            raw_links = item.get("linked_entities")
            links: List[str] = []
            if isinstance(raw_links, list):
                for lk in raw_links:
                    s = str(lk or "").strip()
                    if not s:
                        continue
                    if s.startswith(("角色:", "地点:")):
                        links.append(s)
                    elif s in known_char_names:
                        links.append(f"角色:{s}")
                    elif s in known_loc_names:
                        links.append(f"地点:{s}")
                    else:
                        links.append(s)
            events.append({
                "title": title,
                "description": str(item.get("description") or "").strip()[:500],
                "chapter": ch_label,
                "time_label": str(item.get("time_label") or "").strip()[:40],
                "event_type": str(item.get("event_type") or "plot").strip()[:20] or "plot",
                "importance": str(item.get("importance") or "normal").strip()[:20] or "normal",
                "linked_entities": list(dict.fromkeys(links))[:12],
            })

    fs_seen: set = set()
    foreshadowings: List[Dict[str, Any]] = []
    for out in segment_outputs:
        for item in (out.get("foreshadowings") or []):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title or len(title) > 80 or title in fs_seen:
                continue
            fs_seen.add(title)
            resolve_ch = str(item.get("resolve_chapter") or "").strip()[:30]
            status = str(item.get("status") or "").strip().lower()
            if status not in ("open", "resolved"):
                status = "resolved" if resolve_ch else "open"
            foreshadowings.append({
                "title": title,
                "description": str(item.get("description") or "").strip()[:500],
                "plant_chapter": str(item.get("plant_chapter") or "").strip()[:30],
                "resolve_chapter": resolve_ch,
                "status": status,
            })

    ws_seen: set = set()
    world_settings: List[Dict[str, Any]] = []
    for out in segment_outputs:
        for item in (out.get("world_settings") or []):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            cat = str(item.get("category") or "地理").strip()[:20] or "地理"
            if not name or len(name) > 50 or (cat, name) in ws_seen:
                continue
            ws_seen.add((cat, name))
            world_settings.append({
                "category": cat,
                "name": name,
                "description": str(item.get("description") or "").strip()[:500],
            })

    return {
        "characters": list(char_map.values()),
        "relationships": relationships,
        "locations": list(loc_map.values()),
        "events": events,
        "foreshadowings": foreshadowings,
        "world_settings": world_settings,
    }


def _prune_preview_cache() -> None:
    now = time.time()
    expired = [pid for pid, rec in _PREVIEW_CACHE.items() if now - rec.get("created_at", 0) > _PREVIEW_TTL_SECONDS]
    for pid in expired:
        _PREVIEW_CACHE.pop(pid, None)


def get_cached_preview(preview_id: str, novel_id: str) -> Optional[Dict[str, Any]]:
    _prune_preview_cache()
    rec = _PREVIEW_CACHE.get(preview_id)
    if not rec or str(rec.get("novel_id")) != str(novel_id):
        return None
    return rec.get("data")


async def deep_extract_novel(
    db,
    novel_id: str,
    *,
    confirm_send_text: bool = False,
    target_input_tokens: int = 40000,
    model: Optional[str] = None,
    provider: Optional[str] = None,
    max_concurrency: int = 2,
) -> Dict[str, Any]:
    """分档 2：模型分段精抽预览（显式授权 + 3~5万 token 预算 + 明示消耗 + 失败不假成功）。"""
    if not confirm_send_text:
        raise PermissionError("正文默认不会自动送入模型，请明确勾选授权后再启动模型深度补全")

    t0 = time.perf_counter()
    coarse = await coarse_scan_novel(db, novel_id, target_input_tokens=target_input_tokens)
    plan = coarse.pop("_internal_plan")
    segments = plan.get("segments") or []
    if not segments:
        return {
            "success": False,
            "error": "该作品暂无可抽取的正文章节",
            "novel_id": str(novel_id),
            "preview_id": None,
            "preview": {"characters": [], "relationships": [], "locations": [], "events": [], "foreshadowings": [], "world_settings": []},
            "token_usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "cached_tokens": 0, "estimated": False},
            "segments_total": 0,
            "segments_succeeded": 0,
            "failed_segments": [],
            "completeness_before": coarse["completeness_before"],
        }

    eff_provider, eff_model, api_key, base_url = _resolve_model_and_provider(model, provider)
    if not eff_model or not eff_provider:
        return {
            "success": False,
            "error": "当前未配置可用模型（也未检测到已安装的本地模型），无法执行深度精抽；可先使用零 token 粗扫或在设置里配置模型。",
            "novel_id": str(novel_id),
            "preview_id": None,
            "preview": {"characters": [], "relationships": [], "locations": [], "events": [], "foreshadowings": [], "world_settings": []},
            "token_usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "cached_tokens": 0, "estimated": False},
            "segments_total": len(segments),
            "segments_succeeded": 0,
            "failed_segments": [{"segment_index": 0, "chapter_range": "全书", "reason": "未配置可用模型"}],
            "completeness_before": coarse["completeness_before"],
        }

    # 本地 Ollama 单并发防止显存 OOM
    is_local = eff_provider.lower() in ("ollama", "local", "lmstudio")
    sem = asyncio.Semaphore(1 if is_local else max(1, min(3, int(max_concurrency))))

    anchor_chars = "、".join(c["name"] for c in coarse["characters"][:20]) or "无"
    anchor_locs = "、".join(l["name"] for l in coarse["locations"][:15]) or "无"
    novel_title = coarse["novel_title"]

    from app.core.llm_helper import begin_usage_capture, call_llm

    total_in = 0
    total_out = 0
    total_cached = 0
    any_estimated = False
    segment_outputs: List[Dict[str, Any]] = []
    failed_segments: List[Dict[str, Any]] = []
    segments_detail: List[Dict[str, Any]] = []

    async def _run_one(seg: Dict[str, Any]) -> None:
        nonlocal total_in, total_out, total_cached, any_estimated
        user_msg = (
            f"作品：《{novel_title}》\n"
            f"当前片段：{seg['chapter_range']}（抽样章节：{seg['chapter_numbers']}）\n"
            f"本地粗扫高频人名锚点：{anchor_chars}\n"
            f"本地粗扫高频地名锚点：{anchor_locs}\n\n"
            f"以下是本段章节节选，请抽取本段出现的人物、人物关系、地点、时间线事件、伏笔和世界观核心设定，严格按 JSON 返回：\n\n"
            f"{seg['text']}"
        )
        messages = [
            {"role": "system", "content": _DEEP_EXTRACT_SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ]
        async with sem:
            cap = begin_usage_capture()
            usage_out: Dict[str, Any] = {}
            try:
                raw = await call_llm(
                    messages=messages,
                    model=eff_model,
                    provider=eff_provider,
                    temperature=0.2,
                    max_tokens=8192,
                    api_key=api_key,
                    base_url=base_url,
                    enable_thinking=False,
                    skip_auto_injection=True,
                    usage_out=usage_out,
                )
                raw_text = raw.get("content", "") if isinstance(raw, dict) else str(raw or "")
                parsed = _parse_llm_json(raw_text)
                segment_outputs.append(parsed)

                # 优先取上游真实 usage，其次 contextvars 捕获，最后明示字符估算
                p_tok = int(usage_out.get("prompt_tokens") or cap.get("prompt_tokens") or 0)
                c_tok = int(usage_out.get("completion_tokens") or cap.get("completion_tokens") or 0)
                k_tok = int(cap.get("cached_tokens") or 0)
                est_flag = False
                if p_tok <= 0:
                    p_tok = estimate_tokens(_DEEP_EXTRACT_SYSTEM_PROMPT + user_msg)
                    est_flag = True
                if c_tok <= 0:
                    c_tok = estimate_tokens(raw_text)
                    est_flag = True
                if est_flag:
                    any_estimated = True
                total_in += p_tok
                total_out += c_tok
                total_cached += k_tok
                segments_detail.append({
                    "segment_index": seg["segment_index"],
                    "chapter_range": seg["chapter_range"],
                    "status": "ok",
                    "input_tokens": p_tok,
                    "output_tokens": c_tok,
                    "estimated": est_flag,
                })
            except Exception as exc:
                logger.warning(
                    "[import_auto_complete] 分段 %s (%s) 精抽失败: %s",
                    seg["segment_index"], seg["chapter_range"], exc,
                )
                failed_segments.append({
                    "segment_index": seg["segment_index"],
                    "chapter_range": seg["chapter_range"],
                    "reason": str(exc)[:200] or "模型调用失败",
                })
                segments_detail.append({
                    "segment_index": seg["segment_index"],
                    "chapter_range": seg["chapter_range"],
                    "status": "failed",
                    "reason": str(exc)[:200] or "模型调用失败",
                })

    await asyncio.gather(*[_run_one(seg) for seg in segments])

    token_usage = {
        "input_tokens": total_in,
        "output_tokens": total_out,
        "total_tokens": total_in + total_out,
        "cached_tokens": total_cached,
        "estimated": any_estimated,
        "estimated_before_run": plan["estimated_input_tokens"],
        "model": eff_model,
        "provider": eff_provider,
    }
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    if not segment_outputs:
        first_err = failed_segments[0]["reason"] if failed_segments else "模型未返回有效结果"
        return {
            "success": False,
            "error": f"深度精抽未成功（{len(failed_segments)}/{len(segments)} 段失败）：{first_err}",
            "novel_id": str(novel_id),
            "preview_id": None,
            "elapsed_ms": elapsed_ms,
            "preview": {"characters": [], "relationships": [], "locations": [], "events": [], "foreshadowings": [], "world_settings": []},
            "counts": {"characters": 0, "relationships": 0, "locations": 0, "events": 0, "foreshadowings": 0, "world_settings": 0},
            "token_usage": token_usage,
            "segments_total": len(segments),
            "segments_succeeded": 0,
            "segments_detail": sorted(segments_detail, key=lambda x: x["segment_index"]),
            "failed_segments": failed_segments,
            "completeness_before": coarse["completeness_before"],
        }

    existing_chars = {c["name"] for c in coarse["characters"] if c.get("already_exists")}
    existing_locs = {l["name"] for l in coarse["locations"] if l.get("already_exists")}
    merged = _merge_deep_results(segment_outputs, existing_chars, existing_locs)

    _prune_preview_cache()
    preview_id = f"acp-{uuid.uuid4().hex[:12]}"
    _PREVIEW_CACHE[preview_id] = {
        "novel_id": str(novel_id),
        "created_at": time.time(),
        "data": merged,
    }

    counts = {k: len(v) for k, v in merged.items()}
    return {
        "success": True,
        "partial": bool(failed_segments),
        "warning": (f"有 {len(failed_segments)} 段抽取失败，已展示其余 {len(segment_outputs)} 段的抽取结果。" if failed_segments else ""),
        "novel_id": str(novel_id),
        "novel_title": novel_title,
        "preview_id": preview_id,
        "elapsed_ms": elapsed_ms,
        "preview": merged,
        "counts": counts,
        "token_usage": token_usage,
        "segments_total": len(segments),
        "segments_succeeded": len(segment_outputs),
        "segments_detail": sorted(segments_detail, key=lambda x: x["segment_index"]),
        "failed_segments": failed_segments,
        "completeness_before": coarse["completeness_before"],
    }


def _filter_by_selection(items: List[Dict[str, Any]], indices: Optional[List[int]]) -> List[Dict[str, Any]]:
    if indices is None:
        return items
    picked = []
    for idx in indices:
        if isinstance(idx, int) and 0 <= idx < len(items):
            picked.append(items[idx])
    return picked


async def apply_auto_complete(
    db,
    novel_id: str,
    *,
    preview_id: Optional[str] = None,
    selections: Optional[Dict[str, List[int]]] = None,
    payload: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """分档 3：用户确认后单事务原子入库到三视图与完整度真源表。"""
    nid = str(novel_id)
    novels = await _fetch_rows(db, "SELECT id, title FROM novels WHERE CAST(id AS TEXT) = ?", (nid,))
    if not novels:
        raise ValueError(f"未找到作品（id={novel_id}）")

    source_data: Optional[Dict[str, List[Dict[str, Any]]]] = None
    if payload is not None:
        source_data = {
            k: list(payload.get(k) or [])
            for k in ("characters", "relationships", "locations", "events", "foreshadowings", "world_settings")
        }
    elif preview_id:
        cached = get_cached_preview(preview_id, nid)
        if not cached:
            raise ValueError("预览批次不存在或已过期，请重新抽取后再确认入库")
        sel = selections or {}
        source_data = {
            k: _filter_by_selection(list(cached.get(k) or []), sel.get(k))
            for k in ("characters", "relationships", "locations", "events", "foreshadowings", "world_settings")
        }
    else:
        raise ValueError("请提供 preview_id 或确认后的待入库数据 payload")

    completeness_before = await compute_setting_completeness(db, nid)
    now_iso = datetime.now().isoformat()

    stats = {
        "characters_inserted": 0,
        "characters_enriched": 0,
        "relationships_inserted": 0,
        "locations_inserted": 0,
        "location_links_inserted": 0,
        "events_inserted": 0,
        "foreshadowings_inserted": 0,
        "world_settings_inserted": 0,
        "skipped_duplicates": 0,
    }

    has_rel_table = await _table_exists(db, "character_relationships")
    has_we_table = await _table_exists(db, "world_entities")
    has_wr_table = await _table_exists(db, "world_relationships")
    has_te_table = await _table_exists(db, "timeline_events")
    has_fs_table = await _table_exists(db, "foreshadowings")
    has_ws_table = await _table_exists(db, "world_settings")

    await db.execute("BEGIN")
    try:
        # 1) 人物：查重插入；已有则只补填空字段（不覆写用户已手写内容）
        existing_char_rows = await _fetch_rows(
            db,
            "SELECT id, name, description, personality, background, faction, identity "
            "FROM characters WHERE CAST(novel_id AS TEXT) = ? "
            "AND deleted_at IS NULL AND COALESCE(status, 'active') != 'deleted'",
            (nid,),
        )
        char_id_by_name: Dict[str, int] = {}
        char_row_by_name: Dict[str, Dict[str, Any]] = {}
        for r in existing_char_rows:
            cn = canonical_character_name(r["name"])
            if cn:
                char_id_by_name[cn] = int(r["id"])
                char_row_by_name[cn] = r

        for ch in source_data["characters"]:
            name = canonical_character_name(str(ch.get("name") or ""))
            if not name or is_placeholder_character(name):
                continue
            desc = str(ch.get("description") or "").strip()
            pers = str(ch.get("personality") or "").strip()
            bg = str(ch.get("background") or "").strip()
            fac = str(ch.get("faction") or "").strip()
            ident = str(ch.get("identity") or "").strip()
            imp = str(ch.get("importance") or "supporting").strip() or "supporting"

            if name in char_id_by_name:
                old = char_row_by_name[name]
                updates: Dict[str, str] = {}
                for col, val in (("description", desc), ("personality", pers), ("background", bg), ("faction", fac), ("identity", ident)):
                    if val and not str(old.get(col) or "").strip():
                        updates[col] = val
                if updates:
                    set_clause = ", ".join(f"{k} = ?" for k in updates) + ", updated_at = ?"
                    await db.execute(
                        f"UPDATE characters SET {set_clause} WHERE id = ?",
                        (*updates.values(), now_iso, char_id_by_name[name]),
                    )
                    stats["characters_enriched"] += 1
                else:
                    stats["skipped_duplicates"] += 1
            else:
                cur = await db.execute(
                    "INSERT INTO characters (novel_id, name, description, personality, background, faction, identity, importance, status, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
                    (nid, name, desc, pers, bg, fac, ident, imp, now_iso, now_iso),
                )
                char_id_by_name[name] = int(cur.lastrowid)
                stats["characters_inserted"] += 1

        # 2) 人物关系
        if has_rel_table:
            existing_rels = {
                (int(r["source_character_id"]), int(r["target_character_id"]), str(r["relation_type"] or ""))
                for r in await _fetch_rows(
                    db,
                    "SELECT source_character_id, target_character_id, relation_type "
                    "FROM character_relationships WHERE CAST(novel_id AS TEXT) = ?",
                    (nid,),
                )
            }
            for rel in source_data["relationships"]:
                src = canonical_character_name(str(rel.get("source") or ""))
                tgt = canonical_character_name(str(rel.get("target") or ""))
                rtype = str(rel.get("relation_type") or "关联").strip() or "关联"
                sid = char_id_by_name.get(src)
                tid = char_id_by_name.get(tgt)
                if not sid or not tid or sid == tid:
                    continue
                if (sid, tid, rtype) in existing_rels or (tid, sid, rtype) in existing_rels:
                    stats["skipped_duplicates"] += 1
                    continue
                try:
                    aff = int(rel.get("affinity_score") or 0)
                except (TypeError, ValueError):
                    aff = 0
                await db.execute(
                    "INSERT INTO character_relationships (novel_id, source_character_id, target_character_id, relation_type, affinity_score, description, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (nid, sid, tid, rtype, max(-100, min(100, aff)), str(rel.get("description") or "").strip(), now_iso, now_iso),
                )
                existing_rels.add((sid, tid, rtype))
                stats["relationships_inserted"] += 1

        # 3) 地点（world_entities + world_relationships 层级）
        loc_id_by_name: Dict[str, int] = {}
        if has_we_table:
            existing_locs = await _fetch_rows(
                db,
                "SELECT id, name, map_x, map_y FROM world_entities "
                "WHERE CAST(novel_id AS TEXT) = ? AND entity_type = 'location' "
                "AND COALESCE(entity_status, 'active') = 'active'",
                (nid,),
            )
            for r in existing_locs:
                loc_id_by_name[(r["name"] or "").strip()] = int(r["id"])

            grid_idx = len(existing_locs)
            pending_parents: List[Tuple[str, str]] = []
            for loc in source_data["locations"]:
                name = str(loc.get("name") or "").strip()
                if not name:
                    continue
                desc = str(loc.get("description") or "").strip()
                parent = str(loc.get("parent_name") or "").strip()
                if parent and parent != name:
                    pending_parents.append((name, parent))
                if name in loc_id_by_name:
                    stats["skipped_duplicates"] += 1
                    continue
                # 给新地点分配不重叠的初排坐标（0.15~0.85 归一化网格，避免地图上全堆成孤立未定位节点）
                col = grid_idx % 5
                row_i = grid_idx // 5
                mx = round(0.18 + col * 0.16, 3)
                my = round(0.20 + (row_i % 4) * 0.18, 3)
                grid_idx += 1
                cur = await db.execute(
                    "INSERT INTO world_entities "
                    "(novel_id, entity_type, name, canonical_name, summary, description, map_x, map_y, importance, auto_extracted, user_confirmed, entity_status, provenance, confidence, created_at, updated_at) "
                    "VALUES (?, 'location', ?, ?, ?, ?, ?, ?, 1, 1, 1, 'active', 'import_auto_complete', 0.85, ?, ?)",
                    (nid, name, name, desc[:120], desc, mx, my, now_iso, now_iso),
                )
                loc_id_by_name[name] = int(cur.lastrowid)
                stats["locations_inserted"] += 1

            if has_wr_table and pending_parents:
                existing_wr = {
                    (int(r["source_id"]), int(r["target_id"]), str(r["predicate"] or ""))
                    for r in await _fetch_rows(
                        db,
                        "SELECT source_id, target_id, predicate FROM world_relationships "
                        "WHERE CAST(novel_id AS TEXT) = ? AND COALESCE(status, 'active') = 'active'",
                        (nid,),
                    )
                }
                for child_name, parent_name in pending_parents:
                    cid = loc_id_by_name.get(child_name)
                    pid = loc_id_by_name.get(parent_name)
                    if not cid or not pid or cid == pid:
                        continue
                    if (cid, pid, "located_in") in existing_wr:
                        continue
                    await db.execute(
                        "INSERT INTO world_relationships "
                        "(novel_id, source_id, target_id, relation_type, label, predicate, weight, description, auto_extracted, user_confirmed, status, provenance, confidence, created_at, updated_at) "
                        "VALUES (?, ?, ?, 'located_in', '位于', 'located_in', 1.0, '', 1, 1, 'active', 'import_auto_complete', 0.85, ?, ?)",
                        (nid, cid, pid, now_iso, now_iso),
                    )
                    existing_wr.add((cid, pid, "located_in"))
                    stats["location_links_inserted"] += 1

        # 4) 时间线事件
        if has_te_table:
            existing_events = {
                (str(r["title"] or "").strip(), str(r["chapter"] or "").strip())
                for r in await _fetch_rows(
                    db,
                    "SELECT title, chapter FROM timeline_events WHERE CAST(novel_id AS TEXT) = ? "
                    "AND deleted_at IS NULL AND COALESCE(status, 'active') != 'deleted'",
                    (nid,),
                )
            }
            sort_base = len(existing_events)
            for idx, ev in enumerate(source_data["events"]):
                title = str(ev.get("title") or "").strip()
                ch_label = str(ev.get("chapter") or "").strip()
                if not title:
                    continue
                if (title, ch_label) in existing_events:
                    stats["skipped_duplicates"] += 1
                    continue
                links = ev.get("linked_entities") if isinstance(ev.get("linked_entities"), list) else []
                await db.execute(
                    "INSERT INTO timeline_events "
                    "(novel_id, title, description, time_label, chapter, event_type, sort_order, importance, status, linked_entities, is_turning_point, auto_extracted, source, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, 1, 'import_auto_complete', ?, ?)",
                    (
                        nid, title, str(ev.get("description") or "").strip(),
                        str(ev.get("time_label") or "").strip(), ch_label,
                        str(ev.get("event_type") or "plot").strip() or "plot",
                        sort_base + idx + 1,
                        str(ev.get("importance") or "normal").strip() or "normal",
                        json.dumps(links, ensure_ascii=False),
                        1 if str(ev.get("event_type") or "") == "turning" else 0,
                        now_iso, now_iso,
                    ),
                )
                existing_events.add((title, ch_label))
                stats["events_inserted"] += 1

        # 5) 伏笔
        if has_fs_table:
            existing_fs = {
                str(r["title"] or "").strip()
                for r in await _fetch_rows(
                    db,
                    "SELECT title FROM foreshadowings WHERE CAST(novel_id AS TEXT) = ? "
                    "AND deleted_at IS NULL AND COALESCE(status, 'open') != 'deleted'",
                    (nid,),
                )
            }
            for fs in source_data["foreshadowings"]:
                title = str(fs.get("title") or "").strip()
                if not title:
                    continue
                if title in existing_fs:
                    stats["skipped_duplicates"] += 1
                    continue
                resolve_ch = str(fs.get("resolve_chapter") or "").strip()
                status = str(fs.get("status") or ("resolved" if resolve_ch else "open")).strip().lower()
                if status not in ("open", "resolved"):
                    status = "open"
                await db.execute(
                    "INSERT INTO foreshadowings "
                    "(novel_id, title, description, category, plant_chapter, resolve_chapter, status, priority, importance, is_revealed, reveal_chapter, created_at, updated_at) "
                    "VALUES (?, ?, ?, 'plot', ?, ?, ?, 1, 'normal', ?, ?, ?, ?)",
                    (
                        nid, title, str(fs.get("description") or "").strip(),
                        str(fs.get("plant_chapter") or "").strip(), resolve_ch, status,
                        1 if status == "resolved" else 0, resolve_ch,
                        now_iso, now_iso,
                    ),
                )
                existing_fs.add(title)
                stats["foreshadowings_inserted"] += 1

        # 6) 世界观核心设定
        if has_ws_table:
            existing_ws = {
                (str(r["category"] or "").strip(), str(r["name"] or "").strip())
                for r in await _fetch_rows(
                    db,
                    "SELECT category, name FROM world_settings WHERE CAST(novel_id AS TEXT) = ? "
                    "AND deleted_at IS NULL AND COALESCE(status, 'active') != 'deleted'",
                    (nid,),
                )
            }
            for ws in source_data["world_settings"]:
                name = str(ws.get("name") or "").strip()
                cat = str(ws.get("category") or "地理").strip() or "地理"
                if not name:
                    continue
                if (cat, name) in existing_ws:
                    stats["skipped_duplicates"] += 1
                    continue
                await db.execute(
                    "INSERT INTO world_settings (novel_id, category, name, description, status, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, 'active', ?, ?)",
                    (nid, cat, name, str(ws.get("description") or "").strip(), now_iso, now_iso),
                )
                existing_ws.add((cat, name))
                stats["world_settings_inserted"] += 1

        await db.execute("COMMIT")
    except Exception:
        await db.execute("ROLLBACK")
        raise

    completeness_after = await compute_setting_completeness(db, nid)
    return {
        "success": True,
        "novel_id": nid,
        "applied": stats,
        "completeness_before": completeness_before,
        "completeness_after": completeness_after,
        "score_delta": int(completeness_after.get("overall_score", 0)) - int(completeness_before.get("overall_score", 0)),
    }
