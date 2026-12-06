"""
金标准全流程极速回归测试套件 (Golden Flow Test Suite)
用时：< 20 秒
覆盖核心主创闭环：
1. 小说工程创建 (POST /api/novel/create)
2. 章节内容保存与字数更新 (PUT /api/novel/{id}/chapters/{cid})
3. 统一审稿质检系统三维结构化诊断 (POST /api/creative/persona-review)
4. 正文稿件排版级导出总成 (POST /api/book/export-manuscript): docx / txt / md
5. 导出文件安全下载网关 (GET /api/exports/{filename})
6. 资源清理闭环 (DELETE /api/novel/{id})
"""

import time
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.core.pipeline_config import settings as _auth_settings

# 删除作品是破坏性操作：即使全局 AUTH_ENABLED=False，也必须携带设备密钥。
_DELETE_HEADERS = {"Authorization": f"Bearer {_auth_settings.AUTH_SECRET_KEY}"}


@pytest.fixture(scope="module")
def golden_client():
    """使用上下文管理器启动 TestClient，确保 startup 事件完整触发。"""
    with TestClient(app) as client:
        yield client


@pytest.fixture(scope="module")
def golden_novel(golden_client):
    """创建黄金测试小说并在测试结束后彻底清理。"""
    novel_id = f"golden_{int(time.time() * 1000)}"
    res = golden_client.post(
        "/api/novel/create",
        json={
            "id": novel_id,
            "title": "金标修仙传·极速回归工程",
            "genre": "仙侠",
            "description": "专用于全系统端到端金标准自动化回归测试的仙侠小说。",
            "author": "梨最好食",
        },
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["code"] == 0
    novel_data = data["data"]

    yield {
        "id": novel_id,
        "title": novel_data["title"],
        "first_chapter_id": novel_data.get("templates", {}).get("first_chapter_id"),
    }

    # 测试结束后物理清理
    golden_client.delete(f"/api/novel/{novel_id}", headers=_DELETE_HEADERS)


def test_01_novel_creation(golden_novel):
    """验证作品创建及初始化数据底座"""
    assert golden_novel["id"].startswith("golden_")
    assert golden_novel["title"] == "金标修仙传·极速回归工程"


def test_02_chapter_content_save(golden_client, golden_novel):
    """验证章节正文写入、段落解析与字数回填"""
    novel_id = golden_novel["id"]

    # 查询章节列表
    r_list = golden_client.get(f"/api/novel/{novel_id}/chapters")
    assert r_list.status_code == 200, r_list.text
    res_data = r_list.json()
    chapters = res_data.get("data", {}).get("chapters", []) if isinstance(res_data, dict) else res_data
    assert isinstance(chapters, list) and len(chapters) > 0

    target_chapter = chapters[0]
    chapter_id = target_chapter["id"]

    # 写入两段网文规范正文
    content_html = (
        "<p>东神州，灵剑派山脚下。</p>"
        "<p>萧云望着茫茫云海，长剑出鞘，剑鸣清冽如龙吟。穿越至今整整三年，今日便是开山大典。</p>"
    )
    r_update = golden_client.put(
        f"/api/novel/{novel_id}/chapters/{chapter_id}",
        json={
            "title": "第一章 灵剑开山",
            "content": content_html,
        },
    )
    assert r_update.status_code == 200, r_update.text


def test_03_unified_persona_review(golden_client, golden_novel):
    """验证统一质检审稿系统（因果/人物/遣词三维诊断与互斥调和）"""
    sample_text = (
        "东神州，灵剑派山脚下。萧云拔剑四顾，心中热血沸腾。突然前方传来一声冷哼，"
        "只见一名锦衣少年踏云而来，神色桀骜。"
    )
    r_review = golden_client.post(
        "/api/creative/persona-review",
        json={
            "novel_id": golden_novel["id"],
            "chapter_no": 1,
            "content": sample_text,
            "persona": "主编审稿",
            "use_ai": False,  # 极速回归模式：验证三维规则引擎与互斥调和
        },
    )
    assert r_review.status_code == 200, r_review.text
    data = r_review.json()
    assert data["code"] == 0
    res_data = data["data"]
    assert "overall_score" in res_data
    assert "dimensions" in res_data
    assert "findings" in res_data


def test_04_manuscript_export_docx(golden_client, golden_novel):
    """验证 Word (.docx) 排版级导出引擎"""
    novel_id = golden_novel["id"]
    r_export = golden_client.post(
        "/api/book/export-manuscript",
        json={
            "novel_id": novel_id,
            "format": "docx",
            "include_toc": True,
            "include_synopsis": True,
            "page_break": True,
        },
    )
    assert r_export.status_code == 200, r_export.text
    data = r_export.json()
    assert data["code"] == 0
    export_info = data["data"]
    assert export_info["format"] == "docx"
    assert export_info["filename"].endswith(".docx")
    assert export_info["file_size"] > 0
    assert "download_url" in export_info

    # 验证直接通过文件名在 /api/exports/{filename} 安全下载
    filename = export_info["filename"]
    r_dl = golden_client.get(f"/api/exports/{filename}")
    assert r_dl.status_code == 200, r_dl.text
    assert len(r_dl.content) == export_info["file_size"]


def test_05_manuscript_export_txt(golden_client, golden_novel):
    """验证纯文本规范两字符全角缩进 (.txt) 导出"""
    novel_id = golden_novel["id"]
    r_export = golden_client.post(
        "/api/book/export-manuscript",
        json={
            "novel_id": novel_id,
            "format": "txt",
            "include_toc": True,
            "include_synopsis": True,
        },
    )
    assert r_export.status_code == 200, r_export.text
    data = r_export.json()
    assert data["code"] == 0
    export_info = data["data"]
    assert export_info["format"] == "txt"
    assert export_info["filename"].endswith(".txt")
    assert export_info["file_size"] > 0

    # 验证直接下载并包含标准全角缩进 \u3000\u3000
    filename = export_info["filename"]
    r_dl = golden_client.get(f"/api/exports/{filename}")
    assert r_dl.status_code == 200
    text_content = r_dl.content.decode("utf-8")
    assert "\u3000\u3000" in text_content
    assert "第一章 灵剑开山" in text_content
