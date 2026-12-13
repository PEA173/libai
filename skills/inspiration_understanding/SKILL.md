---
name: inspiration_understanding
display_name: 灵感理解引擎
description: 输出标记为 AI 推断的 JSON 理解结果。
keywords:
agent_visible: true
source: migrated
origin_prompt: inspiration_understanding
version: 1.0.0
---
## 何时用
需要把一条灵感（标题、作者备注与原文证据）整理成可复用的创作判断时启用；所有结论都是 AI 推断，不是作品事实。

## 开始前读什么
读灵感标题、作者备注和逐条原文证据。证据为空时照实写「（无）」，不用常识补一段来历；调用方会在结果上标记 `_inferred`，技能自身也要把措辞限定为推断。

## 按什么步骤
1. 从证据里找可指认的人物、物品、地点，找不到就留空数组，不硬凑。
2. 用一句话写清场景；再分别列创作机制、剧情作用、关系模式，每条都要能回指某段证据。
3. 描述跨章节发展轨迹时写「出现→埋伏→揭示」这类可读过程，不写泛泛的「有发展潜力」。
4. 给 2–3 条可能价值，每条 30 字内；confidence 用 0.0–1.0，证据少就给低分。
5. 只输出 JSON，不输出分析过程或说明文字。

## 哪些不能改
不把推断写成「原文明明写了」；不新增人物、设定或情节；字段名 `entities`、`scene`、`mechanisms`、`narrative_functions`、`relationship_patterns`、`development_pattern`、`possible_value`、`confidence` 与调用方逐字一致，不得改名或增删。

## 完成后怎么检查
逐字段回看：每条判断能否指向证据，数组是否为空数组而不是空字符串，confidence 是否与证据量相称，输出是否为合法 JSON。

## 用到的模板脚本
输出字段骨架（调用方注入具体示例）：
```json
{"entities":[],"scene":"","mechanisms":[],"narrative_functions":[],"relationship_patterns":[],"development_pattern":"","possible_value":[],"confidence":0.0}
```
