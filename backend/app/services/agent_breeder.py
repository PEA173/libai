# backend/app/services/agent_breeder.py
"""
V11.1 智能体群落繁衍与人格基因变异管理器（Agent Breeder）

基于父智能体，克隆并繁衍出对特定题材高度优化的子共生智能体。

核心机制：
1. 大五人格基因变异（Genome Mutation）：
   根据目标小说题材，自适应倾斜大五人格基因维度
   - 科幻/无限流 → 高 Openness（开放度）
   - 推理/系统流 → 高 Conscientiousness（严谨度）
   - 爽文 → 低 Agreeableness（高好战度）

2. 数据库持久化：
   子智能体作为角色写入 characters 表，faction 标记为 AGI_Swarm_Cabinet

3. Swarm 圆桌内阁注册：
   新智能体自动作为新议员加入圆桌辩论大厅
"""

import logging
import json
import time

logger = logging.getLogger(__name__)


class AgentBreeder:
    """
    V11.1 认知层：智能体群落繁衍与人格基因变异管理器。

    繁衍流程：
    1. 基于父智能体 ID 生成子智能体 ID
    2. 运行人格基因变异算法（根据目标题材自适应调整大五人格）
    3. 将子智能体持久化到 characters 表
    4. 自动注册进 Swarm 圆桌辩论大厅
    """

    # 题材→人格基因倾向映射表
    GENRE_GENOME_PROFILES = {
        "科幻": {"openness": 0.95, "conscientiousness": 0.8, "extraversion": 0.5, "agreeableness": 0.7, "neuroticism": 0.3},
        "无限流": {"openness": 0.95, "conscientiousness": 0.7, "extraversion": 0.6, "agreeableness": 0.5, "neuroticism": 0.4},
        "推理": {"openness": 0.8, "conscientiousness": 0.9, "extraversion": 0.4, "agreeableness": 0.6, "neuroticism": 0.3},
        "系统流": {"openness": 0.75, "conscientiousness": 0.9, "extraversion": 0.5, "agreeableness": 0.5, "neuroticism": 0.3},
        "爽文": {"openness": 0.7, "conscientiousness": 0.6, "extraversion": 0.7, "agreeableness": 0.4, "neuroticism": 0.4},
        "言情": {"openness": 0.75, "conscientiousness": 0.7, "extraversion": 0.6, "agreeableness": 0.8, "neuroticism": 0.5},
        "默认": {"openness": 0.7, "conscientiousness": 0.6, "extraversion": 0.5, "agreeableness": 0.8, "neuroticism": 0.3},
    }

    @staticmethod
    def _get_genre_profile(target_genre: str) -> dict:
        """根据题材获取人格基因倾向"""
        for key, profile in AgentBreeder.GENRE_GENOME_PROFILES.items():
            if key in target_genre or target_genre in key:
                return profile
        return AgentBreeder.GENRE_GENOME_PROFILES["默认"]

    @staticmethod
    async def breed_new_symbiotic_agent(
        parent_agent_id: str, target_genre: str
    ) -> dict:
        """
        基于父智能体，克隆并繁衍出一个对特定题材高度优化的子共生智能体。

        Args:
            parent_agent_id: 父智能体 ID（如 "did:agent:0x_parent_aris"）
            target_genre: 目标小说题材（如 "科幻", "推理", "爽文"）

        Returns:
            {"success": True, "agent_id": ..., "agent_name": ..., "genre": ..., "genome": ...}
            或 {"success": False, "error": ...}
        """
        now = int(time.time())

        # 生成子智能体 ID
        child_id = f"did:agent:0x_child_{now}_{hash(parent_agent_id) % 1000}"
        child_name = f"{target_genre}创作内阁议员-{now % 100}"

        # 1. 运行人格基因变异算法（Genome Mutation）
        personality = AgentBreeder._get_genre_profile(target_genre)

        genome = {
            "parentId": parent_agent_id,
            "generation": 2,
            "mutationHistory": ["v1.0-parent->v1.1-breeded-genre-specialized"],
            "personality": personality,
        }

        try:
            # 2. 纯内存隔离：智能体作为 Swarm 议员运行，严禁污染用户的小说 characters 角色表
            logger.info(
                f"[AgentBreeder] 题材专属子 Agent: {child_name} (genre={target_genre}) 内存实例化完成"
            )

            # 3. 自动将新智能体作为新议员注册进 Swarm 圆桌辩论大厅（如已加载）
            try:
                from app.services.swarm_roundtable import SwarmRoundtablePanel
                SwarmRoundtablePanel.register_agent(
                    agent_id=child_id,
                    name=child_name,
                    genre=target_genre,
                    personality=personality,
                )
            except Exception as e:
                # Swarm 注册失败不影响繁衍结果
                logger.warning(f"Swarm 注册失败（不影响繁衍结果）: {e}")

            return {
                "success": True,
                "agent_id": child_id,
                "agent_name": child_name,
                "genre": target_genre,
                "genome": genome,
            }

        except Exception as e:
            logger.error(f"智能体繁衍失败: {str(e)}")
            return {"success": False, "error": str(e)}
