"""
faction_geopolitics_service.py
全书多阵营势力地缘政治推演沙盘引擎 (Faction Geopolitics Engine)
解决深水区差距 7：
1. 多阵营势力全景矩阵与外交关系图谱（死敌、同盟、明和暗忌、附庸纳贡、中立商贾）；
2. 动态地缘利益冲突与软肋死穴深度建模；
3. 突发事件冲击三波次地缘连锁推演沙盘（局部反扑期 -> 阵营站队期 -> 格局重塑期）；
4. 推演因果句一键采纳回写章节细纲与更新势力紧张度。
"""

import json
import logging
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional
import aiosqlite

from app.core.paths import DATABASE_PATH
from app.core.llm_helper import call_llm

logger = logging.getLogger(__name__)


def get_db():
    return aiosqlite.connect(str(DATABASE_PATH), timeout=30.0)


async def init_faction_geopolitics_tables():
    """初始化势力地缘政治相关数据表结构"""
    async with get_db() as db:
        db.row_factory = aiosqlite.Row
        await db.execute("""
            CREATE TABLE IF NOT EXISTS faction_profiles (
                id TEXT PRIMARY KEY,
                novel_id TEXT NOT NULL,
                name TEXT NOT NULL,
                tier TEXT NOT NULL DEFAULT '一流宗门',
                alignment TEXT NOT NULL DEFAULT '守序正派',
                leader TEXT DEFAULT '',
                core_interest TEXT NOT NULL,
                vulnerabilities TEXT NOT NULL,
                power_score INTEGER DEFAULT 80,
                territory TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS faction_relations (
                id TEXT PRIMARY KEY,
                novel_id TEXT NOT NULL,
                source_faction_id TEXT NOT NULL,
                target_faction_id TEXT NOT NULL,
                relation_type TEXT NOT NULL DEFAULT '中立观望',
                tension_level INTEGER DEFAULT 50,
                flashpoint TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS geopolitical_simulations (
                id TEXT PRIMARY KEY,
                novel_id TEXT NOT NULL,
                shock_event TEXT NOT NULL,
                target_chapter INTEGER DEFAULT 1,
                simulation_waves TEXT NOT NULL,
                adopted_wave INTEGER DEFAULT NULL,
                created_at TEXT NOT NULL
            )
        """)
        await db.commit()


