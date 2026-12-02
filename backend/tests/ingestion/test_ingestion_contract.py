"""阶段 10-1 摄取层契约 TDD 测试（RED 先行）。

对应 STAGE10_INGESTION_CONTRACT v1 验收项（自动化子集）：
  验收 1  chapters.content_hash 保存后更新
  验收 2  未改章节重复保存不产生新任务
  验收 3  错别字级修改（hash 变化）不触发 LLM 摄取
  验收 4  语义级修改产生任务且完成，产出进 proposals
  验收 5  新增章节只分析新章
  验收 8  章节原文永不被 AI 修改
  验收 9  重复保存不重复提取
  验收 10 并发不重复写入

P0 原则：章节原文唯一事实源；AI 提取不得修改 chapters 表内容。
"""

import asyncio
import hashlib
import json
import os
import tempfile

import aiosqlite
import pytest
import pytest_asyncio
from fastapi import BackgroundTasks

# 待实现目标（RED：当前不存在，import 即失败）
from app.services.world_incremental_extractor import (
    classify_content_change,
    compute_content_hash,
)

# ---------- 测试库（临时文件，独立于真实 app.db） ----------

DDL = """
CREATE TABLE IF NOT EXISTS novels (
    id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '',
    word_count INTEGER DEFAULT 0, status TEXT DEFAULT 'draft',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS chapters (
    id TEXT PRIMARY KEY, novel_id TEXT NOT NULL, title TEXT NOT NULL,
    content TEXT DEFAULT '', chapter_number INTEGER NOT NULL,
    word_count INTEGER DEFAULT 0, status TEXT DEFAULT 'draft',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    content_hash TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS world_extraction_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL, chapter_id INTEGER,
    content_hash TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'incremental',
    status TEXT NOT NULL DEFAULT 'pending',
    progress REAL DEFAULT 0,
    result_summary_json TEXT DEFAULT '{}',
    error_message TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(novel_id, chapter_id, content_hash)
);
CREATE TABLE IF NOT EXISTS world_entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL, entity_type TEXT NOT NULL DEFAULT 'concept',
    name TEXT NOT NULL, canonical_name TEXT DEFAULT '',
    aliases TEXT DEFAULT '[]', summary TEXT DEFAULT '',
    description TEXT DEFAULT '', properties TEXT DEFAULT '{}',
    image_url TEXT DEFAULT '', map_layer_id INTEGER, map_x REAL, map_y REAL,
    importance INTEGER DEFAULT 3, confidence REAL DEFAULT 1.0,
    provenance TEXT DEFAULT 'manual',
    source_chapters TEXT DEFAULT '[]', last_seen_chapter INTEGER,
    entity_status TEXT DEFAULT 'active',
    auto_extracted BOOLEAN DEFAULT 1, user_confirmed BOOLEAN DEFAULT 0,
    locked_by_user BOOLEAN DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(novel_id, name, entity_status)
);
CREATE TABLE IF NOT EXISTS world_relationships (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL, source_id INTEGER NOT NULL,
    target_id INTEGER NOT NULL, relation_type TEXT NOT NULL DEFAULT 'related',
    predicate TEXT DEFAULT '', label TEXT DEFAULT '',
    weight REAL DEFAULT 1.0, polarity TEXT DEFAULT 'neutral',
    description TEXT DEFAULT '', confidence REAL DEFAULT 1.0,
    provenance TEXT DEFAULT 'manual', user_confirmed BOOLEAN DEFAULT 0,
    status TEXT DEFAULT 'active', valid_from_chapter INTEGER,
    valid_to_chapter INTEGER, auto_extracted BOOLEAN DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS world_relation_evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    relationship_id INTEGER NOT NULL, chapter_id INTEGER,
    chapter_no INTEGER, quote TEXT DEFAULT '', paragraph_index INTEGER,
    char_start INTEGER, char_end INTEGER,
    extraction_note TEXT DEFAULT '', confidence REAL DEFAULT 1.0
);
CREATE TABLE IF NOT EXISTS world_change_proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL, chapter_id INTEGER,
    proposal_type TEXT NOT NULL, payload_json TEXT NOT NULL,
    confidence REAL DEFAULT 0.0, status TEXT DEFAULT 'pending',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    reviewed_at TIMESTAMP, reviewed_by TEXT DEFAULT ''
);
"""


