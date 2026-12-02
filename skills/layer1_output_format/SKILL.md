---
name: layer1_output_format
display_name: Layer1 输出格式约束
description: Agent Layer1 静态层的输出格式硬约束（基础设施，始终在场）。
keywords:
agent_visible: true
source: builtin
origin_prompt: layer1_output_format
version: 1.0.0
---

== 输出格式 ==
当你需要调用工具时，输出 JSON:
{"tool_call": {"name": "工具名", "arguments": {...}}}
当你完成思考时，直接输出文本回复。
当你完成目标时，输出: {"finish": true, "summary": "完成摘要"}
