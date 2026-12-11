"""创作方法论引擎（Methodology Engine）

把经典思想著作中可迁移的思维方法抽象为创作技术，接入现有体系：
- 方法卡（Prompt 层）：.novel_assistant/skills/method_*.md（type: methodology）
- 分析服务（本包）：结构化分析 + 落库 + 工具注册
- 守卫（Guard 层）：conflict_delta 等，统一注册进 guard_registry

方案文档：docs/architecture/创作方法论引擎_落地方案.md
"""
