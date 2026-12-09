"""导出格式依赖缺失时的中性 503 映射（不得把包名透给前端）。"""
import sys

import pytest
from fastapi import HTTPException

NEUTRAL_DETAIL = "该导出格式暂不可用，请稍后再试"


def _assert_neutral_503(exc: HTTPException, leaked: tuple[str, ...] = ()) -> None:
    assert exc.status_code == 503
    assert exc.detail == NEUTRAL_DETAIL
    for token in ("No module named", "ImportError", *leaked):
        assert token not in str(exc.detail)


@pytest.mark.asyncio
async def test_book_manuscript_export_missing_docx_returns_neutral_503(monkeypatch):
    from app.api.book import ManuscriptExportRequest, export_manuscript_endpoint

    async def _boom(*args, **kwargs):
        raise ModuleNotFoundError("No module named 'docx'")

    monkeypatch.setattr(
        "app.services.manuscript_export_service.ManuscriptExportService.export", _boom
    )

    with pytest.raises(HTTPException) as exc_info:
        await export_manuscript_endpoint(
            ManuscriptExportRequest(novel_id="missing_dep_novel", format="docx")
        )
    _assert_neutral_503(exc_info.value, leaked=("docx",))


@pytest.mark.asyncio
async def test_novel_route_manuscript_export_missing_docx_returns_neutral_503(monkeypatch):
    from app.api.novel import NovelManuscriptExportRequest, export_novel_manuscript

    async def _boom(*args, **kwargs):
        raise ModuleNotFoundError("No module named 'docx'")

    monkeypatch.setattr(
        "app.services.manuscript_export_service.ManuscriptExportService.export", _boom
    )

    with pytest.raises(HTTPException) as exc_info:
        await export_novel_manuscript(
            "missing_dep_novel", NovelManuscriptExportRequest(format="docx")
        )
    _assert_neutral_503(exc_info.value, leaked=("docx",))


@pytest.mark.parametrize(
    "fmt,renderer_module",
    [
        ("docx", "app.reader_v2.services.docx_renderer"),
        ("xlsx", "app.reader_v2.services.xlsx_renderer"),
        ("pdf", "app.reader_v2.services.pdf_renderer"),
    ],
)
@pytest.mark.asyncio
async def test_series_bible_export_missing_dependency_returns_neutral_503(
    monkeypatch, fmt, renderer_module
):
    from app.reader_v2.api.routes.series_bible import SeriesBibleRequest, export_series_bible
    from app.reader_v2.services import series_bible_service as sbs

    async def _fake_collect_data(**kwargs):
        return sbs.SeriesBibleData(
            novel_title="依赖缺失回归",
            chapter_range=(1, 1),
            modules=["characters"],
        )

    monkeypatch.setattr(sbs, "collect_data", _fake_collect_data)
    # sys.modules 中置 None 会让 import 语句抛 ImportError，等价于依赖包未安装
    monkeypatch.setitem(sys.modules, renderer_module, None)

    with pytest.raises(HTTPException) as exc_info:
        await export_series_bible("missing_dep_novel", SeriesBibleRequest(format=fmt))
    _assert_neutral_503(exc_info.value, leaked=("docx", "openpyxl", "reportlab"))
