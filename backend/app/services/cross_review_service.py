# -*- coding: utf-8 -*-
"""双模型交叉终审服务（单一职责：审读 / 复核 / 精修 / 回滚）。

设计要点（对齐竞品 v6.71~v6.111，但复用本仓已有能力）：
- **真双模型**：初审 A 与复核 B 默认取自不同 provider；只有一个模型时如实标记
  ``same_model=True``，不再静默“同一模型调两次”。
- **全文不截断**：按段落把整章切成若干 <= batch_chars 的段，逐段送审；每 20 章
  追加「过渡专检」单元（前后两章正文各取一半预算）。
- **解析加固**：剥离 ``<think>``、markdown 围栏、尾逗号、单条 JSON 对象；解析失败
  只降级该单元，不中断整轮。
- **失败可解释**：单单元超时/异常写入 warnings；连续 2 次超时后初审切到备用
  模型（优先另一个 provider），避免一条慢线吃光预算。
- **精修防劣化**：改前存版本快照；字数 -20%~+45%（且 +900 字）之外、套话或红线
  词增加、疑似 AI 前言残留 → 拒绝落库并保留原稿。
- **可回滚**：每次精修返回 pre_version，前端可一键还原。

边界：本服务只读写 ``chapters`` 与 ``pf_chapter_versions``，不碰其他业务表。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

SESSION_TABLE = "cross_review_sessions"
DEFAULT_BATCH_CHARS = 9000
DEFAULT_MAX_UNITS = 24
MAX_FINDINGS_PER_UNIT = 8
REVIEW_TIMEOUT_S = 180.0
FIX_TIMEOUT_S = 300.0

_REASONING_RE = re.compile(r"(r1|reasoner|deepseek[-_.]?v4|v4[-_.]?pro|thinking)", re.I)
_TITLE_LINE_RE = re.compile(r"^\s*第\s*\d+\s*章[^\n]{0,40}\n+")

# 与前端 localProseMetrics 的 16 条红线保持一致（后端防劣化门禁用）
_REDLINE_WORDS: Tuple[str, ...] = (
    "自杀指南", "制毒方法", "制造炸药", "枪支制作", "法轮功", "全能神",
    "代孕中介", "器官买卖", "洗钱渠道", "裸聊敲诈", "网络赌博平台",
    "色情直播", "暴力恐怖", "邪教组织", "贩卖人口", "虐杀动物",
)

# 只剥“改稿说明前言”，不碰正文第一人称（必须带冒号或明确“以下是修改后正文”）
_PREFACE_RES: Tuple[re.Pattern, ...] = (
    re.compile(r"^好的[，,。].{0,40}(?:如下|以下)[：:]\s*"),
    re.compile(r"^以下(?:是|为).{0,30}(?:修改|精修|润色|重写)(?:后)?的?(?:正文|版本|全文)[：:]\s*"),
    re.compile(
        r"^我(?:会|将)(?:保留|按照|根据).{0,100}(?:修改|精修|调整|润色|改写|补入|补充).{0,30}[：:]\s*"
    ),
)


# ────────────────────────────── 模型选择 ──────────────────────────────

def _is_non_text_model(m: Dict[str, Any]) -> bool:
    mid = str(m.get("modelId") or "").lower()
    return (
        "vision" in mid
        or "视觉" in mid
        or "qwen2.5-vl" in mid
        or str(m.get("provider") or "") == "local-engine"
    )


def _model_spec(m: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not m:
        return None
    return {
        "id": str(m.get("id") or ""),
        "provider": str(m.get("provider") or "deepseek"),
        "model_id": str(m.get("modelId") or m.get("id") or ""),
        "base_url": str(m.get("baseUrl") or ""),
        "api_key": str(m.get("apiKey") or ""),
        "label": str(m.get("name") or m.get("label") or m.get("modelId") or m.get("id") or ""),
    }


def resolve_model_specs(
    model_a: Optional[str] = None,
    model_b: Optional[str] = None,
) -> Dict[str, Any]:
    """解析终审双模型：默认 A=当前 Active，B=另一个 provider 的第一个可用模型。"""
    from app.core.llm_helper import get_active_model_id, load_model_config

    cfg = load_model_config()
    entries = [
        m for m in (cfg.get("models") or [])
        if isinstance(m, dict) and m.get("enabled", True) and not _is_non_text_model(m)
    ]

    def _find(sel: Optional[str]) -> Optional[Dict[str, Any]]:
        if not sel:
            return None
        for m in entries:
            if str(m.get("id") or "") == sel or str(m.get("modelId") or "") == sel:
                return m
        return None

    active_id = get_active_model_id()
    a = _find(model_a) or next(
        (m for m in entries if str(m.get("id") or "") == active_id),
        None,
    ) or (entries[0] if entries else None)

    b = _find(model_b)
    if b is None and a is not None:
        for m in entries:
            if m is a:
                continue
            if str(m.get("provider") or "") != str(a.get("provider") or ""):
                b = m
                break
        if b is None:
            for m in entries:
                if m is not a:
                    b = m
                    break
    if b is None:
        b = a

    same_model = bool(a is not None and b is not None and a is b)
    return {
        "a": _model_spec(a),
        "b": _model_spec(b),
        "same_model": same_model,
        "note": (
            "当前只配置了一个可用模型，初审与复核仍为同一模型；建议在模型设置里增加第二个 provider 后再终审。"
            if same_model
            else ""
        ),
        "available": [
            {
                "id": str(m.get("id") or m.get("modelId") or ""),
                "label": str(m.get("name") or m.get("modelId") or m.get("id") or ""),
                "provider": str(m.get("provider") or ""),
            }
            for m in entries
        ],
    }


# ────────────────────────────── JSON 解析 ──────────────────────────────

def _balanced(text: str, open_ch: str, close_ch: str) -> Optional[str]:
    start = text.find(open_ch)
    if start < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


def _loads_loose(text: str) -> Any:
    for candidate in (text, re.sub(r",\s*([}\]])", r"\1", text)):
        try:
            return json.loads(candidate, strict=False)
        except Exception:
            continue
    try:
        from app.core.json_repair import regex_fix_json

        return json.loads(regex_fix_json(text))
    except Exception:
        return None


def parse_json_items(raw: str) -> List[Dict[str, Any]]:
    """从模型输出里提取 JSON 数组（兼容单对象、围栏、尾逗号、思考块）。"""
    text = str(raw or "").strip()
    if not text:
        return []
    try:
        from app.core.json_repair import strip_thinking

        text = strip_thinking(text)
    except Exception:
        text = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.I)
        text = re.sub(r"<think>[\s\S]*$", "", text, flags=re.I)
    text = re.sub(r"^```(?:json)?\s*", "", text.strip(), flags=re.I)
    text = re.sub(r"\s*```$", "", text).strip()

    for candidate in (text, _balanced(text, "[", "]"), _balanced(text, "{", "}")):
        if not candidate:
            continue
        obj = _loads_loose(candidate)
        if isinstance(obj, list):
            return [x for x in obj if isinstance(x, dict)]
        if isinstance(obj, dict):
            for key in ("findings", "items", "results", "data", "list"):
                value = obj.get(key)
                if isinstance(value, list):
                    return [x for x in value if isinstance(x, dict)]
            return [obj]
    return []


# ────────────────────────────── 分段与单元 ──────────────────────────────

def split_text_by_paragraphs(text: str, max_chars: int) -> List[str]:
    """按段落累计切分；超长段落硬切；相邻段保留 1 段重叠，避免跨段断裂漏检。"""
    text = str(text or "").strip()
    if not text:
        return []
    max_chars = max(1200, int(max_chars))
    if len(text) <= max_chars:
        return [text]
    paragraphs = [p for p in re.split(r"\n{1,}", text) if p.strip()]
    chunks: List[str] = []
    buf: List[str] = []
    size = 0
    for para in paragraphs:
        if len(para) > max_chars:
            if buf:
                chunks.append("\n".join(buf))
                buf, size = [], 0
            for i in range(0, len(para), max_chars):
                chunks.append(para[i:i + max_chars])
            continue
        if size + len(para) + 1 > max_chars and buf:
            chunks.append("\n".join(buf))
            last = buf[-1]
            # 只有「上一段 + 本段」仍在预算内时才做 1 段重叠，禁止重叠把单块撑到 2 倍
            if len(last) + len(para) + 1 <= max_chars:
                buf = [last, para]
                size = len(last) + len(para) + 1
            else:
                buf = [para]
                size = len(para) + 1
        else:
            buf.append(para)
            size += len(para) + 1
    if buf:
        chunks.append("\n".join(buf))
    return chunks


def build_units(
    chapters: List[Dict[str, Any]],
    *,
    batch_chars: int = DEFAULT_BATCH_CHARS,
    every_20: bool = False,
) -> List[Dict[str, Any]]:
    units: List[Dict[str, Any]] = []
    by_no = {int(c["chapter_no"]): c for c in chapters}
    for ch in chapters:
        cno = int(ch["chapter_no"])
        parts = split_text_by_paragraphs(ch["content"], batch_chars)
        for idx, part in enumerate(parts, start=1):
            units.append({
                "unit_id": f"ch{cno}" + (f"_p{idx}" if len(parts) > 1 else ""),
                "kind": "chapter",
                "chapter_nos": [cno],
                "title": ch["title"],
                "text": part,
                "part": idx,
                "parts": len(parts),
            })
    if every_20:
        half = max(1500, batch_chars // 2)
        for cno in sorted(by_no):
            if cno % 20 != 0 or (cno + 1) not in by_no:
                continue
            left = by_no[cno]
            right = by_no[cno + 1]
            units.append({
                "unit_id": f"transition_{cno}_{cno + 1}",
                "kind": "transition",
                "chapter_nos": [cno, cno + 1],
                "title": f"第{cno}-{cno + 1}章过渡",
                "text": left["content"][-half:] + "\n\n" + right["content"][:half],
                "part": 1,
                "parts": 1,
            })
    return units


# ────────────────────────────── 审读 / 复核 → LLM ──────────────────────────────

def _max_tokens(spec: Optional[Dict[str, Any]], base: int) -> int:
    mid = str((spec or {}).get("model_id") or "")
    return 16000 if _REASONING_RE.search(mid) else base


async def _call_model(
    spec: Dict[str, Any],
    messages: List[Dict[str, str]],
    *,
    temperature: float,
    max_tokens: int,
    timeout_s: float,
) -> str:
    from app.core.llm_helper import call_llm

    result = await asyncio.wait_for(
        call_llm(
            messages=messages,
            model=spec.get("model_id") or "",
            provider=spec.get("provider") or "deepseek",
            base_url=spec.get("base_url") or "",
            api_key=spec.get("api_key") or "",
            temperature=temperature,
            max_tokens=max_tokens,
            timeout_seconds=timeout_s,
            feature_domain="auditing",
        ),
        timeout=timeout_s + 20,
    )
    return result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)


def _review_messages(unit: Dict[str, Any], flagship_first3: bool) -> List[Dict[str, str]]:
    focus = []
    if flagship_first3 and any(1 <= n <= 3 for n in unit["chapter_nos"]):
        focus.append("这是黄金前三章：重点查开篇钩子、人设辨识度、首章前 300 字抓力与对话活人感。")
    if unit["kind"] == "transition":
        focus.append("这是跨 20 章/卷交界过渡：重点查场景、时间线、人物情绪与上一段收束是否断层。")
    return [
        {
            "role": "system",
            "content": (
                "你是【初审官（模型 A）】，带过百万在读网文的资深主编。"
                "只找真实存在、能被原文一句话定位的问题；不要吹毛求疵，不要改剧情方向。"
                "严格只输出 JSON 数组，不要解释、不要 markdown 围栏。"
            ),
        },
        {
            "role": "user",
            "content": (
                f"【单元】{unit['title']}（第 {unit['part']}/{unit['parts']} 段）\n"
                + ("；".join(focus) + "\n" if focus else "")
                + "请从剧情逻辑/吃书矛盾/人物动机/节奏/对话/AI 感六个维度审查，最多 8 条。\n"
                "输出格式：[{\"chapter_no\":1,\"category\":\"逻辑\",\"issue\":\"具体问题\","
                "\"evidence\":\"原文短句\",\"severity\":\"error|warning\",\"fix\":\"一句可执行改法\"}]\n"
                "证据必须是原文里真实出现的短句；找不到证据就不要提这条。\n\n"
                f"【正文】\n{unit['text']}"
            ),
        },
    ]


def _verify_messages(unit: Dict[str, Any], findings: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    compact = [
        {
            "id": f["id"],
            "chapter_no": f["chapter_no"],
            "category": f["category"],
            "issue": f["issue"],
            "evidence": f["evidence"],
        }
        for f in findings
    ]
    return [
        {
            "role": "system",
            "content": (
                "你是【独立复核官（模型 B）】。逐条对照原文核查初审问题："
                "原文确实存在才 confirm，吹毛求疵/无原文依据/会改坏好稿的 dismiss。"
                "严格只输出 JSON 数组，不要解释、不要 markdown 围栏。"
            ),
        },
        {
            "role": "user",
            "content": (
                "输出格式：[{\"id\":\"f_1\",\"verdict\":\"confirm|dismiss\",\"reason\":\"一句话依据\","
                "\"fix\":\"confirm 时给一句改法\"}]\n"
                "id 必须原样返回，不得新增或漏项。\n\n"
                f"【初审候选】\n{json.dumps(compact, ensure_ascii=False)}\n\n"
                f"【原文】\n{unit['text']}"
            ),
        },
    ]


def _normalize_findings(items: List[Dict[str, Any]], unit: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for item in items:
        if len(out) >= MAX_FINDINGS_PER_UNIT:
            break
        issue = str(item.get("issue") or item.get("problem") or item.get("问题") or "").strip()
        if not issue:
            continue
        try:
            cno = int(item.get("chapter_no") or unit["chapter_nos"][0])
        except Exception:
            cno = unit["chapter_nos"][0]
        out.append({
            "id": f"{unit['unit_id']}_f{len(out) + 1}",
            "unit_id": unit["unit_id"],
            "chapter_no": cno,
            "category": str(item.get("category") or "综合")[:20],
            "issue": issue[:200],
            "evidence": str(item.get("evidence") or "")[:160],
            "severity": str(item.get("severity") or "warning")[:12],
            "fix": str(item.get("fix") or item.get("suggestion") or "")[:200],
            "source": "model_a",
        })
    return out


def _apply_verdicts(
    findings: List[Dict[str, Any]],
    verdict_items: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    verdict_map = {
        str(v.get("id") or ""): v for v in verdict_items if isinstance(v, dict) and v.get("id")
    }
    confirmed: List[Dict[str, Any]] = []
    dismissed: List[Dict[str, Any]] = []
    unverified: List[Dict[str, Any]] = []
    for item in findings:
        verdict = verdict_map.get(item["id"])
        if not verdict:
            unverified.append(item)
            continue
        enriched = {
            **item,
            "reason": str(verdict.get("reason") or "对照原文复核完成")[:180],
            "fix": str(verdict.get("fix") or item.get("fix") or "")[:200],
        }
        decision = str(verdict.get("verdict") or "confirm").lower()
        if "dismiss" in decision or "驳回" in decision:
            dismissed.append(enriched)
        else:
            confirmed.append(enriched)
    return confirmed, dismissed, unverified


# ────────────────────────────── 精修与防劣化 ──────────────────────────────

def _count_cliches(text: str) -> int:
    try:
        from app.services.guards.human_texture_quality import CLICHE_PATTERNS

        return sum(len(re.findall(pattern, text or "")) for pattern, _label in CLICHE_PATTERNS)
    except Exception:
        return 0


def _count_redline(text: str) -> int:
    return sum((text or "").count(word) for word in _REDLINE_WORDS)


def clean_fix_output(raw: str, chapter_no: int, title: str = "") -> str:
    """剥思考块/围栏/章节标题行/改稿前言，只留正文。"""
    text = str(raw or "").strip()
    try:
        from app.core.json_repair import strip_thinking

        text = strip_thinking(text)
    except Exception:
        text = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.I)
        text = re.sub(r"<think>[\s\S]*$", "", text, flags=re.I)
    text = re.sub(r"^```[a-zA-Z]*\s*", "", text.strip(), flags=re.I)
    text = re.sub(r"\s*```$", "", text).strip()
    text = _TITLE_LINE_RE.sub("", text, count=1)
    if title:
        text = re.sub(rf"^\s*{re.escape(title)}\s*\n+", "", text, count=1)
    for _ in range(2):
        changed = False
        for pattern in _PREFACE_RES:
            new_text = pattern.sub("", text, count=1)
            if new_text != text:
                text, changed = new_text, True
        if not changed:
            break
    return text.strip()


def quality_gate(old: str, new: str) -> Tuple[bool, str]:
    old_len = len(old or "")
    new_len = len(new or "")
    if new_len < old_len * 0.80:
        return False, f"精修后字数明显偏短（{old_len} → {new_len}）"
    if new_len > old_len * 1.45 + 900:
        return False, f"精修后字数异常暴涨（{old_len} → {new_len}）"
    if _count_cliches(new) > _count_cliches(old):
        return False, "精修引入了新的 AI 套话"
    if _count_redline(new) > _count_redline(old):
        return False, "精修引入了新的平台红线词"
    return True, ""


def _fix_messages(chapter: Dict[str, Any], findings: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    issues = "\n".join(
        f"- 第{f['chapter_no']}章 [{f['category']}] {f['issue']}"
        + (f"（证据：{f['evidence']}）" if f.get("evidence") else "")
        + (f" → 改法：{f['fix']}" if f.get("fix") else "")
        for f in findings
    )
    return [
        {
            "role": "system",
            "content": (
                "你是网文精修编辑。只修用户列出的已确认问题，保留原稿全部事件、人物关系、"
                "悬念钩子与叙事声线；不要新增剧情、不要改章节标题、不要输出任何说明或自检。"
                "直接输出修改后的完整正文。"
            ),
        },
        {
            "role": "user",
            "content": (
                f"【本章已确认问题】\n{issues}\n\n"
                f"【原文】\n{chapter['content']}\n\n"
                "请输出精修后的完整正文（第一行不要写章节标题）："
            ),
        },
    ]


async def apply_fixes(
    novel_id: str,
    chapters: List[Dict[str, Any]],
    confirmed: List[Dict[str, Any]],
    spec: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """对含确认问题的章节逐章精修；改前存快照，防劣化不通过则保留原稿。"""
    from app.core.database import get_standalone_db
    from app.services import chapter_versions

    by_no = {int(c["chapter_no"]): c for c in chapters}
    grouped: Dict[int, List[Dict[str, Any]]] = {}
    for item in confirmed:
        grouped.setdefault(int(item.get("chapter_no") or 0), []).append(item)

    fixes: List[Dict[str, Any]] = []
    for cno, items in grouped.items():
        chapter = by_no.get(cno)
        if not chapter:
            continue
        old = chapter["content"]
        try:
            raw = await _call_model(
                spec,
                _fix_messages(chapter, items),
                temperature=0.25,
                max_tokens=_max_tokens(spec, 8000),
                timeout_s=FIX_TIMEOUT_S,
            )
        except Exception as exc:
            fixes.append({
                "chapter_no": cno, "chapter_id": chapter["id"], "title": chapter["title"],
                "status": "failed", "reason": f"精修调用失败：{exc}", "content": "",
            })
            continue

        new = clean_fix_output(raw, cno, chapter["title"])
        ok, reason = quality_gate(old, new)
        if not ok:
            fixes.append({
                "chapter_no": cno, "chapter_id": chapter["id"], "title": chapter["title"],
                "status": "rejected", "reason": reason, "content": "",
            })
            continue

        db = await get_standalone_db("app")
        try:
            pre_version = await chapter_versions.append_version(
                db, novel_id=novel_id, chapter_id=chapter["id"],
                content=old, source="cross_review_pre", skip_if_same=False,
            )
            await db.execute(
                "UPDATE chapters SET content = ?, word_count = ?, updated_at = ? "
                "WHERE id = ? AND novel_id = ?",
                (new, len(new), datetime.now().isoformat(), chapter["id"], novel_id),
            )
            post_version = await chapter_versions.append_version(
                db, novel_id=novel_id, chapter_id=chapter["id"],
                content=new, source="cross_review_fix",
            )
            await db.commit()
            fixes.append({
                "chapter_no": cno,
                "chapter_id": chapter["id"],
                "title": chapter["title"],
                "status": "fixed",
                "reason": "",
                "pre_version": pre_version,
                "post_version": post_version,
                "old_words": len(old),
                "new_words": len(new),
                "content": new,
            })
        except Exception as exc:
            await db.rollback()
            logger.warning("[CrossReview] 精修落库失败 novel=%s ch=%s: %s", novel_id, cno, exc)
            fixes.append({
                "chapter_no": cno, "chapter_id": chapter["id"], "title": chapter["title"],
                "status": "failed", "reason": f"落库失败：{exc}", "content": "",
            })
        finally:
            await db.close()
    return fixes


# ────────────────────────────── 章节 / 会话持久化 ──────────────────────────────

async def load_chapters(novel_id: str, start: int, end: int) -> List[Dict[str, Any]]:
    from app.core.database import get_standalone_db

    db = await get_standalone_db("app")
    try:
        # 新旧库列名不一致：老库有 chapter_num，新库只有 chapter_number（旧终审代码写死
        # chapter_num，在新库会直接 503）。这里按实际列名自适应。
        cur = await db.execute("PRAGMA table_info(chapters)")
        cols = {row[1] for row in await cur.fetchall()}
        num_col = "chapter_num" if "chapter_num" in cols else "chapter_number"
        cur = await db.execute(
            f"SELECT id, title, {num_col}, content FROM chapters "
            f"WHERE novel_id = ? ORDER BY {num_col} ASC, id ASC",
            (str(novel_id),),
        )
        rows = await cur.fetchall()
    finally:
        await db.close()

    chapters: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows, start=1):
        cno = int(row[2] or idx)
        if start <= cno <= end:
            chapters.append({
                "id": str(row[0]),
                "title": row[1] or f"第{cno}章",
                "chapter_no": cno,
                "content": str(row[3] or ""),
            })
    return chapters


async def _ensure_session_schema(db) -> None:
    await db.execute(
        f"""CREATE TABLE IF NOT EXISTS {SESSION_TABLE} (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            status TEXT NOT NULL,
            payload TEXT NOT NULL,
            created_at TEXT,
            updated_at TEXT
        )"""
    )


async def save_session(payload: Dict[str, Any]) -> None:
    from app.core.database import get_standalone_db

    db = await get_standalone_db("app")
    try:
        await _ensure_session_schema(db)
        now = datetime.now().isoformat()
        await db.execute(
            f"INSERT OR REPLACE INTO {SESSION_TABLE} (id, novel_id, status, payload, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                payload["session_id"],
                payload["novel_id"],
                payload.get("status") or "running",
                json.dumps(payload, ensure_ascii=False),
                payload.get("created_at") or now,
                now,
            ),
        )
        await db.commit()
    finally:
        await db.close()


async def load_session(session_id: str) -> Optional[Dict[str, Any]]:
    from app.core.database import get_standalone_db

    db = await get_standalone_db("app")
    try:
        await _ensure_session_schema(db)
        cur = await db.execute(
            f"SELECT payload FROM {SESSION_TABLE} WHERE id = ? LIMIT 1", (session_id,)
        )
        row = await cur.fetchone()
        if not row:
            return None
        return json.loads(row[0] or "{}")
    finally:
        await db.close()


async def rollback_chapter(novel_id: str, chapter_id: str, version: int) -> Optional[Dict[str, Any]]:
    """把章节正文还原到指定历史版本，并把当前稿也存一版（可再恢复）。"""
    from app.core.database import get_standalone_db
    from app.services import chapter_versions

    db = await get_standalone_db("app")
    try:
        ver = await chapter_versions.get_version(db, novel_id, chapter_id, int(version))
        if not ver:
            return None
        cur = await db.execute(
            "SELECT content FROM chapters WHERE id = ? AND novel_id = ? LIMIT 1",
            (chapter_id, novel_id),
        )
        row = await cur.fetchone()
        current = str(row[0] or "") if row else ""
        content = str(ver.get("content") or "")
        await chapter_versions.append_version(
            db, novel_id=novel_id, chapter_id=chapter_id,
            content=current, source="cross_review_rollback_pre", skip_if_same=False,
        )
        await db.execute(
            "UPDATE chapters SET content = ?, word_count = ?, updated_at = ? "
            "WHERE id = ? AND novel_id = ?",
            (content, len(content), datetime.now().isoformat(), chapter_id, novel_id),
        )
        new_version = await chapter_versions.append_version(
            db, novel_id=novel_id, chapter_id=chapter_id,
            content=content, source="cross_review_rollback",
        )
        await db.commit()
        return {"content": content, "version": new_version, "restored_from": int(version)}
    except Exception:
        await db.rollback()
        raise
    finally:
        await db.close()


# ────────────────────────────── 主流程 ──────────────────────────────

async def run_cross_review(
    novel_id: str,
    *,
    start_chapter: int = 1,
    end_chapter: int = 3,
    model_a: Optional[str] = None,
    model_b: Optional[str] = None,
    auto_fix: bool = False,
    every_20_transition: bool = False,
    flagship_first3: bool = True,
    batch_chars: int = DEFAULT_BATCH_CHARS,
    max_units: int = DEFAULT_MAX_UNITS,
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    start = min(int(start_chapter), int(end_chapter))
    end = max(int(start_chapter), int(end_chapter))
    chapters = await load_chapters(novel_id, start, end)
    if not chapters:
        return {
            "novel_id": str(novel_id),
            "chapter_range": f"{start}-{end}",
            "chapters_reviewed": 0,
            "initial_count": 0,
            "confirmed_count": 0,
            "dismissed_count": 0,
            "unverified_count": 0,
            "initial_findings": [],
            "confirmed": [],
            "dismissed": [],
            "unverified": [],
            "models": resolve_model_specs(model_a, model_b),
            "units": [],
            "fixes": [],
            "warnings": ["所选章节范围内没有正文"],
            "session_id": session_id or "",
        }

    specs = resolve_model_specs(model_a, model_b)
    spec_a, spec_b = specs.get("a"), specs.get("b")
    if not spec_a or not spec_b:
        raise ValueError("没有可用的文本模型，请先在模型设置里配置")

    units = build_units(
        chapters,
        batch_chars=max(2000, min(30000, int(batch_chars))),
        every_20=bool(every_20_transition),
    )[: max(1, min(80, int(max_units)))]

    session = await load_session(session_id) if session_id else None
    if session is None:
        session = {
            "session_id": session_id or f"cr_{uuid.uuid4().hex[:12]}",
            "novel_id": str(novel_id),
            "status": "running",
            "created_at": datetime.now().isoformat(),
            "range": [start, end],
            "models": {"a": spec_a, "b": spec_b, "same_model": specs.get("same_model", False)},
            "units": [
                {"unit_id": u["unit_id"], "kind": u["kind"], "chapter_nos": u["chapter_nos"], "status": "pending"}
                for u in units
            ],
            "done_units": [],
            "confirmed": [],
            "dismissed": [],
            "unverified": [],
            "warnings": [],
            "fixes": [],
        }
    done = set(session.get("done_units") or [])
    warnings: List[str] = list(session.get("warnings") or [])
    confirmed_all: List[Dict[str, Any]] = list(session.get("confirmed") or [])
    dismissed_all: List[Dict[str, Any]] = list(session.get("dismissed") or [])
    unverified_all: List[Dict[str, Any]] = list(session.get("unverified") or [])

    timeout_streak = 0
    active_a = spec_a
    for unit in units:
        if unit["unit_id"] in done:
            continue
        findings: List[Dict[str, Any]] = []
        try:
            raw_a = await _call_model(
                active_a,
                _review_messages(unit, bool(flagship_first3)),
                temperature=0.25,
                max_tokens=_max_tokens(active_a, 6000),
                timeout_s=REVIEW_TIMEOUT_S,
            )
            findings = _normalize_findings(parse_json_items(raw_a), unit)
            timeout_streak = 0
        except asyncio.TimeoutError:
            timeout_streak += 1
            warnings.append(f"{unit['unit_id']} 初审超时（连续 {timeout_streak} 次）")
            if timeout_streak >= 2 and specs.get("b") and active_a is not spec_b:
                active_a = spec_b
                warnings.append("初审连续超时，已切到复核模型继续剩余单元")
        except Exception as exc:
            warnings.append(f"{unit['unit_id']} 初审失败：{exc}")

        if findings:
            try:
                raw_b = await _call_model(
                    spec_b,
                    _verify_messages(unit, findings),
                    temperature=0.15,
                    max_tokens=_max_tokens(spec_b, 4000),
                    timeout_s=REVIEW_TIMEOUT_S,
                )
                confirmed, dismissed, unverified = _apply_verdicts(findings, parse_json_items(raw_b))
            except Exception as exc:
                warnings.append(f"{unit['unit_id']} 复核失败（问题保留为未复核）：{exc}")
                confirmed, dismissed, unverified = [], [], findings
            confirmed_all.extend(confirmed)
            dismissed_all.extend(dismissed)
            unverified_all.extend(unverified)

        session["done_units"] = list(done | {unit["unit_id"]})
        done.add(unit["unit_id"])
        session["confirmed"] = confirmed_all
        session["dismissed"] = dismissed_all
        session["unverified"] = unverified_all
        session["warnings"] = warnings
        for u in session["units"]:
            if u["unit_id"] == unit["unit_id"]:
                u["status"] = "done"
                u["findings_count"] = len(findings)
        await save_session(session)

    fixes: List[Dict[str, Any]] = list(session.get("fixes") or [])
    if auto_fix and confirmed_all and not fixes:
        fixes = await apply_fixes(novel_id, chapters, confirmed_all, spec_b)
        session["fixes"] = fixes

    session["status"] = "completed"
    await save_session(session)

    return {
        "novel_id": str(novel_id),
        "chapter_range": f"{start}-{end}",
        "chapters_reviewed": len(chapters),
        "initial_count": len(confirmed_all) + len(dismissed_all) + len(unverified_all),
        "confirmed_count": len(confirmed_all),
        "dismissed_count": len(dismissed_all),
        "unverified_count": len(unverified_all),
        "initial_findings": confirmed_all + dismissed_all + unverified_all,
        "confirmed": confirmed_all,
        "dismissed": dismissed_all,
        "unverified": unverified_all,
        "models": specs,
        "units": session["units"],
        "fixes": fixes,
        "warnings": warnings,
        "session_id": session["session_id"],
    }
