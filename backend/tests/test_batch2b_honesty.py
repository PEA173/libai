"""批2B 状态说谎止血（扫榜/书架/编辑器/阅读器/顶栏域）后端断言。

- 导入 GBK 文件按 utf-8 指定编码解码时回退自动检测，不静默乱码入库；
- 参考作品用途不被自动同步（purpose=None）覆盖；
- 前端防回潮源码断言（删除语义/发布明示/选区预填/创作工具死项）。
"""
import asyncio
import pathlib
import sqlite3

from app.services.chapter_parser import parse_file_to_chapters

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_gbk_file_with_utf8_encoding_falls_back_to_detect():
    text = "第一章 初入江湖\n少年走出小镇，踏上了漫漫征途，江湖路远。\n" * 5
    raw = text.encode("gbk")
    chapters, _synopsis, _title = parse_file_to_chapters(
        raw, "测试书.txt", encoding="utf-8"
    )
    joined = "".join(c["content"] for c in chapters)
    assert "少年走出小镇" in joined
    assert "\ufffd" not in joined


def test_gbk_file_auto_detect():
    text = "第一章 初入江湖\n少年走出小镇，踏上了漫漫征途，江湖路远。\n" * 5
    chapters, _s, _t = parse_file_to_chapters(text.encode("gbk"), "测试书.txt")
    assert "少年走出小镇" in "".join(c["content"] for c in chapters)


def test_bridge_purpose_none_preserves_reference():
    """upsert SQL 语义：purpose=None 不覆盖已有 reference，新建回填 creative。"""
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE novels (id TEXT PRIMARY KEY, title TEXT, purpose TEXT DEFAULT 'creative')"
    )
    upsert = """
        INSERT INTO novels (id, title, purpose) VALUES (?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            title = excluded.title,
            purpose = COALESCE(excluded.purpose, novels.purpose)
    """
    conn.execute(upsert, ("bridge-1", "参考书", "reference"))
    # 自动同步不带用途
    conn.execute(upsert, ("bridge-1", "参考书", None))
    assert conn.execute(
        "SELECT purpose FROM novels WHERE id='bridge-1'"
    ).fetchone()[0] == "reference"
    # 新建不带用途 → 回填 creative
    conn.execute(upsert, ("bridge-2", "新书", None))
    conn.execute(
        "UPDATE novels SET purpose='creative' WHERE id=? AND (purpose IS NULL OR purpose='')",
        ("bridge-2",),
    )
    assert conn.execute(
        "SELECT purpose FROM novels WHERE id='bridge-2'"
    ).fetchone()[0] == "creative"
    # 源码里必须是同一套 COALESCE 语义
    src = _read("backend/app/reader_v2/services/bridge_service.py")
    assert "COALESCE(excluded.purpose, novels.purpose)" in src
    assert "purpose: str | None = None" in src


def test_frontend_honesty_source_guards():
    plain = _read("ui-frontend/src/design-system/copy/plainCopy.ts")
    assert "标记定稿" in plain and "不会发到任何平台" in plain
    assert "'已发布 v'" not in plain

    popup = _read("ui-frontend/src/views/editor/InlineAIPopup.tsx")
    assert "引用到对话" in popup and "不自动发送" in popup

    bookshelf = _read("ui-frontend/src/views/bookshelf/Bookshelf.tsx")
    assert "回退常规删除" not in bookshelf
    assert "key: 'trash'" in bookshelf  # 单书回收站入口
    assert "useState('auto')" in bookshelf  # 导入默认自动检测

    settings = _read("ui-frontend/src/views/bookshelf/BookSettings.tsx")
    assert "/trash`" in settings and "此操作不可撤销" not in settings

    tools = _read("ui-frontend/src/views/editor/components/CreativeToolsPanel.tsx")
    for dead in ("一键续写", "角色对话生成", "金句生成", "大纲展开"):
        assert dead not in tools or "已删" in tools
    assert "段落润色" in tools

    save = _read("ui-frontend/src/views/editor/hooks/useChapterSave.ts")
    assert "importFromNovel(nid, 'creative')" not in save

    ball = _read("ui-frontend/src/components/ai/FloatingAssistantBall.tsx")
    assert "e.detail !== 0" in ball  # 键盘 click 打开

    ctx = _read("ui-frontend/src/components/context-menu/GlobalContextMenu.tsx")
    assert "menuItems.length === 0" in ctx  # 无菜单不拦截右键

    toolbar = _read("ui-frontend/src/views/editor/EditorToolbar.tsx")
    assert "onOpenMobileMemoSync" in toolbar and "onOpenMemeSuggest" in toolbar
