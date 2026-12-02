"""
全量梗库自动化解构与提炼管线
基于特征提取 ── 语义理解 ── 模式聚类 ── 技法沉淀的完整工程
"""
import re
import json
import logging
from typing import List, Dict, Optional, Tuple, Any
from dataclasses import dataclass, field, asdict
from collections import defaultdict
import hashlib

from app.services.meme_clustering import MemeDistillationPipeline
from app.services.meme_filter import MemeFilterPipeline, FilteredMeme

logger = logging.getLogger(__name__)


@dataclass
class MemeInstance:
    """单个梗实例"""
    meme_name: str
    category: str  # 剧情梗 / 人设梗 / 关系互动梗 / 世界观梗 / 符号梗 / 生理套路梗
    trigger_condition: str
    emotional_curve: str
    cliché_level: int  # 1-5星
    text_evidence: str
    source_location: str  # 章节位置
    confidence: float = 1.0  # 置信度
    engine: str = "unknown"  # 识别引擎: regex/ac/dependency/llm
    metadata: Dict = field(default_factory=dict)


@dataclass
class SceneChunk:
    """场景切片"""
    text: str
    start_pos: int
    end_pos: int
    chapter: Optional[str] = None
    scene_type: str = "normal"  # normal/dialogue/action/description
    keywords: List[str] = field(default_factory=list)


@dataclass
class TechniqueCard:
    """技法卡（抽象模板）"""
    name: str
    category: str
    abstract_pattern: str  # 脱去具体角色的骨架描述
    typical_triggers: List[str]  # 典型触发条件
    emotional_arc: str
    usage_frequency: int = 0
    source_examples: List[str] = field(default_factory=list)
    variations: List[str] = field(default_factory=list)


