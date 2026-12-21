"""T-258：章节版本（pf_chapter_versions）+ 发布端点。

背景（T-251 e2e 实测）：GET /api/novel/{id}/chapters/{cid}/versions 是 404，两张版本表
（pf_chapter_versions / novel_revisions）都没有 HTTP 端点、也没有写入方，导致「改写→发布」
这条链既看不到版本历史，也没有「已发布」状态。

表取舍：novel_revisions 是**整本小说级**的不可变修订链（BEFORE UPDATE/DELETE 触发器
ABORT 任何改删，migration_creation_pipeline.py:1023-1030），承载不了「已发布」这种可变
状态；本实现只写 pf_chapter_versions（章节级、可更新）。

做法：临时库 + monkeypatch get_db，直接调端点函数（不启服务、不碰生产 app.db）。
测试库刻意用**旧表结构**（pf_chapter_versions 无 chapter_id/source/word_count/published 列，
chapters 无 published_at/published_version 列），顺带证明幂等迁移真的把旧库补起来了。
"""
from __future__ import annotations

import logging
import sqlite3
from types import SimpleNamespace

import aiosqlite
import pytest
from fastapi import BackgroundTasks, HTTPException

from app.api import creative as creative_api
from app.api import novel as novel_api
from app.api.novel import UpdateChapterRequest, update_chapter
from app.services import chapter_versions
from app.services.knowledge_engine import calculate_notepad_length

NOVEL_ID = "novel-t258"
CHAPTER_ID = "chapter-t258-1"
PHRASE = "沉默了几秒"
REPLACEMENTS = ["顿了顿", "沉默了一下", "停了片刻"]

# 旧库结构：与真实历史库一致（pf_chapter_versions 只有 id/novel_id/chapter_no/version_no/content/created_at）
LEGACY_DDL = [
    """CREATE TABLE novels (
        id TEXT PRIMARY KEY, title TEXT, description TEXT, genre TEXT, tags TEXT,
        status TEXT, word_count INTEGER, created_at TEXT, updated_at TEXT, author TEXT)""",
    """CREATE TABLE chapters (
        id TEXT PRIMARY KEY, novel_id TEXT, title TEXT, content TEXT, chapter_number INTEGER,
        word_count INTEGER, status TEXT, created_at TEXT, updated_at TEXT,
        summary TEXT DEFAULT '', content_hash TEXT DEFAULT '')""",
    """CREATE TABLE pf_chapter_versions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT, chapter_no INTEGER,
        version_no INTEGER DEFAULT 1, content TEXT, created_at TEXT)""",
]

OLD_CONTENT = "<p>原正文：他" + PHRASE + "，才开口。</p>"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    path = tmp_path / "app.db"
    con = sqlite3.connect(str(path))
    try:
        for ddl in LEGACY_DDL:
            con.execute(ddl)
        con.execute(
            "INSERT INTO novels (id, title, status, word_count, created_at, updated_at) "
            "VALUES (?, ?, 'draft', 0, '2026-01-01T00:00:00', '2026-01-01T00:00:00')",
            (NOVEL_ID, "测试书"),
        )
        con.execute(
            """INSERT INTO chapters (id, novel_id, title, content, chapter_number, word_count,
                   status, created_at, updated_at, summary, content_hash)
               VALUES (?, ?, '第一章', ?, 1, ?, 'draft', '2026-01-01T00:00:00',
                       '2026-01-01T00:00:00', '', '')""",
            (CHAPTER_ID, NOVEL_ID, OLD_CONTENT, calculate_notepad_length(OLD_CONTENT)),
        )
        con.commit()
    finally:
        con.close()

    async def _get_db():
        db = await aiosqlite.connect(str(path), timeout=30.0, isolation_level=None)
        db.row_factory = aiosqlite.Row
        return db

    monkeypatch.setattr(novel_api, "get_db", _get_db)
    monkeypatch.setattr(chapter_versions, "_open_db", _get_db)
    return SimpleNamespace(path=path, get_db=_get_db)


