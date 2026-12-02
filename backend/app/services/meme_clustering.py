"""
模块三：向量聚类与无监督去噪（Clustering & Distillation）

核心流程：
1. 向量嵌入（Vector Embedding）- 使用 sentence-transformers
2. 无监督密度聚类（DBSCAN）
3. 提炼为抽象技法卡（Technique Card）
"""
import re
import json
import logging
from typing import List, Dict, Optional, Tuple, Set
from dataclasses import dataclass, field
from collections import defaultdict
import numpy as np

# sklearn 惰性导入以加速系统启动
_DBSCAN = None
_cosine_similarity = None

def _get_dbscan(*args, **kwargs):
    global _DBSCAN
    if _DBSCAN is None:
        from sklearn.cluster import DBSCAN as _cls
        _DBSCAN = _cls
    return _DBSCAN(*args, **kwargs)

def _get_cosine_similarity():
    global _cosine_similarity
    if _cosine_similarity is None:
        from sklearn.metrics.pairwise import cosine_similarity as _fn
        _cosine_similarity = _fn
    return _cosine_similarity

logger = logging.getLogger(__name__)


@dataclass
class MemeCluster:
    """梗聚类"""
    cluster_id: int
    meme_name: str
    category: str
    instances: List[Dict]  # 聚类中的梗实例
    center_text: str  # 聚类中心文本（代表性示例）
    abstract_pattern: str  # 抽象模式描述
    emotional_arc: str
    usage_frequency: int
    confidence: float  # 聚类置信度
    variations: List[str] = field(default_factory=list)  # 变体表达


class SimpleEmbeddingModel:
    """
    简化版嵌入模型
    使用基于词频的TF-IDF + 简单语义特征
    生产环境可替换为 sentence-transformers
    """
    
    def __init__(self, vector_size: int = 128):
        self.vector_size = vector_size
        # 预定义语义特征词
        self.semantic_features = {
            # 情绪特征
            '震惊': ['震惊', '惊讶', '不可思议', '骇然', '骇然失色', '大惊失色', '目瞪口呆'],
            '愤怒': ['愤怒', '怒火', '暴怒', '怒不可遏', '咬牙切齿', '怒火中烧'],
            '喜悦': ['欣喜', '狂喜', '大喜', '喜出望外', '眉开眼笑', '心花怒放'],
            '恐惧': ['恐惧', '害怕', '惊恐', '胆寒', '毛骨悚然', '不寒而栗'],
            '悲伤': ['悲伤', '悲痛', '哀伤', '泪流满面', '泣不成声', '肝肠寸断'],
            
            # 动作特征
            '身体反应': ['倒吸', '虎躯', '瞳孔', '眼皮', '嘴角', '额头', '冷汗', '颤抖'],
            '战斗': ['出手', '攻击', '反击', '一招', '击败', '秒杀', '碾压'],
            '对话': ['说道', '问道', '回答', '冷笑', '嘲讽', '赞叹'],
            
            # 场景特征
            '退婚': ['退婚', '休书', '配不上', '废物', '解除婚约', '撕毁'],
            '拍卖会': ['拍卖', '竞价', '出价', '拍下', '不识货', '破铜烂铁'],
            '系统': ['系统', '叮', '任务', '奖励', '宿主', '绑定'],
            '迪化': ['深不可测', '定有深意', '高人', '深谋远虑', '大智若愚'],
            
            # 修辞特征
            '强调': ['真的', '确实', '绝对', '一定', '必须', '肯定'],
            '转折': ['但是', '然而', '不过', '却', '反而', '竟然'],
            '递进': ['而且', '甚至', '更', '越发', '越来越'],
        }
        
        # 构建特征词到索引的映射
        self.feature_words = []
        for category, words in self.semantic_features.items():
            self.feature_words.extend(words)
        self.feature_to_idx = {word: idx for idx, word in enumerate(self.feature_words)}
    
    def encode(self, texts: List[str]) -> np.ndarray:
        """
        将文本列表编码为向量
        
        Args:
            texts: 文本列表
            
        Returns:
            向量矩阵 (n_samples, n_features)
        """
        vectors = []
        for text in texts:
            vector = self._text_to_vector(text)
            vectors.append(vector)
        return np.array(vectors)
    
    def _text_to_vector(self, text: str) -> np.ndarray:
        """单文本向量化"""
        # 初始化向量
        vector = np.zeros(len(self.feature_words))
        
        # 统计特征词出现
        for word, idx in self.feature_to_idx.items():
            count = text.count(word)
            if count > 0:
                vector[idx] = count
        
        # 添加统计特征
        stats = self._extract_stats(text)
        
        # 归一化
        norm = np.linalg.norm(vector)
        if norm > 0:
            vector = vector / norm
        
        return vector
    
    def _extract_stats(self, text: str) -> Dict:
        """提取统计特征"""
        return {
            'length': len(text),
            'dialogue_ratio': len(re.findall(r'["\'"]', text)) / max(len(text), 1),
            'punctuation_density': len(re.findall(r'[，。！？；]', text)) / max(len(text), 1),
            'exclamation_ratio': len(re.findall(r'[!！]', text)) / max(len(text), 1),
        }
    
    def similarity(self, text1: str, text2: str) -> float:
        """计算两个文本的相似度"""
        vec1 = self._text_to_vector(text1).reshape(1, -1)
        vec2 = self._text_to_vector(text2).reshape(1, -1)
        return _get_cosine_similarity()(vec1, vec2)[0][0]


