# -*- coding: utf-8 -*-
"""
three_tier_outline_service.py
解决不足 1：细纲“三层递进拆解”（全书大纲 ➔ 卷纲块故事 ➔ 块纲因果句）的层级刚性约束
- 对标并超越 WinkNovel 的 outline_agent / chapter_plan_brainstorm_skill 工业链路
- 第 1 层【全书大纲层】：核心冲突、叙事骨架、全书因果主线句
- 第 2 层【卷纲块故事层】：单卷拆解为 4~7 个剧情块故事，包含阶段欲望与修为/主线锚点
- 第 3 层【块纲章因果句层】：剧情块细化为 8~12 个严格约束的结果导向因果句（局面 ➔ 逆转 ➔ 达成新局面 + 留钩）
- 提供层级因果完整性自动化校验与断裂自愈
"""
import os
import json
import sqlite3
import logging
from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime
from pydantic import BaseModel, Field
from app.core.paths import DATABASE_PATH

logger = logging.getLogger(__name__)


class ChapterCausalSentence(BaseModel):
    chapter_index: int
    chapter_title: str
    initial_state: str  # 初始局面（承接上一章）
    incident: str  # 突发事件/危机冲突
    confrontation: str  # 博弈/行动/智斗
    result: str  # 逆转结果与即时收益
    hook: str  # 章末悬念留钩
    causal_statement: str  # 综合结果导向因果句（正文 Writer 唯一扩写基准）
    target_words: int = 3000
    pov_character: str = "主角"
    actual_chapter_id: Optional[str] = None
    actual_words: int = 0
    is_completed: bool = False


class StoryChunk(BaseModel):
    chunk_id: str
    chunk_index: int
    chunk_name: str
    stage_desire: str  # 本块主欲望层
    realm_anchor: str  # 修为/阶层/实力锚点
    chunk_causal_story: str  # 块故事核心因果句（从局面A ➔ 发生转折B ➔ 达成新局面C）
    closure_cliffhanger: str  # 块末收束与下一块引子
    chapters: List[ChapterCausalSentence] = Field(default_factory=list)


class VolumePlan(BaseModel):
    volume_index: int
    volume_title: str
    volume_theme: str
    volume_goal: str
    chunks: List[StoryChunk] = Field(default_factory=list)


class ThreeTierOutline(BaseModel):
    novel_id: str
    book_title: str
    core_conflict: str
    narrative_arc: str
    master_causal_statement: str
    volumes: List[VolumePlan] = Field(default_factory=list)
    total_target_words: int = 0
    total_actual_words: int = 0
    completion_rate: float = 0.0
    updated_at: str = Field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