class SemanticChunker:
    """
    模块一：智能文本预处理与语义切片
    
    核心逻辑：
    1. 段落重组：移除噪声（广告、多余空行）
    2. 场景边界识别：基于规则检测场景切换
    3. 重叠滑动窗口：1000-3000字，15%重叠度
    """
    
    # 场景切换标记
    SCENE_MARKERS = [
        r'[-–—~～]{3,}',  # 分割线
        r'\n\s*第[一二三四五六七八九十百千万\d]+章',  # 新章节
        r'\n\s*\d{1,2}[:：]\d{2}',  # 时间标记
        r'（场景转换|画面切换|与此同时|另一边）',
        r'\n\s*[\u4e00-\u9fa5]{2,4}[:：]',  # 地点标记（如：京城：）
    ]
    
    # 噪声模式
    NOISE_PATTERNS = [
        r'番茄小说[下载]*[客户端]*',
        r'下载.*APP',
        r'关注.*公众号',
        r'QQ群[：:]\d+',
        r'\[.*广告.*\]',
        r'本章完',
        r'求收藏.*求推荐',
    ]
    
    def __init__(self, chunk_size: int = 2000, overlap_ratio: float = 0.15):
        self.chunk_size = chunk_size
        self.overlap = int(chunk_size * overlap_ratio)
        self.scene_pattern = re.compile('|'.join(self.SCENE_MARKERS), re.MULTILINE)
        self.noise_pattern = re.compile('|'.join(self.NOISE_PATTERNS))
    
    def clean_text(self, text: str) -> str:
        """清洗文本，移除噪声"""
        # 移除噪声
        text = self.noise_pattern.sub('', text)
        # 规范化空白
        text = re.sub(r'\n{3,}', '\n\n', text)
        text = re.sub(r'[ \t]+', ' ', text)
        return text.strip()
    
    def detect_scene_boundaries(self, text: str) -> List[int]:
        """检测场景边界位置"""
        boundaries = [0]  # 开头
        for match in self.scene_pattern.finditer(text):
            pos = match.start()
            if pos > boundaries[-1] + 100:  # 避免太近的边界
                boundaries.append(pos)
        return boundaries
    
    def chunk(self, text: str, chapter: Optional[str] = None) -> List[SceneChunk]:
        """
        语义切片主函数
        
        策略：
        1. 先检测场景边界
        2. 在每个场景内使用滑动窗口
        3. 确保切片大小在 1000-3000 字之间
        """
        text = self.clean_text(text)
        boundaries = self.detect_scene_boundaries(text)
        
        chunks = []
        for i, start in enumerate(boundaries):
            end = boundaries[i + 1] if i + 1 < len(boundaries) else len(text)
            scene_text = text[start:end]
            
            # 如果场景太短，直接作为一个切片
            if len(scene_text) <= self.chunk_size:
                chunks.append(SceneChunk(
                    text=scene_text,
                    start_pos=start,
                    end_pos=end,
                    chapter=chapter,
                    scene_type=self._classify_scene(scene_text)
                ))
            else:
                # 长场景使用滑动窗口
                scene_chunks = self._sliding_window(scene_text, start, chapter)
                chunks.extend(scene_chunks)
        
        return chunks
    
    def _sliding_window(self, text: str, offset: int, chapter: Optional[str]) -> List[SceneChunk]:
        """滑动窗口切片"""
        chunks = []
        start = 0
        
        while start < len(text):
            end = min(start + self.chunk_size, len(text))
            
            # 尝试在句子边界处结束
            if end < len(text):
                # 找最近的句号、问号、感叹号
                for punct in ['。', '？', '！', '」', '"', '\n']:
                    pos = text.rfind(punct, start + self.chunk_size - 200, end + 100)
                    if pos > 0:
                        end = pos + 1
                        break
            
            chunk_text = text[start:end]
            chunks.append(SceneChunk(
                text=chunk_text,
                start_pos=offset + start,
                end_pos=offset + end,
                chapter=chapter,
                scene_type=self._classify_scene(chunk_text)
            ))
            
            # 滑动窗口（考虑重叠）
            start = end - self.overlap
            if start >= len(text) - 100:  # 避免过小的尾部
                break
        
        return chunks
    
    def _classify_scene(self, text: str) -> str:
        """分类场景类型"""
        dialogue_ratio = len(re.findall(r'[「"\'"]', text)) / max(len(text), 1)
        action_markers = len(re.findall(r'[拳打脚踢飞跑走说看听]', text))
        
        if dialogue_ratio > 0.1:
            return "dialogue"
        elif action_markers > len(text) * 0.05:
            return "action"
        elif len(re.findall(r'[是的有在着]', text)) > len(text) * 0.1:
            return "description"
        return "normal"


class RegexMemeEngine:
    """
    模块二-1：正则匹配引擎
    识别符号梗、排版修辞梗
    """
    
    PATTERNS = {
        '括号吐槽': {
            'pattern': r'[（\(][即答|震声|划掉|大雾|才怪|指.*?|.*?][\)）]',
            'category': '符号梗',
            'emotional_curve': '幽默/解构',
            'cliché_level': 2
        },
        '删除线吐槽': {
            'pattern': r'~~.*?~~',
            'category': '符号梗',
            'emotional_curve': '幽默/自嘲',
            'cliché_level': 2
        },
        '情绪张力过载': {
            'pattern': r'[!！?？]{3,}',
            'category': '符号梗',
            'emotional_curve': '震惊/激动',
            'cliché_level': 3
        },
        '内心OS': {
            'pattern': r'[（\(].*?(?:心想|暗道|腹诽|吐槽).*?[\)）]',
            'category': '符号梗',
            'emotional_curve': '内心戏',
            'cliché_level': 2
        },
        '弹幕式吐槽': {
            'pattern': r'【.*?】',
            'category': '符号梗',
            'emotional_curve': '幽默/打破第四墙',
            'cliché_level': 3
        },
        '重复强调': {
            'pattern': r'(.{1,4})\1{2,}',
            'category': '修辞梗',
            'emotional_curve': '强调/夸张',
            'cliché_level': 3
        }
    }
    
    def __init__(self):
        self.compiled_patterns = {
            name: re.compile(config['pattern'])
            for name, config in self.PATTERNS.items()
        }
    
    def scan(self, chunk: SceneChunk) -> List[MemeInstance]:
        """扫描文本中的正则梗"""
        memes = []
        for meme_name, config in self.PATTERNS.items():
            pattern = self.compiled_patterns[meme_name]
            for match in pattern.finditer(chunk.text):
                memes.append(MemeInstance(
                    meme_name=meme_name,
                    category=config['category'],
                    trigger_condition=f"文本中出现{meme_name}标记",
                    emotional_curve=config['emotional_curve'],
                    cliché_level=config['cliché_level'],
                    text_evidence=match.group()[:100],
                    source_location=f"{chunk.chapter or '未知章节'}@{chunk.start_pos}",
                    confidence=0.9,
                    engine='regex'
                ))
        return memes


