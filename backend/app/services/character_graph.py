"""人物图谱真源与改错（批4：图谱做实）。

人物真源 = app.db ``characters`` + ``character_relationships``（孵化落地、
导入分析回写、抽取设定确认、手动录入本来就写这里）。
reader.db 推演识别出的人物/关系只是只读补充层：图谱里标 ``source=reader``，
作者点「入库」才转进真源，点「从图谱移除」记进 ``character_graph_hidden``
抑制表，下次打开不会复活。删人物只删人物库条目与它的关系，绝不碰正文。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# 关系分类（key 与前端图例/上色一一对应；旧 key intimate/social/hierarchical 保留兼容）
RELATION_CATEGORIES: List[Dict[str, str]] = [
    {"key": "family", "label": "亲情"},
    {"key": "intimate", "label": "爱情"},
    {"key": "mentor", "label": "师徒"},
    {"key": "hostile", "label": "敌对"},
    {"key": "ally", "label": "同盟"},
    {"key": "hierarchical", "label": "上下级"},
    {"key": "social", "label": "友情"},
    {"key": "other", "label": "其他"},
]
CATEGORY_KEYS = {c["key"] for c in RELATION_CATEGORIES}

# 判定顺序即优先级：师徒先于上下级（师父不是上司），同盟先于友情，
# 爱情先于亲情（妻子/丈夫归爱情，不被亲情词抢走）。
_CATEGORY_RULES: List[Tuple[str, Tuple[str, ...]]] = [
    ("mentor", ("师徒", "师父", "师傅", "徒弟", "弟子", "师门", "授业", "恩师", "师承")),
    ("intimate", ("恋人", "道侣", "夫妻", "妻子", "丈夫", "爱人", "情侣", "未婚妻", "未婚夫",
                  "相爱", "暗恋", "恋", "妻", "夫", "情人", "红颜", "伴侣")),
    ("family", ("父亲", "母亲", "父子", "母子", "父女", "母女", "兄妹", "兄弟", "姐妹",
                "兄长", "弟弟", "姐姐", "妹妹", "哥哥", "儿子", "女儿", "亲生", "血亲",
                "亲属", "家族", "族人", "爷爷", "奶奶", "外公", "外婆", "叔", "伯", "姑", "舅", "姨")),
    ("hostile", ("宿敌", "仇敌", "敌对", "仇人", "仇怨", "死敌", "对立", "背叛", "追杀",
                 "敌", "仇", "怨", "杀父", "灭门")),
    ("ally", ("同盟", "盟友", "结盟", "联盟", "盟约", "联手", "合作伙伴")),
    ("hierarchical", ("上下级", "上司", "下属", "主仆", "君臣", "臣子", "部下", "手下",
                      "掌门", "门主", "堂主", "长老", "宗主", "家主", "族长", "老板", "员工",
                      "侍卫", "随从", "仆人", "主人", "领导", "直属")),
    ("social", ("朋友", "知己", "好友", "同门", "师兄", "师弟", "师姐", "师妹", "结拜",
                "道友", "同窗", "同学", "伙伴", "友")),
]


def infer_category(relation_type: str, explicit: str = "") -> str:
    """关系文本 -> 分类 key。explicit 是已存的合法分类时优先。"""
    rel = str(relation_type or "").strip()
    for key, words in _CATEGORY_RULES:
        if rel and any(w in rel for w in words):
            return key
    exp = str(explicit or "").strip().lower()
    if exp in CATEGORY_KEYS:
        return exp
    return "other"


class GraphError(ValueError):
    """给人看的图谱操作错误（端点转 400/404）。"""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _norm(name: Any) -> str:
    return re.sub(r"\s+", "", str(name or "")).strip().lower()


async def _rows(db, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
    async with db.execute(sql, params) as cur:
        cols = [c[0] for c in cur.description] if cur.description else []
        return [dict(zip(cols, row)) for row in await cur.fetchall()]


async def _table_columns(db, table: str) -> List[str]:
    async with db.execute(f"PRAGMA table_info({table})") as cur:
        return [row[1] for row in await cur.fetchall()]


async def ensure_graph_tables(db) -> None:
    """抑制表 + characters 扩展列（幂等懒建，旧库打开图谱即补）。"""
    await db.execute(
        "CREATE TABLE IF NOT EXISTS character_graph_hidden ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT NOT NULL, "
        "kind TEXT NOT NULL, key TEXT NOT NULL, "
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
        "UNIQUE(novel_id, kind, key))"
    )
    cols = await _table_columns(db, "characters")
    for col, defn in [("faction", "TEXT DEFAULT ''"), ("identity", "TEXT DEFAULT ''"),
                      ("importance", "TEXT DEFAULT 'supporting'"),
                      ("status", "TEXT DEFAULT 'active'")]:
        if cols and col not in cols:
            await db.execute(f"ALTER TABLE characters ADD COLUMN {col} {defn}")


def person_key(name: str) -> str:
    return _norm(name)


def relation_key(source: str, target: str, relation_type: str = "") -> str:
    a, b = sorted([_norm(source), _norm(target)])
    return f"{a}|{b}|{_norm(relation_type)}"


async def hidden_keys(db, novel_id: str) -> Dict[str, set]:
    await ensure_graph_tables(db)
    rows = await _rows(
        db,
        "SELECT kind, key FROM character_graph_hidden WHERE CAST(novel_id AS TEXT) = ?",
        (str(novel_id),),
    )
    out: Dict[str, set] = {"person": set(), "relation": set()}
    for r in rows:
        if r["kind"] in out:
            out[r["kind"]].add(r["key"])
    return out


async def hide(db, novel_id: str, kind: str, key: str) -> None:
    await ensure_graph_tables(db)
    await db.execute(
        "INSERT OR IGNORE INTO character_graph_hidden (novel_id, kind, key) VALUES (?, ?, ?)",
        (str(novel_id), kind, key),
    )


async def unhide(db, novel_id: str, kind: str, key: str) -> None:
    await ensure_graph_tables(db)
    await db.execute(
        "DELETE FROM character_graph_hidden WHERE CAST(novel_id AS TEXT) = ? AND kind = ? AND key = ?",
        (str(novel_id), kind, key),
    )


async def _character_by_name(db, novel_id: str, name: str) -> Optional[Dict[str, Any]]:
    rows = await _rows(db, "SELECT * FROM characters WHERE CAST(novel_id AS TEXT) = ?",
                       (str(novel_id),))
    target = _norm(name)
    for r in rows:
        if _norm(r.get("name")) == target or _norm(r.get("alias")) == target:
            if str(r.get("status") or "active") != "deleted":
                return r
    return None


async def _character_by_id(db, novel_id: str, character_id: int) -> Optional[Dict[str, Any]]:
    rows = await _rows(
        db,
        "SELECT * FROM characters WHERE id = ? AND CAST(novel_id AS TEXT) = ?",
        (int(character_id), str(novel_id)),
    )
    return rows[0] if rows else None


_ROLE_IMPORTANCE = {"主角": "main", "反派": "rival", "核心配角": "supporting", "配角": "supporting"}


async def create_character(db, novel_id: str, name: str, description: str = "",
                           faction: str = "", role: str = "", *,
                           merge_existing: bool = False) -> Dict[str, Any]:
    """加人。同名已在库：手动加人报错明示；抽取入库 merge_existing 只补空字段不覆盖。"""
    await ensure_graph_tables(db)
    clean = str(name or "").strip()
    if not clean:
        raise GraphError("人物名字不能为空")
    if len(clean) > 24:
        raise GraphError("人物名字太长（24 字以内）")
    existing = await _character_by_name(db, novel_id, clean)
    if existing:
        if not merge_existing:
            raise GraphError(f"「{existing['name']}」已在人物库里，不用重复加")
        updates, values = [], []
        for col, val in [("description", description), ("faction", faction)]:
            if str(val or "").strip() and not str(existing.get(col) or "").strip():
                updates.append(f"{col} = ?")
                values.append(str(val).strip())
        if updates:
            await db.execute(
                f"UPDATE characters SET {', '.join(updates)}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (*values, existing["id"]),
            )
        await unhide(db, novel_id, "person", person_key(clean))
        return {"id": int(existing["id"]), "name": existing["name"], "merged": True}
    importance = _ROLE_IMPORTANCE.get(str(role or "").strip(), "supporting")
    cur = await db.execute(
        "INSERT INTO characters (novel_id, name, alias, description, personality, background, "
        "faction, identity, importance, created_at, updated_at) "
        "VALUES (?, ?, '', ?, '', '', ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
        (str(novel_id), clean, str(description or "").strip(),
         str(faction or "").strip(), str(role or "").strip(), importance),
    )
    await unhide(db, novel_id, "person", person_key(clean))
    return {"id": int(cur.lastrowid), "name": clean, "merged": False}


async def update_character(db, novel_id: str, character_id: int, fields: Dict[str, Any]) -> Dict[str, Any]:
    """改名/改简介/改势力/改定位。改名后旧名记抑制，推演层旧名不会冒出双胞胎。"""
    await ensure_graph_tables(db)
    row = await _character_by_id(db, novel_id, character_id)
    if not row:
        raise GraphError("人物不存在（可能已被删除），刷新图谱再看", 404)
    updates, values = [], []
    old_name = row["name"]
    renamed = False
    if "name" in fields and fields["name"] is not None:
        new_name = str(fields["name"]).strip()
        if not new_name:
            raise GraphError("人物名字不能为空")
        if _norm(new_name) != _norm(old_name):
            clash = await _character_by_name(db, novel_id, new_name)
            if clash and int(clash["id"]) != int(character_id):
                raise GraphError(f"已有人物叫「{clash['name']}」，换个名字或先删掉那个人")
            updates.append("name = ?")
            values.append(new_name)
            renamed = True
    for col in ("description", "faction"):
        if col in fields and fields[col] is not None:
            updates.append(f"{col} = ?")
            values.append(str(fields[col]).strip())
    if "role" in fields and fields["role"] is not None:
        role = str(fields["role"]).strip()
        updates.append("identity = ?")
        values.append(role)
        updates.append("importance = ?")
        values.append(_ROLE_IMPORTANCE.get(role, "supporting"))
    if updates:
        await db.execute(
            f"UPDATE characters SET {', '.join(updates)}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (*values, int(character_id)),
        )
        if renamed:
            await hide(db, novel_id, "person", person_key(old_name))
            await unhide(db, novel_id, "person", person_key(str(fields["name"])))
    fresh = await _character_by_id(db, novel_id, character_id)
    return {"id": int(character_id), "name": fresh["name"] if fresh else old_name}


async def delete_character(db, novel_id: str, character_id: int) -> Dict[str, Any]:
    """删人：删人物库条目 + 它的关系；正文/章节不动。名字记抑制防推演复活。"""
    await ensure_graph_tables(db)
    row = await _character_by_id(db, novel_id, character_id)
    if not row:
        raise GraphError("人物不存在（可能已被删除），刷新图谱再看", 404)
    cur = await db.execute(
        "DELETE FROM character_relationships WHERE CAST(novel_id AS TEXT) = ? "
        "AND (source_character_id = ? OR target_character_id = ?)",
        (str(novel_id), int(character_id), int(character_id)),
    )
    rel_deleted = cur.rowcount or 0
    await db.execute("DELETE FROM characters WHERE id = ?", (int(character_id),))
    await hide(db, novel_id, "person", person_key(row["name"]))
    try:
        await db.execute(
            "UPDATE entity_dictionary SET status = 'deleted', updated_at = datetime('now') "
            "WHERE CAST(novel_id AS TEXT) = ? AND (canonical_name = ? OR name = ?)",
            (str(novel_id), row["name"], row["name"]),
        )
    except Exception as exc:  # 字典是旁路索引
        logger.warning("entity_dictionary 同步删除失败（非致命）: %s", exc)
    return {"id": int(character_id), "name": row["name"], "relations_deleted": rel_deleted}


async def create_relation(db, novel_id: str, source: str, target: str,
                          relation_type: str, description: str = "", *,
                          merge_existing: bool = False) -> Dict[str, Any]:
    """加关系。两端人物不在库时自动建（返回 created_persons 明示），同对同类型去重。"""
    await ensure_graph_tables(db)
    src_name, tgt_name = str(source or "").strip(), str(target or "").strip()
    rel = str(relation_type or "").strip() or "关联"
    if not src_name or not tgt_name:
        raise GraphError("关系两端的人物都要选")
    if _norm(src_name) == _norm(tgt_name):
        raise GraphError("不能给同一个人加自己和自己的关系")
    created_persons: List[str] = []
    ids: Dict[str, int] = {}
    for nm in (src_name, tgt_name):
        row = await _character_by_name(db, novel_id, nm)
        if row:
            ids[nm] = int(row["id"])
        else:
            made = await create_character(db, novel_id, nm, merge_existing=True)
            ids[nm] = made["id"]
            created_persons.append(nm)
    dup = await _rows(
        db,
        "SELECT id FROM character_relationships WHERE CAST(novel_id AS TEXT) = ? AND ("
        "(source_character_id = ? AND target_character_id = ?) OR "
        "(source_character_id = ? AND target_character_id = ?)) AND relation_type = ?",
        (str(novel_id), ids[src_name], ids[tgt_name], ids[tgt_name], ids[src_name], rel),
    )
    if dup:
        if not merge_existing:
            raise GraphError(f"「{src_name} —{rel}→ {tgt_name}」这条关系已存在")
        return {"id": int(dup[0]["id"]), "merged": True, "created_persons": created_persons}
    cur = await db.execute(
        "INSERT INTO character_relationships (novel_id, source_character_id, target_character_id, "
        "relation_type, affinity_score, description, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, 0, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
        (str(novel_id), ids[src_name], ids[tgt_name], rel, str(description or "").strip()),
    )
    await unhide(db, novel_id, "relation", relation_key(src_name, tgt_name, rel))
    return {"id": int(cur.lastrowid), "merged": False, "created_persons": created_persons}


async def update_relation(db, novel_id: str, relation_id: int, fields: Dict[str, Any]) -> Dict[str, Any]:
    await ensure_graph_tables(db)
    rows = await _rows(
        db,
        "SELECT * FROM character_relationships WHERE id = ? AND CAST(novel_id AS TEXT) = ?",
        (int(relation_id), str(novel_id)),
    )
    if not rows:
        raise GraphError("这条关系不存在（可能已被删除），刷新图谱再看", 404)
    updates, values = [], []
    if "relation_type" in fields and fields["relation_type"] is not None:
        rel = str(fields["relation_type"]).strip()
        if not rel:
            raise GraphError("关系类型不能为空")
        updates.append("relation_type = ?")
        values.append(rel)
    if "description" in fields and fields["description"] is not None:
        updates.append("description = ?")
        values.append(str(fields["description"]).strip())
    if updates:
        await db.execute(
            f"UPDATE character_relationships SET {', '.join(updates)}, "
            "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (*values, int(relation_id)),
        )
    return {"id": int(relation_id)}


async def delete_relation(db, novel_id: str, relation_id: int) -> Dict[str, Any]:
    await ensure_graph_tables(db)
    rows = await _rows(
        db,
        "SELECT cr.*, cs.name AS source_name, ct.name AS target_name "
        "FROM character_relationships cr "
        "LEFT JOIN characters cs ON cs.id = cr.source_character_id "
        "LEFT JOIN characters ct ON ct.id = cr.target_character_id "
        "WHERE cr.id = ? AND CAST(cr.novel_id AS TEXT) = ?",
        (int(relation_id), str(novel_id)),
    )
    if not rows:
        raise GraphError("这条关系不存在（可能已被删除），刷新图谱再看", 404)
    await db.execute("DELETE FROM character_relationships WHERE id = ?", (int(relation_id),))
    r = rows[0]
    if r.get("source_name") and r.get("target_name"):
        await hide(db, novel_id, "relation",
                   relation_key(r["source_name"], r["target_name"], r["relation_type"] or ""))
    return {"id": int(relation_id)}


async def import_extracted(db, novel_id: str, characters: List[Dict[str, Any]],
                           relationships: List[Dict[str, Any]]) -> Dict[str, Any]:
    """抽取预览确认后入库：同名合并（只补空）、同对同类型关系去重。"""
    await ensure_graph_tables(db)
    added = merged = rel_added = rel_merged = 0
    for c in characters or []:
        name = str((c or {}).get("name") or "").strip()
        if not name or len(name) > 24:
            continue
        res = await create_character(
            db, novel_id, name,
            description=str(c.get("description") or ""),
            faction=str(c.get("faction") or ""),
            role=str(c.get("identity") or c.get("role") or ""),
            merge_existing=True,
        )
        if res["merged"]:
            merged += 1
        else:
            added += 1
    for r in relationships or []:
        src = str((r or {}).get("source") or "").strip()
        tgt = str((r or {}).get("target") or "").strip()
        if not src or not tgt or _norm(src) == _norm(tgt):
            continue
        res = await create_relation(
            db, novel_id, src, tgt,
            str(r.get("relation_type") or r.get("relation") or "关联"),
            str(r.get("description") or ""),
            merge_existing=True,
        )
        if res["merged"]:
            rel_merged += 1
        else:
            rel_added += 1
    return {"characters_added": added, "characters_merged": merged,
            "relations_added": rel_added, "relations_merged": rel_merged}


# ---------------------------------------------------------------------------
# AI 抽取（单章一批，前端逐章跑进度/取消；只在作者点抽取时正文才送模型）
# ---------------------------------------------------------------------------

def _parse_json_obj(raw: Any) -> Dict[str, Any]:
    text = re.sub(r"<think>[\s\S]*?</think>", "", str(raw or ""), flags=re.IGNORECASE)
    text = text.replace("```json", "").replace("```", "").strip()
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return {}
    try:
        parsed = json.loads(m.group(0))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def clean_extracted(raw: Dict[str, Any], known_names: List[str]) -> Dict[str, Any]:
    """清洗模型输出：去占位泛称/超长名，同名去重，已知人物标 exists 将合并。"""
    known = {_norm(n): n for n in known_names if str(n).strip()}
    chars: List[Dict[str, Any]] = []
    seen: Dict[str, str] = {}
    generic = re.compile(
        r"^(路人|群众|众人|某人|某某|村民|侍卫|护卫|随从|下属|手下|店员|同学|弟子|学生|客人|士兵|车夫|伙计)"
        r"[甲乙丙丁戊己庚辛0-9A-Za-z]{0,3}$")
    for c in (raw.get("characters") or []):
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()
        if len(name) < 2 or len(name) > 24 or generic.match(name):
            continue
        key = _norm(name)
        if key in seen:
            continue
        seen[key] = known.get(key, name)
        chars.append({
            "name": seen[key],
            "faction": str(c.get("faction") or "").strip(),
            "identity": str(c.get("identity") or "").strip(),
            "description": str(c.get("description") or "").strip()[:200],
            "exists": key in known,
        })
    rels: List[Dict[str, Any]] = []
    seen_rel = set()
    for r in (raw.get("relationships") or []):
        if not isinstance(r, dict):
            continue
        src = str(r.get("source") or "").strip()
        tgt = str(r.get("target") or "").strip()
        rel = str(r.get("relation_type") or r.get("relation") or "").strip() or "关联"
        if not src or not tgt or _norm(src) == _norm(tgt):
            continue
        src = seen.get(_norm(src), known.get(_norm(src), src))
        tgt = seen.get(_norm(tgt), known.get(_norm(tgt), tgt))
        key = relation_key(src, tgt, rel)
        if key in seen_rel:
            continue
        seen_rel.add(key)
        rels.append({
            "source": src, "target": tgt, "relation_type": rel,
            "category": infer_category(rel, str(r.get("category") or "")),
            "description": str(r.get("description") or "").strip()[:200],
        })
    return {"characters": chars, "relationships": rels}


async def extract_from_chapter(content: str, chapter_no: int, chapter_title: str,
                               known_names: List[str]) -> Dict[str, Any]:
    from app.core.llm_helper import call_llm

    known = [n.strip() for n in known_names if n and n.strip()][:60]
    system_prompt = (
        "你是网文人物关系整理编辑。从这一章正文里抽取出现的人物和他们之间明确的关系，"
        "不编造正文没写的关系，不凑数；路人甲/侍卫乙这类占位泛称不要。\n"
        "关系类型用简短中文（如：父亲、夫妻、师父、宿敌、盟友、上司、朋友），"
        "并归入分类 category，只能取：family亲情/intimate爱情/mentor师徒/hostile敌对/"
        "ally同盟/hierarchical上下级/social友情/other其他。\n"
        "本作已有的人物优先用原名，不要给同一个人造新名字。\n"
        "严格返回合法 JSON，不要多余说明：\n"
        '{"characters":[{"name":"名字","faction":"势力或空","identity":"身份或空",'
        '"description":"一句话简介"}],'
        '"relationships":[{"source":"人名","target":"人名","relation_type":"师父",'
        '"category":"mentor","description":"依据一句话"}]}'
    )
    user_prompt = (
        f"第{chapter_no}章 {chapter_title or ''}\n"
        f"本作已有人物：{'、'.join(known) if known else '（暂无）'}\n\n"
        f"【章节正文】\n{content[:5500]}"
    )
    raw = await call_llm(
        messages=[{"role": "system", "content": system_prompt},
                  {"role": "user", "content": user_prompt}],
        temperature=0.2,
        max_tokens=2400,
    )
    return clean_extracted(_parse_json_obj(raw), known)
