"""
书库导出/导入 API
提供 .lybook 格式的导出和导入功能
"""

import os
import logging
from pathlib import Path
from fastapi import APIRouter, HTTPException, UploadFile, File
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from typing import Optional

from app.core import locality
from app.core.config import settings
from app.services.book_exporter import BookExporter, export_novel, import_novel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/book", tags=["书库管理"])

# 导出文件下载路由（独立注册，路径 /api/exports/{filename}，供前端导出后直接下载）
exports_download_router = APIRouter(tags=["书库导出"])

ALLOWED_EXPORT_EXTS = {".lybook", ".docx", ".txt", ".md", ".zip", ".epub", ".lzhbook"}
MEDIA_TYPES = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".zip": "application/zip",
    ".lybook": "application/zip",
    ".epub": "application/epub+zip",
    ".lzhbook": "application/zip",
}


@exports_download_router.get("/exports/{filename}")
async def download_export_file(filename: str):
    """下载导出的排版稿件或 .lybook 备份文件。

    安全约束：校验文件后缀与路径，解析后的路径必须位于 exports 目录内（严格防路径穿越）。
    """
    name = Path(filename).name
    ext = Path(filename).suffix.lower()
    if name != filename or ext not in ALLOWED_EXPORT_EXTS:
        raise HTTPException(status_code=400, detail="非法的导出文件名")
    exports_dir = (settings.data_path / "exports").resolve()
    file_path = (exports_dir / name).resolve()
    # 同时允许 exports 根目录与其以作品名归档的子目录
    if not file_path.exists() or not file_path.is_file():
        candidates = list(exports_dir.glob(f"*/{name}"))
        if candidates and candidates[0].is_file():
            file_path = candidates[0].resolve()

    if not str(file_path).startswith(str(exports_dir)):
        raise HTTPException(status_code=400, detail="非法的导出文件路径")
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="导出文件不存在或已清理")
    return FileResponse(
        path=str(file_path),
        filename=name,
        media_type=MEDIA_TYPES.get(ext, "application/octet-stream"),
    )


# ========== 请求/响应模型 ==========

class ManuscriptExportRequest(BaseModel):
    """正文稿件标准化排版导出请求"""
    novel_id: str = Field(..., description="小说ID")
    format: str = Field("docx", description="导出格式: docx | txt | md | epub")
    platform: Optional[str] = Field(None, description="投稿平台格式: fanqie | qidian | qimao（指定后输出投稿专用TXT）")
    typesetting_preset: Optional[str] = Field("classic", description="版心排版预设: classic (经典文学) | modern (现代小说) | compact (网文精排)")
    include_toc: bool = Field(True, description="是否包含章节目录")
    include_synopsis: bool = Field(True, description="是否包含作品简介")
    page_break: bool = Field(True, description="Word 文档章节间是否分页")
    editorial_mode: Optional[str] = Field("clean", description="审校模式: clean (纯净终审出版稿) | annotated (审校双轨稿，保留批注)")
    chapter_ids: Optional[list[int]] = Field(None, description="指定导出的章节ID列表（为空则导出全书）")

class ExportRequest(BaseModel):
    """导出请求"""
    novel_id: str = Field(..., description="小说ID")


class ExportResponse(BaseModel):
    """导出响应"""
    code: int = Field(0, description="状态码")
    message: str = Field("success", description="状态消息")
    data: dict = Field(..., description="导出结果")


class ImportResponse(BaseModel):
    """导入响应"""
    code: int = Field(0, description="状态码")
    message: str = Field("success", description="状态消息")
    data: dict = Field(..., description="导入结果")


# ========== API 端点 ==========

