"""
梗库分析过滤器管线（MemeFilterPipeline）

针对四大诊断问题的优化：
1. 字面吐槽过滤 — 区分"提及(Mention)"与"使用(Use)"
2. 熟语保护 — 防止成语/俗语中的字面词触发误报
3. 实体锚定 — 主角绑定，防止配角行为被误判
4. 事件级去重 — 同一事件高频重复触发合并

目标：将 ~1500 个原始匹配浓缩为 ~150-200 个高质量技法卡
"""
import re
import logging
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass, field
from collections import defaultdict

logger = logging.getLogger(__name__)


@dataclass
class FilteredMeme:
    """过滤后的梗实例"""
    meme_name: str
    category: str
    trigger_condition: str
    emotional_curve: str
    cliché_level: int
    text_evidence: str
    source_location: str
    confidence: float
    engine: str
    # 新增字段
    is_meta: bool = False          # 是否为元叙事/吐槽
    is_dialogue: bool = False      # 是否为角色台词提及
    is_protagonist: bool = False   # 是否与主角相关
    event_id: Optional[str] = None # 事件级聚类ID
    references: List[str] = field(default_factory=list)  # 关联提及点


class IdiomProtector:
    """
    熟语保护层（诊断3修复）
    防止成语/俗语中的字面词触发特定的西方或现代热梗分类
    """
    
    # 中文成语与经典俗语保护库（强制不分词）
    PROTECTED_IDIOMS = [
        "好言难劝该死的鬼",
        "该死的家伙",
        "该死的混蛋",
        "该死的天气",
        "该死的气候",
        "该死的运气",
        "该死的规矩",
        "该死的命运",
        "该死的世道",
        "该死的病",
        "该死的痛",
        "该死的穷",
        "该死的鬼天气",
        "该死的破车",
        "该死的破手机",
        "该死的破系统",
        "该死的破玩意",
        "该死的破地方",
        "该死的破学校",
        "该死的破公司",
        "该死的破房子",
        "该死的破路",
        "该死的破鞋",
        "该死的破网",
        "该死的破电脑",
        "该死的破手机",
        "该死的破键盘",
        "该死的破鼠标",
        "该死的破桌子",
        "该死的破椅子",
        "该死的破床",
        "该死的破灯",
        "该死的破门",
        "该死的破窗",
        "该死的破墙",
        "该死的破地板",
        "该死的破天花板",
        "该死的破电梯",
        "该死的破楼梯",
        "该死的破水管",
        "该死的破电线",
        "该死的破管道",
        "该死的破井盖",
        "该死的破路灯",
        "该死的破红绿灯",
        "该死的破信号",
        "该死的破WiFi",
        "该死的破密码",
        "该死的破验证码",
        "该死的破广告",
        "该死的破弹窗",
        "该死的破通知",
        "该死的破提醒",
        "该死的破闹钟",
        "该死的破日历",
        "该死的破时钟",
        "该死的破手表",
        "该死的破计时器",
        "打死不认",
        "打死我也不信",
        "打死我也想不到",
        "打死我也猜不到",
        "打死我也不说",
        "打死我也不干",
        "打死我也不去",
        "打死我也不肯",
        "打死我也不敢",
        "打死我也不愿意",
        "打死我也不接受",
        "打死我也不同意",
        "打死我也不答应",
        "打死我也不承认",
        "打死我也不屈服",
        "打死我也不投降",
        "打死我也不低头",
        "打死我也不认输",
        "打死我也不后退",
        "打死我也不放弃",
        "打死我也不逃避",
        "打死我也不逃跑",
        "打死我也不离开",
        "打死我也不放手",
        "打死我也不松手",
        "打死我也不回头",
        "打死我也不后悔",
        "打死我也不改变",
        "打死我也不妥协",
        "打死我也不让步",
        "打死我也不屈服",
        "倒吸一口凉气",  # 本身是梗，但在熟语上下文中不应触发翻译腔
        "虎躯一震",
        "小卡拉米",
    ]
    
    # 翻译腔的真正判定模式（而非字面"该死"）
    REAL_TRANSLATIONESE_PATTERNS = [
        r"哦[，、]我的上帝",
        r"哦[，、]我的天",
        r"哦[，、]老天",
        r"瞧瞧[你|这].*[伙计|老兄|兄弟]",
        r"该死的[^气天候运命道病痛穷鬼世规]",
        r"我的老伙计",
        r"看在上帝的份上",
        r"以.*的名义",
        r"该死的我爱",
        r"该死的你真",
    ]
    
    def __init__(self):
        self._compiled_real = [re.compile(p) for p in self.REAL_TRANSLATIONESE_PATTERNS]
    
    def is_protected_idiom(self, text: str) -> bool:
        """检查文本是否包含受保护的熟语"""
        for idiom in self.PROTECTED_IDIOMS:
            if idiom in text:
                return True
        return False
    
    def check_translationese(self, text: str) -> Optional[Dict]:
        """
        翻译腔检测（修复后版本）
        先排除熟语，再用真正的翻译腔模式判定
        """
        # 如果包含受保护熟语，直接屏蔽
        if self.is_protected_idiom(text):
            return None
        
        # 用真正的翻译腔模式判定
        for pattern in self._compiled_real:
            if pattern.search(text):
                return {
                    "is_translationese": True,
                    "confidence": 0.85,
                    "evidence": text[:100]
                }
        return None


