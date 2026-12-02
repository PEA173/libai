"""AI 问答引用来源归一化专项测试。

验证 _finalize_novel_sources：
1. 剥离 reader 镜像前缀 bridge-；
2. 关联创作库真实书名与真实章节 id（用于前端 ?chapter= 精确定位）；
3. 章节标题去重，不出现“第5章 第5章 标题”或“《《书名》》”；
4. 容忍脏数据（chapter_number 为 None、非整数、UUID 字符串等），不抛异常；
5. 丢弃无作品归属的孤儿来源（避免误挂当前作品）；
6. 保留非 novel 类型的其它来源。
"""
import pytest
import aiosqlite
from unittest.mock import patch

from app.api.ai import _finalize_novel_sources


@pytest.fixture
async def mock_isolated_db():
    """创建一个纯内存 SQLite 数据库，避免触碰任何真实数据库文件。"""
    db = await aiosqlite.connect(":memory:")
    db.row_factory = aiosqlite.Row
    await db.execute(
        """
        CREATE TABLE novels (
            id TEXT PRIMARY KEY,
            title TEXT
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE chapters (
            id TEXT PRIMARY KEY,
            novel_id TEXT,
            chapter_number INTEGER,
            title TEXT
        )
        """
    )
    # 插入测试数据
    await db.execute("INSERT INTO novels (id, title) VALUES ('1', '《星辰变》')")
    await db.execute("INSERT INTO novels (id, title) VALUES ('uuid-abc', '凡人修仙传')")

    await db.executemany(
        "INSERT INTO chapters (id, novel_id, chapter_number, title) VALUES (?, ?, ?, ?)",
        [
            ("chap-1", "1", 1, "第1章 秦羽"),
            ("chap-2", "1", 2, "第2章 鱼肠剑"),
            ("chap-3", "1", None, "第三章 流星泪"),  # 脏数据：chapter_number 为 None
            ("chap-u1", "uuid-abc", 1, "山边小村"),
        ],
    )
    await db.commit()

    yield db
    await db.close()


@pytest.mark.asyncio
async def test_strip_bridge_prefix_and_resolve_metadata(mock_isolated_db):
    """验证 bridge- 前缀剥离并能正确从数据库获取真实书名与真实 chapter_id。"""
    raw_sources = [
        {
            "type": "novel",
            "novel_id": "bridge-1",
            "novel_title": "",  # 缺书名
            "chapters": [
                {"chapter": 1, "title": "第1章 秦羽"},
                {"chapter": 2},
            ],
        }
    ]

    with patch("app.core.database.get_standalone_db", return_value=mock_isolated_db):
        res = await _finalize_novel_sources(raw_sources)

    assert len(res) == 1
    item = res[0]
    assert item["type"] == "novel"
    assert item["novel_id"] == "1"  # bridge- 已被剥离
    assert item["novel_title"] == "星辰变"  # 外层书名号已被清理，从数据库补全
    assert len(item["chapters"]) == 2

    ch1 = item["chapters"][0]
    assert ch1["chapter"] == 1
    assert ch1["chapter_id"] == "chap-1"
    assert ch1["title"] == "第1章 秦羽"

    ch2 = item["chapters"][1]
    assert ch2["chapter"] == 2
    assert ch2["chapter_id"] == "chap-2"
    assert ch2["title"] == "第2章 鱼肠剑"


@pytest.mark.asyncio
async def test_string_novel_id_uuid_support(mock_isolated_db):
    """验证非整数 ID（如 UUID）不报 ValueError，能正常匹配。"""
    raw_sources = [
        {
            "type": "novel",
            "novel_id": "uuid-abc",
            "chapters": [{"chapter": 1}],
        }
    ]

    with patch("app.core.database.get_standalone_db", return_value=mock_isolated_db):
        res = await _finalize_novel_sources(raw_sources)

    assert len(res) == 1
    assert res[0]["novel_id"] == "uuid-abc"
    assert res[0]["novel_title"] == "凡人修仙传"
    assert res[0]["chapters"][0]["chapter_id"] == "chap-u1"
    assert res[0]["chapters"][0]["title"] == "山边小村"


@pytest.mark.asyncio
async def test_discard_orphan_novel_sources(mock_isolated_db):
    """验证无 novel_id 且无 reader_novel_id 的裸来源被丢弃，防止前端误挂当前作品。"""
    raw_sources = [
        {"type": "novel", "title": "第5章 迷失之章"},  # 无 novel_id
        {"type": "novel", "novel_id": "", "title": "无名"},
        {"type": "web", "title": "百度百科", "url": "https://baike.baidu.com"},
    ]

    with patch("app.core.database.get_standalone_db", return_value=mock_isolated_db):
        res = await _finalize_novel_sources(raw_sources)

    # 两个无归属的 novel 被丢弃，仅保留 web 来源
    assert len(res) == 1
    assert res[0]["type"] == "web"


@pytest.mark.asyncio
async def test_dirty_row_with_none_chapter_number(mock_isolated_db):
    """验证数据库中存在 chapter_number 为 None 时不抛异常并能通过标题或顺序匹配。"""
    raw_sources = [
        {
            "type": "novel",
            "novel_id": "1",
            "chapters": [{"title": "第三章 流星泪"}],
        }
    ]

    with patch("app.core.database.get_standalone_db", return_value=mock_isolated_db):
        res = await _finalize_novel_sources(raw_sources)

    assert len(res) == 1
    assert len(res[0]["chapters"]) == 1
    ch = res[0]["chapters"][0]
    assert ch["chapter_id"] == "chap-3"
    assert ch["title"] == "第三章 流星泪"


@pytest.mark.asyncio
async def test_deduplicate_chapters(mock_isolated_db):
    """验证多个检索通道命中的重复章节被去重。"""
    raw_sources = [
        {
            "type": "novel",
            "novel_id": "1",
            "chapters": [
                {"chapter": 1, "title": "第1章 秦羽"},
                {"chapter": 1, "title": "第1章 秦羽（向量召回）"},
            ],
        },
        {
            "type": "novel",
            "novel_id": "bridge-1",
            "chapters": [
                {"chapter": 1, "title": "第1章 秦羽"},
            ],
        },
    ]

    with patch("app.core.database.get_standalone_db", return_value=mock_isolated_db):
        res = await _finalize_novel_sources(raw_sources)

    assert len(res) == 1
    assert len(res[0]["chapters"]) == 1
    assert res[0]["chapters"][0]["chapter"] == 1
    assert res[0]["chapters"][0]["chapter_id"] == "chap-1"
