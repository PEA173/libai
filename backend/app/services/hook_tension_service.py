# -*- coding: utf-8 -*-
"""
hook_tension_service.py
解决差距 5：网文黄金三章节奏张力心电图与钩子留存诊断仪 (Hook Tension EKG / Opening Retention Diagnostic)
- 核心功能：
  1. 针对前三章开篇进行高频多维节奏指标扫描：
     - 主角受压迫/危机指数 (Oppression & Stakes)；
     - 金手指/本命外挂显露时机 (Cheat/Golden Finger Debut)；
     - 情绪期待与反差打脸释放曲线 (Anticipation & Catharsis)；
     - 章尾生死悬念钩子留存度 (Hook Tension Score 0~100)；
     - 设定说明堆砌毒点检测 (Exposition Dump Detection)；
  2. 生成开篇张力心电图数据点（每章 4 个关键节拍：开局爆发、危机升级、阶段对抗、章尾强钩子）；
  3. 诊断全书前三章的流失风险点，输出针对性网文商业留存改写策略；
  4. 支持 SQLite 历史诊断持久化。
"""

import os
import json
import sqlite3
import re
import logging
import asyncio
from typing import List, Dict, Any, Optional
from datetime import datetime

from app.core.paths import DATABASE_PATH
from app.core.llm_helper import call_llm

logger = logging.getLogger(__name__)