@pytest_asyncio.fixture
async def db_path():
    """临时 SQLite 文件库（模拟迁移后含 content_hash 列的 chapters，WAL 同生产）。"""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    conn = await aiosqlite.connect(path)
    await conn.execute("PRAGMA journal_mode=WAL")
    await conn.executescript(DDL)
    await conn.commit()
    await conn.close()
    yield path
    try:
        os.remove(path)
    except OSError:
        pass


@pytest_asyncio.fixture
async def patch_db(db_path, monkeypatch):
    """将摄取链路的库连接全部指向测试库（路由/提取器/知识层写入）。"""
    async def _conn():
        conn = await aiosqlite.connect(db_path)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA busy_timeout=30000")
        return conn

    # 模块级绑定（extractor/world_engine/知识层净化链 import 时绑定）
    monkeypatch.setattr("app.services.world_incremental_extractor.get_standalone_db", _conn)
    monkeypatch.setattr("app.services.world_engine.get_standalone_db", _conn)
    monkeypatch.setattr("app.services.entity_normalizer.get_standalone_db", _conn)
    monkeypatch.setattr("app.services.hallucination_filter.get_standalone_db", _conn)
    # 源模块（novel.py get_db 内部动态 import，运行时解析）
    monkeypatch.setattr("app.core.database.get_standalone_db", _conn)

    # FTS 索引指向真实库，测试中降级为 no-op（防止污染真实 app.db）
    class _NoopFTS:
        async def ensure_index(self, novel_id):
            return None

    monkeypatch.setattr("app.services.fts5_search.fts_engine", _NoopFTS())
    return db_path


async def _exec(db_path, sql, *params):
    conn = await aiosqlite.connect(db_path)
    try:
        await conn.execute(sql, params)
        await conn.commit()
    finally:
        await conn.close()


async def _query(db_path, sql, *params):
    conn = await aiosqlite.connect(db_path)
    conn.row_factory = aiosqlite.Row
    try:
        cur = await conn.execute(sql, params)
        rows = await cur.fetchall()
        return [dict(r) for r in rows]
    finally:
        await conn.close()


async def _seed_novel(db_path, novel_id="10001", title="测试小说"):
    await _exec(db_path, "INSERT INTO novels (id, title) VALUES (?, ?)", novel_id, title)


async def _seed_chapter(db_path, novel_id, chapter_id, content, chapter_number=1, title="第一章"):
    await _exec(
        db_path,
        "INSERT INTO chapters (id, novel_id, title, content, chapter_number) VALUES (?,?,?,?,?)",
        chapter_id, novel_id, title, content, chapter_number,
    )


async def _wait_job_completed(db_path, job_id, tries=40):
    """轮询等待后台摄取任务完成（防 Windows 文件锁 + 确定性断言）。"""
    for _ in range(tries):
        rows = await _query(db_path, "SELECT status FROM world_extraction_jobs WHERE id=?", job_id)
        if rows and rows[0]["status"] == "completed":
            return True
        await asyncio.sleep(0.1)
    return False


def _call_update_chapter(db_path, novel_id, chapter_id, content, title=None):
    from app.api.novel import update_chapter, UpdateChapterRequest

    payload = {"content": content}
    if title:
        payload["title"] = title
    return update_chapter(novel_id, chapter_id, UpdateChapterRequest(**payload), BackgroundTasks())


def _call_create_chapter(db_path, novel_id, content, title="第一章", chapter_number=1):
    from app.api.novel import create_chapter, CreateChapterRequest

    return create_chapter(novel_id, CreateChapterRequest(title=title, content=content, chapter_number=chapter_number))


# ========== 1. 变化分级分类器（0-token 确定性判定） ==========