class MetaDialogueFilter:
    """
    元词汇与对话过滤器（诊断1、2修复）
    区分"角色口头吐槽"与"实际剧情发生"
    """
    
    # 元叙事词汇 — 表明这是在"讨论梗"而非"使用梗"
    META_WORDS = [
        "套路", "写书", "小说", "主角光环", "剧本", "听说",
        "看过", "读过", "听过", "见过", "像极了",
        "这不就是", "简直是", "跟.*一模一样",
        "搁这", "在这", "还搁这",
        "玩梗", "梗", "吐槽", "槽点",
        "什么.*流", "什么.*套路",
    ]
    
    # 对话标记模式
    DIALOGUE_PATTERNS = [
        r'["""][^"""]*{keyword}[^"""]*["""]',  # 双引号内的台词
        r'[（\(][^）\)]*{keyword}[^）\)]*[）\)]',  # 括号内的吐槽
        r'说道[：:""]\s*[^，。]*{keyword}',  # "说道：xxx梗"
        r'问道[：:""]\s*[^，。]*{keyword}',
        r'喊道[：:""]\s*[^，。]*{keyword}',
        r'冷笑[：:""]\s*[^，。]*{keyword}',
        r'嘲讽[：:""]\s*[^，。]*{keyword}',
        r'嗤笑[：:""]\s*[^，。]*{keyword}',
    ]
    
    def __init__(self):
        self._compiled_meta = [re.compile(p) for p in self.META_WORDS]
    
    def analyze(self, text: str, keyword: str) -> Dict:
        """
        分析文本中的梗关键词是"实际使用"还是"口头提及"
        
        Returns:
            {
                'is_meta': bool,        # 是否为元叙事吐槽
                'is_dialogue': bool,    # 是否在对话中
                'adjusted_category': str, # 调整后的分类
                'confidence_penalty': float, # 置信度惩罚
            }
        """
        result = {
            'is_meta': False,
            'is_dialogue': False,
            'adjusted_category': None,
            'confidence_penalty': 0.0,
        }
        
        # 1. 检查是否在对话/引号中
        for pattern_template in self.DIALOGUE_PATTERNS:
            try:
                pattern = re.compile(pattern_template.format(keyword=re.escape(keyword)))
                if pattern.search(text):
                    result['is_dialogue'] = True
                    result['confidence_penalty'] = 0.3
                    result['adjusted_category'] = 'dialogue-line'
                    break
            except re.error:
                continue
        
        # 2. 检查元叙事词汇
        for meta_pattern in self._compiled_meta:
            if meta_pattern.search(text):
                result['is_meta'] = True
                result['confidence_penalty'] = max(result['confidence_penalty'], 0.4)
                result['adjusted_category'] = 'meta-fourth-wall'
                break
        
        return result


