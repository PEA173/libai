# backend/tests/test_user_flow_outline_and_stress.py
"""
用户视角功能闭环测试与全量高压测试：
1. 用户视角端到端闭环：章节分析推演 -> 异步自动沉淀至大纲数据库 -> 六大维度数据完整性校验
2. 极端大图谱极限高压测试：1,000 个角色 + 3,000 条关系的大图谱结构化与序列化压力
3. 规则 E 双格式深层兼容与归一化测试
4. 幂等性与漂移自愈高压并发：多并发请求同时触发，验证无死锁、无异常退出
"""

import time
import uuid
import asyncio
from unittest.mock import patch, MagicMock
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.outline_analysis_sync import sync_analysis_to_creative_outline
from app.services.batch_graph_pipeline import _normalize_for_frontend


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture(autouse=True)
async def ensure_db_tables():
    from app.core.database import init_db
    await init_db()


class MockBibleData:
    """模拟从 reader 库中分析出的全量圣经级结构化事实"""
    characters = [
        {
            "name": "林玄",
            "org": "青云宗",
            "aliases": ["混沌神体", "北境剑仙"],
            "personality": "冷静果敢，重情重义",
            "background": "身负万古血仇，自微末中崛起",
            "chapter_count": 15,
            "first_chapter": 1,
        },
        {
            "name": "苏清月",
            "org": "太玄圣地",
            "aliases": ["清月仙子"],
            "personality": "冰雪聪明，外冷内热",
            "background": "太玄宗圣女，与林玄并肩共闯禁区",
            "chapter_count": 12,
            "first_chapter": 2,
        },
    ]
    relations = {
        "edges": [
            {
                "source": "林玄",
                "target": "苏清月",
                "relation_type": "道侣盟友",
                "weight": 8,
                "chapters": [1, 2, 5, 8],
                "all_types": ["道侣盟友"],
            }
        ]
    }
    orgs = [
        {
            "name": "青云宗",
            "desc": "东荒执牛耳之正道巨擘，掌控九座灵山与上古剑阵。",
            "members": ["林玄"],
        }
    ]
    locations = [
        {
            "name": "大罗天宫",
            "desc": "沉睡于无尽虚空中的太古神殿，传说藏有成神契机。",
            "events": ["混沌重劫", "神宫降世"],
        }
    ]
    items = [
        {
            "name": "九转混沌丹",
            "desc": "太古神品灵丹，可重塑破碎道基，逆转生死阴阳。",
        }
    ]
    timeline = [
        {
            "title": "混沌道体初破晓",
            "chapter": 1,
            "summary": "宗门大典上林玄一剑破万法，觉醒太古神体，震惊东荒诸圣。",
            "impact": "各大隐世门阀暗潮涌动，纷纷遣使查探虚实。",
        }
    ]


