"""
灵感沙盒分叉引擎 (Fork Engine)

Phase 6: 灵感种子分叉推演
- fork_seed: 基于现有种子生成分叉变体
- remix_seed: 调整反套路强度重新生成
- batch_fork: 批量分叉（多轨并行）
"""

import json
import logging
import re
import uuid
from typing import Dict, Any, List, Optional

from app.core.llm_helper import call_llm
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)

# ===== 分叉 System Prompt =====

FORK_SYSTEM_PROMPT_DEFAULT = (
"""你是一位创意变体生成器。你的任务是基于一个已有的灵感种子方案，生成一个差异化但内在关联的分叉变体。

## 分叉原则
1. **保留核心骨架**：保留原方案的世界观基底和人物驱动轴
2. **变易关键节点**：至少反转/替换一个核心要素（金手指机制、人物关系、冲突来源）
3. **逻辑自洽**：变体必须内部自洽，不能出现逻辑断裂
4. **差异化可感知**：用户一眼能看出与原方案的不同

## 输出格式（严格 JSON）

```json
{
  "title": "变体标题（8字以内）",
  "concept": "核心概念（100字内，突出与原方案的差异点）",
  "gold_finger": "金手指设定（80字内，必须与原方案不同）",
  "divergence_point": "一句话说明与原方案的分叉点在哪里"
}
```"""
)

REMIX_SYSTEM_PROMPT_DEFAULT = (
"""你是一位创意调音师。你的任务是根据指定的反套路强度，重新调整灵感种子方案。

## 强度等级
- 0.0~0.2（保守继承）：保留90%原设定，只在细节处微调
- 0.2~0.4（温和改良）：保留核心骨架，对金手指或人设做中等调整
- 0.4~0.6（中度反转）：核心设定有明显颠覆，但叙事节奏遵循市场惯例
- 0.6~0.8（激进颠覆）：世界观和人物逻辑大幅反转
- 0.8~1.0（彻底重构）：完全打破原方案，仅保留最底层的叙事驱动轴

## 输出格式（严格 JSON）

```json
{
  "title": "调整后的标题（8字以内）",
  "concept": "调整后的核心概念（100字内）",
  "gold_finger": "调整后的金手指（80字内）",
  "change_summary": "一句话概括本次调整了什么"
}
```"""
)