def _rows(path, sql, args=()):
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute(sql, args)]
    finally:
        con.close()


async def _save_content(env, content: str):
    """走 PUT 章节端点保存正文（与前端自动保存同一条链路）。"""
    res = await update_chapter(
        NOVEL_ID, CHAPTER_ID, UpdateChapterRequest(content=content), BackgroundTasks()
    )
    assert res["code"] == 0
    return res


async def _revise(novel_id, chapter_id, text: str, revision_id: str = "rev-t258"):
    """走 revision/plan → revision/execute 真实改写链路（确定性实现，不需要 LLM）。"""
    from app.api.creative import (
        FindingInput,
        RevisionExecuteRequest,
        RevisionPlanRequest,
        execute_revision,
        plan_revision,
    )

    offset = text.index(PHRASE)
    plan = await plan_revision(
        RevisionPlanRequest(
            text=text,
            findings=[
                FindingInput(
                    source="anti_ai",
                    code="CHEN_MO_JI_MIAO",
                    severity="warning",
                    message="AI 套话：" + PHRASE,
                    evidence=PHRASE,
                    location={"char_start": offset, "char_end": offset + len(PHRASE)},
                )
            ],
        )
    )
    actions = plan["data"]["actions"]
    assert actions, "plan 没产出可执行动作，用例前提坏了"
    executed = await execute_revision(
        RevisionExecuteRequest(
            text=text,
            actions=actions,
            novel_id=novel_id,
            chapter_id=chapter_id,
            revision_id=revision_id,
        )
    )
    revised = executed["data"]["revised_text"]
    assert revised != text and PHRASE not in revised
    return revised


# ---------- a. 改写执行后 ⇒ 版本表新增 1 行，version 递增，word_count 与正文一致 ----------

async def test_a_改写执行后版本表新增一行且字数一致(env):
    revised = await _revise(NOVEL_ID, CHAPTER_ID, "他" + PHRASE + "，才开口。")

    rows = _rows(env.path, "SELECT version_no, content, word_count, source, revision_id "
                           "FROM pf_chapter_versions WHERE novel_id=? AND chapter_id=? "
                           "ORDER BY version_no", (NOVEL_ID, CHAPTER_ID))
    assert len(rows) == 1, rows
    assert rows[0]["version_no"] == 1
    assert rows[0]["content"] == revised, "版本行的正文与改写结果不一致"
    assert rows[0]["word_count"] == calculate_notepad_length(revised)
    assert rows[0]["source"] == chapter_versions.SOURCE_REVISION
    assert rows[0]["revision_id"] == "rev-t258"

    # 再改一次 ⇒ version 递增到 2，且正文字数与新版一致
    revised2 = await _revise(NOVEL_ID, CHAPTER_ID, "他" + PHRASE + "，又一次才开口。", "rev-t258-b")
    rows = _rows(env.path, "SELECT version_no, content, word_count FROM pf_chapter_versions "
                           "WHERE novel_id=? AND chapter_id=? ORDER BY version_no",
                 (NOVEL_ID, CHAPTER_ID))
    assert [r["version_no"] for r in rows] == [1, 2]
    assert rows[1]["word_count"] == calculate_notepad_length(revised2)

    # 保存正文（PUT）也留版本，source 区分开
    await _save_content(env, "<p>" + revised + "</p>")
    rows = _rows(env.path, "SELECT version_no, source FROM pf_chapter_versions "
                           "WHERE novel_id=? AND chapter_id=? ORDER BY version_no",
                 (NOVEL_ID, CHAPTER_ID))
    assert [r["version_no"] for r in rows] == [1, 2, 3]
    assert rows[2]["source"] == chapter_versions.SOURCE_MANUAL


# ---------- b. GET versions ⇒ 按 version 倒序，且不含正文全文 ----------

