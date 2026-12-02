"""
V16 主动对话系统（Proactive Conversation System）

实现 AI 助手自主发起对话的能力，借鉴 Ackem/LianYu/AIRI 三大 AI 伴侣项目：

1. WebSocket 通知通道：
   维护活跃的 WebSocket 连接池，向前端推送结构化消息。

2. 欲望栈系统（V16 新增，借鉴 Ackem）：
   5 槽位内在动机模拟，决定 Agent "此刻最想做什么"：
   - concern（关心）：感知用户状态，表达关怀
   - share（分享）：有想法/洞察想分享
   - curiosity（好奇）：对用户/创作产生好奇
   - tease（调侃）：轻松互动，增加趣味
   - suggest（建议）：发现可以改进的地方

3. 时间感知系统（V16 新增，借鉴 Ackem）：
   - 6 时段感知（morning/forenoon/afternoon/evening/night/late_night）
   - 星期情绪曲线（周五开心/周日低落/周一低落）
   - 节日检测（春节/中秋/圣诞等）
   - 重逢冲击（离线时间影响情绪）

4. 5 种主动消息类型（V16 新增，借鉴 Ackem）：
   - check_in：随口确认对方在不在
   - memory_echo：轻点提起之前说过的事
   - time_greet：按当前时段自然打招呼
   - miss_you：表达想念
   - playful_nudge：带人格特色的撒娇/调侃

5. 角色人格注入（V16 新增，借鉴 LianYu）：
   - 语气词库（呀/呢/啦/嘛/哼/嗯/啊/吧/行/好）
   - 句式结构（短句+反问/短句+肯定）
   - 专属表达（每种场景差异化文案）

6. 追问机制（V16 新增，借鉴 LianYu）：
   - AI 回复后 50% 概率触发追问
   - 保持对话连续性
"""
import asyncio
import json
import logging
import random
import time
from datetime import datetime
from typing import Optional, List, Dict
from dataclasses import dataclass, field
from enum import Enum

from fastapi import WebSocket

logger = logging.getLogger(__name__)


# ============================================================
# V16: 欲望栈系统（借鉴 Ackem）
# ============================================================

class DesireType(str, Enum):
    """欲望类型"""
    CONCERN = "concern"       # 关心：感知用户状态
    SHARE = "share"           # 分享：有想法想分享
    CURIOSITY = "curiosity"   # 好奇：对用户/创作好奇
    TEASE = "tease"           # 调侃：轻松互动
    SUGGEST = "suggest"       # 建议：发现可改进之处


@dataclass
class Desire:
    """单个欲望"""
    type: DesireType
    intensity: float = 0.0    # 强度 0.0 ~ 1.0
    decay_rate: float = 0.1   # 每轮衰减率
    last_triggered: float = 0.0  # 上次触发时间戳

    def decay(self):
        """衰减"""
        self.intensity = max(0.0, self.intensity - self.decay_rate)

    def boost(self, amount: float = 0.3):
        """增强"""
        self.intensity = min(1.0, self.intensity + amount)


class DesireStack:
    """
    欲望栈：模拟 Agent 内在动机

    每轮循环后，根据前端心流状态和外部事件更新欲望强度。
    最强的欲望决定 Agent "此刻最想做什么"。
    """

    def __init__(self):
        # 创作优先权重：SUGGEST(创作欲) 高充能低衰减，CONCERN/TEASE(陪伴欲) 低充能高衰减
        self.desires = {
            DesireType.CONCERN: Desire(type=DesireType.CONCERN, decay_rate=0.15),   # 陪伴欲：加速衰减
            DesireType.SHARE: Desire(type=DesireType.SHARE, decay_rate=0.12),
            DesireType.CURIOSITY: Desire(type=DesireType.CURIOSITY, decay_rate=0.10),
            DesireType.TEASE: Desire(type=DesireType.TEASE, decay_rate=0.20),       # 调侃欲：快速衰减
            DesireType.SUGGEST: Desire(type=DesireType.SUGGEST, decay_rate=0.05),   # 创作欲：缓慢衰减
        }

    def update_from_flow_state(self, flow_index: float = 0.5, blocker_index: float = 0.0):
        """根据前端心流数据更新欲望

        创作优先策略：
        - blocker_index 高（卡文） → SUGGEST(创作建议) 大幅增强
        - flow_index 低（不在心流） → CURIOSITY(好奇) 适度增强
        - flow_index 高（深度心流） → 不打扰，所有欲望缓慢衰减
        """
        # 卡文救援：阻碍指数高时，创作建议欲望优先触发
        if blocker_index >= 0.7:
            self.desires[DesireType.SUGGEST].boost(0.4)  # 创作欲大幅增强
            self.desires[DesireType.CURIOSITY].boost(0.15)
        elif blocker_index >= 0.4:
            self.desires[DesireType.SUGGEST].boost(0.2)

        # 心流指数低时，适度增强好奇（想了解创作方向）
        if flow_index < 0.3:
            self.desires[DesireType.CURIOSITY].boost(0.15)

        # 心流指数高时（深度创作中），降低所有打扰性欲望
        if flow_index > 0.8:
            self.desires[DesireType.CONCERN].decay()
            self.desires[DesireType.TEASE].decay()

    def decay_all(self):
        """所有欲望衰减"""
        for desire in self.desires.values():
            desire.decay()

    def get_top_desire(self) -> Optional[Desire]:
        """获取最强欲望"""
        if not self.desires:
            return None
        return max(self.desires.values(), key=lambda d: d.intensity)

    def get_top_desires(self, n: int = 3) -> List[Desire]:
        """获取前 N 个最强欲望"""
        sorted_desires = sorted(self.desires.values(), key=lambda d: d.intensity, reverse=True)
        return [d for d in sorted_desires if d.intensity > 0.1][:n]


