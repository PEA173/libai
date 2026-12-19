import pytest
from unittest.mock import patch, AsyncMock
from app.api.v1.downloader import _do_export_txt


@pytest.mark.asyncio
async def test_export_txt_html_purification_and_indentation(tmp_path):
    """验证整书导出 TXT 时的 HTML 标签净化、段首全角缩进与空行清洗"""
    # 模拟 Novel 数据库
    mock_db = AsyncMock()
    mock_novel = {
        "id": "exp_test_1",
        "title": "修罗武神",
        "author": "善良的蜜蜂",
        "description": "楚枫从九州大陆崛起，威震诸天万界。",
        "total_chapters": 1,
    }
    mock_chapters = [
        {
            "id": "ch_1",
            "title": "第1章 惊世少年",
            # 模拟带有 TipTap/Web 富文本标签与实体的脏正文
            "content": (
                "<p>楚枫站在山顶，冷冷注视着下方。</p>\n"
                "<p>&nbsp;&nbsp;&nbsp;狂风呼啸，吹拂着他的长袍。<br/></p>\n"
                "<p></p>\n"
                "<p>天地之间，雷云密布。</p>"
            ),
        }
    ]

    mock_db.get_novel.return_value = mock_novel
    mock_db.get_chapters_ordered.return_value = mock_chapters

    fake_data_dir = tmp_path / "data"
    fake_data_dir.mkdir(parents=True, exist_ok=True)

    # 导出落点 = 设置 download_dir（与下载管线一致），测试里指向临时目录
    from app.services import download_settings_store as _store

    with patch("app.api.v1.downloader.get_novel_database", return_value=mock_db):
        with patch.object(_store, "PREFERENCES_FILE", str(tmp_path / "prefs.json")):
            _store.update_download_settings(
                {"download_dir": str(fake_data_dir / "novels")}
            )
            res = await _do_export_txt("exp_test_1")
            assert res["success"] is True

            exported_file = fake_data_dir / "novels" / "修罗武神.txt"
            assert exported_file.exists()
            content = exported_file.read_text(encoding="utf-8")

            # 1. 验证富文本标签被彻底净化
            assert "<p>" not in content
            assert "</p>" not in content
            assert "<br/>" not in content
            assert "&nbsp;" not in content

            # 2. 验证段首规范两全角空格缩进
            assert "\u3000\u3000楚枫站在山顶" in content
            assert "\u3000\u3000狂风呼啸" in content
            assert "\u3000\u3000天地之间" in content

            # 3. 验证空行处不残留裸缩进
            lines = content.split("\n")
            for line in lines:
                if line.strip() == "":
                    # 空行必须是纯空行，不得包含裸全角空格
                    assert line == ""


def test_manuscript_export_platform_formatting():
    """验证 ManuscriptExportService 对番茄、起点、七猫投稿格式的渲染规范"""
    from app.services.manuscript_export_service import ManuscriptExportService, FULL_WIDTH_INDENT

    novel_info = {
        "title": "大衍道君",
        "author": "虚云子",
        "genre": "仙侠修真",
        "description": "一朝顿悟，天地为炉。\n大道三千，吾执其一。",
    }
    chapters = [
        {
            "id": 1,
            "title": "青云宗外门",  # 故意不带第X章
            "number": 1,
            "words": 1500,
            "paragraphs": [
                "晨雾弥漫，青竹萧萧。",
                "少年手持铁剑，立于崖坪之上。",
            ],
        },
        {
            "id": 2,
            "title": "第二章 剑气如霜",  # 自带第X章
            "number": 2,
            "words": 1800,
            "paragraphs": [
                "剑鸣若龙吟。",
            ],
        },
    ]

    # 1. 测试番茄格式
    txt_fanqie = ManuscriptExportService._render_txt_platform(
        novel_info=novel_info,
        chapters=chapters,
        platform="fanqie",
        include_synopsis=True,
    )
    # 标题自动补齐
    assert "第1章 青云宗外门" in txt_fanqie
    assert "第二章 剑气如霜" in txt_fanqie
    # 段落缩进
    assert f"{FULL_WIDTH_INDENT}晨雾弥漫，青竹萧萧。" in txt_fanqie
    assert "书名：大衍道君" in txt_fanqie
    assert "作者：虚云子" in txt_fanqie

    # 2. 测试起点格式（3空行分隔）
    txt_qidian = ManuscriptExportService._render_txt_platform(
        novel_info=novel_info,
        chapters=chapters,
        platform="qidian",
        include_synopsis=False,
    )
    assert "书名：大衍道君" not in txt_qidian
    assert "\n\n\n" in txt_qidian
    assert "第1章 青云宗外门" in txt_qidian


