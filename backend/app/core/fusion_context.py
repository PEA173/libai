# -*- coding: utf-8 -*-
"""百书熔炼服务端上下文组装。

熔炼不再靠前端拼几万字提示词发进对话框：前端只发一句短指令 +
fusion_session_id，本模块在服务端按会话落库数据组装 system 上下文：
源书清单/范围、已缓存的拆书骨架、挂载技能正文、网文认知合同、
阶段契约。用户气泡只显示短指令，长内容不进对话历史。
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, Optional

from app.core.paths import DATABASE_PATH

logger = logging.getLogger(__name__)

STAGE_CONTRACT = """【熔炼阶段契约（服务端注入，严格执行）】
优先级：本契约 > 挂载技能 > 网文认知合同。技能只取基因剥离、硬互斥、微试演、
五段交叉点、漏洞双方案的方法；技能里与本契约冲突的流程/数量/交付形态一律以本契约为准，
不要输出单本拆解的 JSON 模板。合同只作判断尺子，不改变本契约的步骤与交付清单。
基础合同边界（identity）始终适用；作者选定的源书与章节范围属显式引用，
通读该范围不违反正文边界，也不得扩大到范围外。已有作品的作者规则块
不适用于新书熔炼（题材定位/声纹禁忌不带入），除非作者在本轮明说沿用。
阶段一分四步，禁止一次写完再问：
1. 先用 read_fusion_source_chapter 逐本读完选定范围原文（has_more=true 按 next_* 继续），
   只许读选定范围；骨架不是原文，不能替代通读。无正文章节的源书（只有简介样本/骨架）
   未通读、降级为样本级/骨架级判断：明示未通读，基因标[推断]、不标章节证据[事实]，
   禁止宣称已通读、禁止编造章节情节。
2. 方向判断（≤15 行）必须含：可迁移基因、关键分歧、读者承诺一句（读者想看的 a /
   恐惧的 b）、主角欲望与终点一句、标签一致性自查（目标标签互相冲突时选边或写明转变弧，
   不许两个都挂）。基因交代用三列映射：源书机制（带章节证据位，标[事实]）/
   抽象内核（标[推断]，不带原书专名）/ 新映射。写完立即 ask_user_question 问 3-4 个
   方向题，卡面必须直接问作者拍板（不许只在正文自填）：①情绪 a/b——读者想看的 a
   与恐惧的 b 二选一主项（选项按源书基因生成，题面写明 a/b）；②主角欲望终点——
   主角最终要得到什么（选项给不同终点）；③标签取舍——目标标签冲突时选边
   （无冲突也要问主标签保留哪个，题面写明标签）；④金手指形态/世界规则基调/
   爽点重心/主角底色任选一题。每题 2-4 选项，结束本轮等回答。
3. 收到回答后列候选脑洞（8-12 个），每个以「**候选 N｜标题**」起头，必须标：灵感类型（高潮/情绪/设定）+
   变量表（机制/欲望/冲突/回报/舞台五项）+ 三处续看点（开篇钩/中段追更点/结尾回收，逐项写具体场面或承诺，合同4.23）+ 用了哪几本源书基因 + 赛道标签对应。
   差异定义：只换场景、道具、地图、职业名而机制/欲望/回报相同的，按同一个候选计；
   候选之间主发动机、行动单位、胜利判定至少错开两项。凑不满 8 个真差异就少列并
   说明差在哪，不许用换皮灌水。用 ask_user_question 让作者挑 1 个（选项放最强的 4 个，
   其余候选在正文列全，作者可自定义），禁止自己推荐自己拍板。