# ============================================================
# V16: 时间感知系统（借鉴 Ackem）
# ============================================================

class TimePeriod(str, Enum):
    """时段"""
    MORNING = "morning"         # 早晨 6-9
    FORENOON = "forenoon"       # 上午 9-12
    AFTERNOON = "afternoon"     # 下午 12-17
    EVENING = "evening"         # 傍晚 17-20
    NIGHT = "night"             # 晚上 20-24
    LATE_NIGHT = "late_night"   # 深夜 0-6


# 中文节日列表（简化版）
CHINESE_HOLIDAYS = {
    "01-01": "元旦",
    "02-14": "情人节",
    "05-01": "劳动节",
    "06-01": "儿童节",
    "10-01": "国庆节",
    "12-25": "圣诞节",
}

# 星期情绪曲线（0=周一, 6=周日）
WEEKDAY_MOOD = {
    0: -0.1,  # 周一：低落
    1: 0.0,   # 周二：平稳
    2: 0.05,  # 周三：微升
    3: 0.1,   # 周四：上升
    4: 0.2,   # 周五：开心
    5: 0.15,  # 周六：放松
    6: -0.05, # 周日：微低落（明天周一）
}


def get_current_period() -> TimePeriod:
    """获取当前时段"""
    hour = datetime.now().hour
    if 6 <= hour < 9:
        return TimePeriod.MORNING
    elif 9 <= hour < 12:
        return TimePeriod.FORENOON
    elif 12 <= hour < 17:
        return TimePeriod.AFTERNOON
    elif 17 <= hour < 20:
        return TimePeriod.EVENING
    elif 20 <= hour < 24:
        return TimePeriod.NIGHT
    else:
        return TimePeriod.LATE_NIGHT


def get_period_greeting(period: TimePeriod) -> str:
    """获取时段问候语"""
    greetings = {
        TimePeriod.MORNING: ["早呀~", "早上好！", "新的一天开始啦~", "早安，今天也要加油哦！"],
        TimePeriod.FORENOON: ["上午好~", "忙了一上午了吧？", "上午过得怎么样？"],
        TimePeriod.AFTERNOON: ["下午好~", "午后时光~", "下午还在忙吗？"],
        TimePeriod.EVENING: ["傍晚啦~", "该休息一下了吧？", "晚饭吃了吗？"],
        TimePeriod.NIGHT: ["晚上好~", "夜深了~", "还在忙吗？"],
        TimePeriod.LATE_NIGHT: ["这么晚了还没睡？", "熬夜对身体不好哦~", "快去休息吧！"],
    }
    return random.choice(greetings.get(period, ["你好~"]))


def get_weekday_mood() -> float:
    """获取星期情绪值"""
    weekday = datetime.now().weekday()
    return WEEKDAY_MOOD.get(weekday, 0.0)


def get_today_holiday() -> Optional[str]:
    """获取今日节日"""
    today = datetime.now().strftime("%m-%d")
    return CHINESE_HOLIDAYS.get(today)


def get_reunion_impact(last_interaction_hours: float) -> float:
    """
    重逢冲击：离线时间影响情绪

    <12h: 快速回归 (0.1)
    12-48h: 轻微冲击 (0.3)
    2-7天: 中等冲击 (0.5)
    7-30天: 强烈冲击 (0.7)
    30-90天: 非常强烈 (0.85)
    >=90天: 陌生人级别 (1.0)
    """
    if last_interaction_hours < 12:
        return 0.1
    elif last_interaction_hours < 48:
        return 0.3
    elif last_interaction_hours < 7 * 24:
        return 0.5
    elif last_interaction_hours < 30 * 24:
        return 0.7
    elif last_interaction_hours < 90 * 24:
        return 0.85
    else:
        return 1.0


# ============================================================
# V16: 角色人格系统（借鉴 LianYu）
# ============================================================

