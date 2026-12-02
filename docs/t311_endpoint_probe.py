"""端点回归探针（T-311）：真发 HTTP，记录状态码 + 关键字段形状。

用法：python _probe_ep.py out.json
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, ".")


def _stub_llm() -> None:
    async def fake_call_llm(*_a, **_k):
        return '{"findings": [], "summary": "probe"}'

    import app.core.llm_helper as lh

    lh.call_llm = fake_call_llm
    for _name, mod in list(sys.modules.items()):
        if mod is not None and getattr(mod, "call_llm", None) is not None:
            try:
                setattr(mod, "call_llm", fake_call_llm)
            except Exception:
                pass


def _shape(body):
    if not isinstance(body, dict):
        return {"type": type(body).__name__}
    out = {"top": sorted(body)}
    data = body.get("data")
    if isinstance(data, list):
        out["data"] = "list"
        out["n"] = len(data)
        out["item_keys"] = sorted(data[0]) if data and isinstance(data[0], dict) else None
    elif isinstance(data, dict):
        out["data"] = "dict"
        out["keys"] = sorted(data)
    else:
        out["data"] = type(data).__name__
    if "code" in body:
        out["code"] = body["code"]
    if "total" in body:
        out["total"] = body["total"]
    return out


def main() -> int:
    out_path = Path(sys.argv[1])
    _stub_llm()

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import creative as creative_api
    from app.core import paths

    tmp = Path(tempfile.mkdtemp(prefix="t311_ep_"))
    real_db = Path(paths.DATABASE_PATH)
    db = tmp / "app.db"
    if real_db.is_file():
        shutil.copy2(real_db, db)
    else:
        sqlite3.connect(db).close()
    vaults = tmp / "vaults"
    vaults.mkdir()
    paths.DATABASE_PATH = db
    paths.VAULTS_DIR = vaults

    conn = sqlite3.connect(db)
    try:
        ids = [r[0] for r in conn.execute("SELECT id FROM novels ORDER BY id").fetchall()]
    except sqlite3.Error:
        ids = []
    finally:
        conn.close()
    novel = ids[0] if ids else 1
    other = ids[1] if len(ids) > 1 else novel + 1

    app = FastAPI()
    app.include_router(creative_api.router, prefix="/api")
    client = TestClient(app)

    q = "?novel_id=" + str(novel)
    cases = [
        ("characters/list", "GET", "/api/creative/characters/list" + q, None),
        ("characters", "GET", "/api/creative/characters" + q, None),
        ("outlines/list", "GET", "/api/creative/outlines/list" + q, None),
        ("memos/list", "GET", "/api/creative/memos/list" + q, None),
        ("timeline/list", "GET", "/api/creative/timeline/list" + q, None),
        ("items/list", "GET", "/api/creative/items/list" + q, None),
        ("item-trajectories/list", "GET", "/api/creative/item-trajectories/list" + q, None),
        ("causality/list", "GET", "/api/creative/causality/list" + q, None),
        ("emotions/list", "GET", "/api/creative/emotions/list" + q, None),
        ("voice/list", "GET", "/api/creative/voice/list", None),
        ("voice/packs/vp-narrator", "GET", "/api/creative/voice/packs/vp-narrator", None),
        ("story/health", "GET", "/api/creative/story/health/" + str(novel), None),
        ("story/arc-check", "POST", "/api/creative/story/arc-check", {"novel_id": novel}),
        ("story/arc-check/physical", "POST", "/api/creative/story/arc-check/physical", {"novel_id": novel}),
        ("pipeline/review", "POST", "/api/creative/pipeline/review",
         {"content": "他站在门口，雨很大。", "chapter_no": 1, "mode": "light"}),
        ("revision/adapt", "POST", "/api/creative/revision/adapt",
         {"agent_output": {"findings": [], "summary": "probe"}, "text": "他站在门口，雨很大。"}),
        ("all-anomalies", "GET", "/api/creative/all-anomalies/" + str(novel), None),
        ("memos/list-missing-novel", "GET", "/api/creative/memos/list?novel_id=" + str(other), None),
    ]

    result = {"novel_id": novel, "cases": {}}
    for name, method, path, body in cases:
        try:
            resp = client.request(method, path, json=body)
            result["cases"][name] = {
                "status": resp.status_code,
                "shape": _shape(resp.json()) if resp.headers.get("content-type", "").startswith("application/json") else "non-json",
            }
        except Exception as exc:  # 端点内部异常：记录类型（PRE/POST 必须一致）
            result["cases"][name] = {"status": "EXC", "exc": type(exc).__name__}

    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    print("probe ok", len(cases), "cases")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
