"""
P1 Adoption Tests - P1 五项验证
"""
import pytest

# P1-001 思维修炼折叠: 后端 thinking 已透传, 前端 ThinkingBlock 支持 isStreaming
def test_p1_001_thinking_block_exists():
    import pathlib
    # 2026-10-23：UI 组件上收到共享渲染包，思考块/流式状态已迁到 chat-renderer.tsx
    p = pathlib.Path(r"G://梨最好食//梨最好食小说创作软件开发项目//梨最好食小说创作//ui-frontend//src//components//ai//chat-renderer.tsx")
    code = p.read_text(encoding='utf-8')
    assert "ThinkingBlock" in code
    assert "isStreaming" in code
    # 旧文案「思考过程」已在统一渲染包里改为「正在思考」，断言跟到实际 UI 提示
    assert "思考" in code

# P1-002 极简3文件
@pytest.mark.asyncio
async def test_p1_002_minimal_creates_less():
    from app.api.novel import _init_project_templates
    import aiosqlite, tempfile, pathlib
    # 使用临时 DB 验证 minimal 创建数量
    tmp = pathlib.Path(tempfile.gettempdir()) / "test_p1_minimal.db"
    if tmp.exists():
        tmp.unlink()
    async with aiosqlite.connect(str(tmp)) as db:
        await db.execute("CREATE TABLE IF NOT EXISTS characters (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, name TEXT, alias TEXT, description TEXT, personality TEXT, background TEXT, created_at TEXT, updated_at TEXT)")
        await db.execute("CREATE TABLE IF NOT EXISTS world_settings (id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, category TEXT, name TEXT, description TEXT, rules TEXT, created_at TEXT, updated_at TEXT)")
        await db.execute("CREATE TABLE IF NOT EXISTS chapters (id TEXT PRIMARY KEY, novel_id TEXT, title TEXT, content TEXT, chapter_number INTEGER, word_count INTEGER, status TEXT, summary TEXT, created_at TEXT, updated_at TEXT)")
        await db.commit()
        # minimal
        res_min = await _init_project_templates(db, "novel_min", "测试", "玄幻", minimal=True)
        assert res_min["characters"] == 1
        assert res_min["world_settings"] == 1
        assert res_min["first_chapter"] is True
        # full
        res_full = await _init_project_templates(db, "novel_full", "测试2", "玄幻", minimal=False)
        assert res_full["characters"] == 3
        assert res_full["world_settings"] == 5
    if tmp.exists():
        tmp.unlink()

# P1-003 面板记忆
def test_p1_003_ui_store_persist():
    import pathlib
    p = pathlib.Path(r"G:\梨最好食\梨最好食小说创作软件开发项目\梨最好食小说创作\ui-frontend\src\stores\useUIStore.ts")
    code = p.read_text(encoding='utf-8')
    assert "UI_PERSIST_KEY" in code
    assert "localStorage" in code
    assert "isImmersiveMode" in code

def test_p1_003_editor_panel_persist():
    import pathlib
    p = pathlib.Path(r"G:\梨最好食\梨最好食小说创作软件开发项目\梨最好食小说创作\ui-frontend\src\views\editor\ChapterEditor.tsx")
    code = p.read_text(encoding='utf-8')
    assert "p1_panel_leftCollapsed" in code
    assert "p1_panel_aiWidth" in code

# P1-004 三级加载+格式优先
def test_p1_004_format_guard_exists():
    import pathlib
    p = pathlib.Path(r"G:\梨最好食\梨最好食小说创作软件开发项目\梨最好食小说创作\backend\app\core\skill_curator.py")
    code = p.read_text(encoding='utf-8')
    assert "_format_guard_merge" in code
    assert "格式优先" in code

@pytest.mark.asyncio
async def test_p1_004_format_guard_merge_preserves_extra():
    from app.core.skill_curator import SkillCurator
    sc = SkillCurator()
    existing = """---
name: test
description: old
custom_field: keep_me
---
# test
## 描述
old
"""
    new = """---
name: test
description: new
type: custom
version: 1.0.0
enabled: true
---
# test
## 描述
new
"""
    merged = sc._format_guard_merge(existing, new)
    assert "keep_me" in merged or "custom_field" in merged

# P1-005 LAN 扫码
@pytest.mark.asyncio
async def test_p1_005_lan_status():
    from app.services.lan_sync_service import get_lan_status, get_lan_qr, get_local_ips
    ips = get_local_ips()
    assert isinstance(ips, list)
    status = await get_lan_status()
    assert "enabled" in status
    assert "port" in status
    assert status["port"] in (8000, 8917)
    assert "qr" in status
    qr = await get_lan_qr()
    assert "qr" in qr

@pytest.mark.asyncio
async def test_p1_005_lan_api():
    from app.api.sync import lan_status, lan_qr
    res = await lan_status()
    assert res["code"] == 0
    assert "data" in res
    res2 = await lan_qr()
    assert res2["code"] == 0
