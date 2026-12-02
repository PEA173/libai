"""
梗库 V3 — E2E 端到端验收脚本

目标：完整跑通「从用户上传(截图/文本) → 候选识别 → 梗确认 → 作品匹配 →
读者认知迁移 → 应用生成(含反向验证) → 落地到正文并保留使用追踪」全链路。

运行：python scripts/e2e_meme3_acceptance.py
输出：控制台 + scripts/output/e2e_meme3_acceptance.json（验收原始证据）
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import traceback
from datetime import datetime

# 允许直接从 scripts 目录运行
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient

from app.main import app
from app.services.meme3_entity import ContentInputType, AdoptionV3Method
from app.services.meme3_service import meme3_service

client = TestClient(app)

# 一个标准「韦一敏效应」式上传样本（公共知识 + 角色缺失 + 读者拥有）
MARKET_UPLOAD = {
    "input_type": ContentInputType.TEXT_PASTE.value,
    "title": "评论区《你的名字。》错认",
    "platform": "douyin",
    "source_note": "E2E 验收：从用户上传到正文可读取",
    "raw_items": [
        {"content": "你看过《你的名字。》吗？真的太好看了！", "user": "路人A"},
        {"content": "我的名字？我叫韦一敏，怎么了？", "user": "韦一敏", "parent_seq": 0},
        {"content": "哈哈哈哈小敏以为在问她名字", "user": "吃瓜群众", "parent_seq": 1},
    ],
}

# 目标作品上下文（都市轻喜剧，含可承接的身份错乱场景）
WORK_CTX = {
    "work_id": "e2e-work",
    "work_title": "《编辑部是骗子》",
    "positioning": "都市轻喜剧，办公室群像",
    "worldview": "编辑部里人人传阅一本都市志怪小说《更名簿》",
    "core_setting": "主编严姐是编辑部公认的话事人",
    "reader_positioning": "都市青年读者，普通大众娱乐文化常识充分",
    "characters": [{"name": "严姐"}, {"name": "新人小李"}],
    "scenes": [{"id": "s-晚会", "title": "年会", "desc": "身份错位、名字误会氛围"}],
    "plot_nodes": [{"id": "n-转书", "title": "有人提到《更名簿》", "desc": "公共文化对象出现"}],
    "current_chapter": "年会风波",
    "current_text": "新人小李举着书走到严姐面前。",
}

RESULT = {
    "started_at": datetime.now().isoformat(),
    "steps": [],
    "errors": [],
    "passed": False,
}


def step(name, outcome, detail=None):
    RESULT["steps"].append({
        "step": name, "status": "PASS" if outcome else "FAIL",
        "detail": detail or "",
    })
    mark = "✅" if outcome else "❌"
    print(f"  [{mark}] {name}" + (f"  →  {detail}" if detail else ""))


def main() -> int:
    print("=" * 70)
    print("梗库 V3 — E2E 端到端验收（从用户上传 → 正文可读取）")
    print("=" * 70)

    try:
        asyncio.run(_run())
        RESULT["passed"] = all(s["status"] == "PASS" for s in RESULT["steps"])
    except Exception as exc:  # noqa: BLE001
        RESULT["errors"].append(f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}")
        traceback.print_exc()
        RESULT["passed"] = False

    RESULT["finished_at"] = datetime.now().isoformat()
    total = len(RESULT["steps"])
    passed = sum(1 for s in RESULT["steps"] if s["status"] == "PASS")
    print("\n" + "=" * 70)
    print(f"验收结论: {'通过' if RESULT['passed'] else '未通过'}  ({passed}/{total} 步骤通过)")
    print("=" * 70)

    out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "e2e_meme3_acceptance.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(RESULT, f, ensure_ascii=False, indent=2, default=str)
    print(f"原始证据已保存: {out_path}")
    return 0 if RESULT["passed"] else 1


async def _run():
    # ── Step 0: API 健康 ────────────────────────────────────────────────
    r = client.get("/api/meme3/health")
    step("API 健康检查", r.status_code == 200 and r.json().get("status") == "ok",
         r.json())

    # ── Step 1: 上传 → 候选识别 ─────────────────────────────────────────
    r = client.post("/api/meme3/analyze", json=MARKET_UPLOAD)
    body = r.json()
    ok = r.status_code == 200 and body.get("count") == 1 and body.get("candidates")
    step("上传 → 候选识别", ok, f"count={body.get('count')}")
    if not ok:
        return
    cand = body["candidates"][0]
    cand_inner = cand.get("candidate") or cand
    cand_id = cand_inner.get("id")
    step("候选返回完整详情(识别结果可读)", bool(cand_id), f"id={cand_id}")

    # ── Step 2: 确认梗 ──────────────────────────────────────────────────
    r = client.post(f"/api/meme3/candidates/{cand_id}/confirm",
                    json={"name": "韦一敏式错认", "description": "公共知识+角色缺失+读者拥有"})
    meme = r.json().get("meme")
    ok = r.status_code == 200 and meme and meme.get("id")
    step("候选 → 确认梗", ok, f"name={meme.get('name') if ok else ''} lifecycle_v3={meme.get('lifecycle_v3') if ok else ''}")

    # ── Step 3: 作品四维匹配 ────────────────────────────────────────────
    r = client.post("/api/meme3/work-match?meme_id=" + meme["id"], json=WORK_CTX)
    wf = r.json()
    ok = r.status_code == 200 and all(k in wf for k in (
        "work_fit_score", "opportunity_score", "fusion_score", "creative_value_score"))
    step("作品四维匹配", ok,
         f"适配={wf.get('work_fit_score'):.2f} 机会={wf.get('opportunity_score'):.2f} "
         f"融合={wf.get('fusion_score'):.2f} 价值={wf.get('creative_value_score'):.2f}")

    # ── Step 4: 读者认知迁移 ────────────────────────────────────────────
    r = client.post("/api/meme3/reader-migration?meme_id=" + meme["id"], json=WORK_CTX)
    rm = r.json()
    ok = r.status_code == 200 and rm.get("migration_class") in ("direct", "shell_swap")
    step("读者认知迁移", ok,
         f"类别={rm.get('migration_class')} 等价对象={rm.get('target_equivalent_object') or '—'}")

    # ── Step 5: 应用生成(原创方案 + 反向验证) ───────────────────────────
    apply_req = dict(WORK_CTX)
    apply_req["meme_id"] = meme["id"]
    apply_req["adoption_method"] = AdoptionV3Method.INTO_EXISTING_PLOT.value
    r = client.post("/api/meme3/apply", json=apply_req)
    plan = r.json()
    ok = r.status_code == 200 and plan.get("plan_id") and plan.get("original_plan")
    step("应用生成(原创方案)", ok,
         f"方案摘要: {(plan.get('original_plan') or '')[:80]}…")
    if ok:
        step("反向验证", plan.get("validation", {}).get("verdict") in ("validated", "mechanism_similar_only"),
             f"verdict={plan.get('validation', {}).get('verdict')}")
        step("为何保留原效果", bool(plan.get("why_effect_preserved")),
             (plan.get("why_effect_preserved") or "")[:60])

    # ── Step 6: 落地到正文并记录使用追踪（走 V3 land API，复用 V2 usage_traces）───
    # 作者确认采纳方案后，把可落地话术经 /plans/{plan_id}/land 写入大纲/章节/正文，
    # 并登记使用追踪；之后经 /plans/{plan_id}/landings 可回读该段落地文本 → 正文可读取。
    landed_text = (plan.get("original_plan") or "").strip()
    r = client.post(
        f"/api/meme3/plans/{plan['plan_id']}/land",
        json={
            "work_id": "e2e-work",
            "chapter_id": "c-年会C1",
            "plot_node_id": "n-转书",
            "scene_id": "s-晚会",
            "character_id": "",
            "text_segment": landed_text,
            "adopted_by": "e2e-author",
        },
    )
    trace = r.json()
    ok = r.status_code == 200 and trace.get("plan_id") == plan["plan_id"] \
        and trace.get("trace", {}).get("text_segment")
    step("落地到正文并记录使用追踪(land API)", ok,
         f"chapter={trace.get('trace', {}).get('chapter_id')} "
         f"trace_id={trace.get('trace', {}).get('id') if ok else ''}")
    if ok:
        r2 = client.get(f"/api/meme3/plans/{plan['plan_id']}/landings",
                        params={"work_id": "e2e-work"})
        landing = r2.json()
        lands = landing.get("landings", []) or []
        reader_ok = r2.status_code == 200 and any(
            (it.get("text_segment") or "") == landed_text for it in lands)
        step("追踪可回溯(正文可读取)", reader_ok,
             f"读取到落地片段数={len(lands)}")

    # ── Step 7: 作品→梗反向检索（needs → 机制）────────────────────────
    r = client.post("/api/meme3/needs", json={"need": "需要一段因名字误会引发的认知反差笑点"})
    body = r.json()
    step("作品→梗 反向检索", r.status_code == 200 and isinstance(body.get("items"), list) and body["count"] > 0,
         f"命中机制数={body.get('count')}")


if __name__ == "__main__":
    raise SystemExit(main())