class EntityAnchor:
    """
    实体锚定层（诊断3修复）
    将剧情梗绑定到主角实体，防止配角行为被误判
    """
    
    # 需要主角锚定的剧情梗
    ANCHORED_MEMES = {
        '金手指觉醒': {
            'protagonist_required': True,
            'action_verbs': ['觉醒', '获得', '激活', '解锁', '绑定', '开启'],
            'description': '仅当主角觉醒/获得独有外挂时判定',
        },
        '扮猪吃虎': {
            'protagonist_required': True,
            'action_verbs': ['隐藏', '暴露', '震惊', '低估', '没看出来', '没想到'],
            'description': '仅当主角隐藏实力被揭穿时判定',
        },
        '系统流': {
            'protagonist_required': True,
            'action_verbs': ['叮', '系统提示', '任务完成', '奖励'],
            'description': '仅当主角的系统提示时判定',
        },
        '退婚流': {
            'protagonist_required': True,
            'action_verbs': ['退婚', '解除婚约', '撕毁', '休书'],
            'description': '仅当主角被退婚时判定',
        },
        '打脸流': {
            'protagonist_required': False,  # 任何人被打脸都算
            'action_verbs': ['打脸', '真香', '跪舔', '傻眼'],
            'description': '打脸可以是任何角色',
        },
    }
    
    def __init__(self, protagonist_names: Optional[List[str]] = None):
        """
        Args:
            protagonist_names: 主角名称列表，如果不提供则自动检测
        """
        self.protagonist_names = protagonist_names or []
        self._detected_protagonist = False
    
    def auto_detect_protagonist(self, text: str, chapters: List[str] = None) -> str:
        """
        自动检测主角名称
        策略：统计前10章中出现频率最高的专有名词（排除常见虚词）
        """
        if self.protagonist_names:
            return self.protagonist_names[0]
        
        # 简单策略：找第一个被重点描写的角色名
        # 在实际使用中，可以通过 LLM 或 NER 来检测
        sample = text[:5000] if len(text) > 5000 else text
        
        # 常见主角命名模式
        name_pattern = re.compile(r'([\u4e00-\u9fa5]{2,4})(?:说|道|想|看|笑|怒|惊|叹|冷|暗|心)')
        name_counts = defaultdict(int)
        
        for match in name_pattern.finditer(sample):
            name = match.group(1)
            # 排除常见虚词和代词
            if name not in ['自己', '什么', '怎么', '这个', '那个', '一个', '没有',
                           '可以', '已经', '因为', '所以', '但是', '不过', '虽然',
                           '如果', '就是', '不是', '还是', '或者', '而且', '然而']:
                name_counts[name] += 1
        
        if name_counts:
            # 取出现频率最高的
            top_name = max(name_counts, key=name_counts.get)
            self.protagonist_names = [top_name]
            self._detected_protagonist = True
            return top_name
        
        return "主角"
    
    def check_anchor(self, text: str, meme_name: str) -> Dict:
        """
        检查梗是否与主角绑定
        
        Returns:
            {
                'is_anchored': bool,     # 是否通过锚定检查
                'has_protagonist': bool,  # 文本中是否包含主角
                'should_downgrade': bool, # 是否应该降级
                'downgrade_category': str, # 降级后的分类
            }
        """
        result = {
            'is_anchored': True,
            'has_protagonist': False,
            'should_downgrade': False,
            'downgrade_category': None,
        }
        
        # 检查是否需要锚定
        anchor_config = self.ANCHORED_MEMES.get(meme_name)
        if not anchor_config:
            return result  # 不需要锚定的梗直接通过
        
        # 检查文本中是否包含主角
        has_protagonist = any(name in text for name in self.protagonist_names)
        result['has_protagonist'] = has_protagonist
        
        if anchor_config['protagonist_required'] and not has_protagonist:
            # 需要主角但文本中没有主角 → 降级
            result['is_anchored'] = False
            result['should_downgrade'] = True
            result['downgrade_category'] = 'worldview-setting'  # 降级为世界观设定
        else:
            # 有主角，检查是否有动作动词
            has_action = any(verb in text for verb in anchor_config['action_verbs'])
            if not has_action:
                result['is_anchored'] = False
                result['should_downgrade'] = True
                result['downgrade_category'] = 'worldview-setting'
        
        return result