class MemeClusteringEngine:
    """
    梗聚类引擎
    使用 DBSCAN 进行密度聚类
    """
    
    def __init__(
        self,
        eps: float = 0.6,  # DBSCAN 邻域半径
        min_samples: int = 2,  # 最小样本数
        vector_size: int = 128
    ):
        self.embedding_model = SimpleEmbeddingModel(vector_size)
        self.eps = eps
        self.min_samples = min_samples
        self.dbscan = _get_dbscan(eps=eps, min_samples=min_samples, metric='cosine')
    
    def cluster_memes(self, memes: List[Dict]) -> List[MemeCluster]:
        """
        对梗实例进行聚类
        
        Args:
            memes: 梗实例列表
            
        Returns:
            聚类列表
        """
        if not memes:
            return []
        
        # 按梗名称分组聚类
        meme_groups = defaultdict(list)
        for meme in memes:
            meme_groups[meme['meme_name']].append(meme)
        
        all_clusters = []
        
        for meme_name, instances in meme_groups.items():
            if len(instances) < self.min_samples:
                # 样本太少，直接作为一个聚类
                cluster = self._create_single_cluster(instances, meme_name)
                all_clusters.append(cluster)
            else:
                # 进行 DBSCAN 聚类
                clusters = self._dbscan_cluster(instances, meme_name)
                all_clusters.extend(clusters)
        
        # 按使用频率排序
        all_clusters.sort(key=lambda x: -x.usage_frequency)
        return all_clusters
    
    def _dbscan_cluster(self, instances: List[Dict], meme_name: str) -> List[MemeCluster]:
        """对同一梗的实例进行 DBSCAN 聚类"""
        # 提取文本证据
        texts = [inst['text_evidence'] for inst in instances]
        
        # 编码为向量
        vectors = self.embedding_model.encode(texts)
        
        # DBSCAN 聚类
        labels = self.dbscan.fit_predict(vectors)
        
        # 按标签分组
        clusters_dict = defaultdict(list)
        noise_instances = []
        
        for idx, label in enumerate(labels):
            if label == -1:
                noise_instances.append(instances[idx])
            else:
                clusters_dict[label].append(instances[idx])
        
        # 创建聚类对象
        result_clusters = []
        
        for cluster_id, cluster_instances in clusters_dict.items():
            cluster = self._create_cluster(
                cluster_id=cluster_id,
                meme_name=meme_name,
                instances=cluster_instances,
                is_noise=False
            )
            result_clusters.append(cluster)
        
        # 处理噪声点（如果数量足够，也作为一个聚类）
        if len(noise_instances) >= self.min_samples:
            noise_cluster = self._create_cluster(
                cluster_id=-1,
                meme_name=f"{meme_name}(杂项)",
                instances=noise_instances,
                is_noise=True
            )
            result_clusters.append(noise_cluster)
        elif noise_instances:
            # 噪声点合并到最近的聚类
            for noise_inst in noise_instances:
                if result_clusters:
                    result_clusters[0].instances.append(noise_inst)
                    result_clusters[0].usage_frequency += 1
        
        return result_clusters
    
    def _create_cluster(
        self,
        cluster_id: int,
        meme_name: str,
        instances: List[Dict],
        is_noise: bool = False
    ) -> MemeCluster:
        """创建聚类对象"""
        # 找到聚类中心（与其他样本平均相似度最高的）
        center_instance = self._find_center_instance(instances)
        
        # 提取变体表达
        variations = self._extract_variations(instances)
        
        # 生成抽象模式
        abstract_pattern = self._generate_abstract_pattern(instances, meme_name)
        
        # 计算置信度
        confidence = self._calculate_cluster_confidence(instances, is_noise)
        
        return MemeCluster(
            cluster_id=cluster_id,
            meme_name=meme_name,
            category=instances[0]['category'],
            instances=instances,
            center_text=center_instance['text_evidence'] if center_instance else '',
            abstract_pattern=abstract_pattern,
            emotional_arc=instances[0]['emotional_curve'],
            usage_frequency=len(instances),
            confidence=confidence,
            variations=variations
        )
    
    def _create_single_cluster(self, instances: List[Dict], meme_name: str) -> MemeCluster:
        """为单个实例创建聚类"""
        return MemeCluster(
            cluster_id=0,
            meme_name=meme_name,
            category=instances[0]['category'],
            instances=instances,
            center_text=instances[0]['text_evidence'],
            abstract_pattern=f"[{instances[0]['category']}] {instances[0]['trigger_condition']}",
            emotional_arc=instances[0]['emotional_curve'],
            usage_frequency=len(instances),
            confidence=0.5,
            variations=[]
        )
    
    def _find_center_instance(self, instances: List[Dict]) -> Optional[Dict]:
        """找到聚类中心实例"""
        if not instances:
            return None
        
        texts = [inst['text_evidence'] for inst in instances]
        vectors = self.embedding_model.encode(texts)
        
        # 计算每个样本与其他样本的平均相似度
        similarities = _get_cosine_similarity()(vectors)
        avg_similarities = similarities.mean(axis=1)
        
        # 选择平均相似度最高的作为中心
        center_idx = np.argmax(avg_similarities)
        return instances[center_idx]
    
    def _extract_variations(self, instances: List[Dict]) -> List[str]:
        """提取变体表达"""
        # 简单的去重和提取
        seen = set()
        variations = []
        
        for inst in instances:
            text = inst['text_evidence'][:30]  # 取前30字
            # 简化为关键词
            keywords = self._extract_keywords(text)
            key = ' '.join(sorted(keywords))
            
            if key not in seen and len(variations) < 5:
                seen.add(key)
                variations.append(text)
        
        return variations
    
    def _extract_keywords(self, text: str) -> Set[str]:
        """提取关键词"""
        # 简单的关键词提取（去除停用词）
        stopwords = {'的', '了', '是', '在', '我', '有', '和', '就', '不', '人', '都', '一', '一个', '上', '也', '很', '到', '说', '要', '去', '你', '会', '着', '没有', '看', '好', '自己', '这'}
        words = re.findall(r'[\u4e00-\u9fa5]{2,4}', text)
        return set(w for w in words if w not in stopwords and len(w) >= 2)
    
    def _generate_abstract_pattern(self, instances: List[Dict], meme_name: str) -> str:
        """生成抽象模式描述"""
        category = instances[0]['category']
        
        # 根据梗类型生成不同的抽象模式
        pattern_templates = {
            '震惊体': "[角色]因[意外事件]而产生[震惊/恐惧]的生理反应，表现为[身体部位]的[剧烈反应]，用于强化读者对[事件严重性]的感知",
            '退婚流': "[弱势角色]在[公开场合]被[强势角色]羞辱/解除婚约，触发[莫欺少年穷]的复仇动机，为后续[逆袭]埋下伏笔",
            '系统流': "[系统提示音]触发，给予[主角][奖励/任务]，强化[金手指]的存在感，推动[剧情发展]",
            '迪化脑补': "[配角]对[主角行为]进行[过度解读]，将[普通行为]理解为[深谋远虑]，产生[喜剧效果/地位反差]",
            '捡漏流': "[主角]在[低级市场]以[极低代价]获得[被低估的高价值物品]，众人[不识货]，主角[暗中获利]",
            '打脸流': "[反派]对[主角]进行[嘲讽/轻视]，随后[主角]以[实力/身份]进行[反击]，产生[地位反转]",
        }
        
        if meme_name in pattern_templates:
            return f"[{category}] {pattern_templates[meme_name]}"
        
        # 通用模板
        triggers = list(set(inst['trigger_condition'] for inst in instances))[:2]
        return f"[{category}] 触发条件: {'; '.join(triggers)}"
    
    def _calculate_cluster_confidence(self, instances: List[Dict], is_noise: bool) -> float:
        """计算聚类置信度"""
        if is_noise:
            return 0.3
        
        # 基于实例数量和一致性的简单置信度计算
        count_score = min(len(instances) / 10, 1.0)  # 数量越多置信度越高
        
        # 检查触发条件的一致性
        triggers = [inst['trigger_condition'] for inst in instances]
        unique_triggers = len(set(triggers))
        consistency_score = 1.0 - (unique_triggers / len(triggers)) * 0.5
        
        return round((count_score + consistency_score) / 2, 2)


