"""
模块四：长线伏笔图谱与回收检索（Thread Tracker）

核心功能：
1. 时序实体关联：提取关键道具/关键词，建立时序链
2. 因果关系判断：识别伏笔的预埋、升级、回收
3. 计算章节跨度，归类为长线因果梗

简化版实现（无需 Neo4j，使用内存数据结构）
"""
import re
import json
import logging
from enum import Enum
from typing import List, Dict, Optional, Tuple, Set
from dataclasses import dataclass, field
from collections import defaultdict
from datetime import datetime

logger = logging.getLogger(__name__)


# ===== foreshadowing.py 依赖的类型定义 =====

class ThreadType(str, Enum):
    """伏笔分类"""
    MAINLINE = "mainline"       # 主线：贯穿全书的核心谜题，决定故事走向
    CHARACTER = "character"     # 人物：与角色命运、能力、秘密相关
    WORLDVIEW = "worldview"     # 世界观：涉及世界规则、历史、设定的线索
    EMOTION = "emotion"         # 情感：小线索，用于增强真实感和意外性
    DETAIL = "detail"           # 细节：灵活回收或留作彩蛋
    ITEM = "item"               # 道具：关键道具伏笔（creative_engine / foreshadowing 依赖）
    CONFLICT = "conflict"       # 冲突：隐藏矛盾/悬念线索
    RELATIONSHIP = "relationship"  # 关系：角色间关系变化线索


class RecoveryLevel(str, Enum):
    """回收等级（按优先级回收）"""
    S = "S"  # 核心主线，必须回收。本部小说结束前完成
    A = "A"  # 重要人物/剧情伏笔。对应卷或下一卷回收
    B = "B"  # 世界观/设定伏笔。中期或后期回收
    C = "C"  # 细节/氛围伏笔。灵活回收或留作彩蛋


class ThreadStatus(str, Enum):
    """线索状态"""
    INTRODUCED = "introduced"   # 已引入
    BUILDING = "building"       # 发展中
    ACTIVATED = "activated"     # 已激活
    REVEALED = "revealed"       # 已揭示
    COMPLETED = "completed"     # 已完成
    PAUSED = "paused"           # 暂停


@dataclass
class ThreadCheckpoint:
    """线索检查点"""
    chapter: int
    event: str
    status: str
    importance: float = 0.5


@dataclass
class PlotThread:
    """情节线索"""
    name: str
    thread_type: str
    confidence: float
    first_chapter: int
    last_chapter: int
    chapter_span: int
    status: str
    id: str = ""                         # 线索唯一 ID（foreshadowing.py / creative_engine 依赖）
    keywords: List[str] = field(default_factory=list)  # 关键词列表（creative_engine 跨章节唤醒依赖）
    first_appearance_chapter: int = 0    # 首次出现章节（creative_engine 埋线规划依赖）
    checkpoints: List[ThreadCheckpoint] = field(default_factory=list)
    description: str = ""
    recovery_hint: str = ""


# ===== 原有类型定义 =====


@dataclass
class NarrativeEntity:
    """叙事实体（道具、人物、地点等）"""
    entity_id: str
    name: str
    entity_type: str  # prop(道具)/character(人物)/location(地点)/event(事件)
    first_appearance: int  # 首次出现的章节
    attributes: Dict = field(default_factory=dict)  # 属性（如：破损、发光、神秘）
    mentions: List[Tuple[int, str, str]] = field(default_factory=list)  # (章节, 上下文, 状态)
    
    def __hash__(self):
        return hash(self.entity_id)
    
    def __eq__(self, other):
        if isinstance(other, NarrativeEntity):
            return self.entity_id == other.entity_id
        return False


@dataclass
class NarrativeThread:
    """叙事线索（伏笔链）"""
    thread_id: str
    entity: NarrativeEntity
    events: List[Dict]  # 时序事件列表
    chapter_span: int  # 章节跨度
    is_closed: bool = False  # 是否已回收
    is_active: bool = True  # 是否活跃
    thread_type: str = "foreshadowing"  # foreshadowing(伏笔)/callback(回收)/ongoing(进行中)
    
    def to_dict(self) -> Dict:
        return {
            "thread_id": self.thread_id,
            "entity_name": self.entity.name,
            "entity_type": self.entity.entity_type,
            "events": self.events,
            "chapter_span": self.chapter_span,
            "is_closed": self.is_closed,
            "is_active": self.is_active,
            "thread_type": self.thread_type
        }


