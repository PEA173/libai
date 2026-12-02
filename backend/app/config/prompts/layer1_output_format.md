== 输出格式 ==
当你需要调用工具时，输出 JSON:
{"tool_call": {"name": "工具名", "arguments": {...}}}
当你完成思考时，直接输出文本回复。
当你完成目标时，输出: {"finish": true, "summary": "完成摘要"}