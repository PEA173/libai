"""T-309 S7 端点前后对照探针（只读源码、只写临时库；不修改任何业务代码）。

用法：python docs/t309_canon_probe.py pre|post [输出目录]
  pre  = 改动前（A 臂，_CREATIVE_LEGACY_SQL_AB=False）
  post = 改动后（开关已删除）

每个用例独立临时 app.db + 独立 TestClient，记录 状态码 + 响应体 + 写族落库行，
输出 <out>/canon_<phase>.json，供逐例比对（全等）。
"""
from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BACKEND = REPO / "backend"
sys.path.insert(0, str(BACKEND))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.api.creative as creative_api  # noqa: E402
from app.core import paths  # noqa: E402

_SPEC = importlib.util.spec_from_file_location(
    "t309_t295_helpers",
    str(BACKEND / "tests" / "test_t295_revision_proseforge_ab.py"),
)
T295 = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(T295)

#: 写族用例要带上的落库证据（表 -> 行）
DUMP_TABLES = ("chapters", "pf_workspace_slots", "pf_chapter_versions")


def _dump(db_path: Path) -> dict:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        out = {}
        for table in DUMP_TABLES:
            out[table] = [dict(r) for r in conn.execute("SELECT * FROM " + table).fetchall()]
        return out
    finally:
        conn.close()


def _execute_body(**extra) -> dict:
    body = {"text": T295.REVISION_TEXT, "actions": T295.EXECUTE_ACTIONS}
    body.update(extra)
    return body


APPLY = "/api/creative/revision/apply-preview"
REVIEW = "/api/creative/proseforge-review/"
ANOM = "/api/creative/all-anomalies/"

#: (名称, method, path, json, params, seeded)
CASES = [
    ("01-revision-adapt", "POST", "/api/creative/revision/adapt", T295.ADAPT_BODY, None, True),
    ("02-revision-plan", "POST", "/api/creative/revision/plan", T295.PLAN_BODY, None, True),
    ("03-revision-execute-write", "POST", "/api/creative/revision/execute",
     _execute_body(novel_id=str(T295.NOVEL_ID), chapter_id=T295.CHAPTER_ID, revision_id="rev-309"), None, True),
    ("04-revision-full-run-agent", "POST", "/api/creative/revision/full-run",
     T295.FULL_RUN_BODY, None, True),
    ("05-revision-full-run-findings", "POST", "/api/creative/revision/full-run",
     T295.FULL_RUN_FINDINGS_BODY, None, True),
    ("06-proseforge-review-hit", "GET", REVIEW + T295.CHAPTER_ID, None, None, True),
    ("07-proseforge-review-miss", "GET", REVIEW + T295.MISSING_CHAPTER_REVIEW, None, None, True),
    ("08-proseforge-review-empty-db", "GET", REVIEW + T295.CHAPTER_ID, None, None, False),
    ("09-all-anomalies-hit", "GET", ANOM + str(T295.NOVEL_ID), None, None, True),
    ("10-all-anomalies-other", "GET", ANOM + str(T295.OTHER_NOVEL_ID), None, None, True),
    ("11-all-anomalies-empty-db", "GET", ANOM + str(T295.NOVEL_ID), None, None, False),
    ("12-apply-preview-slot", "POST", APPLY, None, T295.APPLY_PARAMS, True),
    ("13-apply-preview-latest", "POST", APPLY, None,
     {"novel_id": T295.NOVEL_ID, "chapter_id": T295.CHAPTER_ID}, True),
    ("14-apply-preview-missing-slot", "POST", APPLY, None,
     {"novel_id": T295.NOVEL_ID, "chapter_id": T295.CHAPTER_ID, "slot_id": "slot309-not-exist"}, True),
    ("15-adapt-empty-body-422", "POST", "/api/creative/revision/adapt", {}, None, True),
    ("16-execute-missing-field-422", "POST", "/api/creative/revision/execute",
     {"text": "x"}, None, True),
    ("17-all-anomalies-bad-param-422", "GET", ANOM + "not-an-int", None, None, True),
    ("18-unknown-route-404", "GET", "/api/creative/revision/does-not-exist", None, None, True),
]


def _run_case(tmp: Path, index: int, case) -> dict:
    name, method, path, body, params, seeded = case
    db_path = tmp / ("case%02d.db" % index)
    T295._seed_app_db(db_path, seeded=seeded)

    old_db = paths.DATABASE_PATH
    old_flag = getattr(creative_api, "_CREATIVE_LEGACY_SQL_AB", None)
    paths.DATABASE_PATH = db_path
    creative_api._CREATIVE_LEGACY_SQL_AB = False  # A 臂（唯一幸存路径）
    try:
        app = FastAPI()
        app.include_router(creative_api.router, prefix="/api")
        resp = TestClient(app).request(method, path, json=body, params=params)
        try:
            payload = resp.json()
        except Exception:
            payload = {"__raw__": resp.text}
        return {"case": name, "method": method, "path": path,
                "status": resp.status_code, "body": payload, "db": _dump(db_path)}
    finally:
        paths.DATABASE_PATH = old_db
        if old_flag is not None:
            creative_api._CREATIVE_LEGACY_SQL_AB = old_flag


def main(argv) -> int:
    phase = argv[1] if len(argv) > 1 else "pre"
    out_dir = Path(argv[2]) if len(argv) > 2 else (REPO / "docs" / "t309_canon")
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    with tempfile.TemporaryDirectory() as tmpname:
        tmp = Path(tmpname)
        for index, case in enumerate(CASES):
            results.append(_run_case(tmp, index, case))
    out = out_dir / ("canon_" + phase + ".json")
    out.write_text(json.dumps(results, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    print("wrote", out, "cases", len(results))
    for row in results:
        print("  %-34s %s %s" % (row["case"], row["status"], json.dumps(row["body"], ensure_ascii=False)[:110]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