@router.post("/export-manuscript")
async def export_manuscript_endpoint(req: ManuscriptExportRequest):
    """
    正文稿件标准化排版导出端点
    支持将全书或指定章节导出为规范排版的 Word (.docx)、纯文本带缩进 (.txt) 或 Markdown (.md)。
    """
    try:
        from app.services.manuscript_export_service import ManuscriptExportService
        result = await ManuscriptExportService.export(
            novel_id=req.novel_id,
            export_format=req.format,
            include_toc=req.include_toc,
            include_synopsis=req.include_synopsis,
            page_break=req.page_break,
            chapter_ids=req.chapter_ids,
            platform=req.platform,
            typesetting_preset=req.typesetting_preset or "classic",
            editorial_mode=req.editorial_mode or "clean",
        )
        return {
            "code": 0,
            "message": "success",
            "data": result,
        }
    except ImportError as e:
        # 依赖缺失（如 python-docx/openpyxl/reportlab）时不得把包名透给用户
        logger.error(f"[ManuscriptExport] 导出依赖缺失: {e}")
        raise HTTPException(status_code=503, detail="该导出格式暂不可用，请稍后再试")
    except ValueError as e:
        logger.warning(f"[ManuscriptExport] 参数校验失败: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[ManuscriptExport] 导出异常: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"正文排版导出失败: {str(e)}")


@router.post("/export", response_model=ExportResponse)
async def export_book(request: ExportRequest):
    """
    导出小说为 .lybook 格式

    - **novel_id**: 要导出的小说ID

    返回导出的文件路径和下载信息
    """
    try:
        exporter = BookExporter()
        file_path = await exporter.export(request.novel_id)

        return ExportResponse(
            code=0,
            message="success",
            data={
                "novel_id": request.novel_id,
                "file_path": file_path,
                "filename": Path(file_path).name,
            },
        )
    except ValueError as e:
        logger.warning(f"[BookExport] 导出失败: {e}")
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"[BookExport] 导出异常: {e}")
        raise HTTPException(status_code=500, detail=f"导出失败: {str(e)}")


@router.post("/import", response_model=ImportResponse)
async def import_book(file: UploadFile = File(...)):
    """
    导入 .lybook 文件

    - **file**: .lybook 格式的 ZIP 文件

    返回导入的小说ID和基本信息
    """
    try:
        # 验证文件类型
        filename = file.filename or ""
        if not filename.endswith(".lybook"):
            raise HTTPException(status_code=400, detail="仅支持 .lybook 格式文件")

        # 验证文件大小 (50MB)
        content = await file.read()
        if len(content) > 50 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="文件大小不能超过 50MB")

        # 保存到临时文件（落点固定在本软件目录内：审计 A6 / 规矩 D-25）
        temp_dir = locality.tmp_dir()
        temp_path = temp_dir / f"import_{os.urandom(8).hex()}.lybook"
        with open(temp_path, "wb") as f:
            f.write(content)

        try:
            result = await import_novel(str(temp_path))
            return ImportResponse(
                code=0,
                message="success",
                data=result,
            )
        finally:
            # 清理临时文件
            if temp_path.exists():
                temp_path.unlink()

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[BookImport] 导入异常: {e}")
        raise HTTPException(status_code=500, detail=f"导入失败: {str(e)}")


# ========== 全维度极端容灾热快照归档与恢复端点 (K.1 & K.2) ==========

@router.post("/novels/{novel_id}/archive")
async def create_novel_snapshot_archive(novel_id: str):
    """
    一键生成指定作品的全维度极端容灾热快照归档包 (.lzhbook)。
    包含作品核心元数据、正文全部章节、大纲结构、人物档案、关系拓扑、伏笔、因果链与 SHA256 防篡改散列清单。
    """
    try:
        from app.services.novel_snapshot_archive_service import NovelSnapshotArchiveService
        result = await NovelSnapshotArchiveService.archive(novel_id=novel_id)
        return {
            "code": 0,
            "message": "success",
            "data": result,
        }
    except ValueError as e:
        logger.warning(f"[SnapshotArchive] 参数校验失败: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"[SnapshotArchive] 归档异常: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"生成容灾快照失败: {str(e)}")


@router.post("/archive/verify")
async def verify_snapshot_archive(file: UploadFile = File(...)):
    """
    校验上传的 .lzhbook 快照归档文件的安全性与 SHA256 散列完整性。
    """
    try:
        filename = file.filename or ""
        if not (filename.endswith(".lzhbook") or filename.endswith(".lybook")):
            raise HTTPException(status_code=400, detail="仅支持 .lzhbook / .lybook 格式快照文件")

        content = await file.read()
        if len(content) > 100 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="文件大小不能超过 100MB")

        temp_dir = locality.tmp_dir()
        temp_path = temp_dir / f"verify_{os.urandom(8).hex()}.lzhbook"
        temp_path.write_bytes(content)

        try:
            from app.services.novel_snapshot_archive_service import NovelSnapshotArchiveService
            result = NovelSnapshotArchiveService.verify_archive(str(temp_path))
            return {
                "code": 0,
                "message": "success",
                "data": result,
            }
        finally:
            if temp_path.exists():
                temp_path.unlink()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[SnapshotVerify] 校验异常: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"快照校验失败: {str(e)}")