async def test_b_版本列表倒序且不含正文(env):
    await _revise(NOVEL_ID, CHAPTER_ID, "甲" + PHRASE + "，说话。", "r1")
    await _revise(NOVEL_ID, CHAPTER_ID, "乙" + PHRASE + "，又说话。", "r2")

    res = await novel_api.list_chapter_versions(NOVEL_ID, CHAPTER_ID)
    items = res["data"]
    assert [i["version"] for i in items] == [2, 1], "列表没有按 version 倒序"
    for item in items:
        assert set(item.keys()) == {"version", "created_at", "word_count", "source", "published"}, item
        assert "content" not in item and "正文" not in str(item.get("source", ""))
    assert items[0]["created_at"], "created_at 为空"
    assert items[0]["word_count"] > 0
    assert all(i["published"] is False for i in items)


# ---------- c. GET versions/{v} ⇒ 正文与写入时逐字节一致 ----------

async def test_c_单版正文逐字节一致(env):
    revised = await _revise(NOVEL_ID, CHAPTER_ID, "他" + PHRASE + "，把茶喝完。")
    res = await novel_api.get_chapter_version(NOVEL_ID, CHAPTER_ID, 1)
    assert res["data"]["content"] == revised, (
        "回读正文与写入时不一致：写入 " + str(len(revised)) + " 字符，回读 "
        + str(len(res["data"]["content"])) + " 字符"
    )
    assert res["data"]["version"] == 1
    assert res["data"]["word_count"] == calculate_notepad_length(revised)


# ---------- d. POST publish ⇒ published_at 非空、published_version=指定版、列表该版 published=true ----------

async def test_d_发布后状态正确(env):
    await _revise(NOVEL_ID, CHAPTER_ID, "一" + PHRASE + "，说话。", "r1")
    await _revise(NOVEL_ID, CHAPTER_ID, "二" + PHRASE + "，说话。", "r2")

    res = await novel_api.publish_chapter_version(
        NOVEL_ID, CHAPTER_ID, novel_api.PublishChapterRequest(version=1)
    )
    data = res["data"]
    assert data["published_version"] == 1
    assert data["published_at"], "published_at 为空"

    items = (await novel_api.list_chapter_versions(NOVEL_ID, CHAPTER_ID))["data"]
    by_version = {i["version"]: i for i in items}
    assert by_version[1]["published"] is True
    assert by_version[2]["published"] is False, "同一章只能有一个已发布版本"

    # 章节读接口也带发布状态（前端据此渲染「已发布」）
    chapter = await novel_api.get_single_chapter(NOVEL_ID, CHAPTER_ID)
    assert chapter["data"]["published_version"] == 1
    assert chapter["data"]["published_at"]

    # 改发 v2 ⇒ v1 取消标记
    await novel_api.publish_chapter_version(
        NOVEL_ID, CHAPTER_ID, novel_api.PublishChapterRequest(version=2)
    )
    items = (await novel_api.list_chapter_versions(NOVEL_ID, CHAPTER_ID))["data"]
    by_version = {i["version"]: i for i in items}
    assert by_version[1]["published"] is False and by_version[2]["published"] is True

    # body 省略 version ⇒ 发布最新一版
    await novel_api.publish_chapter_version(NOVEL_ID, CHAPTER_ID, None)
    chapter = await novel_api.get_single_chapter(NOVEL_ID, CHAPTER_ID)
    assert chapter["data"]["published_version"] == 2


# ---------- e. 发布不存在的版本 ⇒ 404 + 中性文案 ----------

