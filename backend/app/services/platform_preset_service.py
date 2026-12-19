"""
平台风格与写作准则预设服务
提供番茄爆发流、起点宗师流、晋江情绪流、飞卢极限节奏等主流网文平台预设
"""

import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional
from pydantic import BaseModel

logger = logging.getLogger(__name__)

class MicroRule(BaseModel):
    ruleName: str
    targetMetric: str
    description: str
    threshold: str

class PlatformPreset(BaseModel):
    presetId: str
    name: str
    badge: str
    targetPlatform: str
    corePhilosophy: str
    openingGoldenRule: str
    chapterPacingQuota: str
    structureBlueprint: List[str]
    microRules: List[MicroRule]
    systemPromptFragment: str

PLATFORM_PRESETS: List[PlatformPreset] = [
    PlatformPreset(
        presetId="fanqie_burst",
        name="番茄新媒体爆款流",
        badge="高在读 · 黄金三章 · 密集钩子",
        targetPlatform="番茄小说",
        corePhilosophy="极致情绪代入，爽点即时反馈，绝不给读者弃书思考的机会。",
        openingGoldenRule="第1章前500字必须抛出金手指或核心压迫危机；前3章完成一次彻底打脸反转，留存率决胜生死。",
        chapterPacingQuota="单章字数严格控制在 2000-2400 字；每 600 字安排一次微情绪反转，章末必须留强钩子（悬念/截断点）。",
        structureBlueprint=[
            "前三章：压迫极致化 ➔ 金手指觉醒 ➔ 即时打脸破局 ➔ 留下更大地图悬念",
            "前十章：首个闭环小高潮，确立主角立足点与核心收益链条",
            "中期节奏：主线目标明确，小副本3-5章速决，连环设扣"
        ],
        microRules=[
            MicroRule(
                ruleName="开篇压迫度",
                targetMetric="黄金首章压迫感",
                description="主角开局处于极度不利或急需破局境地",
                threshold="≥ 85分"
            ),
            MicroRule(
                ruleName="章末悬念留钩率",
                targetMetric="章末钩子强度",
                description="每章末尾必须提出未决悬念或突发异变",
                threshold="100%"
            ),
            MicroRule(
                ruleName="正反馈密度",
                targetMetric="爽点/收益频率",
                description="每1-2章内必须兑现一次实质性收益或地位提升",
                threshold="≤ 2章/次"
            )
        ],
        systemPromptFragment="【番茄平台写作准则】：叙事节奏极快，行文多用短句，强化主角第一人称或贴身第三人称代入感。避免冗长环境描写与大段世界观设定。每当主角遭受质疑或压迫，必须在1-2章内用扎实的底牌利落反击，章尾严格卡在情绪悬念最高点。"
    ),
    PlatformPreset(
        presetId="qidian_master",
        name="起点主站硬核升级流",
        badge="大格局 · 严密逻辑 · 世界观深度",
        targetPlatform="起点中文网",
        corePhilosophy="底层规则自洽，人物智商在线，力量体系扎实，厚积薄发成就经典。",
        openingGoldenRule="前三章立住世界观基调与主角鲜明性格；金手指机制清晰无严重逻辑漏洞，伏笔层层递进。",
        chapterPacingQuota="单章字数 3000-4000 字；重在场景铺陈与细节张力，配角拥有独立动机与生存逻辑。",
        structureBlueprint=[
            "第一卷：起势微末，展现底层生态与规则残酷，完成初始阶级跃迁",
            "第二卷：涉足更大势力圈层，利益交织与智斗博弈，铺开暗线伏笔",
            "卷末大潮：各方矛盾总爆发，世界观主线揭开一角"
        ],
        microRules=[
            MicroRule(
                ruleName="世界观自洽度",
                targetMetric="逻辑闭环率",
                description="力量升级与社会结构存在合理解释",
                threshold="≥ 90分"
            ),
            MicroRule(
                ruleName="群像智商水准",
                targetMetric="对手反制合理性",
                description="反派与竞争者具备合理博弈考量，禁止无脑降智",
                threshold="≥ 85分"
            )
        ],
        systemPromptFragment="【起点平台写作准则】：行文厚重有质感，注重环境氛围与细节刻画。力量体系升级须有清晰代价与门槛，配角非脸谱化工具人，伏笔长跨度呼应，追求情节自洽与宏大叙事感。"
    ),
    PlatformPreset(
        presetId="jinjiang_emotion",
        name="晋江细腻情感张力流",
        badge="人设极致 · 心理推拉 · 氛围感爆棚",
        targetPlatform="晋江文学城",
        corePhilosophy="人物性格即命运，核心看点在人际关系张力与细腻入微的情感碰撞。",
        openingGoldenRule="前三章必须展现主角的独特灵魂与高魅力点；核心关系双方的首次接触充满宿命感或隐秘张力。",
        chapterPacingQuota="单章字数 3000-3500 字；微表情、心理暗涌与对话潜台词为重心，重在共情与代入。",
        structureBlueprint=[
            "开篇：建立主角独特生活切片与心防壁垒",
            "中段：意外交集打破防线，试探、拉扯、误会与理解交织推进",
            "高潮：关键抉择体现角色崇高精神内核与情感升华"
        ],
        microRules=[
            MicroRule(
                ruleName="人设魅力值",
                targetMetric="主角性格立体度",
                description="性格特质鲜明，有独特的弱点与坚定信条",
                threshold="≥ 92分"
            ),
            MicroRule(
                ruleName="情感拉扯度",
                targetMetric="心理与对白潜台词",
                description="言语之间蕴含深层情感暗涌，言有尽而意无穷",
                threshold="≥ 88分"
            )
        ],
        systemPromptFragment="【晋江平台写作准则】：注重感官细节与角色心理暗涌，避免粗暴脸谱化对立。对白精炼有潜台词，注重审美与情感共鸣，情节推演以人物内在驱动力为主导。"
    ),
    PlatformPreset(
        presetId="feilu_crush",
        name="飞卢极限爽感快节奏流",
        badge="开局暴击 · 绝对碾压 · 爽点拉满",
        targetPlatform="飞卢小说",
        corePhilosophy="一刻不停的快节奏爽感，绝对主角中心，绝不受丝毫委屈。",
        openingGoldenRule="第1章开局直接激活神级特权，第2章开始全场震撼惊呼，第3章奠定无敌碾压之势。",
        chapterPacingQuota="单章字数 2000 字左右；段落极短，惊叹号密集，主角每走一步都是高光时刻。",
        structureBlueprint=[
            "首日暴走：开局神级抽奖/顿悟 ➔ 震撼全场 ➔ 势力跪求",
            "中期征服：跨图横推，所到之处众生敬畏，无敌爽感延续"
        ],
        microRules=[
            MicroRule(
                ruleName="爽感释放速率",
                targetMetric="惊叹与赞叹频率",
                description="每千字必须有路人或对手的震骇反应描写",
                threshold="≥ 2次/千字"
            )
        ],
        systemPromptFragment="【飞卢平台写作准则】：绝对爽快利落，行文短促有力。主角决策果断霸道，绝无圣母与拖泥带水，时刻保持强势碾压与全场焦点地位。"
    ),
    PlatformPreset(
        presetId="salve_freedom",
        name="自由全题材纯文学流",
        badge="叙事沉淀 · 纯粹文学 · 结构实验",
        targetPlatform="全平台通用",
        corePhilosophy="遵循文学创作本真规律，尊重故事自身的发展逻辑与生命力。",
        openingGoldenRule="以真实的生活质感或独特的叙事视角展开，不拘泥于固定套路。",
        chapterPacingQuota="单章字数根据剧情自然起伏灵活设定，注重叙事韵律感。",
        structureBlueprint=[
            "故事自发演进：由人物动机驱动事件，探求人性深度与时代映照"
        ],
        microRules=[
            MicroRule(
                ruleName="文学韵味",
                targetMetric="语言质感与独创性",
                description="避免滥用网络陈词滥调，追求文字精准与意境",
                threshold="≥ 85分"
            )
        ],
        systemPromptFragment="【纯文学自由准则】：保持独立叙事风格，注重文字张力与哲思意蕴，探寻人物深层潜意识与社会现实投影。"
    )
]

