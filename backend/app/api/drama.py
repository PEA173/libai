"""漫剧工坊 API（/api/creative/drama/*）

规则 A 消融：挂在 creative 业务域下，不开 /api/drama/* 独立前缀。
规则 C/D：本模块不含任何 LLM/生图调用；内容自动化与生成端点在批 2 后半、批 4 加入时
必须走 llm_helper 与现有图像/视频代理，并用前端 aiClient。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.drama import adaptation as adapt
from app.services.drama import projects as svc

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/creative/drama", tags=["漫剧工坊"])


def _ok(data: Any) -> Dict[str, Any]:
    return {"code": 0, "message": "success", "data": data}


class RightsIn(BaseModel):
    rights_holder: str = ""
    authorization_type: str = ""
    evidence_path: str = ""
    scope: str = ""
    territory: str = "CN"
    media_type: str = "comic_drama"
    start_at: int = 0
    end_at: int = 0
    verification_status: str = "unverified"


class ProjectCreate(BaseModel):
    source_type: str = Field(..., description="novel | ranking | import")
    novel_id: str = ""
    book_id: str = ""
    filename: str = ""
    content: str = ""
    aspect_ratio: str = "9:16"
    target_episode_seconds: int = 120
    target_total_seconds: int = 7200
    rights_status: str = "unknown"
    budget_cents: int = 0
    rights: Optional[RightsIn] = None


@router.get("/sources/novels")
async def list_novel_sources(limit: int = 100):
    """A 源候选：站内已有作品"""
    try:
        return _ok(await svc.list_novel_sources(limit))
    except Exception as exc:
        logger.error("[漫剧工坊] 读取站内作品失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"读取站内作品失败：{exc}") from exc


class AvailabilityIn(BaseModel):
    book_ids: List[str] = Field(default_factory=list, description="榜上 book_id 列表，最多 50")


@router.post("/sources/ranking/availability")
async def ranking_availability(body: AvailabilityIn):
    """批量探测：榜上这些书在本地有没有正文（决定卡片上能不能点「用它立项」）。

    匹配规则只有一份（`find_local_novel`），所以这里收 book_id 列表由后端算，
    不把 titles 丢给前端自己拼 —— 两处各写一遍匹配就是两个真相。
    榜单本身**不在这里读**：前端复用 services/rankingApi（四级降级 + isFresh/dataAsOf 同一份）。
    """
    ids = [str(b) for b in (body.book_ids or [])[:50]]
    items: List[Dict[str, Any]] = []
    try:
        for book_id in ids:
            try:
                source = await svc.resolve_ranking_source(book_id)
            except ValueError:
                continue  # 榜上查不到的 id 直接跳过，不让一本书的缺失拖红整批
            items.append({
                "book_id": book_id,
                "has_text": bool(source["has_text"]),
                "text_complete": bool(source["text_complete"]),
                "novel_id": source["novel_id"] or None,
                "store": source["text_store"] or None,
                "chapter_count": source["chapter_count"],
                "missing_chapters": source["missing_chapters"],
                "library_status": source.get("library_status") or "",
            })
    except Exception as exc:
        logger.error("[漫剧工坊] 批量探测正文失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"批量探测正文失败：{exc}") from exc
    return _ok({"items": items, "requested": len(ids), "resolved": len(items)})


@router.post("/projects/{project_id}/link-text")
async def link_text(project_id: str):
    """抓完正文后重新绑定（幂等：已绑定直接返回 already=true，不重复探测）"""
    try:
        result = await svc.link_project_text(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.error("[漫剧工坊] 正文绑定失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"正文绑定失败：{exc}") from exc
    return _ok(result)


@router.post("/projects")
async def create_project(body: ProjectCreate):
    """三源立项：源必须真实存在，取不到就 400，不许凭空建"""
    try:
        if body.source_type == "novel":
            if not body.novel_id:
                raise ValueError("source_type=novel 必须带 novel_id")
            source = await svc.resolve_novel_source(body.novel_id)
        elif body.source_type == "ranking":
            if not body.book_id:
                raise ValueError("source_type=ranking 必须带 book_id")
            source = await svc.resolve_ranking_source(body.book_id)
        elif body.source_type == "import":
            source = svc.resolve_import_source(body.filename, body.content)
        else:
            raise ValueError(
                f"未知输入源 {body.source_type!r}，可选：{'/'.join(svc.SOURCE_TYPES)}"
            )
        project_id = await svc.create_project(
            source=source,
            aspect_ratio=body.aspect_ratio,
            target_episode_seconds=body.target_episode_seconds,
            target_total_seconds=body.target_total_seconds,
            rights_status=body.rights_status,
            budget_cents=body.budget_cents,
            rights=body.rights.model_dump() if body.rights else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.error("[漫剧工坊] 立项失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"立项失败：{exc}") from exc

    return _ok({"project_id": project_id, "source": source})


@router.get("/projects")
async def list_projects(limit: int = 50):
    try:
        return _ok({"items": await svc.list_projects(limit)})
    except Exception as exc:
        logger.error("[漫剧工坊] 项目列表读取失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"项目列表读取失败：{exc}") from exc


class RightsAddIn(RightsIn):
    rights_status: str = ""


@router.post("/projects/{project_id}/rights")
async def add_rights(project_id: str, body: RightsAddIn):
    """补录权利记录（黄牌消解路径）；可同时更新权利状态。"""
    try:
        result = await svc.add_rights_record(
            project_id, body.model_dump(exclude={"rights_status"}),
            rights_status=body.rights_status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.error("[漫剧工坊] 权利补录失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"权利补录失败：{exc}") from exc
    return _ok(result)


@router.get("/projects/{project_id}")
async def get_project(project_id: str):
    try:
        project = await svc.get_project(project_id)
    except Exception as exc:
        logger.error("[漫剧工坊] 项目详情读取失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"项目详情读取失败：{exc}") from exc
    if project is None:
        raise HTTPException(status_code=404, detail=f"漫剧项目不存在：{project_id}")
    return _ok(project)


# ========== 内容自动化（批 2 后半）：解析 → 分集候选 → 选定 ==========

class AdaptIn(BaseModel):
    model: str = ""
    provider: str = "deepseek"
    sample_chapters: int = 8


def _adapt_kwargs(body: AdaptIn) -> Dict[str, Any]:
    from app.core.llm_helper import DEFAULT_MODEL
    return {"model": body.model or DEFAULT_MODEL, "provider": body.provider}


@router.post("/projects/{project_id}/analyze")
async def analyze_project(project_id: str, body: AdaptIn):
    """小说 → 故事图谱。会真实调用 LLM（走统一网关），非免费操作。"""
    try:
        result = await adapt.analyze_story_graph(
            project_id, sample_chapters=body.sample_chapters, **_adapt_kwargs(body))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.error("[漫剧工坊] 故事解析失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"故事解析失败：{exc}") from exc
    return _ok(result)


@router.post("/projects/{project_id}/plan-episodes")
async def plan_episodes(project_id: str, body: Optional[AdaptIn] = None):
    """产出 A~E 五个分集候选。**0 token**：时长换算与节拍分组都是确定性计算，
    不收模型入参（body 可选仅为兼容旧前端调用）。"""
    try:
        candidates = await adapt.plan_episodes(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.error("[漫剧工坊] 分集候选失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"分集候选失败：{exc}") from exc
    return _ok({"items": candidates})


class ChoosePlanIn(BaseModel):
    candidate_label: str = Field(..., description="A|B|C|D|E")


@router.post("/projects/{project_id}/choose-plan")
async def choose_plan(project_id: str, body: ChoosePlanIn):
    """人选定方案后建集。集数与已有集冲突时直接 400，不自动删。"""
    try:
        created = await adapt.choose_plan(project_id, body.candidate_label)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.error("[漫剧工坊] 选定方案失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"选定方案失败：{exc}") from exc
    return _ok({"created_episodes": created, "candidate_label": body.candidate_label.strip().upper()})


@router.post("/projects/{project_id}/build-bible")
async def build_bible(project_id: str, body: AdaptIn):
    """故事图谱 → 改编圣经。会真实调用 LLM（走统一网关），非免费操作。"""
    try:
        result = await adapt.build_adaptation_bible(project_id, **_adapt_kwargs(body))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.error("[漫剧工坊] 改编圣经失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"改编圣经失败：{exc}") from exc
    return _ok(result)


@router.get("/projects/{project_id}/episodes")
async def list_episodes(project_id: str):
    """集清单 + 每集最新剧本摘要（0 token）。没有剧本的脚本字段返回 null，不返回空壳对象。"""
    try:
        items = await adapt.list_episodes(project_id)
    except Exception as exc:
        logger.error("[漫剧工坊] 集清单失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"集清单失败：{exc}") from exc
    return _ok({"items": items, "total": len(items)})


@router.get("/projects/{project_id}/story-graph")
async def read_story_graph(project_id: str):
    """回读最新故事图谱（0 token）。修复前的旧图谱返回 null，不拿来冒充估算结果。"""
    try:
        return _ok({"story_graph": await adapt.get_latest_story_graph(project_id)})
    except Exception as exc:
        logger.error("[漫剧工坊] 图谱回读失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"图谱回读失败：{exc}") from exc


@router.get("/projects/{project_id}/episode-plans")
async def read_episode_plans(project_id: str):
    """回读 A~E 候选与已选标记（0 token）。"""
    try:
        items = await adapt.list_episode_plans(project_id)
    except Exception as exc:
        logger.error("[漫剧工坊] 分集方案回读失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"分集方案回读失败：{exc}") from exc
    return _ok({"items": items, "total": len(items)})


@router.get("/projects/{project_id}/bible")
async def read_bible(project_id: str):
    """回读最新改编圣经（0 token）。"""
    try:
        return _ok({"bible": await adapt.get_latest_bible(project_id)})
    except Exception as exc:
        logger.error("[漫剧工坊] 改编圣经回读失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"改编圣经回读失败：{exc}") from exc


@router.post("/episodes/{episode_id}/script")
async def write_script(episode_id: str, body: AdaptIn):
    """单集剧本。行数/台词数/口播时长全部本地算，模型只写内容。会真实调用 LLM。"""
    try:
        result = await adapt.write_episode_script(episode_id, **_adapt_kwargs(body))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.error("[漫剧工坊] 单集剧本失败: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=f"单集剧本失败：{exc}") from exc
    return _ok(result)
