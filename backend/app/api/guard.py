"""
Guard 检测 API - 从 Novel-Forge 移植
提供文本质量检测接口，集成反AI腔、幻觉拦截、水文检测等Guard
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
import logging

from ..services.guards.guard_registry import run_guard
from ..services.guards_local import GUARDS

logger = logging.getLogger(__name__)


router = APIRouter(prefix="/guard", tags=["Guard检测"])


# B4：guard 域已直连本地实现（`GUARDS` 就是 `GuardService`），
# 内核 guards 服务的取值 + 空值回退链在本文件已不存在。


# ========== 请求模型 ==========

class GuardCheckRequest(BaseModel):
    """Guard 检测请求"""
    text: str = Field(..., description="待检测的文本内容")
    chapter_no: int = Field(1, description="章节号")
    mode: str = Field("standard", description="检查模式: draft/standard/submission")
    guard_names: Optional[List[str]] = Field(None, description="指定运行的Guard列表，None则运行模式对应的所有Guard")
    
    # 可选的上下文信息
    known_characters: Optional[Dict[str, Any]] = Field(None, description="已知角色状态")
    known_settings: Optional[List[str]] = Field(None, description="已知设定列表")
    active_threads: Optional[List[Dict[str, Any]]] = Field(None, description="活跃伏笔列表")
    previous_chapter_state: Optional[Dict[str, Any]] = Field(None, description="上一章状态快照")


class GuardCheckResponse(BaseModel):
    """Guard 检测响应"""
    status: str = Field(..., description="总体状态: pass/warning/fail")
    mode: str = Field(..., description="检查模式")
    score: float = Field(..., description="平均得分 (0-100)")
    guards_run: int = Field(..., description="运行的Guard数量")
    findings: List[Dict[str, Any]] = Field(..., description="检测发现列表")
    findings_count: Dict[str, int] = Field(..., description="各级别发现数量")
    summary: str = Field(..., description="检测摘要")


class GuardListResponse(BaseModel):
    """Guard 列表响应"""
    guards: List[Dict[str, Any]] = Field(..., description="Guard列表")
    modes: Dict[str, Dict[str, Any]] = Field(..., description="检查模式列表")


class MemeCheckRequest(BaseModel):
    """梗过度检测请求"""
    text: str = Field(..., description="待检测的文本内容")
    stage: Optional[str] = Field("standard", description="创作阶段: draft/standard/submission")
    chapter_history: Optional[List[str]] = Field(None, description="最近章节文本列表，用于检测连续无梗")


class MemeCheckResponse(BaseModel):
    """梗过度检测响应"""
    passed: bool = Field(..., description="是否通过检测")
    density: float = Field(..., description="梗密度 (个/千字)")
    flat_chapters: int = Field(..., description="连续无梗章节数")
    warnings: List[str] = Field(default_factory=list, description="警告信息列表")
    findings: List[Dict[str, Any]] = Field(default_factory=list, description="检测发现列表")
    summary: str = Field(..., description="检测摘要")


# ========== API 端点 ==========

@router.post("/check", response_model=GuardCheckResponse)
async def check_text_quality(request: GuardCheckRequest):
    """
    运行 Guard 检测，检查文本质量
    
    - **text**: 待检测的文本内容
    - **chapter_no**: 章节号
    - **mode**: 检查模式 (draft/standard/submission)
    - **guard_names**: 指定运行的Guard列表（可选）
    
    返回检测结果，包含总体状态、得分、发现列表等
    """
    try:
        result = GUARDS.run_guards(
            text=request.text,
            chapter_no=request.chapter_no,
            mode=request.mode,
            guard_names=request.guard_names,
            known_characters=request.known_characters,
            known_settings=request.known_settings,
            active_threads=request.active_threads,
            previous_chapter_state=request.previous_chapter_state,
        )
        
        return GuardCheckResponse(
            status=result["status"],
            mode=result["mode"],
            score=result["score"],
            guards_run=result["guards_run"],
            findings=result["findings"],
            findings_count=result["findings_count"],
            summary=result["summary"],
        )
    except Exception as e:
        return GuardCheckResponse(
            status="error",
            mode=request.mode,
            score=0,
            guards_run=0,
            findings=[{
                "level": "error",
                "category": "system",
                "message": f"Guard检测失败: {str(e)}",
            }],
            findings_count={"error": 1, "warning": 0, "info": 0},
            summary=f"Guard检测失败: {str(e)}",
        )


@router.get("/list", response_model=GuardListResponse)
async def get_guard_list():
    """
    获取所有已注册的 Guard 列表和检查模式

    返回 Guard 列表和模式配置
    """
    guards = GUARDS.list_guards()
    modes = GUARDS.modes()
    return GuardListResponse(
        guards=guards,
        modes=modes,
    )


@router.post("/meme-check", response_model=MemeCheckResponse)
async def check_meme_overuse(request: MemeCheckRequest):
    """
    梗过度检测接口

    检测文本中梗密度是否过高，以及连续无梗章节数是否过多。

    - **text**: 待检测的文本内容
    - **stage**: 创作阶段 (draft/standard/submission)
    - **chapter_history**: 最近章节文本列表（可选，用于检测连续无梗）

    返回梗密度、连续无梗章节数、警告信息等
    """
    try:
        result = GUARDS.run_meme_overuse(
            text=request.text,
            stage=request.stage,
            chapter_history=request.chapter_history,
        )

        return MemeCheckResponse(
            passed=result["status"] == "pass",
            density=result["metrics"]["density"],
            flat_chapters=result["metrics"]["flat_chapters"],
            warnings=[f["message"] for f in result["findings"] if f["level"] == "warning"],
            findings=result["findings"],
            summary=result["summary"],
        )
    except Exception as e:
        return MemeCheckResponse(
            passed=False,
            density=0.0,
            flat_chapters=0,
            warnings=[f"梗过度检测失败: {str(e)}"],
            findings=[{
                "level": "error",
                "category": "system",
                "message": f"梗过度检测失败: {str(e)}",
            }],
            summary=f"梗过度检测失败: {str(e)}",
        )


# ========== ProseForge Guard Extensions ==========

class GuardRunLevelRequest(BaseModel):
    """按层级运行守卫请求"""
    text: str
    chapter_no: int = 1
    level: int = 1


@router.get("/modes")
async def list_guard_modes():
    """列出所有守卫运行模式"""
    _modes = GUARDS.modes()
    modes = {
        k: {"name": v["name"], "description": v["description"], "guard_count": len(v["guards"])}
        for k, v in _modes.items()
    }
    return {"code": 0, "message": "success", "data": modes}


@router.post("/run-level")
async def run_guard_by_level(req: GuardRunLevelRequest):
    """按层级运行守卫：level 是"严格程度"，取该层级**及以下**的全部守卫。

    此前写成 `== req.level`，于是 level=3（严格）只跑 2 个 level-3 守卫，
    把反AI腔/水文/幻觉/套话句/情绪总结句等 23 个全跳过——用户点"严格检查"
    看到的反而是最少的检查。守卫全是本地启发式，放宽层级只花 CPU，不产生调用费用。
    """
    _registry = GUARDS.registry()
    matching = [k for k, v in _registry.items() if v.get("level", 1) <= req.level]
    result = GUARDS.run_guards(
        text=req.text,
        chapter_no=req.chapter_no,
        guard_names=matching,
    )
    return {"code": 0, "message": "success", "data": result}


@router.post("/run-single")
async def run_single_guard_endpoint(req: GuardCheckRequest):
    """运行单个守卫"""
    if not req.guard_names or len(req.guard_names) != 1:
        raise HTTPException(status_code=400, detail="guard_names 必须恰好包含一个守卫名称")
    result = GUARDS.run_guard(req.guard_names[0], req.text, req.chapter_no)
    return {"code": 0, "message": "success", "data": result}


# ========== 仿写查重（source_overlap） ==========

class SourceOverlapRequest(BaseModel):
    """仿写查重请求：拿稿子去比对标书的原文与专名表"""
    text: str = Field(..., description="待检测的稿子（正文/大纲/简介均可）")
    chapter_no: int = 1
    book_ids: List[str] = Field(default_factory=list, description="拆书结果 book_id 列表")
    novel_ids: List[str] = Field(default_factory=list, description="直接指定本地正文 novel_id 列表")
    min_run: int = Field(12, description="小于此字数的连续相同不报")
    risk_run: int = Field(30, description="达到此字数的连续相同判 fail（提示词里立的红线）")


@router.post("/source-overlap")
async def check_source_overlap(req: SourceOverlapRequest):
    """仿写查重：最长连续相同字数 + 对标专名重合。纯算术，不调模型。

    来源解析在后端做：book_id → 拆书 coverage（专名表 + novel_id）→ 本地正文。
    前端不需要、也不该把整本对标原文经 axios 传一遍。
    """
    from app.services.source_overlap import collect_proper_nouns
    from app.api.v1.inspiration import load_deconstruct_record

    if not req.book_ids and not req.novel_ids:
        raise HTTPException(status_code=400, detail="book_ids / novel_ids 至少要给一个")

    targets: List[Dict[str, Any]] = []
    missing_text: List[str] = []

    for bid in req.book_ids:
        rec = load_deconstruct_record(bid)
        cov = (rec or {}).get("coverage") or {}
        if not cov:
            missing_text.append(f"{bid}（无拆书记录）")
            continue
        book = str((rec.get("meta") or {}).get("name") or bid)
        nid = cov.get("novel_id")
        text = await _load_local_novel_text(nid) if nid else ""
        if not text:
            missing_text.append(f"《{book}》（本地无留存正文）")
        targets.append({
            "book": book,
            "text": text,
            "nouns": collect_proper_nouns(cov),
        })

    for nid in req.novel_ids:
        text = await _load_local_novel_text(nid)
        if not text:
            missing_text.append(f"{nid}（本地无留存正文）")
            continue
        targets.append({"book": nid, "text": text, "nouns": []})

    result = run_guard(
        "source_overlap",
        req.text,
        req.chapter_no,
        overlap_targets=targets,
        min_run=req.min_run,
        risk_run=req.risk_run,
    )
    result["missing_text"] = missing_text
    return {"code": 0, "message": "success", "data": result}


async def _load_local_novel_text(novel_id: str) -> str:
    """取本地留存的对标整本正文（拆书不把全文写进 coverage，但整本一直在 novel 库）。"""
    try:
        from app.services.novel_database import get_novel_database
        return await get_novel_database().get_novel_full_text(novel_id) or ""
    except Exception as e:
        logger.error(f"[Guard] 读取对标正文失败 {novel_id}: {e}")
        return ""


class AestheticInspectRequest(BaseModel):
    """微观文字美学审读请求"""
    text: str = Field(..., description="待审读的正文内容")
    chapter_no: Optional[int] = Field(1, description="章节序号")
    novel_id: Optional[str] = Field(None, description="所属小说ID")
    whitelist_patterns: Optional[List[str]] = Field(default=None, description="用户自定义白名单/免检词或模式")


@router.post("/aesthetic/inspect")
async def inspect_text_micro_aesthetic(req: AestheticInspectRequest):
    """
    微观文字美学专项审读
    针对 WinkNovel 6大专项矩阵，精准扫描：
    1. 角色声音同质化（千人一面对白）
    2. 句式同构率（连续段落同模排比八股文）
    3. 段首高频复现（连环撞车与过度套话起笔）
    支持用户自定义免检白名单（whitelist_patterns），解决网文常用特定描写与角色名字被误报为“AI味”的问题 (G-30 闭环)。
    """
    try:
        from app.services.micro_aesthetic_service import MicroAestheticService
        result = MicroAestheticService.audit_text(req.text, whitelist_patterns=req.whitelist_patterns)
        return {
            "code": 0,
            "message": "success",
            "data": result
        }
    except Exception as e:
        logger.error(f"[Guard] 微观文字美学审读异常: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"微观审读失败: {str(e)}")