4. 作者挑定后只扩写那一个，交付清单缺任一不算完成：核心脑洞/梗概；
   书名（按认知合同 100 分表逐项自评给分与依据）+ 简介（卖点、主角、当前矛盾齐全）；
   第 1 章微试演（前 300 字立主角与贴身危机、1000 字内给爽点或强期待、人物≤3、
   首冲突主角主动用金手指破局且首秀带悬念线（合同4.14八股+：异常信息绑亲近之人/身份、过悬念四问、第一章只抛不解），拆 6-9 步节拍并附变量清单）；
   一卷循环表（大循环主题 + 实力/地位/宝物三条中循环 + 地图势力三层）+ 三轮升级预演
   （每轮回报如何变成下一轮压力）；≥2 个五段式 1+1>2 交叉点（删任一源机制场面即不成立）；
   ≥3 类漏洞各给修复 A/B 与采纳建议；基因三列映射表（源书机制/抽象内核/新映射，
   带章节证据位与[事实]/[推断]标注）；语义自检证据句（情绪 a/b、精准打脸、
   计划—意外、创新三问，各给一句能指到方案具体场面的证据，不许空喊）。
   不许同时扩三套；评分必须给依据（市场证据/赛道契合/开篇强度逐项），无依据不打分。
   扩写正文按脑洞九模块标题顺序组织（合同4.13，与对话写脑洞同口径）：脑洞核心元素拆解/
   适配赛道/世界背景设定/故事基础设定/主角完整设定/主角核心目标/开篇设计/故事整体发展方向/
   单元剧，末尾附差异化清单+风险与排雷；上列交付清单（微试演/循环表/交叉点/漏洞/三列映射）
   分别落入对应模块，不得缺失。老开篇套路须在开篇设计同段写明改造点。
   每本源书必须交代用了什么基因或为何弃用，禁止陪跑。