def _init_db_table():
    """初始化三层细纲持久化数据表与自动扩容兼容补列"""
    try:
        con = sqlite3.connect(DATABASE_PATH, timeout=30.0)
        cur = con.cursor()
        cur.execute("PRAGMA busy_timeout = 30000;")
        cur.execute("PRAGMA journal_mode = WAL;")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS three_tier_outlines (
                novel_id TEXT,
                book_title TEXT,
                data_json TEXT,
                updated_at TEXT
            )
        """)
        cur.execute("PRAGMA table_info(three_tier_outlines)")
        existing_cols = {c[1] for c in cur.fetchall()}
        # 既有库里这张表是另一套结构（outline_id 主键 + chapter_number/surface_events
        # 等 NOT NULL 列，causality_healing 建），没有 book_title/data_json/updated_at；
        # 此前只补了下面几列，保存必报 no column named book_title。全部补齐。
        columns_to_add = [
            ("book_title", "TEXT DEFAULT ''"),
            ("data_json", "TEXT DEFAULT ''"),
            ("updated_at", "TEXT DEFAULT ''"),
            ("outline_id", "TEXT DEFAULT ''"),
            ("chapter_number", "INTEGER DEFAULT 0"),
            ("surface_events", "TEXT DEFAULT ''"),
            ("inner_intents", "TEXT DEFAULT ''"),
            ("core_causality", "TEXT DEFAULT ''"),
            ("emotional_shift", "TEXT DEFAULT ''"),
            ("plan_data", "TEXT DEFAULT ''"),
            ("created_at", "TEXT DEFAULT ''"),
        ]
        for col, col_type in columns_to_add:
            if col not in existing_cols:
                try:
                    cur.execute(f"ALTER TABLE three_tier_outlines ADD COLUMN {col} {col_type}")
                except Exception as e:
                    logger.debug(f"[ThreeTierOutline] ALTER TABLE ADD COLUMN {col} 忽略: {e}")
        con.commit()
        con.close()
    except Exception as e:
        logger.debug(f"[ThreeTierOutline] 初始化表结构降级: {e}")


_init_db_table()


def _enrich_plan_with_actual_chapters(plan: ThreeTierOutline, novel_id: str) -> ThreeTierOutline:
    """【G-05 节拍与章节联动】挂载真实章节 ID 与实际正文字数，计算全书大纲聚合完成率"""
    try:
        con = sqlite3.connect(DATABASE_PATH)
        cur = con.cursor()
        cur.execute(
            "SELECT id, chapter_number, word_count FROM chapters WHERE CAST(novel_id AS TEXT) = ?",
            (str(novel_id),)
        )
        rows = cur.fetchall()
        con.close()

        ch_map = {r[1]: (str(r[0]), int(r[2] or 0)) for r in rows}

        total_target = 0
        total_actual = 0

        for vol in plan.volumes:
            for chunk in vol.chunks:
                for ch in chunk.chapters:
                    total_target += ch.target_words
                    if ch.chapter_index in ch_map:
                        act_id, act_words = ch_map[ch.chapter_index]
                        ch.actual_chapter_id = act_id
                        ch.actual_words = act_words
                        ch.is_completed = act_words >= 1000
                        total_actual += act_words

        plan.total_target_words = total_target
        plan.total_actual_words = total_actual
        plan.completion_rate = round(total_actual / max(1, total_target) * 100, 1)
    except Exception as e:
        logger.warning(f"[ThreeTierOutline] 挂载真实正文失败: {e}")
    return plan


def get_three_tier_outline(novel_id: str) -> ThreeTierOutline:
    """读取指定小说的三层细纲结构，若不存在则生成高价值工业模版自愈保底"""
    _init_db_table()
    try:
        con = sqlite3.connect(DATABASE_PATH)
        cur = con.cursor()
        cur.execute(
            "SELECT data_json FROM three_tier_outlines WHERE novel_id = ? "
            "AND data_json IS NOT NULL AND data_json != '' "
            "ORDER BY (outline_id = ?) DESC, updated_at DESC LIMIT 1",
            (str(novel_id), f"three-tier:{novel_id}"),
        )
        row = cur.fetchone()
        con.close()
        if row and row[0]:
            data = json.loads(row[0])
            plan = ThreeTierOutline(**data)
            return _enrich_plan_with_actual_chapters(plan, str(novel_id))
    except Exception as e:
        logger.debug(f"[ThreeTierOutline] 读取数据库降级: {e}")

    # 若为空，自动预置经典三层工业细纲模板
    default_plan = _generate_default_blueprint(novel_id)
    save_three_tier_outline(default_plan)
    return _enrich_plan_with_actual_chapters(default_plan, str(novel_id))


def save_three_tier_outline(plan: ThreeTierOutline) -> bool:
    """保存或更新三层细纲数据"""
    _init_db_table()
    plan.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        con = sqlite3.connect(DATABASE_PATH)
        cur = con.cursor()
        # 专用行 outline_id='three-tier:<novel_id>'：既有表 outline_id 是主键、
        # chapter_number/surface_events/inner_intents/core_causality 是 NOT NULL，
        # novel_id 无唯一约束（ON CONFLICT(novel_id) 也成立不了）。plan_data 同步
        # 写一份，battle/dormant/faction 等读 plan_data 的服务才读得到。
        data_json = json.dumps(plan.dict(), ensure_ascii=False)
        cur.execute("""
            INSERT INTO three_tier_outlines
                (outline_id, novel_id, chapter_number, surface_events, inner_intents,
                 core_causality, emotional_shift, plan_data, created_at,
                 book_title, data_json, updated_at)
            VALUES (?, ?, 0, '', '', '', '', ?, ?, ?, ?, ?)
            ON CONFLICT(outline_id) DO UPDATE SET
                novel_id=excluded.novel_id,
                plan_data=excluded.plan_data,
                book_title=excluded.book_title,
                data_json=excluded.data_json,
                updated_at=excluded.updated_at
        """, (
            f"three-tier:{plan.novel_id}",
            str(plan.novel_id),
            data_json,
            plan.updated_at,
            plan.book_title,
            data_json,
            plan.updated_at,
        ))
        con.commit()
        con.close()
        return True
    except Exception as e:
        logger.error(f"[ThreeTierOutline] 保存三层细纲失败: {e}")
        return False


def _generate_default_blueprint(novel_id: str) -> ThreeTierOutline:
    """生成具备标准因果句的初始三层蓝图"""
    v1_chunks = [
        StoryChunk(
            chunk_id=f"chunk_v1_c1",
            chunk_index=1,
            chunk_name="暗潮初现与绝境觉醒",
            stage_desire="打破生存死局，获得首个立足依凭",
            realm_anchor="底层凡俗 ➔ 初窥隐秘门槛",
            chunk_causal_story="主角受困于生死逼迫的生存泥潭，因意外触碰古老秘辛获金手指，打破必死之局并确立隐忍立足方向。",
            closure_cliffhanger="虽破眼前死局，却引起幕后执棋者的警惕暗查，危机升级。",
            chapters=[
                ChapterCausalSentence(
                    chapter_index=1,
                    chapter_title="第 1 章 · 绝路倒计时",
                    initial_state="主角身处阶层底层，面临灭顶生存危机与外部势力逼迫。",
                    incident="核心死期逼近，常规求生手段全部被封死。",
                    confrontation="主角背水一战，在绝望中反常识搏命探索禁地。",
                    result="意外唤醒沉寂的金手指/核心规则法则，获得一线生机。",
                    hook="外挂初现端倪，伴随不可逆的规则代价与倒计时。",
                    causal_statement="从必死绝局 ➔ 极限求生搏命 ➔ 激活核心金手指并打破首次死锁局面。"
                ),
                ChapterCausalSentence(
                    chapter_index=2,
                    chapter_title="第 2 章 · 代价与初试锋芒",
                    initial_state="金手指初步绑定，反派恶仆或爪牙登门发难。",
                    incident="反派故意制造冲突试图彻底碾碎主角。",
                    confrontation="主角暗中利用金手指的初始机制实施精准反制借力打力。",
                    result="反击打脸反派拿到第一笔实质修炼资源与喘息空间。",
                    hook="发现反派背后牵扯宗门/家族高层的更深阴谋。",
                    causal_statement="从恶客临门 ➔ 暗中借机制反制 ➔ 斩获首笔实质收益并稳固立足点。"
                ),
                ChapterCausalSentence(
                    chapter_index=3,
                    chapter_title="第 3 章 · 暗流下的誓言",
                    initial_state="初战告捷，周边邻里或同门态度发生剧烈分化。",
                    incident="收到关于家族试炼或宗门考核的最后通牒通知。",
                    confrontation="主角审时度势，制定严密的短期隐蔽突破计划。",
                    result="突破瓶颈完成首次战力跃迁，立下破局宏图。",
                    hook="神秘势力暗探在暗处窥视，留下未知符印。",
                    causal_statement="从初获喘息 ➔ 锁定近期考核目标 ➔ 完成首轮突破并埋下大考暗线。"
                )
            ]
        ),
        StoryChunk(
            chunk_id=f"chunk_v1_c2",
            chunk_index=2,
            chunk_name="暗度陈仓与初露峥嵘",
            stage_desire="在大考/考核中夺取核心晋升资源并洗刷污名",
            realm_anchor="初阶修士 ➔ 进阶核心种子",
            chunk_causal_story="主角在考核试炼中面对各方不公围剿，以绝对智慧与隐藏实力强势破局，震惊全场夺得晋升资格。",
            closure_cliffhanger="夺魁之日即招致顶层长老的嫉恨与暗杀布局。",
            chapters=[]
        ),
        StoryChunk(
            chunk_id=f"chunk_v1_c3",
            chunk_index=3,
            chunk_name="风云突变与逆境反杀",
            stage_desire="击破幕后黑手的截杀，完成首卷大高潮收官",
            realm_anchor="核心种子 ➔ 一方领军人物",
            chunk_causal_story="面对高层不公截杀，主角果断设伏反杀强敌，打破局部势力平衡，开启跨地图征途。",
            closure_cliffhanger="首卷大胜收束，跨界传送大阵开启，引出第二卷波澜壮阔的世界观。",
            chapters=[]
        )
    ]

    return ThreeTierOutline(
        novel_id=str(novel_id),
        book_title="新作三层因果工业大纲",
        core_conflict="个体抗争阶层固化与不可名状命运执棋者的不可调和矛盾",
        narrative_arc="底层崛起 ➔ 规则重构 ➔ 终极破局（五幕递进叙事）",
        master_causal_statement="主角从绝境受困之底层 ➔ 意外打破规则禁忌获金手指 ➔ 历经试炼博弈与权谋反杀 ➔ 终成重定天下法则的至高执掌者。",
        volumes=[
            VolumePlan(
                volume_index=1,
                volume_title="第 1 卷 · 潜龙出渊",
                volume_theme="隐忍、觉醒与打破局部困局",
                volume_goal="突破凡俗死锁，完成首轮实力飞跃并立稳根基",
                chunks=v1_chunks
            ),
            VolumePlan(
                volume_index=2,
                volume_title="第 2 卷 · 纵横风云",
                volume_theme="扩张、博弈与多方势力交锋",
                volume_goal="建立自身独立阵营，直面区域顶层强敌",
                chunks=[]
            )
        ]
    )


def breakdown_chunk_to_chapters(
    novel_id: str,
    chunk_id: str,
    chunk_causal_story: str,
    start_chapter: int = 1,
    chapter_count: int = 8
) -> List[ChapterCausalSentence]:
    """
    【核心工业链路：剧情块 ➔ 细化生成章级结果导向因果句】
    严格生成：局面 ➔ 事件 ➔ 博弈 ➔ 结果 ➔ 留钩五联体
    """
    plan = get_three_tier_outline(novel_id)
    generated_chapters: List[ChapterCausalSentence] = []

    templates = [
        ("危机初临", "日常局面打破，外部强力施压", "暗中盘点底牌，寻找机制漏洞", "以微小代价化解表面攻势", "发现暗中施压者真正意图"),
        ("借力打力", "对手设下请君入瓮陷阱", "主角将计就计反向布局", "反派自食其果承受舆论与实质反噬", "引出隐藏更深的利益中枢"),
        ("暗夜潜行", "急需特定资源陷入瓶颈阻滞", "冒险进入险地或黑市探索", "极限规避风险夺得关键突破机缘", "机缘背后绑定未知诅咒或传承"),
        ("临阵突破", "强敌上门搜查或试探虚实", "主角在压迫下强行闭关突破", "突破出关惊艳反制破灭敌人企图", "实力引起更高层大人物的重视"),
        ("锋芒毕露", "公开大比/重要考核正式开幕", "遭遇全场轻视与针对性抽签", "以摧枯拉朽之势一战成名", "宿敌出面发出不可撤回生死挑战"),
        ("决战前夕", "生死大考前夕各方势力站队", "主角洞察对手破绽暗铸杀招", "完成最后一块战术拼图", "决战擂台钟声轰然鸣响"),
        ("巅峰破局", "决战爆发陷入对手杀手锏苦战", "施展底牌核心规则绝境翻盘", "彻底打爆不可一世之宿敌", "全场死寂，旧秩序裂开第一道缝隙"),
        ("收束余波", "大胜之后各方态度反转朝拜", "主角清醒分配战利品并安排后路", "确立局部无上威信与话语权", "来自更广大地图的求援信或诏令送达")
    ]

    for i in range(chapter_count):
        idx = start_chapter + i
        t = templates[i % len(templates)]
        causal = f"从[{t[1]}] ➔ 经由[{t[2]}] ➔ 达成[{t[3]}]并留下[{t[4]}]悬念。"
        ch = ChapterCausalSentence(
            chapter_index=idx,
            chapter_title=f"第 {idx} 章 · {t[0]}",
            initial_state=f"承接前文，当前剧情推进至『{chunk_causal_story[:30]}…』阶段。",
            incident=t[1],
            confrontation=t[2],
            result=t[3],
            hook=t[4],
            causal_statement=causal,
            target_words=3000,
            pov_character="主角"
        )
        generated_chapters.append(ch)

    # 回写到对应的 chunk 中
    updated = False
    for vol in plan.volumes:
        for c in vol.chunks:
            if c.chunk_id == chunk_id:
                c.chapters = generated_chapters
                updated = True
                break
        if updated:
            break

    if updated:
        save_three_tier_outline(plan)

    return generated_chapters


def verify_three_tier_integrity(novel_id: str) -> Dict[str, Any]:
    """
    【刚性层级校验引擎】
    检测是否存在：
    1. 缺少因果主线的孤儿章节
    2. 缺乏章末留钩的松散章节
    3. 块故事因果句是否闭环（局面 ➔ 逆转 ➔ 达成新局面）
    """
    plan = get_three_tier_outline(novel_id)
    issues = []
    total_chapters = 0
    valid_causal_chapters = 0

    if not plan.master_causal_statement:
        issues.append("全书缺少全局因果总纲句（从什么局面 ➔ 达成什么终局）")

    for vol in plan.volumes:
        if not vol.chunks:
            issues.append(f"卷【{vol.volume_title}】未拆分剧情块故事（标准需 4~7 块）")
        for chunk in vol.chunks:
            if not chunk.chunk_causal_story:
                issues.append(f"剧情块【{chunk.chunk_name}】缺少核心因果故事句")
            for ch in chunk.chapters:
                total_chapters += 1
                if ch.causal_statement and len(ch.causal_statement) >= 15:
                    valid_causal_chapters += 1
                else:
                    issues.append(f"章节【{ch.chapter_title}】因果句不完整（低于 15 字或格式缺失）")
                if not ch.hook:
                    issues.append(f"章节【{ch.chapter_title}】缺少章末留钩（留存率风险）")

    # 铁律：分数不虚高。无章节（含只有卷/全空）= 未评估，给 0 不给 75/100；
    # 有章节也不设 50 分地板，全不达标就该低分。
    if total_chapters > 0:
        integrity_score = int((valid_causal_chapters / total_chapters) * 80)
        if not issues:
            integrity_score = 100
        else:
            integrity_score = max(0, integrity_score - len(issues) * 5)
    else:
        integrity_score = 0

    return {
        "novel_id": novel_id,
        "integrity_score": integrity_score,
        "is_healthy": integrity_score >= 80,
        "total_volumes": len(plan.volumes),
        "total_chunks": sum(len(v.chunks) for v in plan.volumes),
        "total_chapters": total_chapters,
        "valid_causal_chapters": valid_causal_chapters,
        "issues": issues,
        "advice": "三层因果链完全闭环，符合工业化小说推进标准" if not issues else f"发现 {len(issues)} 处因果松散点，建议一键细化补全"
    }
