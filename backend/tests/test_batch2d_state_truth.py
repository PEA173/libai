"""批2D 状态说谎定向测试：封面导出规格真源 / 历史指纹 / 学习流水线失败真值。"""
import asyncio

# 前端注册表 coverPlatformSpecs.ts COVER_PLATFORMS sizes[0]+maxBytes 逐值镜像。
# 改数值必须两处同改，本表锁死后端一侧。
EXPECTED_EXPORT = {
    "qidian": (600, 800, 5 * 1024 * 1024, False),
    "fanqie": (600, 800, 5 * 1024 * 1024, False),
    "qimao": (600, 800, 5 * 1024 * 1024, False),
    "jinjiang": (200, 280, 500 * 1024, False),
    "17k": (188, 270, 40 * 1024, True),
    "zongheng": (210, 280, 100 * 1024, True),
    "feilu": (500, 700, 100 * 1024, True),
}


def test_cover_export_specs_match_frontend_registry():
    from app.data.cover_platform_presets import COVER_EXPORT_SPECS, PLATFORM_GROUPS

    for pid, (w, h, max_bytes, strict) in EXPECTED_EXPORT.items():
        spec = COVER_EXPORT_SPECS[pid]
        assert spec["exportable"] is True
        assert (spec["width"], spec["height"]) == (w, h), pid
        assert spec["max_bytes"] == max_bytes, pid
        assert spec["max_bytes_strict"] is strict, pid
    # 盐言只有风格预设，不参与 7 平台导出，必须明示
    assert COVER_EXPORT_SPECS["yanyan"]["exportable"] is False
    # 每个风格预设分组都挂 export_spec，界面不再拿创作画布冒充导出尺寸
    for gid, group in PLATFORM_GROUPS.items():
        assert group["export_spec"]["id"] == gid
    # 晋江创作画布 1000×1400 ≠ 导出 200×280，两口径并存且分开标注
    assert PLATFORM_GROUPS["jinjiang"]["canvas"]["width"] == 1000
    assert PLATFORM_GROUPS["jinjiang"]["export_spec"]["width"] == 200


def test_session_fingerprint_normalization():
    from app.services.assistant_hub import session_fingerprint

    assert session_fingerprint("  你好\n  世界  ") == "你好 世界"
    assert session_fingerprint("") == ""
    assert session_fingerprint(None) == ""
    assert len(session_fingerprint("字" * 500)) == 120


def test_list_local_sessions_carries_fingerprint(tmp_path):
    import aiosqlite

    from app.services import assistant_hub as hub

    async def run():
        db = await aiosqlite.connect(tmp_path / "app.db")
        try:
            await hub.ensure_tables(db)
            await hub.create_session(
                db, title="t", messages=[
                    {"role": "user", "content": "  第一句\n问题 "},
                    {"role": "assistant", "content": "答"},
                ])
            rows = await hub.list_local_sessions(db)
            assert len(rows) == 1
            assert rows[0]["fingerprint"] == "第一句 问题"
        finally:
            await db.close()

    asyncio.run(run())


def test_learning_pipeline_all_failed_not_success(monkeypatch):
    from app.services import learning_pipeline as lp

    svc = lp.LearningPipelineService.__new__(lp.LearningPipelineService)

    class FakeNDB:
        async def get_novel(self, novel_id):
            return {"title": "测试书", "total_chapters": 3}

        async def get_chapters_list(self, novel_id):
            return [{"chapter_number": i} for i in (1, 2, 3)]

        async def search_fts_chapters(self, novel_id, kw, limit=3):
            return []

        async def get_chapter(self, novel_id, ch):
            return {"title": f"第{ch}章", "content": "正文"}

    svc._ndb = FakeNDB()

    async def fake_analyze(chapter_data, novel_info):
        return None  # LLM 失败时 _analyze_chapter 返回 None

    async def fake_save(*args):
        return 0

    monkeypatch.setattr(svc, "_analyze_chapter", fake_analyze)
    monkeypatch.setattr(svc, "_save_results", fake_save)
    # 抽样口径依赖章节表结构，这里直接钉住抽样结果测失败真值
    monkeypatch.setattr(svc, "_strategic_sampling", lambda *a, **k: [1, 2, 3])

    out = asyncio.run(svc.run_learn_pipeline("n1"))
    assert out["success"] is False
    assert out["failed_chapters"] == [1, 2, 3]
    assert out["analyzed_chapters_count"] == 0
    assert "全部失败" in out["msg"]
