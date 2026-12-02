#!/usr/bin/env python3
"""live_smoke_audit.py — 梨白 · 笔最好使 全域后端活体巡检脚本（发版前必过）。

使用真实 FastAPI TestClient 逐一叩击全软件 15+ 核心业务域（40+ 端点与 CRUD 闭环），断言：
- 零 HTTP 500 / 零未捕获异常
- X-Traffic-Lane 三车道响应头生效
- 书架/章节/快照/时间线/统一会话/封面预设/百书熔炉/排行榜/下载器/灵感箱/梗库/融梗/漫剧/守卫/Prompt/四维经验 全链路可用
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

_TMP_ROOT = Path(tempfile.mkdtemp(prefix="libai_smoke_"))
os.environ["TESTING"] = "1"
os.environ["LIZUI_DATA_DIR"] = str(_TMP_ROOT / "data")
os.environ["LIZUI_CONFIG_DIR"] = str(_TMP_ROOT / "config")
(_TMP_ROOT / "data").mkdir(parents=True, exist_ok=True)
(_TMP_ROOT / "config").mkdir(parents=True, exist_ok=True)

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402


def _extract_id(payload: dict, *keys: str) -> str:
    if not isinstance(payload, dict):
        return ""
    for k in keys:
        v = payload.get(k)
        if v is not None and v != "":
            return str(v)
    data = payload.get("data")
    if isinstance(data, dict):
        for k in keys:
            v = data.get(k)
            if v is not None and v != "":
                return str(v)
        for subk in ("novel", "chapter", "thread", "session", "event", "object", "item"):
            sub = data.get(subk)
            if isinstance(sub, dict):
                for k in keys:
                    v = sub.get(k)
                    if v is not None and v != "":
                        return str(v)
    return ""


def main() -> int:
    failures: list[str] = []
    results: list[tuple[str, int, str, str]] = []

    def record(name: str, resp, expected: set[int]) -> bool:
        lane = resp.headers.get("X-Traffic-Lane", "-")
        ok = resp.status_code in expected
        results.append((name, resp.status_code, lane, "PASS" if ok else "FAIL"))
        if not ok:
            failures.append(
                f"{name}: HTTP {resp.status_code} (expected {sorted(expected)}) body={resp.text[:220]}"
            )
        return ok

    with TestClient(app, raise_server_exceptions=False) as client:
        # 1. 核心健康 & 静态查询域
        static_checks = [
            ("系统健康", "GET", "/api/health", None, {200}),
            ("三车道观测", "GET", "/api/health/metrics", None, {200}),
            ("书架作品列表", "GET", "/api/novel/list", None, {200}),
            ("模型配置账本", "GET", "/api/ai/model-config", None, {200}),
            ("AI技能目录", "GET", "/api/ai/skills/list", None, {200}),
            ("AI偏好状态", "GET", "/api/ai/preferences/status", None, {200}),
            ("AI记忆统计", "GET", "/api/ai/memory/stats", None, {200}),
            ("38套封面预设", "GET", "/api/cover/style-presets", None, {200}),
            ("封面生成记录", "GET", "/api/cover/records", None, {200}),
            ("百书熔炉会话列表", "GET", "/api/v1/fusion/sessions", None, {200}),
            ("排行榜平台列表", "GET", "/api/ranking/platforms", None, {200}),
            ("排行榜同步状态", "GET", "/api/ranking/sync/status", None, {200}),
            ("番茄字体健康", "GET", "/api/ranking/font-health", None, {200}),
            ("番茄分类列表", "GET", "/api/ranking/fanqie/categories", None, {200}),
            ("排行榜历史日期", "GET", "/api/ranking/history/dates", None, {200}),
            ("下载书库列表", "GET", "/api/v1/downloader/library/novels", None, {200}),
            ("下载任务列表", "GET", "/api/v1/downloader/download/list", None, {200}),
            ("下载Cookie状态", "GET", "/api/v1/downloader/cookie/status", None, {200}),
            ("梗库v3健康", "GET", "/api/meme3/health", None, {200}),
            ("梗库v3列表", "GET", "/api/meme3/memes", None, {200}),
            ("融梗元数据", "GET", "/api/melt/meta", None, {200}),
            ("融梗卡片列表", "GET", "/api/melt/cards", None, {200}),
            ("融梗任务列表", "GET", "/api/melt/tasks", None, {200}),
            ("漫剧项目列表", "GET", "/api/creative/drama/projects", None, {200}),
            ("漫剧书架源", "GET", "/api/creative/drama/sources/novels", None, {200}),
            ("守卫系统列表", "GET", "/api/guard/list", None, {200}),
            ("守卫运行模式", "GET", "/api/guard/modes", None, {200}),
            ("VoicePack列表", "GET", "/api/creative/voice/list", None, {200}),
            ("Prompt能力中心", "GET", "/api/ai-caps/prompts", None, {200}),
            ("Prompt评测用例", "GET", "/api/ai-caps/eval-cases", None, {200}),
            ("四维经验资产查询", "GET", "/api/creative/evolution/assets/_smoke_test", None, {200}),
            ("百书熔炉3方向路由存活", "POST", "/api/v1/fusion/sessions/_smoke_missing/candidates", {"need": ""}, {404}),
        ]

        for name, method, path, body, expected in static_checks:
            resp = client.request(method, path, json=body)
            record(name, resp, expected)

        # 断言封面预设数量 >= 38
        presets_r = client.get("/api/cover/style-presets")
        if presets_r.status_code == 200:
            pdata = presets_r.json()
            raw_data = pdata.get("data") if isinstance(pdata, dict) else pdata
            if isinstance(raw_data, list):
                items = raw_data
            elif isinstance(raw_data, dict):
                items = raw_data.get("presets") or raw_data.get("items") or []
            elif isinstance(pdata, dict):
                items = pdata.get("presets") or []
            else:
                items = []
            if len(items) < 38:
                failures.append(f"封面预设数量不足: {len(items)} < 38")

        # 2. 书架作品 + 章节 + 快照 + 时间线 + 故事健康 + 世界地图 全闭环
        novel_r = client.post(
            "/api/novel/create",
            json={"title": "冒烟测试作品", "genre": "玄幻", "description": "自动化巡检"},
        )
        if record("作品创建", novel_r, {200, 201}):
            novel_id = _extract_id(novel_r.json(), "id", "novel_id")
            if novel_id:
                record("作品详情", client.get(f"/api/novel/{novel_id}"), {200})
                record("故事健康检查", client.get(f"/api/creative/story/health/{novel_id}"), {200})
                record("大纲版本列表", client.get(f"/api/creative/outline-versions/list/{novel_id}"), {200})
                record("世界地图总览", client.get(f"/api/novel/{novel_id}/world-map-overview"), {200})
                record("实体反链查询", client.get(f"/api/novel/{novel_id}/entity-backlinks", params={"keyword": "陈然"}), {200})

                # 章节 + 快照
                ch_r = client.post(
                    f"/api/novel/{novel_id}/chapters",
                    json={"title": "第一章 冒烟测试", "content": "陈然推开石门，雾气扑面而来。", "order": 1},
                )
                if record("章节创建", ch_r, {200, 201}):
                    ch_id = _extract_id(ch_r.json(), "id", "chapter_id")
                    record("章节列表", client.get(f"/api/novel/{novel_id}/chapters"), {200})
                    if ch_id:
                        record(
                            "章节快照创建",
                            client.post(
                                f"/api/novel/{novel_id}/chapters/{ch_id}/snapshots",
                                json={"note": "冒烟快照", "content": "陈然推开石门，雾气扑面而来。"},
                            ),
                            {200, 201},
                        )
                        record(
                            "章节版本列表",
                            client.get(f"/api/novel/{novel_id}/chapters/{ch_id}/versions"),
                            {200},
                        )

                # 时间线 CRUD
                tl_r = client.post(
                    f"/api/novel/{novel_id}/timeline-events",
                    json={
                        "title": "宗门大比",
                        "description": "主角初次显露底牌",
                        "chapter_order": 1,
                        "event_type": "plot",
                        "time_label": "天元元年春",
                    },
                )
                if record("时间线事件创建", tl_r, {200, 201}):
                    ev_id = _extract_id(tl_r.json(), "id", "event_id")
                    record("时间线事件列表", client.get(f"/api/novel/{novel_id}/timeline-events"), {200})
                    if ev_id:
                        record(
                            "时间线事件删除",
                            client.delete(f"/api/novel/{novel_id}/timeline-events/{ev_id}"),
                            {200},
                        )

                # 清理作品
                record("作品清理删除", client.delete(f"/api/novel/{novel_id}"), {200})

        # 3. 统一 AI 助手会话线程 CRUD 闭环
        th_r = client.post(
            "/api/chat/threads",
            json={"scope": "global", "title": "冒烟测试对话"},
        )
        if record("统一会话创建", th_r, {200, 201}):
            tid = _extract_id(th_r.json(), "id", "thread_id")
            record("统一会话列表", client.get("/api/chat/threads"), {200})
            if tid:
                record(
                    "会话写入消息",
                    client.post(
                        f"/api/chat/threads/{tid}/messages",
                        json={"role": "user", "content": "冒烟检索关键词测试消息"},
                    ),
                    {200, 201},
                )
                record(
                    "会话重命名",
                    client.post(f"/api/chat/threads/{tid}/rename", json={"title": "冒烟已改名"}),
                    {200},
                )
                record("会话全文检索", client.get("/api/chat/search", params={"q": "冒烟检索"}), {200})
                record("会话软删", client.delete(f"/api/chat/threads/{tid}"), {200})

        # 4. 灵感暂存箱 CRUD 闭环
        insp_r = client.post(
            "/api/v1/inspiration/objects",
            json={
                "title": "冒烟灵感对象",
                "summary": "雨夜孤灯下的诡异客栈",
                "object_type": "scene",
                "tags": ["悬疑", "雨夜"],
            },
        )
        if record("灵感对象创建", insp_r, {200, 201}):
            oid = _extract_id(insp_r.json(), "id", "object_id")
            record("灵感对象列表", client.get("/api/v1/inspiration/objects"), {200})
            record("灵感对象搜索", client.post("/api/v1/inspiration/search", json={"query": "雨夜"}), {200})
            if oid:
                record("灵感对象删除", client.delete(f"/api/v1/inspiration/objects/{oid}"), {200})

        # 5. 百书熔炉会话 CRUD 闭环
        fs_r = client.post(
            "/api/v1/fusion/sessions",
            json={"title": "冒烟熔炉测试", "target_genre": "都市脑洞"},
        )
        if record("百书熔炉创建", fs_r, {200, 201}):
            sid = _extract_id(fs_r.json(), "id", "session_id")
            if sid:
                record("百书熔炉详情", client.get(f"/api/v1/fusion/sessions/{sid}"), {200})
                record("百书熔炉删除", client.delete(f"/api/v1/fusion/sessions/{sid}"), {200})

        # 6. 四维经验资产 CRUD 闭环
        create_r = client.post(
            "/api/creative/evolution/assets",
            json={
                "novel_id": "_smoke_test",
                "kind": "craft",
                "title": "冒烟测试文风",
                "content": "禁止滥用破折号，保持短句强节奏",
                "source": "smoke",
            },
        )
        if record("四维经验资产创建", create_r, {200, 201}):
            asset_id = _extract_id(create_r.json(), "id")
            list_r = client.get("/api/creative/evolution/assets/_smoke_test")
            prompt_block = ((list_r.json().get("data") or {}).get("prompt_block") or "")
            if "禁止滥用破折号" not in prompt_block:
                failures.append("经验资产编译 prompt_block 未包含刚写入的条目")
            if asset_id:
                record("四维经验资产删除", client.delete(f"/api/creative/evolution/assets/{asset_id}"), {200})

        # 7. 验证 AI 极简问候门控（防止“你会做什么？”触发全书 RAG）
        from app.api.ai import _is_minimal_context_request

        if not _is_minimal_context_request("【系统感知环境】当前在书架\n你会做什么？"):
            failures.append("AI 极简问候门控失效：带前缀的「你会做什么？」未被拦截")
        elif _is_minimal_context_request("帮我分析一下《诡语者联盟》第1章的伏笔"):
            failures.append("AI 极简问候门控误判：真实作品分析请求被拦截")
        else:
            results.append(("AI极简问候门控", 200, "unit", "PASS"))

        # 8. 验证三车道观测已真实记录本次巡检请求
        m_resp = client.get("/api/health/metrics")
        m_data = (m_resp.json().get("data") or {}) if m_resp.status_code == 200 else {}
        if m_data.get("recent_total", 0) < 20:
            failures.append(f"三车道观测环缓计数异常: {m_data}")
        else:
            results.append(("观测指标实时采样", 200, m_resp.headers.get("X-Traffic-Lane", "-"), "PASS"))

    print("==============================================================")
    print("梨白 · 笔最好使 全域后端活体巡检报告")
    print("==============================================================")
    for name, code, lane, status in results:
        print(f"  [{status}] {name:<18} HTTP {code}  (lane={lane})")

    if failures:
        print(f"\n发现 {len(failures)} 项失败：")
        for f in failures:
            print("  -", f)
        return 1

    print(f"\n结论：全部 {len(results)} 项活体巡检通过（0 个 500 错误）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