async def test_e_发布不存在版本返回404且文案中性(env):
    await _revise(NOVEL_ID, CHAPTER_ID, "他" + PHRASE + "，说话。", "r1")

    for call in (
        lambda: novel_api.publish_chapter_version(
            NOVEL_ID, CHAPTER_ID, novel_api.PublishChapterRequest(version=99)
        ),
        lambda: novel_api.get_chapter_version(NOVEL_ID, CHAPTER_ID, 99),
    ):
        with pytest.raises(HTTPException) as excinfo:
            await call()
        err = excinfo.value
        assert err.status_code == 404, err.status_code
        detail = str(err.detail)
        assert detail == "版本不存在", detail
        for leak in ("sqlite", "Traceback", "SELECT", "pf_chapter_versions", "500", "None"):
            assert leak not in detail, f"错误文案回显了内部信息: {leak} in {detail}"

    # 章节不存在 ⇒ 404（不是 500）
    with pytest.raises(HTTPException) as excinfo:
        await novel_api.list_chapter_versions(NOVEL_ID, "no-such-chapter")
    assert excinfo.value.status_code == 404
    assert str(excinfo.value.detail) == "章节不存在"


# ---------- f. 版本写入失败（桩异常）⇒ 正文保存仍成功，且日志有 ERROR ----------

async def test_f_版本写入失败不阻断正文保存(env, monkeypatch, caplog):
    async def _boom(*args, **kwargs):
        raise RuntimeError("桩异常：版本表写不进去")

    monkeypatch.setattr(chapter_versions, "append_version", _boom)
    caplog.set_level(logging.ERROR)

    new_content = "<p>新正文：版本表坏了也要存下来。</p>"
    res = await _save_content(env, new_content)

    assert res["data"]["id"] == CHAPTER_ID
    stored = _rows(env.path, "SELECT content FROM chapters WHERE id=?", (CHAPTER_ID,))
    assert stored[0]["content"] == new_content, "版本写入失败把正文保存也带崩了"
    errors = [r for r in caplog.records if r.levelno == logging.ERROR and "[版本]" in r.getMessage()]
    assert errors, "版本写入失败没有记 ERROR 日志：" + str([r.getMessage() for r in caplog.records])
    assert "桩异常" in errors[0].getMessage()


# ---------- g. 表结构：幂等迁移（ALTER TABLE ... ADD COLUMN 带存在性检查） ----------

async def test_g_旧库幂等加列且不动既有数据(env):
    con = sqlite3.connect(str(env.path))
    try:
        con.execute(
            "INSERT INTO pf_chapter_versions (novel_id, chapter_no, version_no, content, created_at) "
            "VALUES (?, 1, 1, '老版本正文', '2026-01-01T00:00:00')",
            (NOVEL_ID,),
        )
        con.commit()
        before = {r[1] for r in con.execute("PRAGMA table_info(pf_chapter_versions)")}
        before_chapters = {r[1] for r in con.execute("PRAGMA table_info(chapters)")}
    finally:
        con.close()
    assert "chapter_id" not in before, "测试前提坏了：旧表不该有 chapter_id"

    db = await env.get_db()
    try:
        await chapter_versions.ensure_schema(db)
        # 幂等：再来两遍不应报错、也不应重复加列
        await chapter_versions.ensure_schema(db)
        await chapter_versions.ensure_schema(db)
    finally:
        await db.close()

    con = sqlite3.connect(str(env.path))
    try:
        after = [r[1] for r in con.execute("PRAGMA table_info(pf_chapter_versions)")]
        after_chapters = [r[1] for r in con.execute("PRAGMA table_info(chapters)")]
        legacy = con.execute("SELECT content, version_no FROM pf_chapter_versions "
                             "WHERE novel_id=?", (NOVEL_ID,)).fetchall()
    finally:
        con.close()

    for col in ("chapter_id", "source", "revision_id", "word_count", "published", "published_at"):
        assert col in after, f"pf_chapter_versions 缺列 {col}"
    assert after.count("chapter_id") == 1, "重复加列了"
    for col in ("published_at", "published_version"):
        assert col in after_chapters, f"chapters 缺列 {col}"
    assert before_chapters.issubset(set(after_chapters)), "迁移动了既有列"
    assert legacy == [("老版本正文", 1)], "迁移把老数据弄丢了"

    # 迁移后老行由于 chapter_id 默认为空，不会挤进章节版本列表
    assert (await novel_api.list_chapter_versions(NOVEL_ID, CHAPTER_ID))["data"] == []


