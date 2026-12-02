import pytest
from app.services.author_platform_service import AuthorPlatformService, author_platform_service

def test_format_chapter_for_fanqie():
    # 测试正文排版清洗与段首缩进
    raw_content = "<p>这是第一段内容。</p><br><div>这是第二段，带有HTML标签。</div>\n\n\n   第三段前面有空格。"
    raw_title = "   第一章 觉醒时刻   "
    
    result = AuthorPlatformService.format_chapter_for_fanqie(raw_title, raw_content)
    
    assert result["title"] == "第一章 觉醒时刻"
    assert "这是第一段内容。" in result["content"]
    assert "这是第二段，带有HTML标签。" in result["content"]
    # 确保段首有全角缩进
    assert result["content"].startswith("　　")
    for para in result["content"].split("\n\n"):
        assert para.startswith("　　"), f"段落未缩进: {para}"
    assert result["word_count"] > 0
    assert result["paragraphs_count"] == 3

def test_novel_fanqie_binding():
    novel_id = "test_novel_bind_123"
    
    # 1. 保存绑定
    binding_data = {
        "book_id": "7199887766",
        "book_name": "番茄实战测试",
        "author_name": "笔耕不辍",
    }
    saved = author_platform_service.save_novel_binding(novel_id, binding_data)
    assert saved["book_id"] == "7199887766"
    assert saved["book_name"] == "番茄实战测试"
    assert "7199887766" in saved["author_url"]
    
    # 2. 读取绑定
    fetched = author_platform_service.get_novel_binding(novel_id)
    assert fetched is not None
    assert fetched["book_id"] == "7199887766"
    assert fetched["book_name"] == "番茄实战测试"
    
    # 3. 解除绑定
    unbound = author_platform_service.remove_novel_binding(novel_id)
    assert unbound is True
    
    # 再次读取应为 None
    assert author_platform_service.get_novel_binding(novel_id) is None