class EntityExtractor:
    """
    实体提取器
    从文本中提取关键道具、人物、地点等
    """
    
    # 关键道具模式 - 使用单词边界避免匹配到前缀
    PROP_PATTERNS = [
        r'(?:^|[^\u4e00-\u9fa5])([\u4e00-\u9fa5]{1,4}(?:戒|镯|链|佩|玉|石|剑|刀|枪|戟|扇|鼎|炉|瓶|葫芦|珠|镜|塔|印|旗|幡))',
        r'(?:^|[^\u4e00-\u9fa5])([\u4e00-\u9fa5]{1,4}(?:秘籍|功法|丹药|灵石|法宝|神器|残卷|地图|钥匙))',
        r'(?:^|[^\u4e00-\u9fa5])([\u4e00-\u9fa5]{0,6}(?:铁片|碎片|残片))',
    ]
    
    # 人物称号/别名
    CHARACTER_PATTERNS = [
        r'([\u4e00-\u9fa5]{2,4}(?:公子|小姐|长老|宗主|掌门|老祖|前辈|高人|强者))',
    ]
    
    # 地点
    LOCATION_PATTERNS = [
        r'([\u4e00-\u9fa5]{2,6}(?:宗|门|阁|殿|府|城|村|山|谷|洞|秘境|禁地))',
    ]
    
    # 关键属性词
    ATTRIBUTE_KEYWORDS = {
        '破损': ['破损', '残缺', '生锈', '破旧', '黯淡'],
        '发光': ['发光', '发亮', '闪烁', '闪耀', '璀璨'],
        '发热': ['发热', '发烫', '炽热', '灼热'],
        '神秘': ['神秘', '古朴', '玄奥', '不凡', '诡异'],
        '指引': ['指引', '指引方向', '发热指引', '感应'],
        '保护': ['保护', '护主', '抵挡', '防御', '救命'],
    }
    
    def __init__(self):
        self.prop_regex = re.compile('|'.join(self.PROP_PATTERNS))
        self.character_regex = re.compile('|'.join(self.PROP_PATTERNS))
        self.location_regex = re.compile('|'.join(self.LOCATION_PATTERNS))
    
    def extract_from_chapter(self, chapter_num: int, chapter_text: str) -> List[NarrativeEntity]:
        """从章节中提取实体"""
        entities = []
        
        # 提取道具
        props = self._extract_props(chapter_text)
        for prop_name in props:
            entity_id = f"prop_{prop_name}_{hash(prop_name) % 10000}"
            attributes = self._extract_attributes(chapter_text, prop_name)
            
            # 找到上下文
            context = self._extract_context(chapter_text, prop_name)
            status = self._determine_status(chapter_text, prop_name, attributes)
            
            entity = NarrativeEntity(
                entity_id=entity_id,
                name=prop_name,
                entity_type="prop",
                first_appearance=chapter_num,
                attributes=attributes,
                mentions=[(chapter_num, context, status)]
            )
            entities.append(entity)
        
        return entities
    
    def _extract_props(self, text: str) -> Set[str]:
        """提取道具名称"""
        props = set()
        for match in self.prop_regex.finditer(text):
            for group in match.groups():
                if group:
                    props.add(group)
        return props
    
    def _extract_attributes(self, text: str, entity_name: str) -> Dict:
        """提取实体的属性"""
        attributes = {}
        
        # 找到实体周围的文本
        idx = text.find(entity_name)
        if idx == -1:
            return attributes
        
        context = text[max(0, idx-100):min(len(text), idx+100)]
        
        # 检查属性关键词
        for attr_name, keywords in self.ATTRIBUTE_KEYWORDS.items():
            for keyword in keywords:
                if keyword in context:
                    attributes[attr_name] = True
                    break
        
        return attributes
    
    def _extract_context(self, text: str, entity_name: str, window: int = 50) -> str:
        """提取实体周围的上下文"""
        idx = text.find(entity_name)
        if idx == -1:
            return ""
        start = max(0, idx - window)
        end = min(len(text), idx + len(entity_name) + window)
        return text[start:end].replace('\n', ' ')
    
    def _determine_status(self, text: str, entity_name: str, attributes: Dict) -> str:
        """确定实体当前状态"""
        if '破损' in attributes:
            return "破损/无用"
        elif '发光' in attributes or '发热' in attributes:
            return "激活/指引"
        elif '保护' in attributes:
            return "护主/生效"
        elif '神秘' in attributes:
            return "神秘/待解"
        return "普通"


