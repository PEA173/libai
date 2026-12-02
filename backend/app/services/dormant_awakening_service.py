"""
dormant_awakening_service.py
百万字伏笔暗线长跨度休眠与唤醒雷达引擎 (Dormant Plot Thread Awakening Radar)
解决深水区差距 10：
1. 全书伏笔生命周期与休眠健康度雷达（正常休眠 / 急需微震 / 深度昏迷 / 黄金回收窗口）；
2. 3 种商业级微震唤醒切入方案（茶肆传闻流言 / 异象微弱共鸣 / 旧物故人偶遇）；
3. 一键采纳微震因果句回写章节细纲，杜绝长线伏笔断档与读者遗忘。
"""

import json
import logging
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional
from contextlib import asynccontextmanager
import aiosqlite

from app.core.paths import DATABASE_PATH
from app.core.llm_helper import call_llm

logger = logging.getLogger(__name__)


@asynccontextmanager
async def get_db():
    async with aiosqlite.connect(str(DATABASE_PATH), timeout=30.0) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA journal_mode = WAL;")
        await db.execute("PRAGMA busy_timeout = 30000;")
        yield db


async def init_dormant_awakening_tables():
    """初始化伏笔微震唤醒相关数据表"""
    async with get_db() as db:
        db.row_factory = aiosqlite.Row
        await db.execute("""
            CREATE TABLE IF NOT EXISTS foreshadow_awakenings (
                id TEXT PRIMARY KEY,
                foreshadow_id TEXT NOT NULL,
                novel_id TEXT NOT NULL,
                chapter_no INTEGER NOT NULL,
                awakening_type TEXT NOT NULL,
                awakening_beat TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        await db.commit()


async def scan_dormant_threads(
    novel_id: str,
    current_chapter_no: int = 1
) -> Dict[str, Any]:
    """扫描全书伏笔池，建立休眠与唤醒健康雷达"""
    await init_dormant_awakening_tables()

    async with get_db() as db:
        db.row_factory = aiosqlite.Row

        # 读取全书活跃伏笔
        cursor = await db.execute("""
            CREATE TABLE IF NOT EXISTS foreshadowings (
                id TEXT PRIMARY KEY,
                novel_id TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                created_chapter INTEGER DEFAULT 1,
                target_chapter INTEGER DEFAULT NULL,
                resolved_chapter INTEGER DEFAULT NULL,
                status TEXT DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        cursor = await db.execute(
            "SELECT * FROM foreshadowings WHERE novel_id = ? AND status = 'active' ORDER BY created_chapter ASC",
            (str(novel_id),)
        )
        rows = await cursor.fetchall()
        f_list = [dict(r) for r in rows]

        # 若当前伏笔池较少，智能初始化一组经典的百万字长线伏笔
        if len(f_list) < 3:
            now = datetime.now().isoformat()
            seeds = [
                ("身世血玉佩内部的残缺帝纹", "主角幼年佩戴的半块血玉，在第3章被神秘老道赞叹，实为上界神朝嫡系遗孤铁证", 3, 120),
                ("玄铁古戒内沉睡的剑灵异动", "第10章黑市偶然淘得的锈蚀古戒，偶有微弱剑意波动，内藏剑仙残魂", 10, 80),
                ("魔道少主袖口沾染的青云宗密印", "第18章激战斩杀魔修时，在其袖袍内侧搜出的青云内门长老私章", 18, 65),
                ("北疆绝灵死海下沉睡的十万龙魂", "古卷记载的荒古传说，传言每逢血月死海将现天地异象", 25, 150)
            ]
            for title, desc, cr_ch, tg_ch in seeds:
                f_id = f"fs_seed_{uuid.uuid4().hex[:8]}"
                await db.execute("""
                    INSERT INTO foreshadowings (id, novel_id, title, description, created_chapter, target_chapter, status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?)
                """, (f_id, str(novel_id), title, desc, cr_ch, tg_ch, now, now))
                f_list.append({
                    "id": f_id, "novel_id": str(novel_id), "title": title, "description": desc,
                    "created_chapter": cr_ch, "target_chapter": tg_ch, "status": "active"
                })
            await db.commit()

        # 读取每个伏笔的最近一次唤醒记录
        cursor = await db.execute(
            "SELECT foreshadow_id, MAX(chapter_no) as last_ch, COUNT(*) as cnt FROM foreshadow_awakenings WHERE novel_id = ? GROUP BY foreshadow_id",
            (str(novel_id),)
        )
        awakening_map = {r["foreshadow_id"]: {"last_ch": r["last_ch"], "count": r["cnt"]} for r in await cursor.fetchall()}

    # 评估每个伏笔的休眠状态
    radar_items = []
    due_count = 0
    coma_count = 0
    harvest_count = 0

    for f in f_list:
        f_id = f["id"]
        cr_ch = f.get("created_chapter", 1) or 1
        tg_ch = f.get("target_chapter") or (cr_ch + 50)
        aw_info = awakening_map.get(f_id, {"last_ch": cr_ch, "count": 0})
        last_active_ch = aw_info["last_ch"]
        awakened_times = aw_info["count"]

        # 休眠跨度
        dormant_span = max(0, current_chapter_no - last_active_ch)
        distance_to_target = max(0, tg_ch - current_chapter_no)

        # 状态判定
        if distance_to_target <= 5:
            health_status = "HARVEST_WINDOW"  # 黄金回收期
            status_desc = f"临近预定回收第 {tg_ch} 章（仅剩 {distance_to_target} 章），进入黄金收网窗口！"
            harvest_count += 1
        elif dormant_span >= 40:
            health_status = "DEEP_COMA"  # 深度昏迷
            status_desc = f"已静止长达 {dormant_span} 章未曾提及，读者遗忘率极高，濒临死坑风险！"
            coma_count += 1
        elif dormant_span >= 20:
            health_status = "AWAKENING_DUE"  # 急需微震唤醒
            status_desc = f"已休眠 {dormant_span} 章，符合网文每隔20~30章微震唤醒法则，需埋设隐秘呼应。"
            due_count += 1
        else:
            health_status = "HEALTHY_SLEEP"  # 正常潜伏
            status_desc = f"正常潜伏期（休眠 {dormant_span} 章），神秘感维持良好。"

        radar_items.append({
            "id": f_id,
            "title": f["title"],
            "description": f.get("description", ""),
            "created_chapter": cr_ch,
            "target_chapter": tg_ch,
            "last_active_chapter": last_active_ch,
            "dormant_span": dormant_span,
            "distance_to_target": distance_to_target,
            "awakened_times": awakened_times,
            "health_status": health_status,
            "status_desc": status_desc
        })

    # 按紧急程度排序：HARVEST_WINDOW > DEEP_COMA > AWAKENING_DUE > HEALTHY_SLEEP
    order_map = {"HARVEST_WINDOW": 0, "DEEP_COMA": 1, "AWAKENING_DUE": 2, "HEALTHY_SLEEP": 3}
    radar_items.sort(key=lambda x: (order_map.get(x["health_status"], 4), -x["dormant_span"]))

    # 计算整体雷达健康分 (0~100)
    total = max(len(radar_items), 1)
    health_score = max(0, 100 - (coma_count * 25 + due_count * 10))

    return {
        "novel_id": str(novel_id),
        "current_chapter_no": current_chapter_no,
        "total_active_foreshadowings": len(radar_items),
        "health_score": health_score,
        "due_count": due_count,
        "coma_count": coma_count,
        "harvest_count": harvest_count,
        "threads": radar_items
    }


async def generate_micro_awakening(
    foreshadow_id: str,
    novel_id: str,
    current_chapter_no: int = 1
) -> Dict[str, Any]:
    """为指定休眠伏笔生成 3 种商业网文级微震唤醒方案"""
    await init_dormant_awakening_tables()

    async with get_db() as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM foreshadowings WHERE id = ?", (foreshadow_id,))
        f_row = await cursor.fetchone()
        if not f_row:
            raise ValueError(f"未找到该伏笔: {foreshadow_id}")
        f_data = dict(f_row)

    system_prompt = (
        "你是一位深谙百万字超长篇网文布局（如《诡秘之主》《宿命之环》《凡人修仙传》）的白金级小说架构师。\n"
        "面对一个长跨度休眠伏笔，必须提供【3种精巧隐蔽的微震唤醒情节点 (Micro-Awakening Beats)】。\n"
        "微震原则是：绝不提前剧透底牌或强行推进回收，而是在当前章节通过侧面细节、流言或旧物感应，轻轻挑动读者神经，唤醒记忆！\n\n"
        "请严格输出合法 JSON 格式：\n"
        "{\n"
        '  "awakening_options": [\n'
        "    {\n"
        '      "awakening_type": "传闻流言",\n'
        '      "title": "方式一：酒肆/坊市散修的神秘轶事流言",\n'
        '      "detail": "设计思路阐释",\n'
        '      "chapter_beat": "章节因果句：主角在[某处场景]，偶然听闻[流言细节]，暗自联想到[伏笔物证]，心生戒备"\n'
        "    },\n"
        "    {\n"
        '      "awakening_type": "异象共鸣",\n'
        '      "title": "方式二：外物刺激下的短促共鸣/异动",\n'
        '      "detail": "设计思路阐释",\n'
        '      "chapter_beat": "章节因果句：因为[外部环境触发]，导致主角随身携带的[伏笔之物]出现[细微异象]，旋即恢复平静，埋下疑云"\n'
        "    },\n"
        "    {\n"
        '      "awakening_type": "故人旧部",\n'
        '      "title": "方式三：偶遇旁系故人或同宗信物痕迹",\n'
        '      "detail": "设计思路阐释",\n'
        '      "chapter_beat": "章节因果句：主角偶遇[看似不起眼的过路配角]，对方言谈举止间暴露出[与伏笔高度关联的特殊黑话/图腾]，引发主角警觉"\n'
        "    }\n"
        "  ]\n"
        "}"
    )

    user_prompt = (
        f"【休眠伏笔标题】: {f_data['title']}\n"
        f"【伏笔背景描述】: {f_data['description']}\n"
        f"【最初埋设章节】: 第 {f_data.get('created_chapter', 1)} 章\n"
        f"【预定揭晓章节】: 第 {f_data.get('target_chapter', 80)} 章\n"
        f"【当前写作章节】: 第 {current_chapter_no} 章\n\n"
        "请为当前章节推演 3 种极具网文爽点与期待感的微震唤醒方案！"
    )

    options = []
    try:
        response = await call_llm(
            prompt=user_prompt,
            system_prompt=system_prompt,
            temperature=0.75,
            max_tokens=1800
        )
        cleaned = response.strip()
        if "```json" in cleaned:
            cleaned = cleaned.split("```json")[1].split("```")[0].strip()
        elif "```" in cleaned:
            cleaned = cleaned.split("```")[1].split("```")[0].strip()
        parsed = json.loads(cleaned)
        options = parsed.get("awakening_options", [])
    except Exception as e:
        logger.warning(f"微震唤醒 LLM 降级，采用启发式方案: {e}")
        options = [
            {
                "awakening_type": "传闻流言",
                "title": "方式一：酒肆/坊市散修的神秘轶事流言",
                "detail": "借路人闲谈提及该伏笔背后的宗门或古地传闻，让读者脑中电光一闪，回忆起早期埋设的线索。",
                "chapter_beat": f"主角在第 {current_chapter_no} 章路经茶坊时，偶然听闻外洲散修谈及【{f_data['title']}】的秘闻，暗扣此前伏笔。"
            },
            {
                "awakening_type": "异象共鸣",
                "title": "方式二：外物刺激下的短促共鸣异动",
                "detail": "主角与特定环境（如雷雨、禁制、杀气）接触时，伏笔旧物闪烁微光发热，随后归于沉寂，强化期待感。",
                "chapter_beat": f"主角运转功法时，储物袋中的【{f_data['title']}】突兀泛起一丝温热共鸣，预示着其核心因果正逐步靠近。"
            },
            {
                "awakening_type": "故人旧部",
                "title": "方式三：偶遇旁系故人或同宗信物痕迹",
                "detail": "通过一名边缘配角的服饰暗纹或口头禅，侧面折射出伏笔背后的庞大势力阴影。",
                "chapter_beat": f"第 {current_chapter_no} 章遭遇的黑市商人无意中出示了带有相同印记的玉符，主角顺藤摸瓜锁定新的情报脉络。"
            }
        ]

    return {
        "foreshadow": f_data,
        "current_chapter_no": current_chapter_no,
        "options": options
    }


async def adopt_awakening_beat(
    foreshadow_id: str,
    novel_id: str,
    chapter_no: int,
    awakening_beat: str,
    awakening_type: str = "微震唤醒"
) -> Dict[str, Any]:
    """一键采纳微震唤醒方案，记录唤醒日志并自动写回三层章节细纲"""
    await init_dormant_awakening_tables()

    aw_id = f"aw_{uuid.uuid4().hex[:8]}"
    now = datetime.now().isoformat()

    async with get_db() as db:
        db.row_factory = aiosqlite.Row

        # 1. 记录唤醒历史
        await db.execute("""
            INSERT INTO foreshadow_awakenings (id, foreshadow_id, novel_id, chapter_no, awakening_type, awakening_beat, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (aw_id, foreshadow_id, str(novel_id), chapter_no, awakening_type, awakening_beat, now))

        # 2. 回写三层章节因果大纲
        cur_o = await db.execute("SELECT plan_data FROM three_tier_outlines WHERE novel_id = ?", (str(novel_id),))
        row = await cur_o.fetchone()
        updated_outline = False

        if row and row["plan_data"]:
            try:
                plan_data = json.loads(row["plan_data"])
                for vol in plan_data.get("volumes", []):
                    for chunk in vol.get("chunks", []):
                        for chap in chunk.get("chapters", []):
                            if chap.get("chapterIndex") == chapter_no:
                                chap["confrontation"] = f"【伏笔微震唤醒】{chap.get('confrontation', '')}"
                                chap["causalStatement"] = f"{chap.get('causalStatement', '')}（伏笔暗线呼应：{awakening_beat}）"
                                updated_outline = True
                                break
                if updated_outline:
                    await db.execute("""
                        UPDATE three_tier_outlines SET plan_data = ?, updated_at = ? WHERE novel_id = ?
                    """, (json.dumps(plan_data, ensure_ascii=False), now, str(novel_id)))
            except Exception as e:
                logger.warning(f"回写三层细纲异常，平滑降级: {e}")

        await db.commit()

    return {
        "success": True,
        "awakening_id": aw_id,
        "foreshadow_id": foreshadow_id,
        "chapter_no": chapter_no,
        "updated_outline": updated_outline,
        "awakening_beat": awakening_beat,
        "message": f"成功采纳【{awakening_type}】，伏笔休眠状态已重置，章节细纲已同步更新！"
    }
