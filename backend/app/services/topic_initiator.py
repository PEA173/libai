"""
梨最好食小说创作软件 - 主动性引擎
检测群聊冷场/僵局，自动生成延伸话题以激发新灵感。
"""

import re
import logging
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# 冷场检测阈值
STAGNATION_THRESHOLD = 2  # 连续 N 条发言观点雷同视为"僵局"
COLD_FIELD_ROUNDS = 1     # 连续 N 轮无人提出新角度视为"冷场"（1轮即可检测）
SIMILARITY_HIGH = 0.65    # 高相似度阈值（降低以更容易触发）


def _tokenize(text: str) -> set:
    """简单分词"""
    return set(re.findall(r'[\u4e00-\u9fff]+|[a-zA-Z]+', text.lower()))


def _jaccard_similarity(text_a: str, text_b: str) -> float:
    """计算两段文本的 Jaccard 相似度"""
    tokens_a = _tokenize(text_a)
    tokens_b = _tokenize(text_b)
    if not tokens_a or not tokens_b:
        return 0.0
    intersection = tokens_a & tokens_b
    union = tokens_a | tokens_b
    return len(intersection) / len(union) if union else 0.0


class TopicInitiator:
    """主动性引擎：检测冷场并生成延伸话题"""

    def __init__(self, total_models: int):
        self.total_models = total_models
        self.history: List[Dict] = []
        self.initiation_count = 0  # 已主动发起的话题数
        self.max_initiations = 2   # 单次群聊最多主动发起 2 次话题

    def update_history(self, history: List[Dict]):
        """更新讨论历史"""
        self.history = history

    def should_initiate(self) -> bool:
        """
        判断是否需要主动发起新话题。
        触发条件（任一满足）：
        1. 冷场检测：最近 2 轮无人提出新角度
        2. 僵局检测：最后 3 条消息相似度过高
        3. 频率限制：最多发起 2 次
        """
        if self.initiation_count >= self.max_initiations:
            return False

        # 只取成功的 assistant 发言
        responses = [
            e for e in self.history[1:]
            if e.get("status") == "success" and e.get("content") and e.get("role") == "assistant"
        ]

        if len(responses) < self.total_models * COLD_FIELD_ROUNDS:
            return False  # 讨论还不够充分，不触发

        # 僵局检测：最后 3 条消息两两相似度
        if len(responses) >= STAGNATION_THRESHOLD:
            recent = responses[-STAGNATION_THRESHOLD:]
            similar_count = 0
            for i in range(len(recent) - 1):
                sim = _jaccard_similarity(recent[i].get("content", ""), recent[i + 1].get("content", ""))
                if sim > SIMILARITY_HIGH:
                    similar_count += 1
            if similar_count >= STAGNATION_THRESHOLD - 1:
                logger.info("[主动性引擎] 检测到僵局：最近发言观点高度雷同")
                return True

        # 冷场检测：最近 1 轮的发言与之前发言的相似度过高
        if len(responses) >= self.total_models * COLD_FIELD_ROUNDS + 1:
            recent_round = responses[-self.total_models:]
            older_responses = responses[:-self.total_models]
            if older_responses:
                high_overlap = 0
                for recent_msg in recent_round:
                    for old_msg in older_responses:
                        sim = _jaccard_similarity(recent_msg.get("content", ""), old_msg.get("content", ""))
                        if sim > SIMILARITY_HIGH:
                            high_overlap += 1
                            break
                # 如果最近一轮中超过半数发言与旧发言高度重叠
                if high_overlap >= self.total_models * 0.5:
                    logger.info("[主动性引擎] 检测到冷场：最近发言缺乏新角度")
                    return True

        return False

    def get_initiation_prompt(self, context_summary: str = "") -> str:
        """
        生成"主动发起话题"的系统提示。
        当前模型收到此提示后，会先抛出一个延伸话题再发表观点。
        """
        self.initiation_count += 1
        prompt = f"""讨论已持续一段时间，为了激发新灵感，请先提出一个相关的、有深度延伸性的新问题或新视角，然后再发表你的观点。

要求：
1. 与当前主题相关但不重复之前的讨论
2. 具有讨论空间，能引发新的思考方向
3. 新话题不超过 50 字
4. 提出新话题后，给出你对该话题的初步见解

"""
        if context_summary:
            prompt += f"当前讨论背景：{context_summary}\n"

        return prompt

    def get_initiation_tag(self, model_name: str) -> Dict:
        """返回主动话题的标签信息（用于前端显示）"""
        return {
            "is_agent_initiated": True,
            "initiation_message": f"💡 {model_name} 发起了新话题",
        }
