# backend/tests/test_skill_curator.py
import pytest
import tempfile
import shutil
from pathlib import Path
from app.core.skill_curator import SkillCurator, Skill, _skill_curator


@pytest.fixture
def temp_curator(tmp_path):
    """使用临时目录的 SkillCurator"""
    curator = SkillCurator()
    curator._skills_dir = tmp_path / "skills"
    return curator


def test_save_and_load_skill(temp_curator):
    """保存后应能加载"""
    skill = Skill(
        name="test_builder",
        description="测试技能",
        when_to_use="测试时使用",
        prompt="你是一名测试专家。",
    )
    result = temp_curator.save_skill(skill)
    assert result["success"]

    # 加载
    loaded = temp_curator.load_skill("test_builder")
    assert loaded["success"]
    assert "测试专家" in loaded["content"]
    assert "test_builder" in loaded["content"]


def test_list_skills_empty(temp_curator):
    """空目录应返回空列表"""
    result = temp_curator.list_skills()
    assert result["success"]
    assert result["skills"] == []
    assert result["count"] == 0


def test_list_skills_after_save(temp_curator):
    """保存后应能列出"""
    skill1 = Skill(name="skill_one", prompt="Prompt 1", description="描述1")
    skill2 = Skill(name="skill_two", prompt="Prompt 2", description="描述2")
    temp_curator.save_skill(skill1)
    temp_curator.save_skill(skill2)

    result = temp_curator.list_skills()
    assert result["success"]
    assert result["count"] == 2
    names = [s["name"] for s in result["skills"]]
    assert "skill_one" in names
    assert "skill_two" in names


def test_delete_skill(temp_curator):
    """删除后应不存在"""
    skill = Skill(name="to_delete", prompt="将删除")
    temp_curator.save_skill(skill)

    # 删除
    result = temp_curator.delete_skill("to_delete")
    assert result["success"]

    # 加载应失败
    loaded = temp_curator.load_skill("to_delete")
    assert not loaded["success"]


def test_load_nonexistent_skill(temp_curator):
    """加载不存在的技能应返回错误"""
    result = temp_curator.load_skill("nonexistent")
    assert not result["success"]
    assert "不存在" in result["error"]


def test_sanitize_name():
    """技能名称应被清理为安全文件名"""
    curator = SkillCurator()
    assert curator._sanitize_name("Custom Builder!") == "Custom_Builder"
    assert curator._sanitize_name("test@#$%") == "test"
    assert curator._sanitize_name("中文技能") == "中文技能"


def test_skill_model_defaults():
    """Skill 模型应有合理默认值"""
    skill = Skill(name="test", prompt="prompt")
    assert skill.description == ""
    assert skill.source == "对话提炼"
    assert skill.created_at  # 应有时间戳


@pytest.mark.asyncio
async def test_skill_tools_registered_and_executable_in_registry(temp_curator, monkeypatch):
    """测试创作技能工具集正确注册入 AgentToolRegistry，且可通过 execute_tool 真实调用执行。"""
    from app.core.skill_curator import initialize_skill_tools, skill_save, skill_list, skill_load, skill_lookup
    from app.core.agent_tool_registry import AgentToolRegistry

    monkeypatch.setattr("app.core.skill_curator._skill_curator", temp_curator)
    # 测试库（conftest 重定向的临时 app.db）默认空库：先建 schema，
    # 否则 SkillLoader 校验激活状态时撞 "no such table: settings" → fail-closed 拒绝加载。
    from app.core.database import init_db
    await init_db()
    initialize_skill_tools()

    tool_names = AgentToolRegistry.get_tool_names()
    assert "skill.list" in tool_names
    assert "skill.load" in tool_names
    assert "skill.lookup" in tool_names
    assert "skill.save" in tool_names

    # 1. 执行 skill.save 保存技能
    save_res = await AgentToolRegistry.execute_tool(
        "skill.save",
        {
            "name": "climax_scene_pacer",
            "prompt": "设计高潮情节时，注意反转与伏笔回收节奏。",
            "description": "高潮剧情节奏设计技能",
            "when_to_use": "小说卷末或大冲突爆发时",
        }
    )
    assert save_res["success"] is True

    # 2. 执行 skill.list 查询
    list_res = await AgentToolRegistry.execute_tool("skill.list", {})
    assert list_res["success"] is True
    # 技能工具返回的是平铺信封（success + skills），不是 {success, data:{...}}；
    # 断言兼容两种形状，避免把「工具能用」误判成失败（2026-10-23）
    skills = list_res.get("skills") or (list_res.get("data") or {}).get("skills", [])
    assert any(s["name"] == "climax_scene_pacer" for s in skills)

    # 3. 执行 skill.lookup 查阅 Level 2 完整 SKILL.md 文档
    lookup_res = await AgentToolRegistry.execute_tool("skill.lookup", {"skill_id": "climax_scene_pacer"})
    assert lookup_res["success"] is True
    lookup_content = (lookup_res.get("content")
                      or (lookup_res.get("data") or {}).get("content") or "")
    assert "高潮情节" in lookup_content

    # 4. 执行 skill.load 加载 Prompt 正文
    load_res = await AgentToolRegistry.execute_tool("skill.load", {"name": "climax_scene_pacer"})
    assert load_res["success"] is True
    load_content = (load_res.get("content")
                    or (load_res.get("data") or {}).get("content") or "")
    assert "反转与伏笔回收" in load_content
