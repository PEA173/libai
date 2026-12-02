"""author_rules.py — 作者规则块（P1-7）

把「这本书该怎么写」压成一段能进 system 提示的短文，每轮随 env 交给内核。

为什么需要它：内核原来只知道"我有个工具面"，不知道**这本书**的题材、定位、禁忌句式、
说话语气。于是助手写出来的东西不像这本书，还容易踩既有设定。

数据全部来自既有账本，不新建表：
  ① 作品定位：`novels` 表的 genre / tags / selling_point / target_reader / positioning / description
     （都是作者自己填的写作约束，比任何模型推断都权威）
  ② Voice Pack：`data/proseforge/packs/**/*.yaml`，取语气/句式/词汇里的**禁止项与偏好项**

为什么是短文而不是全量：这段每轮都进 system 提示，长度直接吃上下文；完整内容留给
按需获取（本轮先落 system 这一段）。上限 `MAX_BLOCK_CHARS`。

旁路纪律：本模块任何失败都只返回空串 + 一条 debug 日志，**绝不反噬** spawn 主链路。
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, List

logger = logging.getLogger(__name__)

#: system 增强块的硬上限（字符）。超了按优先级截断，不丢整句。
MAX_BLOCK_CHARS = 1800
#: 单本作品手写专属铁律的上限（字符）
MAX_CUSTOM_RULES_CHARS = 800
#: 单个分项的上限，避免一条超长 selling_point 把别的项挤掉
MAX_ITEM_CHARS = 160

FIELD_LABELS = (
    ("genre", "题材"),
    ("tags", "标签"),
    ("positioning", "定位"),
    ("target_reader", "目标读者"),
    ("selling_point", "卖点"),
)


#: 这些"看起来有值"的占位符按空处理（导入器会写 `[]` / `{}` / `null`，印出来就是噪音）
EMPTY_TOKENS = {"[]", "{}", "null", "none", "-", "无"}


def _field_value(value: Any, limit: int) -> str:
    """取字段值：占位符与纯符号一律当空。"""
    if isinstance(value, (list, tuple)):
        value = ",".join(str(item) for item in value if str(item).strip())
    text = _clean(value, limit)
    if text.strip().lower() in EMPTY_TOKENS:
        return ""
    if not any(ch.isalnum() or "\u4e00" <= ch <= "\u9fff" for ch in text):
        return ""
    return text


def _clean(value: Any, limit: int = MAX_ITEM_CHARS) -> str:
    """压成一行、去掉多余空白；超长按字符截断并加省略号。"""
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def _as_list(value: Any) -> List[str]:
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value or "").strip()
    if not text:
        return []
    return [part.strip() for part in text.replace("，", ",").replace("、", ",").split(",") if part.strip()]


def select_packs(packs: Iterable[Dict[str, Any]], genre: str = "") -> List[Dict[str, Any]]:
    """挑出与作品题材**明确匹配**的 Voice Pack；匹配不上就返回空。

    2026-11-10 修正（用户实测打回）：原来匹配不上会退回 `default_*` 通用模板，
    于是《诡语者联盟》被套上「《少年剑修》克制冷静、禁用热血中二」——**那是别的书的声音**。
    声纹一旦错了，比不注入更坏：模型会照着别人的腔调写这本书。
    现在只有 `applicability.genre` 明确命中才用；宁可不给，也不冒充。
    """
    items = [p for p in packs if isinstance(p, dict)]
    if not items:
        return []
    want = _clean(genre, 60).lower()
    if not want:
        return []
    matched = []
    for pack in items:
        applicability = pack.get("applicability")
        if not isinstance(applicability, dict):
            continue
        genres = " ".join(_as_list(applicability.get("genre"))).lower()
        if want and want in genres:
            matched.append(pack)
    return matched


# ---------------------------------------------------------------- 本作正文统计
SENTENCE_END = "。！？…"
DIALOGUE_MARKS = ("“", "「", "『", '"')

#: 统计口径常量（写死在代码里而不是配置：这些是"同一位作者同一本书"的可比口径）
STATS_SAMPLE_CHARS = 60000
STATS_MIN_CHARS = 800
SHORT_SENTENCE_CHARS = 12


def derive_style(text: str) -> Dict[str, Any]:
    """从**这本书自己的正文**算出声纹指标（纯函数、可复现、不猜）。

    为什么不用模板声纹：模板是"某类题材的想象"，而作者真实句长、对白密度、
    段落习惯只有正文里有。用户实测就是被模板带偏的，这里改成只用统计事实。

    只取**结构性指标**，不做分词/高频词：没有可靠分词就别硬猜"用词偏好"，
    否则输出的每一条都可能是我编的，而它会被当成"既有约定"进 system。
    """
    raw = str(text or "")
    if len(raw) < STATS_MIN_CHARS:
        return {}
    sample = raw[:STATS_SAMPLE_CHARS]

    paragraphs = [p.strip() for p in sample.splitlines() if p.strip()]
    if not paragraphs:
        return {}
    sentence_lens: List[int] = []
    buf = ""
    for ch in sample:
        if ch in "\n\r":
            continue
        buf += ch
        if ch in SENTENCE_END:
            body = "".join(buf.split())
            if body:
                sentence_lens.append(len(body))
            buf = ""
    tail = "".join(buf.split())
    if tail:
        sentence_lens.append(len(tail))
    if not sentence_lens:
        return {}

    total = sum(sentence_lens)
    avg_len = total / len(sentence_lens)
    short_ratio = sum(1 for n in sentence_lens if n <= SHORT_SENTENCE_CHARS) / len(sentence_lens)
    dialogue_paras = sum(1 for p in paragraphs if any(mark in p for mark in DIALOGUE_MARKS))
    paragraph_avg = sum(len(p) for p in paragraphs) / len(paragraphs)
    ellipsis_density = sample.count("…") / max(1, len(sentence_lens))
    exclaim_density = sample.count("！") / max(1, len(sentence_lens))
    return {
        "sample_chars": len(sample),
        "sentences": len(sentence_lens),
        "avg_sentence_chars": round(avg_len, 1),
        "short_sentence_ratio": round(short_ratio, 2),
        "dialogue_paragraph_ratio": round(dialogue_paras / len(paragraphs), 2),
        "avg_paragraph_chars": round(paragraph_avg, 1),
        "ellipsis_per_sentence": round(ellipsis_density, 2),
        "exclaim_per_sentence": round(exclaim_density, 2),
    }


def style_brief(style: Dict[str, Any]) -> str:
    """把正文统计翻成一句可执行的写作约束（不出现小数堆砌）。"""
    if not isinstance(style, dict) or not style:
        return ""
    avg = float(style.get("avg_sentence_chars") or 0)
    if avg <= 0:
        return ""
    bucket = "短句为主" if avg < 14 else ("中长句为主" if avg < 26 else "长句为主")
    parts = [f"句长均值{avg:.0f}字（{bucket}）"]
    short_ratio = float(style.get("short_sentence_ratio") or 0)
    if short_ratio >= 0.35:
        parts.append(f"短句占{short_ratio:.0%}")
    dialogue = float(style.get("dialogue_paragraph_ratio") or 0)
    if dialogue >= 0.25:
        parts.append(f"对白段落占{dialogue:.0%}")
    para = float(style.get("avg_paragraph_chars") or 0)
    if para > 0:
        parts.append(f"段落均值{para:.0f}字")
    ellipsis = float(style.get("ellipsis_per_sentence") or 0)
    if ellipsis >= 0.3:
        parts.append("惯用省略号停顿")
    exclaim = float(style.get("exclaim_per_sentence") or 0)
    if exclaim >= 0.3:
        parts.append("惊叹句密度高")
    return "；".join(parts)


# ---------------------------------------------------------------- 规则块
def pack_brief(pack: Dict[str, Any]) -> str:
    """把一个 Voice Pack 压成一句可放进 system 的要点（只取会约束输出的字段）。"""
    if not isinstance(pack, dict):
        return ""
    parts: List[str] = []
    name = _clean(pack.get("display_name") or pack.get("name") or pack.get("pack_id"), 40)
    tone = pack.get("tone") if isinstance(pack.get("tone"), dict) else {}
    if tone.get("base"):
        parts.append("语气：" + _clean(tone.get("base"), 60))
    forbidden_tones = _as_list(tone.get("forbidden_tones"))
    if forbidden_tones:
        parts.append("禁用语气：" + "、".join(forbidden_tones[:4]))
    style = pack.get("sentence_style") if isinstance(pack.get("sentence_style"), dict) else {}
    if style.get("average_length"):
        parts.append("句长：" + _clean(style.get("average_length"), 10))
    if style.get("rhythm"):
        parts.append("节奏：" + _clean(style.get("rhythm"), 40))
    forbidden_patterns = _as_list(style.get("forbidden_patterns"))
    if forbidden_patterns:
        parts.append("禁用句式：" + "、".join(forbidden_patterns[:5]))
    vocab = pack.get("vocabulary") if isinstance(pack.get("vocabulary"), dict) else {}
    preferred_words = _as_list(vocab.get("preferred") or vocab.get("preferred_words"))
    if preferred_words:
        parts.append("偏好用词：" + "、".join(preferred_words[:6]))
    banned_words = _as_list(vocab.get("banned") or vocab.get("forbidden") or vocab.get("banned_words"))
    if banned_words:
        parts.append("禁用词：" + "、".join(banned_words[:6]))
    # usage_policy 才是「能不能被谁用」的开关，缺了就当可用（模板默认）
    if not parts:
        return ""
    head = f"《{name}》" if name else "声纹"
    return head + "｜" + "；".join(parts)


def build_block(novel: Dict[str, Any], packs: Iterable[Dict[str, Any]] = (),
                style: Dict[str, Any] | None = None,
                custom_rules: str = "") -> str:
    """拼出 system 增强块（纯函数：不读库、不读盘，便于单测）。

    三条硬规矩（2026-11-10 用户实测打回后重写）：
      ① **空字段不写**：库里没填题材/定位就别印「题材=」这种空标签 —— 那会让模型
         以为"这本书定位为空"，比不写更糟；
      ② **声纹优先用本作正文统计**，模板声纹只在题材明确命中时附上，且标出来源；
      ③ 一个可用事实都没有 ⇒ 返回空串（宁可不注入，也不注入假约定）。
    """
    novel = novel or {}
    style = style or {}
    lines: List[str] = []
    head_bits = [_clean(novel.get("title"), 40)]
    head = "·".join([bit for bit in head_bits if bit])

    facts = []
    for key, label in FIELD_LABELS:
        value = _field_value(novel.get(key), MAX_ITEM_CHARS)
        if value:
            facts.append(f"{label}={value}")
    description = _field_value(novel.get("description"), 200)
    # 简介只有像"简介"时才带：导入的书这一栏常是来源网址，那是噪音
    if description and not description.startswith("《"):
        facts.append("简介=" + description)

    style_line = style_brief(style)
    briefs = [b for b in (pack_brief(p) for p in packs) if b]
    custom_clean = str(custom_rules or "").strip()[:MAX_CUSTOM_RULES_CHARS]

    if not (custom_clean or facts or style_line or briefs):
        return ""

    if head:
        lines.append("【本书】" + head)
    if custom_clean:
        lines.append("【本书专属铁律（作者手写，最高优先级，必须严格遵守）】\n" + custom_clean)
    if facts:
        lines.append("【作品定位】" + "；".join(facts))
    if style_line:
        lines.append("【本作正文统计】" + style_line + "（由已入库正文测算，写作时贴合这个节奏）")
    if briefs:
        lines.append("【声纹包】" + " ／ ".join(briefs[:2]))
    lines.append("以上是这本书的既有写法与铁律：写正文、大纲与对白时严格遵守，不要另起一种腔调。")
    block = "\n".join(lines)
    if len(block) > MAX_BLOCK_CHARS:
        block = block[: MAX_BLOCK_CHARS - 1] + "…"
    return block


def load_novel_text(novel_id: int | str, db_path: Path | None = None,
                    chapters: int = 6) -> str:
    """取本书前若干章正文用于统计（只读；取不到返回空串）。

    只取前几章而不是全书：句长/对白密度是**稳定**的作者属性，前 6 章（约 1.5 万字）
    足够代表；全量扫描只会让 spawn 前的准备时间变长。
    """
    try:
        nid = int(novel_id)
    except (TypeError, ValueError):
        return ""
    path = db_path or _db_path()
    if not Path(path).is_file():
        return ""
    conn = None
    try:
        conn = sqlite3.connect(str(path), timeout=5)
        rows = conn.execute(
            "SELECT content FROM chapters WHERE novel_id = ? ORDER BY chapter_number LIMIT ?",
            (nid, int(chapters)),
        ).fetchall()
        return "\n".join(str(r[0] or "") for r in rows)
    except sqlite3.Error as exc:
        logger.debug("[AuthorRules] 读正文失败（%s）：%s", type(exc).__name__, exc)
        return ""
    finally:
        if conn is not None:
            conn.close()


def _db_path() -> Path:
    from app.core.paths import DATA_DIR

    return Path(DATA_DIR) / "app.db"


def load_novel(novel_id: int | str, db_path: Path | None = None) -> Dict[str, Any]:
    """读一行作品（只读，字段缺失按空处理）。失败返回空 dict。"""
    try:
        nid = int(novel_id)
    except (TypeError, ValueError):
        return {}
    path = db_path or _db_path()
    if not Path(path).is_file():
        return {}
    conn = None
    try:
        conn = sqlite3.connect(str(path), timeout=5)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT title, author, genre, tags, positioning, target_reader,"
            " selling_point, description FROM novels WHERE id = ?",
            (nid,),
        ).fetchone()
        return dict(row) if row else {}
    except sqlite3.Error as exc:
        logger.debug("[AuthorRules] 读作品失败（%s）：%s", type(exc).__name__, exc)
        return {}
    finally:
        if conn is not None:
            conn.close()


def load_packs() -> List[Dict[str, Any]]:
    """加载磁盘上的 Voice Pack（失败返回空列表，不影响主链路）。"""
    try:
        from app.services.proseforge.voice.voice_pack_loader import load_voice_packs

        return load_voice_packs()
    except Exception as exc:  # noqa: BLE001 - 声纹是增强项，拿不到就当没有
        logger.debug("[AuthorRules] 加载声纹失败（%s）：%s", type(exc).__name__, exc)
        return []


def _ensure_custom_rules_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS novel_custom_rules (
            novel_id INTEGER PRIMARY KEY,
            rules_text TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )


def load_custom_rules(novel_id: int | str, db_path: Path | None = None) -> str:
    """读取单本作品的作者手写专属铁律（按 novel_id 严格隔离；失败返回空串）。"""
    try:
        nid = int(novel_id)
    except (TypeError, ValueError):
        return ""
    path = db_path or _db_path()
    if not Path(path).is_file():
        return ""
    conn = None
    try:
        conn = sqlite3.connect(str(path), timeout=5)
        row = conn.execute(
            "SELECT rules_text FROM novel_custom_rules WHERE novel_id = ?",
            (nid,),
        ).fetchone()
        return str(row[0] or "").strip() if row else ""
    except sqlite3.Error as exc:
        logger.debug("[AuthorRules] 读自定义规则失败（%s）：%s", type(exc).__name__, exc)
        return ""
    finally:
        if conn is not None:
            conn.close()


def save_custom_rules(novel_id: int | str, rules_text: str, db_path: Path | None = None) -> str:
    """保存单本作品的作者手写专属铁律（按 novel_id 独立存储）。"""
    nid = int(novel_id)
    cleaned = str(rules_text or "").replace("\r\n", "\n").strip()[:MAX_CUSTOM_RULES_CHARS]
    path = db_path or _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = None
    try:
        conn = sqlite3.connect(str(path), timeout=5)
        _ensure_custom_rules_table(conn)
        conn.execute(
            """
            INSERT INTO novel_custom_rules (novel_id, rules_text, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(novel_id) DO UPDATE SET
                rules_text = excluded.rules_text,
                updated_at = CURRENT_TIMESTAMP
            """,
            (nid, cleaned),
        )
        conn.commit()
        return cleaned
    finally:
        if conn is not None:
            conn.close()


def _gather(novel_id: int | str, *, db_path: Path | None = None,
            packs: List[Dict[str, Any]] | None = None,
            text: str | None = None) -> Dict[str, Any]:
    """一次取齐所有原料（供 `for_novel` 与 `build_detail` 共用，避免两套口径）。"""
    novel = load_novel(novel_id, db_path=db_path)
    if not novel:
        return {}
    body = text if text is not None else load_novel_text(novel_id, db_path=db_path)
    style = derive_style(body)
    all_packs = packs if packs is not None else load_packs()
    chosen = select_packs(all_packs, genre=str(novel.get("genre") or ""))
    custom_rules = load_custom_rules(novel_id, db_path=db_path)
    return {
        "novel": novel,
        "style": style,
        "packs": chosen,
        "custom_rules": custom_rules,
        "block": build_block(novel, chosen, style=style, custom_rules=custom_rules),
        "text_chars": len(body),
    }


def for_novel(novel_id: int | str, *, db_path: Path | None = None,
              packs: List[Dict[str, Any]] | None = None,
              text: str | None = None) -> str:
    """给某个作品生成规则块（进 system 的短文）；任何异常都返回空串（spawn 不能因此失败）。"""
    if not str(novel_id or "").strip():
        return ""
    try:
        return str(_gather(novel_id, db_path=db_path, packs=packs, text=text).get("block") or "")
    except Exception as exc:  # noqa: BLE001 - 增强项不许反噬主链路
        logger.debug("[AuthorRules] 生成规则块失败（%s）：%s", type(exc).__name__, exc)
        return ""


def build_detail(novel_id: int | str, *, db_path: Path | None = None,
                 packs: List[Dict[str, Any]] | None = None,
                 text: str | None = None) -> Dict[str, Any]:
    """`lzh_rules` 工具的全量返回：system 摘要 + 正文统计 + 命中的声纹包明细。

    为什么 system 段之外还要这个工具：system 段只有 1200 字上限，写正文时模型常需要
    **完整**的禁用句式和禁用词；这里把明细摊开，让模型按需取，而不是把 system 灌满。
    """
    detail = _gather(novel_id, db_path=db_path, packs=packs, text=text)
    if not detail:
        return {"found": False, "novel_id": str(novel_id), "block": "", "style": {},
                "packs": [], "message": "没有这个作品（或作品已被删除），未生成任何规则"}
    pack_rows = []
    for pack in detail.get("packs") or []:
        pack_rows.append({
            "pack_id": str(pack.get("pack_id") or ""),
            "name": str(pack.get("display_name") or pack.get("name") or ""),
            "brief": pack_brief(pack),
            "tone": (pack.get("tone") or {}).get("base") if isinstance(pack.get("tone"), dict) else "",
            "forbidden_tones": _as_list((pack.get("tone") or {}).get("forbidden_tones"))
            if isinstance(pack.get("tone"), dict) else [],
            "forbidden_patterns": _as_list((pack.get("sentence_style") or {}).get("forbidden_patterns"))
            if isinstance(pack.get("sentence_style"), dict) else [],
            "banned_words": _as_list(
                (pack.get("vocabulary") or {}).get("banned") or (pack.get("vocabulary") or {}).get("forbidden")
            ) if isinstance(pack.get("vocabulary"), dict) else [],
        })
    novel = detail.get("novel") or {}
    return {
        "found": True,
        "novel_id": str(novel_id),
        "title": str(novel.get("title") or ""),
        "custom_rules": detail.get("custom_rules") or "",
        "block": detail.get("block") or "",
        "style": detail.get("style") or {},
        "style_brief": style_brief(detail.get("style") or {}),
        "packs": pack_rows,
        "positioning": {key: _field_value(novel.get(key), MAX_ITEM_CHARS) for key, _ in FIELD_LABELS},
        "text_chars": detail.get("text_chars", 0),
        "sources": (["作者专属铁律"] if detail.get("custom_rules") else [])
        + (["novels 表（作者填写）"] if any(
            _field_value(novel.get(k), MAX_ITEM_CHARS) for k, _ in FIELD_LABELS) else [])
        + (["本作正文统计"] if detail.get("style") else [])
        + (["声纹包" + "、".join(p["name"] for p in pack_rows)] if pack_rows else []),
    }
