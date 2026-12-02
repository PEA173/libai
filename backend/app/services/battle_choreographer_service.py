"""
battle_choreographer_service.py
全书高潮大决战多线战场时序交织编排仪 (Climax Multi-Track Battle Choreographer)
解决深水区差距 9：
1. 卷末与全书大决战多轨战场（主战场正面决斗、奇兵潜行破阵、后方守卫偷家、外围援军阻击）；
2. 5 大标准时间切片（前哨对峙 -> 绝境受压 -> 侧翼破局 -> 连锁引爆 -> 决胜收官）时序对齐；
3. 多线 POV 视点切换与情绪波次共振分镜汇编；
4. 一键回写章节细纲，杜绝时序错位与节奏断档。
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


async def init_battle_choreographer_tables():
    """初始化大决战多线战役相关数据表"""
    async with get_db() as db:
        db.row_factory = aiosqlite.Row
        await db.execute("""
            CREATE TABLE IF NOT EXISTS battle_campaigns (
                id TEXT PRIMARY KEY,
                novel_id TEXT NOT NULL,
                title TEXT NOT NULL,
                start_chapter INTEGER DEFAULT 1,
                end_chapter INTEGER DEFAULT 5,
                stakes TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS battle_tracks (
                id TEXT PRIMARY KEY,
                campaign_id TEXT NOT NULL,
                track_name TEXT NOT NULL,
                pov_character TEXT NOT NULL,
                track_goal TEXT NOT NULL,
                order_idx INTEGER DEFAULT 0
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS battle_slices (
                id TEXT PRIMARY KEY,
                campaign_id TEXT NOT NULL,
                slice_index INTEGER NOT NULL,
                slice_title TEXT NOT NULL,
                events_json TEXT NOT NULL DEFAULT '{}',
                assembled_plan TEXT NOT NULL DEFAULT ''
            )
        """)
        await db.commit()


async def get_or_create_campaign(
    novel_id: str,
    title: str = "青云天门总决战",
    start_chapter: int = 1,
    end_chapter: int = 5
) -> Dict[str, Any]:
    """获取或初始化大决战战役档案与多线战场轨道"""
    await init_battle_choreographer_tables()

    async with get_db() as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM battle_campaigns WHERE novel_id = ? ORDER BY created_at DESC LIMIT 1",
            (str(novel_id),)
        )
        row = await cursor.fetchone()

        if row:
            camp = dict(row)
            # 加载 tracks 与 slices
            c_id = camp["id"]
            cur_t = await db.execute("SELECT * FROM battle_tracks WHERE campaign_id = ? ORDER BY order_idx ASC", (c_id,))
            tracks = [dict(t) for t in await cur_t.fetchall()]

            cur_s = await db.execute("SELECT * FROM battle_slices WHERE campaign_id = ? ORDER BY slice_index ASC", (c_id,))
            slices = []
            for s in await cur_s.fetchall():
                s_dict = dict(s)
                s_dict["events"] = json.loads(s_dict["events_json"])
                slices.append(s_dict)

            return {
                "campaign": camp,
                "tracks": tracks,
                "slices": slices
            }

        # 首次初始化战役与 4 条标杆战场轨道
        camp_id = f"camp_{uuid.uuid4().hex[:10]}"
        now = datetime.now().isoformat()
        stakes = "宗门千万载道统存亡，百万凡人城池庇护与天道神种归属"

        await db.execute("""
            INSERT INTO battle_campaigns (id, novel_id, title, start_chapter, end_chapter, stakes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (camp_id, str(novel_id), title, start_chapter, end_chapter, stakes, now, now))

        default_tracks = [
            ("【主战场】正面决死线", "主角 · 李道玄", "正面硬撼反派巨擘，吸引全部主力火力", 1),
            ("【侧翼奇兵】阵眼破坏线", "剑道天才 · 夜离", "潜行穿越万毒瘴气，破坏天魔蚀魂大阵核心阵眼", 2),
            ("【宗门后方】守卫防偷家线", "小师妹与刑堂老祖", "死守祖祠与宗门幼苗，歼灭潜入的死士刺客", 3),
            ("【外围界河】援军阻击线", "大乾皇朝神武卫", "在跨界天门外死死拖住魔道第二波主力援军", 4)
        ]

        tracks = []
        for t_name, pov, goal, order in default_tracks:
            t_id = f"trk_{uuid.uuid4().hex[:8]}"
            await db.execute("""
                INSERT INTO battle_tracks (id, campaign_id, track_name, pov_character, track_goal, order_idx)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (t_id, camp_id, t_name, pov, goal, order))
            tracks.append({
                "id": t_id,
                "campaign_id": camp_id,
                "track_name": t_name,
                "pov_character": pov,
                "track_goal": goal,
                "order_idx": order
            })

        # 初始 5 大标准时序切片
        default_slices = [
            (1, "切片一：战火点燃 · 兵临城下", {
                "track_1": "主角屹立城头，魔道大军黑云压境，双方言语交锋引发杀意惊雷",
                "track_2": "奇兵小队隐匿身形，借助夜色摸入护山毒阵外围",
                "track_3": "后方宗门敲响九幽警钟，大阵降下结界，气氛肃杀窒息",
                "track_4": "外围斥候传讯：敌方三万铁骑已逼近断龙峡"
            }, "第 1 章：多线序幕拉开，压迫感逐级铺设，各方就位。"),
            (2, "切片二：全面交锋 · 绝境受压", {
                "track_1": "敌方大能祭出上古魔钟，主角肉身崩裂，被全面压制在护山光幕下",
                "track_2": "阵眼外围遭遇魔傀埋伏，暗卫喋血突围，陷入生死时速",
                "track_3": "内应反叛刺破内门防御，死士杀入内院，险象环生",
                "track_4": "援军阵地遭受自杀式冲击，伤亡惨重但寸步不退"
            }, "第 2 章：主战场与后方同时被逼入绝境，情绪张力绷紧到极限！"),
            (3, "切片三：侧翼奇袭 · 阵眼崩碎", {
                "track_1": "主角燃烧金丹真元拼死拖住魔尊，争取最后半柱香时间",
                "track_2": "夜离以断臂代价，将纯阳飞剑狠狠贯穿敌方核心阵眼！",
                "track_3": "刑堂老祖引爆本命法宝，全歼潜入死士，守住大后方",
                "track_4": "外围援军吹响反击号角，成功截断魔军退路"
            }, "第 3 章：奇兵线成功破局！大阵倒灌，战局天平开始剧烈倾斜！"),
            (4, "切片四：多线引爆 · 绝杀逆转", {
                "track_1": "大阵反噬致魔尊气机滞涩，主角引天劫雷霆悍然出剑，一剑断首！",
                "track_2": "残余魔修阵脚大乱，奇兵反向合围主战场",
                "track_3": "后方结界化为反击神光，漫天灵箭倾泻而下",
                "track_4": "外围大胜合围，敌军全线崩溃"
            }, "第 4 章：多线高潮在同一瞬间连锁爆发！主角绝地逆转斩杀强敌，爆爽高潮！"),
            (5, "切片五：战局终定 · 余波回响", {
                "track_1": "主角收剑立于废墟之巅，天下诸雄震动叩拜",
                "track_2": "夜离带伤归队，相视一笑，生死情谊沉淀",
                "track_3": "宗门老幼走出避难所，阳光洒满残破山河",
                "track_4": "地缘版图彻底重塑，奠定全卷霸主基调"
            }, "第 5 章：高潮收尾，情绪沉淀，埋下跨入下一卷宏大世界的金钩！")
        ]

        slices = []
        for s_idx, s_title, events, plan in default_slices:
            s_id = f"slc_{uuid.uuid4().hex[:8]}"
            await db.execute("""
                INSERT INTO battle_slices (id, campaign_id, slice_index, slice_title, events_json, assembled_plan)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (s_id, camp_id, s_idx, s_title, json.dumps(events, ensure_ascii=False), plan))
            slices.append({
                "id": s_id,
                "campaign_id": camp_id,
                "slice_index": s_idx,
                "slice_title": s_title,
                "events": events,
                "assembled_plan": plan
            })

        await db.commit()

        camp_dict = {
            "id": camp_id,
            "novel_id": str(novel_id),
            "title": title,
            "start_chapter": start_chapter,
            "end_chapter": end_chapter,
            "stakes": stakes,
            "created_at": now,
            "updated_at": now
        }
        return {
            "campaign": camp_dict,
            "tracks": tracks,
            "slices": slices
        }


async def auto_choreograph_climax(
    campaign_id: str,
    novel_id: str,
    custom_climax_brief: str = ""
) -> Dict[str, Any]:
    """通过 LLM 网关结合网文大决战模型，为多轨战场自动智能编排时序交织分镜"""
    await init_battle_choreographer_tables()

    async with get_db() as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM battle_campaigns WHERE id = ?", (campaign_id,))
        camp_row = await cur.fetchone()
        if not camp_row:
            raise ValueError(f"战役不存在: {campaign_id}")
        camp = dict(camp_row)

        cur_t = await db.execute("SELECT * FROM battle_tracks WHERE campaign_id = ? ORDER BY order_idx ASC", (campaign_id,))
        tracks = [dict(t) for t in await cur_t.fetchall()]

    tracks_desc = "\n".join([
        f"- 轨道{i+1}【{t['track_name']}】视点人物[{t['pov_character']}]，核心任务[{t['track_goal']}]"
        for i, t in enumerate(tracks)
    ])

    system_prompt = (
        "你是一位深谙网文大高潮节奏掌控的白金级小说主笔与影视分镜大师。\n"
        "请根据输入的多线战场轨道，编排【5个标准时序切片】的多线并发对抗大案。\n"
        "核心法则是：切片1引燃 ➔ 切片2压迫到极限 ➔ 切片3奇兵破局 ➔ 切片4在同一瞬间连锁引爆绝杀逆转 ➔ 切片5收官立威！\n"
        "必须确保多线时间点严格对齐，视点切换丝滑自然，具有极强的电影级分镜感与网文爆爽期待感！\n\n"
        "严格输出 JSON 格式：\n"
        "{\n"
        '  "slices": [\n'
        "    {\n"
        '      "slice_index": 1,\n'
        '      "slice_title": "切片标题",\n'
        '      "track_events": {\n'
        '        "track_1": "主战场事件",\n'
        '        "track_2": "侧翼战场事件",\n'
        '        "track_3": "后方战场事件",\n'
        '        "track_4": "外围战场事件"\n'
        '      },\n'
        '      "tension_score": 75,\n'
        '      "assembled_plan": "章节级分镜编排因果句（指导本章实际成文镜头剪辑）"\n'
        "    }\n"
        "  ]\n"
        "}"
    )

    user_prompt = (
        f"【决战战役】: {camp['title']}\n"
        f"【核心代价与筹码】: {camp['stakes']}\n"
        f"【章节跨度】: 第 {camp['start_chapter']} 章 ~ 第 {camp['end_chapter']} 章\n"
        f"【战场轨道划分】:\n{tracks_desc}\n\n"
        f"【作者补充高潮构想】: {custom_climax_brief or '要求主战局面绝境翻盘，奇兵线破阵与正面出剑形成毫厘之间的致命呼应！'}\n\n"
        "请启动大决战多线战场时序交织编排，输出 5 大切片！"
    )

    new_slices = []
    try:
        response = await call_llm(
            prompt=user_prompt,
            system_prompt=system_prompt,
            temperature=0.8,
            max_tokens=2500
        )
        cleaned = response.strip()
        if "```json" in cleaned:
            cleaned = cleaned.split("```json")[1].split("```")[0].strip()
        elif "```" in cleaned:
            cleaned = cleaned.split("```")[1].split("```")[0].strip()
        parsed = json.loads(cleaned)
        new_slices = parsed.get("slices", [])
    except Exception as e:
        logger.warning(f"大决战多线推演 LLM 降级: {e}")

    if not new_slices or len(new_slices) < 3:
        # 保底恢复预设切片
        return await get_or_create_campaign(novel_id, camp["title"], camp["start_chapter"], camp["end_chapter"])

    # 持久化更新 slices
    async with get_db() as db:
        await db.execute("DELETE FROM battle_slices WHERE campaign_id = ?", (campaign_id,))
        saved_slices = []
        for s in new_slices:
            s_id = f"slc_{uuid.uuid4().hex[:8]}"
            idx = s.get("slice_index", 1)
            title = s.get("slice_title", f"切片 {idx}")
            events = s.get("track_events", {})
            plan = s.get("assembled_plan", "")

            await db.execute("""
                INSERT INTO battle_slices (id, campaign_id, slice_index, slice_title, events_json, assembled_plan)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (s_id, campaign_id, idx, title, json.dumps(events, ensure_ascii=False), plan))

            saved_slices.append({
                "id": s_id,
                "campaign_id": campaign_id,
                "slice_index": idx,
                "slice_title": title,
                "events": events,
                "assembled_plan": plan
            })
        await db.commit()

    return {
        "campaign": camp,
        "tracks": tracks,
        "slices": saved_slices
    }


async def apply_battle_to_outline(
    campaign_id: str,
    novel_id: str
) -> Dict[str, Any]:
    """一键将大决战多线编排的分镜因果句写回三层章节细纲计划"""
    await init_battle_choreographer_tables()

    async with get_db() as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM battle_campaigns WHERE id = ?", (campaign_id,))
        camp = await cur.fetchone()
        if not camp:
            raise ValueError(f"未找到该战役: {campaign_id}")

        cur_s = await db.execute("SELECT * FROM battle_slices WHERE campaign_id = ? ORDER BY slice_index ASC", (campaign_id,))
        slices = [dict(s) for s in await cur_s.fetchall()]

        # 读取三层大纲
        cur_o = await db.execute("SELECT plan_data FROM three_tier_outlines WHERE novel_id = ?", (str(novel_id),))
        outline_row = await cur_o.fetchone()

        updated_chapters_count = 0
        if outline_row and outline_row["plan_data"]:
            try:
                plan_data = json.loads(outline_row["plan_data"])
                start_ch = camp["start_chapter"]

                # 逐一切片映射到章节
                for s in slices:
                    target_ch_idx = start_ch + s["slice_index"] - 1
                    plan_text = s["assembled_plan"]

                    for vol in plan_data.get("volumes", []):
                        for chunk in vol.get("chunks", []):
                            for chap in chunk.get("chapters", []):
                                if chap.get("chapterIndex") == target_ch_idx:
                                    chap["confrontation"] = f"【大决战多线交织】{s['slice_title']}"
                                    chap["causalStatement"] = plan_text
                                    updated_chapters_count += 1
                                    break

                if updated_chapters_count > 0:
                    await db.execute("""
                        UPDATE three_tier_outlines SET plan_data = ?, updated_at = ? WHERE novel_id = ?
                    """, (json.dumps(plan_data, ensure_ascii=False), datetime.now().isoformat(), str(novel_id)))
                    await db.commit()
            except Exception as e:
                logger.warning(f"回写大纲异常，平滑降级: {e}")

    return {
        "success": True,
        "campaign_id": campaign_id,
        "novel_id": str(novel_id),
        "updated_chapters_count": updated_chapters_count,
        "message": f"成功将大决战 {len(slices)} 个时间切片分镜回写至第 {camp['start_chapter']}~{camp['end_chapter']} 章细纲！"
    }