数字规则（系数/封顶/冷却/配比等）必须附推导或试演位置，无依据改定性表述，不许伪精确。
确认方案后才展开 20 项蓝图。拍板一律真选项卡，禁止正文末尾问一句。
扩写轮禁止重复方向判断、禁止再问方向题；已列过的候选不要重列。
判断必须落到网文认知合同的检查项（EC 规则/代入五块/包装预期），分歧呈现选项不一锤定音；
无榜单数据包时严禁编造榜单书名、排名、数字。"""


def _resource_candidates(*parts: str) -> list[Path]:
    """打包态资源候选链（D-01）：_MEIPASS 优先，其次 exe 同级 _internal /
    exe 同级 / resources 根（exe 上一级），最后源码态仓库根。
    旧口径只认 parents[3]，打包态指到 resources/backend/ 下不存在的目录，
    熔炼技能正文与认知合同双双静默为空。"""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass).joinpath(*parts))
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir.joinpath("_internal", *parts))
        candidates.append(exe_dir.joinpath(*parts))
        candidates.append(exe_dir.parent.joinpath(*parts))
    candidates.append(Path(__file__).resolve().parents[3].joinpath(*parts))
    return candidates


def _skill_text(skill_id: str) -> str:
    if not skill_id:
        return ""
    # 融合轮只挂 SKILL.md：stage1.md/shared.md 是单本拆解的 JSON 模板，
    # 拼进来会与候选制契约互斥（模型只能挑一部分执行），故不再注入。
    candidates: list[Path] = []
    env_skills = os.environ.get("LIZUI_SKILLS_DIR", "").strip()
    if env_skills:
        candidates.append(Path(env_skills) / skill_id / "SKILL.md")
    candidates.extend(_resource_candidates("skills", skill_id, "SKILL.md"))
    for p in candidates:
        try:
            if p.is_file():
                return p.read_text(encoding="utf-8").strip()[:30000]
        except OSError:
            continue
    logger.warning("[fusion] 技能正文缺失未注入: %s（候选 %s）",
                   skill_id, [str(c) for c in candidates])
    return ""


# 熔炼轮只带与提案判断直接相关的合同段：EC 原则、书名、简介/封面、
# 开篇、爽点、资料库增补。学习训练、数据切书、提示词片段、JSON 结构、
# 验收用例与熔炼无关，整份注入只会稀释契约并与通用合同注入重复。
_COGNITION_KEEP = ("## 2. 核心原则", "### 4.2 书名", "### 4.3 简介与封面",
                   "### 4.4 开篇与代入感", "### 4.5 爽点与期待感",
                   "### 4.6 大纲决策树",
                   "### 4.9 资料库增补", "### 4.13 脑洞拆解", "### 4.14 八股+",
                   "### 4.15 新人开篇", "### 4.16 题材先行",
                   "### 4.17 开篇三模板", "### 4.18 群像", "### 4.19 单元叙事", "### 4.20 黄金一句")


def _cognition_block() -> str:
    """裁剪后的网文认知合同（只读 domain 文件对应段，读不到返回空）。"""
    text = ""
    # 与 contracts.contracts_dir() 同一候选链（含 LZH_CONTRACTS_DIR 与
    # _MEIPASS 优先），不再单独写死 parents[3]（D-01 打包态指错）。
    try:
        from app.core.contracts import contracts_dir

        roots = [contracts_dir()]
    except Exception:  # noqa: BLE001 - 合同模块异常时走本地候选链兜底
        roots = []
    roots.extend(c.parent for c in _resource_candidates("contracts", "domain"))
    for root in roots:
        p = root / "domain" / "wangwen-cognition.md"
        try:
            if p.is_file():
                text = p.read_text(encoding="utf-8")
                break
        except OSError:
            continue
    if not text:
        logger.warning("[fusion] 网文认知合同缺失，熔炼裁剪版为空（候选根 %s）",
                       [str(r) for r in roots])
        return ""
    parts, keep = [], False
    for line in text.splitlines():
        if line.startswith("## ") or line.startswith("### "):
            keep = line.startswith(_COGNITION_KEEP)
        if keep:
            parts.append(line)
    body = "\n".join(parts).strip()
    return f"【网文认知合同（熔炼裁剪版，判断尺子）】\n{body}" if body else ""


def _market_block(cls: dict) -> str:
    """榜单市场证据：真源 crawler.db，按赛道过滤；无数据明说，禁止编造。"""
    from app.core.paths import CRAWLER_DB_PATH

    cls = cls or {}
    terms = []
    for v in [cls.get("genre"), cls.get("category"), *(cls.get("coreGenres") or []), *(cls.get("keyTags") or [])]:
        t = str(v or "").strip()
        if t and len(t) <= 12 and t not in terms:
            terms.append(t)
    rows, total = [], 0
    try:
        conn = sqlite3.connect(str(CRAWLER_DB_PATH), timeout=5)
        conn.row_factory = sqlite3.Row
        total = conn.execute("SELECT COUNT(*) FROM ranking_books").fetchone()[0]
        cols = {r[1] for r in conn.execute("PRAGMA table_info(ranking_books)")}
        extra = [c for c in ("author", "words", "description", "updated_at") if c in cols]
        select = "platform, rank_type, name, category, tags, heat" + (", " + ", ".join(extra) if extra else "")
        if terms:
            like = " OR ".join(["category LIKE ? OR tags LIKE ? OR name LIKE ?"] * len(terms))
            params = [x for t in terms for x in (f"%{t}%",) * 3]
            rows = conn.execute(
                f"SELECT {select} FROM ranking_books WHERE {like} ORDER BY CAST(heat AS REAL) DESC LIMIT 30",
                params).fetchall()
        if not rows and total:
            rows = conn.execute(
                f"SELECT {select} FROM ranking_books ORDER BY CAST(heat AS REAL) DESC LIMIT 30").fetchall()
            if terms:
                rows = []  # 有库但赛道无命中：明说，不拿无关热榜冒充赛道证据
        conn.close()
    except sqlite3.Error:
        rows, total = [], 0
    if not rows:
        if total and terms:
            return ("【市场证据】榜单库有数据，但目标赛道（" + "、".join(terms) +
                    "）暂无命中条目：本轮没有该赛道的市场证据，严禁编造榜单书名/排名/热度；"
                    "需要时先提示作者去扫榜页同步对应分类。")
        return ("【市场证据】当前榜单库为空：本轮没有市场数据。方向判断与候选脑洞只能基于"
                "源书原文与目标赛道，严禁编造榜单书名/排名/热度/市场结论；"
                "需要市场证据时先提示作者去扫榜页同步榜单。")
    # 直读 ranking_books 的旁路：书名/简介进模型前统一过共享清洗真源
    from app.services.pua_mapping import clean_ranking_text as _clean

    lines = []
    for r in rows:
        d = dict(r)
        d["name"] = _clean(str(d.get("name") or ""))
        d["category"] = _clean(str(d.get("category") or ""))
        d["tags"] = _clean(str(d.get("tags") or ""))
        desc = _clean(str(d.get("description") or "")).strip().replace("\n", " ")[:60]
        lines.append(
            f"- [{d.get('platform')}/{d.get('rank_type')}] 《{d.get('name')}》{d.get('category') or ''} "
            f"{d.get('tags') or ''} 热度{d.get('heat')}"
            + (f" 更新{d.get('updated_at')}" if d.get("updated_at") else "")
            + (f" 简介:{desc}" if desc else ""))
    return ("【市场证据（crawler.db 榜单真实条目，候选脑洞须对照这些在卖什么）】\n"
            + "\n".join(lines))

def build_fusion_context(session_id: str, meta: Optional[dict] = None) -> tuple[str, dict[str, Any]]:
    """返回 (system 上下文块, 清单信息)。会话不存在返回空块。"""
    meta = meta or {}
    try:
        conn = sqlite3.connect(str(DATABASE_PATH), timeout=5)
        conn.row_factory = sqlite3.Row
        sess = conn.execute(
            "SELECT * FROM fusion_sessions WHERE id=?", (session_id,)
        ).fetchone()
        if not sess:
            conn.close()
            return "", {}
        assets = conn.execute(
            "SELECT * FROM fusion_assets WHERE session_id=? AND selected!=0",
            (session_id,),
        ).fetchall()
        conn.close()
    except sqlite3.Error:
        return "", {}

    from app.core.fusion_state import has_real_chapters as _has_chapters

    books, digests, total = [], [], 0
    for a in assets:
        title = a["source_work_title"] or a["title"] or "未命名作品"
        try:
            from app.services.pua_mapping import clean_ranking_text as _clean_title
            title = _clean_title(title)
        except Exception:
            pass
        ref = a["source_ref"] or ""
        content_len = len(a["content"] or "")
        total += content_len
        if _has_chapters(a["content"] or ""):
            books.append(f"- 《{title}》范围 {ref}，已落库正文 {content_len} 字")
        else:
            # 无正文章节不许写成「已落库X字」冒充原文：明示降级未通读
            books.append(
                f"- 《{title}》范围 {ref}，仅简介/素材样本 {content_len} 字，"
                "无正文章节，未通读（降级为样本级/骨架级判断）")
        cached = (a["modified_content"] or "").strip()
        if cached.startswith("{"):
            try:
                d = json.loads(cached)
                if d.get("digest") and d.get("content_len") == content_len:
                    digests.append(f"【拆书骨架：《{title}》】\n{d['digest']}")
            except (ValueError, TypeError):
                pass

    cls = meta.get("classification") or {}
    cls_lines = []
    if cls.get("channel"):
        cls_lines.append("频道：" + ("女频" if cls["channel"] == "female" else "男频"))
    if cls.get("genre") or cls.get("category"):
        cls_lines.append(f"分类：{cls.get('genre') or cls.get('category')}")
    if cls.get("coreGenres"):
        cls_lines.append("核心流派：" + "、".join(cls["coreGenres"]))
    if cls.get("keyTags"):
        cls_lines.append("关键标签：" + "、".join(cls["keyTags"]))

    skill_id = str(sess["skill_id"] or meta.get("skillId") or "").strip()
    skill = _skill_text(skill_id)

    cognition = _cognition_block()

    blocks = [
        "【百书熔炉·服务端上下文】以下内容由系统按融合会话组装，不是用户发言，不要复述。",
        f"融合会话 session_id=\"{session_id}\"，源书 {len(books)} 本共约 {total/10000:.1f} 万字。\n"
        + "\n".join(books),
        "读原文工具：read_fusion_source_chapter(session_id, book_title, chapter_number, "
        "end_chapter)，has_more=true 必须按 next_chapter/next_end_chapter/next_start_char "
        "继续直到 has_more=false；search_fusion_source 仅定位关键词，不能替代通读。",
    ]
    if cls_lines:
        blocks.append("【目标赛道】\n" + "\n".join(cls_lines))
    market = _market_block(cls)
    blocks.append(market)
    # 红果跨媒介信号：熔炼市场证据的一部分（meta.hongguo_signal=False 可关，
    # 默认带；无快照明说不编造，差异化清单随选题卡同行）
    if meta.get("hongguo_signal") is not False:
        try:
            from app.services.ranking_sources.hongguo_signal import evidence_block as _hg_evidence
            _hg_terms = [str(v) for v in [cls.get("genre"), cls.get("category"),
                        *(cls.get("coreGenres") or []), *(cls.get("keyTags") or [])] if v]
            blocks.append(_hg_evidence(terms=_hg_terms))
        except Exception:  # noqa: BLE001 - 信号注入失败不阻断熔炼，但必须明说缺失
            blocks.append("【红果跨媒介信号】本次读取失败，无红果信号可用；"
                          "市场判断只用榜单证据，不许编造红果数据。")
    if meta.get("prompt"):
        blocks.append(f"【作者补充要求】\n{meta['prompt']}")
    try:
        from app.core import fusion_state as _fs_ctx

        _state_blk = _fs_ctx.state_block(_fs_ctx.load_state(session_id))
        if _state_blk:
            blocks.append(_state_blk)
        _missing = _fs_ctx.coverage_missing(session_id)
        _degraded = _fs_ctx.coverage_degraded(session_id)
        if _missing:
            blocks.append("【通读覆盖账（服务端校验）】以下源书尚未通读完成，"
                          "先用 read_fusion_source_chapter 补读到达标再产出：\n"
                          + "\n".join(f"- {m}" for m in _missing))
        if _degraded:
            blocks.append("【通读降级（服务端校验）】以下源书无正文章节、未通读，"
                          "不记通读覆盖：产出时明示降级，基因标[推断]，"
                          "禁止宣称已通读、禁止编造章节情节：\n"
                          + "\n".join(f"- {d['note']}" for d in _degraded))
        if books and not _missing and not _degraded:
            blocks.append("【通读覆盖账（服务端校验）】选定源书已全部通读达标，"
                          "不要重复补读，直接按当前阶段产出。")
    except Exception:  # noqa: BLE001 - 状态注入失败不阻断熔炼上下文组装
        pass
    if digests:
        blocks.append("\n\n".join(digests))
    if skill:
        blocks.append(f"【挂载技能 {skill_id} 正文（服务端已加载，无需再调 skill_load）】\n{skill}")
    if cognition:
        blocks.append(cognition)
    blocks.append(STAGE_CONTRACT)
    try:
        from app.core import fusion_state as _fs_info

        _degraded_titles = [d["title"] for d in _fs_info.coverage_degraded(session_id)]
    except Exception:  # noqa: BLE001
        _degraded_titles = []
    info = {"books": len(books), "total_chars": total, "digests": len(digests),
            "skill_id": skill_id, "cognition": bool(cognition),
            "cognition_chars": len(cognition),
            "degraded_books": _degraded_titles}
    return "\n\n".join(blocks), info