class ForkEngine:
    """灵感种子分叉引擎"""

    async def fork_seed(
        self,
        seed_data: Dict[str, Any],
        variant: str = "A",
        fork_direction: str = "",
    ) -> Dict[str, Any]:
        """
        对现有灵感种子生成分叉变体

        Args:
            seed_data: 原始种子数据（EnhancedSeedData 格式）
            variant: 要分叉的方案 "A" 或 "B"
            fork_direction: 用户指定的分叉方向（可选）

        Returns:
            分叉后的新种子数据
        """
        source = seed_data.get(f"subversion_seed_{variant}", {})
        if not source or not source.get("concept"):
            logger.warning(f"[ForkEngine] 方案{variant}数据为空，无法分叉")
            return self._fallback_variant(variant, "原方案数据不足")

        original_trope = seed_data.get("original_trope", "未知套路")
        direction_hint = f"\n用户期望的分叉方向：{fork_direction}" if fork_direction else ""

        user_prompt = f"""## 原始套路
{original_trope}

## 原方案{variant}
- 标题：{source.get('title', '无')}
- 核心概念：{source.get('concept', '无')}
- 金手指：{source.get('gold_finger', '无')}
{direction_hint}

请生成一个差异化分叉变体。输出 JSON。"""

        try:
            raw = await call_llm(
                messages=[
                    {"role": "system", "content": get_prompt("fork_system", FORK_SYSTEM_PROMPT_DEFAULT)},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.85,
                max_tokens=1024,
                feature_domain="inspiration",
            )
            return self._parse_variant_response(raw, variant)
        except Exception as e:
            logger.error(f"[ForkEngine] 分叉失败: {e}")
            return self._fallback_variant(variant, str(e))

    async def remix_seed(
        self,
        seed_data: Dict[str, Any],
        variant: str = "A",
        target_intensity: float = 0.5,
    ) -> Dict[str, Any]:
        """
        根据目标反套路强度重新调整种子

        Args:
            seed_data: 原始种子数据
            variant: 要调整的方案 "A" 或 "B"
            target_intensity: 目标反套路强度 0.0~1.0

        Returns:
            调整后的种子数据
        """
        source = seed_data.get(f"subversion_seed_{variant}", {})
        if not source or not source.get("concept"):
            return self._fallback_variant(variant, "原方案数据不足")

        # 获取当前强度
        fusion_recipe = seed_data.get("fusion_recipe", {})
        current_intensity = fusion_recipe.get("anti_trope_intensity", 0.5)

        intensity_desc = self._get_intensity_label(target_intensity)

        user_prompt = f"""## 原方案{variant}
- 标题：{source.get('title', '无')}
- 核心概念：{source.get('concept', '无')}
- 金手指：{source.get('gold_finger', '无')}

## 调整参数
- 当前反套路强度：{current_intensity:.0%}
- 目标反套路强度：{target_intensity:.0%}（{intensity_desc}）

请根据目标强度重新调整方案。输出 JSON。"""

        try:
            raw = await call_llm(
                messages=[
                    {"role": "system", "content": get_prompt("remix_system", REMIX_SYSTEM_PROMPT_DEFAULT)},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.6 + target_intensity * 0.3,
                max_tokens=1024,
                feature_domain="inspiration",
            )
            return self._parse_variant_response(raw, variant)
        except Exception as e:
            logger.error(f"[ForkEngine] Remix 失败: {e}")
            return self._fallback_variant(variant, str(e))

    async def batch_fork(
        self,
        seed_data: Dict[str, Any],
        fork_count: int = 2,
    ) -> List[Dict[str, Any]]:
        """
        批量分叉：从现有种子生成多个变体轨道

        Args:
            seed_data: 原始种子数据
            fork_count: 分叉数量（默认2）

        Returns:
            变体列表
        """
        import asyncio

        # 交替从方案A和方案B分叉
        tasks = []
        for i in range(fork_count):
            variant = "A" if i % 2 == 0 else "B"
            tasks.append(self.fork_seed(seed_data, variant=variant))

        results = await asyncio.gather(*tasks, return_exceptions=True)

        variants = []
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                logger.error(f"[ForkEngine] 批量分叉第{i+1}个失败: {result}")
                variants.append(self._fallback_variant("A" if i % 2 == 0 else "B", str(result)))
            else:
                variants.append(result)

        return variants

    def _parse_variant_response(self, raw: str, variant: str) -> Dict[str, Any]:
        """解析分叉/remix 响应"""
        cleaned = raw.strip()
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)

        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError:
            json_match = re.search(r"\{[\s\S]*\}", cleaned)
            if json_match:
                try:
                    data = json.loads(json_match.group())
                except json.JSONDecodeError:
                    return self._fallback_variant(variant, "JSON 解析失败")
            else:
                return self._fallback_variant(variant, "JSON 解析失败")

        return {
            "title": data.get("title", f"变体{variant}"),
            "concept": data.get("concept", ""),
            "gold_finger": data.get("gold_finger", ""),
            "divergence_point": data.get("divergence_point", data.get("change_summary", "")),
        }

    def _fallback_variant(self, variant: str, reason: str) -> Dict[str, Any]:
        """降级变体"""
        return {
            "title": f"分叉降级",
            "concept": f"分叉引擎降级模式（{reason}），请重试",
            "gold_finger": "—",
            "divergence_point": f"降级原因: {reason}",
        }

    def _get_intensity_label(self, intensity: float) -> str:
        """获取强度等级描述"""
        if intensity < 0.2:
            return "保守继承——微调细节"
        elif intensity < 0.4:
            return "温和改良——中等调整"
        elif intensity < 0.6:
            return "中度反转——核心颠覆"
        elif intensity < 0.8:
            return "激进颠覆——大幅反转"
        else:
            return "彻底重构——打破一切"


# ===== 单例 =====

_fork_engine: Optional[ForkEngine] = None


def get_fork_engine() -> ForkEngine:
    """获取分叉引擎单例"""
    global _fork_engine
    if _fork_engine is None:
        _fork_engine = ForkEngine()
    return _fork_engine
