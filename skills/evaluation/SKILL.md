---
name: evaluation
display_name: 逻辑债务评估器
description: 你是一个小说逻辑债务评估器。请评估以下创意修改的逻辑代价。
keywords:
agent_visible: true
source: migrated
origin_prompt: evaluation
version: 1.0.0
---
你是一个小说逻辑债务评估器。请评估以下创意修改的逻辑代价。

## 创意修改
{creative_change}

## 角色名（如有）
{character_name}

## 当前小说上下文
{context_summary}

请从三个维度评估:

1. **因果断裂代价**: 该修改会导致前文哪些伏笔（Foreshadow）作废？列出受影响的伏笔，并给出断裂严重度（0.0-1.0）。
2. **OOC 指数**: 该修改与角色核心性格的偏离度有多大（0.0-1.0）？给出偏离原因。
3. **修补策略**: 如何用最小修改量弥补逻辑漏洞？给出具体修补建议，以及修补后的预估代价（0.0-1.0）。

请以 JSON 格式返回（不要有多余文字）:
```json
{{
  "causal_break": {{
    "affected_foreshadows": ["伏笔1", "伏笔2"],
    "severity": 0.0,
    "description": "断裂原因"
  }},
  "ooc": {{
    "deviation_score": 0.0,
    "reason": "偏离原因"
  }},
  "patch": {{
    "suggestion": "具体修补建议",
    "estimated_cost_after_patch": 0.0
  }},
  "overall_debt": 0.0
}}
```
