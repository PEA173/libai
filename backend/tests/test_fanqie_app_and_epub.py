"""
测试番茄官方 App 协议客户端与 EPUB 生成器
"""

import os
import pytest
from app.services.fanqie_app_client import fanqie_app_client
from app.services.epub_exporter import epub_exporter


def test_device_profile_and_offline_book():
    """验证设备信息与离线缓存加载"""
    assert fanqie_app_client.device_info is not None
    assert "device_id" in fanqie_app_client.device_info

    # 测试读取 7394785891752889369
    manifest = fanqie_app_client.get_offline_book_manifest("7394785891752889369")
    assert manifest is not None
    assert manifest.get("book_id") == "7394785891752889369"
    book_meta = manifest.get("directory", {}).get("book", {})
    assert "弃星生存" in book_meta.get("title", "")
    assert book_meta.get("author") == "王自律"

    # 测试章节正文读取与段落解析
    chap_content = fanqie_app_client.get_offline_chapter_content("7394785891752889369", "7398016429863207486")
    assert chap_content is not None
    assert "双王，炸" in chap_content

    paragraphs = fanqie_app_client.parse_chapter_paragraphs(chap_content)
    assert len(paragraphs) > 0
    assert paragraphs[0]["index"] == 0
    assert "双王，炸" in paragraphs[0]["text"]


def test_epub_exporter(tmp_path):
    """验证 EPUB 生成器功能"""
    test_epub = str(tmp_path / "test_novel.epub")
    chapters = [
        {
            "chapter_number": 1,
            "title": "第1章 科技垃圾山",
            "content": "<p idx=\"0\">科技造物在轰鸣。</p><p idx=\"1\">少年站立山顶。</p>",
            "author_say": "新书求支持！",
            "comments": {
                0: ["神作！", "开局牛逼"],
            }
        },
        {
            "chapter_number": 2,
            "title": "第2章 装备合成",
            "content": "<p idx=\"0\">动力外骨骼开始重组。</p>",
            "author_say": "",
            "comments": {}
        }
    ]

    ok = epub_exporter.export_novel_epub(
        output_path=test_epub,
        title="测试小说",
        author="测试作者",
        chapters=chapters,
        description="这是一本测试用小说简介",
        include_comments=True
    )
    assert ok is True
    assert os.path.exists(test_epub)
    assert os.path.getsize(test_epub) > 1000


@pytest.mark.asyncio
async def test_book_detail_extended_offline():
    """验证从本地离线库获取扩展详情"""
    detail = await fanqie_app_client.get_book_detail_extended("7394785891752889369")
    assert detail is not None
    assert detail["book_id"] == "7394785891752889369"
    assert "弃星生存" in detail["title"]
    assert detail["author"] == "王自律"
    assert detail["offline_available"] is True
    assert detail["chapter_count"] > 0