class EventDeduplicator:
    """
    事件级去重器（诊断4修复）
    基于章节距离和语义相似度，合并同一事件的多次触发
    """
    
    def __init__(
        self,
        chapter_proximity: int = 10,  # 章节距离阈值（前后N章内视为同一事件）
        similarity_threshold: float = 0.7,  # 文本相似度阈值
    ):
        self.chapter_proximity = chapter_proximity
        self.similarity_threshold = similarity_threshold
    
    def deduplicate(self, memes: List[FilteredMeme]) -> List[FilteredMeme]:
        """
        事件级去重
        
        策略：
        1. 按梗名称分组
        2. 在组内按章节排序
        3. 前后N章内的相似条目合并为一条"事件主记录"
        4. 其余条目作为"关联提及点"挂载
        """
        # 按梗名称分组
        groups = defaultdict(list)
        for meme in memes:
            groups[meme.meme_name].append(meme)
        
        result = []
        
        for meme_name, group in groups.items():
            if len(group) <= 1:
                result.extend(group)
                continue
            
            # 按位置排序
            group.sort(key=lambda m: m.source_location)
            
            # 事件聚类
            event_clusters = self._cluster_events(group)
            
            # 每个事件簇只保留一条主记录
            for cluster in event_clusters:
                if len(cluster) == 1:
                    result.append(cluster[0])
                else:
                    # 保留置信度最高的作为主记录
                    main = max(cluster, key=lambda m: m.confidence)
                    # 其余作为引用
                    main.references = [
                        f"{m.source_location}" for m in cluster
                        if m.source_location != main.source_location
                    ]
                    result.append(main)
        
        return result
    
    def _cluster_events(self, memes: List[FilteredMeme]) -> List[List[FilteredMeme]]:
        """基于章节距离和文本相似度的事件聚类"""
        clusters = []
        current_cluster = [memes[0]]
        
        for i in range(1, len(memes)):
            prev = current_cluster[0]
            curr = memes[i]
            
            # 提取章节号
            prev_chapter = self._extract_chapter(prev.source_location)
            curr_chapter = self._extract_chapter(curr.source_location)
            
            # 检查章节距离
            chapter_distance = abs(curr_chapter - prev_chapter)
            
            # 检查文本相似度（简单版本：基于共同关键词）
            text_similarity = self._text_similarity(
                prev.text_evidence, curr.text_evidence
            )
            
            if chapter_distance <= self.chapter_proximity and text_similarity >= self.similarity_threshold:
                # 属于同一事件
                current_cluster.append(curr)
            else:
                # 新事件
                clusters.append(current_cluster)
                current_cluster = [curr]
        
        clusters.append(current_cluster)
        return clusters
    
    def _extract_chapter(self, location: str) -> int:
        """从位置字符串中提取章节号"""
        match = re.search(r'第(\d+)章', location)
        if match:
            return int(match.group(1))
        match = re.search(r'@(\d+)', location)
        if match:
            return int(match.group(1))
        return 0
    
    def _text_similarity(self, text1: str, text2: str) -> float:
        """简单的文本相似度计算（基于字符级 Jaccard）"""
        if not text1 or not text2:
            return 0.0
        
        set1 = set(text1[:50])  # 取前50字
        set2 = set(text2[:50])
        
        intersection = len(set1 & set2)
        union = len(set1 | set2)
        
        return intersection / union if union > 0 else 0.0