def list_platform_presets() -> List[Dict[str, Any]]:
    return [p.model_dump() for p in PLATFORM_PRESETS]

def get_platform_preset(preset_id: str) -> Optional[PlatformPreset]:
    for p in PLATFORM_PRESETS:
        if p.presetId == preset_id:
            return p
    return None

def _preset_db_path() -> Path:
    from app.core.paths import DATABASE_PATH
    return Path(DATABASE_PATH)


def _ensure_preset_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS novel_platform_presets (
               novel_id TEXT PRIMARY KEY,
               preset_id TEXT NOT NULL,
               updated_at TEXT NOT NULL
           )"""
    )


def apply_platform_preset(novel_id: str, preset_id: str) -> Optional[Dict[str, Any]]:
    """把平台预设按作品落库（此前 pass 假注入 + 前端全局 localStorage 串书）。

    无 novel_id 直接抛 ValueError——没有作品就没有「注入到哪本书」，
    不许再报已注入。返回带 novel_id/persisted 的预设 dict。
    """
    preset = get_platform_preset(preset_id)
    if not preset:
        return None
    nid = str(novel_id or "").strip()
    if not nid:
        raise ValueError("未指定作品，平台预设无处落库")
    now = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(str(_preset_db_path()))
    try:
        _ensure_preset_table(conn)
        conn.execute(
            "INSERT INTO novel_platform_presets(novel_id, preset_id, updated_at) VALUES(?,?,?) "
            "ON CONFLICT(novel_id) DO UPDATE SET preset_id=excluded.preset_id, updated_at=excluded.updated_at",
            (nid, preset.presetId, now),
        )
        conn.commit()
    finally:
        conn.close()
    out = preset.model_dump()
    out.update({"novel_id": nid, "persisted": True, "updated_at": now})
    return out


def get_active_platform_preset(novel_id: str) -> Optional[Dict[str, Any]]:
    """读某本书当前生效的平台预设（无记录返回 None，不拿全局默认冒充）。"""
    nid = str(novel_id or "").strip()
    if not nid:
        return None
    try:
        conn = sqlite3.connect(str(_preset_db_path()))
        try:
            _ensure_preset_table(conn)
            row = conn.execute(
                "SELECT preset_id, updated_at FROM novel_platform_presets WHERE novel_id=?",
                (nid,),
            ).fetchone()
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("读取平台预设失败 novel=%s: %s", nid, e)
        return None
    if not row:
        return None
    preset = get_platform_preset(row[0])
    if not preset:
        return None
    out = preset.model_dump()
    out.update({"novel_id": nid, "persisted": True, "updated_at": row[1]})
    return out


def platform_preset_prompt_fragment(novel_id: str) -> str:
    """生成管线消费方：本书预设的 systemPromptFragment（未设置返回空串）。"""
    active = get_active_platform_preset(novel_id)
    if not active:
        return ""
    parts = [str(active.get("systemPromptFragment") or "").strip()]
    if active.get("openingGoldenRule"):
        parts.append(f"开篇准则：{active['openingGoldenRule']}")
    if active.get("chapterPacingQuota"):
        parts.append(f"单章配额：{active['chapterPacingQuota']}")
    return "\n".join(x for x in parts if x)
