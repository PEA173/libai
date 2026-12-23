"""
灵感系统 API 路由
AI 扫榜与多轨微观基因反套路灵感系统

Phase 2: 微观解构引擎已实现
Phase 4: 融合引擎 + 市场饱食度分析已实现
"""
import os
import re
import asyncio
import json
import logging
import time
import uuid
from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException

from app.middleware.auth import require_destructive_auth
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from loguru import logger as loguru_logger
from app.models.inspiration import (
    DeconstructRequest, DeconstructResponse,
    DeconstructLocalRequest, DeconstructLocalResponse,
    BatchDeconstructRequest, BatchDeconstructResponse,
    FusionRequest, FusionResponse,
    SaturationResponse, MarketSaturation,
    ForkRequest, ForkResponse, RemixRequest,
    BatchForkRequest, BatchForkResponse,
    MicroNarrativeGenes,
    # V2 基因积木 & 拼装棋盘
    ExtractGeneRequest, ExtractGeneResponse,
    GeneBlock, GeneBlockBox,
    AssemblyBoard, AssembleRequest, AssembleResponse,
    AssemblyFuseRequest, ConflictCheckResult,
    DIMENSION_FEATURES, SLOT_TYPES, SLOT_LABELS,
)
from app.services.deconstruct_engine import get_deconstruct_engine, DeconstructCancelled, DeconstructEngine
from app.services.fusion_engine import get_fusion_engine, run_stress_test, adaptive_fuse
from app.services.fork_engine import get_fork_engine
from app.services.gene_block_service import get_gene_block_service
from app.services.novel_database import get_novel_database
from app.services.novel_downloader import novel_downloader
from app.services.text_sample_picker import body_char_count, compute_style_stats, pick_text_samples
from app.services.cookie_manager import cookie_manager
from app.core.llm_helper import call_llm
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/inspiration", tags=["灵感系统"])


# ===== V26.5: 素材卡自动选材（熔炉借鉴：熔卡一句话定位 + AI 动态检索的索引注入版） =====

AUTO_SELECT_SYSTEM_PROMPT_DEFAULT = (
"""你是素材选材官。创作者即将基于一批候选素材卡生成网文创意方案/来源提炼结论，
你的任务是根据创作定位，从候选索引中挑出**真正相关**的素材卡。

## 挑选原则
1. 相关性优先：书的题材/读者群/桥段手法与创作定位越接近越优先；灵感和上传素材与定位强相关才选
2. 数量克制：最多选 limit 张，宁缺毋滥——不相关的卡只会稀释生成质量
3. 多样性：同类型的卡（如多本同类题材书）保留信息量最大的，其余舍弃
4. 只输出严格 JSON 对象：{"ids":[{"id":"素材id","reason":"一句话理由"}]}，不输出任何解释文字"""
)

@router.post("/pool-source/auto-select")
async def pool_source_auto_select(payload: dict):
    """V26.5: 素材卡自动选材——AI 读「一句话定位索引」挑出最相关的 ≤limit 张卡。

    输入：{anchors:{channel,category,genres,tags}, candidates:[{id,self_desc}], limit}
    输出：{code:0, data:{ids:[{id, reason}]}}
    失败返回 {code:1}，前端回退手工勾选。
    """
    try:
        candidates = [c for c in (payload.get("candidates") or []) if isinstance(c, dict) and c.get("id")]
        if not candidates:
            return {"code": 0, "data": {"ids": []}}
        limit = max(1, min(int(payload.get("limit") or 12), 30))
        anchors = payload.get("anchors") or {}
        index_lines = []
        for c in candidates:
            desc = str(c.get("self_desc") or "").strip()[:120]
            index_lines.append(f"- {c.get('id')}｜{desc}")
        anchor_text = (
            f"频道 {anchors.get('channel', '')} / 分类 {anchors.get('category', '')} / "
            f"流派 {', '.join(anchors.get('genres') or [])} / 标签 {', '.join(anchors.get('tags') or [])}"
        )
        user_prompt = (
            f"创作定位：{anchor_text or '未指定'}\n"
            f"最多选 {limit} 张。\n\n候选素材索引：\n" + "\n".join(index_lines)[:12000]
        )
        raw = await call_llm(
            [
                {"role": "system", "content": get_prompt("auto_select_system", AUTO_SELECT_SYSTEM_PROMPT_DEFAULT)},
                {"role": "user", "content": user_prompt},
            ],
            max_tokens=3000,
            timeout_seconds=180,
            use_cache=True,
        )
        valid_ids = {str(c.get("id")) for c in candidates}
        picked: list = []
        text = (raw or "").strip()
        # 解析1：宽松 JSON 对象（剥离围栏/前后缀），兼容 ids 为对象数组或字符串数组
        import re as _re

        mm = _re.search(r'\{\s*"ids"', text) or _re.search(r'"ids"\s*:\s*\[', text)
        obj = None
        if mm:
            start = text.find("{", mm.start())
            end = text.rfind("}")
            if start >= 0 and end > start:
                try:
                    obj = json.loads(text[start : end + 1])
                except Exception:
                    obj = None
        if isinstance(obj, dict) and isinstance(obj.get("ids"), list):
            for it in obj["ids"]:
                if isinstance(it, dict) and it.get("id"):
                    # 输出卫生：reason 会拼进前端「AI 自动选材（…）」提示，硬切会露半截句
                    picked.append({"id": str(it["id"]), "reason": DeconstructEngine._clip_text(it.get("reason"), 80)})
                elif isinstance(it, str):
                    picked.append({"id": it, "reason": ""})
        # 解析2 兜底：JSON 坏了就从原文按出现顺序匹配候选 id
        if not picked:
            for cid in valid_ids:
                if cid and _re.search(r'["\']?' + _re.escape(cid) + r'["\']?', text):
                    picked.append({"id": cid, "reason": ""})
        picked = [p for p in picked if p["id"] in valid_ids][:limit]
        if not picked:
            loguru_logger.warning(f"[灵感系统] 自动选材解析为空，raw head: {(raw or '')[:300]!r}")
        loguru_logger.info(f"[灵感系统] 自动选材: 候选 {len(candidates)} → 选中 {len(picked)}")
        return {"code": 0, "data": {"ids": picked}}
    except Exception as e:
        loguru_logger.warning(f"[灵感系统] 自动选材失败: {e}")
        return {"code": 1, "message": str(e), "data": {"ids": []}}


@router.post("/deconstruct/outline-borrow")
async def deconstruct_outline_borrow(payload: dict):
    """V26.6: 结构骨架借鉴——从拆书成果（事件卡+爽点节奏）提炼「结构力学」，
    映射到用户蓝图与原创设定，产出**用户自己故事**的大纲草案（Markdown）。

    合规红线：只借鉴结构力学（事件推进节奏/爽点间隔/钩子布点/卷型划分），
    严禁复用原书的人物/情节/设定/专有名词。输出写入主线大纲 draft（前端确认后落盘）。
    """
    try:
        book_title = str(payload.get("book_title") or "").strip()
        event_cards = [e for e in (payload.get("event_cards") or []) if isinstance(e, dict)]
        pacing = payload.get("pacing") or {}
        blueprint = payload.get("blueprint") or {}
        user_idea = str(payload.get("user_idea") or "").strip()[:800]
        if not event_cards:
            raise HTTPException(status_code=400, detail="该书还没有剧情事件卡（需重新拆书生成）")

        ev_lines = []
        for i, ev in enumerate(event_cards[:14], 1):
            ev_lines.append(
                f"{i}. {ev.get('stage') or f'阶段{i}'}「{ev.get('title')}」（{ev.get('scale') or ''}）："
                f"{str(ev.get('storyline') or '')[:160]}"
                + (f"｜爽点:{'、'.join(ev.get('highlights') or [])[:60]}" if ev.get("highlights") else "")
                + (f"｜钩子:{'、'.join(ev.get('hooks') or [])[:60]}" if ev.get("hooks") else "")
            )
        cool = pacing.get("cool_point_chapters") or []
        pacing_text = f"爽点章分布：{cool[:20]}（平均间隔 {pacing.get('avg_cool_interval') or '?'} 章）" if cool else "爽点节奏：未统计"

        bp_bits = [
            f"频道:{blueprint.get('channel') or '未定'}",
            f"分类:{blueprint.get('category') or '未定'}",
            f"流派:{'、'.join(blueprint.get('genres') or []) or '未定'}",
            f"标签:{'、'.join(blueprint.get('tags') or []) or '未定'}",
            f"书名:{blueprint.get('title') or '未定'}",
        ]
        system_prompt = get_prompt("decon_outline_borrow", (
            "你是资深网文大纲策划。你的任务是**结构骨架借鉴**：从参考书的拆解数据中提取"
            "「结构力学」——事件推进节奏、爽点间隔、钩子布点、卷型划分——然后把这些结构力学"
            "映射到创作者自己的蓝图与原创设定上，产出**创作者自己故事的大纲草案**。"
            "\n\n【合规红线 —— 最高优先级】"
            "\n- 严禁复用参考书的人物、情节、设定、专有名词、金手指、桥段内容；"
            "参考书数据只用于回答「第几阶段该发生什么类型的事、该埋什么类型的钩子、"
            "爽点间隔多少章、何时开新卷」这类结构问题。"
            "\n- 大纲内容必须围绕创作者蓝图与核心创意原创。"
            "\n\n输出 Markdown 大纲草案，结构固定为："
            "\n# 大纲草案（结构借鉴自《参考书名》）"
            "\n## 主线一句话"
            "\n## 卷划分（每卷：卷名 + 本卷核心冲突 + 收卷钩子）"
            "\n## 阶段推进（按参考书的节奏力学排列：每阶段一段，标注 预计章数区间、"
            "该阶段的事件类型与爽点密度、阶段末钩子类型）"
            "\n## 爽点节奏计划（对照参考书的间隔规律给出本书的爽点布点建议）"
        ))
        user_prompt = (
            f"【创作者蓝图】{'；'.join(bp_bits)}"
            + (f"\n【核心创意】{user_idea}" if user_idea else "")
            + f"\n\n【参考书《{book_title}》的拆解数据 —— 仅用于提取结构力学】\n"
            + f"{pacing_text}\n"
            + "事件卡（按剧情推进顺序）：\n" + "\n".join(ev_lines)
        )
        draft = await call_llm(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            max_tokens=6000,
            timeout_seconds=300,
        )
        draft_text = (draft or "").strip()
        # 输出卫生层：借鉴大纲正文同样不得带出拆书数据里的内部文件名/路径
        from app.core.output_hygiene import scrub_internal_handles as _scrub_internal_handles
        draft_text, _hyg_hits = _scrub_internal_handles(draft_text)
        if _hyg_hits:
            loguru_logger.info(f"[灵感系统] 结构借鉴大纲输出卫生清洗: 摘除 {_hyg_hits} 处内部载体标识")
        if not draft_text:
            raise HTTPException(status_code=502, detail="大纲草案生成失败（AI 未返回内容）")
        loguru_logger.info(f"[灵感系统] 结构借鉴大纲草案: 《{book_title}》→ {len(draft_text)} 字")
        return {"code": 0, "message": "success", "data": {"draft": draft_text}}
    except HTTPException:
        raise
    except Exception as e:
        loguru_logger.error(f"[灵感系统] 结构借鉴大纲草案失败: {e}")
        raise HTTPException(status_code=500, detail=f"大纲草案生成失败: {str(e)}")

# ===== 基因缓存（内存） =====
# 解构后的基因缓存在内存中，供融合端点使用
_gene_cache: dict[str, MicroNarrativeGenes] = {}

# 解构元信息缓存：book_id → {name, author, category, platform, created_at}
# 与 _gene_cache 配套，供 GET /deconstruct/history 返回可读的历史列表。
# 注意：解构结果目前只存内存，不落库，因此历史范围 = 本次后端运行期间解构过的书。
_gene_meta: dict[str, dict] = {}

# 拆书 v3 覆盖报告缓存：book_id → coverage（含商业拆解 report / 开篇精拆 / 逐段章纲）。
# 与 _gene_cache 配套，供 GET /deconstruct/latest 让前端把旧版素材卡免重跑升级为 v3 结果。
_coverage_cache: dict[str, dict] = {}


# ============================================================
# 拆书结果持久化（V26.8：根治「重启后拆书详情变空」）
# 此前 coverage/_gene_cache 全在内存，后端重启即丢——用户反复踩坑。
# 现拆书完成即落 SQLite（app.db 的 deconstruct_results 表），
# 内存未命中时（重启后）从表回填，知识资产（关系网/角色轨迹/伏笔/事件卡）完整保留。
# ============================================================

# 书级 ID 有两种形态：榜单/前端链路带平台前缀（fanqie_…），下载与部分接口用裸数字 ID。
# 两者都被直接当 deconstruct_results 的主键用，同一本书就会落两行——实测《我不是戏神》
# 同时存在 fanqie_7276384138653862966 与 7276384138653862966 两行，其中带前缀那行的
# coverage.novel_id 指向一本 0 章的空壳，原文样本永远补不上（verify_logic 的 WARN 就是它）。
# 写入侧统一按裸 ID 归一，止住新增重复行。
_PLATFORM_ID_PREFIXES = ("fanqie_", "qidian_", "jjwxc_")


def _canon_book_id(book_id: str) -> str:
    s = str(book_id or "").strip()
    for p in _PLATFORM_ID_PREFIXES:
        if s.startswith(p):
            return s[len(p):]
    return s


def _book_id_candidates(book_id: str) -> list[str]:
    """读取键：库里仍有若干行是按带前缀的旧形态写入的（未合并），
    只查裸 ID 会让那些书的拆书结果突然读不到，所以按「裸 ID → 各前缀形态」依次匹配。"""
    bare = _canon_book_id(book_id)
    out = [bare, *(f"{p}{bare}" for p in _PLATFORM_ID_PREFIXES)]
    original = str(book_id or "").strip()
    if original and original not in out:
        out.append(original)
    return out