class MemeFilterPipeline:
    """
    梗库过滤器管线（整合四大过滤器）
    
    处理流程：
    1. 熟语保护 → 屏蔽成语误报
    2. 元词汇/对话过滤 → 区分吐槽与实际剧情
    3. 实体锚定 → 绑定主角
    4. 事件级去重 → 合并重复触发
    """
    
    def __init__(
        self,
        protagonist_names: Optional[List[str]] = None,
        chapter_proximity: int = 10,
    ):
        self.idiom_protector = IdiomProtector()
        self.meta_filter = MetaDialogueFilter()
        self.entity_anchor = EntityAnchor(protagonist_names)
        self.deduplicator = EventDeduplicator(chapter_proximity=chapter_proximity)
    
    def filter(
        self,
        memes: List[FilteredMeme],
        full_text: str = "",
        auto_detect_protagonist: bool = True,
    ) -> Dict:
        """
        执行完整过滤管线
        
        Args:
            memes: 原始梗实例列表
            full_text: 完整小说文本（用于自动检测主角）
            auto_detect_protagonist: 是否自动检测主角
            
        Returns:
            {
                'filtered_memes': List[FilteredMeme],
                'statistics': Dict,
                'protagonist': str,
            }
        """
        logger.info(f"开始过滤 {len(memes)} 个梗实例")
        
        # 自动检测主角
        if auto_detect_protagonist and full_text:
            protagonist = self.entity_anchor.auto_detect_protagonist(full_text)
            logger.info(f"自动检测主角: {protagonist}")
        elif self.entity_anchor.protagonist_names:
            protagonist = self.entity_anchor.protagonist_names[0]
        else:
            protagonist = "未检测到"
        
        stats = {
            'total_input': len(memes),
            'filtered_idiom': 0,
            'filtered_meta': 0,
            'filtered_dialogue': 0,
            'filtered_entity': 0,
            'deduplicated': 0,
            'total_output': 0,
        }
        
        filtered = []
        
        for meme in memes:
            # 1. 熟语保护检查
            if self._check_idiom(meme):
                stats['filtered_idiom'] += 1
                continue
            
            # 2. 元词汇/对话过滤
            meta_result = self._check_meta(meme)
            if meta_result['is_meta']:
                meme.is_meta = True
                meme.category = meta_result.get('adjusted_category', meme.category)
                meme.confidence *= (1 - meta_result['confidence_penalty'])
                stats['filtered_meta'] += 1
                # 元叙事吐槽仍然保留但降级
            elif meta_result['is_dialogue']:
                meme.is_dialogue = True
                meme.category = meta_result.get('adjusted_category', meme.category)
                meme.confidence *= (1 - meta_result['confidence_penalty'])
                stats['filtered_dialogue'] += 1
                # 对话提及仍然保留但降级
            
            # 3. 实体锚定检查
            anchor_result = self.entity_anchor.check_anchor(
                meme.text_evidence, meme.meme_name
            )
            meme.is_protagonist = anchor_result['has_protagonist']
            
            if anchor_result['should_downgrade']:
                meme.category = anchor_result['downgrade_category']
                meme.confidence *= 0.6
                stats['filtered_entity'] += 1
            
            # 4. 置信度过低的直接过滤（降级后的配角事件通常在0.5以下）
            if meme.confidence < 0.5:
                continue
            
            filtered.append(meme)
        
        # 5. 事件级去重
        before_dedup = len(filtered)
        filtered = self.deduplicator.deduplicate(filtered)
        stats['deduplicated'] = before_dedup - len(filtered)
        
        stats['total_output'] = len(filtered)
        
        logger.info(
            f"过滤完成: {stats['total_input']} → {stats['total_output']} "
            f"(熟语屏蔽:{stats['filtered_idiom']}, "
            f"元叙事:{stats['filtered_meta']}, "
            f"对话降级:{stats['filtered_dialogue']}, "
            f"实体降级:{stats['filtered_entity']}, "
            f"去重:{stats['deduplicated']})"
        )
        
        return {
            'filtered_memes': filtered,
            'statistics': stats,
            'protagonist': protagonist,
        }
    
    def _check_idiom(self, meme: FilteredMeme) -> bool:
        """检查是否为熟语误报"""
        # 翻译腔特殊处理
        if '翻译腔' in meme.meme_name or 'stylistic-parody' in meme.category:
            result = self.idiom_protector.check_translationese(meme.text_evidence)
            if result is None:
                return True  # 屏蔽误报
        
        # 通用熟语保护
        return self.idiom_protector.is_protected_idiom(meme.text_evidence)
    
    def _check_meta(self, meme: FilteredMeme) -> Dict:
        """检查是否为元叙事/对话"""
        # 找到触发关键词
        keyword = meme.meme_name
        if len(keyword) > 6:
            # 如果梗名称太长，尝试用前几个字
            keyword = keyword[:4]
        
        # 如果梗名称不在文本中，尝试用 metadata 中的关键词
        if keyword not in meme.text_evidence and hasattr(meme, 'metadata'):
            kw = meme.metadata.get('keyword', '')
            if kw and kw in meme.text_evidence:
                keyword = kw
        
        if keyword in meme.text_evidence:
            return self.meta_filter.analyze(meme.text_evidence, keyword)
        
        return {
            'is_meta': False,
            'is_dialogue': False,
            'adjusted_category': None,
            'confidence_penalty': 0.0,
        }