class ACMemeEngine:
    """
    模块二-2：AC自动机词典匹配引擎
    识别网络热梗、经典网文金句
    """
    
    # 基础梗词典（可扩展）
    MEME_DICTIONARY = {
        # 经典退婚流
        '三十年河东': {'category': '剧情梗', 'meme_name': '莫欺少年穷', 'cliché_level': 5},
        '莫欺少年穷': {'category': '剧情梗', 'meme_name': '莫欺少年穷', 'cliché_level': 5},
        '退婚': {'category': '剧情梗', 'meme_name': '退婚流', 'cliché_level': 4},
        '休书': {'category': '剧情梗', 'meme_name': '退婚流', 'cliché_level': 4},
        
        # 身体反应套路
        '倒吸一口凉气': {'category': '生理套路梗', 'meme_name': '震惊体', 'cliché_level': 4},
        '虎躯一震': {'category': '生理套路梗', 'meme_name': '震惊体', 'cliché_level': 4},
        '瞳孔一缩': {'category': '生理套路梗', 'meme_name': '震惊体', 'cliché_level': 3},
        '倒吸一口冷气': {'category': '生理套路梗', 'meme_name': '震惊体', 'cliché_level': 4},
        
        # 迪化流
        '深不可测': {'category': '人设梗', 'meme_name': '迪化脑补', 'cliché_level': 3},
        '定有深意': {'category': '人设梗', 'meme_name': '迪化脑补', 'cliché_level': 3},
        '高人': {'category': '人设梗', 'meme_name': '迪化脑补', 'cliché_level': 2},
        
        # 拍卖会套路
        '破铜烂铁': {'category': '剧情梗', 'meme_name': '捡漏流', 'cliché_level': 3},
        '不识货': {'category': '剧情梗', 'meme_name': '捡漏流', 'cliché_level': 3},
        '生锈': {'category': '剧情梗', 'meme_name': '捡漏流', 'cliché_level': 3},
        
        # 网络热梗
        '疯狂星期四': {'category': '网络热梗', 'meme_name': '玩梗', 'cliché_level': 1},
        '小卡拉米': {'category': '网络热梗', 'meme_name': '玩梗', 'cliché_level': 1},
        '绝绝子': {'category': '网络热梗', 'meme_name': '玩梗', 'cliché_level': 2},
        'yyds': {'category': '网络热梗', 'meme_name': '玩梗', 'cliché_level': 2},
        
        # 打脸流
        '打脸': {'category': '剧情梗', 'meme_name': '打脸流', 'cliché_level': 3},
        '真香': {'category': '剧情梗', 'meme_name': '打脸流', 'cliché_level': 2},
        '跪舔': {'category': '剧情梗', 'meme_name': '地位反转', 'cliché_level': 3},
        
        # 系统流
        '系统提示': {'category': '世界观梗', 'meme_name': '系统流', 'cliché_level': 2},
        '叮！': {'category': '世界观梗', 'meme_name': '系统流', 'cliché_level': 3},
        '任务完成': {'category': '世界观梗', 'meme_name': '系统流', 'cliché_level': 2},
    }
    
    def __init__(self):
        self.dictionary = self.MEME_DICTIONARY
        # 简单实现：使用字典查找（生产环境可用 pyahocorasick）
        self.sorted_keys = sorted(self.dictionary.keys(), key=len, reverse=True)
    
    def scan(self, chunk: SceneChunk) -> List[MemeInstance]:
        """扫描文本中的词典梗"""
        memes = []
        text = chunk.text
        
        for keyword in self.sorted_keys:
            if keyword in text:
                config = self.dictionary[keyword]
                # 计算出现次数
                count = text.count(keyword)
                
                for _ in range(min(count, 3)):  # 限制同一关键词的重复记录
                    # 找到上下文
                    idx = text.find(keyword)
                    context_start = max(0, idx - 30)
                    context_end = min(len(text), idx + len(keyword) + 30)
                    context = text[context_start:context_end]
                    
                    memes.append(MemeInstance(
                        meme_name=config['meme_name'],
                        category=config['category'],
                        trigger_condition=f"文本中出现关键词'{keyword}'",
                        emotional_curve='根据上下文判断',
                        cliché_level=config['cliché_level'],
                        text_evidence=context,
                        source_location=f"{chunk.chapter or '未知章节'}@{chunk.start_pos}",
                        confidence=0.85,
                        engine='ac_dict',
                        metadata={'keyword': keyword}
                    ))
        
        return memes