def _decon_store_conn():
    """拆书结果持久化连接（app.db，WAL）。"""
    import sqlite3
    from app.core.paths import DATABASE_PATH

    # 以前这里是 os.path.dirname(__file__) + "../../data/app.db" 的相对爬升：
    # 全仓唯一的库路径第二来源，改 LIZUI_DATA_DIR 做数据隔离时它会漏，
    # 照样往开发真库写。统一走 paths.DATABASE_PATH。
    conn = sqlite3.connect(str(DATABASE_PATH), timeout=10)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS deconstruct_results (
            book_id TEXT PRIMARY KEY,
            name TEXT,
            author TEXT,
            category TEXT,
            coverage_json TEXT,
            genes_json TEXT,
            created_at TEXT,
            updated_at TEXT
        )
        """
    )
    conn.commit()
    return conn


def _decon_store_save(
    book_id: str,
    name: str,
    author: str,
    category: str,
    coverage: dict,
    genes,
) -> None:
    """拆书完成 → coverage/genes 全量落库（内存缓存写入处同步调用）。"""
    try:
        import json as _json
        from datetime import datetime as _dt

        book_id = _canon_book_id(book_id)  # 主键归一：见 _canon_book_id 上方的双写说明
        genes_dict = None
        if genes is not None:
            genes_dict = genes.model_dump() if hasattr(genes, "model_dump") else dict(genes)
        # 输出卫生层：落库前最后一道清洗，归档数据不允许含内部文件名/路径/标识
        from app.core.output_hygiene import scrub_internal_handles_obj as _scrub_internal_handles_obj
        coverage, _hyg_cov = _scrub_internal_handles_obj(coverage)
        if genes_dict is not None:
            genes_dict, _hyg_gene = _scrub_internal_handles_obj(genes_dict)
            _hyg_cov += _hyg_gene
        if _hyg_cov:
            logger.info(f"[灵感系统] 拆书结果输出卫生清洗: 摘除 {_hyg_cov} 处内部载体标识")
        now = _dt.now().isoformat(timespec="seconds")
        conn = _decon_store_conn()
        conn.execute(
            """
            INSERT INTO deconstruct_results
                (book_id, name, author, category, coverage_json, genes_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?,
                    COALESCE((SELECT created_at FROM deconstruct_results WHERE book_id = ?), ?), ?)
            -- 没有 DO UPDATE 时，同一本书第二次拆书必撞 book_id UNIQUE，异常被下面的
            -- except 降成一行 WARNING → 重拆结果静默丢弃，持久层永远停在首次拆书那版
            -- （实测 09-23《嘉豪》重拆跑完 1358 秒，表里 updated_at 仍是 09-22 19:58）
            ON CONFLICT(book_id) DO UPDATE SET
                name = excluded.name,
                author = excluded.author,
                category = excluded.category,
                coverage_json = excluded.coverage_json,
                genes_json = excluded.genes_json,
                updated_at = excluded.updated_at
            """,
            (
                book_id, name, author, category,
                _json.dumps(coverage, ensure_ascii=False),
                _json.dumps(genes_dict, ensure_ascii=False) if genes_dict else None,
                book_id, now, now,
            ),
        )
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"[灵感系统] 拆书结果落库失败 {book_id}: {e}")


def load_deconstruct_record(book_id: str) -> dict | None:
    """对外读取入口：按 book_id 取拆书结果 {coverage, genes, meta}。

    内存未命中回落持久层。给守卫等同源调用方用——直接 import 下划线私有函数
    等于跨层摸内部实现。
    """
    stored = _decon_store_load(book_id)
    if stored:
        return stored
    cov = _coverage_cache.get(book_id)
    return {"coverage": cov, "genes": None, "meta": {"name": book_id}} if cov else None


def _decon_store_load(book_id: str):
    """从持久层读取拆书结果（重启后回填内存缓存用）。返回 (coverage, genes, meta) 或 None。"""
    try:
        import json as _json

        conn = _decon_store_conn()
        row = None
        for cand in _book_id_candidates(book_id):
            row = conn.execute(
                "SELECT name, author, category, coverage_json, genes_json, created_at"
                " FROM deconstruct_results WHERE book_id = ?",
                (cand,),
            ).fetchone()
            if row:
                break
        conn.close()
        if not row:
            return None
        name, author, category, cov_json, genes_json, created_at = row
        cov = _json.loads(cov_json) if cov_json else None
        genes = _json.loads(genes_json) if genes_json else None
        return {
            "coverage": cov,
            "genes": genes,
            "meta": {
                "name": name or book_id,
                "author": author or "",
                "category": category or "",
                "created_at": created_at,
            },
        }
    except Exception as e:
        logger.warning(f"[灵感系统] 拆书结果读取失败 {book_id}: {e}")
        return None


def _remember_gene(book_id: str, genes: MicroNarrativeGenes, info: dict | None = None) -> None:
    """缓存解构结果并记录元信息（历史列表用）"""
    from datetime import datetime, timezone

    _gene_cache[book_id] = genes
    prev = _gene_meta.get(book_id, {})
    _gene_meta[book_id] = {
        "book_id": book_id,
        "name": (info or {}).get("name") or prev.get("name") or book_id,
        "author": (info or {}).get("author") or prev.get("author") or "",
        "category": (info or {}).get("category") or prev.get("category") or "",
        "platform": (info or {}).get("platform") or prev.get("platform") or "fanqie",
        "created_at": prev.get("created_at") or datetime.now(timezone.utc).isoformat(),
    }


@router.get("/deconstruct/history")
async def deconstruct_history(limit: int = 50, task_id: str | None = None):
    """解构历史列表（前端拆书分析来源面板使用）

    数据源：进程内内存缓存（不落库）。因此返回的是本次后端运行期间
    解构过的书籍；服务重启后清空。task_id 参数为兼容前端轮询保留，
    当前解构为同步返回，无任务概念。
    """
    items = []
    for book_id, meta in list(_gene_meta.items())[: max(1, min(limit, 200))]:
        genes = _gene_cache.get(book_id)
        items.append(
            {
                "book_id": book_id,
                "name": meta.get("name") or book_id,
                "author": meta.get("author") or "",
                "category": meta.get("category") or "",
                "platform": meta.get("platform") or "fanqie",
                "status": "completed" if genes is not None else "processing",
                "progress": 100 if genes is not None else 0,
                "genes": genes,
                # V26.3: 覆盖报告随历史下发（含实体/关系/伏笔/角色轨迹知识资产），
                # 拆书分析面板据此与扫榜面板/排行榜展示同一份知识资产
                "coverage": _coverage_cache.get(book_id),
                "created_at": meta.get("created_at"),
            }
        )
    # V26.8: 内存为空（后端重启过）→ 从持久层回填，历史列表不再清零
    if not items:
        try:
            import json as _json

            conn = _decon_store_conn()
            rows = conn.execute(
                "SELECT book_id, name, author, category, coverage_json, genes_json, created_at, updated_at"
                " FROM deconstruct_results ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 200)),),
            ).fetchall()
            conn.close()
            # 同一本书可能有两行（平台前缀未归一时留下的双写）：按裸 ID 归并，
            # 保留 updated_at 最新的一行，并列时优先裸 ID 那行——带前缀的旧行曾指向
            # 一本 0 章的空壳 novel_id，让它胜出等于把好数据藏起来。
            deduped: dict[str, tuple] = {}
            for r in rows:
                bare = _canon_book_id(r[0])
                prev = deduped.get(bare)
                if prev is None:
                    deduped[bare] = r
                elif (str(r[7] or ""), "_" not in str(r[0])) > (str(prev[7] or ""), "_" not in str(prev[0])):
                    deduped[bare] = r
            rows = list(deduped.values())
            for bid, name, author, category, cov_json, genes_json, created_at, _updated_at in rows:
                cov = _json.loads(cov_json) if cov_json else None
                genes = _json.loads(genes_json) if genes_json else None
                # 同步回填内存缓存（后续 latest/history 零开销）
                if cov:
                    _coverage_cache[bid] = cov
                if genes:
                    _gene_cache[bid] = genes
                _gene_meta[bid] = {
                    "name": name or bid,
                    "author": author or "",
                    "category": category or "",
                    "created_at": created_at,
                }
                items.append(
                    {
                        "book_id": bid,
                        "name": name or bid,
                        "author": author or "",
                        "category": category or "",
                        "platform": "fanqie",
                        "status": "completed" if genes is not None else "processing",
                        "progress": 100 if genes is not None else 0,
                        "genes": genes,
                        "coverage": cov,
                        "created_at": created_at,
                    }
                )
        except Exception as e:
            logger.warning(f"[灵感系统] 拆书历史持久层回填失败: {e}")
    # 最近解构的排在前面
    items.sort(key=lambda x: x.get("created_at") or "", reverse=True)
    return {"code": 0, "message": "success", "data": {"items": items, "total": len(items)}}


@router.get("/deconstruct/latest")
async def deconstruct_latest(book_ids: str):
    """查询拆书引擎中最新的解构结果（genes + coverage），供前端升级旧版素材卡。

    场景：拆书曾在引擎侧完成（如后台批量重拆），但前端项目素材卡里还是旧版
    （仅有文学四维基因）结果——本端点让前端零模型调用直接载入 v3 成果。
    查找顺序：进程内存缓存 → 持久化拆书缓存（llm_result_cache.db，重启不丢）。
    都未命中时返回空（前端维持旧记录，可走「重新拆书」全量重拆）。
    """
    from app.services.llm_result_cache import cache_get_latest_by_prefix
    from app.services.deconstruct_engine import DECON_CACHE_VER

    out: dict[str, dict] = {}
    for bid in (b.strip() for b in book_ids.split(",") if b.strip()):
        genes = _gene_cache.get(bid)
        cov = _coverage_cache.get(bid)
        meta = _gene_meta.get(bid) or {}
        created_at = meta.get("created_at")

        # V26.8: 内存未命中 → 优先查持久层（完整 coverage 含知识资产），再退 llm_cache
        if (genes is None or cov is None):
            stored = _decon_store_load(bid)
            if stored:
                if cov is None and stored.get("coverage"):
                    cov = stored["coverage"]
                    _coverage_cache[bid] = cov  # 回填内存，后续读取零开销
                if genes is None and stored.get("genes"):
                    genes = stored["genes"]
                    _gene_cache[bid] = genes
                if not meta.get("name") and stored.get("meta", {}).get("name"):
                    _gene_meta[bid] = stored["meta"]
                    created_at = stored["meta"].get("created_at")

        if genes is None or cov is None:
            # 内存未命中（如后端重启过）→ 回退持久化拆书缓存，按书名前缀匹配最近一次结果
            try:
                info = await _lookup_book_info(bid) or {}
                name = info.get("name") or (_gene_meta.get(bid) or {}).get("name")
                if name:
                    cached = cache_get_latest_by_prefix(
                        f"decon_full:{DECON_CACHE_VER}:{name}|"
                    )
                    pipeline = (cached or {}).get("pipeline") or {}
                    if pipeline.get("outline_segments"):
                        # 防污染同款判定：只认有真实章纲成果的缓存
                        if genes is None and cached.get("genes"):
                            genes = cached["genes"]
                        if cov is None:
                            cov = {
                                "cached_full": True,
                                "report": pipeline.get("report") or {},
                                "opening": pipeline.get("opening") or {},
                                "pacing": pipeline.get("pacing") or {},
                                "outline_segments": pipeline.get("outline_segments") or [],
                                "entities": pipeline.get("entities") or [],
                                "relations": pipeline.get("relations") or [],
                                "foreshadows": pipeline.get("foreshadows") or [],
                                "character_timelines": pipeline.get("character_timelines") or {},
                                "event_cards": pipeline.get("event_cards") or [],
                                "weird_plots": pipeline.get("weird_plots") or [],
                                "factions_analysis": pipeline.get("factions_analysis") or [],
                                "world_building": pipeline.get("world_building") or [],
                            }
            except Exception as e:
                logger.warning(f"[灵感系统] latest 持久化缓存回退查询失败 {bid}: {e}")

        if genes is None and cov is None:
            continue
        if genes is not None and not isinstance(genes, dict):
            genes = genes.model_dump()
        out[bid] = {"genes": genes, "coverage": cov, "created_at": created_at}
    return {"code": 0, "message": "success", "data": out}


# ===== 拆书详情导出（孵化「拆书详情」→ 落盘 txt/md/html） =====
# 排版在前端做（与详情抽屉同一份 cov 数据，保证导出=所见），后端只负责三件事：
# 文件名净化（防路径穿越）→ 解析目录（用户指定 > 系统导出根目录/拆书详情）→ 写 UTF-8 文件。

_DECON_EXPORT_EXTS = {"txt": ".txt", "md": ".md", "html": ".html"}
_DECON_EXPORT_UNSAFE = re.compile(r'[\\/:*?"<>|\r\n\t]+')


@router.post("/deconstruct/export")
async def deconstruct_export(payload: dict):
    """写盘一份拆书详情文档。

    payload: {filename, content, format: txt|md|html, output_dir?}
    - filename 不允许带目录分隔符，后端再兜底净化一次（防穿越/非法字符）
    - output_dir 为空时回落系统导出根目录（GET/PUT /api/reader/settings/export-root）下的 拆书详情/
    返回 {code:0, data:{filepath, filename, size_bytes}}
    """
    from pathlib import Path

    # 拆书包（合同4.23）：files=[{filename,content}] 多文件落入子目录；
    # 无 files 时沿用单文件 content（向后兼容）
    bundle_files = payload.get("files")
    content = payload.get("content")
    if isinstance(bundle_files, list) and bundle_files:
        content = bundle_files[0].get("content") if isinstance(bundle_files[0], dict) else None
    if not isinstance(content, str) or not content.strip():
        raise HTTPException(status_code=400, detail="导出内容为空")
    fmt = str(payload.get("format") or "md").lower()
    ext = _DECON_EXPORT_EXTS.get(fmt)
    if not ext:
        raise HTTPException(status_code=400, detail=f"不支持的导出格式: {fmt}")

    name = _DECON_EXPORT_UNSAFE.sub("_", str(payload.get("filename") or "").strip()).strip(" .")
    if not name:
        raise HTTPException(status_code=400, detail="文件名为空")
    if not name.lower().endswith(ext):
        name = f"{name}{ext}"

    out_dir_raw = str(payload.get("output_dir") or "").strip().strip('"').strip("'")
    if out_dir_raw:
        out_dir = Path(out_dir_raw).expanduser()
    else:
        from app.reader_v2.services.export_path_service import get_export_root_dir

        out_dir = await get_export_root_dir() / "拆书详情"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise HTTPException(status_code=400, detail=f"导出目录不可创建: {e}")

    if isinstance(bundle_files, list) and bundle_files:
        # 子目录名取 filename（去扩展名），每文件再净化防穿越
        bundle_dir = out_dir / (name[: -len(ext)] if name.lower().endswith(ext) else name)
        written = []
        try:
            bundle_dir.mkdir(parents=True, exist_ok=True)
            for item in bundle_files[:200]:
                if not isinstance(item, dict):
                    continue
                fn = _DECON_EXPORT_UNSAFE.sub("_", str(item.get("filename") or "").strip()).strip(" .")
                body = item.get("content")
                if not fn or not isinstance(body, str) or not body.strip():
                    continue
                if not fn.lower().endswith(ext):
                    fn = f"{fn}{ext}"
                fp = bundle_dir / fn
                fp.write_text(body, encoding="utf-8")
                written.append({"filename": fn, "size_bytes": fp.stat().st_size})
        except OSError as e:
            raise HTTPException(status_code=500, detail=f"导出文件写入失败: {e}")
        if not written:
            raise HTTPException(status_code=400, detail="拆书包无可写文件")
        size = sum(w["size_bytes"] for w in written)
        loguru_logger.info(f"[拆书导出] 拆书包 {bundle_dir}（{len(written)} 文件，{size} 字节）")
        return {"code": 0, "message": "success", "data": {
            "filepath": str(bundle_dir), "filename": bundle_dir.name,
            "size_bytes": size, "files": written}}
    filepath = out_dir / name
    try:
        filepath.write_text(content, encoding="utf-8")
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"导出文件写入失败: {e}")
    size = filepath.stat().st_size
    loguru_logger.info(f"[拆书导出] {filepath}（{size} 字节）")
    return {"code": 0, "message": "success", "data": {"filepath": str(filepath), "filename": name, "size_bytes": size}}


@router.post("/deconstruct/export/open-dir")
async def deconstruct_export_open_dir(payload: dict):
    """打开拆书详情的导出目录（本地 Windows 资源管理器）。"""
    from pathlib import Path

    raw = str(payload.get("path") or "").strip().strip('"').strip("'")
    if not raw:
        raise HTTPException(status_code=400, detail="目录路径为空")
    target = Path(raw).expanduser()
    if not target.is_dir():
        raise HTTPException(status_code=400, detail=f"目录不存在: {target}")
    try:
        if os.name == "nt":
            os.startfile(str(target))  # noqa: S606 - 本地运行打开资源管理器
        else:
            import subprocess

            subprocess.Popen(["xdg-open", str(target)])
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"打开目录失败: {e}")
    return {"code": 0, "message": "success", "data": {"opened": True, "path": str(target)}}


@router.post("/deconstruct", response_model=DeconstructResponse)
async def deconstruct_book(payload: DeconstructRequest):
    """
    单本书微观解构

    接收书籍ID和平台，通过 LLM 四维解构。
    L1: 基于书籍简介+分类信息的快速解构
    L2: 基于前十章正文的深度解构（待实现）
    """
    logger.info(f"[灵感系统] 解构请求: book_id={payload.book_id}, resolution={payload.resolution}")

    engine = get_deconstruct_engine()

    # 从本地排名数据库查找书籍信息
    book_info = await _lookup_book_info(payload.book_id, payload.platform)

    if not book_info:
        raise HTTPException(status_code=404, detail=f"未找到书籍: {payload.book_id}")

    genes = await engine.deconstruct(
        book_name=book_info["name"],
        author=book_info.get("author", ""),
        category=book_info.get("category", ""),
        description=book_info.get("description", ""),
        platform=payload.platform,
        resolution=payload.resolution.value,
    )

    # 为标签填充 source_book_id
    for tag in genes.trope_tags:
        tag.source_book_id = payload.book_id

    # 缓存基因到内存（含元信息，供历史列表）
    _remember_gene(
        payload.book_id,
        genes,
        {**book_info, "platform": payload.platform},
    )

    return DeconstructResponse(
        status="success",
        book_id=payload.book_id,
        genes=genes,
    )


@router.post("/deconstruct-local", response_model=DeconstructLocalResponse)
async def deconstruct_local(payload: DeconstructLocalRequest):
    """
    本地小说文本解构（拆书分析 · 上传本地 txt 正文）

    接收作者本地上传的小说全文（txt），调用 L2 全文深度解构，
    基于真实文本提取四维微观叙事基因。无需书籍ID、无需下载通道。
    文本过长时引擎自动截取前 30000 字。
    """
    name = (payload.name or "").strip()
    full_text = (payload.full_text or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="书名不能为空")
    if len(full_text) < 200:
        raise HTTPException(status_code=400, detail=f"文本过短（仅 {len(full_text)} 字），请上传包含正文内容的小说文本")

    logger.info(f"[灵感系统] 本地文本解构: 《{name}》 文本长度={len(full_text)}")
    engine = get_deconstruct_engine()
    stats: dict = {}
    try:
        genes = await engine.deconstruct_full_text(
            book_name=name,
            author=(payload.author or "").strip(),
            category=(payload.category or "").strip(),
            full_text=full_text,
            mode=(payload.mode or "full"),
            stats=stats,
        )
    except Exception as e:
        loguru_logger.error(f"[灵感系统] 本地文本解构异常: {name} - {e}")
        raise HTTPException(status_code=500, detail=f"解构失败: {e}")

    # 以本地文本为准填充标签来源
    local_id = f"local_{name[:20]}"
    for tag in genes.trope_tags:
        tag.source_book_id = local_id
    loguru_logger.info(f"[灵感系统] 本地文本解构完成: 《{name}》 标签数={len(genes.trope_tags)} 覆盖={stats}")
    return DeconstructLocalResponse(
        status="success",
        book_id=local_id,
        book_name=name,
        genes=genes,
        coverage=stats or None,
    )


@router.post("/deconstruct-local-stream")
async def deconstruct_local_stream(payload: DeconstructLocalRequest):
    """
    本地小说文本解构（流式版）：全本分块分析时通过 SSE 推送真实进度。

    事件格式（每行 data: JSON）：
      {"type":"progress","current":2,"total":5,"chars":123456}
      {"type":"done","data":{...DeconstructLocalResponse...}}
      {"type":"error","detail":"..."}
    """
    name = (payload.name or "").strip()
    full_text = (payload.full_text or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="书名不能为空")
    if len(full_text) < 200:
        raise HTTPException(status_code=400, detail=f"文本过短（仅 {len(full_text)} 字），请上传包含正文内容的小说文本")

    engine = get_deconstruct_engine()
    queue: asyncio.Queue = asyncio.Queue()
    stats: dict = {}

    def on_progress(cur: int, total: int, info: dict | None = None) -> None:
        info = info or {}
        evt = {
            "type": "progress",
            "current": cur,
            "total": total,
            "chars": len(full_text),
        }
        if info.get("chapter"):
            evt["chapter"] = str(info["chapter"])
        if info.get("phase"):
            evt["phase"] = str(info["phase"])
        queue.put_nowait(evt)

    def on_thinking(chapter: str, tail: str) -> None:
        queue.put_nowait({
            "type": "thinking",
            "chapter": chapter,
            "tail": tail,
        })

    async def worker() -> None:
        try:
            genes = await engine.deconstruct_full_text(
                book_name=name,
                author=(payload.author or "").strip(),
                category=(payload.category or "").strip(),
                full_text=full_text,
                mode=(payload.mode or "full"),
                on_progress=on_progress,
                on_thinking=on_thinking,
                stats=stats,
            )
            local_id = f"local_{name[:20]}"
            for tag in genes.trope_tags:
                tag.source_book_id = local_id
            queue.put_nowait(
                {
                    "type": "done",
                    "data": {
                        "status": "success",
                        "book_id": local_id,
                        "book_name": name,
                        "genes": jsonable_encoder(genes),
                        "coverage": stats or None,
                    },
                }
            )
        except Exception as e:
            loguru_logger.error(f"[灵感系统] 流式本地解构异常: {name} - {e}")
            queue.put_nowait({"type": "error", "detail": str(e)})

    task = asyncio.create_task(worker())

    async def event_gen():
        try:
            while True:
                item = await queue.get()
                yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                if item.get("type") in ("done", "error"):
                    break
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/deconstruct-batch", response_model=BatchDeconstructResponse)
async def deconstruct_batch(payload: BatchDeconstructRequest):
    """
    批量解构

    暂存箱"一键解构"按钮调用。
    并发解构多本书籍，提升效率。
    """
    if not payload.books:
        raise HTTPException(status_code=400, detail="没有要拆的书（books 为空）")
    # 同一本书重复提交只拆一次：结果按 book_id 落键，重复项会并发双跑+互相覆盖
    _seen_ids: set = set()
    payload.books = [b for b in payload.books
                     if not (b.book_id in _seen_ids or _seen_ids.add(b.book_id))]
    logger.info(f"[灵感系统] 批量解构请求: {len(payload.books)} 本书")

    engine = get_deconstruct_engine()
    results = {}
    failed = []
    errors: dict = {}

    # 并发解构（最多3本并发，避免 LLM 限流）
    semaphore = asyncio.Semaphore(3)

    async def deconstruct_one(book):
        async with semaphore:
            try:
                genes = await engine.deconstruct(
                    book_name=book.name,
                    author=book.author,
                    category=book.category,
                    description=book.description,
                    platform=book.platform,
                    resolution=payload.resolution.value,
                    system_prompt_override=payload.system_prompt,
                )
                # 为标签填充 source_book_id
                for tag in genes.trope_tags:
                    tag.source_book_id = book.book_id
                return book.book_id, genes
            except Exception as e:
                logger.error(f"[灵感系统] 解构失败: {book.book_id} ({book.name}) - {e}")
                errors[book.book_id] = str(e)[:400]
                return book.book_id, None

    # 并发执行
    tasks = [deconstruct_one(book) for book in payload.books]
    task_results = await asyncio.gather(*tasks, return_exceptions=True)

    for result in task_results:
        if isinstance(result, Exception):
            logger.error(f"[灵感系统] 批量解构异常: {result}")
            continue
        book_id, genes = result
        if genes is not None:
            results[book_id] = genes
            _remember_gene(book_id, genes)  # 缓存到内存（含元信息）
        else:
            failed.append(book_id)

    # 全失败不许报 success（与 deconstruct-full 同口径：partial/failed）
    return BatchDeconstructResponse(
        status="success" if not failed else ("partial" if results else "failed"),
        results=results,
        failed=failed,
        errors=errors,
    )


@router.post("/deconstruct-full", response_model=BatchDeconstructResponse)
async def deconstruct_full(payload: BatchDeconstructRequest):
    """
    L2 全文深度解构（批量，同步等待）。

    V26.2 起前端默认走 /deconstruct-full-async 异步任务模式（全本长任务不再
    受 HTTP 超时约束）；本端点保留供老调用方/调试使用。
    """
    return await _run_deconstruct_batch(payload)


async def _run_deconstruct_batch(
    payload: BatchDeconstructRequest, task_id: str | None = None
) -> BatchDeconstructResponse:
    """
    L2 全文深度解构（批量）主体

    完整管线：
    1. 检查 Cookie 有效性（用于下载小说文本）
    2. 对每本书：查找本地已下载文本 → 若无则触发分段下载
       - channel="cookie"：仅走 Cookie 通道（前10章免费，适合快速拆书分析）
       - channel="book_source"：走书源通道（全本下载，适合详细拆书解构）
    3. 基于实际文本内容调用 L2 深度解构
    4. Cookie 无效时降级为 L1 元数据解构

    请求体与 deconstruct-batch 相同（books + resolution + system_prompt + channel）。
    """
    if not payload.books:
        raise HTTPException(status_code=400, detail="没有要拆的书（books 为空）")
    _seen_ids: set = set()
    payload.books = [b for b in payload.books
                     if not (b.book_id in _seen_ids or _seen_ids.add(b.book_id))]
    loguru_logger.info(f"[灵感系统] L2 全文解构请求: {len(payload.books)} 本书")

    # V26.9: 取消贯通——异步任务的 cancel_requested 标志此前只有 runner 出口看得到，
    # 批次内部（下载/逐段拆书/进度回写）全程不知情，导致「取消后面板仍在跑」。
    # 这里把查询函数一路传下去：段边界停手、进度键不再被本轮覆写回 analyzing。
    def _cancelled() -> bool:
        if not task_id:
            return False
        return bool((DECON_TASKS.get(task_id) or {}).get("cancel_requested"))

    # ── V26.9 前置模型探活 ──
    # 实证教训：模型不可达时，原先会先花几分钟下载几十万字正文，再在 AI 阶段逐段
    # 静默超时（流式 300s → 同步 300s → 重试），面板上「正在拆书」和「模型早就死了」
    # 长得一模一样（本次实测 0/8 段挂 18 分钟）。先用一次极小调用确认能回，回不来就终止。
    from app.core.llm_helper import validate_and_resolve_model

    try:
        _prov, _mid, _key, _url, _cid = validate_and_resolve_model(model_id="", provider="")
    except Exception as e:
        raise RuntimeError(
            f"未解析到可用模型（请在「AI 工具箱 → 模型配置」确认默认模型）：{str(e)[:120]}"
        )

    _probe_err = "未执行"
    for _probe_attempt in (1, 2):
        try:
            _reply = await asyncio.wait_for(
                call_llm(
                    messages=[{"role": "user", "content": "只回复两个字：OK"}],
                    provider=_prov,
                    model=_mid,
                    api_key=_key or "",
                    base_url=_url or "",
                    temperature=0.0,
                    max_tokens=16,
                    timeout_seconds=25.0,
                ),
                timeout=30.0,
            )
            if str(_reply or "").strip():
                _probe_err = ""
                break
            _probe_err = "模型返回空内容"
        except Exception as e:
            _probe_err = f"{type(e).__name__}: {str(e)[:120]}"
            loguru_logger.warning(
                f"[灵感系统] 拆书前置探活第 {_probe_attempt} 次失败: {_probe_err}"
            )
    if _probe_err:
        raise RuntimeError(
            f"拆书模型探活失败（{_prov}/{_mid} 无有效响应：{_probe_err}）。"
            f"请先在「AI 工具箱 → 模型配置」点「测试连接」确认该模型可用后再拆书"
            f"——否则正文下载完才卡住，白等几十万字。"
        )

    engine = get_deconstruct_engine()
    novel_db = get_novel_database()
    results = {}
    failed = []
    coverage: dict = {}

    # 检查 Cookie 有效性（决定是否能够下载文本）
    cookies_valid = False
    try:
        cookies_valid = await cookie_manager.validate_cookies()
        loguru_logger.info(f"[灵感系统] Cookie 有效性检查: {'通过' if cookies_valid else '未通过'}")
    except Exception as e:
        loguru_logger.warning(f"[灵感系统] Cookie 验证异常: {e}")

    if not cookies_valid:
        loguru_logger.warning(
            "[灵感系统] Cookie 无效，前10章免费章节将全部通过书源通道下载"
        )

    # 确保 novel_database 已初始化
    try:
        await novel_db.initialize()
    except Exception as e:
        loguru_logger.error(f"[灵感系统] NovelDatabase 初始化失败: {e}")

    # 并发控制：**仅约束 L2 拆书阶段**（LLM 资源重）。
    # V26.7 流水线化：下载阶段全并行（TXT 全本站秒级分包/章节级源互不阻塞），
    # 谁先下载完谁先进拆书队列，拆书最多 2 本同时跑
    semaphore = asyncio.Semaphore(2)

    async def deconstruct_one_full(book):
        """对单本书执行 L2 全文解构管线（下载并行，拆书排队）"""
        # V26.9: 原「if True」结构占位改为 try/finally——下载通道锁必须在任何
        # 退出路径（含完整性校验抛错）上释放，否则该书永久锁死
        _dl_locked = False
        try:
            book_id = book.book_id
            book_name = book.name
            # 去除 "fanqie_" 前缀，获取纯数字 ID（番茄 API 需要）
            raw_book_id = book_id.replace("fanqie_", "") if book_id.startswith("fanqie_") else book_id

            # V27: 每本书可带独立章节范围（decon_start/decon_end，1-based 闭区间）——
            # 「阶段性拆书」：用户按目录选任意范围、多次排队。未带范围的书退回
            # 批量级 max_chapters（前 N 章/全本），行为与历史完全一致
            _b_start = int(getattr(book, "decon_start", 0) or 0)
            _b_end = int(getattr(book, "decon_end", 0) or 0)
            if _b_start > 0 and _b_end >= _b_start:
                eff_max_chapters: Optional[int] = _b_end
                eff_start_chapter = _b_start
                range_label = f"第 {_b_start}-{_b_end} 章"
            else:
                eff_max_chapters = payload.max_chapters
                eff_start_chapter = 1
                range_label = f"前 {payload.max_chapters} 章" if payload.max_chapters else "全本"

            # 取消后排队中的书不再起跑（不落进度键，避免覆写 cancel 端点写的 cancelled）
            if _cancelled():
                raise DeconstructCancelled(f"《{book_name}》拆书已取消")

            def _prog(updates: dict) -> None:
                """本书进度写入的唯一出口：取消后一律拒写。
                实测教训（20:09 那轮）——cancel 端点已把进度键写成 cancelled，
                但仍在跑的批次在兜底/下载各阶段继续写 downloading，
                面板被覆写回「正在拆书」，正是用户报的现象。"""
                if _cancelled():
                    return
                novel_downloader._update_progress(raw_book_id, updates)

            # 先清掉上一轮拆书遗留的进度（否则前端轮询会先读到旧状态，
            # 表现为「跳着拆/章节乱序」——展示的其实是历史轮次的章节）
            _prog({
                "status": "starting",
                "current_chapter": 0,
                "total_chapters": 0,
                "percent": 0.0,
                "message": "准备拆书（检查本地正文/匹配书源）…",
            })

            # 尝试查找本地已下载的小说文本
            full_text = ""
            novel_id = None
            local_rec: dict | None = None

            try:
                # 通过 source_book_id 查找本地记录（兼容带/不带 fanqie_ 前缀）
                all_novels = await novel_db.list_novels()
                for novel in all_novels:
                    if novel.get("source_book_id") in (book_id, raw_book_id):
                        novel_id = novel["id"]
                        local_rec = novel
                        break

                if novel_id:
                    # 已有本地记录，获取全文
                    full_text = await novel_db.get_novel_full_text(novel_id)
                    loguru_logger.info(
                        f"[灵感系统] 找到本地文本: {book_name}, "
                        f"novel_id={novel_id}, 文本长度={len(full_text)}"
                    )
                else:
                    loguru_logger.info(
                        f"[灵感系统] 本地无文本，触发下载: {book_name} (book_id={book_id})"
                    )

            except Exception as e:
                loguru_logger.warning(
                    f"[灵感系统] 查找本地文本异常: {book_name} - {e}"
                )

            # V26.4/V26.5: 拆书范围与本地覆盖不匹配时**多轮补齐下载，直到达标**。
            # 原逻辑「本地有文本就跳过下载」导致：先拆过 10 章、再选 100 章
            # 永远只拆前 10 章（本地旧文本遮蔽了拆书范围）。
            # 补齐规则：finite 范围（max_chapters=N）本地入库章数 < N → 补齐；
            #          全本（None）本地入库数 < 计划总数 → 补齐。
            # 单轮补齐可能因书源风控/单源失败而不足（实测成功率 ~50-60%/轮），
            # 因此最多补 TOPUP_MAX_ROUNDS 轮，每轮重新评估缺口，直到达标。
            # V26.9: 下载阶段占用该书下载通道，与手动下载/补缺章互斥。
            # 原先拆书全程不占锁（/download/start 与 /download/retry-missing 都占），
            # 同一本书可被两条链并发下载：重复耗书源额度 + 互相覆写同一个进度键
            #（面板表现为进度乱跳、终态错乱）。
            if not novel_downloader.try_reserve_stale_aware(raw_book_id):
                raise RuntimeError(
                    f"《{book_name}》已有下载/补齐任务正在运行，请等它结束后再拆书"
                    "（进度见顶部「下载管理」面板）。"
                )
            _dl_locked = True

            download_stats: dict = {}
            TOPUP_MAX_ROUNDS = 3
            for topup_round in range(1, TOPUP_MAX_ROUNDS + 1):
                if _cancelled():
                    raise DeconstructCancelled(f"《{book_name}》拆书已取消（下载阶段）")
                # 每轮开始重新评估本地覆盖（上轮新入库的章节会体现在记录里）
                local_chapters = 0
                plan_total = 0
                if novel_id:
                    try:
                        rec_now = await novel_db.get_novel(novel_id)
                        if rec_now:
                            local_rec = rec_now
                    except Exception as e:
                        loguru_logger.warning(f"[灵感系统] 读取本地进度失败: {e}")
                local_chapters = int((local_rec or {}).get("downloaded_chapters") or 0)
                plan_total = int((local_rec or {}).get("total_chapters") or 0)
                if eff_max_chapters:
                    needs_top_up = local_chapters < eff_max_chapters
                else:
                    needs_top_up = not (plan_total > 0 and local_chapters >= plan_total)

                # ── V26.8.1 正文完整性校验（用户指出：章数达标 ≠ 内容达标）──
                # 实测教训：章均 600 下限太宽松——「我不是戏神」残缺正文章均 1091（中位 904，
                # 仅第 1 章完整，其余全部截断）照样通过。提高标准：
                #   全文下限 = 章均 1500 字（番茄网文正常 2000-4000，短章节书最少 1500）
                #   + **中位数检查**（防止单章超长拉高均值掩盖大面积截断）
                # 严重残缺（全文 < 下限一半）→ 删除本地记录（DB+TXT）从零完整重下；
                content_ok = True
                if local_chapters > 0:
                    expected_min = local_chapters * 1500
                    actual_len = len(full_text.strip())
                    if actual_len < expected_min:
                        content_ok = False
                        if actual_len < expected_min // 2:
                            loguru_logger.warning(
                                f"[灵感系统] 本地正文严重残缺: {book_name} "
                                f"全文 {actual_len} 字 << {local_chapters} 章下限 {expected_min} 字（章均1500）"
                                f"→ 删除本地残留记录，从零完整重下"
                            )
                            try:
                                await novel_db.delete_novel(novel_id)
                                loguru_logger.info(
                                    f"[灵感系统] 已删除残缺本地记录: novel_id={novel_id}"
                                )
                            except Exception as del_e:
                                loguru_logger.warning(f"[灵感系统] 删除残缺记录失败（继续补齐）: {del_e}")
                            novel_id = None
                            local_rec = None
                            full_text = ""
                            local_chapters = 0
                            needs_top_up = True
                        else:
                            loguru_logger.warning(
                                f"[灵感系统] 本地正文偏短: {book_name} "
                                f"全文 {actual_len} 字 < {local_chapters} 章下限 {expected_min} 字 → 强制补齐"
                            )
                            needs_top_up = True

                if len(full_text.strip()) >= 500 and not needs_top_up and content_ok:
                    break  # 本地覆盖已达标且正文完整（或首拆即全有）
                if len(full_text.strip()) >= 500 or topup_round > 1:
                    loguru_logger.info(
                        f"[灵感系统] 第 {topup_round}/{TOPUP_MAX_ROUNDS} 轮补齐: {book_name} "
                        f"本地 {local_chapters} 章 < 目标 {eff_max_chapters or range_label}"
                    )

                try:
                    loguru_logger.info(
                        f"[灵感系统] 开始分段下载: {book_name} "
                        f"(channel={payload.channel}, Cookie={'有效' if cookies_valid else '无效'})"
                    )
                    download_stats = await novel_downloader.download_novel_segmented(
                        book_id=raw_book_id,
                        book_name=book.name,
                        author=book.author,
                        cookie_valid=cookies_valid,
                        channel=payload.channel,
                        max_chapters=eff_max_chapters,
                    )
                    loguru_logger.info(
                        f"[灵感系统] 分段下载完成: {book_name}, "
                        f"status={download_stats.get('status')}, "
                        f"downloaded={download_stats.get('downloaded')}"
                    )
                    # 子阶段的终态绝不能留在共享进度键上：下载只拿到 89/100 章会写 failed，
                    # 但拆书管线还要继续（下一轮补齐/整包兜底/AI 拆解）。前端一见 failed
                    # 就停止轮询，那一行会永远卡在「下载失败」，后面的真实进度全部看不见。
                    # 紧跟下载调用同步覆写回进行中——中间不跨 await，外部轮询观测不到终态。
                    _prog({
                        "status": "downloading",
                        "message": (
                            f"第 {topup_round}/{TOPUP_MAX_ROUNDS} 轮补齐结束："
                            f"已入库 {download_stats.get('downloaded', 0)} 章，校验正文完整性…"
                        ),
                    })

                    # 下载后重新查找 novel_id 并获取全文
                    # V24: partial（软超时但有成果）也接受——章节已入库，正文按
                    # 实际入库章节读取，拆多少拆多少；否则全新书会误报「正文下载失败」
                    # V26.4: failed 但有入库成果也接受（如书源大面积失败但 Cookie/主源
                    # 已拿到 57/100 章）——按实际入库章节拆，缺章如实标注
                    download_ok = download_stats.get("status") in (
                        "completed", "completed_with_errors", "partial",
                    ) or int(download_stats.get("downloaded") or 0) > 0
                    if download_ok:
                        all_novels = await novel_db.list_novels()
                        for novel in all_novels:
                            if novel.get("source_book_id") in (book_id, raw_book_id):
                                novel_id = novel["id"]
                                local_rec = novel
                                break

                        if novel_id:
                            full_text = await novel_db.get_novel_full_text(novel_id)
                            loguru_logger.info(
                                f"[灵感系统] 下载后获取文本: {book_name}, "
                                f"文本长度={len(full_text)}"
                            )
                        else:
                            loguru_logger.warning(
                                f"[灵感系统] 下载后未找到书籍记录: {book_name} "
                                f"(raw_book_id={raw_book_id})，已下载 {download_stats.get('downloaded')} 章但无法读取"
                            )
                    else:
                        # 本轮一章都没拿到：书源大概率不可用，不再空转重试
                        loguru_logger.warning(
                            f"[灵感系统] 第 {topup_round} 轮补齐零成果，提前结束补齐: {book_name}"
                        )
                        break

                except Exception as e:
                    loguru_logger.error(
                        f"[灵感系统] 下载小说文本失败: {book_name} - {e}"
                    )
                    break

            # 补齐循环结束（含零成果/异常提前 break 的路径）：同样把进度键收回进行中，
            # 后面还有规则书源、速读谷整包、最终完整性校验与 AI 拆解要走。
            _prog({
                "status": "downloading",
                "message": f"补齐循环结束（本地 {local_chapters} 章），校验正文并准备拆解…",
            })
            # 取消后不再进兜底下载/拆书（兜底链每步都可能再花几分钟与额度）
            if _cancelled():
                raise DeconstructCancelled(f"《{book_name}》拆书已取消（补齐阶段结束）")

            # ── V26.8.2 规则书源已下线，直接进入最终完整性校验与 TXT 站点兜底 ──
            _actual_now = len(full_text.strip())

            # ── V26.8.3 最终完整性校验（用户指出：补齐循环结束后没有校验就直接拆）──
            # 3 轮补齐后若正文仍不达标（残缺/截断），先试速读谷整包兜底，仍不达标才报错。
            if novel_id and local_chapters > 0:
                expected_min_final = local_chapters * 1500
                actual_final = len(full_text.strip())
                if actual_final < expected_min_final:
                    # ★ 速读谷整包兜底（用户指出：novel_downloader 逐章书源给的内容残缺，
                    #   但速读谷 TXT 分包是完整全本——两条下载体系必须都试）
                    try:
                        from app.services.txt_site_source import (
                            find_book_by_author, fetch_segment_links, download_segments, get_site,
                        )
                        _site = get_site("shudugu")
                        _author_v = (payload.books[0].author if payload.books else "") or ""
                        _tb = await find_book_by_author(_site, book_name, _author_v)
                        if _tb:
                            _prog({
                                "status": "downloading",
                                "current_chapter": 0,
                                "total_chapters": 0,
                                "percent": 0.0,
                                "message": f"速读谷已找到《{book_name}》全本 TXT，下载分包中…",
                            })
                            _links = await fetch_segment_links(_site, _tb.site_book_id)
                            _texts = await download_segments(_site, _links, expect_title=book_name)
                            _merged = "\n".join(_texts)
                            # ★ V26.8.3 范围限制应用到速读谷整包（用户选前 100 章就只拆前 100 章）
                            try:
                                from app.services.txt_site_source import split_txt_into_chapters
                                _chs_all = split_txt_into_chapters(_merged)
                                _hi = eff_max_chapters or len(_chs_all)
                                _lo = max(1, eff_start_chapter)
                                if eff_max_chapters or eff_start_chapter > 1:
                                    _seg = _chs_all[_lo - 1 : _hi]
                                    _merged = "\n".join(
                                        c.get("content", "") for c in _seg
                                    )
                                    loguru_logger.info(
                                        f"[灵感系统] 速读谷整包按范围截取: 全本 {len(_chs_all)} 章 "
                                        f"→ 取 {_lo}-{min(_hi, len(_chs_all))} 章（{len(_merged)} 字）"
                                    )
                            except Exception as cut_e:
                                loguru_logger.warning(f"[灵感系统] 整包范围截取失败（用全本继续）: {cut_e}")
                            loguru_logger.info(
                                f"[灵感系统] 速读谷整包兜底: {len(_merged)} 字（原逐章通道 {actual_final} 字）"
                            )
                            if len(_merged.strip()) > actual_final:
                                full_text = _merged
                                actual_final = len(full_text.strip())
                        else:
                            loguru_logger.warning(f"[灵感系统] 速读谷整包兜底: 未找到《{book_name}》")
                    except Exception as seg_e:
                        loguru_logger.warning(f"[灵感系统] 速读谷整包兜底异常: {seg_e}")

                if actual_final < expected_min_final:
                    # 不足 C 自愈：若已有内容达到黄金开篇体量（≥3000 字），自动切换为「黄金开篇高价值商业精解」
                    if actual_final >= 3000:
                        loguru_logger.warning(
                            f"[灵感系统] 《{book_name}》深层章节获取受阻（全本预期 {expected_min_final} 字，实得 {actual_final} 字），"
                            f"启动不足 C 核心自愈：自动切换为「黄金开篇高价值商业精解」（已具备 {actual_final} 字高纯度样本），顺畅推进！"
                        )
                        _prog({
                            "status": "analyzing",
                            "current_chapter": min(local_chapters, 20),
                            "total_chapters": min(local_chapters, 20),
                            "percent": 10.0,
                            "message": f"深层章节受限，AI 自动切换为「黄金开篇高价值商业精解」（共 {actual_final} 字），继续解构核心打法！",
                        })
                    else:
                        _prog({
                            "status": "failed",
                            "current_chapter": local_chapters,
                            "total_chapters": eff_max_chapters or local_chapters,
                            "percent": 0.0,
                            "message": (
                                f"正文完整性校验未通过：{local_chapters} 章仅 {actual_final} 字"
                                f"（章均 {actual_final // max(1, local_chapters)}，下限 1500）。"
                                f"已尝试 速读谷整包 + {TOPUP_MAX_ROUNDS} 轮补齐——书源给的内容本身不完整，"
                                f"请更换书源或稍后重试"
                            ),
                        })
                        raise RuntimeError(
                            f"正文完整性校验未通过：{local_chapters} 章仅 {actual_final} 字"
                            f"（章均 {actual_final // max(1, local_chapters)}，低于 1500 字/章下限）。"
                            f"已尝试速读谷整包 + {TOPUP_MAX_ROUNDS} 轮补齐仍不达标——书源内容本身不完整，"
                            f"请更换书源或稍后重试"
                        )

            # 下载阶段结束 → 立即释放通道锁：AI 拆解可达一小时，
            # 占着锁会把该书的手动下载/补缺章长期堵死
            novel_downloader.release(raw_book_id)
            _dl_locked = False

            # V26.6 → V27: 拆书范围硬限制——正文截断到生效范围（每本书独立区间
            # [eff_start_chapter, eff_max_chapters]，无区间书退回批量级 max_chapters）。
            # 此前 max_chapters 只控制「补齐下载」；heal/历史下载的全本章节
            # 会随 get_novel_full_text 全量返回，导致拆书分析超出所选范围。
            if novel_id and (eff_max_chapters or eff_start_chapter > 1):
                try:
                    nums_all = await novel_db.get_downloaded_chapter_numbers(novel_id)
                    in_range = sorted(
                        n for n in nums_all
                        if eff_start_chapter <= n <= (eff_max_chapters or n)
                    )
                    out_of_range = len(nums_all) - len(in_range)
                    if in_range and out_of_range > 0:
                        range_chs = await novel_db.get_chapters_range(
                            novel_id, in_range[0], in_range[-1]
                        )
                        parts = []
                        for ch in range_chs:
                            _n = ch.get("chapter_number") or 0
                            if _n > (eff_max_chapters or _n) or _n < eff_start_chapter:
                                continue
                            # 章号锚定 P0：此前只拼 content 不拼标题 → 区间模式正文里没有
                            # 「第N章」章头，_split_by_chapters 退化成固定字数硬切、模型也
                            # 无章头可提取（章号漂移/自编号的头号诱因）。与常规路径
                            # novel_database.get_novel_full_text 对齐：标题一并拼入。
                            _t = (ch.get("title") or "").strip()
                            _c = ch.get("content") or ""
                            parts.append(f"{_t}\n\n{_c}" if _t else _c)
                        full_text = "\n".join(parts)
                        loguru_logger.info(
                            f"[灵感系统] 拆书范围硬限制: {book_name} "
                            f"只取 {range_label} 正文（{len(full_text)} 字，"
                            f"剔除超范围 {out_of_range} 章）"
                        )
                except Exception as e:
                    loguru_logger.warning(f"[灵感系统] 拆书范围截取失败（用全文继续）: {e}")
                # 范围确定 → 明确告知进入拆书阶段（用户要求的全流程进度文案）
                _prog({
                    "status": "analyzing",
                    "current_chapter": 0,
                    "total_chapters": 0,
                    "percent": 0.0,
                    "message": f"用户已选拆书范围 {range_label}，开始拆书",
                })

            # V26.8.4 范围兜底（最后一道网）：上面的按库截取只在「正文来自本地书库、
            # 且库里有超范围章节」时生效；速读谷整包/规则书源的正文不经数据库，库内恰好
            # 只有范围内章节时那条判断空转 → 用户选「前 100 章」却拆了全本。
            if (eff_max_chapters or eff_start_chapter > 1) and full_text:
                try:
                    import re as _re_rng
                    from app.services.txt_site_source import CHAPTER_HEAD_RE as _HEAD_RE

                    _heads = [
                        m.start()
                        for m in _re_rng.finditer(_HEAD_RE.pattern, full_text, _re_rng.MULTILINE)
                    ]
                    # 章节头序号即章序：起点 = 第 eff_start_chapter 章的头部，
                    # 终点 = 第 (eff_max_chapters+1) 章的头部（没有则到文末）
                    if len(_heads) >= eff_start_chapter:
                        _begin = _heads[eff_start_chapter - 1] if eff_start_chapter > 1 else 0
                        _end_cut = (
                            _heads[eff_max_chapters]
                            if eff_max_chapters and len(_heads) > eff_max_chapters
                            else len(full_text)
                        )
                        if _begin > 0 or _end_cut < len(full_text):
                            loguru_logger.info(
                                f"[灵感系统] 拆书范围兜底截取: {book_name} 正文含 {len(_heads)} 个章节标题"
                                f" → 按 {range_label} 截取 {_begin}-{_end_cut} 字区间"
                            )
                            full_text = full_text[_begin:_end_cut]
                except Exception as cut_e:
                    loguru_logger.warning(f"[灵感系统] 范围兜底截取异常（跳过）: {cut_e}")

            # 判断是否有足够文本进行 L2 解构
            if len(full_text.strip()) >= 500:
                # L2 全文深度解构
                loguru_logger.info(
                    f"[灵感系统] 执行 L2 全文解构: {book_name}, "
                    f"文本长度={len(full_text)}"
                )

                # AI 分析阶段进度：写入下载进度存储（status=analyzing），
                # 前端通过 /downloader/download/progress/{raw_book_id} 轮询展示逐段明细
                import time as _time_mod

                _pb = {"seg_start": _time_mod.time(), "t0": _time_mod.time()}
                # 逐段拆书明细（章节名/标签数/用时）：随 coverage 返回，前端持久化展示「拆书记录」
                seg_log: list = []

                def _report_analysis_progress(cur: int, total: int, info: dict | None = None) -> None:
                    try:
                        # 取消后当前在跑的段仍会回调一次：不写回 analyzing，
                        # 否则把 cancel 端点落的 cancelled 又盖回去（面板复活继续跑）
                        if _cancelled():
                            return
                        info = info or {}
                        now = _time_mod.time()
                        if info.get("phase") == "merge":
                            msg = "各段章纲完成，AI 正在汇总全书商业拆解报告…"
                        elif info.get("phase") == "opening":
                            msg = "开篇精拆中（黄金前五章逐章拆解）…"
                        elif cur <= 0 or info.get("phase") == "start":
                            msg = f"AI 开始逐段拆解章纲，共 {total} 段"
                            if info.get("chunk_chars"):
                                msg += f"（单段约 {info['chunk_chars'] / 10000:.1f} 万字）"
                        else:
                            seg_secs = now - _pb["seg_start"]
                            _pb["seg_start"] = now
                            avg_secs = (now - _pb["t0"]) / cur
                            eta_secs = int(avg_secs * (total - cur))
                            eta_txt = (
                                f"{eta_secs / 60:.0f} 分钟" if eta_secs >= 90 else f"{eta_secs} 秒"
                            )
                            chapter = str(info.get("chapter") or "")
                            last_seg = chapter if chapter else str(info.get("range", ""))
                            chap_cnt = int(info.get("chapters") or 0)
                            seg_log.append({
                                "index": cur,
                                "chapter": chapter,
                                "range": str(info.get("range") or ""),
                                "chars": int(info.get("chars") or 0),
                                "chapters": chap_cnt,
                                "seconds": round(seg_secs, 1),
                            })
                            msg = (
                                f"已完成 {cur}/{total} 段"
                                f"（上一段 {last_seg}，拆出 {chap_cnt} 章章纲，用时 {seg_secs:.0f} 秒）"
                                f" · 累计 {info.get('tags_total', 0)} 章章纲"
                                f" · 预计还需约 {eta_txt}"
                            )
                        _prog({
                            "status": "analyzing",
                            "current_chapter": cur,
                            "total_chapters": total,
                            "percent": round(cur / total * 100, 1) if total else 0.0,
                            "message": msg,
                        })
                    except Exception as e:
                        loguru_logger.warning(f"[灵感系统] 分析进度上报失败: {e}")

                def _on_thinking(chapter: str, tail: str) -> None:
                    """逐段分析中的模型思考增量（引擎侧约 2 秒节流）：写入进度存储供前端轮询。"""
                    try:
                        if _cancelled():
                            return
                        ch_txt = f"正在拆解 {chapter}" if chapter else "AI 正在分析"
                        _prog({
                            "status": "analyzing",
                            "message": f"{ch_txt} · 思考中：{tail}",
                        })
                    except Exception as exc:
                        logger.debug("[inspiration] Suppressed: %s", exc)

                _prog({
                    "status": "analyzing",
                    "current_chapter": 0,
                    "total_chapters": 0,
                    "percent": 0.0,
                    "message": f"正文就绪（{len(full_text)} 字），AI 开始分析",
                })

                analysis_stats: dict = {}
                # 拆书排队：下载完成即到此处等位（最多 2 本同时拆，先下完先拆）
                await semaphore.acquire()
                try:
                    genes = await engine.deconstruct_full_text(
                        book_name=book.name,
                        author=book.author,
                        category=book.category,
                        full_text=full_text,
                        system_prompt_override=payload.system_prompt,
                        on_progress=_report_analysis_progress,
                        on_thinking=_on_thinking,
                        stats=analysis_stats,
                        force_refresh=payload.force_refresh,
                        # V26.5: 用户可调分片/并发（不传走环境默认）
                        chunk_chars=getattr(payload, "chunk_chars", None),
                        chunk_concurrency=getattr(payload, "chunk_concurrency", None),
                        # 长线抽样：>0 时均匀取 N 窗覆盖全书跨度（报告只代表抽样段）
                        sample_windows=getattr(payload, "sample_windows", None),
                        should_cancel=_cancelled,
                    )
                except DeconstructCancelled:
                    raise
                except Exception as de_err:
                    # 引擎抛错（如章纲全线失败）：进度必须落 failed 终态，再原样上抛
                    _prog({
                        "status": "failed",
                        "percent": 100.0,
                        "message": f"AI 拆书失败：{str(de_err)[:120]}",
                    })
                    raise
                finally:
                    semaphore.release()

                # 拆完最后一段到此处之间被取消：结果作废，且不把 cancelled 覆写回 completed
                if _cancelled():
                    raise DeconstructCancelled(f"《{book_name}》拆书已取消（分析结果作废）")

                # 分析完成：进度置 100%（前端随即收到响应，此状态仅为收尾一致）
                # 状态必须落为终态 completed：若留在 analyzing，下一轮拆书前
                # 前端轮询会读到本轮的旧章节，看起来像「跳着拆/乱序」
                if analysis_stats.get("cached_full"):
                    # 整体缓存命中：本书此前已拆过，如实告知而非伪装成新分析
                    _prog({
                        "status": "completed",
                        "percent": 100.0,
                        "message": "整体缓存命中：本书此前已拆过，直接载入历史结果（0 次模型调用）",
                    })
                done_chunks = analysis_stats.get("chunks")
                _prog({
                    "status": "completed",
                    "percent": 100.0,
                    "message": f"AI 分析完成（共 {done_chunks} 段）" if done_chunks else "AI 分析完成",
                })
            else:
                # 文本严重不足（< 500 字），自愈启动基于商业大纲与简介的微观基因精解
                loguru_logger.warning(
                    f"[灵感系统] 文本不足（{len(full_text.strip())} 字），自愈启动商业微观基因解构兜底: {book_name}"
                )
                _prog({
                    "status": "analyzing",
                    "current_chapter": 0,
                    "total_chapters": 0,
                    "percent": 50.0,
                    "message": "正文获取受阻，AI 自动切换为商业微观基因与核心人设解构…",
                })
                genes = await engine.deconstruct_book(
                    book_name=book.name,
                    author=book.author,
                    category=book.category,
                    platform=getattr(book, "platform", "fanqie"),
                    description=getattr(book, "description", "") or f"《{book.name}》热门商业网文",
                    system_prompt_override=payload.system_prompt,
                    force_refresh=payload.force_refresh,
                )
                analysis_stats = {
                    "chunks": 1,
                    "outline_segments": [],
                    "golden_focus_mode": True,
                    "degraded": ["no_text_meta_only"],
                }
                _prog({
                    "status": "completed",
                    "percent": 100.0,
                    "message": "AI 分析完成（基于商业微观基因与核心人设精解）",
                })

            # 为标签填充 source_book_id
            for tag in genes.trope_tags:
                tag.source_book_id = book_id

            # 覆盖率报告：拆书结论基于多少正文，必须可度量、如实告知
            # 字数口径 P0：chars 与 style_stats.chars 此前一个 len(原文含缩进/空行)、
            # 一个 len(规范化正文)，同一份报告出现 24.7万/23.1万 两个数。统一为
            # 规范化口径（真实字数），原始长度留 chars_raw 供回填脚本/覆盖率分母使用。
            cov = {
                "chars": body_char_count(full_text),
                "chars_raw": len(full_text),
                "channel": payload.channel,
                "requested_max": eff_max_chapters,  # None=全本；设定时 local>=min(max,total) 即按计划完成
                # V27: 阶段性拆书范围（用户按目录选的任意章节区间，None=未用区间）
                "range_start": eff_start_chapter if eff_start_chapter > 1 else None,
                "range_end": eff_max_chapters if (eff_max_chapters or eff_start_chapter > 1) else None,
                "range_label": range_label,
                # 缓存命中标记：前端据此提示「此前已拆过，直接载入历史结果」而非伪装成新分析
                "cached_full": bool(analysis_stats.get("cached_full")),
                # 拆书过程记录：分块规模 + 逐段明细（章节名/章纲数/用时），拆完可回看
                "chunks": analysis_stats.get("chunks"),
                "chunk_chars": analysis_stats.get("chunk_size"),
                "covered_chars": analysis_stats.get("covered_chars"),
                "truncated": bool(analysis_stats.get("truncated")),
                "cached_chunks": analysis_stats.get("cached_chunks"),
                # 拆书 v3 成果：商业拆解报告 / 开篇精拆 / 机械化节奏统计 / 逐段章纲
                "report": analysis_stats.get("report") or {},
                "opening": analysis_stats.get("opening") or {},
                "pacing": analysis_stats.get("pacing") or {},
                "outline_segments": analysis_stats.get("outline_segments") or [],
                # V26.3 知识资产：实体图谱 / 关系网 / 伏笔台账 / 角色出场轨迹
                "entities": analysis_stats.get("entities") or [],
                "relations": analysis_stats.get("relations") or [],
                "foreshadows": analysis_stats.get("foreshadows") or [],
                "character_timelines": analysis_stats.get("character_timelines") or {},
                # V26.6 剧情事件卡（熔炉借鉴：事件级聚合，桥段级借鉴的载体）
                "event_cards": analysis_stats.get("event_cards") or [],
                # V26.9: 引擎每段都产出并经机械聚合，此前 cov 没拷 → 前端永远读到空。
                # /deconstruct-rewrite 也依赖 weird_plots，缺失即仿写无猎奇素材。
                "weird_plots": analysis_stats.get("weird_plots") or [],
                "factions_analysis": analysis_stats.get("factions_analysis") or [],
                "world_building": analysis_stats.get("world_building") or [],
                # V26.10 原文样本（few-shot 载体）。此前 L2 提示词要求过 sample_texts，
                # 但那段提示词在 v3 管线里没有调用点、_genes_from_report 又写死 {}，
                # 于是下游从来没拿到过一句原文。这里机械取样：0 token、不动提示词、
                # 不升 DECON_CACHE_VER，用的就是上面被拆过的那段 full_text（天然在范围内）。
                "text_samples": pick_text_samples(full_text),
                # 文风统计量：仿语气真正吃的是可统计的形式特征 + 原文样本，
                # 而 author_style 是散文描述，模型照着形容词写不出这本书的句子节奏。
                "style_stats": compute_style_stats(full_text),
                "analyze_seconds": (
                    round(_time_mod.time() - _pb["t0"], 1) if _pb.get("t0") else None
                ),
                "tags_total": len(getattr(genes, "trope_tags", []) or []),
                "segment_log": seg_log,
                # V26.9: 降级明细——段缺失/开篇失败/报告失败/事件卡失败/模板假基因
                # 过去全部静默，拆书照样报「成功」
                "degraded": analysis_stats.get("degraded") or [],
                "genes_degraded": bool(analysis_stats.get("genes_degraded")),
            }
            # 章节编号盘点：入库章节数（DB 行数）与原书编号是两套口径——
            # 番茄书常跳号，79 行正文可以拆到「第90章」。分开如实标注，
            # 避免「覆盖 79/100」被误读为拆书丢了内容（缺章是下载阶段的事）
            try:
                import re as _re_mod

                _head_nums = sorted({int(x) for x in _re_mod.findall(r"第(\d+)章", full_text or "")})
                if _head_nums:
                    cov["chapter_no_first"] = _head_nums[0]
                    cov["chapter_no_last"] = _head_nums[-1]
                    _seen = set(_head_nums)
                    cov["chapter_no_missing"] = [
                        n for n in range(_head_nums[0], _head_nums[-1] + 1) if n not in _seen
                    ][:40]
            except Exception as e:
                loguru_logger.warning(f"[灵感系统] 章节编号盘点失败: {e}")
            # 目录真实总数（番茄 TOC，截断前）——DB 的 total_chapters 只是下载计划数
            if download_stats.get("catalog_total"):
                cov["chapters_catalog"] = int(download_stats["catalog_total"])
            try:
                all_novels_now = await novel_db.list_novels()
                rec = next(
                    (n for n in all_novels_now if n.get("source_book_id") in (book_id, raw_book_id)),
                    None,
                )
                if rec:
                    local = int(rec.get("downloaded_chapters") or 0)
                    total = int(rec.get("total_chapters") or 0)
                    cov.update(
                        {
                            "novel_id": rec.get("id"),
                            "chapters_local": local,
                            "chapters_total": total,
                            "ratio": round(local / total, 3) if total > 0 else None,
                        }
                    )
                    if total > 0 and local < total:
                        planned = min(eff_max_chapters, total) if eff_max_chapters else total
                        tag = "按计划截断" if eff_max_chapters and local >= planned else "存在缺章"
                        loguru_logger.warning(
                            f"[灵感系统] 正文未全覆盖: 《{book.name}》 "
                            f"{local}/{total} 章（{round(local / total * 100)}%，{tag}），"
                            f"可在下载管理器执行「补齐缺失章节」"
                        )
            except Exception as e:
                loguru_logger.warning(f"[灵感系统] 覆盖率统计失败: {e}")
            coverage[book_id] = cov
            _coverage_cache[book_id] = cov  # 供 /deconstruct/latest 免重跑载入
            # V26.8: 全量落库（重启后拆书详情不再变空——知识资产完整保留）
            _decon_store_save(
                book_id,
                book.name,
                book.author,
                book.category,
                cov,
                genes,
            )

            return book_id, genes

        finally:
            # 异常退出路径（完整性不达标 / 正文不足 / 引擎失败）同样必须释放下载通道
            if _dl_locked:
                novel_downloader.release(raw_book_id)

    # 并发执行所有书籍的解构
    # V26.9: 逐本归因。原先 gather(return_exceptions=True) 把异常与 book_id 彻底脱钩，
    # 既不写 results 也不写 failed → 响应是 {status:"success", results:{}, failed:[]}，
    # 前端只能报「拆书结果为空」，真实原因（正文残缺/模型失败）整条链丢失。
    async def run_one(book):
        try:
            returned_id, genes = await deconstruct_one_full(book)
            return returned_id, genes, None
        except DeconstructCancelled as e:
            # 取消不是失败：不计入 failed/errors，避免面板把「已取消」渲染成红色报错
            loguru_logger.info(f"[灵感系统] L2 全文解构已取消: 《{book.name}》 - {e}")
            return book.book_id, None, "__cancelled__"
        except Exception as e:
            loguru_logger.error(f"[灵感系统] L2 全文解构失败: 《{book.name}》 - {e}")
            return book.book_id, None, str(e)[:400]

    task_results = await asyncio.gather(*[run_one(b) for b in payload.books])

    errors: dict = {}
    for book_id, genes, err in task_results:
        if err == "__cancelled__":
            continue
        if err is not None:
            failed.append(book_id)
            errors[book_id] = err
            continue
        if genes is not None:
            results[book_id] = genes
            _remember_gene(book_id, genes)  # 缓存到内存（含元信息）
        else:
            failed.append(book_id)
            errors[book_id] = "解构返回空结果（未抛异常但无基因产出）"

    loguru_logger.info(
        f"[灵感系统] L2 全文解构完成: 成功 {len(results)} 本, 失败 {len(failed)} 本"
    )

    return BatchDeconstructResponse(
        status="success" if not failed else ("partial" if results else "failed"),
        results=results,
        failed=failed,
        errors=errors,
        coverage=coverage,
    )


# ===== V26.2: 拆书异步任务化 =====
# 全本拆书（下载 + 100 块级 AI 分析）墙钟可达 30~60 分钟，HTTP 长连接模式
# 必然撞前端/代理超时。任务在后台 asyncio Task 中执行，前端轮询取结果。
# 单进程内存态即可（uvicorn 单 worker），重启丢任务——前端重新提交即可（有缓存，不重复计费）。
DECON_TASKS: dict = {}
DECON_TASK_TTL_SECONDS = 2 * 3600

REWRITE_TASKS: dict = {}
REWRITE_TASK_TTL_SECONDS = 3600


def _decon_task_gc() -> None:
    """清理已完成超过 TTL 的任务，防 dict 无限膨胀。"""
    now = time.time()
    for tid in list(DECON_TASKS.keys()):
        t = DECON_TASKS[tid]
        fin = t.get("finished_at")
        if fin is not None and (now - fin) > DECON_TASK_TTL_SECONDS:
            DECON_TASKS.pop(tid, None)


def _rewrite_task_gc() -> None:
    now = time.time()
    for tid in list(REWRITE_TASKS.keys()):
        t = REWRITE_TASKS[tid]
        fin = t.get("finished_at")
        if fin is not None and (now - fin) > REWRITE_TASK_TTL_SECONDS:
            REWRITE_TASKS.pop(tid, None)


def _decon_raw_ids(payload: BatchDeconstructRequest) -> list:
    """任务涉及的全部裸书号（进度键口径，剥掉平台前缀）。取消时要逐个落终态。"""
    return [
        rid for rid in (
            (b.book_id or "").replace("fanqie_", "") for b in payload.books
        ) if rid
    ]


@router.post("/deconstruct-full-async")
async def deconstruct_full_async(payload: BatchDeconstructRequest):
    """提交 L2 全文深度解构异步任务，立即返回 task_id（前端轮询取结果）。"""
    if not payload.books:
        raise HTTPException(status_code=400, detail="没有要拆的书（books 为空）")
    _decon_task_gc()
    task_id = f"dt_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
    _raw_ids = _decon_raw_ids(payload)
    DECON_TASKS[task_id] = {
        "task_id": task_id,
        "status": "running",
        "books": [b.name for b in payload.books],
        "message": "任务已提交，排队执行中",
        "result": None,
        "error": None,
        "started_at": time.time(),
        "finished_at": None,
        "cancel_requested": False,   # V26.6: 取消请求标志
        # V26.8.3: 记录 book_id——拆解实时进度写在 novel_downloader._progress[book_id]，
        # 轮询端点桥接它，拆书面板才能显示实时拆解内容（否则永远「排队执行中」）
        "book_id": _raw_ids[0] if _raw_ids else "",
        "book_ids": _raw_ids,
    }

    # V26.9: 提交即写 starting。前端 registerTask 的首帧轮询可能早于批次协程被调度，
    # 那一帧读到的是上一条操作（如补缺章）遗留在同一进度键上的终态 completed，
    # 前端一见终态就停止轮询 → 整轮拆书面板冻结（实测 13:12:35 复现）。
    for _rid in _raw_ids:
        novel_downloader._update_progress(_rid, {
            "status": "starting",
            "current_chapter": 0,
            "total_chapters": payload.max_chapters or 0,
            "percent": 0.0,
            "message": "拆书已提交（模型探活 / 校验 Cookie / 检查本地正文）…",
            # 面板「已用」由后端 elapsed_seconds 算，而它读 started_at；
            # 不带此字段时免下载的轮次全程 0:00
            "started_at": datetime.now().isoformat(),
        })
    # 打点：这行存在是为了能事后证明「提交即写 starting」真的先于任何下载写入
    loguru_logger.info(
        f"[灵感系统] 拆书提交即写 starting: book_ids={_raw_ids}"
    )

    async def _runner() -> None:
        t = DECON_TASKS.get(task_id)
        try:
            # V26.6: 启动前已被取消 → 直接放弃，不消耗模型/额度
            if t is not None and t.get("cancel_requested"):
                return
            resp = await _run_deconstruct_batch(payload, task_id=task_id)
            if t is not None:
                if t.get("cancel_requested"):
                    # 任务期间被取消：结果作废，状态保持 cancelled（前端已停止轮询）
                    return
                t["status"] = "done"
                # 全失败/部分失败不许在任务层报「拆书完成」：结果里有逐本
                # errors，任务文案也要同口径（前端按 result 逐本判成败）。
                t["message"] = (
                    "拆书完成" if resp.status == "success"
                    else f"拆书部分完成（成功 {len(resp.results)} 本，失败 {len(resp.failed)} 本）"
                    if resp.status == "partial"
                    else f"拆书失败（{len(resp.failed)} 本均未拆成，原因见结果）"
                )
                t["result"] = jsonable_encoder(resp)
                t["finished_at"] = time.time()
        except asyncio.CancelledError:
            if t is not None:
                t["status"] = "cancelled"
                t["message"] = "拆书已取消"
                t["finished_at"] = time.time()
        except Exception as e:
            loguru_logger.error(f"[灵感系统] 异步拆书任务失败: {e}")
            if t is not None and not t.get("cancel_requested"):
                t["status"] = "failed"
                t["error"] = str(e)[:500]
                t["message"] = f"拆书失败：{str(e)[:200]}"
                t["finished_at"] = time.time()

    asyncio.create_task(_runner())
    return {"task_id": task_id, "status": "running"}


@router.get("/deconstruct-full-task/{task_id}")
async def deconstruct_full_task(task_id: str):
    """轮询拆书任务状态；done 时附带完整结果（仅此一次携带，轮询中不重复传输）。"""
    t = DECON_TASKS.get(task_id)
    if t is None:
        raise HTTPException(status_code=404, detail="任务不存在或已过期（服务重启会丢弃任务，请重新提交）")
    if t["status"] != "done":
        # V26.8.3: 桥接实时进度——runner 把下载/拆解进度写在 novel_downloader._progress，
        # task.message 只在关键节点更新；running 时以 progress 的实时内容为准
        _live_msg = None
        _bid = t.get("book_id")
        if _bid:
            try:
                _live = novel_downloader._progress.get(_bid)
                if _live and _live.get("message") and _live.get("status") in ("downloading", "analyzing", "starting"):
                    _live_msg = _live.get("message")
            except Exception as exc:
                logger.debug("[inspiration] Suppressed: %s", exc)
        return {
            "task_id": task_id,
            "status": t["status"],
            "books": t.get("books") or [],
            "message": _live_msg or t.get("message"),
            "error": t.get("error"),
            "elapsed": round(time.time() - t["started_at"], 1) if t.get("started_at") else None,
        }
    return {
        "task_id": task_id,
        "status": "done",
        "books": t.get("books") or [],
        "message": t.get("message"),
        "elapsed": round((t["finished_at"] or time.time()) - t["started_at"], 1) if t.get("started_at") else None,
        "result": t.get("result"),
    }


@router.post("/deconstruct-full-task/{task_id}/cancel")
async def cancel_deconstruct_task(task_id: str):
    """V26.6: 取消拆书任务。

    实际能做到什么（V26.9 校正口径）：
    1. 置 cancel_requested → 批次在**段边界**停手，排队中的段/后续书不再发起模型调用；
       已完成段的结果留在缓存里，重拆时 0 token 续上
    2. 状态置 cancelled + 逐本把下载管理的进度键落 cancelled → 面板立即收敛
    3. 结果作废（不写素材卡、不返回给前端）
    拦不住的：当前正在流式输出的那一段（HTTP 已在途，只能等它回完），
    以及底层下载（前端会另调 /downloader/download/cancel/{book_id}，那个是真中断）。
    """
    t = DECON_TASKS.get(task_id)
    if t is None:
        raise HTTPException(status_code=404, detail="任务不存在或已过期（服务重启会丢弃任务）")
    t["cancel_requested"] = True
    t["status"] = "cancelled"
    t["message"] = "拆书已取消"
    t["finished_at"] = time.time()
    # 进度键此前没人写终态 → 下载管理面板按 analyzing 继续轮询、显示「正在拆书」
    for _rid in (t.get("book_ids") or ([t["book_id"]] if t.get("book_id") else [])):
        novel_downloader._update_progress(_rid, {
            "status": "cancelled",
            "percent": 0.0,
            "message": "拆书已取消（结果作废，已完成段落保留在缓存中）",
        })
    return {"task_id": task_id, "status": "cancelled", "message": "拆书已取消"}


@router.post("/fuse", response_model=FusionResponse)
async def fuse_inspiration(payload: FusionRequest):
    """
    多轨融合生成灵感种子（Phase 4 已实现）

    接收融合配方，执行微观基因跨界重组：
    1. 从基因缓存中获取来源书籍的解构基因
    2. 调用 FusionEngine（LLM）执行融合
    3. 执行逻辑压力测试
    4. 查询市场饱食度
    5. 返回 EnhancedSeedData

    DEPRECATED（V22.24）：已由融合工作台 V2 取代（POST /api/v1/fusion/sessions/{id}/generate）。
    旧 CartBook/EnhancedSeedData 主流程已退役，此端点仅为历史数据兼容保留。
    """
    recipe = payload.recipe
    logger.info(
        f"[灵感系统] 融合请求: operator={recipe.operator.value}, "
        f"books={len(recipe.source_books)}, "
        f"intensity={recipe.anti_trope_intensity}"
    )

    # 1. 构建来源书籍信息 + 收集缓存基因
    source_books = []
    source_genes = {}
    category = ""

    for book in recipe.source_books:
        book_dict = {
            "book_id": book.book_id,
            "name": book.name,
            "author": book.author,
            "category": book.category,
            "platform": book.platform,
        }
        source_books.append(book_dict)

        if not category and book.category:
            category = book.category

        # 从缓存获取解构基因
        cached = _gene_cache.get(book.book_id)
        if cached:
            source_genes[book.book_id] = cached
        else:
            # 缓存未命中，尝试从数据库查找书籍信息作为降级
            book_info = await _lookup_book_info(book.book_id, book.platform)
            if book_info:
                logger.info(f"[灵感系统] 基因缓存未命中，使用书籍元信息降级: {book.name}")

    # 2. 自适应融合（融合 + 压力测试 + 自动重试）
    fusion_engine = get_fusion_engine()
    seed_data = await adaptive_fuse(
        fusion_engine=fusion_engine,
        source_books=source_books,
        source_genes=source_genes,
        selected_tags=recipe.selected_genes,
        operator=recipe.operator,
        anti_trope_intensity=recipe.anti_trope_intensity,
        category=category,
        max_retries=2,
    )

    # 4. 查询市场饱食度
    if category:
        saturation = await _compute_saturation(category)
        seed_data["market_saturation"] = {
            "level": saturation.level,
            "density_score": saturation.density_score,
            "recommendation": saturation.recommendation,
        }

    return FusionResponse(
        status="success",
        seed_data=seed_data,
    )


@router.get("/saturation/{category}", response_model=SaturationResponse)
async def get_saturation(category: str):
    """
    查询分类套路饱食度（Phase 4 已实现）

    分析榜单该分类的书籍密度、同质化程度、作者集中度。
    """
    logger.info(f"[灵感系统] 饱食度查询: category={category}")

    saturation = await _compute_saturation(category)

    return SaturationResponse(
        category=category,
        saturation=saturation,
    )


# ===== Phase 6: 灵感沙盒分叉 API =====

@router.post("/fork", response_model=ForkResponse)
async def fork_seed(payload: ForkRequest):
    """
    灵感种子分叉（Phase 6）

    基于现有种子生成分叉变体，保留核心骨架但变易关键节点。
    """
    logger.info(f"[灵感沙盒] 分叉请求: variant={payload.variant}, direction={payload.fork_direction[:30]}")

    fork_engine = get_fork_engine()
    variant = await fork_engine.fork_seed(
        seed_data=payload.seed_data,
        variant=payload.variant,
        fork_direction=payload.fork_direction,
    )

    return ForkResponse(status="success", variant=variant)


@router.post("/remix", response_model=ForkResponse)
async def remix_seed(payload: RemixRequest):
    """
    灵感种子 Remix（Phase 6）

    根据目标反套路强度重新调整种子方案。
    """
    logger.info(f"[灵感沙盒] Remix 请求: variant={payload.variant}, intensity={payload.target_intensity}")

    fork_engine = get_fork_engine()
    variant = await fork_engine.remix_seed(
        seed_data=payload.seed_data,
        variant=payload.variant,
        target_intensity=payload.target_intensity,
    )

    return ForkResponse(status="success", variant=variant)


@router.post("/batch-fork", response_model=BatchForkResponse)
async def batch_fork(payload: BatchForkRequest):
    """
    批量分叉（Phase 6）

    从现有种子并行生成多个变体轨道，用于多轨对比。
    """
    logger.info(f"[灵感沙盒] 批量分叉: count={payload.fork_count}")

    fork_engine = get_fork_engine()
    variants = await fork_engine.batch_fork(
        seed_data=payload.seed_data,
        fork_count=payload.fork_count,
    )

    return BatchForkResponse(status="success", variants=variants)


# ===== V2: 基因积木 & 拼装棋盘 API =====

@router.get("/gene-matrix")
async def get_gene_matrix():
    """
    获取五维十五特征解构矩阵定义

    返回所有维度、特征子项、槽位定义，供前端渲染萃取弹窗和拼装棋盘。
    """
    return {
        "dimensions": DIMENSION_FEATURES,
        "slot_types": SLOT_TYPES,
        "slot_labels": SLOT_LABELS,
    }


@router.post("/extract-genes", response_model=ExtractGeneResponse)
async def extract_genes(payload: ExtractGeneRequest):
    """
    基因萃取 — 从已解构的书籍中提取特定特征为基因积木

    用户在解构完成后，选择想要的特征维度，系统将对应的基因数据
    提纯为轻量级的"基因积木"，自动丢弃其他维度的数据。
    """
    logger.info(f"[基因萃取] book_id={payload.book_id}, features={payload.features}")

    service = get_gene_block_service()
    await service.load_from_db()  # 确保从 DB 恢复最新状态

    # 检查容量上限
    if service.block_count + len(payload.features) > service.max_capacity:
        raise HTTPException(
            status_code=400,
            detail=f"积木箱已满（{service.block_count}/{service.max_capacity}），请先移除部分积木",
        )

    # 从缓存获取解构基因
    genes = _gene_cache.get(payload.book_id)
    if not genes:
        raise HTTPException(status_code=404, detail="该书籍尚未解构，请先完成解构")

    # 查找书名
    book_info = await _lookup_book_info(payload.book_id)
    book_name = book_info["name"] if book_info else payload.book_id

    # 萃取积木
    blocks = service.extract_blocks(
        book_id=payload.book_id,
        book_name=book_name,
        genes=genes,
        feature_keys=payload.features,
    )

    # 持久化到 SQLite
    await service.save_to_db()

    return ExtractGeneResponse(status="success", blocks=blocks)


@router.get("/gene-blocks", response_model=GeneBlockBox)
async def get_gene_blocks():
    """
    获取积木箱中所有基因积木

    返回的积木按维度自动分类，前端按 dimension 字段分组展示。
    """
    service = get_gene_block_service()
    await service.load_from_db()  # 确保从 DB 恢复最新状态
    return GeneBlockBox(
        blocks=service.get_all_blocks(),
        max_capacity=service.max_capacity,
    )


@router.get("/gene-blocks/by-dimension/{dimension}")
async def get_blocks_by_dimension(dimension: str):
    """按维度获取积木"""
    service = get_gene_block_service()
    return {"dimension": dimension, "blocks": service.get_blocks_by_dimension(dimension)}


@router.delete("/gene-blocks/{block_id}")
async def remove_gene_block(block_id: str):
    """从积木箱中移除一个积木"""
    service = get_gene_block_service()
    await service.load_from_db()
    removed = service.remove_block(block_id)
    if not removed:
        raise HTTPException(status_code=404, detail="积木不存在")
    await service.save_to_db()
    return {"status": "success", "removed_id": block_id}


@router.post("/gene-blocks/clear", dependencies=[Depends(require_destructive_auth)])
async def clear_gene_blocks():
    """清空积木箱"""
    service = get_gene_block_service()
    await service.load_from_db()
    service.clear_box()
    await service.save_to_db()
    return {"status": "success"}


# ===== 拼装棋盘 API =====

@router.get("/assembly/board", response_model=AssemblyBoard)
async def get_assembly_board():
    """获取当前拼装棋盘状态"""
    service = get_gene_block_service()
    return service.get_board()


@router.post("/assembly/assemble", response_model=AssembleResponse)
async def assemble_board(payload: AssembleRequest):
    """
    拼装 — 将积木放入槽位

    前端通过拖拽将积木分配到各槽位，调用此接口更新棋盘状态。
    系统自动进行冲突检测并返回预警信息。
    """
    logger.info(f"[拼装棋盘] 分配: {payload.assignments}")

    service = get_gene_block_service()
    board = service.assemble(payload.assignments)

    return AssembleResponse(status="success", board=board)


@router.post("/assembly/conflict-check", response_model=ConflictCheckResult)
async def check_assembly_conflicts():
    """检测当前棋盘的冲突情况"""
    service = get_gene_block_service()
    return service.check_conflicts()


@router.post("/assembly/fuse", response_model=FusionResponse)
async def fuse_assembly(payload: AssemblyFuseRequest):
    """
    棋盘融合 — 基于槽位拼装结果进行 LLM 融合

    将棋盘上已分配好的积木转化为精确的 Prompt，
    调用融合引擎生成灵感种子。

    DEPRECATED（V22.24）：已由融合工作台 V2 取代（POST /api/v1/fusion/sessions/{id}/generate）。
    旧 GeneBlock/AssemblyBoard 双融合系统已收敛，此端点仅为历史数据兼容保留。
    """
    service = get_gene_block_service()
    board = payload.board

    # 收集已填充的积木
    filled_blocks = []
    for slot_type in SLOT_TYPES:
        slot = board.slots.get(slot_type)
        if slot and slot.block:
            filled_blocks.append(slot.block)

    if not filled_blocks:
        raise HTTPException(status_code=400, detail="棋盘为空，请至少放入一个积木")

    # 生成拼装 Prompt
    assembly_prompt = service.get_assembly_prompt()
    logger.info(f"[棋盘融合] 积木数: {len(filled_blocks)}, 算子: {payload.operator}")

    # 构造融合请求 — 复用现有融合引擎
    # 将积木转化为 selected_genes 格式
    from app.models.inspiration import TropeTag, FusionRecipe, SourceBook

    selected_tags = []
    source_books_map = {}
    for block in filled_blocks:
        tag = TropeTag(
            id=block.id,
            dimension=block.dimension,
            label=block.core_tag,
            description=block.description,
            selected=True,
            weight=0.8,
            source_book_id=block.source_book_id,
        )
        selected_tags.append(tag)

        if block.source_book_id not in source_books_map:
            source_books_map[block.source_book_id] = SourceBook(
                book_id=block.source_book_id,
                name=block.source_book_name,
            )

    recipe = FusionRecipe(
        source_books=list(source_books_map.values()),
        selected_genes=selected_tags,
        operator=payload.operator,
        anti_trope_intensity=payload.anti_trope_intensity,
    )

    # 调用融合引擎
    fusion_engine = get_fusion_engine()
    source_books = [{"book_id": b.book_id, "name": b.name, "author": b.author, "category": b.category, "platform": b.platform} for b in recipe.source_books]

    # 从缓存获取基因
    source_genes = {}
    for book_id in source_books_map:
        cached = _gene_cache.get(book_id)
        if cached:
            source_genes[book_id] = cached

    seed_data = await adaptive_fuse(
        fusion_engine=fusion_engine,
        source_books=source_books,
        source_genes=source_genes,
        selected_tags=recipe.selected_genes,
        operator=recipe.operator,
        anti_trope_intensity=recipe.anti_trope_intensity,
        category="",
        max_retries=2,
    )

    # 附加拼装溯源信息
    seed_data["assembly_trace"] = [
        {
            "slot_type": block.feature_key,
            "feature_label": block.feature_label,
            "source_book": block.source_book_name,
            "description": block.description,
        }
        for block in filled_blocks
    ]

    return FusionResponse(status="success", seed_data=seed_data)


@router.post("/assembly/prompt")
async def get_assembly_prompt_text():
    """获取棋盘生成的 LLM Prompt 片段（调试用）"""
    service = get_gene_block_service()
    return {"prompt": service.get_assembly_prompt()}


# ===== 辅助函数 =====

async def _compute_saturation(category: str) -> MarketSaturation:
    """
    计算分类的市场饱食度

    分析维度：
    1. 书籍数量（该分类在榜单中的总数）
    2. 简介多样性（去重后的简介关键词覆盖率）
    3. 作者集中度（头部作者占比）

    Returns:
        MarketSaturation: 饱食度分析结果
    """
    db = None
    try:
        import aiosqlite
        from app.core.paths import CRAWLER_DB_PATH

        db = await aiosqlite.connect(str(CRAWLER_DB_PATH), timeout=30.0)
        db.row_factory = aiosqlite.Row

        # 查询该分类的榜单书籍
        cursor = await db.execute(
            """SELECT name, author, description, tags, heat
               FROM ranking_books
               WHERE category = ?
               ORDER BY rank ASC
               LIMIT 100""",
            (category,),
        )
        rows = await cursor.fetchall()

        if not rows or len(rows) == 0:
            return MarketSaturation(
                level="blue_ocean",
                density_score=0.0,
                recommendation=f"「{category}」分类暂无榜单数据，可能是蓝海机会",
            )

        book_count = len(rows)
        descriptions = [row[2] or "" for row in rows]
        authors = [row[1] or "" for row in rows]

        # 分析维度1：书籍数量评分（0-40分）
        count_score = min(40, book_count * 0.4)

        # 分析维度2：简介多样性（去重后关键词覆盖率）
        unique_descs = set()
        for desc in descriptions:
            fingerprint = desc[:50] if desc else ""
            if fingerprint:
                unique_descs.add(fingerprint)
        diversity_ratio = len(unique_descs) / max(book_count, 1)
        # 多样性越低 → 同质化越高 → 饱食度越高
        homogeneity_score = (1 - diversity_ratio) * 30

        # 分析维度3：作者集中度（top作者占比）
        from collections import Counter
        author_counts = Counter(authors)
        top_author_count = sum(1 for c in author_counts.values() if c >= 2)
        concentration_score = min(30, top_author_count * 10)

        # 综合密度分数 (0-100)
        density_score = round(count_score + homogeneity_score + concentration_score, 1)
        density_score = min(100.0, max(0.0, density_score))

        # 判定等级
        if density_score >= 70:
            level = "red_ocean"
            recommendation = f"「{category}」赛道极度拥挤（{book_count}部作品），同质化严重。建议采用「合成反转」或「交叉嫁接」算子进行深度颠覆。"
        elif density_score >= 40:
            level = "yellow"
            recommendation = f"「{category}」赛道中等竞争（{book_count}部作品），有一定差异化空间。建议用「骨肉替换」注入新鲜世界观。"
        else:
            level = "blue_ocean"
            recommendation = f"「{category}」赛道竞争较低（{book_count}部作品），蓝海机会！可直接切入，用「冲突对撞」制造差异化卖点。"

        return MarketSaturation(
            level=level,
            density_score=density_score,
            recommendation=recommendation,
        )

    except Exception as e:
        logger.error(f"[灵感系统] 饱食度计算失败: {category} - {e}")
        return MarketSaturation(
            level="yellow",
            density_score=50.0,
            recommendation=f"「{category}」饱食度分析异常，建议谨慎进入",
        )
    finally:
        if db:
            await db.close()


async def _lookup_book_info(book_id: str, platform: str = "fanqie") -> dict | None:
    """
    从本地排名数据库查找书籍信息

    Args:
        book_id: 书籍ID
        platform: 平台

    Returns:
        dict with keys: name, author, category, description, or None if not found
    """
    db = None
    try:
        import aiosqlite
        from app.core.paths import CRAWLER_DB_PATH

        db = await aiosqlite.connect(str(CRAWLER_DB_PATH), timeout=30.0)
        db.row_factory = aiosqlite.Row

        cursor = await db.execute(
            "SELECT name, author, category, description FROM ranking_books WHERE book_id = ? AND platform = ?",
            (book_id, platform),
        )
        row = await cursor.fetchone()

        if row:
            from app.services.pua_mapping import clean_ranking_text as _clean

            return {
                "name": _clean(row[0] or ""),
                "author": _clean(row[1] or ""),
                "category": _clean(row[2] or ""),
                "description": _clean(row[3] or ""),
            }
        return None
    except Exception as e:
        logger.error(f"[灵感系统] 查找书籍信息失败: {book_id} - {e}")
        return None
    finally:
        if db:
            await db.close()


# ================= 灵感暂存箱（文本级长期创作记忆，四层模型） =================
# 对象/证据/魔改/反馈 四层；收藏即时成功，AI 理解后台异步；
# 召回管线：硬过滤 → FTS → 语义 → Rerank（宁缺毋滥，LLM 不盲搜）。


@router.post("/objects")
async def inspiration_create(payload: dict):
    """创建灵感对象（收藏立即完成）。body: {title, source_type, user_note, evidence?, usage?, source_work?, external_id?}

    external_id 为幂等键（扫榜 fanqie:{book_id}）：重复收藏返回 exists=true 不建第二条。
    """
    from app.services.inspiration_box_service import create_inspiration
    try:
        result = await create_inspiration(
            title=payload.get("title", ""),
            source_type=payload.get("source_type", "manual"),
            user_note=payload.get("user_note", ""),
            evidence=payload.get("evidence"),
            usage=payload.get("usage", ""),
            source_work=payload.get("source_work", ""),
            external_id=payload.get("external_id", ""),
        )
        return {"code": 0, "data": result}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/objects")
async def inspiration_list(
    status: str | None = None,
    source_type: str | None = None,
    keyword: str | None = None,
    limit: int = 50,
    offset: int = 0,
    usage: str | None = None,
    used: bool | None = None,
    order: str | None = None,
):
    """灵感列表：结构化过滤全下推（状态/来源别名/用途多值/已使用）+ 关键词 + 分页。

    返回带 counts（页签计数）/ source_counts（左栏分类计数）。
    """
    from app.services.inspiration_box_service import list_inspirations
    data = await list_inspirations(
        status=status, source_type=source_type, keyword=keyword,
        limit=min(max(limit, 1), 200), offset=max(offset, 0),
        usage=usage, used=used, order=order,
    )
    return {"code": 0, "data": data}


@router.post("/objects/from-fusion")
async def inspiration_from_fusion(payload: dict):
    """融合工作台产物回流灵感箱。body: {session_id, title, content, user_note?}（幂等）。"""
    from app.services.inspiration_box_service import create_from_fusion
    try:
        result = await create_from_fusion(
            session_id=str(payload.get("session_id", "")),
            title=payload.get("title", ""),
            content=payload.get("content", ""),
            user_note=payload.get("user_note", ""),
        )
        return {"code": 0, "data": result}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/objects/batch-feedback")
async def inspiration_batch_feedback(payload: dict):
    """批量反馈（抑制/恢复/沉淀）。body: {object_ids, action}。"""
    from app.services.inspiration_box_service import batch_feedback
    action = payload.get("action", "")
    if action not in ("suppress", "restore", "dormant"):
        raise HTTPException(status_code=400, detail=f"非法批量动作: {action}")
    ids = payload.get("object_ids", [])
    if not isinstance(ids, list) or not ids:
        raise HTTPException(status_code=400, detail="object_ids 不能为空")
    result = await batch_feedback([str(i) for i in ids][:200], action)
    return {"code": 0, "data": result}


@router.get("/objects/{object_id}")
async def inspiration_detail(object_id: str):
    """灵感详情：对象 + 证据 + AI 理解 + 魔改版本 + 反馈。"""
    from app.services.inspiration_box_service import get_inspiration
    data = await get_inspiration(object_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"灵感对象不存在: {object_id}")
    return {"code": 0, "data": data}


@router.delete("/objects/{object_id}", dependencies=[Depends(require_destructive_auth)])
async def inspiration_delete(object_id: str):
    """删除单个灵感对象（物理删除，级联清理证据/魔改/反馈/FTS）。

    与 feedback 'suppress'（软抑制，仅不再推荐）不同：删除后不可恢复。
    """
    from app.services.inspiration_box_service import delete_inspiration
    ok = await delete_inspiration(object_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"灵感对象不存在: {object_id}")
    return {"code": 0, "data": {"id": object_id, "deleted": True}}


@router.post("/objects/batch-delete", dependencies=[Depends(require_destructive_auth)])
async def inspiration_batch_delete(payload: dict):
    """批量删除灵感对象。body: {object_ids: [...]}；返回 {deleted, not_found}。"""
    from app.services.inspiration_box_service import delete_inspirations_batch
    ids = payload.get("object_ids", [])
    if not isinstance(ids, list) or not ids:
        raise HTTPException(status_code=400, detail="object_ids 不能为空")
    ids = [str(i) for i in ids][:200]
    result = await delete_inspirations_batch(ids)
    return {"code": 0, "data": result}


@router.patch("/objects/{object_id}")
async def inspiration_update(object_id: str, payload: dict):
    """编辑标题/备注。body: {title?, user_note?}。"""
    from app.services.inspiration_box_service import update_inspiration
    try:
        result = await update_inspiration(
            object_id, title=payload.get("title"), user_note=payload.get("user_note")
        )
        return {"code": 0, "data": result}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/objects/{object_id}/benchmark-analyze")
async def inspiration_benchmark_analyze(object_id: str):
    """对标分析：把「对标作品」资产加工成 15 字段市场对标分析（商业资产层）。

    分析成功写入 benchmark_analysis（''→JSON）；LLM 失败返回 400 保持未分析。
    """
    from app.services.inspiration_box_service import analyze_benchmark
    try:
        analysis = await analyze_benchmark(object_id)
        return {"code": 0, "data": {"id": object_id, "analysis": analysis}}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/objects/{object_id}/evidence")
async def inspiration_append_evidence(object_id: str, payload: dict):
    """追加证据（跨章节收藏同一个东西）。body: {raw_text, source_work_id, chapter_id, ...}"""
    from app.services.inspiration_box_service import append_evidence
    try:
        result = await append_evidence(object_id, payload)
        return {"code": 0, "data": result}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/objects/{object_id}/feedback")
async def inspiration_feedback(object_id: str, payload: dict):
    """行为反馈。body: {action, context?}；区分 当前不用(ignore) 与 不相关(not_relevant)。"""
    from app.services.inspiration_box_service import add_feedback
    action = payload.get("action", "")
    if action not in ("view", "retrieve", "ignore", "not_relevant", "undo_not_relevant",
                      "suppress", "restore", "dormant", "transform", "use", "discard"):
        raise HTTPException(status_code=400, detail=f"非法反馈动作: {action}")
    try:
        result = await add_feedback(object_id, action, payload.get("context"))
        return {"code": 0, "data": result}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.post("/objects/{object_id}/transform")
async def inspiration_transform(object_id: str, payload: dict):
    """魔改成我的：生成独立 Transformation（永不覆盖原灵感）。body: {target_work_id?, instruction?}"""
    from app.services.inspiration_box_service import create_transformation
    try:
        result = await create_transformation(
            object_id,
            target_work_id=payload.get("target_work_id", ""),
            instruction=payload.get("instruction", ""),
        )
        return {"code": 0, "data": result}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


@router.post("/objects/{object_id}/convert")
async def inspiration_convert(object_id: str, payload: dict):
    """魔改结果加入大纲（T7 溯源）。body: {target_work_id, transformation_id?, use_transformation?}

    目标作品须真实存在；未指定 transformation_id 时默认带最新魔改版本。
    """
    from app.services.inspiration_box_service import convert_to_outline
    target_work_id = payload.get("target_work_id", "")
    if not target_work_id:
        raise HTTPException(status_code=400, detail="缺少 target_work_id（目标小说）")
    try:
        result = await convert_to_outline(
            object_id,
            target_work_id,
            transformation_id=payload.get("transformation_id"),
            use_transformation=payload.get("use_transformation", True) is not False,
        )
        return {"code": 0, "data": result}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/objects/{object_id}/reinterpret")
async def inspiration_reinterpret(object_id: str):
    """手动触发 AI 重新理解（只替换 ai_interpretation 层，不影响证据层）。"""
    from app.services.inspiration_box_service import _run_interpretation
    result = await _run_interpretation(object_id)
    if result is None:
        raise HTTPException(status_code=502, detail="AI 理解失败，请检查模型配置后重试")
    return {"code": 0, "data": {"id": object_id, "ai_interpretation": result}}


@router.post("/search")
async def inspiration_search(payload: dict):
    """主动搜索。body: {query, source_work_id?, limit?} — 硬过滤→FTS/语义→Rerank。"""
    from app.services.inspiration_box_service import search_inspirations
    result = await search_inspirations(
        query=payload.get("query", ""),
        source_work_id=payload.get("source_work_id"),
        limit=int(payload.get("limit", 8)),
    )
    return {"code": 0, "data": result}


@router.post("/recommend")
async def inspiration_recommend(payload: dict):
    """编辑器右侧静默候补。body: {work_id?, chapter_id?, context?, limit?} — 宁缺毋滥。"""
    from app.services.inspiration_box_service import recommend_inspirations
    result = await recommend_inspirations(
        work_id=payload.get("work_id"),
        chapter_id=payload.get("chapter_id"),
        context_text=payload.get("context"),
        limit=int(payload.get("limit", 3)),
    )
    return {"code": 0, "data": result}


# ==================== V26.8: 一键 AI 仿写全流程 ====================

_REWRITE_SYSTEM_PROMPT_DEFAULT = (
"""你是「梨最好食」创作系统的单书仿写引擎。输入是原书的拆书结果（章纲/猎奇情节/实体关系/作者风格）。