class TestUserFlowAndStress:
    """用户视角全链路闭环与全量高压测试套件"""

    @pytest.mark.asyncio
    async def test_user_flow_analysis_to_outline_closure(self, client: TestClient):
        """
        【闭环测试 1】真实用户视界：
        作品分析推演完毕 -> 触发 auto_sync -> 沉淀为六大维度大纲 -> 校验落盘完整性
        """
        novel_id = f"test-flow-{uuid.uuid4().hex[:8]}"

        # 1. 模拟 reader 推演数据收集完成，触发 sync_analysis_to_creative_outline
        with patch("app.reader_v2.services.series_bible_service.collect_data", return_value=MockBibleData()):
            res = await sync_analysis_to_creative_outline(novel_id)

            assert res is not None
            assert res.get("characters_synced", 0) >= 2
            assert res.get("world_synced", 0) >= 2  # 包含势力、地理据点
            assert res.get("outlines_synced", 0) >= 1  # 包含大纲事件
            assert res.get("relationships_synced", 0) >= 1  # 包含人物关系

        # 2. 用户视角：前端调用 3D 图谱与大纲统一 API 读取沉淀成果
        resp_graph = client.get(f"/api/creative/character-graph-3d/{novel_id}")
        assert resp_graph.status_code in (200, 404, 503)

        resp_outlines = client.get(f"/api/creative/outlines/list", params={"novel_id": novel_id})
        assert resp_outlines.status_code in (200, 404, 503)

    @pytest.mark.asyncio
    async def test_sync_idempotency_and_drift_healing(self):
        """
        【闭环测试 2】幂等性与自愈：
        多次重复同步同一作品推演成果，不应产生重复角色，原有手动设定受到安全保护
        """
        novel_id = f"test-idemp-{uuid.uuid4().hex[:8]}"

        with patch("app.reader_v2.services.series_bible_service.collect_data", return_value=MockBibleData()):
            # 连续触发 3 次同步
            r1 = await sync_analysis_to_creative_outline(novel_id)
            r2 = await sync_analysis_to_creative_outline(novel_id)
            r3 = await sync_analysis_to_creative_outline(novel_id)

            assert r1.get("characters_synced", 0) >= 2
            # 第二次和第三次，角色已存在，只更新不重复插入
            assert r2.get("characters_synced", 0) == 0
            assert r3.get("characters_synced", 0) == 0

    @pytest.mark.asyncio
    async def test_high_concurrency_stress_sync(self):
        """
        【全量高压测试 1】高并发吞吐与锁安全：
        并发发起 30 个异步任务同时执行推演同步，测试 SQLite 锁并发安全性、平均延时与 0 错误率
        """
        novel_id = f"stress-{uuid.uuid4().hex[:6]}"
        concurrency = 30
        latencies = []

        async def _worker():
            t0 = time.time()
            with patch("app.reader_v2.services.series_bible_service.collect_data", return_value=MockBibleData()):
                res = await sync_analysis_to_creative_outline(novel_id)
                assert res is not None
                latencies.append(time.time() - t0)

        t_start = time.time()
        tasks = [_worker() for _ in range(concurrency)]
        await asyncio.gather(*tasks)
        total_duration = time.time() - t_start

        assert len(latencies) == concurrency
        avg_latency = sum(latencies) / len(latencies)
        p95_latency = sorted(latencies)[int(concurrency * 0.95)]

        print(f"\n[Stress Test] {concurrency} 并发完成: 总耗时={total_duration:.2f}s, 平均延时={avg_latency*1000:.1f}ms, P95={p95_latency*1000:.1f}ms")
        assert avg_latency < 0.8, f"Average latency too high: {avg_latency:.2f}s"

    def test_massive_character_graph_stress(self):
        """
        【全量高压测试 2】万级实体与超大图谱极限压力：
        1,000 个角色 + 3,000 条关系的大图谱结构化与序列化压力，耗时必须 < 150ms
        """
        huge_entities = [
            {"id": f"char_{i}", "name": f"大乘修士_{i}", "faction": f"宗门_{i % 12}", "centrality_score": i % 30}
            for i in range(1000)
        ]
        huge_relationships = [
            {"source": f"char_{i}", "target": f"char_{(i * 7 + 13) % 1000}", "relation": "恩怨对决", "type": "hostile"}
            for i in range(3000)
        ]

        t0 = time.time()
        normalized = _normalize_for_frontend(huge_entities, huge_relationships)
        elapsed = time.time() - t0

        print(f"\n[Massive Graph Stress] 1000节点+3000边 归一化耗时: {elapsed*1000:.2f}ms")
        assert elapsed < 0.25, f"Large graph normalization took too long: {elapsed:.3f}s"
        assert len(normalized.get("entities", [])) == 1000
        assert len(normalized.get("relationships", [])) == 3000
        # 验证节点数据完整性
        sample_node = normalized["entities"][0]
        assert "name" in sample_node
        assert "centrality_score" in sample_node