class DependencyMemeEngine:
    """
    模块二-3：依存句法分析引擎
    识别生理/身体反应套路的结构模式
    
    特征公式：[动词] + [数量/限度词] + [生理/身体部位/自然现象]
    """
    
    # 模式定义
    PATTERNS = [
        {
            'name': '身体反应套路',
            'verb_pattern': r'(倒吸|虎躯|瞳孔|眼皮|嘴角|额头|后背|浑身|全身|心中|心底)',
            'quantifier_pattern': r'(一|两|几|数|微微|猛然|骤然|突然|不禁|忍不住)',
            'noun_pattern': r'(震|缩|跳|抽|抖|颤|冷|热|汗|凉气|冷气|冷汗|寒意|怒意|杀意)',
            'category': '生理套路梗',
            'emotional_curve': '震惊/恐惧/愤怒',
            'cliché_level': 3
        },
        {
            'name': '动作套路',
            'verb_pattern': r'(脚|手|身|头|眼|眉)',
            'quantifier_pattern': r'(一|微微|轻轻|猛然|骤然)',
            'noun_pattern': r'(动|闪|转|抬|低|皱|挑|瞪)',
            'category': '生理套路梗',
            'emotional_curve': '警觉/反应',
            'cliché_level': 3
        }
    ]
    
    def __init__(self):
        self.compiled_patterns = []
        for p in self.PATTERNS:
            self.compiled_patterns.append({
                **p,
                'regex': re.compile(
                    f"{p['verb_pattern']}{p['quantifier_pattern']}*{p['noun_pattern']}",
                    re.MULTILINE
                )
            })
    
    def scan(self, chunk: SceneChunk) -> List[MemeInstance]:
        """扫描句法模式"""
        memes = []
        text = chunk.text
        
        for pattern in self.compiled_patterns:
            for match in pattern['regex'].finditer(text):
                evidence = match.group()
                # 获取上下文
                start = max(0, match.start() - 20)
                end = min(len(text), match.end() + 20)
                context = text[start:end]
                
                memes.append(MemeInstance(
                    meme_name=pattern['name'],
                    category=pattern['category'],
                    trigger_condition=f"检测到句法模式: {evidence}",
                    emotional_curve=pattern['emotional_curve'],
                    cliché_level=pattern['cliché_level'],
                    text_evidence=context,
                    source_location=f"{chunk.chapter or '未知章节'}@{chunk.start_pos}",
                    confidence=0.75,
                    engine='dependency'
                ))
        
        return memes


