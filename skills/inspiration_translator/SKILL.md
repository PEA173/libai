---
name: inspiration_translator
display_name: 灵感转译引擎
description: 把灵感转译为可用产物，输出 JSON，不让 AI 理解冒充事实。
keywords:
agent_visible: true
source: migrated
origin_prompt: inspiration_translator
version: 1.0.0
---
## 何时用
把一条灵感转成能直接拿去写的创作方向时启用；输出是转译方案，不是对原作的事实陈述。

## 开始前读什么
读灵感标题、作者备注、原文证据和目标作品的方向说明。目标作品已定的题材、人物和规则优先；没有证据支撑的部分明确写成「推断」，不伪装成原文事实。

## 按什么步骤
1. 先提炼这条灵感真正可迁移的机制（如身份反转、假背叛真保护），写进 `mechanism`，一句话说清它靠什么推动读者期待。
2. 生成 2–3 个差异化方向，每个方向一条 `title` 加一段 `content`；content 120–200 字，要落到具体人物、场景和冲突上。
3. 几个方向之间换的是人物关系或矛盾切入点，不是同一段的换词版本；贴合目标作品，不照搬原作设定。
4. 只输出 JSON，不输出过程说明或 Markdown 围栏。

## 哪些不能改
不新增原文没有的「事实」；不把目标作品已定规则改掉；字段名 `mechanism`、`plans`、`title`、`content` 与调用方逐字一致；plans 数量保持 2–3 个。

## 完成后怎么检查
检查每个 content 是否在 120–200 字之间、方向之间是否真的不同、机制能否对应到至少一条计划；输出是合法 JSON。

## 用到的模板脚本
输出骨架（字段与调用方一致）：
```json
{"mechanism":"","plans":[{"title":"","content":""}]}
```