@router.post("/archive/restore")
async def restore_snapshot_archive(
    file: UploadFile = File(...),
    overwrite: bool = False,
):
    """
    从 .lzhbook 快照归档文件中还原作品及其全维度创作资产。
    支持事务隔离与损坏降级自愈。
    """
    try:
        filename = file.filename or ""
        if not (filename.endswith(".lzhbook") or filename.endswith(".lybook")):
            raise HTTPException(status_code=400, detail="仅支持 .lzhbook / .lybook 格式快照文件")

        content = await file.read()
        if len(content) > 100 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="文件大小不能超过 100MB")

        temp_dir = locality.tmp_dir()
        temp_path = temp_dir / f"restore_{os.urandom(8).hex()}.lzhbook"
        temp_path.write_bytes(content)

        try:
            from app.services.novel_snapshot_archive_service import NovelSnapshotArchiveService
            result = await NovelSnapshotArchiveService.restore_archive(
                file_path=str(temp_path),
                overwrite=overwrite,
            )
            return {
                "code": 0,
                "message": "success",
                "data": result,
            }
        finally:
            if temp_path.exists():
                temp_path.unlink()
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[SnapshotRestore] 恢复异常: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"快照还原失败: {str(e)}")


class BookPackRequest(BaseModel):
    mode: str = Field("long", description="long（长篇建书包）| short（短故事投稿包）")
    include_excerpt: bool = Field(
        False,
        description="是否把前 3 章每章前 600 字带入模型；默认关，正文不自动进模型，须用户显式开启",
    )
    platform: str = Field("unknown", description="qidian|fanqie|qimao|jjwxc|feilu|unknown")
    author_stage: str = Field("new", description="new|signed|veteran|unknown")


_BOOK_PACK_PLATFORMS = {"qidian", "fanqie", "qimao", "jjwxc", "feilu", "unknown"}
_BOOK_PACK_STAGES = {"new", "signed", "veteran", "unknown"}
_BOOK_PACK_TITLE_TYPES = ["清晰型", "反差型", "疑问递进型", "妙手偶得型", "半同人型"]
# 合同 §4.2 评分表分项上限（后端只钳制范围，不自创评分逻辑）
_BOOK_PACK_SCORE_CAPS = {
    "hook": 20,
    "genre_signal": 20,
    "information": 15,
    "selling_point": 15,
    "differentiation": 10,
    "pronounceability": 10,
    "tone_consistency": 10,
}
_BOOK_PACK_MISSING_EVIDENCE = {
    "fanqie": "番茄编辑一手材料缺失：现有为官方课堂口径（合同 v2 F 级），验证期等节点可能随平台调整，不承诺流量；编辑审稿口径仍非一手。",
    "jjwxc": "晋江编辑一手材料缺失：本合同编辑材料以起点为主，涉及晋江收藏与频道规则只能给通用判断，不编平台阈值与热词。",
}


def _book_pack_excerpt(ch_rows) -> str:
    """前 3 章、每章前 600 字、总截断 1800 字。预览与进 prompt 用同一函数，保证一致。"""
    return "\n\n".join(
        f"{r[0] or ''}\n{(r[1] or '')[:600]}" for r in ch_rows if (r[1] or "").strip()
    )[:1800]