async def get_or_seed_factions(novel_id: str) -> List[Dict[str, Any]]:
    """获取小说势力列表，若无则智能从设定集提取或生成初始标杆格局"""
    await init_faction_geopolitics_tables()

    async with get_db() as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM faction_profiles WHERE novel_id = ? ORDER BY power_score DESC",
            (str(novel_id),)
        )
        rows = await cursor.fetchall()

        if rows:
            return [dict(r) for r in rows]

        # 尝试从 world_entities 或 world_settings 提取
        entity_factions = []
        try:
            cursor = await db.execute(
                "SELECT name, summary FROM world_entities WHERE novel_id = ? AND entity_type = 'faction' AND entity_status = 'active'",
                (str(novel_id),)
            )
            entity_factions = await cursor.fetchall()
        except Exception as e:
            logger.debug(f"尝试读取 world_entities 异常，平滑降级到默认种子: {e}")

        now = datetime.now().isoformat()
        seeded_factions = []

        if entity_factions:
            for ef in entity_factions:
                f_id = f"fac_{uuid.uuid4().hex[:10]}"
                name = ef["name"]
                summary = ef["summary"] or "一方赫赫有名的势力"
                tier = "一流名宿"
                alignment = "守序正统"
                core_interest = f"守护本宗道统与气运秘境，抵御外敌渗透"
                vulnerabilities = "门内派系暗流涌动，核心老祖寿元将尽"

                await db.execute("""
                    INSERT INTO faction_profiles (id, novel_id, name, tier, alignment, leader, core_interest, vulnerabilities, power_score, territory, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (f_id, str(novel_id), name, tier, alignment, "掌教至尊", core_interest, vulnerabilities, 85, "东荒祖山", now, now))
                seeded_factions.append({
                    "id": f_id, "novel_id": str(novel_id), "name": name, "tier": tier, "alignment": alignment,
                    "leader": "掌教至尊", "core_interest": core_interest, "vulnerabilities": vulnerabilities,
                    "power_score": 85, "territory": "东荒祖山", "created_at": now, "updated_at": now
                })
            await db.commit()
            return seeded_factions

        # 默认网文顶级地缘四大阵营种子
        default_seeds = [
            {
                "name": "青云天宗",
                "tier": "万古道门霸主",
                "alignment": "守序正派",
                "leader": "纯阳天尊 · 李道玄",
                "core_interest": "垄断九品天地灵脉，维持玄门正统至高话语权",
                "vulnerabilities": "内门三大峰系勾心斗角，上一代守护神兽血气衰竭",
                "power_score": 96,
                "territory": "天穹九峰 · 云海之巅"
            },
            {
                "name": "幽冥九煞殿",
                "tier": "魔道巨擘",
                "alignment": "混乱掠夺",
                "leader": "九煞冥君 · 阎血屠",
                "core_interest": "吞噬正道修士金丹神魂，破除十万荒山封印",
                "vulnerabilities": "功法反噬严重，全靠幽冥血泉镇压暴动",
                "power_score": 92,
                "territory": "十万荒山 · 白骨血海"
            },
            {
                "name": "大乾皇朝 · 镇抚司",
                "tier": "世俗气运神朝",
                "alignment": "皇权秩序",
                "leader": "神武帝 · 赵弘化",
                "core_interest": "以人道龙气压制方外宗门，收天下散修归皇权统辖",
                "vulnerabilities": "皇子夺嫡激烈，北疆异族边境压迫吃紧",
                "power_score": 88,
                "territory": "中州皇都 · 九州四海"
            },
            {
                "name": "天宝通汇商盟",
                "tier": "中立超凡财阀",
                "alignment": "利益中立",
                "leader": "金算乾坤 · 万多宝",
                "core_interest": "独占跨洲飞舟传送阵与万界拍卖行抽成，绝不卷入道魔决战",
                "vulnerabilities": "缺乏巅峰绝顶战力庇护，全凭利益契约维系中立",
                "power_score": 78,
                "territory": "通天浮岛 · 万宝奇楼"
            }
        ]

        for seed in default_seeds:
            f_id = f"fac_{uuid.uuid4().hex[:10]}"
            await db.execute("""
                INSERT INTO faction_profiles (id, novel_id, name, tier, alignment, leader, core_interest, vulnerabilities, power_score, territory, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (f_id, str(novel_id), seed["name"], seed["tier"], seed["alignment"], seed["leader"],
                  seed["core_interest"], seed["vulnerabilities"], seed["power_score"], seed["territory"], now, now))
            seed["id"] = f_id
            seed["novel_id"] = str(novel_id)
            seed["created_at"] = now
            seed["updated_at"] = now
            seeded_factions.append(seed)

        # 建立初始地缘关系矩阵
        relations_seed = [
            (seeded_factions[0]["id"], seeded_factions[1]["id"], "生死仇雠", 95, "正邪不两立，争夺九阴玄脉血战三千年"),
            (seeded_factions[0]["id"], seeded_factions[2]["id"], "明和暗忌", 65, "皇权与仙门争夺凡间香火与绝世道胚"),
            (seeded_factions[0]["id"], seeded_factions[3]["id"], "利益互通", 30, "宗门弟子法宝灵药多经由此商盟采办"),
            (seeded_factions[1]["id"], seeded_factions[2]["id"], "水火难容", 85, "魔修常年掠夺皇朝边陲城池人口血祭"),
            (seeded_factions[2]["id"], seeded_factions[3]["id"], "深度合作", 25, "神朝赋税依托商盟流转，商盟受神朝律法特许保护")
        ]

        for src, tgt, rel, tension, flash in relations_seed:
            rel_id = f"rel_{uuid.uuid4().hex[:10]}"
            await db.execute("""
                INSERT INTO faction_relations (id, novel_id, source_faction_id, target_faction_id, relation_type, tension_level, flashpoint, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (rel_id, str(novel_id), src, tgt, rel, tension, flash, now))

        await db.commit()
        return seeded_factions


async def get_geopolitical_overview(novel_id: str) -> Dict[str, Any]:
    """获取势力地缘态势全貌：势力档案、外交矩阵、火药桶焦点"""
    factions = await get_or_seed_factions(novel_id)

    async with get_db() as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM faction_relations WHERE novel_id = ?",
            (str(novel_id),)
        )
        rel_rows = await cursor.fetchall()
        relations = [dict(r) for r in rel_rows]

    # 构建关系查找字典与前沿火药桶预警
    faction_dict = {f["id"]: f["name"] for f in factions}
    enriched_relations = []
    flashpoints = []
    total_tension = 0

    for r in relations:
        src_name = faction_dict.get(r["source_faction_id"], "未知势力")
        tgt_name = faction_dict.get(r["target_faction_id"], "未知势力")
        r_copy = dict(r)
        r_copy["source_name"] = src_name
        r_copy["target_name"] = tgt_name
        enriched_relations.append(r_copy)

        total_tension += r.get("tension_level", 50)
        if r.get("tension_level", 0) >= 80:
            flashpoints.append({
                "source": src_name,
                "target": tgt_name,
                "tension": r["tension_level"],
                "reason": r.get("flashpoint", "地缘摩擦激化"),
                "severity": "CRITICAL" if r["tension_level"] >= 90 else "HIGH"
            })

    avg_tension = round(total_tension / max(len(relations), 1), 1)

    # 地缘政治稳定性评估
    stability_level = "极其动荡（大战一触即发）" if avg_tension > 70 else (
        "暗潮汹涌（各怀鬼胎）" if avg_tension > 45 else "相对平衡"
    )

    return {
        "novel_id": str(novel_id),
        "total_factions": len(factions),
        "avg_tension": avg_tension,
        "stability_level": stability_level,
        "factions": factions,
        "relations": enriched_relations,
        "flashpoints": flashpoints
    }


async def simulate_geopolitical_shock(
    novel_id: str,
    shock_event: str,
    target_chapter: int = 1
) -> Dict[str, Any]:
    """
    推演突发外部事件对全书多阵营势力的冲击与连锁波次反应：
    Wave 1: 直接反扑与局部摩擦 (Immediate Shock, 1~2章)
    Wave 2: 外交施压与阵营站队 (Diplomatic Realignment, 3~5章)
    Wave 3: 区域战火与格局重塑 (Structural Reshaping, 6~10章)
    """
    overview = await get_geopolitical_overview(novel_id)
    factions_summary = "\n".join([
        f"- 【{f['name']}】({f['tier']}, {f['alignment']})：领袖[{f.get('leader', '')}]，核心诉求[{f['core_interest']}]，软肋[{f['vulnerabilities']}]"
        for f in overview["factions"]
    ])
    relations_summary = "\n".join([
        f"- {r['source_name']} vs {r['target_name']}：{r['relation_type']} (火药桶指数: {r['tension_level']}%)，争端：{r.get('flashpoint', '')}"
        for r in overview["relations"]
    ])

    system_prompt = (
        "你是一位深谙网文商业法则（玄幻仙侠/历史争霸/都市异能）的世界观架构大师与地缘政治推演推手。\n"
        "请根据输入的作品现有势力格局与外部突发事件，推演该事件如蝴蝶效应般引发的【三波次地缘政治连锁反应】。\n"
        "严禁写成空洞的说教，必须给出具体宗门动作、利益算计、杀机博弈与因果大纲句！\n\n"
        "请严格输出合法 JSON 格式，字段结构如下：\n"
        "{\n"
        '  "shock_analysis": "对突发事件的利益受损方与受益方核心研判",\n'
        '  "waves": [\n'
        "    {\n"
        '      "wave_index": 1,\n'
        '      "wave_title": "第1阶段：局部反扑与杀意试探",\n'
        '      "chapter_span": "目标第 N ~ N+2 章",\n'
        '      "direct_reaction": "受害者/当事势力的应激反应动作",\n'
        '      "involved_factions": ["涉事势力A", "涉事势力B"],\n'
        '      "tension_delta": 15,\n'
        '      "causal_statement": "章节因果句：因为[前置事件]，导致[某势力]采取[极端行动]，迫使主角[应对之策]，埋下[新的危机伏笔]"\n'
        "    },\n"
        "    {\n"
        '      "wave_index": 2,\n'
        '      "wave_title": "第2阶段：阵营站队与暗流博弈",\n'
        '      "chapter_span": "目标第 N+3 ~ N+5 章",\n'
        '      "direct_reaction": "同盟与敌对中立势力的政治站队与分润野心",\n'
        '      "involved_factions": ["涉事势力C", "涉事势力D"],\n'
        '      "tension_delta": 25,\n'
        '      "causal_statement": "章节因果句：因为波次1摩擦升级，引发[某大势力]在[某地界]借题发挥，主角趁机[获得机缘/挑拨离间]"\n'
        "    },\n"
        "    {\n"
        '      "wave_index": 3,\n'
        '      "wave_title": "第3阶段：格局重塑与秘境/宗门大战",\n'
        '      "chapter_span": "目标第 N+6 ~ N+10 章",\n'
        '      "direct_reaction": "终局大战或世界观破局，旧有地缘平衡被彻底打破",\n'
        '      "involved_factions": ["全体阵营"],\n'
        '      "tension_delta": 40,\n'
        '      "causal_statement": "章节因果句：最终导致两极势力在[决战地点]撕破脸皮，主角引动天地气运，彻底逆转全域地缘势力格局"\n'
        "    }\n"
        "  ]\n"
        "}"
    )

    user_prompt = (
        f"【当前小说已有阵营势力】:\n{factions_summary}\n\n"
        f"【当前势力外交与地缘冲突矩阵】:\n{relations_summary}\n\n"
        f"【突发冲击事件（第 {target_chapter} 章）】:\n{shock_event}\n\n"
        "请启动地缘政治连锁推演，输出符合顶级网文期待感的三个连贯博弈波次！"
    )

    waves = []
    shock_analysis = ""
    try:
        response_text = await call_llm(
            prompt=user_prompt,
            system_prompt=system_prompt,
            temperature=0.75,
            max_tokens=2048
        )
        cleaned = response_text.strip()
        if "```json" in cleaned:
            cleaned = cleaned.split("```json")[1].split("```")[0].strip()
        elif "```" in cleaned:
            cleaned = cleaned.split("```")[1].split("```")[0].strip()

        parsed = json.loads(cleaned)
        shock_analysis = parsed.get("shock_analysis", "外部事件打破了原有的宗门割据平衡。")
        waves = parsed.get("waves", [])
    except Exception as e:
        logger.warning(f"地缘政治 LLM 推演降级，使用启发式规则引擎: {e}")
        # 高度仿真的工业级规则备用推演
        first_fac = overview["factions"][0]["name"] if overview["factions"] else "正道宗门"
        second_fac = overview["factions"][1]["name"] if len(overview["factions"]) > 1 else "魔道巨擘"
        third_fac = overview["factions"][2]["name"] if len(overview["factions"]) > 2 else "皇朝神将"

        shock_analysis = f"【{shock_event}】直接触动了【{first_fac}】的核心利益底线，引起【{second_fac}】趁机落井下石。"
        waves = [
            {
                "wave_index": 1,
                "wave_title": "第1阶段：雷霆震怒与跨境追缉",
                "chapter_span": f"第 {target_chapter} ~ {target_chapter + 2} 章",
                "direct_reaction": f"【{first_fac}】发布绝杀血煞令，派出执法堂精锐跨境封锁关键要道，暗中悬赏主角项上人头；",
                "involved_factions": [first_fac],
                "tension_delta": 20,
                "causal_statement": f"因为主角引发事件，导致【{first_fac}】震怒封锁边境，主角被迫隐姓埋名逃入混乱黑市，与当地蛇头达成危险交易。"
            },
            {
                "wave_index": 2,
                "wave_title": "第2阶段：各方下场与利益撕扯",
                "chapter_span": f"第 {target_chapter + 3} ~ {target_chapter + 5} 章",
                "direct_reaction": f"【{second_fac}】侦测到【{first_fac}】后方虚弱，暗中联络【{third_fac}】向其边境施压，逼其交出秘境管辖权；",
                "involved_factions": [first_fac, second_fac, third_fac],
                "tension_delta": 30,
                "causal_statement": f"因为各大势力借机发难，导致全域陷入戒备状态，主角敏锐抓住三大势力利益裂隙，暗中挑拨两方正面交火。"
            },
            {
                "wave_index": 3,
                "wave_title": "第3阶段：全面火拼与宗门格局洗牌",
                "chapter_span": f"第 {target_chapter + 6} ~ {target_chapter + 9} 章",
                "direct_reaction": f"隐忍多年的护山大阵与沉睡老祖被全面激活，区域地缘平衡彻底崩解，原有的地界归属被强行重写；",
                "involved_factions": ["所有核心阵营"],
                "tension_delta": 45,
                "causal_statement": f"最终因果连锁引爆全域决战，主角坐收渔翁之利夺取终极造化，一举确立自身在地缘各方眼中的独立无上地位。"
            }
        ]

    sim_id = f"sim_{uuid.uuid4().hex[:10]}"
    now = datetime.now().isoformat()

    async with get_db() as db:
        db.row_factory = aiosqlite.Row
        await db.execute("""
            INSERT INTO geopolitical_simulations (id, novel_id, shock_event, target_chapter, simulation_waves, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (sim_id, str(novel_id), shock_event, target_chapter, json.dumps(waves, ensure_ascii=False), now))
        await db.commit()

    return {
        "simulation_id": sim_id,
        "novel_id": str(novel_id),
        "shock_event": shock_event,
        "shock_analysis": shock_analysis,
        "target_chapter": target_chapter,
        "waves": waves
    }


async def adopt_simulation_wave(
    novel_id: str,
    simulation_id: str,
    wave_index: int,
    target_chapter: int
) -> Dict[str, Any]:
    """一键采纳推演波次结果，回写章节三层细纲计划与调整各阵营地缘紧张度"""
    await init_faction_geopolitics_tables()

    async with get_db() as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT simulation_waves, shock_event FROM geopolitical_simulations WHERE id = ?",
            (simulation_id,)
        )
        row = await cursor.fetchone()
        if not row:
            raise ValueError(f"未找到该地缘推演记录: {simulation_id}")

        waves = json.loads(row["simulation_waves"])
        selected_wave = next((w for w in waves if w["wave_index"] == wave_index), None)
        if not selected_wave:
            raise ValueError(f"推演记录中不存在波次: {wave_index}")

        # 1. 标记采纳
        await db.execute(
            "UPDATE geopolitical_simulations SET adopted_wave = ? WHERE id = ?",
            (wave_index, simulation_id)
        )

        # 2. 写入三层章节细纲（若存在该小说的大纲记录）
        causal_stmt = selected_wave.get("causal_statement", "")
        wave_title = selected_wave.get("wave_title", "")
        tension_delta = selected_wave.get("tension_delta", 15)

        cursor = await db.execute(
            "SELECT plan_data FROM three_tier_outlines WHERE novel_id = ?",
            (str(novel_id),)
        )
        outline_row = await cursor.fetchone()
        updated_outline = False

        if outline_row and outline_row["plan_data"]:
            try:
                plan_data = json.loads(outline_row["plan_data"])
                # 寻找目标章节并注入因果句与地缘冲突
                for vol in plan_data.get("volumes", []):
                    for chunk in vol.get("chunks", []):
                        for chap in chunk.get("chapters", []):
                            if chap.get("chapterIndex") == target_chapter:
                                chap["confrontation"] = f"【地缘政治冲击】{wave_title}：{causal_stmt}"
                                chap["causalStatement"] = causal_stmt
                                updated_outline = True
                                break
                if updated_outline:
                    await db.execute(
                        "UPDATE three_tier_outlines SET plan_data = ?, updated_at = ? WHERE novel_id = ?",
                        (json.dumps(plan_data, ensure_ascii=False), datetime.now().isoformat(), str(novel_id))
                    )
            except Exception as e:
                logger.warning(f"回写三层细纲失败，平滑降级: {e}")

        # 3. 联动伏笔池，建立地缘暗线伏笔
        foreshadow_id = f"fs_geo_{uuid.uuid4().hex[:8]}"
        now = datetime.now().isoformat()
        try:
            cursor_f = await db.execute("""
                INSERT INTO foreshadowings (novel_id, title, description, created_chapter, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'active', ?, ?)
            """, (
                str(novel_id),
                f"【地缘暗线】{wave_title}",
                f"由事件引发的地缘博弈连锁：{causal_stmt}",
                target_chapter,
                now,
                now
            ))
            if cursor_f.lastrowid:
                foreshadow_id = str(cursor_f.lastrowid)
        except Exception as e:
            logger.debug("记录伏笔时平滑降级: %s", e)

        # 4. 调整相关势力的紧张度火药桶指数
        await db.execute(
            "UPDATE faction_relations SET tension_level = MIN(100, tension_level + ?) WHERE novel_id = ?",
            (tension_delta, str(novel_id))
        )

        await db.commit()

    return {
        "success": True,
        "novel_id": str(novel_id),
        "simulation_id": simulation_id,
        "adopted_wave": wave_index,
        "wave_title": wave_title,
        "causal_statement": causal_stmt,
        "updated_outline": updated_outline,
        "foreshadow_id": foreshadow_id,
        "tension_boost": tension_delta
    }