class ThreadTracker:
    """
    叙事线索追踪器
    追踪伏笔的预埋、升级、回收全过程
    """

    def __init__(self, novel_id: str = ""):
        self.novel_id = novel_id
        self.entities: Dict[str, NarrativeEntity] = {}
        self.threads: Dict[str, NarrativeThread] = {}
        self.entity_extractor = EntityExtractor()
        # PlotThread 存储（foreshadowing.py / creative_engine 使用）
        self._plot_threads: Dict[str, PlotThread] = {}
        self._thread_counter: int = 0
    
    def process_chapters(self, chapters: List[Tuple[int, str, str]], novel_id: str):
        """
        处理多个章节，建立实体关联
        
        Args:
            chapters: [(章节号, 章节内容, 章节标题), ...]
            novel_id: 小说ID
        """
        logger.info(f"开始处理 {len(chapters)} 个章节")
        
        # 第一遍：提取所有实体
        for chapter_num, content, title in chapters:
            entities = self.entity_extractor.extract_from_chapter(chapter_num, content)
            
            for entity in entities:
                if entity.entity_id in self.entities:
                    # 更新已有实体
                    existing = self.entities[entity.entity_id]
                    existing.mentions.extend(entity.mentions)
                    existing.attributes.update(entity.attributes)
                else:
                    # 新实体
                    self.entities[entity.entity_id] = entity
        
        logger.info(f"提取到 {len(self.entities)} 个实体")
        
        # 第二遍：建立线索链
        self._build_threads()
        
        logger.info(f"建立 {len(self.threads)} 条线索")
    
    def _build_threads(self):
        """根据实体提及记录建立线索链"""
        thread_counter = 0
        
        for entity_id, entity in self.entities.items():
            if len(entity.mentions) < 2:
                # 只出现一次的实体不构成线索
                continue
            
            # 按章节排序
            sorted_mentions = sorted(entity.mentions, key=lambda x: x[0])
            
            # 构建事件序列
            events = []
            for i, (chapter, context, status) in enumerate(sorted_mentions):
                event_type = self._classify_event(i, status, sorted_mentions)
                events.append({
                    "chapter": chapter,
                    "type": event_type,
                    "status": status,
                    "context": context[:100]
                })
            
            # 计算章节跨度
            chapter_span = sorted_mentions[-1][0] - sorted_mentions[0][0]
            
            # 判断线索状态
            is_closed = self._is_thread_closed(events)
            thread_type = self._classify_thread_type(events, chapter_span)
            
            thread_id = f"thread_{thread_counter:04d}"
            thread_counter += 1
            
            thread = NarrativeThread(
                thread_id=thread_id,
                entity=entity,
                events=events,
                chapter_span=chapter_span,
                is_closed=is_closed,
                is_active=not is_closed,
                thread_type=thread_type
            )
            
            self.threads[thread_id] = thread
    
    def _classify_event(self, index: int, status: str, all_mentions: List) -> str:
        """分类事件类型"""
        if index == 0:
            return "预埋"
        elif "激活" in status or "指引" in status or "升级" in status:
            return "升级"
        elif "护主" in status or "生效" in status or "救命" in status:
            return "回收"
        elif "神秘" in status:
            return "暗示"
        return "提及"
    
    def _is_thread_closed(self, events: List[Dict]) -> bool:
        """判断线索是否已回收"""
        # 如果有"回收"类型事件，认为线索已闭合
        return any(e["type"] == "回收" for e in events)
    
    def _classify_thread_type(self, events: List[Dict], chapter_span: int) -> str:
        """分类线索类型"""
        if any(e["type"] == "回收" for e in events):
            return "callback"
        elif chapter_span >= 20:
            return "long_foreshadowing"
        elif len(events) >= 3:
            return "ongoing"
        return "foreshadowing"
    
    def get_long_threads(self, min_span: int = 10) -> List[NarrativeThread]:
        """获取长线线索"""
        return [
            thread for thread in self.threads.values()
            if thread.chapter_span >= min_span
        ]
    
    def get_closed_threads(self) -> List[NarrativeThread]:
        """获取已回收的线索"""
        return [
            thread for thread in self.threads.values()
            if thread.is_closed
        ]
    
    def get_active_threads(self) -> List[NarrativeThread]:
        """获取活跃线索"""
        return [
            thread for thread in self.threads.values()
            if thread.is_active
        ]
    
    def get_entity_timeline(self, entity_name: str) -> Optional[List[Dict]]:
        """获取特定实体的时间线"""
        for thread in self.threads.values():
            if thread.entity.name == entity_name:
                return thread.events
        return None
    
    def to_dict(self) -> Dict:
        """转换为字典"""
        return {
            "total_entities": len(self.entities),
            "total_threads": len(self.threads),
            "long_threads": len(self.get_long_threads()),
            "closed_threads": len(self.get_closed_threads()),
            "active_threads": len(self.get_active_threads()),
            "threads": [
                thread.to_dict()
                for thread in sorted(
                    self.threads.values(),
                    key=lambda x: -x.chapter_span
                )
            ]
        }
    
    def get_foreshadowing_stats(self) -> Dict:
        """获取伏笔统计"""
        return {
            "total_entities": len(self.entities),
            "total_threads": len(self.threads),
            "closed_threads": len(self.get_closed_threads()),
            "active_threads": len(self.get_active_threads()),
            "long_threads": len(self.get_long_threads(10)),
            "avg_chapter_span": sum(t.chapter_span for t in self.threads.values()) / max(len(self.threads), 1),
            "thread_types": self._count_thread_types()
        }
    
    # ===== foreshadowing.py / creative_engine 依赖的方法 =====

    def introduce_thread(
        self,
        name: str,
        thread_type: str,
        chapter: int,
        evidence: str = "",
        description: str = "",
        confidence: float = 0.5,
    ) -> PlotThread:
        """引入一条新的情节线索"""
        self._thread_counter += 1
        thread_id = f"thread_{self._thread_counter:04d}"
        # 从名称和证据中提取关键词
        keywords = list(set(re.findall(r'[\u4e00-\u9fa5]{2,6}', name)))

        pt = PlotThread(
            id=thread_id,
            name=name,
            thread_type=thread_type,
            confidence=confidence,
            first_chapter=chapter,
            last_chapter=chapter,
            chapter_span=0,
            status=ThreadStatus.INTRODUCED.value,
            first_appearance_chapter=chapter,
            keywords=keywords,
            checkpoints=[ThreadCheckpoint(chapter=chapter, event=evidence, status="introduced", importance=confidence)],
            description=description,
        )
        self._plot_threads[thread_id] = pt
        return pt

    def update_thread(
        self,
        thread_id: str,
        chapter: int,
        event: str,
        new_status: ThreadStatus = ThreadStatus.BUILDING,
        evidence: str = "",
        importance: float = 0.5,
    ) -> None:
        """更新线索状态"""
        pt = self._plot_threads.get(thread_id)
        if not pt:
            return
        pt.last_chapter = max(pt.last_chapter, chapter)
        pt.chapter_span = pt.last_chapter - pt.first_chapter
        pt.status = new_status.value if isinstance(new_status, ThreadStatus) else new_status
        pt.checkpoints.append(ThreadCheckpoint(chapter=chapter, event=event, status=pt.status, importance=importance))

    def complete_thread(
        self,
        thread_id: str,
        chapter: int,
        event: str = "",
        evidence: str = "",
    ) -> None:
        """标记线索已完成回收"""
        pt = self._plot_threads.get(thread_id)
        if not pt:
            return
        pt.last_chapter = max(pt.last_chapter, chapter)
        pt.chapter_span = pt.last_chapter - pt.first_chapter
        pt.status = ThreadStatus.COMPLETED.value
        pt.checkpoints.append(ThreadCheckpoint(chapter=chapter, event=event, status="completed", importance=0.9))

    def get_recoverable_threads(self, current_chapter: int, min_span: int = 5) -> List[PlotThread]:
        """获取可回收的线索（已激活/发展中且跨度足够）"""
        recoverable = []
        for pt in self._plot_threads.values():
            if pt.status in (ThreadStatus.ACTIVATED.value, ThreadStatus.BUILDING.value, ThreadStatus.INTRODUCED.value):
                span = current_chapter - pt.first_chapter
                if span >= min_span:
                    recoverable.append(pt)
        return recoverable

    def _count_thread_types(self) -> Dict:
        """统计线索类型分布"""
        counts = defaultdict(int)
        for thread in self.threads.values():
            counts[thread.thread_type] += 1
        return dict(counts)