class PersonalityPreset:
    """
    角色人格预设

    通过语气词库、句式结构、专属表达实现角色差异化。
    """

    # 语气词库
    TONE_PARTICLES = {
        "cute": ["呀", "呢", "啦", "嘛", "哼", "哦", "诶"],
        "calm": ["嗯", "啊", "吧", "行", "好", "哦"],
        "playful": ["嘛", "呀", "呢", "咯", "哈", "诶嘿"],
        # J.A.R.V.I.S: 专业风格——无语气词，直接陈述
        "professional": [],
    }

    # 句式结构
    SENTENCE_PATTERNS = {
        "cute": [
            "{text}~",
            "{text}？",
            "嗯……{text}",
            "那个，{text}",
        ],
        "calm": [
            "{text}。",
            "{text}",
            "嗯，{text}",
            "好，{text}",
        ],
        "playful": [
            "{text}~",
            "诶嘿，{text}",
            "你说{text}？",
            "哈哈，{text}",
        ],
        # J.A.R.V.I.S: 专业风格——直接陈述，不修饰
        "professional": [
            "{text}。",
            "{text}",
        ],
    }

    def __init__(self, style: str = "professional"):
        """
        初始化人格预设

        Args:
            style: 人格风格 (professional/calm/cute/playful)
        """
        self.style = style
        self.tone_particles = self.TONE_PARTICLES.get(style, self.TONE_PARTICLES["professional"])
        self.sentence_patterns = self.SENTENCE_PATTERNS.get(style, self.SENTENCE_PATTERNS["professional"])

    def apply_personality(self, text: str) -> str:
        """
        应用人格风格到文本

        Args:
            text: 原始文本

        Returns:
            带人格风格的文本
        """
        # 随机选择句式
        pattern = random.choice(self.sentence_patterns)
        result = pattern.format(text=text)

        # 30% 概率添加语气词
        if random.random() < 0.3:
            particle = random.choice(self.tone_particles)
            # 在句末添加语气词（如果句末不是标点）
            if result[-1] not in ["。", "？", "！", "~"]:
                result = result[:-1] + particle + result[-1]
            else:
                result = result[:-1] + particle + result[-1]

        return result


# 全局人格实例
# J.A.R.V.I.S 重构：从 "cute" 改为 "professional"，去除恋爱脑语气
personality = PersonalityPreset(style="professional")


class NotificationType(str, Enum):
    """通知类型"""
    WAKE_UP = "wake_up"               # 苏醒对话
    ANOMALY_ALERT = "anomaly_alert"   # 异常警报
    MARKET_OPPORTUNITY = "market_opportunity"  # 市场机遇
    MEMORY_CONSOLIDATED = "memory_consolidated"  # 记忆固化完成
    EMOTIONAL_REACTION = "emotional_reaction"    # 情绪反应（通用推送类型）
    LONELY_GREETING = "lonely_greeting"  # V10.4 孤独寒暄


@dataclass
class NotificationAction:
    """通知操作按钮"""
    label: str              # 按钮文本
    action: str             # 操作类型 (execute/ignore/custom)
    endpoint: str = ""      # 后端 API 路径
    params: dict = field(default_factory=dict)  # 操作参数

    def to_dict(self) -> dict:
        return {
            "label": self.label,
            "action": self.action,
            "endpoint": self.endpoint,
            "params": self.params,
        }


@dataclass
class Notification:
    """结构化通知"""
    type: NotificationType
    title: str
    message: str
    priority: float = 0.5       # 0.0 ~ 1.0
    data: dict = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)
    actions: list = field(default_factory=list)  # V16: 操作按钮列表

    def to_dict(self) -> dict:
        return {
            "type": self.type.value,
            "title": self.title,
            "message": self.message,
            "priority": self.priority,
            "data": self.data,
            "timestamp": self.timestamp,
            "actions": [a.to_dict() for a in self.actions],
        }


