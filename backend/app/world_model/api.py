"""世界模型 API：per-novel world_model.db 的查询与重索引端点。

端点：
- GET  /world-model/{novel_id}/entities   实体列表（string id，支持 entity_type 过滤）
- GET  /world-model/{novel_id}/graph       图谱 {nodes, links}（兼容 CharacterGraph3D 消费形状）
- POST /world-model/{novel_id}/reindex     触发 Parser→Indexer→SQLite 重索引

职责边界（SOLID 单一职责）：
- 本模块只做「HTTP 端点 + 响应组装」，不包含业务逻辑
- 查询逻辑直接读 SQLite（只读），索引逻辑委托给 indexer.index_vault
- 不写 Markdown（单向流铁律：SQLite 禁反向覆盖 Markdown）

防御性编程（硬约束 6）：
- 无 world_model.db 时返回空列表/空图谱，不抛异常
- 所有响应提供合理默认值（空数组、空对象）

导入约定（双上下文兼容）：
- 使用相对导入（from . import / from ..core），使模块在以下两种上下文均可工作：
  · 测试：python -m pytest 从项目根运行 → 包名为 backend.app.world_model
  · 运行：uvicorn app.main:app 从 backend/ 启动 → 包名为 app.world_model
- get_vault_dir 绑定到本模块命名空间（测试通过 backend.app.world_model.api.get_vault_dir monkeypatch）
- init_db 通过 from . import 引用（测试通过 backend.app.world_model.init_db.get_world_model_db_path monkeypatch）
"""
import asyncio
import json
import logging
import sqlite3
from typing import Any, Optional

from fastapi import APIRouter, Query

from . import init_db
from .appdb_fallback import fallback_entities, fallback_graph
from .graph_builder import build_graph
from .indexer import index_vault
from ..core.paths import get_vault_dir

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/world-model", tags=["world-model"])


def _get_conn(novel_id: str) -> sqlite3.Connection | None:
    """获取 world_model.db 只读连接。db 不存在返回 None（防御性，硬约束 6）。"""
    db_path = init_db.get_world_model_db_path(novel_id)
    if not db_path.exists():
        return None
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def _parse_json_field(raw: Any, default: Any) -> Any:
    """安全解析 JSON 字段，失败返回默认值（防御性，硬约束 6）。"""
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


@router.get("/{novel_id}/entities")
async def get_entities(
    novel_id: str,
    entity_type: Optional[str] = Query(None, description="按实体类型过滤：character/location/faction/item/event"),
):
    """获取实体列表（string id，nanoid）。

    返回 {code: 0, data: {entities: [...], total: N}}。
    双库回退（阶段 10-2）：vault 无 db 或无实体时回退 app.db（适配形状），
    保证摄取数据（app.db）在 vault 尚未同步时仍可显示。
    """
    conn = _get_conn(novel_id)
    if conn is None:
        entities = await asyncio.to_thread(fallback_entities, novel_id, entity_type)
        return {"code": 0, "data": {"entities": entities, "total": len(entities)}}
    try:
        query = "SELECT * FROM entities_index WHERE branch_id='main'"
        params: list = []
        if entity_type:
            query += " AND entity_type=?"
            params.append(entity_type)
        # SQLite NULL 排序：DESC 时 NULL 自然排末尾
        query += " ORDER BY importance DESC, name ASC"
        rows = conn.execute(query, params).fetchall()
        if not rows:
            entities = await asyncio.to_thread(fallback_entities, novel_id, entity_type)
            return {"code": 0, "data": {"entities": entities, "total": len(entities)}}
        entities: list[dict[str, Any]] = []
        for r in rows:
            entities.append({
                "id": r["id"],
                "entity_type": r["entity_type"],
                "name": r["name"],
                "aliases": _parse_json_field(r["aliases"], []),
                "importance": r["importance"] if r["importance"] is not None else 3,
                "status": r["status"],
                "branch_id": r["branch_id"],
                "approval_status": r["approval_status"],
                "source_chapters": _parse_json_field(r["source_chapters"], []),
                "file_path": r["file_path"],
                "parsed_at": r["parsed_at"],
            })
        return {"code": 0, "data": {"entities": entities, "total": len(entities)}}
    except Exception as e:
        logger.error(f"[world_model] get_entities 失败 {novel_id}: {e}")
        return {"code": -1, "message": str(e), "data": {"entities": [], "total": 0}}
    finally:
        conn.close()