class TestChangeClassifier:
    def test_same_text_is_unchanged(self):
        text = "林渊握紧长剑，走向大殿。"
        assert classify_content_change(text, text) == "unchanged"

    def test_single_char_typo_is_textual(self):
        old = "林渊握紧长剑，走向大殿。"
        new = "林渊握紧短剑，走向大殿。"
        assert classify_content_change(old, new) == "textual"

    def test_punctuation_only_is_textual(self):
        old = "林渊握紧长剑，走向大殿"
        new = "林渊握紧长剑，走向大殿。"
        assert classify_content_change(old, new) == "textual"

    def test_two_char_change_is_textual(self):
        old = "林渊握紧长剑，走向大殿。"
        new = "林渊握紧长枪，走向大殿。"
        assert classify_content_change(old, new) == "textual"

    def test_new_semantic_sentence_is_semantic(self):
        old = "林渊握紧长剑，走向大殿。"
        new = "林渊握紧长剑，走向大殿。林渊拔剑刺向师尊！"
        assert classify_content_change(old, new) == "semantic"

    def test_whitespace_only_is_textual(self):
        old = "林渊握紧长剑。\n\n"
        new = "林渊握紧长剑。\n\n\n"
        assert classify_content_change(old, new) == "textual"


# ========== 2. content_hash 计算 ==========

class TestContentHash:
    def test_hash_is_sha256_prefix_16(self):
        text = "林渊拔剑刺向师尊"
        expected = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        assert compute_content_hash(text) == expected

    def test_hash_changes_with_content(self):
        assert compute_content_hash("内容A") != compute_content_hash("内容B")


# ========== 3. 保存链路门控（验收 1/2/3/4/5/8/9） ==========