class MemePipeline:
    """
    全量梗库管线主类
    整合所有引擎，提供统一的分析接口
    """
    
    def __init__(self, use_clustering: bool = True, use_filter: bool = True):
        self.chunker = SemanticChunker(chunk_size=2000, overlap_ratio=0.15)
        self.regex_engine = RegexMemeEngine()
        self.ac_engine = ACMemeEngine()
        self.dependency_engine = DependencyMemeEngine()
        self.use_clustering = use_clustering
        self.use_filter = use_filter
        self.distillation_pipeline = MemeDistillationPipeline() if use_clustering else None
        self.filter_pipeline = MemeFilterPipeline() if use_filter else None
    
    def analyze_novel(self, text: str, novel_id: str, chapter: Optional[str] = None) -> Dict:
        """
        分析单本小说
        
        Returns:
            {
                'novel_id': str,
                'total_chunks': int,
                'memes': List[MemeInstance],
                'statistics': Dict,
                'technique_cards': List[TechniqueCard]
            }
        """
        logger.info(f"开始分析小说: {novel_id}")
        
        # 1. 语义切片
        chunks = self.chunker.chunk(text, chapter)
        logger.info(f"切片完成: {len(chunks)} 个场景")
        
        # 2. 多引擎扫描
        all_memes = []
        for i, chunk in enumerate(chunks):
            if i % 50 == 0:
                logger.info(f"扫描进度: {i}/{len(chunks)}")
            
            # 正则引擎
            all_memes.extend(self.regex_engine.scan(chunk))
            
            # AC词典引擎
            all_memes.extend(self.ac_engine.scan(chunk))
            
            # 依存句法引擎
            all_memes.extend(self.dependency_engine.scan(chunk))
        
        logger.info(f"扫描完成，发现 {len(all_memes)} 个梗实例")
        
        # 3. 过滤管线（熟语保护/元词汇/实体锚定/事件去重）
        filter_result = {}
        if self.use_filter and self.filter_pipeline and len(all_memes) > 0:
            logger.info("开始过滤管线...")
            # 转换为 FilteredMeme
            filtered_memes = [
                FilteredMeme(
                    meme_name=m.meme_name,
                    category=m.category,
                    trigger_condition=m.trigger_condition,
                    emotional_curve=m.emotional_curve,
                    cliché_level=m.cliché_level,
                    text_evidence=m.text_evidence,
                    source_location=m.source_location,
                    confidence=m.confidence,
                    engine=m.engine,
                    metadata=getattr(m, 'metadata', {}),
                )
                for m in all_memes
            ]
            filter_result = self.filter_pipeline.filter(
                filtered_memes,
                full_text=text,
                auto_detect_protagonist=True,
            )
            # 用过滤后的结果替换原始列表
            all_memes = [
                MemeInstance(
                    meme_name=m.meme_name,
                    category=m.category,
                    trigger_condition=m.trigger_condition,
                    emotional_curve=m.emotional_curve,
                    cliché_level=m.cliché_level,
                    text_evidence=m.text_evidence,
                    source_location=m.source_location,
                    confidence=m.confidence,
                    engine=m.engine,
                    metadata={'is_meta': m.is_meta, 'is_dialogue': m.is_dialogue,
                              'is_protagonist': m.is_protagonist, 'references': m.references},
                )
                for m in filter_result['filtered_memes']
            ]
            logger.info(f"过滤完成: {filter_result['statistics']['total_input']} → {filter_result['statistics']['total_output']}")
        
        # 4. 统计
        statistics = self._calculate_statistics(all_memes)
        
        # 合并过滤统计
        if filter_result:
            statistics['filter_stats'] = filter_result['statistics']
            statistics['protagonist'] = filter_result.get('protagonist', '未检测到')
        
        # 5. 聚类与蒸馏（如果启用）
        clustering_result = {}
        if self.use_clustering and self.distillation_pipeline and len(all_memes) >= 2:
            logger.info("开始聚类与蒸馏...")
            # 转换 MemeInstance 为字典
            meme_dicts = [
                {
                    'meme_name': m.meme_name,
                    'category': m.category,
                    'trigger_condition': m.trigger_condition,
                    'emotional_curve': m.emotional_curve,
                    'cliché_level': m.cliché_level,
                    'text_evidence': m.text_evidence,
                    'source_location': m.source_location,
                    'confidence': m.confidence,
                    'engine': m.engine
                }
                for m in all_memes
            ]
            clustering_result = self.distillation_pipeline.distill(meme_dicts)
            logger.info(f"聚类完成: {clustering_result['statistics']['total_clusters']} 个聚类")
        
        # 6. 生成技法卡（使用聚类结果或简单版本）
        if clustering_result and 'technique_cards' in clustering_result:
            technique_cards = [
                TechniqueCard(
                    name=card['name'],
                    category=card['category'],
                    abstract_pattern=card['abstract_pattern'],
                    typical_triggers=card['typical_triggers'],
                    emotional_arc=card['emotional_arc'],
                    usage_frequency=card['usage_frequency'],
                    source_examples=[card['center_example']],
                    variations=card.get('variations', [])
                )
                for card in clustering_result['technique_cards']
            ]
        else:
            technique_cards = self._generate_technique_cards(all_memes)
        
        return {
            'novel_id': novel_id,
            'total_chunks': len(chunks),
            'memes': all_memes,
            'statistics': statistics,
            'technique_cards': technique_cards,
            'clustering': clustering_result
        }
    
    def _calculate_statistics(self, memes: List[MemeInstance]) -> Dict:
        """计算统计信息"""
        if not memes:
            return {}
        
        category_count = defaultdict(int)
        engine_count = defaultdict(int)
        meme_name_count = defaultdict(int)
        
        for meme in memes:
            category_count[meme.category] += 1
            engine_count[meme.engine] += 1
            meme_name_count[meme.meme_name] += 1
        
        return {
            'total_memes': len(memes),
            'category_distribution': dict(category_count),
            'engine_distribution': dict(engine_count),
            'top_memes': sorted(meme_name_count.items(), key=lambda x: -x[1])[:10],
            'avg_cliché_level': sum(m.cliché_level for m in memes) / len(memes)
        }
    
    def _generate_technique_cards(self, memes: List[MemeInstance]) -> List[TechniqueCard]:
        """生成技法卡（基于聚类的简化版本）"""
        # 按梗名称分组
        meme_groups = defaultdict(list)
        for meme in memes:
            meme_groups[meme.meme_name].append(meme)
        
        cards = []
        for meme_name, instances in meme_groups.items():
            if len(instances) >= 2:  # 至少出现2次才生成技法卡
                card = TechniqueCard(
                    name=meme_name,
                    category=instances[0].category,
                    abstract_pattern=self._abstract_pattern(instances),
                    typical_triggers=list(set(m.trigger_condition for m in instances))[:5],
                    emotional_arc=instances[0].emotional_curve,
                    usage_frequency=len(instances),
                    source_examples=[m.text_evidence[:50] for m in instances[:3]]
                )
                cards.append(card)
        
        # 按使用频率排序
        cards.sort(key=lambda x: -x.usage_frequency)
        return cards[:50]  # 限制数量
    
    def _abstract_pattern(self, instances: List[MemeInstance]) -> str:
        """从具体实例中提取抽象模式"""
        # 简单实现：使用第一个实例的触发条件
        if instances:
            return f"[{instances[0].category}] {instances[0].trigger_condition}"
        return "未知模式"


# 便捷函数
def analyze_text(text: str, novel_id: str = "unknown") -> Dict:
    """便捷函数：分析文本"""
    pipeline = MemePipeline()
    return pipeline.analyze_novel(text, novel_id)