@router.get("/{novel_id}/graph")
async def get_graph(
    novel_id: str,
    branch_id: str = Query("main", description="分支 id（默认 main，世界线分支）"),
    version: Optional[int] = Query(
        None, ge=1, description="实体版本号（精确版本视图，history_precision=mixed）"),
    at_chapter: Optional[int] = Query(
        None, ge=1, description="章节编号（历史章节视图，history_precision=chapter）"),
):
    """获取版本感知图谱 {nodes, links, meta}（M2.4）。

    视图模式（互斥，优先级 version > at_chapter > branch ≠ main > current）：
    - current : branch=main, version=None, at_chapter=None（默认，等价旧行为）
    - chapter : at_chapter=N（关系按 start/end_chapter 过滤）
    - branch  : branch≠main（关系合并 relationship_overrides）
    - version : version=N（实体精确版本，关系用当前 main）

    nodes: [{id, name, entity_type, importance, status, attributes}]
    links: [{source, target, relation_type, strength, start_chapter, end_chapter}]
    meta: {view, branch_id, version, at_chapter, history_precision, relationship_versioning}

    向后兼容：无参数等价旧 /graph（current 视图）；node.type→entity_type（前端 T4 适配）。
    双库回退（阶段 10-2）：vault 无 db 或无实体时回退 app.db（适配形状），
    保证摄取数据（app.db）在 vault 尚未同步时仍可显示。
    """
    try:
        projection = build_graph(
            novel_id=novel_id,
            branch_id=branch_id,
            version=version,
            at_chapter=at_chapter,
        )
        if not projection.nodes and not projection.links:
            fallback = await asyncio.to_thread(
                fallback_graph, novel_id, branch_id, version, at_chapter
            )
            return {"code": 0, "data": fallback}
        return {
            "code": 0,
            "data": {
                "nodes": [n.model_dump() for n in projection.nodes],
                "links": [l.model_dump() for l in projection.links],
                "meta": projection.meta.model_dump(),
            },
        }
    except Exception as e:
        logger.error(f"[world_model] get_graph 失败 {novel_id}: {e}", exc_info=True)
        return {
            "code": -1,
            "message": str(e),
            "data": {"nodes": [], "links": [], "meta": None},
        }


@router.post("/{novel_id}/reindex")
async def reindex(novel_id: str):
    """触发 Parser→Indexer→SQLite 全量/增量重索引。

    返回 {code: 0, data: {entities_indexed, documents_indexed, events_indexed, skipped, errors}}。
    content_hash 去重：未变更文件跳过（增量），二次调用全跳过。

    M2.5-T5：reindex 后失效 ContextHashFreezer 缓存（数据源变更 → Layer 2 必须刷新）。
    保证 CREATIVE 全链路在 reindex 后读到最新世界模型数据。
    """
    try:
        vault_path = get_vault_dir(novel_id)
        result = index_vault(novel_id, vault_path)

        # M2.5-T5：reindex 改变了世界模型数据源 → 失效 Layer 2 缓存
        try:
            from app.core.context_hash_freezer import get_context_hash_freezer
            get_context_hash_freezer().invalidate(novel_id)
        except Exception as cache_err:
            logger.warning(f"[world_model] reindex 缓存失效失败 {novel_id}: {cache_err}")

        return {
            "code": 0,
            "data": {
                "entities_indexed": result.entities_indexed,
                "documents_indexed": result.documents_indexed,
                "events_indexed": result.events_indexed,
                "skipped": result.skipped,
                "errors": result.errors,
            },
        }
    except Exception as e:
        logger.error(f"[world_model] reindex 失败 {novel_id}: {e}")
        return {
            "code": -1,
            "message": str(e),
            "data": {
                "entities_indexed": 0,
                "documents_indexed": 0,
                "events_indexed": 0,
                "skipped": 0,
                "errors": [str(e)],
            },
        }