# ---------- h. 路由真的注册上了（import app.main 的产物） ----------

def test_h_路由已注册且app可导入():
    # FastAPI 0.137 的 include_router 只往 app.routes 挂一个 _IncludedRouter 节点，
    # 因此这里查 openapi 的展开路径（这才是前端/e2e 真正请求的那套路径）。
    from app.main import app

    paths = app.openapi()["paths"]
    list_path = "/api/novel/{novel_id}/chapters/{chapter_id}/versions"
    detail_path = "/api/novel/{novel_id}/chapters/{chapter_id}/versions/{version}"
    publish_path = "/api/novel/{novel_id}/chapters/{chapter_id}/publish"
    for path in (list_path, detail_path, publish_path):
        assert path in paths, "路由没注册上：" + path
    assert "get" in paths[list_path]
    assert "get" in paths[detail_path]
    assert "post" in paths[publish_path]


# ---------- 反向验证：去掉版本写入 ⇒ a 必须红 ----------

async def test_反向验证_版本写入开关关掉后a会红(env, monkeypatch):
    """证明 a 不是空转：把 append_version 变成什么都不做，版本表必然 0 行。"""

    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(chapter_versions, "append_version", _noop)
    await _revise(NOVEL_ID, CHAPTER_ID, "他" + PHRASE + "，才开口。")

    rows = _rows(env.path, "SELECT version_no FROM pf_chapter_versions WHERE novel_id=?",
                 (NOVEL_ID,))
    assert rows == [], "写入被关掉后版本表仍新增了行 ⇒ a 是空转的"
    # a 的断言在这样的库上必然失败：没有版本行
    assert len(rows) != 1

# ---------- i. HTTP 形态（TestClient + 只挂 novel 路由，不跑整机启动事件） ----------

async def test_i_http形状与状态码(env):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    # 版本必须先存在，才能测「读得到 / 发布得了」
    for text in ("第一版正文" + PHRASE, "第二版正文" + PHRASE):
        db = await env.get_db()
        try:
            await chapter_versions.append_version(
                db, novel_id=NOVEL_ID, chapter_id=CHAPTER_ID, content=text,
                source=chapter_versions.SOURCE_REVISION,
            )
        finally:
            await db.close()

    api = FastAPI()
    api.include_router(novel_api.router, prefix="/api")
    client = TestClient(api)
    base = f"/api/novel/{NOVEL_ID}/chapters/{CHAPTER_ID}"

    listed = client.get(base + "/versions")
    assert listed.status_code == 200, listed.text
    items = listed.json()["data"]
    assert [i["version"] for i in items] == [2, 1]
    assert "content" not in items[0]

    one = client.get(base + "/versions/2")
    assert one.status_code == 200
    assert one.json()["data"]["content"] == "第二版正文" + PHRASE

    published = client.post(base + "/publish", json={"version": 1})
    assert published.status_code == 200, published.text
    body = published.json()["data"]
    assert body["published_version"] == 1 and body["published_at"]
    assert {i["version"]: i["published"] for i in client.get(base + "/versions").json()["data"]} == {
        1: True, 2: False,
    }

    missing = client.post(base + "/publish", json={"version": 99})
    assert missing.status_code == 404
    assert missing.json()["detail"] == "版本不存在"

    # body 省略 ⇒ 发布最新一版
    latest = client.post(base + "/publish")
    assert latest.status_code == 200
    assert latest.json()["data"]["published_version"] == 2

    unknown_chapter = client.get(f"/api/novel/{NOVEL_ID}/chapters/nope/versions")
    assert unknown_chapter.status_code == 404


