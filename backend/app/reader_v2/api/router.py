"""AI-Reader-V2 聚合路由（融合入口）。

按 AGENTS.md 消融规范，AI-Reader 全部能力合流到 `/api/reader` 前缀之下
（REST 路由），WebSocket 保留原路径 `/ws/analysis/{novel_id}` 与
`/ws/chat/{session_id}`（不改前端连接代码）。

挂载方式（见 app/main.py）：
    app.include_router(reader_router, prefix="/api/reader")
    app.include_router(analysis_ws.router)   # /ws/analysis/...
    app.include_router(chat_ws.router)       # /ws/chat/...
"""

from fastapi import APIRouter

from app.reader_v2.api.routes import (
    novels,
    chapters,
    annotations,
    entities,
    entity_overrides,
    graph,
    map,
    timeline,
    factions,
    chat,
    analysis,
    settings,
    encyclopedia,
    export_import,
    world_structure,
    prescan,
    series_bible,
    backup,
    conflicts,
    scenes,
    usage,
    bridge,
    export_records,
)

reader_router = APIRouter(tags=["AI-Reader"])

# REST routes（挂载到 /api/reader 前缀）
reader_router.include_router(novels.router)            # /novels
reader_router.include_router(chapters.router)          # /novels/{novel_id}/chapters...
reader_router.include_router(chapters.bookmark_router)  # /bookmarks
reader_router.include_router(annotations.router)        # /novels/{novel_id}/annotations
reader_router.include_router(annotations.annotation_router)
reader_router.include_router(entities.router)          # /novels/{novel_id}/entities
reader_router.include_router(entity_overrides.router)   # /novels/{novel_id}/entity-overrides
reader_router.include_router(graph.router)             # /novels/{novel_id}/graph
reader_router.include_router(map.router)               # /novels/{novel_id}/map
reader_router.include_router(timeline.router)          # /novels/{novel_id}/timeline
reader_router.include_router(factions.router)          # /novels/{novel_id}/factions
reader_router.include_router(conflicts.router)         # /novels/{novel_id}/conflicts
reader_router.include_router(chat.router)              # /chat
reader_router.include_router(analysis.router)          # /analysis /novels/{novel_id}/analyze
reader_router.include_router(settings.router)          # /settings
reader_router.include_router(encyclopedia.router)      # /novels/{novel_id}/encyclopedia
reader_router.include_router(export_import.router)     # /novels/{novel_id}/export ...
reader_router.include_router(world_structure.router)   # /novels/{novel_id}/world-structure
reader_router.include_router(prescan.router)           # /prescan
reader_router.include_router(series_bible.router)      # /novels/series-bible
reader_router.include_router(backup.router)            # /backup
reader_router.include_router(scenes.router)            # /novels/{novel_id}/scenes
reader_router.include_router(usage.router)             # /usage
reader_router.include_router(bridge.router)            # /import-from-novel /import-status/{id}
reader_router.include_router(export_records.router)    # /settings/export-root /novels/{id}/export/records ...


@reader_router.get("/health")
async def reader_health():
    """AI-Reader 引擎健康检查（/api/reader/health，与主 /api/health 隔离）。"""
    from app.reader_v2.infra.config import LLM_PROVIDER, get_model_name

    return {
        "status": "ok",
        "engine": "ai-reader-v2",
        "llm_provider": LLM_PROVIDER,
        "llm_model": get_model_name(),
    }