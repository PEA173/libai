"""
真实创作者端到端核心业务链路实跑验收 (Task 15.3)
=====================================================
全流程串联创作者核心业务链路：
1. 作品建档：POST /api/novel 创建极简测试小说；
2. 大纲与多分支推演：POST /api/creative/outline-versions/add 登记大纲分支；
3. 大纲版本查询：GET /api/creative/outline-versions/list/{novel_id} 验证分支链条；
4. 章节正文创作：POST /api/novel/{novel_id}/chapter 存入第一章真实文稿；
5. 智能故事守卫质检：POST /api/guard/run-level 执行启发式规则质检；
6. 故事全景健康评估：GET /api/creative/story/health/{novel_id} 产出综合健康指数；
7. 正文标准化排版导出：POST /api/novel/{novel_id}/export/manuscript 验证纯文本排版导出；
8. 净室清理：DELETE /api/novel/{novel_id} 级联清理测试资源，保证零数据残留。
"""

import pytest
from httpx import AsyncClient, ASGITransport

from app.main import app, _mount_deferred_routers
from app.core import startup_state
from app.core.pipeline_config import settings as _auth_settings

# 删除作品是破坏性操作：即使全局 AUTH_ENABLED=False，也必须携带设备密钥。
_DELETE_HEADERS = {"Authorization": f"Bearer {_auth_settings.AUTH_SECRET_KEY}"}


@pytest.fixture(autouse=True)
async def setup_routes():
    """确保全量 API 路由与自愈表结构已就绪"""
    from app.core.database import init_db_tables
    await init_db_tables()
    if not startup_state.routes_ready():
        await _mount_deferred_routers()
        startup_state.set_flag("routes_ready", True)


@pytest.mark.asyncio
async def test_creator_end_to_end_journey():
    """跑通真实创作者全生命周期端到端链路"""
    transport = ASGITransport(app=app)
    novel_id = None

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        try:
            # 1. 创建小说作品
            create_resp = await client.post(
                "/api/novel/create?mode=minimal",
                json={
                    "title": "E2E测试_灵霄问道录",
                    "description": "一名凡人杂役破除心魔、逆天改命的求道路程。",
                    "genre": "仙侠修真",
                    "tags": ["凡人流", "升级", "无系统"],
                },
            )
            assert create_resp.status_code == 200, f"创建小说失败: {create_resp.text}"
            create_data = create_resp.json()
            assert create_data.get("code") == 0
            novel_id = create_data["data"]["id"]
            assert novel_id is not None

            # 2. 登记多分支平行大纲版本
            outline_resp = await client.post(
                "/api/creative/outline-versions/add",
                json={
                    "novel_id": novel_id,
                    "title": "主线分支一：青云筑基破壁",
                    "content": "第一卷：杂役少年获得神秘残玉，踏上吐纳练气之路，最终通过宗门九峰考核晋升外门弟子。",
                    "summary": "凡人入道，心性磨砺",
                    "genre": "仙侠修真",
                    "style_tags": ["硬核", "慢热"],
                },
            )
            assert outline_resp.status_code == 200, f"登记大纲失败: {outline_resp.text}"
            outline_data = outline_resp.json()
            assert outline_data.get("code") == 0

            # 3. 查询大纲版本列表
            outline_list_resp = await client.get(f"/api/creative/outline-versions/list/{novel_id}")
            assert outline_list_resp.status_code == 200
            raw_data = outline_list_resp.json().get("data", [])
            versions = raw_data if isinstance(raw_data, list) else raw_data.get("items", [])
            assert len(versions) >= 1, "大纲分支列表应当包含已登记的版本"

            # 4. 章节正文撰写与落盘
            chapter_text = (
                "山风呼啸，细雨绵绵。林尘紧了紧身上被露水浸透的青色杂役布衫，"
                "手里攥着半块温润无光的青白残玉。他抬头望向悬浮在云海之上的天剑峰，"
                "眼中掠过一丝决然之色。仙路漫漫，纵使天资下品，他亦要以凡人之躯，叩响长生之门。"
            )
            chap_resp = await client.post(
                f"/api/novel/{novel_id}/chapters",
                json={
                    "chapter_number": 2,
                    "title": "第二章 残玉生辉叩道门",
                    "content": chapter_text,
                },
            )
            assert chap_resp.status_code == 200, f"创建章节失败: {chap_resp.text}"
            chap_data = chap_resp.json()
            assert chap_data.get("code") == 0

            # 5. 触发故事守卫启发式质检（层级 1 检查）
            guard_resp = await client.post(
                "/api/guard/run-level",
                json={
                    "text": chapter_text,
                    "chapter_no": 2,
                    "level": 1,
                },
            )
            assert guard_resp.status_code == 200, f"故事守卫检查失败: {guard_resp.text}"
            guard_res = guard_resp.json()
            assert guard_res.get("code") == 0
            assert "data" in guard_res

            # 6. 查询故事全景健康指标
            health_resp = await client.get(f"/api/creative/story/health/{novel_id}")
            assert health_resp.status_code == 200, f"故事健康查询失败: {health_resp.text}"
            health_res = health_resp.json()
            assert health_res.get("code") == 0

            # 7. 排版并导出正文稿件（TXT 格式）
            export_resp = await client.post(
                f"/api/novel/{novel_id}/export-manuscript",
                json={
                    "format": "txt",
                    "include_toc": True,
                    "include_synopsis": True,
                    "page_break": False,
                },
            )
            assert export_resp.status_code == 200, f"正文排版导出失败: {export_resp.text}"
            export_res = export_resp.json()
            assert export_res.get("code") == 0

        finally:
            # 8. 净室清理：级联物理删除测试小说
            if novel_id:
                del_resp = await client.delete(f"/api/novel/{novel_id}", headers=_DELETE_HEADERS)
                assert del_resp.status_code == 200
                del_res = del_resp.json()
                assert del_res.get("code") == 0