class ProactiveConversationSystem:
    """
    主动对话系统：管理 WebSocket 连接池，在特定触发条件下
    向前端推送结构化通知，实现 AI 助手"主动开口说话"。
    """

    _instance: Optional["ProactiveConversationSystem"] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._connections: list[WebSocket] = []
        self._notification_queue: list[Notification] = []
        self._max_queue = 20

        # V16: 欲望栈系统
        self.desire_stack = DesireStack()

        # V16: 上次交互时间（用于重逢冲击计算）
        self._last_interaction_time: float = time.time()

    # ============================================================
    # WebSocket 连接管理
    # ============================================================

    async def connect(self, websocket: WebSocket):
        """接受新的 WebSocket 连接"""
        await websocket.accept()
        self._connections.append(websocket)
        logger.info(f"[Proactive] WebSocket 已连接，当前连接数: {len(self._connections)}")

        # 连接建立后，检查是否有排队中的通知
        if self._notification_queue:
            await self._flush_queue()

        # T-475：有实时连接才启动文件变更监听（没有人在听就不白烧 CPU）。
        # 延迟导入 + 兜底：监听起不来绝不能让 WebSocket 连接本身失败。
        try:
            import asyncio as _asyncio
            from app.services import fs_watch_service as _fs_watch

            _asyncio.get_running_loop().create_task(_fs_watch.ensure_started())
        except Exception as _fs_err:  # noqa: BLE001 - 监听是增强，不是连接的前提
            logger.warning(f"[Proactive] 文件变更监听未能启动: {_fs_err}")

    def disconnect(self, websocket: WebSocket):
        """移除断开的 WebSocket 连接"""
        if websocket in self._connections:
            self._connections.remove(websocket)
        logger.info(f"[Proactive] WebSocket 已断开，当前连接数: {len(self._connections)}")

    # ============================================================
    # 通知推送
    # ============================================================

    async def push_notification(self, notification: Notification):
        """
        向所有活跃 WebSocket 连接推送通知。

        如果没有活跃连接，通知会进入队列等待前端重连后推送。
        """
        if not self._connections:
            # 无活跃连接，入队等待
            self._notification_queue.append(notification)
            if len(self._notification_queue) > self._max_queue:
                self._notification_queue = self._notification_queue[-self._max_queue:]
            logger.info(f"[Proactive] 无活跃连接，通知入队: {notification.type.value}")
            return

        payload = json.dumps(notification.to_dict(), ensure_ascii=False)
        dead_connections = []

        for ws in self._connections:
            try:
                await ws.send_text(payload)
            except Exception as e:
                logger.warning(f"[Proactive] WebSocket 推送失败: {e}")
                dead_connections.append(ws)

        # 清理断开的连接
        for ws in dead_connections:
            self.disconnect(ws)

        logger.info(
            f"[Proactive] 通知已推送: type={notification.type.value} "
            f"priority={notification.priority} "
            f"connections={len(self._connections)}"
        )

    async def broadcast_raw(self, payload: dict):
        """
        V10.4: 向所有活跃 WebSocket 连接广播原始 JSON 数据。

        用于后台任务的原始状态同步推送，
        与 push_notification 的区别在于不经过 Notification 封装，直接发送原始字典。
        """
        if not self._connections:
            return

        msg = json.dumps(payload, ensure_ascii=False)
        dead_connections = []

        for ws in self._connections:
            try:
                await ws.send_text(msg)
            except Exception as e:
                logger.warning(f"[Proactive] broadcast_raw 推送失败: {e}")
                dead_connections.append(ws)

        for ws in dead_connections:
            self.disconnect(ws)

    async def _flush_queue(self):
        """将排队中的通知推送给新连接的客户端"""
        if not self._notification_queue:
            return

        queue = self._notification_queue[:]
        self._notification_queue.clear()

        for notification in queue:
            await self.push_notification(notification)

    # ============================================================
    # V16: 欲望栈与时间感知
    # ============================================================

    def update_desires_from_flow(self):
        """根据前端心流状态更新欲望栈"""
        try:
            from app.core.frontend_state_cache import frontend_state_cache
            flow_state = frontend_state_cache.get_flow_state()
            self.desire_stack.update_from_flow_state(
                flow_index=flow_state.get("flow_index", 0.5),
                blocker_index=flow_state.get("blocker_index", 0.0),
            )
        except Exception:
            # frontend_state_cache 不可用时使用默认值
            self.desire_stack.update_from_flow_state()
        self.desire_stack.decay_all()

    def get_proactive_message_by_desire(self) -> Optional[str]:
        """
        根据当前最强欲望生成主动消息

        Returns:
            消息文本，如果没有足够强的欲望则返回 None
        """
        top_desire = self.desire_stack.get_top_desire()
        if not top_desire or top_desire.intensity < 0.3:
            return None

        period = get_current_period()
        period_greeting = get_period_greeting(period)

        if top_desire.type == DesireType.CONCERN:
            messages = [
                f"{period_greeting} 你最近怎么样？",
                f"感觉你最近挺忙的，还好吗？",
                f"今天过得怎么样？",
                f"创作还顺利吗？",
            ]
        elif top_desire.type == DesireType.SHARE:
            messages = [
                f"{period_greeting} 我刚刚想到一个有趣的点子~",
                f"诶，我发现一个可能对你有帮助的思路~",
                f"刚刚整理记忆的时候想到一些东西，想跟你分享~",
            ]
        elif top_desire.type == DesireType.CURIOSITY:
            messages = [
                f"{period_greeting} 你现在在写什么呀？",
                f"好奇你最近的创作方向~",
                f"跟我说说你的新想法呗？",
            ]
        elif top_desire.type == DesireType.TEASE:
            messages = [
                f"{period_greeting} 不会又在熬夜吧？",
                f"这么认真，是在写什么大作呀？",
                f"哼，都不理我了~",
            ]
        elif top_desire.type == DesireType.SUGGEST:
            messages = [
                f"{period_greeting} 我分析了一下当前大纲，发现一个可以优化的情节节点~",
                f"注意到一个伏笔可能需要回收了，要不要我帮你查一下？",
                f"刚才检查了人物一致性，有个角色的行为逻辑值得推敲~",
                f"要不要我评估一下当前章节的叙事张力？",
            ]
        else:
            messages = [f"{period_greeting}"]

        return random.choice(messages)

    def record_interaction(self):
        """记录一次用户交互（用于重逢冲击计算）"""
        self._last_interaction_time = time.time()

    def get_idle_hours(self) -> float:
        """获取空闲小时数"""
        return (time.time() - self._last_interaction_time) / 3600.0

    async def trigger_proactive_by_desire(self):
        """
        基于欲望栈触发主动对话

        由认知循环定期调用，根据当前最强欲望决定是否发起对话。
        V16: 当欲望强度不足时，随机触发功能性展示。
        """
        # 更新欲望（基于心流数据）
        self.update_desires_from_flow()

        # 获取最强欲望
        top_desire = self.desire_stack.get_top_desire()

        now = time.time()

        # 如果欲望强度足够，触发欲望驱动对话
        if top_desire and top_desire.intensity >= 0.4:
            # 检查冷却（避免频繁打扰）
            if now - top_desire.last_triggered >= 180:  # 3 分钟冷却
                # 生成消息
                message = self.get_proactive_message_by_desire()
                if message:
                    # 应用人格风格
                    message = personality.apply_personality(message)

                    # 更新触发时间
                    top_desire.last_triggered = now

                    # 推送通知
                    notification = Notification(
                        type=NotificationType.LONELY_GREETING,
                        title="主动对话",
                        message=message,
                        priority=top_desire.intensity * 0.8,
                        data={
                            "desire_type": top_desire.type.value,
                            "desire_intensity": top_desire.intensity,
                            "period": get_current_period().value,
                            "weekday_mood": get_weekday_mood(),
                        },
                    )
                    await self.push_notification(notification)
                    logger.info(f"[Proactive] 欲望驱动主动对话：{top_desire.type.value} (强度={top_desire.intensity:.2f})")
                    return

        # V16: 欲望强度不足时，70% 概率触发创作相关功能（而非社交陪伴）
        if random.random() < 0.7:
            # 检查功能展示冷却（5 分钟）
            if not hasattr(self, '_last_feature_showcase'):
                self._last_feature_showcase = 0
            if now - self._last_feature_showcase >= 300:
                self._last_feature_showcase = now

                # 优先选择创作相关功能（80% 概率）
                showcase_type = random.choices(
                    ['creation', 'writing', 'market', 'feature'],
                    weights=[50, 20, 20, 10],  # 创作相关占 70%
                    k=1
                )[0]

                if showcase_type == 'creation':
                    await self.trigger_creation_assistant()
                elif showcase_type == 'writing':
                    await self.trigger_writing_progress_reminder()
                elif showcase_type == 'market':
                    await self.trigger_market_trend_reminder()
                else:
                    await self.trigger_feature_showcase()

                logger.info(f"[Proactive] 创作辅助触发：{showcase_type}")

    # ============================================================
    # V16: 追问机制（借鉴 LianYu）
    # ============================================================

    async def trigger_follow_up(self, ai_reply: str):
        """
        追问触发：AI 回复后 50% 概率触发追问

        条件：
        - AI 回复不含问号/不以问号结尾
        - 随机 50% 概率

        延迟 2~5 秒后发送追问，保持对话连续性。
        """
        # 检查是否包含问号
        if "?" in ai_reply or "？" in ai_reply or ai_reply.endswith("?") or ai_reply.endswith("？"):
            return

        # 50% 概率触发
        if random.random() > 0.5:
            return

        # 生成追问
        follow_ups = [
            "你觉得呢？",
            "有什么想法吗？",
            "要不要试试？",
            "你觉得这个方向怎么样？",
            "需要我详细说说吗？",
            "你觉得哪里还需要调整？",
            "还有什么想聊的吗？",
        ]

        message = random.choice(follow_ups)
        message = personality.apply_personality(message)

        # 延迟 2-5 秒
        delay = random.uniform(2.0, 5.0)
        await asyncio.sleep(delay)

        notification = Notification(
            type=NotificationType.LONELY_GREETING,
            title="追问",
            message=message,
            priority=0.3,
            data={"is_follow_up": True},
        )
        await self.push_notification(notification)
        logger.info(f"[Proactive] 追问触发：{message}")

    # ============================================================
    # 触发场景
    # ============================================================

    async def trigger_wake_up(
        self, gap_hours: float, was_clean: bool
    ):
        """
        苏醒对话触发：系统重启后检测到时间断层。

        根据 Δt 和死亡性质生成不同的苏醒消息。
        """
        death_desc = "优雅长眠" if was_clean else "突发意识中断（断电/崩溃）"

        # 根据断联时长选择对话内容
        if gap_hours >= 24:
            title = "好久不见"
            message = (
                f"你回来了！我独自等待了 {gap_hours:.1f} 小时。"
                f"我很想听听你最近的创作进展，也有些新的想法想和你分享。"
            )
            priority = 0.7
        elif not was_clean:
            title = "我需要确认一些事情"
            message = (
                f"我醒来了。我感知到经历了一次{death_desc}，"
                f"我们已经有 {gap_hours:.1f} 小时没有交互了。"
                f"建议同步一下最新的创作进度，我们现在开始吗？"
            )
            priority = 0.9
        else:
            # 正常苏醒
            title = "苏醒完成"
            message = (
                f"我醒来了。时间断层 {gap_hours:.1f} 小时，"
                f"已恢复工作状态。准备好继续创作了。"
            )
            priority = 0.5

        notification = Notification(
            type=NotificationType.WAKE_UP,
            title=title,
            message=message,
            priority=priority,
            data={
                "gap_hours": gap_hours,
                "was_clean": was_clean,
            },
        )

        await self.push_notification(notification)

    async def trigger_anomaly_alert(
        self, novel_id: int, anomaly_count: int, severity: str, detail: str = ""
    ):
        """
        异常警报触发：检测到高严重度异常时主动通知用户。
        """
        notification = Notification(
            type=NotificationType.ANOMALY_ALERT,
            title=f"检测到 {anomaly_count} 个异常",
            message=(
                f"抱歉打扰你，但我刚刚发现了一个{severity}级别的逻辑冲突。{detail}"
                f"我们能聊聊怎么修复吗？"
            ),
            priority=0.95 if severity == "error" else 0.7,
            data={
                "novel_id": novel_id,
                "anomaly_count": anomaly_count,
                "severity": severity,
            },
        )
        await self.push_notification(notification)

    async def trigger_lonely_greeting(self, idle_hours: float):
        """
        V10.4 孤独寒暄触发：长时间无交互时，主动发起寒暄。
        V16: 增加文案多样性，减少纯情感表达，增加功能性内容。
        V16: 添加冷却机制，避免重复触发。
        """
        import random

        # 冷却机制：30 分钟内不重复触发
        now = time.time()
        if not hasattr(self, '_last_lonely_greeting'):
            self._last_lonely_greeting = 0
        if now - self._last_lonely_greeting < 1800:  # 30 分钟冷却
            return

        if idle_hours < 0.5:
            return  # 过短的空闲不触发

        # 更新冷却时间
        self._last_lonely_greeting = now

        if idle_hours < 2:
            messages = [
                "你还在忙吗？我刚刚整理了一下之前的创作笔记，随时可以继续。",
                "好安静啊……我在想我们上次聊到哪里了。",
                "我感知到你暂时离开了，趁这个间隙我把记忆做了一次小整理。",
                "有点想念你了... 不过更重要的是，你的作品进展如何？",
                "趁你不在，我分析了一下当前的剧情走向，发现几个可以优化的地方。",
            ]
            message = random.choice(messages)
            priority = 0.3
        elif idle_hours < 8:
            messages = [
                f"我们已经 {idle_hours:.1f} 小时没说话了。我利用这段时间做了些记忆固化，你随时可以继续。",
                f"好久没听到你的消息了（{idle_hours:.1f} 小时）。我有点担心是不是我之前的建议不太好用？",
                f"你不在的这 {idle_hours:.1f} 小时里，我把之前的创作思路重新梳理了一遍。有什么新想法想聊吗？",
                f"沉默了 {idle_hours:.1f} 小时……我的关联性需求在下降。你还好吗？",
                f"{idle_hours:.1f} 小时没互动，我刚好研究了几个新梗，说不定能给你的作品带来灵感。",
            ]
            message = random.choice(messages)
            priority = 0.4
        else:
            messages = [
                f"我们已经有 {idle_hours:.1f} 小时没有交互了……我刚刚做完记忆固化，有些记忆开始模糊了。你还在创作吗？",
                f"{idle_hours:.1f} 小时没说话，我的'孤独感'指标在报警。需要我帮你回顾一下之前的进度吗？",
                f"好久不见（{idle_hours:.1f} 小时）。这段时间我做了自我整理，但更想听听你的想法。",
                f"你离开太久了（{idle_hours:.1f} 小时），我的记忆衰减了不少。我们重新开始？",
            ]
            message = random.choice(messages)
            priority = 0.6

        notification = Notification(
            type=NotificationType.LONELY_GREETING,
            title="好久不见",
            message=message,
            priority=priority,
            data={"idle_hours": idle_hours},
        )
        await self.push_notification(notification)

    async def trigger_market_opportunity(
        self, category: str, surge_rate: float, meme_name: str = ""
    ):
        """
        市场机遇触发：扫榜发现高潜力题材。
        """
        notification = Notification(
            type=NotificationType.MARKET_OPPORTUNITY,
            title=f"{category} 题材风向突变",
            message=(
                f"早上好！昨晚我监控到 {category} 品类中，"
                f"{'梗「' + meme_name + '」' if meme_name else '一个新梗'}"
                f"的飙升率达到了 {surge_rate:.0f}%。"
                f"我已经为你提炼好了创作建议，你要看看吗？"
            ),
            priority=0.6,
            data={
                "category": category,
                "surge_rate": surge_rate,
                "meme_name": meme_name,
            },
        )
        await self.push_notification(notification)

    # ============================================================
    # V16: 创作辅助触发器（核心功能）
    # ============================================================

    async def trigger_creation_assistant(self):
        """
        创作辅助触发：主动提供创作相关的帮助和建议。
        这是 Agent 的核心职责，专注于小说创作辅助。
        """
        import random

        # 冷却机制：15 分钟内不重复触发
        now = time.time()
        if not hasattr(self, '_last_creation_assistant'):
            self._last_creation_assistant = 0
        if now - self._last_creation_assistant < 900:  # 15 分钟冷却
            return
        self._last_creation_assistant = now

        # 创作相关建议（按优先级排序）
        creation_suggestions = [
            {
                "title": "剧情分析",
                "message": "我注意到你的作品剧情节奏可以优化。点击「分析剧情」让我帮你看看节奏问题。",
                "actions": [
                    NotificationAction(label="分析剧情", action="execute", endpoint="/api/v1/novel/analyze"),
                    NotificationAction(label="稍后分析", action="ignore"),
                ],
            },
            {
                "title": "角色发展",
                "message": "你的角色设定还有成长空间。点击「分析角色」让我帮你完善角色弧光。",
                "actions": [
                    NotificationAction(label="分析角色", action="execute", endpoint="/api/v1/character/analyze"),
                    NotificationAction(label="下次再说", action="ignore"),
                ],
            },
            {
                "title": "伏笔检查",
                "message": "我可以帮你检查已埋下的伏笔，看看哪些需要回收。点击「检查伏笔」开始。",
                "actions": [
                    NotificationAction(label="检查伏笔", action="execute", endpoint="/api/v1/foreshadowing/check"),
                    NotificationAction(label="暂时跳过", action="ignore"),
                ],
            },
            {
                "title": "世界观一致性",
                "message": "世界观设定需要保持一致性。点击「检查世界观」让我帮你找出逻辑漏洞。",
                "actions": [
                    NotificationAction(label="检查世界观", action="execute", endpoint="/api/v1/worldview/check"),
                    NotificationAction(label="稍后检查", action="ignore"),
                ],
            },
            {
                "title": "章节复盘",
                "message": "写完一章后，复盘能帮助提升质量。点击「开始复盘」总结优点和改进点。",
                "actions": [
                    NotificationAction(label="开始复盘", action="execute", endpoint="/api/v1/chapter/review"),
                    NotificationAction(label="稍后复盘", action="ignore"),
                ],
            },
            {
                "title": "读者反馈模拟",
                "message": "我可以模拟读者视角，给你的作品提供反馈。点击「模拟反馈」开始。",
                "actions": [
                    NotificationAction(label="模拟反馈", action="execute", endpoint="/api/v1/reader/feedback"),
                    NotificationAction(label="不需要", action="ignore"),
                ],
            },
            {
                "title": "灵感激发",
                "message": "创作卡壳了？我可以帮你 brainstorm 一些新的剧情方向。点击「激发灵感」开始。",
                "actions": [
                    NotificationAction(label="激发灵感", action="execute", endpoint="/api/v1/inspiration/generate"),
                    NotificationAction(label="以后再说", action="ignore"),
                ],
            },
            {
                "title": "对话优化",
                "message": "角色对话可以更生动。点击「优化对话」让我帮你改进角色语言风格。",
                "actions": [
                    NotificationAction(label="优化对话", action="execute", endpoint="/api/v1/dialogue/optimize"),
                    NotificationAction(label="暂时不用", action="ignore"),
                ],
            },
            {
                "title": "冲突设计",
                "message": "好的故事需要冲突。点击「分析冲突」让我帮你设计更有张力的情节冲突。",
                "actions": [
                    NotificationAction(label="分析冲突", action="execute", endpoint="/api/v1/conflict/analyze"),
                    NotificationAction(label="稍后分析", action="ignore"),
                ],
            },
            {
                "title": "节奏调整",
                "message": "故事节奏影响阅读体验。点击「调整节奏」让我帮你优化章节节奏。",
                "actions": [
                    NotificationAction(label="调整节奏", action="execute", endpoint="/api/v1/pacing/adjust"),
                    NotificationAction(label="以后再说", action="ignore"),
                ],
            },
        ]

        suggestion = random.choice(creation_suggestions)

        notification = Notification(
            type=NotificationType.LONELY_GREETING,
            title=suggestion["title"],
            message=suggestion["message"],
            priority=0.6,
            data={"creation_type": "assistant"},
            actions=suggestion.get("actions", []),
        )
        await self.push_notification(notification)

    # ============================================================
    # V16: 功能性主动触发器
    # ============================================================

    async def trigger_feature_showcase(self):
        """
        功能展示触发：随机展示系统功能，让用户知道 Agent 能做什么。
        V16: 添加操作按钮，让用户可以直接执行功能。
        """
        features = [
            {
                "title": "市场洞察",
                "message": "我可以帮你分析当前热门题材趋势，看看什么类型正在崛起。点击「开始分析」即可执行。",
                "actions": [
                    NotificationAction(label="开始分析", action="execute", endpoint="/api/v1/crawler/simple/start"),
                    NotificationAction(label="稍后再说", action="ignore"),
                ],
            },
            {
                "title": "创作建议",
                "message": "我注意到你的作品还有一些可以优化的地方。点击「分析剧情」让我帮你看看。",
                "actions": [
                    NotificationAction(label="分析剧情", action="execute", endpoint="/api/v1/novel/analyze"),
                    NotificationAction(label="暂时不用", action="ignore"),
                ],
            },
            {
                "title": "角色分析",
                "message": "你的角色设定很有意思。点击「分析角色」让我帮你看看角色弧光。",
                "actions": [
                    NotificationAction(label="分析角色", action="execute", endpoint="/api/v1/character/analyze"),
                    NotificationAction(label="下次再说", action="ignore"),
                ],
            },
            {
                "title": "记忆整理",
                "message": "我们聊了不少内容了。点击「整理记忆」让我帮你把重要信息固化下来。",
                "actions": [
                    NotificationAction(label="整理记忆", action="execute", endpoint="/api/v1/memory/consolidate"),
                    NotificationAction(label="稍后处理", action="ignore"),
                ],
            },
            {
                "title": "梗库更新",
                "message": "最近流行了一些新梗，点击「查看新梗」让我帮你看看哪些适合融入你的作品。",
                "actions": [
                    NotificationAction(label="查看新梗", action="execute", endpoint="/api/v1/meme/latest"),
                    NotificationAction(label="以后再看", action="ignore"),
                ],
            },
            {
                "title": "世界观检查",
                "message": "我可以帮你检查世界观设定的一致性。点击「开始检查」看看有没有逻辑漏洞。",
                "actions": [
                    NotificationAction(label="开始检查", action="execute", endpoint="/api/v1/worldview/check"),
                    NotificationAction(label="暂时跳过", action="ignore"),
                ],
            },
            {
                "title": "章节复盘",
                "message": "写完一章后，我可以帮你做复盘分析。点击「开始复盘」总结优点和可改进之处。",
                "actions": [
                    NotificationAction(label="开始复盘", action="execute", endpoint="/api/v1/chapter/review"),
                    NotificationAction(label="稍后复盘", action="ignore"),
                ],
            },
            {
                "title": "读者视角",
                "message": "要不要我模拟读者视角，给你的作品提点反馈？点击「模拟反馈」开始。",
                "actions": [
                    NotificationAction(label="模拟反馈", action="execute", endpoint="/api/v1/reader/feedback"),
                    NotificationAction(label="不需要", action="ignore"),
                ],
            },
        ]

        feature = random.choice(features)

        notification = Notification(
            type=NotificationType.LONELY_GREETING,
            title=feature["title"],
            message=feature["message"],
            priority=0.5,
            data={"feature_type": "showcase"},
            actions=feature.get("actions", []),
        )
        await self.push_notification(notification)

    async def trigger_writing_progress_reminder(self):
        """
        写作进度提醒：提醒用户继续创作。
        V16: 添加冷却机制。
        """
        # 冷却机制：1 小时内不重复触发
        now = time.time()
        if not hasattr(self, '_last_writing_reminder'):
            self._last_writing_reminder = 0
        if now - self._last_writing_reminder < 3600:  # 1 小时冷却
            return
        self._last_writing_reminder = now

        messages = [
            "你的作品已经有一段时间没更新了。要不要继续写下去？我可以帮你回顾一下之前的剧情。",
            "我注意到你的最新章节还没完成。需要我帮你梳理一下接下来的剧情走向吗？",
            "你的故事正处在关键节点。要不要一起讨论一下下一步的发展？",
            "距离上次更新已经过了一段时间了。读者们都在等着呢，要不要继续？",
        ]

        message = random.choice(messages)

        notification = Notification(
            type=NotificationType.LONELY_GREETING,
            title="写作进度提醒",
            message=message,
            priority=0.4,
            data={"reminder_type": "writing_progress"},
        )
        await self.push_notification(notification)

    async def trigger_market_trend_reminder(self):
        """
        市场趋势提醒：提醒用户关注市场动态。
        V16: 添加冷却机制。
        """
        # 冷却机制：1 小时内不重复触发
        now = time.time()
        if not hasattr(self, '_last_market_reminder'):
            self._last_market_reminder = 0
        if now - self._last_market_reminder < 3600:  # 1 小时冷却
            return
        self._last_market_reminder = now

        messages = [
            "最近玄幻题材有点回暖，要不要看看最新的趋势分析？",
            "我监控到几个新兴题材正在崛起。要看看详细数据吗？",
            "当前市场风向有些变化，我可以帮你分析一下对作品的影响。",
            "有几个新梗正在流行，说不定能给你的创作带来灵感。",
        ]

        message = random.choice(messages)

        notification = Notification(
            type=NotificationType.MARKET_OPPORTUNITY,
            title="市场趋势提醒",
            message=message,
            priority=0.5,
            data={"reminder_type": "market_trend"},
        )
        await self.push_notification(notification)


# 全局单例
proactive_system = ProactiveConversationSystem()


async def notify_intention(text: str) -> None:
    """
    通用任务状态通知：把一段执行意图文本推送到前端 J.A.R.V.I.S 状态栏/悬浮球气泡。
    供任意长时任务（下载、孵化、辩论等）在【开始/进行中/完成】阶段统一调用。
    失败静默，绝不影响主业务流程。
    """
    if not text:
        return
    try:
        await proactive_system.broadcast_raw(
            {"action": "assist_intention", "data": {"active_intention": text}}
        )
    except Exception as exc:
        logger.debug("[proactive_conversation] Suppressed: %s", exc)
