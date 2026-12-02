"""学习来源库（/api/learning/sources）回归守卫。

全程免费：不碰开发库（tmp_path 里的临时 sqlite）、不调 LLM。

守的是 2026-10-03 实测到的四条断链，它们当时是叠在一起才让「学习来源导入」
在界面上根本不存在的：
1. 路由没挂进 app —— 前端打过去拿到 404；
2. 列表接口把 `db.row_factory` 覆盖成 None，取回的是 tuple，`dict(row)` 当场抛。
   空表时 rows=[] 走不到那一行，**这条只有导进第一条数据才会炸**，所以建好那一刻看着是绿的；
3. 列表 SELECT 把整篇 content 全量拉出来再截 200 字预览——limit 300 × 单文件 2MB 会一次搬 600MB；
4. 上传/删除的失败原因前端只读 `detail`，而 HTTPException 会被全局异常处理器
   改写成 `{success:false, msg:'…'}`，于是所有拒绝都显示成一句没有信息的「导入失败」。
"""
import re
from pathlib import Path

import aiosqlite
import pytest

from app.api.learning_sources import (
    SourceCreate,
    SourceUpdate,
    create_source,
    delete_source,
    get_source,
    list_sources,
    router,
    update_source,
    upload_source,
)
from app.core.database import _init_review_cards

MAIN_PY = Path(__file__).resolve().parents[1] / "app" / "main.py"


class FakeUpload:
    """upload_source 只用 .read() 和 .filename，按最小契约造一个替身。"""

    def __init__(self, filename: str, payload: bytes):
        self.filename = filename
        self._payload = payload

    async def read(self) -> bytes:
        return self._payload


@pytest.fixture()
async def ls_db(tmp_path, monkeypatch):
    """临时库里跑真实的自愈建表函数，再把 get_standalone_db 指过去。"""
    db_file = tmp_path / "app.db"

    seed = await aiosqlite.connect(str(db_file))
    seed.row_factory = aiosqlite.Row
    await _init_review_cards(seed)  # learning_sources 的 DDL 就在这个函数里
    await seed.commit()
    await seed.close()

    async def fake(name: str = "app"):
        db = await aiosqlite.connect(str(db_file))
        db.row_factory = aiosqlite.Row  # 与真 get_standalone_db 同一契约
        return db

    monkeypatch.setattr("app.core.database.get_standalone_db", fake)
    return db_file


# ---------- 1. 挂载与路径形状 ----------

def test_router_declares_expected_paths():
    paths = {r.path for r in router.routes}
    assert "/api/learning/sources" in paths
    assert "/api/learning/sources/upload" in paths
    assert "/api/learning/sources/{source_id}" in paths
    # 前端 client 的 baseURL 已经是 /api，后端这里再套一层就会变成 /api/api/...
    assert not any(p.startswith("/api/api/") for p in paths)


def test_router_is_mounted_in_main():
    """当年漏挂 include_router 时，所有请求都只拿到 404，且没有任何一处会报错。"""
    src = MAIN_PY.read_text(encoding="utf-8")
    assert "from app.api.learning_sources import router as learning_sources_router" in src
    assert "app.include_router(learning_sources_router)" in src


# ---------- 2/3. 非空表必须列得出来，且列表不许回全文 ----------

async def test_list_works_on_non_empty_table(ls_db):
    """负控制靶心：把 list_sources 的 row_factory 改回 None，本条必红。"""
    for i in range(2):
        await create_source(SourceCreate(
            title=f"矛盾论第{i}篇", author="测试", category="classic",
            content=f"正文{i}" + "啊" * 300,
        ))
    out = await list_sources()
    items = out["data"]["items"]
    assert out["data"]["total"] == 2, "非空表列不出来"
    assert {i["title"] for i in items} == {"矛盾论第0篇", "矛盾论第1篇"}
    for it in items:
        assert "content" not in it, "列表不许把整篇原文搬给前端"
        assert len(it["content_preview"]) == 200
        assert it["char_count"] == len("正文0") + 300


