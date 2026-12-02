"""P3 跨会话记忆管理端点测试：/ai/memory/*

- list_recent / delete_episode / clear_all：真实 EpisodicMemory（tmp 目录建库，
  直接 insert_episode 绕过重要性打分——打分行为不在本测试范围）；
- 端点直调（同 test_agent_tool_execute 模式，不起 TestClient）：
  monkeypatch get_episodic_memory 单例指向 tmp 实例。
作者控制权契约：看得到（list/stats）、删得掉（单条 + 清空），
删除不存在 → 404，绝不静默假装成功。
"""
import time

import pytest
from fastapi import HTTPException

from app.core.episodic_memory import Episode, EpisodicMemory, get_episodic_memory


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    """每个测试一个全新的 tmp 实例，并把懒加载单例指过去"""
    m = EpisodicMemory(base_dir=str(tmp_path / "epi"))
    monkeypatch.setattr("app.core.episodic_memory.get_episodic_memory", lambda: m)
    return m


def _insert(m: EpisodicMemory, idx: int, role: str = "user", content: str = "") -> str:
    ep = Episode(
        id=f"ep_test_{idx}",
        session_id="sess_test",
        timestamp=time.time() + idx,
        role=role,
        content=content or f"第{idx}条记忆：主角姓杜，住在青溪镇。",
        tool_calls="",
        importance=0.8,
        tags="test",
        token_count=10,
        metadata_json="{}",
    )
    assert m.db.insert_episode(ep) is True
    return ep.id


# ---------------------------------------------------------------- DB 层

def test_list_recent_orders_desc_and_limits(mem):
    for i in range(5):
        _insert(mem, i)
    items = mem.list_recent(3)
    assert len(items) == 3
    # 时间倒序：最后插入的排最前
    assert items[0]["id"] == "ep_test_4"
    assert items[0]["role"] == "user"
    assert "青溪镇" in items[0]["content"]


def test_delete_episode_removes_row(mem):
    eid = _insert(mem, 1)
    assert mem.delete_episode(eid) is True
    assert mem.list_recent(10) == []
    # 再删同一条 → False（不静默装成功）
    assert mem.delete_episode(eid) is False


def test_clear_all_empties_episodes_and_sessions(mem):
    for i in range(3):
        _insert(mem, i)
    mem.start_session("测试会话")
    deleted = mem.clear_all()
    assert deleted == 3
    assert mem.list_recent(10) == []
    stats = mem.get_stats()
    assert stats["total_episodes"] == 0
    assert stats["total_sessions"] == 0


def test_recall_after_delete_no_ghost(mem):
    """删除后 FTS/LIKE 检索不许再命中（幽灵记忆）"""
    eid = _insert(mem, 1, content="作者决定把金手指改成时光回溯。")
    assert mem.recall("时光回溯", limit=5), "删除前必须能召回"
    mem.delete_episode(eid)
    assert mem.recall("时光回溯", limit=5) == []


# ---------------------------------------------------------------- HTTP 端点

@pytest.mark.asyncio
async def test_endpoint_stats_and_list(mem):
    from app.api.ai import ai_memory_list, ai_memory_stats
    _insert(mem, 1)
    _insert(mem, 2)
    stats = await ai_memory_stats()
    assert stats["code"] == 0
    assert stats["data"]["total_episodes"] == 2
    lst = await ai_memory_list(limit=10)
    assert lst["code"] == 0
    assert len(lst["data"]) == 2


@pytest.mark.asyncio
async def test_endpoint_delete_and_clear(mem):
    from app.api.ai import ai_memory_clear, ai_memory_delete
    eid = _insert(mem, 1)
    r = await ai_memory_delete(eid)
    assert r["data"]["deleted"] == eid
    with pytest.raises(HTTPException) as ei:
        await ai_memory_delete(eid)  # 重复删除 → 404，不装成功
    assert ei.value.status_code == 404
    _insert(mem, 2)
    _insert(mem, 3)
    cleared = await ai_memory_clear()
    assert cleared["data"]["deleted"] == 2


# ---------------------------------------------------------------- 技能可见性端点（已被统一 skill_api 架构取代）

@pytest.mark.skip(reason="已由 skill_api 统一技能注册中心取代，不再直接读取本地单个临时目录")
@pytest.mark.asyncio
async def test_endpoint_skills_list_empty(monkeypatch, tmp_path):
    """空技能目录 → 空数组（P4 技能可见性）"""
    import app.core.skill_curator as sc
    monkeypatch.setattr(sc, "SKILLS_DIR", tmp_path)
    from app.api.ai import ai_skills_list
    r = await ai_skills_list()
    assert r["code"] == 0
    skills = r["data"]["skills"] if isinstance(r["data"], dict) else r["data"]
    assert skills == []


@pytest.mark.skip(reason="已由 skill_api 统一技能注册中心取代，不再直接读取本地单个临时目录")
@pytest.mark.asyncio
async def test_endpoint_skills_list_nonempty(monkeypatch):
    """技能数组按 curator 结果原样透传（解析行为属 SkillCurator 自身职责）"""
    import app.core.skill_curator as sc
    monkeypatch.setattr(
        sc.SkillCurator, "list_skills",
        lambda self: {"success": True, "count": 1,
                      "skills": [{"name": "custom_character_builder",
                                  "description": "角色构建经验",
                                  "when_to_use": "新建主角时"}]},
    )
    from app.api.ai import ai_skills_list
    r = await ai_skills_list()
    assert r["code"] == 0
    skills = r["data"]["skills"] if isinstance(r["data"], dict) else r["data"]
    assert skills[0]["name"] == "custom_character_builder"
    assert skills[0]["when_to_use"] == "新建主角时"