class TechniqueCardGenerator:
    """
    技法卡生成器
    从聚类结果提炼抽象技法卡
    """
    
    def generate_from_clusters(self, clusters: List[MemeCluster]) -> List[Dict]:
        """
        从聚类生成技法卡
        
        Returns:
            技法卡列表
        """
        cards = []
        
        for cluster in clusters:
            card = {
                "name": cluster.meme_name,
                "category": cluster.category,
                "abstract_pattern": cluster.abstract_pattern,
                "typical_triggers": self._extract_triggers(cluster.instances),
                "emotional_arc": cluster.emotional_arc,
                "usage_frequency": cluster.usage_frequency,
                "confidence": cluster.confidence,
                "variations": cluster.variations,
                "center_example": cluster.center_text[:100],
                "application_guide": self._generate_application_guide(cluster),
            }
            cards.append(card)
        
        return cards
    
    def _extract_triggers(self, instances: List[Dict]) -> List[str]:
        """提取典型触发条件"""
        triggers = []
        seen = set()
        
        for inst in instances:
            trigger = inst['trigger_condition']
            if trigger not in seen and len(triggers) < 5:
                seen.add(trigger)
                triggers.append(trigger)
        
        return triggers
    
    def _generate_application_guide(self, cluster: MemeCluster) -> str:
        """生成应用指导"""
        guides = {
            '震惊体': "适用于[重大 revelation]场景，通过[身体反应]强化[情绪冲击]，注意控制使用频率避免疲劳",
            '退婚流': "适用于[开篇/转折点]，快速建立[复仇动机]和[升级目标]，注意铺垫[羞辱的合理性]",
            '系统流': "适用于[金手指展示]场景，通过[奖励机制]给予读者[爽感]，注意平衡[奖励难度]",
            '迪化脑补': "适用于[喜剧效果]和[地位反差]，通过[配角误解]衬托[主角不凡]，注意保持[合理性]",
            '捡漏流': "适用于[资源获取]场景，满足读者[占便宜]的心理，注意[捡漏的合理性]铺垫",
            '打脸流': "适用于[冲突高潮]，通过[前后反差]制造[爽点]，注意[打脸力度]与[反派恶行]匹配",
        }
        
        return guides.get(cluster.meme_name, f"适用于[{cluster.category}]场景，注意使用频率和合理性")


