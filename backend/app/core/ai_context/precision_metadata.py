"""PrecisionMetadata — 版本投影精度声明模型（M2.5-T2）。

核心约束（M2.5 冻结决策 5 + M2.4 冻结 1）：
- version=N 不是完整世界快照，而是 Entity Snapshot + Current Relationship Projection。
- AI Context 必须携带精度声明，否则 LLM 会产生错误因果推理。
- 精度声明嵌入 Layer 2 settings_text 的 preamble（成为 hash 冻结的一部分）。

history_precision 语义（继承 M2.4 GraphMeta）：
- exact  : 实体与关系均精确（current/branch 视图）
- chapter: 关系按章节过滤（chapter 视图）
- mixed  : 实体版本精确 + 关系当前 main（version 视图，无 relationship_versions）

limitations（声明性，告知 LLM 上下文边界）：
- relationship_history_partial : version 视图，关系无版本（仅当前 main 投影）
- entity_branch_fallback      : 分支视图实体降级 main（branch 双体系债务，M2.4 冻结 2）

Pydantic 强校验（硬约束 3）：extra='forbid' 防止脏字段。
"""
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

HistoryPrecision = Literal["exact", "chapter", "mixed"]

# limitations 枚举（白名单，防止自由文本污染 hash）
LIMITATION_RELATIONSHIP_HISTORY_PARTIAL = "relationship_history_partial"
LIMITATION_ENTITY_BRANCH_FALLBACK = "entity_branch_fallback"


class PrecisionMetadata(BaseModel):
    """版本投影精度声明。

    此模型会成为 Layer 2 settings_text preamble 的一部分，进而进入 context_hash。
    因此字段与 to_preamble() 输出必须稳定（相同语义→相同文本→相同 hash）。
    """

    model_config = ConfigDict(extra="forbid")

    history_precision: HistoryPrecision
    relationship_versioning: bool = False
    limitations: list[str] = Field(default_factory=list)

    def to_preamble(self) -> str:
        """生成精度声明 preamble 文本（嵌入 Layer 2 settings_text 顶部）。

        输出格式稳定（固定字段顺序），保证 context_hash 稳定。
        limitations 按字母序输出（避免列表顺序影响 hash）。
        """
        lines = [
            "## 上下文精度声明",
            f"- history_precision: {self.history_precision}",
            f"- relationship_versioning: {str(self.relationship_versioning).lower()}",
        ]
        if self.limitations:
            # 稳定排序：limitations 按字母序，保证 hash 稳定
            for lim in sorted(self.limitations):
                lines.append(f"- limitations: {lim}")
        if self.history_precision == "mixed":
            lines.append("- 说明：当前为「实体版本精确 + 关系当前投影」，非完整世界快照。")
        elif self.history_precision == "chapter":
            lines.append("- 说明：关系按章节范围过滤，实体为最新版本。")
        return "\n".join(lines)


__all__ = [
    "PrecisionMetadata",
    "HistoryPrecision",
    "LIMITATION_RELATIONSHIP_HISTORY_PARTIAL",
    "LIMITATION_ENTITY_BRANCH_FALLBACK",
]
