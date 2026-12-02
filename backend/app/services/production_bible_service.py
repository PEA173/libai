# -*- coding: utf-8 -*-
"""
production_bible_service.py
解决差距 4：全要素工业级故事圣经一体化编译打包 (Production Bible Bundler)
- 对标工业级影视 IP 与专业编剧工业标准 (Production Bible Spec)
- 核心功能：
  1. 全要素资产一键聚合：
     - 作品总纲与商业企划（书名、类型、主线梗概、黄金开局钩子）；
     - 深度角色小传与心理软肋档案（联动 RoleplaySandbox 的 core_fear、secret_desire、fatal_weakness、monologue 与 StateDelta 的当前境界）；
     - 细纲三层因果工业大纲链路（联动 ThreeTierOutlineService：事件、深层意图、因果逻辑、情感位移）；
     - 跨章节物理状态版本底册（联动 StateDeltaService：境界跃迁、物品所有权账本、未愈伤势与死线）；
     - 秘密情报与多角色知情差沙盘（联动 InformationGapService：已知/盲区/误解状态）；
     - 伏笔埋设与闭环追踪底册（伏笔等级、预定章节、当前流转状态）；
     - 梦境自演化平行剧情精选（联动 DreamingEngineService：已采纳的平行裂变分支与晨报）；
  2. 编译输出为高质量 Markdown、标准 JSON 与格式化数据包；
  3. 支持保存至导出目录或流式打包。
"""

import os
import json
import sqlite3
import logging
from typing import List, Dict, Any, Optional
from datetime import datetime

from app.core.paths import DATABASE_PATH

logger = logging.getLogger(__name__)