class MemeDistillationPipeline:
    """
    梗蒸馏管线
    整合聚类和技法卡生成
    """
    
    def __init__(self):
        self.clustering_engine = MemeClusteringEngine()
        self.card_generator = TechniqueCardGenerator()
    
    def distill(self, memes: List[Dict]) -> Dict:
        """
        蒸馏梗实例为技法卡
        
        Args:
            memes: 梗实例列表
            
        Returns:
            {
                'clusters': List[MemeCluster],
                'technique_cards': List[Dict],
                'statistics': Dict
            }
        """
        logger.info(f"开始蒸馏 {len(memes)} 个梗实例")
        
        # 1. 聚类
        clusters = self.clustering_engine.cluster_memes(memes)
        logger.info(f"聚类完成: {len(clusters)} 个聚类")
        
        # 2. 生成技法卡
        technique_cards = self.card_generator.generate_from_clusters(clusters)
        logger.info(f"生成技法卡: {len(technique_cards)} 张")
        
        # 3. 统计
        statistics = {
            'total_instances': len(memes),
            'total_clusters': len(clusters),
            'high_confidence_clusters': len([c for c in clusters if c.confidence >= 0.7]),
            'category_distribution': self._category_distribution(clusters),
            'top_patterns': [
                {'name': c.meme_name, 'frequency': c.usage_frequency, 'confidence': c.confidence}
                for c in clusters[:10]
            ]
        }
        
        return {
            'clusters': [
                {
                    'cluster_id': c.cluster_id,
                    'meme_name': c.meme_name,
                    'category': c.category,
                    'center_text': c.center_text[:100],
                    'abstract_pattern': c.abstract_pattern,
                    'usage_frequency': c.usage_frequency,
                    'confidence': c.confidence,
                    'variations': c.variations
                }
                for c in clusters
            ],
            'technique_cards': technique_cards,
            'statistics': statistics
        }
    
    def _category_distribution(self, clusters: List[MemeCluster]) -> Dict:
        """计算分类分布"""
        dist = defaultdict(int)
        for cluster in clusters:
            dist[cluster.category] += 1
        return dict(dist)


# 便捷函数
def distill_memes(memes: List[Dict]) -> Dict:
    """便捷函数：蒸馏梗实例"""
    pipeline = MemeDistillationPipeline()
    return pipeline.distill(memes)
