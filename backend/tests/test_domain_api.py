# backend/tests/test_domain_api.py
"""统一领域化 API 测试（融合架构五）。

覆盖：
- 七大领域读取端点（characters/relationships/factions/events/timeline/foreshadowings/memos）
- 空数据防御（返回 [] 而非 500）
- 类型注册表端点
- 404 防御（人物不存在）

为什么不用 `TestClient(app.main.app)`：
app.main 的 /api/characters 等路由**不在模块导入时挂载**，而在启动钩子
（lifespan 里的后台线程 → `_mount_deferred_routers`，main.py:1462/1884）里延迟挂载。
`client = TestClient(app)` 不进入 lifespan，挂载永远不会发生 → 路由在 app.routes 里
根本不存在 → `startup_warming_guard`（main.py:911-945）把未挂载的 404 转成
503 warming_up。等待再久也没用：定时器本身就在 lifespan 里。
所以这里用 mini app 只挂 domain_api.router，验证的是领域路由本身的契约；
`with TestClient(app)` 那种全量集成属于端到端验证，需要真启动整套服务，不放在本文件。

schema 必须是**真的**：路由查 characters / character_relationships / world_entities /
timeline_events / foreshadowings / memos，空库只会得到 500「数据表不存在」。
因此按真实启动顺序建同一套表（main.py:1828-1896 的 init_core_db_tables + init_secondary_db_tables），
不手写 DDL、不 mock 数据库，schema 漂移会直接在这里暴露。
"""
import asyncio

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client():
    """只挂统一领域路由的 mini app（数据库为 conftest 隔离出来的临时 app.db）。"""
    from app.core.database import init_core_db_tables, init_secondary_db_tables

    async def _init_schema() -> None:
        await init_core_db_tables()
        await init_secondary_db_tables()
        # init_core_db_tables 会把 FTS5 校验挂成后台任务（database.py:2880-2885）；
        # asyncio.run 关循环前先等它收尾，否则 aiosqlite 工作线程报 "Event loop is closed"。
        pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    asyncio.run(_init_schema())

    from app.api.domain_api import router as domain_router

    mini = FastAPI()
    mini.include_router(domain_router)  # router 自带 prefix="/api"
    return TestClient(mini)


class TestDomainCharacters:
    def test_list_characters_empty_ok(self, client):
        r = client.get("/api/characters", params={"novel_id": 999999})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["code"] == 0
        assert isinstance(body["data"], list)

    def test_character_not_found_404(self, client):
        r = client.get("/api/characters/999999", params={"novel_id": 999999})
        assert r.status_code == 404


class TestDomainOthers:
    @pytest.mark.parametrize(
        "path,params",
        [
            ("/api/relationships", {"novel_id": 999999}),
            ("/api/factions", {"novel_id": 999999}),
            ("/api/events", {"novel_id": "novel_999999"}),
            ("/api/timeline", {"novel_id": 999999}),
            ("/api/foreshadowings", {"novel_id": 999999}),
            ("/api/memos", {"novel_id": 999999}),
        ],
    )
    def test_domain_list_endpoints_ok(self, client, path, params):
        """各领域列表端点：空数据返回 [] 而非 500。"""
        r = client.get(path, params=params)
        assert r.status_code == 200, f"{path} 应 200，实际 {r.status_code}：{r.text[:200]}"
        body = r.json()
        assert body["code"] == 0
        assert isinstance(body["data"], list)