class ForeshadowingAnalyzer:
    """
    伏笔分析器
    整合实体提取和线索追踪
    """
    
    def __init__(self):
        self.tracker = ThreadTracker()
    
    def analyze(self, chapters: List[Tuple[int, str, str]], novel_id: str) -> Dict:
        """
        分析小说的伏笔结构
        
        Returns:
            {
                'tracker': ThreadTracker,
                'stats': Dict,
                'highlights': List[Dict]  # 亮点线索
            }
        """
        # 处理章节
        self.tracker.process_chapters(chapters, novel_id)
        
        # 获取统计
        stats = self.tracker.get_foreshadowing_stats()
        
        # 提取亮点线索
        highlights = self._extract_highlights()
        
        return {
            'tracker': self.tracker,
            'stats': stats,
            'highlights': highlights
        }
    
    def _extract_highlights(self) -> List[Dict]:
        """提取值得关注的线索"""
        highlights = []
        
        # 1. 超长线索（跨度>50章）
        for thread in self.tracker.threads.values():
            if thread.chapter_span >= 50:
                highlights.append({
                    'type': '超长伏笔',
                    'entity': thread.entity.name,
                    'span': thread.chapter_span,
                    'events_count': len(thread.events),
                    'description': f"{thread.entity.name} 跨越 {thread.chapter_span} 章的伏笔链"
                })
        
        # 2. 完美回收的线索
        for thread in self.tracker.get_closed_threads():
            if thread.chapter_span >= 20:
                highlights.append({
                    'type': '完美回收',
                    'entity': thread.entity.name,
                    'span': thread.chapter_span,
                    'events_count': len(thread.events),
                    'description': f"{thread.entity.name} 从预埋到回收，结构完整"
                })
        
        # 3. 多次升级的线索
        for thread in self.tracker.threads.values():
            upgrade_count = sum(1 for e in thread.events if e['type'] == '升级')
            if upgrade_count >= 2:
                highlights.append({
                    'type': '多次升级',
                    'entity': thread.entity.name,
                    'span': thread.chapter_span,
                    'upgrade_count': upgrade_count,
                    'description': f"{thread.entity.name} 多次状态升级"
                })
        
        # 按重要性排序
        highlights.sort(key=lambda x: x.get('span', 0), reverse=True)
        return highlights[:10]


# 便捷函数
def analyze_foreshadowing(chapters: List[Tuple[int, str, str]], novel_id: str = "unknown") -> Dict:
    """便捷函数：分析伏笔"""
    analyzer = ForeshadowingAnalyzer()
    return analyzer.analyze(chapters, novel_id)


def extract_key_props(text: str) -> List[str]:
    """便捷函数：提取关键道具"""
    extractor = EntityExtractor()
    entities = extractor.extract_from_chapter(0, text)
    return [e.name for e in entities if e.entity_type == "prop"]