async def test_list_row_factory_not_downgraded_in_source():
    """类级守卫：任何 API 模块都不该把 row_factory 覆盖回 tuple 形状。"""
    api_dir = MAIN_PY.parent / "api"
    hits = []
    for f in api_dir.rglob("*.py"):
        text = f.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r"row_factory\s*=\s*(?!aiosqlite\.Row|sqlite3\.Row)(\S+)", text):
            hits.append(f"{f.name}: row_factory = {m.group(1)}")
    assert not hits, "这些位置把行工厂改掉了，dict(row) 会当场炸：" + "；".join(hits)


# ---------- 正文清洗 ----------

async def test_paste_content_is_cleaned_and_counted(ls_db):
    out = await create_source(SourceCreate(
        title="实践论", author="", category="classic",
        content="﻿第一段\r\n第二段\x07带控制字符\n\n第三段",
    ))
    detail = await get_source(out["data"]["id"])
    content = detail["data"]["content"]
    assert content == "第一段\n第二段带控制字符\n\n第三段"
    assert detail["data"]["char_count"] == len(content)
    assert out["data"]["char_count"] == len(content)


async def test_empty_after_cleaning_is_rejected(ls_db):
    """负控制：全是空白/BOM 的正文必须挡住，否则库里多一条 0 字来源。"""
    with pytest.raises(Exception) as ei:
        await create_source(SourceCreate(title="空", content="  \r\n\t "))
    assert "正文为空" in str(ei.value)


# ---------- 上传 ----------

async def test_upload_accepts_txt_and_drops_extension(ls_db):
    out = await upload_source(FakeUpload("反对党八股.txt", "空话连篇，言之无物。".encode("utf-8")), "theory")
    assert out["data"]["title"] == "反对党八股"
    detail = await get_source(out["data"]["id"])
    assert detail["data"]["content"] == "空话连篇，言之无物。"
    assert detail["data"]["source_type"] == "file"


async def test_upload_falls_back_to_gbk(ls_db):
    out = await upload_source(FakeUpload("在延安文艺座谈会上的讲话.txt", "文艺要为工农兵服务。".encode("gb18030")), "theory")
    detail = await get_source(out["data"]["id"])
    assert "工农兵" in detail["data"]["content"]


async def test_upload_rejects_wrong_extension(ls_db):
    """负控制：.docx 不是纯文本，不能当 .txt 蒙混入库。"""
    with pytest.raises(Exception) as ei:
        await upload_source(FakeUpload("某书.docx", b"binary-ish"), "classic")
    assert "仅支持" in str(ei.value)


async def test_upload_rejects_oversize(ls_db):
    """负控制：2MB 上限必须真拦（否则一本大部头能把库撑爆）。"""
    payload = "啊".encode("utf-8") * (2 * 1024 * 1024 + 10)
    with pytest.raises(Exception) as ei:
        await upload_source(FakeUpload("超长.txt", payload), "classic")
    assert "2MB" in str(ei.value)


# ---------- 更新与删除 ----------

async def test_update_recounts_chars(ls_db):
    out = await create_source(SourceCreate(title="关心群众生活", content="原文", category="other"))
    sid = out["data"]["id"]
    await update_source(sid, SourceUpdate(content="大目标要落到具体生活上" * 2))
    detail = await get_source(sid)
    assert detail["data"]["char_count"] == len("大目标要落到具体生活上" * 2)


async def test_delete_is_soft_and_disappears_from_list(ls_db):
    out = await create_source(SourceCreate(title="关于领导方法", content="集中起来，坚持下去。"))
    sid = out["data"]["id"]
    await delete_source(sid)
    listed = await list_sources()
    assert sid not in {i["id"] for i in listed["data"]["items"]}
    with pytest.raises(Exception) as ei:
        await get_source(sid)
    assert "不存在" in str(ei.value)
    async with aiosqlite.connect(str(ls_db)) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT deleted_at FROM learning_sources WHERE id = ?", (sid,)) as cur:
            row = await cur.fetchone()
    assert row is not None and row["deleted_at"], "删除必须是软删，行要留在库里"