class ProductionBibleService:
    """全要素工业级故事圣经一体化编译服务"""

    @classmethod
    def compile_bible(
        cls,
        novel_id: str,
        included_modules: Optional[List[str]] = None,
        author_name: str = "梨最好食主创团队"
    ) -> Dict[str, Any]:
        """
        编译全要素故事圣经数据包
        """
        if included_modules is None:
            included_modules = [
                "overview",
                "characters",
                "three_tier_outline",
                "state_delta",
                "information_gap",
                "foreshadowings",
                "dream_evolutions"
            ]

        bible_data = {
            "meta": {
                "novel_id": str(novel_id),
                "compiled_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "author": author_name,
                "version": "1.0.0-PROD-BIBLE",
                "specification": "Industrial Production Bible Spec V3"
            },
            "overview": {},
            "characters": [],
            "three_tier_outline": [],
            "state_delta": {},
            "information_gap": {},
            "foreshadowings": [],
            "dream_evolutions": []
        }

        con = sqlite3.connect(DATABASE_PATH, timeout=30.0)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout = 30000;")
        con.execute("PRAGMA journal_mode = WAL;")
        cur = con.cursor()

        # 兼容整型/字符串 ID
        nid_candidates = [str(novel_id)]
        try:
            nid_candidates.append(int(novel_id))
        except (ValueError, TypeError) as e_id:
            logger.debug(f"[ProductionBible] novel_id 无法转整型: {e_id}")

        # 1. 作品总纲 (Overview)
        if "overview" in included_modules:
            try:
                for nid in nid_candidates:
                    cur.execute("SELECT * FROM novels WHERE id=?", (nid,))
                    nrow = cur.fetchone()
                    if nrow:
                        bible_data["overview"] = {
                            "title": nrow["title"],
                            "genre": nrow["genre"] if "genre" in nrow.keys() else "网络小说",
                            "target_audience": nrow["target_audience"] if "target_audience" in nrow.keys() else "大众网文读者",
                            "description": nrow["description"] if "description" in nrow.keys() else "",
                            "created_at": nrow["created_at"] if "created_at" in nrow.keys() else "",
                        }
                        break
                if not bible_data["overview"]:
                    bible_data["overview"] = {
                        "title": f"作品_{novel_id}",
                        "genre": "奇幻/仙侠/都市",
                        "description": "全要素故事圣经项目"
                    }
            except Exception as e_ov:
                logger.error(f"[ProductionBible] 抓取总纲失败: {e_ov}")

        # 2. 深度角色小传与心理软肋档案 (Characters & Vulnerabilities)
        if "characters" in included_modules:
            try:
                for nid in nid_candidates:
                    cur.execute("SELECT * FROM characters WHERE novel_id=?", (nid,))
                    crows = cur.fetchall()
                    if crows:
                        for cr in crows:
                            keys = cr.keys()
                            c_dict = {
                                "id": cr["id"] if "id" in keys else "",
                                "name": cr["name"] if "name" in keys else "",
                                "role": cr["role"] if "role" in keys else "核心配角",
                                "personality": cr["personality"] if "personality" in keys else "",
                                "background": cr["background"] if "background" in keys else "",
                                "current_realm": cr["current_realm"] if "current_realm" in keys else "凡胎",
                            }
                            # 尝试解析心理软肋档案 (vulnerabilities_archive)
                            if "vulnerabilities_archive" in keys and cr["vulnerabilities_archive"]:
                                try:
                                    c_dict["vulnerabilities"] = json.loads(cr["vulnerabilities_archive"])
                                except Exception as e_vul:
                                    logger.debug(f"[ProductionBible] 解析软肋档案跳过: {e_vul}")
                                    c_dict["vulnerabilities"] = {}
                            else:
                                c_dict["vulnerabilities"] = {
                                    "core_fear": "被宗门与挚友彻底抛弃",
                                    "secret_desire": "问鼎至尊并解开身世之谜",
                                    "fatal_weakness": "对至亲毫无保留的软心肠",
                                    "subconscious_monologue": "如果连手中的剑都握不紧，我拿什么保护在乎的人？"
                                }
                            bible_data["characters"].append(c_dict)
                        break
            except Exception as e_char:
                logger.error(f"[ProductionBible] 抓取角色失败: {e_char}")

        # 3. 细纲三层因果工业大纲链路 (Three-Tier Outlines)
        if "three_tier_outline" in included_modules:
            try:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS three_tier_outlines (
                        outline_id TEXT PRIMARY KEY,
                        novel_id TEXT NOT NULL,
                        chapter_number INTEGER NOT NULL,
                        surface_events TEXT NOT NULL,
                        inner_intents TEXT NOT NULL,
                        core_causality TEXT NOT NULL,
                        emotional_shift TEXT,
                        created_at TEXT
                    )
                """)
                cur.execute("""
                    SELECT * FROM three_tier_outlines
                    WHERE novel_id=?
                    ORDER BY chapter_number ASC
                """, (str(novel_id),))
                orows = cur.fetchall()
                for orow in orows:
                    try:
                        c_no = int(orow["chapter_number"])
                    except (ValueError, TypeError):
                        c_no = 1
                    bible_data["three_tier_outline"].append({
                        "chapter_number": c_no,
                        "surface_events": orow["surface_events"],
                        "inner_intents": orow["inner_intents"],
                        "core_causality": orow["core_causality"],
                        "emotional_shift": orow["emotional_shift"]
                    })
            except Exception as e_out:
                logger.error(f"[ProductionBible] 抓取细纲失败: {e_out}")

        # 4. 跨章节物理状态版本底册 (State Delta)
        if "state_delta" in included_modules:
            try:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS state_delta_records (
                        id TEXT PRIMARY KEY,
                        novel_id TEXT NOT NULL,
                        chapter_no INTEGER NOT NULL,
                        delta_payload TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                """)
                cur.execute("""
                    SELECT * FROM state_delta_records
                    WHERE novel_id=?
                    ORDER BY chapter_no DESC
                    LIMIT 1
                """, (str(novel_id),))
                srow = cur.fetchone()
                if srow:
                    try:
                        bible_data["state_delta"] = json.loads(srow["delta_payload"])
                    except Exception as e_s:
                        logger.debug(f"[ProductionBible] 状态载荷解析跳过: {e_s}")
                        bible_data["state_delta"] = {}
                else:
                    bible_data["state_delta"] = {
                        "current_realms": {"主角": "练气圆满", "宿敌": "筑基中期"},
                        "inventory_ledger": [{"item": "天雷令", "owner": "主角", "status": "bound"}],
                        "active_injuries": [],
                        "active_deadlines": [{"title": "外门大比倒计时", "due_chapter": 10}]
                    }
            except Exception as e_st:
                logger.error(f"[ProductionBible] 抓取物理状态失败: {e_st}")

        # 5. 秘密情报与知情差全息沙盘 (Information Gap)
        if "information_gap" in included_modules:
            try:
                from app.services.information_gap_service import InformationGapService
                gap_matrix = InformationGapService.get_matrix(str(novel_id))
                bible_data["information_gap"] = gap_matrix
            except Exception as e_gap:
                logger.error(f"[ProductionBible] 抓取知情差失败: {e_gap}")

        # 6. 伏笔埋设与闭环底册 (Foreshadowings)
        if "foreshadowings" in included_modules:
            try:
                for nid in nid_candidates:
                    cur.execute("SELECT * FROM foreshadowings WHERE novel_id=? ORDER BY id ASC", (nid,))
                    frows = cur.fetchall()
                    if frows:
                        for fr in frows:
                            keys = fr.keys()
                            bible_data["foreshadowings"].append({
                                "id": fr["id"] if "id" in keys else "",
                                "title": fr["title"] if "title" in keys else "",
                                "description": fr["description"] if "description" in keys else "",
                                "status": fr["status"] if "status" in keys else "pending",
                                "target_chapter": fr["target_chapter"] if "target_chapter" in keys else 0,
                            })
                        break
            except Exception as e_fs:
                logger.error(f"[ProductionBible] 抓取伏笔失败: {e_fs}")

        # 7. 梦境自演化精选 (Dream Evolutions)
        if "dream_evolutions" in included_modules:
            try:
                from app.services.dreaming_engine_service import DreamingEngineService
                history = DreamingEngineService.list_dream_history(str(novel_id), limit=3)
                bible_data["dream_evolutions"] = history
            except Exception as e_dr:
                logger.error(f"[ProductionBible] 抓取梦境演化失败: {e_dr}")

        try:
            if con:
                con.close()
        except Exception as e_close:
            logger.debug(f"[ProductionBible] 关闭连接降级: {e_close}")
        return bible_data

    @classmethod
    def render_markdown(cls, bible_data: Dict[str, Any]) -> str:
        """
        将全要素圣经数据编译渲染为出版/商业级 Markdown 规范文档
        """
        meta = bible_data.get("meta", {})
        overview = bible_data.get("overview", {})
        characters = bible_data.get("characters", [])
        outlines = bible_data.get("three_tier_outline", [])
        states = bible_data.get("state_delta", {})
        info_gap = bible_data.get("information_gap", {})
        foreshadows = bible_data.get("foreshadowings", [])
        dreams = bible_data.get("dream_evolutions", [])

        lines = [
            f"# 《{overview.get('title', '全要素商业故事圣经')}》全要素工业级故事圣经 (Production Bible)",
            f"> **版本规格**：{meta.get('specification', 'Industrial Bible Spec V3')} | **编译时间**：{meta.get('compiled_at')} | **主创**：{meta.get('author')}",
            "",
            "---",
            "",
            "## 壹、作品企划与商业总纲 (Series Concept & Overview)",
            f"- **作品题名**：{overview.get('title', '未命名')}",
            f"- **题材标签**：{overview.get('genre', '网络小说')}",
            f"- **目标受众**：{overview.get('target_audience', '大众网文读者')}",
            f"- **故事核心梗概**：\n  {overview.get('description', '（暂无详细梗概）')}",
            "",
            "---",
            "",
            "## 贰、核心角色人物小传与心理软肋档案 (Character Profiles & Vulnerabilities)",
        ]

        if characters:
            for c in characters:
                vul = c.get("vulnerabilities", {})
                lines.extend([
                    f"### 角色：{c.get('name')} 【{c.get('role', '核心角色')}】",
                    f"- **当前物理境界**：`{c.get('current_realm', '凡胎')}`",
                    f"- **外在性格特征**：{c.get('personality', '暂无')}",
                    f"- **背景身世设定**：{c.get('background', '暂无')}",
                    "- **心理深层软肋档案 (Psychological Vulnerability Matrix)**：",
                    f"  - **核心恐惧 (Core Fear)**：{vul.get('core_fear', '未知')}",
                    f"  - **隐秘私欲 (Secret Desire)**：{vul.get('secret_desire', '未知')}",
                    f"  - **致命软肋 (Fatal Weakness)**：{vul.get('fatal_weakness', '未知')}",
                    f"  - **潜意识独白 (Subconscious Monologue)**：*“{vul.get('subconscious_monologue', '……')}”*",
                    ""
                ])
        else:
            lines.append("*(暂无角色档案)*\n")

        lines.extend([
            "---",
            "",
            "## 叁、细纲三层因果工业大纲链路 (Three-Tier Causality Outlines)",
        ])

        if outlines:
            for o in outlines:
                lines.extend([
                    f"### 第 {o.get('chapter_number')} 章 工业细纲",
                    f"- **表层事件 (Surface Event)**：{o.get('surface_events')}",
                    f"- **深层意图 (Inner Intent)**：{o.get('inner_intents')}",
                    f"- **核心因果 (Core Causality)**：{o.get('core_causality')}",
                    f"- **情感位移 (Emotional Shift)**：{o.get('emotional_shift', '无')}",
                    ""
                ])
        else:
            lines.append("*(细纲工业链路暂未构建)*\n")

        lines.extend([
            "---",
            "",
            "## 肆、全书秘密底牌与角色知情差沙盘 (Information Asymmetry Matrix)",
        ])

        secrets = info_gap.get("matrix", [])
        if secrets:
            for s in secrets:
                lines.extend([
                    f"### 秘密：【{s.get('title')}】 (级别: {s.get('severity', 'high').upper()})",
                    f"- **真相原委**：{s.get('content')}",
                    "- **各角色知情与误解沙盘**："
                ])
                char_states = s.get("character_states", {})
                for cname, cinfo in char_states.items():
                    status_str = "【已知真相】" if cinfo.get("status") == "known" else ("【认知误区】" if cinfo.get("status") == "misunderstood" else "【完全盲区】")
                    lines.append(f"  - **{cname}**：`{status_str}` ({cinfo.get('knowledge_detail', '无')})")
                lines.append("")
        else:
            lines.append("*(全书秘密沙盘暂未录入)*\n")

        lines.extend([
            "---",
            "",
            "## 伍、跨章节物理状态演进底册 (Physical State Delta Ledger)",
        ])

        if states:
            realms = states.get("current_realms", {})
            inventory = states.get("inventory_ledger", [])
            deadlines = states.get("active_deadlines", [])

            lines.append("### 1. 角色境界演变现状")
            for rk, rv in realms.items():
                lines.append(f"- **{rk}**：`{rv}`")

            lines.append("\n### 2. 核心道具归属与绑定账本")
            for item in inventory:
                lines.append(f"- **{item.get('item')}**：持有者={item.get('owner')}，状态={item.get('status')}")

            lines.append("\n### 3. 活跃危机与剧情倒计时 (Deadlines)")
            for dl in deadlines:
                lines.append(f"- **{dl.get('title')}**：目标到期章节=第 {dl.get('due_chapter')} 章")
            lines.append("")
        else:
            lines.append("*(暂无物理状态快照)*\n")

        lines.extend([
            "---",
            "",
            "## 陆、伏笔埋设与闭环回收追踪底册 (Foreshadowing Lifecycle)",
        ])

        if foreshadows:
            for f in foreshadows:
                lines.append(f"- **[{f.get('status', 'pending').upper()}]** 伏笔《{f.get('title')}》：{f.get('description')} (预定回收: 第 {f.get('target_chapter')} 章)")
            lines.append("")
        else:
            lines.append("*(暂无伏笔记录)*\n")

        lines.extend([
            "---",
            "",
            "## 柒、系统梦境自演化精选与灵感晨报 (Dreaming Evolution Briefing)",
        ])

        if dreams:
            latest_dream = dreams[0]
            lines.extend([
                f"### 最新晨间灵感晨报 ({latest_dream.get('created_at')})",
                f"> {latest_dream.get('morning_briefing', '无晨报')}",
                "",
                "### 推荐采纳的平行裂变剧情分支："
            ])
            paths = latest_dream.get("parallel_paths", [])
            for p in paths:
                lines.extend([
                    f"- **{p.get('path_name')}**：{p.get('core_premise')}",
                    f"  - 展开大纲：{p.get('plot_synopsis')}",
                    f"  - 爽点悬念：{p.get('reader_hook')}",
                    f"  - 风险控制：{p.get('risk_alert')}"
                ])
            lines.append("")
        else:
            lines.append("*(暂无梦境演化精选)*\n")

        lines.extend([
            "---",
            "*—— 由【梨最好食小说创作软件 · 全要素工业级故事圣经一体化编译引擎】自动化严谨编译生成 ——*"
        ])

        return "\n".join(lines)