async def _book_pack_rows(novel_id: str):
    from app.core.database import get_standalone_db

    db = await get_standalone_db()
    try:
        cur = await db.execute(
            "SELECT id, title, genre, description FROM novels WHERE id = ? LIMIT 1",
            (str(novel_id),),
        )
        n_row = await cur.fetchone()
        if not n_row:
            raise HTTPException(status_code=404, detail="作品不存在")
        # chapters 真列名是 chapter_number（写 chapter_num 会整接口 500，质量环 P0-4）
        ch_cur = await db.execute(
            "SELECT title, content FROM chapters WHERE novel_id = ? ORDER BY chapter_number ASC, id ASC LIMIT 3",
            (str(novel_id),),
        )
        ch_rows = await ch_cur.fetchall()
    except HTTPException:
        raise
    except Exception as e:
        # 失败明示根因，不让全局安全网吞成「服务器内部错误」无从排查
        logger.error(f"[BookPack] 读取作品/章节失败 novel={novel_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"建书包读取作品失败：{e}")
    finally:
        await db.close()
    return n_row, ch_rows


@router.get("/novels/{novel_id}/book-pack/excerpt-preview")
async def book_pack_excerpt_preview_endpoint(novel_id: str):
    """生成前预览：将带入模型的前 3 章节选原文（与开启开关后进 prompt 的片段逐字一致）。"""
    _n_row, ch_rows = await _book_pack_rows(novel_id)
    excerpt = _book_pack_excerpt(ch_rows)
    return {
        "code": 0,
        "message": "success",
        "data": {
            "novel_id": str(novel_id),
            "chapter_count": len([r for r in ch_rows if (r[1] or "").strip()]),
            "per_chapter_chars": 600,
            "excerpt": excerpt,
            "excerpt_chars": len(excerpt),
        },
    }


def _clamp_book_pack_scores(raw_scores, titles):
    """结构校验+分值钳制：5 条与 titles 对齐，五种取法按序标注，总分=分项和钳 0-100。"""
    raw_list = raw_scores if isinstance(raw_scores, list) else []
    out = []
    for idx, title in enumerate(titles[:5]):
        raw = raw_list[idx] if idx < len(raw_list) and isinstance(raw_list[idx], dict) else {}
        scores = {}
        for key, cap in _BOOK_PACK_SCORE_CAPS.items():
            try:
                val = float(raw.get(key, 0) or 0)
            except (TypeError, ValueError):
                val = 0.0
            scores[key] = int(max(0, min(cap, round(val))))
        out.append(
            {
                "title": title,
                "type": str(raw.get("type") or _BOOK_PACK_TITLE_TYPES[idx]),
                "scores": scores,
                "total": int(max(0, min(100, sum(scores.values())))),
                "expected_effect": str(raw.get("expected_effect") or "")[:120],
                "deduction_reason": str(raw.get("deduction_reason") or "")[:200],
            }
        )
    return out


def _clamp_book_pack_synopsis_checks(raw_checks, synopses, excerpt_included: bool):
    """逐版检查结构钳制；关正文时「与开篇统一」强制标未检，不假装检过。"""
    raw_list = raw_checks if isinstance(raw_checks, list) else []
    out = []
    for idx in range(len(synopses[:3])):
        raw = raw_list[idx] if idx < len(raw_list) and isinstance(raw_list[idx], dict) else {}
        issues = []
        for it in raw.get("issues") or []:
            if not isinstance(it, dict):
                continue
            level = str(it.get("level") or "P2").upper()
            if level not in ("P0", "P1", "P2"):
                level = "P2"
            issues.append(
                {
                    "level": level,
                    "rule": str(it.get("rule") or "")[:80],
                    "evidence": str(it.get("evidence") or "")[:200],
                    "fix": str(it.get("fix") or "")[:200],
                }
            )
        out.append(
            {
                "synopsis_index": idx,
                "issues": issues[:8],
                "opening_consistency": (
                    str(raw.get("opening_consistency") or "已检")[:40]
                    if excerpt_included
                    else "未检（缺正文证据）"
                ),
            }
        )
    return out


def _wangwen_packaging_checks(title, intro, tags, genre):
    try:
        from app.core.wangwen_checks import check_packaging
        return check_packaging(title or "", intro or "", tags or [], genre or "")
    except Exception:
        return []


async def _wangwen_verification(novel_id, platform):
    """作品总字数→番茄验证期节点提醒（合同 v2 检查项14，课堂口径）。"""
    if platform != "fanqie":
        return None
    try:
        from app.core.database import get_standalone_db
        from app.core.wangwen_checks import verification_milestone
        db = await get_standalone_db()
        try:
            cur = await db.execute(
                "SELECT COALESCE(SUM(LENGTH(content)),0) FROM chapters WHERE novel_id = ?",
                (str(novel_id),),
            )
            row = await cur.fetchone()
        finally:
            await db.close()
        return verification_milestone(int(row[0] or 0), platform)
    except Exception:
        return None


def _extract_book_pack_json(out):
    """从模型输出里提取建书包 JSON：容忍推理泄漏/代码围栏/前后废话。

    旧实现 re.search(r"\\{[\\s\\S]*\\}") 贪婪匹配首尾大括号，模型在 JSON 前后
    多写一段带 {} 的推理就整段解析失败 → 静默降级规则版。改为逐个平衡
    大括号候选解析，取带 titles/synopses 的那个。
    """
    import json as _json

    if not isinstance(out, str) or "{" not in out:
        return None
    text = out.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        parsed = _json.loads(text)
        if isinstance(parsed, dict) and (parsed.get("titles") or parsed.get("synopses")):
            return parsed
    except Exception:
        pass
    for start in (i for i, ch in enumerate(text) if ch == "{"):
        depth = 0
        in_str = False
        esc = False
        for end in range(start, len(text)):
            ch = text[end]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        parsed = _json.loads(text[start:end + 1])
                    except Exception:
                        break
                    if isinstance(parsed, dict) and (parsed.get("titles") or parsed.get("synopses")):
                        return parsed
                    break
    return None


@router.post("/novels/{novel_id}/book-pack")
async def generate_book_pack_endpoint(novel_id: str, req: Optional[BookPackRequest] = None):
    """一键建书包：按网文认知合同 §4.2/§4.3/§5 生成 5 书名（五种取法+100 分评分）
    + 3 版简介（逐版检查）+ 标签。正文默认不带入，include_excerpt 显式开启才拼节选。"""
    import json as _json
    import re as _re

    mode = ((req.mode if req else "long") or "long").strip()
    if mode not in ("long", "short"):
        mode = "long"
    include_excerpt = bool(req.include_excerpt) if req else False
    platform = ((req.platform if req else "unknown") or "unknown").strip().lower()
    if platform not in _BOOK_PACK_PLATFORMS:
        platform = "unknown"
    author_stage = ((req.author_stage if req else "new") or "new").strip().lower()
    if author_stage not in _BOOK_PACK_STAGES:
        author_stage = "new"
    missing_evidence = (
        [_BOOK_PACK_MISSING_EVIDENCE[platform]] if platform in _BOOK_PACK_MISSING_EVIDENCE else []
    )

    n_row, ch_rows = await _book_pack_rows(novel_id)
    novel_title = n_row[1] or "未命名作品"
    genre = n_row[2] or "网文"
    desc = n_row[3] or ""
    excerpt = _book_pack_excerpt(ch_rows) if include_excerpt else ""

    # 保底结果（无模型/超时）：同样受合同约束——书名带品类信号、简介提炼卖点不写谜语，
    # 五种取法各一，评分标 source=fallback 的保守估分并写明扣分理由。
    base_name = novel_title[:10]
    fallback_titles = [
        f"{genre}：{base_name}"[:15],
        f"弃子{base_name}，全族悔疯了"[:15],
        f"{base_name}为何人人喊打"[:15],
        f"开局{base_name}逆天改命"[:15],
        f"从零开始的{base_name}"[:15],
    ]
    fallback_synopses = [
        (desc or f"【{genre}·强冲突开局】{novel_title}，一朝变故打破平静，主角手握底牌步步逆袭，揭开尘封真相。").strip()[:260],
        f"所有人都以为他只是个弃子，直到那天真相揭开，曾经轻视他的人排队认错。{genre}反转爽文，主角当场打脸、步步登顶。"[:260],
        f"如果重来一次，绝不再退让半步。{genre}热血爽文，主角开局立威、仇敌上门送脸，节奏紧凑无尿点。"[:260],
    ]
    fallback_tags = [t for t in [genre, "强冲突", "快节奏", "反转", "无敌流" if mode == "long" else "短篇爽文"] if t][:5]
    fallback_scores = [
        {
            "title": t,
            "type": _BOOK_PACK_TITLE_TYPES[i],
            "scores": {"hook": 10, "genre_signal": 14, "information": 9, "selling_point": 10,
                       "differentiation": 4, "pronounceability": 7, "tone_consistency": 7},
            "expected_effect": "规则版保底：带品类信号与卖点直给，先保证能被目标读者识别。",
            "deduction_reason": "规则版估分：钩子与差异化偏弱，卖点直给未拉满，建议模型生成后复评。",
        }
        for i, t in enumerate(fallback_titles)
    ]
    # _clamp 期望分项在顶层，保底分项摊平传入
    fallback_scores = [{**{k: v for k, v in fs.items() if k != "scores"}, **fs["scores"]} for fs in fallback_scores]
    fallback_checks = [
        {
            "synopsis_index": i,
            "issues": [{
                "level": "P2",
                "rule": "规则版保底",
                "evidence": "无模型生成，简介为模板拼装",
                "fix": "配置模型后重新生成并逐版复检卖点与开篇统一性",
            }],
            "opening_consistency": "已检" if include_excerpt else "未检（缺正文证据）",
        }
        for i in range(len(fallback_synopses))
    ]

    titles = fallback_titles
    synopses = fallback_synopses
    tags = fallback_tags
    title_scores = _clamp_book_pack_scores(fallback_scores, titles)
    synopsis_checks = _clamp_book_pack_synopsis_checks(fallback_checks, synopses, include_excerpt)
    source = "fallback"
    generation_error = None

    try:
        from app.core.contracts import load_contract_sections
        from app.core.llm_helper import call_llm

        contract_text = load_contract_sections(
            "domain/wangwen-cognition.md",
            ["### 4.2 书名（评分 100）", "### 4.3 简介与封面", "### 4.10 运营、短故事与版权合规（v2 新增，F 级）", "## 5. 模型提示词片段（可直接嵌入）"],
        )
        excerpt_block = f"前3章节选（用户已显式开启带入）：\n{excerpt}" if include_excerpt else (
            "正文未带入（用户未开启）：简介检查的「与开篇统一」一项必须标未检，不得假装检过。"
        )
        prompt = (
            "你是梨白的网文编辑认知模块。严格按下方网文认知合同相关章节生成一键建书包。\n"
            f"平台：{platform}；作者阶段：{author_stage}；模式：{'短故事' if mode == 'short' else '长篇网文'}。\n"
            + ("该平台一手编辑材料缺失：只给通用判断，不编平台阈值、首秀/完读规则与热词。\n" if missing_evidence else "")
            + "新人阶段禁止无品类信号无信息量的玄虚短名，卖点必须直给；简介禁止谜语式，必须提炼卖点、含背景/主角/当前矛盾、"
              "配角反应与爽点预告；简介卖点与所带正文割裂判 P0 并指出证据。\n"
            "5 个候选书名按星河五种取法各一：清晰型、反差型、疑问递进型、妙手偶得型、半同人型，"
            "每个附 §4.2 七项评分（hook/20、genre_signal/20、information/15、selling_point/15、"
            "differentiation/10、pronounceability/10、tone_consistency/10）、一句话预期效果与扣分理由。\n"
            "3 版简介逐版过 §4.3 检查，每版附 issues（level P0/P1/P2、rule、evidence、fix）。\n"
            "严格输出 JSON：\n"
            '{"titles":["5个15字以内书名"],"title_scores":[{"type":"清晰型","hook":0,"genre_signal":0,'
            '"information":0,"selling_point":0,"differentiation":0,"pronounceability":0,"tone_consistency":0,'
            '"expected_effect":"","deduction_reason":""}],'
            '"synopses":["3版120-220字简介"],"synopsis_checks":[{"issues":[{"level":"P1","rule":"","evidence":"","fix":""}],'
            '"opening_consistency":"已检或未检（缺正文证据）"}],"tags":["5个标签"]}\n'
            f"原书名：{novel_title}\n题材：{genre}\n现有简介：{desc[:300]}\n{excerpt_block}\n\n"
            f"[网文认知合同·相关章节]\n{contract_text}"
        )
        out = await call_llm(
            messages=[{"role": "user", "content": prompt}],
            temperature=0.7,
            max_tokens=2200,
        )
        parsed = _extract_book_pack_json(out)
        if parsed is not None:
            got_titles = [str(t).strip()[:15] for t in parsed.get("titles") or [] if str(t).strip()][:5]
            got_synopses = [str(s).strip()[:320] for s in parsed.get("synopses") or [] if str(s).strip()][:3]
            if got_titles and got_synopses:
                titles = (got_titles + fallback_titles)[:5]
                synopses = (got_synopses + fallback_synopses)[:3]
                got_tags = [str(t).strip()[:16] for t in parsed.get("tags") or [] if str(t).strip()][:6]
                if got_tags:
                    tags = got_tags
                title_scores = _clamp_book_pack_scores(parsed.get("title_scores"), titles)
                synopsis_checks = _clamp_book_pack_synopsis_checks(
                    parsed.get("synopsis_checks"), synopses, include_excerpt
                )
                source = "model"
        if source != "model" and generation_error is None:
            generation_error = "模型未返回可解析的书名/简介 JSON，已降级为规则版保底（非模型生成）"
    except Exception as e:
        generation_error = f"模型生成失败，已降级为规则版保底（非模型生成）：{e}"
        logger.warning(f"[BookPack] LLM 生成建书包降级为规则版: {e}")

    return {
        "code": 0,
        "message": "success",
        "data": {
            "novel_id": str(novel_id),
            "mode": mode,
            "titles": titles,
            "synopses": synopses,
            "tags": tags,
            "title_scores": title_scores,
            "synopsis_checks": synopsis_checks,
            "platform": platform,
            "author_stage": author_stage,
            "missing_evidence": missing_evidence,
            "source": source,
            "generation_error": generation_error,
            "packaging_checks": _wangwen_packaging_checks(titles[0] if titles else novel_title,
                                                          synopses[0] if synopses else desc, tags, genre),
            "cover_checklist": ["书名最大、品类符号第二、笔名最小可辨",
                                "缩略图尺寸下能读出书名与品类",
                                "非模板封面（含书名笔名、无遮挡，验证期要求）",
                                "配色与品类情绪一致，与简介元素呼应/情绪同频/信息互补"],
            "verification_milestone": await _wangwen_verification(novel_id, platform),
            "excerpt_included": include_excerpt,
            "excerpt_chars": len(excerpt) if include_excerpt else 0,
        },
    }


async def _submission_precheck(novel_id: str) -> dict:
    """投稿前自查：机械查+人工清单（结尾三项/结构自查），不假成功。"""
    from app.core.database import get_standalone_db
    from app.services.guards.prose_checks import submission_precheck
    db = await get_standalone_db()
    try:
        cur = await db.execute(
            "SELECT chapter_number, title, content FROM chapters WHERE novel_id = ? "
            "ORDER BY chapter_number ASC, id ASC", (str(novel_id),))
        chapters = [{"chapter_number": r[0], "title": r[1] or "", "content": r[2] or ""}
                    for r in await cur.fetchall()]
        names: list = []
        try:
            cur = await db.execute(
                "SELECT name FROM characters WHERE novel_id = ?", (str(novel_id),))
            names = [r[0] for r in await cur.fetchall() if r[0]]
        except Exception:
            names = []  # 无人物表/列差异时明示为空，不编造
    finally:
        await db.close()
    return submission_precheck(chapters, known_names=names)


@router.post("/novels/{novel_id}/submission-precheck")
async def submission_precheck_endpoint(novel_id: str):
    report = await _submission_precheck(novel_id)
    return {"code": 0, "message": "success", "data": report}


@router.post("/novels/{novel_id}/submission-zip")
async def export_submission_zip_endpoint(novel_id: str):
    """
    一键导出带 900×1200 封面的投稿资料包 ZIP：
    1. 01_书名与简介.txt
    2. 02_全书正文_分卷排版.txt
    3. 03_全书正文.docx
    4. 04_封面_900x1200.jpg（若无封面自动生成 900×1200 规范底图）
    """
    import io
    import zipfile
    from datetime import datetime
    from app.core.database import get_standalone_db
    from app.services.manuscript_export_service import ManuscriptExportService

    db = await get_standalone_db()
    try:
        col_cur = await db.execute("PRAGMA table_info(novels)")
        novel_cols = {r[1] for r in await col_cur.fetchall()}
        cover_expr = "cover_url" if "cover_url" in novel_cols else ("cover" if "cover" in novel_cols else "''")
        cur = await db.execute(
            f"SELECT id, title, genre, description, {cover_expr} FROM novels WHERE id = ? LIMIT 1",
            (str(novel_id),),
        )
        n_row = await cur.fetchone()
        if not n_row:
            raise HTTPException(status_code=404, detail="作品不存在")
        novel_title = (n_row[1] or "未命名作品").strip()
        genre = (n_row[2] or "").strip()
        desc = (n_row[3] or "").strip()
        cover_ref = (n_row[4] or "").strip()
    finally:
        await db.close()

    # 1. 生成规范 TXT 与 Word（复用 ManuscriptExportService）
    txt_res = await ManuscriptExportService.export(novel_id=str(novel_id), export_format="txt", platform="fanqie")
    docx_res = await ManuscriptExportService.export(novel_id=str(novel_id), export_format="docx", platform="fanqie")

    txt_path = Path(txt_res.get("filepath") or txt_res.get("file_path") or "")
    docx_path = Path(docx_res.get("filepath") or docx_res.get("file_path") or "")

    # 2. 生成 900×1200 封面 JPG（优先缩放已有封面，否则 Pillow 生成规范纯色封面）
    cover_bytes = b""
    try:
        from PIL import Image, ImageDraw
        img = None
        if cover_ref:
            candidate = Path(cover_ref)
            if not candidate.is_absolute():
                candidate = Path(__file__).resolve().parents[2] / cover_ref.lstrip("/\\")
            if candidate.exists() and candidate.is_file():
                img = Image.open(candidate).convert("RGB")
        if img is None:
            img = Image.new("RGB", (900, 1200), color=(34, 42, 58))
            draw = ImageDraw.Draw(img)
            draw.rectangle([(48, 48), (852, 1152)], outline=(196, 164, 108), width=4)
        else:
            # 居中裁剪并缩放至 900x1200
            target_ratio = 900 / 1200
            w, h = img.size
            cur_ratio = w / max(1, h)
            if cur_ratio > target_ratio:
                new_w = int(h * target_ratio)
                left = (w - new_w) // 2
                img = img.crop((left, 0, left + new_w, h))
            else:
                new_h = int(w / target_ratio)
                top = (h - new_h) // 2
                img = img.crop((0, top, w, top + new_h))
            img = img.resize((900, 1200), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=92)
        cover_bytes = buf.getvalue()
    except Exception as e:
        logger.warning(f"[SubmissionZip] 封面处理降级: {e}")

    # 下载端点 /api/exports/{filename} 读 settings.data_path/exports；此前 zip 写
    # backend/exports，download_url 必 404。写读必须同目录。
    exports_dir = settings.data_path / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    safe_title = "".join(c for c in novel_title if c not in r'\/:*?"<>|')[:30] or "novel"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_name = f"{safe_title}_投稿资料包_{ts}.zip"
    zip_path = exports_dir / zip_name

    intro_text = (
        "说明：本包为通用投稿包（番茄口径正文 + 900×1200 封面），不是 7 平台导出；"
        "各平台尺寸与体积上限请走封面/导出功能按平台生成。\n\n"
        f"书名：{novel_title}\n"
        f"题材：{genre or '未分类'}\n"
        f"导出时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n"
        f"【作品简介】\n{desc or '（尚未填写简介）'}\n"
    )

    files_included: List[str] = []
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("01_书名与简介.txt", intro_text.encode("utf-8"))
        files_included.append("01_书名与简介.txt")
        if txt_path.exists():
            zf.write(txt_path, arcname="02_全书正文_分卷排版.txt")
            files_included.append("02_全书正文_分卷排版.txt")
        if docx_path.exists():
            zf.write(docx_path, arcname="03_全书正文.docx")
            files_included.append("03_全书正文.docx")
        if cover_bytes:
            zf.writestr("04_封面_900x1200.jpg", cover_bytes)
            files_included.append("04_封面_900x1200.jpg")
        try:
            from app.services.guards.prose_checks import precheck_report_text
            report = await _submission_precheck(str(novel_id))
            zf.writestr("05_投稿前自查.txt", precheck_report_text(report).encode("utf-8"))
            files_included.append("05_投稿前自查.txt")
        except Exception as e:
            logger.warning(f"[SubmissionZip] 投稿前自查生成失败（不阻断打包）: {e}")

    return {
        "code": 0,
        "message": "success",
        "data": {
            "novel_id": str(novel_id),
            "filename": zip_name,
            "file_path": str(zip_path),
            "download_url": f"/api/exports/{zip_name}",
            "size_bytes": zip_path.stat().st_size,
            "files": files_included,
            "cover_size": "900x1200" if cover_bytes else None,
            "note": "通用投稿包（番茄口径正文 + 900×1200 封面），不是 7 平台导出；各平台尺寸请走封面/导出功能按平台生成。",
        },
    }