@pytest.mark.asyncio
async def test_chapter_manual_snapshot_and_rollback(env):
    """测试手动创建快照与单章回滚闭环：
    1. 手动创建快照并沉淀 note
    2. 正文修改后创建新版本
    3. 调用 rollback 端点回滚至快照版本
    4. 验证 chapters.content 正确复原，且生成新的 rollback 标记快照
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    api = FastAPI()
    api.include_router(novel_api.router, prefix="/api")
    client = TestClient(api)
    base = f"/api/novel/{NOVEL_ID}/chapters/{CHAPTER_ID}"

    # 1. 手动创建快照
    snap_resp = client.post(base + "/snapshots", json={"note": "修改前的基线快照", "content": "快照基线正文内容"})
    assert snap_resp.status_code == 200, snap_resp.text
    snap_v = snap_resp.json()["data"]["version"]
    assert snap_v >= 1

    # 2. 查版本列表，确认包含该快照
    versions_resp = client.get(base + "/versions")
    assert versions_resp.status_code == 200
    versions = versions_resp.json()["data"]
    assert any(v["version"] == snap_v for v in versions)

    # 3. 模拟正文被修改破坏
    db = await env.get_db()
    try:
        await db.execute("UPDATE chapters SET content='被修改破坏的正文' WHERE id=?", (CHAPTER_ID,))
        await db.commit()
    finally:
        await db.close()

    # 4. 回滚至 snap_v
    rollback_resp = client.post(base + "/rollback", json={"version": snap_v})
    assert rollback_resp.status_code == 200, rollback_resp.text
    rb_data = rollback_resp.json()["data"]
    assert rb_data["content"] == "快照基线正文内容"

    # 5. 验证 chapters 表内容被物理恢复
    ch_resp = client.get(base)
    assert ch_resp.status_code == 200
    assert ch_resp.json()["data"]["content"] == "快照基线正文内容"

    # 6. 回滚不存在的版本报 404
    bad_rollback = client.post(base + "/rollback", json={"version": 99999})
    assert bad_rollback.status_code == 404


# ---------- P0-1 空章定稿后端拦截 ----------

async def test_p01_空版本定稿返回422且不落发布标记(env):
    db = await env.get_db()
    try:
        v_empty = await chapter_versions.append_version(
            db, novel_id=NOVEL_ID, chapter_id=CHAPTER_ID, content="<p></p>"
        )
    finally:
        await db.close()
    assert v_empty == 1
    # 指定空版定稿 ⇒ 422
    with pytest.raises(HTTPException) as excinfo:
        await novel_api.publish_chapter_version(
            NOVEL_ID, CHAPTER_ID, novel_api.PublishChapterRequest(version=v_empty)
        )
    assert excinfo.value.status_code == 422
    assert "正文为空" in str(excinfo.value.detail)
    # 省略 version（发布最新版=空版）同样 422
    with pytest.raises(HTTPException) as excinfo:
        await novel_api.publish_chapter_version(NOVEL_ID, CHAPTER_ID, None)
    assert excinfo.value.status_code == 422
    chapter = await novel_api.get_single_chapter(NOVEL_ID, CHAPTER_ID)
    assert not chapter["data"]["published_version"]


async def test_p01_非空版本照常定稿_纯空白也算空(env):
    db = await env.get_db()
    try:
        v_text = await chapter_versions.append_version(
            db, novel_id=NOVEL_ID, chapter_id=CHAPTER_ID, content="<p>雾桥夜话正文。</p>"
        )
        v_blank = await chapter_versions.append_version(
            db, novel_id=NOVEL_ID, chapter_id=CHAPTER_ID, content="<p>  &nbsp; </p>"
        )
    finally:
        await db.close()
    with pytest.raises(HTTPException) as excinfo:
        await novel_api.publish_chapter_version(
            NOVEL_ID, CHAPTER_ID, novel_api.PublishChapterRequest(version=v_blank)
        )
    assert excinfo.value.status_code == 422
    res = await novel_api.publish_chapter_version(
        NOVEL_ID, CHAPTER_ID, novel_api.PublishChapterRequest(version=v_text)
    )
    assert res["data"]["published_version"] == v_text