def test_manuscript_export_epub_formatting():
    """验证 ManuscriptExportService 生成出版级标准 EPUB 电子书"""
    import io
    import zipfile
    from app.services.manuscript_export_service import ManuscriptExportService

    novel_info = {
        "title": "太初剑神",
        "author": "忘语",
        "genre": "仙侠修真",
        "description": "天道无情，万物刍狗。\n一剑断长生，独步九重天。",
    }
    chapters = [
        {
            "id": 1,
            "title": "第1章 剑冢少年",
            "number": 1,
            "words": 2000,
            "paragraphs": [
                "九峰如剑，直插云霄。",
                "少年一身布衣，背负残剑，缓缓登上青石阶梯。",
            ],
        },
        {
            "id": 2,
            "title": "第2章 拔剑试道",
            "number": 2,
            "words": 2200,
            "paragraphs": [
                "狂风卷起千重雪。",
            ],
        },
    ]

    epub_bytes = ManuscriptExportService._render_epub(
        novel_info=novel_info,
        chapters=chapters,
        total_words=4200,
        include_toc=True,
        include_synopsis=True,
        export_time="2026-11-20 21:00",
    )

    assert isinstance(epub_bytes, bytes)
    assert len(epub_bytes) > 0

    with zipfile.ZipFile(io.BytesIO(epub_bytes), "r") as zf:
        namelist = zf.namelist()
        # 1. 规范验证：mimetype 必须存在且是首项
        assert namelist[0] == "mimetype"
        assert zf.read("mimetype").decode("utf-8").strip() == "application/epub+zip"

        # 2. 容器与规范清单
        assert "META-INF/container.xml" in namelist
        assert "OEBPS/content.opf" in namelist
        assert "OEBPS/toc.ncx" in namelist
        assert "OEBPS/style.css" in namelist
        assert "OEBPS/cover.xhtml" in namelist
        assert "OEBPS/chapter_1.xhtml" in namelist
        assert "OEBPS/chapter_2.xhtml" in namelist

        # 3. 内容与元数据核验
        opf_content = zf.read("OEBPS/content.opf").decode("utf-8")
        assert "太初剑神" in opf_content
        assert "忘语" in opf_content

        ch1_content = zf.read("OEBPS/chapter_1.xhtml").decode("utf-8")
        assert "第1章 剑冢少年" in ch1_content
        assert "九峰如剑，直插云霄。" in ch1_content


def test_manuscript_export_typesetting_presets():
    """验证出版级版心预设（经典文学/现代小说/网文精排）在 EPUB 与 Word 中的自适应渲染"""
    import io
    import zipfile
    from app.services.manuscript_export_service import ManuscriptExportService

    novel_info = {
        "title": "版心度量测试",
        "author": "排版师",
        "genre": "文学",
        "description": "测试不同版心预设的样式度量。",
    }
    chapters = [
        {
            "id": 1,
            "title": "第1章 序言",
            "number": 1,
            "words": 500,
            "paragraphs": ["段落正文，测试文字呼吸感。"],
        }
    ]

    # 1. 经典文学预设
    epub_classic = ManuscriptExportService._render_epub(
        novel_info=novel_info,
        chapters=chapters,
        total_words=500,
        include_toc=False,
        include_synopsis=False,
        export_time="2026-11-20 23:00",
        typesetting_preset="classic",
    )
    with zipfile.ZipFile(io.BytesIO(epub_classic), "r") as zf:
        css = zf.read("OEBPS/style.css").decode("utf-8")
        assert "Songti" in css
        assert "line-height: 1.85" in css

    # 2. 现代小说预设
    epub_modern = ManuscriptExportService._render_epub(
        novel_info=novel_info,
        chapters=chapters,
        total_words=500,
        include_toc=False,
        include_synopsis=False,
        export_time="2026-11-20 23:00",
        typesetting_preset="modern",
    )
    with zipfile.ZipFile(io.BytesIO(epub_modern), "r") as zf:
        css = zf.read("OEBPS/style.css").decode("utf-8")
        assert "line-height: 1.75" in css

    # 3. 网文精排预设
    epub_compact = ManuscriptExportService._render_epub(
        novel_info=novel_info,
        chapters=chapters,
        total_words=500,
        include_toc=False,
        include_synopsis=False,
        export_time="2026-11-20 23:00",
        typesetting_preset="compact",
    )
    with zipfile.ZipFile(io.BytesIO(epub_compact), "r") as zf:
        css = zf.read("OEBPS/style.css").decode("utf-8")
        assert "line-height: 1.6" in css

    # 4. Word 文档自适应生成
    docx_bytes = ManuscriptExportService._render_docx(
        novel_info=novel_info,
        chapters=chapters,
        total_words=500,
        include_toc=True,
        include_synopsis=True,
        page_break=True,
        export_time="2026-11-20 23:00",
        typesetting_preset="modern",
    )
    assert isinstance(docx_bytes, bytes)
    assert len(docx_bytes) > 1000