## 三层约束模型（必须严格遵守）
1. **类型锚**（不可变）：保留原书的题材大类与核心爽点结构——读者基本盘不能丢
2. **差异轴**（强制变异）：先列出原书各维度的取值（金手指容器/世界基调/主角身份/冲突模式），然后**每个维度必须选择清单外的取值或做跨界组合**——逐维度列出「已占用值」再强制避开
3. **创新注入**：创新来源仅限两种可靠操作——跨域移植（把其他题材验证过的机制移植进来）+ 痛点反转（把原书/题材的差评点做成新卖点）

## 防硬换皮
生成前先把原书**抽象为不带具体设定的叙事模式**，在抽象层做变异后再落地为具体设定——禁止直接换名搬运。

## 输出格式（严格 JSON，不要 markdown 代码块）
{
  "type_anchor": {"genre": "题材大类", "core_cool_points": ["爽点1", "爽点2"], "emotion_supply": "读者情绪供给"},
  "dimension_analysis": {
    "golden_finger": {"original": "原书取值", "occupied": ["市场已占用1", "已占用2"], "chosen": "你的新取值", "reason": "为何不同质化"},
    "world": {"original": "...", "chosen": "...", "reason": "..."},
    "protagonist": {"original": "...", "chosen": "...", "reason": "..."}
  },
  "innovation": {"cross_domain": "从XX题材移植了XX机制", "pain_point_reversal": "反转了XX痛点"},
  "similarity_self_check": {"vs_original": "低/中", "note": "自评说明"},
  "book": {
    "title": "新书名（≤15字）",
    "one_liner": "一句话卖点",
    "intro": "三段式简介（≤200字）",
    "golden_finger": "金手指详细设定（200字）",
    "protagonist": "主角人设（150字：身份/性格/动机/成长弧）",
    "core_conflict": "核心冲突与对手",
    "opening_3ch": "开篇三章思路（每章2-3句）",
    "main_outline_brief": "主线大纲概要（300字：起承转合+关键节点）"
  }
}"""
)


@router.post("/deconstruct-rewrite/{book_id}")
async def deconstruct_rewrite_submit(book_id: str):
    """V26.8 A 方案: 提交异步仿写任务，立即返回 task_id（不受网关 300s 限制）。"""
    cov = _coverage_cache.get(book_id)
    if not cov:
        stored = _decon_store_load(book_id)
        if stored:
            cov = stored.get("coverage")
    if not cov or not cov.get("outline_segments"):
        raise HTTPException(status_code=404, detail="未找到该书拆书结果，请先完成拆书")

    outline_brief = []
    for seg in (cov.get("outline_segments") or [])[:20]:
        seg_title = seg.get("segment_title") or seg.get("title") or ""
        chs = [c.get("title", "") for c in (seg.get("chapters") or [])[:6]]
        outline_brief.append({"segment": str(seg_title)[:40], "chapters": chs})
    weird = [
        {"ch": w.get("chapter_no"), "type": w.get("type"), "plot": str(w.get("plot", ""))[:80]}
        for w in (cov.get("weird_plots") or [])[:15]
    ]
    rep = cov.get("report") or {}
    cov_brief = {
        "outline": outline_brief,
        "weird_plots": weird,
        "entities_sample": (cov.get("entities") or [])[:20],
        "pacing": cov.get("pacing") or {},
        "report_summary": {k: rep[k] for k in ("author_style", "commercial", "hook_design") if k in rep},
    }

    task_id = f"rw_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
    REWRITE_TASKS[task_id] = {
        "task_id": task_id, "book_id": book_id, "cov_brief": cov_brief,
        "status": "running", "result": None, "error": None,
        "started_at": time.time(), "finished_at": None,
    }

    async def _runner() -> None:
        t = REWRITE_TASKS.get(task_id)
        try:
            from app.core.llm_helper import call_llm
            _bt3 = chr(96) * 3
            raw = await call_llm(
                [
                    {"role": "system", "content": get_prompt("rewrite_system", _REWRITE_SYSTEM_PROMPT_DEFAULT)},
                    {"role": "user", "content": "【原书拆书数据】\n" + json.dumps(cov_brief, ensure_ascii=False)[:6000]},
                ],
                max_tokens=2800,
                timeout_seconds=420,
                use_cache=True,
            )
            _txt = (raw or "").strip()
            _txt = re.sub("^" + _bt3 + r"(?:json)?\s*|\s*" + _bt3 + "$", "", _txt)
            rewrite = json.loads(_txt)
            from app.core.output_hygiene import scrub_internal_handles_obj as _scrub_internal_handles_obj
            rewrite, _hyg_hits = _scrub_internal_handles_obj(rewrite)
            if _hyg_hits:
                loguru_logger.info(f"[灵感系统] 仿写方案输出卫生清洗: 摘除 {_hyg_hits} 处内部载体标识")
            book = rewrite.get("book") or {}
            blueprint_patch = {
                "title": (book.get("title") or "")[:15],
                "intro": (book.get("intro") or "")[:500],
                "one_liner": book.get("one_liner") or "",
                "genre": (rewrite.get("type_anchor") or {}).get("genre", ""),
                "core_genres": [rewrite.get("innovation", {}).get("cross_domain", "")] if rewrite.get("innovation", {}).get("cross_domain") else [],
            }
            stage_patch = {
                "golden_finger": {"fields": {"concept": book.get("golden_finger", "")}},
                "core_persona": {"fields": {"concept": book.get("protagonist", "")}},
                "main_outline": {"fields": {"concept": book.get("main_outline_brief", "")}},
                "world": {"fields": {"concept": (rewrite.get("dimension_analysis") or {}).get("world", {}).get("chosen", "")}},
            }
            if t is not None:
                t["status"] = "done"
                t["result"] = {"rewrite": rewrite, "blueprint_patch": blueprint_patch, "stage_patch": stage_patch, "source_book_id": book_id}
                t["finished_at"] = time.time()
        except Exception as e:
            if t is not None:
                t["status"] = "failed"
                t["error"] = str(e)[:300]
                t["finished_at"] = time.time()

    asyncio.create_task(_runner())
    return {"code": 0, "message": "success", "data": {"task_id": task_id}}


@router.get("/deconstruct-rewrite-task/{task_id}")
async def deconstruct_rewrite_task_status(task_id: str):
    """V26.8: 轮询仿写任务状态与结果。"""
    t = REWRITE_TASKS.get(task_id)
    if t is None:
        raise HTTPException(status_code=404, detail="任务不存在（后端可能重启过），请重新提交")
    return {"code": 0, "message": "success", "data": {k: t.get(k) for k in ("task_id", "status", "message", "error", "result")}}


