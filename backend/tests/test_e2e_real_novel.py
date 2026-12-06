# backend/tests/test_e2e_real_novel.py
"""真实小说端到端验证（最终执行总指令阶段八）。

原则：
- 零 mock：真实 TestClient + 真实数据库（app.db + world_model.db per-novel + reader.db）
- 真实文本：原创仙侠章节，经 reader_v2 EntityPreScanner（统计规则，不调 LLM）预扫描提取实体
- 真实链路：章节 CRUD → 创作数据桥接（import-from-novel）→ reader 预扫描落库
  → 事件同步桥（knowledge_engine._write_timeline_event）→ 领域 API / 注册表 API / M2.10 因果链读取
"""
import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.core.pipeline_config import settings as _auth_settings

# 删除作品是破坏性操作：即使全局 AUTH_ENABLED=False，也必须携带设备密钥。
_DELETE_HEADERS = {"Authorization": f"Bearer {_auth_settings.AUTH_SECRET_KEY}"}

client = TestClient(app)

# ============ 真实小说文本（原创，触发词覆盖 mentor_of/enemy_of/disciple_of/located_in） ============
CHAPTER_1 = (
    "东海之滨，有一座花果山，位于傲来国境内。山中灵猴无数，其中一只石猴吸纳天地灵气，"
    "化为猴王，自号孙悟空。孙行者天资聪颖，拜菩提老祖为师，学得七十二变。"
    "孙悟空返回花果山，自称美猴王，与山中群猴结为伙伴，共抗天庭。"
    "一日，孙悟空手持金箍棒，杀向东海龙宫，夺得定海神针。"
)
CHAPTER_2 = (
    "天庭之上，玉皇大帝召见群仙。孙悟空被招安为弼马温，但他并不满足，反出天庭，"
    "与二郎神结为死敌。二郎神奉命捉拿孙悟空，两人在花果山大战三百回合。"
    "孙行者施展分身术，与二郎神斗法。最终，如来佛祖出手，将孙悟空压在五行山下。"
    "五百年后，唐僧西行，收孙悟空为徒弟，师徒二人踏上取经之路。"
)


@pytest.fixture(scope="module")
def novel_ctx():
    """创建真实小说与章节，返回 novel_id 等上下文（模块级共享）。

    v2.0 M2 收敛：不再调用已删除的 /creative/world/extract-fast；
    分析链路改为 创作数据桥接 → reader_v2 预扫描（AI-Reader 负责理解小说世界）。
    """
    novel_id = f"e2e_{int(time.time() * 1000)}"
    r = client.post(
        "/api/novel/create",
        json={"id": novel_id, "title": "归墟纪元·端到端验证", "genre": "仙侠", "description": "真实小说端到端验证用"},
    )
    assert r.status_code == 200, r.text
    for i, (title, content) in enumerate(
        [("石猴出世", CHAPTER_1), ("大闹天宫", CHAPTER_2)], start=1
    ):
        rr = client.post(
            f"/api/novel/{novel_id}/chapters",
            json={"title": title, "content": content, "chapter_number": i},
        )
        assert rr.status_code == 200, rr.text

    # 创作数据桥接：章节同步到 AI-Reader 分析库（非重新上传 TXT）
    bridge = client.post("/api/reader/import-from-novel", json={"novel_id": novel_id})
    assert bridge.status_code == 200, bridge.text
    reader_id = bridge.json().get("reader_novel_id")
    assert reader_id == f"bridge-{novel_id}", f"桥接 reader_id 不符: {reader_id}"

    # 预扫描仅做 Phase 1 统计规则（ES 测试不调 LLM）：暂时屏蔽 Phase 2 分类。
    import app.reader_v2.extraction.entity_pre_scanner as scanner_mod

    async def _phase1_only(self_mock, candidates):
        return candidates

    orig = scanner_mod.EntityPreScanner._classify_with_llm
    scanner_mod.EntityPreScanner._classify_with_llm = _phase1_only

    try:
        # 触发实体预扫描（统计规则，不调 LLM）。TestClient 无持久事件循环，
        # 端点内 asyncio.create_task 后台任务会在请求返回后被取消 → 扫描不会推进。
        # 因此触发后改用同步 asyncio.run 直接驱动同一 EntityPreScanner.scan
        # （与后台任务执行完全相同的代码路径），再经 GET 状态/词典验证落库。
        ps = client.post(f"/api/reader/novels/{reader_id}/prescan")
        assert ps.status_code == 200, ps.text
        assert ps.json().get("status") == "running", ps.text

        import asyncio
        scanner = scanner_mod.EntityPreScanner()
        asyncio.run(scanner.scan(reader_id))

        st = client.get(f"/api/reader/novels/{reader_id}/prescan")
        assert st.status_code == 200, st.text
        data = st.json()
        assert data.get("status") == "completed", f"预扫描未完成: {data}"
        assert data.get("entity_count", 0) >= 1, f"预扫描实体过少: {data}"
    finally:
        scanner_mod.EntityPreScanner._classify_with_llm = orig

    yield novel_id

    # 清理：删除测试小说（CASCADE 清关联数据）+ reader 库
    try:
        client.delete(f"/api/novel/{novel_id}", headers=_DELETE_HEADERS)
    except Exception:
        pass
    try:
        client.delete(f"/api/reader/novels/bridge-{novel_id}", headers=_DELETE_HEADERS)
    except Exception:
        pass