def _get_db():
    """获取带超时与 WAL 模式的数据库连接"""
    con = sqlite3.connect(DATABASE_PATH, timeout=30.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout = 30000;")
    con.execute("PRAGMA journal_mode = WAL;")
    return con


def _init_db_tables():
    """初始化黄金三章诊断持久化数据表"""
    try:
        con = _get_db()
        cur = con.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS hook_tension_reports (
                id TEXT PRIMARY KEY,
                novel_id TEXT NOT NULL,
                chapter_no INTEGER NOT NULL,
                word_count INTEGER DEFAULT 0,
                hook_score INTEGER DEFAULT 0,
                ekg_points TEXT NOT NULL,
                metrics TEXT NOT NULL,
                retention_risks TEXT,
                revision_advice TEXT,
                causality_hook_suggestions TEXT,
                created_at TEXT NOT NULL
            )
        """)
        # 兼容已有数据表迁移
        cur.execute("PRAGMA table_info(hook_tension_reports)")
        cols = [c[1] for c in cur.fetchall()]
        if "causality_hook_suggestions" not in cols:
            cur.execute("ALTER TABLE hook_tension_reports ADD COLUMN causality_hook_suggestions TEXT")
        con.commit()
        con.close()
    except Exception as e:
        logger.error(f"[HookTension] 初始化数据表失败: {e}")

_init_db_tables()


class HookTensionService:
    """网文黄金三章节奏张力心电图与钩子留存诊断服务"""

    # 常见设定堆砌敏感模式（说明书式堆砌）
    EXPOSITION_PATTERNS = [
        r"(?:在这个世界上|众所周知|按照大陆的规定|修炼等级分为|这片大陆分为|自古以来|古籍记载|境界由低到高)",
        r"(?:所谓的天赋|关于这个世界的历史|相传在数万年前|不得不提及的是|简单来说，这就是)"
    ]

    # 金手指/金手指觉醒标志词
    CHEAT_DEBUT_PATTERNS = [
        r"(?:系统绑定|金手指|金光一闪|脑海中突然响起|叮！|觉醒|残卷|识海中|天道神鼎|无字天书|至尊神体|金丹异象|气运词条)",
        r"(?:新手大礼包|天降异象|古老符印|面板|宿主|获得天阶)"
    ]

    # 冲突/受压迫标志词
    OPPRESSION_PATTERNS = [
        r"(?:退婚|废柴|杂役|剥夺|嘲讽|冷嘲热讽|冷笑|蝼蚁|逐出|生死危机|重伤|吐血|逼迫|陷害|耻辱|跪下|死期到了)"
    ]

    # 章尾悬念钩子标志词（常出现在章节末尾 15% 区域）
    HOOK_PATTERNS = [
        r"(?:然而就在此时|突变骤起|下一刻，异变突生|谁能想到|他万万没想到|就在这时|一道阴冷的声音|门外传来|究竟是|难道说|杀意骤起|\?\?\?|！\?|怎么可能|死局)"
    ]

    @classmethod
    def _fetch_active_foreshadowings(cls, novel_id: str, limit: int = 5) -> List[Dict[str, Any]]:
        """获取当前小说的未闭环/未解决伏笔作为因果钩子候选源"""
        results = []
        con = None
        try:
            con = _get_db()
            cur = con.cursor()
            cur.execute("""
                SELECT id, title, description, plant_chapter, status, priority
                FROM foreshadowings
                WHERE (novel_id = ? OR novel_id = ?)
                  AND (deleted_at IS NULL OR deleted_at = '')
                  AND (status IS NULL OR status != 'resolved')
                  AND (is_revealed IS NULL OR is_revealed = 0)
                ORDER BY priority DESC, id DESC
                LIMIT ?
            """, (str(novel_id), int(novel_id) if str(novel_id).isdigit() else -1, limit))
            for row in cur.fetchall():
                results.append({
                    "id": str(row["id"]),
                    "title": row["title"] or "未命名伏笔",
                    "description": row["description"] or "",
                    "plant_chapter": row["plant_chapter"] or 1,
                    "status": row["status"] or "pending",
                    "priority": row["priority"] or "normal"
                })
        except Exception as e:
            logger.debug(f"[HookTension] 查询伏笔表容错: {e}")
        finally:
            if con:
                try:
                    con.close()
                except Exception as e_close:
                    logger.debug(f"[HookTension] 关闭连接降级: {e_close}")
        return results

    @classmethod
    def generate_causality_hook_suggestions(
        cls,
        novel_id: str,
        chapter_no: int,
        hook_score: int,
        chapter_content: str,
        active_foreshadowings: Optional[List[Dict[str, Any]]] = None
    ) -> List[Dict[str, Any]]:
        """
        结合因果伏笔链与情境生成可落地的章尾断章钩子桥段建议
        """
        if active_foreshadowings is None:
            active_foreshadowings = cls._fetch_active_foreshadowings(novel_id)

        suggestions = []

        # 1. 如果有活跃伏笔，优先联动未收伏笔
        for idx, f in enumerate(active_foreshadowings[:3]):
            f_title = f["title"]
            f_desc = f["description"] or f_title
            if any(k in f_title or k in f_desc for k in ["玉佩", "法宝", "戒指", "残卷", "异宝", "系统", "神鼎"]):
                suggestions.append({
                    "id": f"hook_f_{f['id']}_{idx}",
                    "hook_type": "伏笔物象异动",
                    "title": f"激活伏笔【{f_title}】暗藏异动",
                    "suggestion": f"本章尾声在主角以为脱离危险时，胸口贴身的「{f_title}」突然剧烈震颤发烫或浮现血色古字，引发新的危机预警！",
                    "sample_text": f"四周重归死寂，他刚松了一口气，贴在胸口处的{f_title}却骤然滚烫，一道前所未见的刺骨寒意直透骨髓……"
                })
            elif any(k in f_title or k in f_desc for k in ["仇人", "杀手", "刺客", "长者", "黑衣", "敌人", "执事", "长老"]):
                suggestions.append({
                    "id": f"hook_f_{f['id']}_{idx}",
                    "hook_type": "暗线危机逼近",
                    "title": f"引动伏笔【{f_title}】幕后窥视",
                    "suggestion": f"不要以平静闭环结尾，借「{f_title}」引出暗处黑影或残留腰牌/秘信，表明主角行动早已被算计。",
                    "sample_text": f"就在他转身离去的刹那，屋檐阴影处无声无息地滑落一道黑影，指尖捏碎传音符，冷笑道：『鱼儿终于咬钩了。』"
                })
            else:
                suggestions.append({
                    "id": f"hook_f_{f['id']}_{idx}",
                    "hook_type": "因果伏笔反弹",
                    "title": f"呼应伏笔【{f_title}】因果反噬",
                    "suggestion": f"将前文埋下的「{f_title}」作为本章尾部的转折雷区，突发异变打破眼前的安稳预期。",
                    "sample_text": f"然而他万万没想到，关于「{f_title}」的传闻竟然在这一刻成真了——门外，赫然传来了三声极度不祥的重扣声！"
                })

        # 2. 通用经典黄金章尾断章钩子
        generic_templates = [
            {
                "id": f"hook_gen_crisis_{chapter_no}",
                "hook_type": "危机倒计时钩",
                "title": "突发意外中断平淡，引入即时倒计时",
                "suggestion": "在末尾最后两句抛出不可逆的倒计时悬念（如巡查使提前到达、剧毒发作只剩半柱香），卡在悬崖边断章。",
                "sample_text": "然而脑海深处猛地传来一阵剧烈绞痛，一行猩红小字浮现：【距离宿命死劫爆发，仅剩最后半个时辰！】"
            },
            {
                "id": f"hook_gen_secret_{chapter_no}",
                "hook_type": "致命情报差钩",
                "title": "反转角色认知，揭露隐藏真相的一角",
                "suggestion": "让主角在章尾无意中发现一封密信、一个不该出现在这里的贴身信物或一句颠覆常理的低语。",
                "sample_text": "他目光不经意扫过那具尸首的领口，瞳孔却在瞬间缩成了针芒大小——那上面刺绣着的，赫然是自家宗门最隐秘的内门印记！"
            },
            {
                "id": f"hook_gen_cliffhanger_{chapter_no}",
                "hook_type": "悬崖勒马断章",
                "title": "高潮拔剑刹那截断，强行留白",
                "suggestion": "将原本计划放在下一章开头的交锋前置到本章末尾，在主角拔剑/金手指暴起、对方露出真容的瞬间戛然而止。",
                "sample_text": "长刀出鞘半寸，雪亮刀芒撕裂长夜！狂暴的气浪掀开来人斗笠，露出的那一副面孔，竟令他浑身血液彻底凝固！"
            }
        ]

        while len(suggestions) < 3:
            suggestions.append(generic_templates[len(suggestions)])

        return suggestions[:4]

    @classmethod
    def analyze_chapter_tension(
        cls,
        novel_id: str,
        chapter_content: str,
        chapter_no: int = 1,
        chapter_title: str = ""
    ) -> Dict[str, Any]:
        """
        单章节奏张力心电图与指标扫描（快速启发式内核）
        """
        lines = [line.strip() for line in chapter_content.splitlines() if line.strip()]
        total_chars = len(chapter_content)
        total_lines = len(lines)

        # 1. 检测设定说明书堆砌比例 (Exposition Ratio)
        exposition_matches = 0
        for p in cls.EXPOSITION_PATTERNS:
            exposition_matches += len(re.findall(p, chapter_content))
        # 估算堆砌严重度 (0~100)
        exposition_score = min(100, int((exposition_matches * 1800 / max(1, total_chars)) * 100))

        # 2. 检测金手指/转机出现的相对行数与时机
        cheat_detected = False
        cheat_debut_line = -1
        cheat_debut_percent = -1
        for idx, line in enumerate(lines, 1):
            if any(re.search(p, line) for p in cls.CHEAT_DEBUT_PATTERNS):
                cheat_detected = True
                cheat_debut_line = idx
                cheat_debut_percent = round((idx / max(1, total_lines)) * 100, 1)
                break

        # 3. 计算主角受压迫/危机对抗强度
        oppression_count = 0
        for p in cls.OPPRESSION_PATTERNS:
            oppression_count += len(re.findall(p, chapter_content))
        oppression_score = min(100, int((oppression_count * 1500 / max(1, total_chars)) * 100))

        # 4. 分析章尾悬念钩子 (末尾 20% 文本)
        tail_chars = chapter_content[int(total_chars * 0.8):] if total_chars > 200 else chapter_content
        tail_hooks_count = sum(len(re.findall(p, tail_chars)) for p in cls.HOOK_PATTERNS)
        has_question_or_excl = bool(re.search(r"[？！\?!]{1,}", tail_chars[-100:] if len(tail_chars) >= 100 else tail_chars))

        # 钩子留存度评分 (0~100)
        hook_score = 45  # 基准分
        if tail_hooks_count >= 1:
            hook_score += 30
        if has_question_or_excl:
            hook_score += 15
        if oppression_score > 40:
            hook_score += 10
        hook_score = min(100, max(20, hook_score))

        # 5. 构建章节内部 4 阶段张力心电图 (EKG Points)
        # 节拍 1: 开局 20%（引子切入）
        # 节拍 2: 发展 40%（危机/压迫上升）
        # 节拍 3: 高潮 75%（金手指显露或对抗爆发）
        # 节拍 4: 章尾 100%（悬念悬崖/钩子留存）
        p1 = min(95, max(30, 40 + (25 if oppression_score > 30 else 0) - (20 if exposition_score > 40 else 0)))
        p2 = min(95, max(35, 55 + int(oppression_score * 0.3)))
        p3 = min(100, max(45, 75 if cheat_detected else 60))
        p4 = hook_score

        ekg_points = [
            {"phase": "开局切入 (0-20%)", "tension": p1, "description": "开篇切入节奏，检查是否存在大量设定说明轰炸"},
            {"phase": "危机升级 (20-50%)", "tension": p2, "description": "主角遭遇外界压迫或困境升级，拉升读者同理心与期待"},
            {"phase": "高潮/破局 (50-80%)", "tension": p3, "description": "金手指显露、关键反击或战局异变，提供正向即时反馈"},
            {"phase": "章尾悬崖 (80-100%)", "tension": p4, "description": "生死钩子与断章悬念，决定读者是否付费/点击下一章"}
        ]

        # 综合留存风险识别
        risks = []
        if exposition_score >= 35:
            risks.append({
                "level": "high",
                "point": "设定说明书堆砌严重",
                "detail": f"检测到 {exposition_matches} 处背景设定介绍性语句，前三章读者最忌讳看世界观说明书，极易劝退流失！"
            })
        if not cheat_detected and chapter_no <= 2:
            risks.append({
                "level": "medium",
                "point": "核心看点/金手指延迟未出",
                "detail": "本章未检测到明显金手指或底牌觉醒，若持续到第2章末尾，读者将失去明确的追读主线与预期。"
            })
        elif cheat_detected and cheat_debut_percent > 85.0:
            risks.append({
                "level": "low",
                "point": "金手指登场偏晚",
                "detail": f"金手指直到第 {cheat_debut_line} 行 ({cheat_debut_percent}%) 才出现，前半程节奏略显沉闷。"
            })
        if hook_score < 60:
            risks.append({
                "level": "high",
                "point": "章尾钩子疲软无悬念",
                "detail": "末尾过于平淡闭环，缺乏诱发点击下一章的危机倒计时或突发异变悬念。"
            })

        # 诊断与改写策略
        advice_list = []
        if risks:
            if any(r["point"] == "设定说明书堆砌严重" for r in risks):
                advice_list.append("【前三千字减负】将大段世界观设定削减 60%，改为通过主角肢体冲突与受压迫处境中顺带带出。")
            if any(r["point"] == "章尾钩子疲软无悬念" for r in risks):
                advice_list.append("【断章卡点手术】在最后三段引入一个突发性敲门声、暗处窥伺的杀机或不可思议的异象，将高潮截断在半山腰。")
            if any("金手指" in r["point"] for r in risks):
                advice_list.append("【前置金手指钩子】哪怕不在首章彻底觉醒，也应在前 1000 字留下本命金手指的微弱异动暗示。")
        else:
            advice_list.append("【节奏极佳】开篇冲突充沛，金手指切入顺畅，章尾具备很强的点击拉力，保持当前呼吸节奏！")

        # 生成因果伏笔联动与可落地的断章钩子桥段建议
        causality_hook_suggestions = cls.generate_causality_hook_suggestions(
            novel_id=novel_id,
            chapter_no=chapter_no,
            hook_score=hook_score,
            chapter_content=chapter_content
        )

        report = {
            "chapter_no": chapter_no,
            "chapter_title": chapter_title or f"第{chapter_no}章",
            "word_count": total_chars,
            "hook_score": hook_score,
            "metrics": {
                "oppression_score": oppression_score,
                "exposition_score": exposition_score,
                "cheat_detected": cheat_detected,
                "cheat_debut_line": cheat_debut_line,
                "cheat_debut_percent": cheat_debut_percent,
            },
            "ekg_points": ekg_points,
            "retention_risks": risks,
            "revision_advice": "\n".join(advice_list),
            "causality_hook_suggestions": causality_hook_suggestions
        }

        # 持久化存储
        con = None
        try:
            report_id = f"hook_{novel_id}_ch{chapter_no}_{int(datetime.now().timestamp() * 1000)}"
            con = _get_db()
            cur = con.cursor()
            cur.execute("""
                INSERT OR REPLACE INTO hook_tension_reports (
                    id, novel_id, chapter_no, word_count, hook_score,
                    ekg_points, metrics, retention_risks, revision_advice,
                    causality_hook_suggestions, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
            """, (
                report_id,
                str(novel_id),
                chapter_no,
                total_chars,
                hook_score,
                json.dumps(ekg_points, ensure_ascii=False),
                json.dumps(report["metrics"], ensure_ascii=False),
                json.dumps(risks, ensure_ascii=False),
                report["revision_advice"],
                json.dumps(causality_hook_suggestions, ensure_ascii=False)
            ))
            con.commit()
        except Exception as e_db:
            logger.error(f"[HookTension] 报告持久化异常: {e_db}")
        finally:
            if con:
                try:
                    con.close()
                except Exception as e_close:
                    logger.debug(f"[HookTension] 关闭连接降级: {e_close}")

        return report

    @classmethod
    async def diagnose_opening_three_chapters(
        cls,
        novel_id: str,
        custom_advice_prompt: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        全书黄金前三章联动心电图与首日留存诊断总览
        """
        chapters_data = []
        con = None
        try:
            con = _get_db()
            cur = con.cursor()

            # 兼容整型/字符串 ID
            nid_candidates = [str(novel_id)]
            try:
                nid_candidates.append(int(novel_id))
            except (ValueError, TypeError) as e_id:
                logger.debug(f"[HookTension] novel_id 无法转整型: {e_id}")

            for nid in nid_candidates:
                cur.execute("""
                    SELECT chapter_number, title, content
                    FROM chapters
                    WHERE novel_id=? AND chapter_number <= 3
                    ORDER BY chapter_number ASC
                """, (nid,))
                rows = cur.fetchall()
                if rows:
                    for r in rows:
                        chapters_data.append({
                            "chapter_no": r["chapter_number"],
                            "title": r["title"] or f"第{r['chapter_number']}章",
                            "content": r["content"] or ""
                        })
                    break
        except Exception as e:
            logger.error(f"[HookTension] 抓取前三章失败: {e}")
        finally:
            if con:
                try:
                    con.close()
                except Exception as e_close:
                    logger.debug(f"[HookTension] 关闭连接降级: {e_close}")

        # 如果数据库没有前三章内容，提供基准模板演示
        if not chapters_data:
            demo_chapters = [
                (1, "第一章：废柴杂役与古碑异动", "青云宗杂役峰上，林云被同门师兄一脚踹翻在地。'区区五品杂灵根，也配染指灵田？'林云咬碎钢牙，指节泛白。深夜后山古洞，祖传的神秘铁片突然爆发出一阵滚烫金光……"),
                (2, "第二章：金手指觉醒，百倍修炼", "脑海中一声苍凉龙吟骤然炸响！林云睁开眼，视线中浮现出一枚暗金色命轮。'这就是我的金手指？'然而就在林云刚突破练气二层之时，门外执法堂的脚步声轰然而至……"),
                (3, "第三章：擂台初啼，谁敢言废！", "外门考核大典上，赵执事眼神阴冷如毒蛇。林云缓步走上生死台，长剑出鞘，剑芒寒彻三丈！众人骇然，然而天边一道血色雷劫正悄然锁定了整座演武场……")
            ]
            for c_no, c_title, c_text in demo_chapters:
                chapters_data.append({
                    "chapter_no": c_no,
                    "title": c_title,
                    "content": c_text
                })

        chapter_reports = []
        overall_ekg_series = []
        for ch in chapters_data:
            rep = cls.analyze_chapter_tension(
                novel_id=novel_id,
                chapter_content=ch["content"],
                chapter_no=ch["chapter_no"],
                chapter_title=ch["title"]
            )
            chapter_reports.append(rep)
            for p in rep["ekg_points"]:
                overall_ekg_series.append({
                    "label": f"第{ch['chapter_no']}章 {p['phase'][:4]}",
                    "tension": p["tension"],
                    "chapter_no": ch["chapter_no"]
                })

        avg_hook = int(sum(r["hook_score"] for r in chapter_reports) / max(1, len(chapter_reports)))
        total_risks = sum(len(r["retention_risks"]) for r in chapter_reports)

        # 智能宏观留存评级
        if avg_hook >= 80 and total_risks <= 1:
            retention_tier = "S - 爆款首日高留存（追读转化率极高）"
        elif avg_hook >= 65:
            retention_tier = "A - 优良开篇（具备持续追更拉力）"
        elif avg_hook >= 50:
            retention_tier = "B - 节奏平稳（存在个别跳读流失点）"
        else:
            retention_tier = "C - 亟需急救重构（开局沉闷无期待）"

        return {
            "novel_id": str(novel_id),
            "analyzed_chapters_count": len(chapter_reports),
            "retention_tier": retention_tier,
            "average_hook_score": avg_hook,
            "total_risks_count": total_risks,
            "overall_ekg_series": overall_ekg_series,
            "chapter_reports": chapter_reports,
            "golden_rules_summary": [
                "第一章：前1000字内必须让主角进入明确的危机或受压迫情境，严禁长篇世界观说明；",
                "第二章：必须亮出金手指/核心外挂机制或显著的反差转机，给出首个小爽点期待；",
                "第三章：完成首次小高潮并留下一记生死未卜或利益诱惑的强断章钩子！"
            ]
        }
