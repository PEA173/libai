"""Person relationship graph data endpoint."""

from fastapi import APIRouter, HTTPException, Query

from app.reader_v2.db import novel_store
from app.reader_v2.services.visualization_service import get_graph_data, get_analyzed_range

router = APIRouter(prefix="/novels/{novel_id}/graph", tags=["graph"])


@router.get("")
async def get_graph(
    novel_id: str,
    chapter_start: int | None = Query(None),
    chapter_end: int | None = Query(None),
):
    novel = await novel_store.get_novel(novel_id)
    if not novel:
        raise HTTPException(status_code=404, detail="小说不存在")

    first, last = await get_analyzed_range(novel_id)
    start = chapter_start if chapter_start is not None else first
    end = chapter_end if chapter_end is not None else last

    if start > end:
        start, end = end, start

    if first == 0:
        # 深度消融回退：若 reader.db 尚未做章节跑批，读取 app.db 中创作者设定的真实人物与关系
        from app.core.database import get_standalone_db
        try:
            app_db = await get_standalone_db("app")
            async with app_db.execute(
                "SELECT id, name, alias, description, personality FROM characters WHERE CAST(novel_id AS TEXT) = ?",
                (str(novel_id),),
            ) as cur:
                chars = await cur.fetchall()

            if chars:
                nodes = []
                for c in chars:
                    cid_str = str(c["id"])
                    name = c["name"] or f"角色{c['id']}"
                    aliases = [c["alias"]] if c["alias"] else []
                    nodes.append({
                        "id": cid_str,
                        "name": name,
                        "type": "person",
                        "chapter_count": 1,
                        "org": "创作设定",
                        "aliases": aliases,
                        "edit_status": "synced",
                    })

                edges = []
                async with app_db.execute(
                    "SELECT source_character_id, target_character_id, relation_type, description FROM character_relationships WHERE CAST(novel_id AS TEXT) = ?",
                    (str(novel_id),),
                ) as cur:
                    rels = await cur.fetchall()

                for r in rels:
                    s_id = str(r["source_character_id"])
                    t_id = str(r["target_character_id"])
                    edges.append({
                        "source": s_id,
                        "target": t_id,
                        "relation_type": r["relation_type"] or "关联",
                        "weight": 1,
                        "chapters": [1],
                        "category": "social",
                    })

                return {
                    "nodes": nodes,
                    "edges": edges,
                    "analyzed_range": [0, 0],
                    "max_edge_weight": 1,
                    "suggested_min_edge_weight": 1,
                    "category_counts": {"social": len(edges)},
                    "type_counts": {"person": len(nodes)},
                }
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(f"[reader_v2/graph] app.db 人物图谱回退失败: {e}")

        return {
            "nodes": [], "edges": [], "analyzed_range": [0, 0],
            "max_edge_weight": 1, "suggested_min_edge_weight": 1,
            "category_counts": {}, "type_counts": {},
        }

    data = await get_graph_data(novel_id, start, end)
    data["analyzed_range"] = [first, last]
    return data