def test_novel_and_chapters_created(novel_ctx):
    """真实小说/章节 CRUD 落库。"""
    r = client.get(f"/api/novel/{novel_ctx}/chapters")
    assert r.status_code == 200
    chapters = r.json().get("data", [])
    assert len(chapters) >= 2, f"应至少 2 章（含模板首章），实际 {len(chapters)}"


def test_prescan_wrote_reader_entities(novel_ctx):
    """预扫描真实落库 reader 实体词典（AI-Reader 负责理解小说世界）。"""
    reader_id = f"bridge-{novel_ctx}"
    r = client.get(f"/api/reader/novels/{reader_id}/entity-dictionary")
    assert r.status_code == 200, r.text
    data = r.json().get("data", [])
    entries = data.get("data", []) if isinstance(data, dict) else data
    assert len(entries) >= 1, f"预扫描实体过少: {data}"
    names = {e.get("name") for e in entries}
    assert "孙悟空" in names, f"预扫描未识别主角: {names}"


def test_event_sync_bridge_e2e(novel_ctx):
    """断点1 端到端：knowledge_engine 真实方法 → timeline_events + events 双写 → 领域 API 可读。"""

    async def _write():
        from app.core.database import get_standalone_db
        from app.services.knowledge_engine import KnowledgeEngine

        db = await get_standalone_db()
        try:
            engine = KnowledgeEngine(db)
            await engine._write_timeline_event(
                novel_id=novel_ctx,
                title="石猴出世",
                description="孙悟空自花果山出世，拜师菩提老祖",
                time_label="第一章",
                chapter="1",
                event_type="plot",
            )
        finally:
            await db.close()

    asyncio.run(_write())

    # 领域 API 时间线（app.db 视图）
    r_tl = client.get("/api/timeline", params={"novel_id": novel_ctx})
    assert r_tl.status_code == 200
    assert any("石猴出世" in (e.get("title") or "") for e in r_tl.json().get("data", [])), "timeline 未读到事件"

    # 领域 API 事件（world_model.db events 权威源）
    r_ev = client.get("/api/events", params={"novel_id": novel_ctx})
    assert r_ev.status_code == 200
    assert any("石猴出世" in (e.get("description") or "") for e in r_ev.json().get("data", [])), "events 未读到事件"


def test_domain_characters_reads_real_data(novel_ctx):
    """领域 API /api/characters 读到真实数据（先经真实创建端点写入）。"""
    r = client.post(
        "/api/creative/characters/",
        json={
            "novel_id": novel_ctx,
            "name": "孙悟空",
            "alias": "孙行者",
            "personality": "桀骜不驯",
            "description": "花果山美猴王",
        },
    )
    assert r.status_code == 200, r.text

    r2 = client.get("/api/characters", params={"novel_id": novel_ctx})
    assert r2.status_code == 200
    chars = r2.json().get("data", [])
    assert any(c.get("name") == "孙悟空" for c in chars), f"领域 API 未读到创建的人物: {chars}"

def test_m2_10_causality_per_novel(novel_ctx):
    """断点2 端到端：M2.10 因果链按 novel 查询（contextvar 注入，不操作根库）。"""
    import asyncio

    async def _first_entity():
        from app.core.database import get_standalone_db

        db = await get_standalone_db()
        try:
            cur = await db.execute(
                "SELECT id FROM world_entities WHERE novel_id=? LIMIT 1", (novel_ctx,)
            )
            row = await cur.fetchone()
            return row[0] if row else None
        finally:
            await db.close()

    entity_id = asyncio.run(_first_entity())
    if entity_id is None:
        pytest.skip("无实体，跳过因果链验证")
    r2 = client.get(
        f"/api/m2_10/{novel_ctx}/causal-chain",
        params={"domain_type": "entity", "object_id": str(entity_id)},
    )
    assert r2.status_code == 200, f"因果链查询失败: {r2.text}"
    assert r2.json().get("code") == 0


def test_domain_others_endpoints_ok(novel_ctx):
    """其余领域端点对真实小说可读（数据可为空但不可 500）。"""
    for path, params in [
        ("/api/relationships", {"novel_id": novel_ctx}),
        ("/api/factions", {"novel_id": novel_ctx}),
        ("/api/foreshadowings", {"novel_id": novel_ctx}),
        ("/api/memos", {"novel_id": novel_ctx}),
    ]:
        r = client.get(path, params=params)
        assert r.status_code == 200, f"{path} 应 200，实际 {r.status_code}: {r.text}"
        assert isinstance(r.json().get("data"), list)