class TestSaveIngestionGate:
    @pytest.mark.asyncio
    async def test_save_writes_content_hash(self, db_path, patch_db):
        """验收 1：保存后 chapters.content_hash 更新为 sha256 前 16 位。"""
        await _seed_novel(db_path)
        await _seed_chapter(db_path, "10001", "1001", "旧内容")
        await _call_update_chapter(db_path, "10001", "1001", "林渊握紧长剑。")

        rows = await _query(db_path, "SELECT content_hash FROM chapters WHERE id='1001'")
        assert rows
        assert rows[0]["content_hash"] == compute_content_hash("林渊握紧长剑。")

    @pytest.mark.asyncio
    async def test_same_content_three_saves_single_job(self, db_path, patch_db):
        """验收 2/9：同一内容连存 3 次 → world_extraction_jobs 仅 1 条。"""
        await _seed_novel(db_path)
        await _seed_chapter(db_path, "10001", "1001", "")
        content = "林渊握紧长剑，走向大殿。"
        for _ in range(3):
            await _call_update_chapter(db_path, "10001", "1001", content)

        rows = await _query(db_path, "SELECT COUNT(*) AS c, MIN(id) AS jid FROM world_extraction_jobs")
        assert rows[0]["c"] == 1
        assert await _wait_job_completed(db_path, rows[0]["jid"])

    @pytest.mark.asyncio
    async def test_typo_change_creates_no_new_job(self, db_path, patch_db):
        """验收 3：改 1 字（错别字级）→ 不产生新任务。"""
        await _seed_novel(db_path)
        await _seed_chapter(db_path, "10001", "1001", "")
        await _call_update_chapter(db_path, "10001", "1001", "林渊握紧长剑，走向大殿。")
        # 等首次提取完成后（镜像真实用户节奏）再保存错别字版本
        rows = await _query(db_path, "SELECT id FROM world_extraction_jobs")
        assert await _wait_job_completed(db_path, rows[0]["id"])
        await _call_update_chapter(db_path, "10001", "1001", "林渊握紧短剑，走向大殿。")

        rows = await _query(db_path, "SELECT COUNT(*) AS c, MIN(id) AS jid FROM world_extraction_jobs")
        assert rows[0]["c"] == 1  # 仅首次语义级保存产生 1 条，错别字级不新增
        assert await _wait_job_completed(db_path, rows[0]["jid"])

    @pytest.mark.asyncio
    async def test_semantic_change_creates_job_and_completes(self, db_path, patch_db):
        """验收 4：语义级修改产生任务，且 0-token 规则层完成后 status=completed。"""
        await _seed_novel(db_path)
        await _seed_chapter(db_path, "10001", "1001", "林渊握紧长剑，走向大殿。")
        await _call_update_chapter(db_path, "10001", "1001", "林渊握紧长剑，走向大殿。林渊拔剑刺向师尊！")

        rows = await _query(db_path, "SELECT * FROM world_extraction_jobs WHERE chapter_id=1001")
        assert len(rows) == 1
        job = rows[0]
        assert job["status"] in ("running", "completed")  # 已入队并执行

        # 等待后台规则层完成
        for _ in range(20):
            rows = await _query(db_path, "SELECT status, result_summary_json FROM world_extraction_jobs WHERE id=?", job["id"])
            if rows and rows[0]["status"] == "completed":
                break
            await asyncio.sleep(0.1)
        assert rows[0]["status"] == "completed"
        summary = json.loads(rows[0]["result_summary_json"])
        assert "entities_found" in summary and "relations_found" in summary

    @pytest.mark.asyncio
    async def test_new_chapter_creates_job_only_for_that_chapter(self, db_path, patch_db):
        """验收 5：新增章节只产生该章任务。"""
        await _seed_novel(db_path)
        await _seed_chapter(db_path, "10001", "1001", "第一章内容", chapter_number=1)
        await _call_update_chapter(db_path, "10001", "1001", "第一章内容。林渊出现。")

        await _call_create_chapter(db_path, "10001", "第二章内容。萧炎登场。", title="第二章", chapter_number=2)

        rows = await _query(db_path, "SELECT chapter_id, COUNT(*) AS c FROM world_extraction_jobs GROUP BY chapter_id")
        assert len(rows) == 2  # 每章各 1 条
        for r in rows:
            assert r["c"] == 1

    @pytest.mark.asyncio
    async def test_template_suffix_chapter_id_saves_and_extracts(self, db_path, patch_db):
        """模板章节 id（数字前缀 + _chN 后缀）保存不崩溃，且正常入队提取。"""
        await _seed_novel(db_path)
        await _seed_chapter(db_path, "10001", "1001_ch1", "", chapter_number=1)
        await _call_update_chapter(db_path, "10001", "1001_ch1", "林渊握紧长剑，走向青云山。")

        rows = await _query(db_path, "SELECT COUNT(*) AS c, MIN(id) AS jid FROM world_extraction_jobs")
        assert rows[0]["c"] == 1
        assert await _wait_job_completed(db_path, rows[0]["jid"])
        ch = await _query(db_path, "SELECT content_hash FROM chapters WHERE id='1001_ch1'")
        assert ch[0]["content_hash"] == compute_content_hash("林渊握紧长剑，走向青云山。")

    @pytest.mark.asyncio
    async def test_original_content_never_modified(self, db_path, patch_db):
        """验收 8：保存后原文逐字节不变（摄取链路无写 chapters 路径）。"""
        await _seed_novel(db_path)
        await _seed_chapter(db_path, "10001", "1001", "旧内容")
        content = "林渊拔剑刺向师尊！" * 10  # 触发语义级提取
        await _call_update_chapter(db_path, "10001", "1001", content)
        await asyncio.sleep(1.0)  # 等后台提取完成

        rows = await _query(db_path, "SELECT content FROM chapters WHERE id='1001'")
        assert rows[0]["content"] == content

    @pytest.mark.asyncio
    async def test_concurrent_extract_same_hash_single_job(self, db_path, patch_db):
        """验收 10：并发调用 extract_chapter_incremental（同 hash）→ 不抛异常、仅 1 条任务。"""
        from app.services.world_incremental_extractor import extract_chapter_incremental

        await _seed_novel(db_path)
        content = "林渊拔剑刺向师尊。"
        results = await asyncio.gather(
            extract_chapter_incremental("10001", 1, 1, content),
            extract_chapter_incremental("10001", 1, 1, content),
            return_exceptions=True,
        )
        assert not any(isinstance(r, Exception) for r in results), results

        rows = await _query(db_path, "SELECT COUNT(*) AS c FROM world_extraction_jobs")
        assert rows[0]["c"] == 1

    @pytest.mark.asyncio
    async def test_extract_incremental_skips_same_hash(self, db_path, patch_db):
        """同 hash 任务已 completed → 再次调用返回 skipped。"""
        from app.services.world_incremental_extractor import extract_chapter_incremental

        await _seed_novel(db_path)
        content = "林渊握紧长剑。"
        first = await extract_chapter_incremental("10001", 1, 1, content)
        for _ in range(20):
            rows = await _query(db_path, "SELECT status FROM world_extraction_jobs WHERE id=?", first["job_id"])
            if rows and rows[0]["status"] == "completed":
                break
            await asyncio.sleep(0.1)

        second = await extract_chapter_incremental("10001", 1, 1, content)
        assert second["skipped"] is True
