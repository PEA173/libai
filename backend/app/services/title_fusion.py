"""书名阶段的「爆款熔炉融合」+ 本轮条数（用户口径，2026-12-13）。

用户要的不是「AI 生成书名」再换一个说法，而是：勾上熔炉后，书名不许由单本对标书长出来，
必须先把 A 的金手指 + B 的人设反差 + C 的开篇钩子熔成一个**新的核心创意**，再给它起名；
顺带可选本轮出几条。

三件事，三个纯函数（零 token / 零网络 / 零 DB，可离线复算）：
1. collect_fusion_books：从素材卡里挑出真能熔的书，并**如实**标出每本带了哪几味料——
   只有扫榜卡（书名+简介）、没拆过书的，只能借选题与语气，不能假装它有机制分析；
2. fusion_block：把「哪本、取哪一味、不许拼书名」写成一段提示词；
3. count_block：本轮出几条，覆盖 STAGE_PROMPTS 里写死的「12 个」口径。

为什么提示词里要写死「不许拼书名」：两本书名各取一半（「开局诡宅」+「恋综摆烂」→「开局恋综」）
在字面上永远通顺，撞梗闸门却不认——它比的是与榜书的相似度，拼接出来的新串往往相似度很低。
能把住这道的是「材质必须咬合成新因果」这条要求，落点写在候选的 fusion 字段里，供人复核。
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

# 熔合至少要两本：一本叫借鉴，不叫熔炉。少于这个数就不该让用户勾上。
FUSION_MIN_BOOKS = 2
# 三味料分别从哪本来，最多三本（A 机制 / B 反差 / C 开篇）
FUSION_MAX_BOOKS = 3
# 本轮条数：提示词默认 12；用户可选 3 / 6 / 12。其它值按上限收敛，不认的档位不许悄悄当成 12。
TITLE_COUNT_DEFAULT = 12
TITLE_COUNT_ALLOWED = (3, 6, 12)

ROLE_GOLD = "金手指机制"
ROLE_PERSONA = "人设反差"
ROLE_HOOK = "开篇钩子"


def _clip(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _report_of(card: Dict[str, Any]) -> Dict[str, Any]:
    coverage = card.get("coverage")
    if not isinstance(coverage, dict):
        return {}
    report = coverage.get("report")
    return report if isinstance(report, dict) else {}


def _pick(report: Dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if report.get(key) not in (None, "", [], {}):
            return report[key]
    return None


def _gold_of(card: Dict[str, Any]) -> str:
    """金手指：只取「名字 + 机制」。只写名字的料熔不出因果，熔炉里等于没放。"""
    report = _report_of(card)
    gf = _pick(report, "golden_finger", "goldenFinger") or {}
    if isinstance(gf, str):
        return _clip(gf, 40) if gf and gf != "无" else ""
    if not isinstance(gf, dict):
        return ""
    name = str(gf.get("name") or "").strip()
    if not name or name == "无":
        return ""
    mechanism = str(gf.get("mechanism") or "").strip()
    return f"{name}（{_clip(mechanism, 30)}）" if mechanism else name


def _persona_of(card: Dict[str, Any]) -> str:
    """人设反差：优先取「表面 ≠ 内里」的角色；人设全都表里如一时不硬凑，返回空。"""
    report = _report_of(card)
    chars = _pick(report, "characters") or []
    if not isinstance(chars, list):
        return ""
    for row in chars:
        if not isinstance(row, dict):
            continue
        surface = str(row.get("surface") or "").strip()
        actual = str(row.get("actual") or "").strip()
        if surface and actual and surface != actual:
            role = str(row.get("role") or "主角").strip()
            return f"{role}：表面「{_clip(surface, 18)}」／内里「{_clip(actual, 18)}」"
    return ""


def _hook_of(card: Dict[str, Any]) -> str:
    """开篇钩子：先取开篇设计摘要，再退到第一章的 opening_hook；都没有就空着。"""
    coverage = card.get("coverage")
    cov = coverage if isinstance(coverage, dict) else {}
    opening = cov.get("opening") if isinstance(cov, dict) else None
    if isinstance(opening, dict):
        summary = opening.get("opening_summary") or opening.get("openingSummary")
        if summary:
            return _clip(summary, 60)
        chapters = opening.get("chapters") or []
        if isinstance(chapters, list):
            for ch in chapters:
                if isinstance(ch, dict):
                    hook = ch.get("opening_hook") or ch.get("openingHook")
                    if hook:
                        return _clip(hook, 60)
    report = _report_of(card)
    return _clip(_pick(report, "opening_hook", "openingHook"), 60)


def _market_of(ranking: Optional[Dict[str, Any]]) -> str:
    if not isinstance(ranking, dict):
        return ""
    bits = [
        str(ranking.get("category") or "").strip(),
        "、".join([str(t).strip() for t in (ranking.get("tags") or []) if str(t).strip()][:3]),
        str(ranking.get("heat") or "").strip(),
    ]
    return " / ".join([b for b in bits if b])


def collect_fusion_books(
    ai_content: Optional[Dict[str, Any]],
    explicit: Optional[Sequence[str]] = None,
    limit: int = FUSION_MAX_BOOKS,
) -> List[Dict[str, Any]]:
    """按素材卡挑出参与熔炉的书，返回按「料最足」排好序的清单。

    - 名称口径：扫榜卡与拆书卡都靠 book_title 归并（同书多张范围卡只算一本）；
    - 优先顺序：拆书结论里真取到料（机制/反差/钩子）的书 > 只有扫榜信息的书；
    - explicit（前端明确指定）优先且**只认实际存在的书**：名字对不上就不塞进来，
      免得提示词里出现一本素材库里根本没有的书，模型照着它编。
    """
    cards = (ai_content or {}).get("source_cards") or []
    if not isinstance(cards, list):
        return []
    by_book: Dict[str, Dict[str, Any]] = {}
    for card in cards:
        if not isinstance(card, dict):
            continue
        kind = str(card.get("type") or "")
        if kind not in ("ranking", "book_analysis"):
            continue
        title = str(card.get("book_title") or card.get("title") or "").strip()
        if not title:
            continue
        slot = by_book.setdefault(title, {"title": title, "ranking": None, "decons": []})
        if kind == "ranking" and slot["ranking"] is None:
            slot["ranking"] = card
        elif kind == "book_analysis":
            slot["decons"].append(card)

    rows: List[Dict[str, Any]] = []
    for slot in by_book.values():
        gold = persona = hook = ""
        for decon in slot["decons"]:
            gold = gold or _gold_of(decon)
            persona = persona or _persona_of(decon)
            hook = hook or _hook_of(decon)
        materials = [
            (ROLE_GOLD, gold),
            (ROLE_PERSONA, persona),
            (ROLE_HOOK, hook),
        ]
        rows.append(
            {
                "title": slot["title"],
                "has_intel": any(value for _role, value in materials),
                "materials": [{"role": role, "text": text} for role, text in materials if text],
                "market": _market_of(slot["ranking"]),
            }
        )

    # 排序决定 A/B/C 各是谁，所以按「熔法要的顺序」排：A 必须先是有金手指机制的那本
    # （骨架取 A 的机制），其次人设反差，再其次开篇钩子，没料的垫底。
    # 同分按书名稳定排序：同一份素材每次跑出的 A/B/C 必须一样，否则复跑对照就失效。
    role_order = {ROLE_GOLD: 0, ROLE_PERSONA: 1, ROLE_HOOK: 2}

    def _rank(row: Dict[str, Any]):
        roles = [m["role"] for m in row["materials"]]
        best = min((role_order.get(r, 9) for r in roles), default=9)
        return (best, -len(roles), row["title"])

    rows.sort(key=_rank)

    wanted = [str(t).strip() for t in (explicit or []) if str(t).strip()]
    if wanted:
        index = {row["title"]: row for row in rows}
        picked = [index[t] for t in wanted if t in index]
        # 显式名单不够（书被删了）时用料最足的补满，仍不虚构书名
        for row in rows:
            if len(picked) >= min(limit, len(rows)):
                break
            if row not in picked:
                picked.append(row)
        rows = picked

    return rows[: max(1, limit)]


def fusion_block(books: Sequence[Dict[str, Any]]) -> str:
    """把「哪本、取哪一味」写成提示词。书不够两本时返回空串（调用方据此标未启用，不硬熔）。"""
    picked = [b for b in books if str(b.get("title") or "").strip()]
    if len(picked) < FUSION_MIN_BOOKS:
        return ""
    letters = "ABCDEFG"
    lines = [
        "【爆款熔炉融合（本轮必做，优先于单本借鉴）】",
        "先把下面这几本对标书拆开重熔，熔出**一个全新的核心创意**，再给它起名——不是给某本书换名。",
    ]
    for i, book in enumerate(picked):
        role_text = "；".join(
            f"{m['role']}：{m['text']}" for m in (book.get("materials") or []) if m.get("text")
        )
        if not role_text:
            market = str(book.get("market") or "").strip()
            role_text = (
                f"只有书名与简介（{market or '无分类信息'}），**没有拆书结论**：只能借它的选题与语气"
            )
        lines.append(f"- {letters[i]}《{book['title']}》· 可用料：{role_text}")

    # 每味料落在那几本上，按实际取到料的书点名。留「取第三本」这种空位最危险：
    # 两本书的项目里没有第三本，模型只会自己编一本出来，还编得看不出来。
    letters_of: Dict[str, List[str]] = {ROLE_GOLD: [], ROLE_PERSONA: [], ROLE_HOOK: []}
    for i, book in enumerate(picked):
        for item in book.get("materials") or []:
            if item.get("role") in letters_of:
                letters_of[item["role"]].append(letters[i])
    intel_letters = [letters[i] for i, b in enumerate(picked) if b.get("materials")]
    thin_books = [f"{letters[i]}《{b['title']}》" for i, b in enumerate(picked) if not b.get("materials")]

    # 只有一本有拆书结论时，把话说在前面：这不是三味料全熔，别让它披着熔炉的皮做单本借鉴
    one_intel = len(intel_letters) <= 1
    if one_intel:
        lines.append(
            f"熔料说明：只有 {len(intel_letters)} 本（{('、'.join(intel_letters) or '零')}）有拆书结论，"
            f"{('、'.join(thin_books) or '其它书')} 只带书名与简介。"
            "所以机制只能取有拆书结论的那本，反差与开场从另一本的选题处境来——"
            "fusion 字段要如实写（例：「A 的机制 + B 的选题」），**不许写成三味料全熔**。"
        )

    def _step(no: int, role: str, ask: str, fallback: str) -> str:
        who = letters_of.get(role) or []
        if who:
            return f"{no}. {ask}取 {'、'.join(who)} 的{role}；"
        return f"{no}. 没有拆到{role}：{fallback}；"

    # 反差/开场若自己这味没料，优先借另一本的选题处境（真实存在的信息），而不是编
    persona_fallback = (
        f"反差从 {thin_books[0]} 的选题与处境推，它没有拆书结论，不许替它编角色设定、爽点或机制"
        if thin_books else "反差从书名与简介给的处境里推，不许伪造角色设定"
    )
    hook_fallback = (
        f"开场火力借 {thin_books[-1]} 的选题危机来点火，不许编造它的第一章情节"
        if thin_books else "用你手上已有的冲突点开场，不许编造某一本的第一章"
    )
    # 只有一本拆过书时，反差/开场**强制换到另一本**的选题处境上：
    # 三味料全从同一本取，熔出来的还是那本书，只是换了个书名（那正是用户不要的）。
    if one_intel and thin_books:
        step2 = (
            f"2. 主角的反差从 {thin_books[0]} 的选题处境借：它凭什么吸引人看下去，"
            "换成一本新书该由什么样的人来承担（它没有拆书结论，不许照抄角色设定）；"
        )
        step3 = (
            f"3. 开场火力借 {thin_books[-1]} 的选题危机点火；不许编造它的第一章情节，"
            "只借它「一上来就把什么点着」这件事；"
        )
    else:
        step2 = _step(2, ROLE_PERSONA, "主角的反差", persona_fallback)
        step3 = _step(3, ROLE_HOOK, "开场火力", hook_fallback)

    lines.extend(
        [
            "熔法（照这个顺序想，不要跳步）：",
            _step(1, ROLE_GOLD, "骨架", "把「当前作品上下文」里已定的机制或卖点当骨架，不许替任何一本编一个金手指"),
            step2,
            step3,
            "4. 三味料必须咬合成一条新因果；任何一味缺料就换料，不许硬拼。",
            "书名规则：",
            "- 书名只写熔合后的新卖点；**禁止把上面几本的书名各取一半拼起来或换字**"
            "（「开局X」+「恋综Y」→「开局恋综」这种在字面上永远通顺，但那是换皮不是熔炉）；",
            "- 每条候选在 fusion 字段写清这条熔的是哪几味料（例：「A 的机制 + B 的反差」）；",
            "- 只有书名与简介的书，不许替它编造机制、爽点或人设结论；",
            "- 熔完仍要满足上面的八股配额、字数上限与禁 IT 词要求，熔炉不放宽任何一条。",
        ]
    )
    return "\n".join(lines)


def normalize_title_count(raw: Any) -> int:
    """条数宽容解析：未传/0/空 一律当「没指定」（0 = 沿用提示词默认 12 条）。

    只认 3 / 6 / 12 三档：传了别的数（比如 5）收敛到最近的档位，
    而不是当成 12——用户填 5 却拿回 12 条，界面上的「5 条」就是假的。
    """
    try:
        value = int(str(raw).strip() or 0)
    except (TypeError, ValueError):
        return 0
    if value <= 0:
        return 0
    return min(TITLE_COUNT_ALLOWED, key=lambda n: (abs(n - value), n))


def count_block(count: int) -> str:
    """本轮条数块：必须显式覆盖提示词里写死的「12 个」，否则模型按 12 条交卷。"""
    if count <= 0:
        return ""
    formulas = max(1, math.ceil(count / 2))
    emotion = max(1, math.ceil(count / 4))
    rows = [
        f"【本轮条数：{count} 条】只输出 {count} 条候选，**覆盖上文写死的「12 个」口径**。配额按比例缩放：",
        f"- 命中五大公式 ≥{formulas} 条；含情绪暴力词 ≥{emotion} 条；",
    ]
    if count < 8:
        rows.append("- A/B/C/D 四种手法尽量都出现；条数不足 8 时不强制「每种至少 2 条」。")
    else:
        rows.append("- A/B/C/D 四种手法都要覆盖，照样别用同一个句式。")
    rows.append("- 字数上限、具体名词、禁 IT 词、先杀第一个想法这些要求一条都不放宽。")
    return "\n".join(rows)


def fusion_meta(books: Sequence[Dict[str, Any]], requested: bool) -> Dict[str, Any]:
    """回给前端的实况：勾了没勾、熔了哪几本、每本带了什么料。没勾时也回，界面不用猜。"""
    picked = [
        {
            "title": str(b.get("title") or ""),
            "has_intel": bool(b.get("has_intel")),
            "materials": [m["role"] for m in (b.get("materials") or [])],
        }
        for b in books
        if str(b.get("title") or "").strip()
    ]
    meta: Dict[str, Any] = {"enabled": bool(requested) and len(picked) >= FUSION_MIN_BOOKS, "books": picked}
    if requested and not meta["enabled"]:
        meta["reason"] = (
            f"素材库里只有 {len(picked)} 本可熔的对标书，熔炉至少要 {FUSION_MIN_BOOKS} 本；"
            "这次按单本借鉴生成，没有假装熔过"
        )
    return meta
