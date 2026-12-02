# 前端用户界面语言与显示规范（P0，总指令六十七~八十五）

> 本规范与别名系统、实体系统、UI 设计规范同一级别。所有功能开发必须遵守。
> 来源：最终执行总指令补充章节（2026-08-15 纳入）。

## 六十七、前端用户界面语言与显示规范（P0）

本项目面向中文小说作者。**所有用户可见界面必须使用简体中文**。

禁止用户在正常使用软件时看到：
- 英文字段名
- 英文枚举值
- 数据库内部名称
- API 字段名称
- 程序变量名称
- 技术状态码

前端必须负责将内部技术数据转换为作者能够理解的中文表达。

## 六十八、内部数据与前端显示必须分离

禁止数据库字段直接显示到页面。

错误：数据库 `{"entity_type": "character"}` → 前端「类型：character」。
正确：数据库 `{"entity_type": "character"}` → 显示层转换 `character → 人物` → 前端「类型：人物」。

## 六十九、建立统一显示转换层

必须建立统一的显示字典系统，建议路径：`frontend/src/constants/displayDictionary.ts`（或按现有架构设计 DisplayDictionary）。

统一管理：实体类型、关系类型、状态、操作名称、AI 状态、错误提示、分类名称。

禁止每个页面自己写 `character = 人物` / `location = 地点`，避免同一个词在不同页面显示不同。

## 七十、实体类型中文映射

| 内部类型 | 显示 |
|---|---|
| character | 人物 |
| location | 地点 |
| faction | 势力 |
| item | 物品 |
| event | 事件 |
| concept | 概念 |
| skill | 技能 |
| creature | 生物 |
| organization | 组织 |
| rule | 规则 |

## 七十一、实体列表页面规范

所有实体列表页面必须显示中文，禁止显示 character/location/faction/event 等内部类型。

错误：`| ID | Type | Name | 001 | character | 孙悟空 |`
正确：`| 编号 | 类型 | 名称 | 001 | 人物 | 孙悟空 |`

## 七十二、关系类型中文映射

| 内部类型 | 显示 |
|---|---|
| mentor | 师徒 |
| enemy | 敌对 |
| ally | 同盟 |
| family | 血亲 |
| friend | 朋友 |
| rival | 竞争 |
| master_servant | 主从 |
| love | 情感 |
| interest | 利益关系 |

## 七十三、关系图谱显示规范

知识图谱内部 `{type:"character"}` / `{relation_type:"mentor"}`，前端必须显示「人物」/「师徒」，禁止内部英文。

## 七十四、状态显示中文化

| 内部状态 | 显示 |
|---|---|
| pending | 待确认 |
| accepted | 已确认 |
| rejected | 已拒绝 |
| processing | 处理中 |
| failed | 失败 |
| completed | 完成 |

## 七十五、AI 状态中文化

| 内部状态 | 显示 |
|---|---|
| extracting | 正在分析文本 |
| building_graph | 正在构建知识图谱 |
| reasoning | 正在进行叙事分析 |
| generating | 正在生成建议 |
| waiting_confirmation | 等待作者确认 |

## 七十六、按钮文字规范

所有按钮必须使用中文：创建/删除/合并/拆分/编辑/保存/取消/确认。

## 七十七、功能名称中文化

| 内部名称 | 显示 |
|---|---|
| Character Manager | 人物管理 |
| World Model | 世界模型 |
| Timeline | 时间线 |
| Relationship Graph | 人物关系图谱 |
| Knowledge Graph | 知识图谱 |
| Snapshot | 快照 |
| Version | 版本管理 |

## 七十八、代码规范与显示规范分离

代码命名不要求中文化（允许 CharacterPanel/EntityService/AliasResolver/WorldModel——这是工程代码）。但用户界面禁止出现这些名称，用户看到的必须是「人物面板/实体服务/别名解析」。

## 七十九、别名系统显示规范

| 内部名称 | 前端显示 |
|---|---|
| AliasResolver | 别名管理 |
| AliasCandidate | 候选别名 |
| CanonicalName | 规范名称 |
| Confidence | 可信度 |
| Evidence | 来源证据 |

## 八十、人物详情页面示例

页面显示：人物名（孙悟空）、别名列表（悟空/孙行者/行者孙/者行孙/齐天大圣/美猴王）、类型（人物）、来源（第一回/第五回/第十四回）、可信度（98%）。

## 八十一、UI 设计禁止出现开发者界面

最终用户不是程序员。禁止页面出现：entity_type、entity_id、JSON、API、schema、database、table、enum。除非进入开发者调试模式。

## 八十二、开发者调试模式（预留）

普通模式显示中文（类型：人物）；开发模式显示内部值（character / entity_type），用于开发测试、问题排查、数据审核。需要预留切换机制。

## 八十三、统一显示字典必须支持扩展

未来新增类型（magic→法术、race→种族、profession→职业、contract→契约、archived→已归档）无需修改大量页面，只需注册显示字典。

## 八十四、前端验收标准

- [ ] 用户可见文字全部简体中文
- [ ] 无英文枚举值暴露
- [ ] 无数据库字段暴露
- [ ] 无 API 字段暴露
- [ ] 无技术状态码暴露
- [ ] 类型名称中文化
- [ ] 关系名称中文化
- [ ] 状态中文化
- [ ] AI 状态中文化
- [ ] 按钮中文化
- [ ] Tooltip 中文化
- [ ] 空状态中文化
- [ ] 错误提示中文化
- [ ] 加载提示中文化
- [ ] 新增功能自动接入显示字典

## 八十五、最终目标

```
内部系统（英文技术结构）
        ↓
显示转换层
        ↓
中文作者工作环境
```

最终作者看到的是一套专业中文小说创作软件，不是开发工具、不是数据库管理后台、不是 AI 工程平台。

## 架构分层约束

```
数据库层（英文规范字段）
        ↓
业务层（EntityType / AliasResolver / WorldModel）
        ↓
显示层（全部中文化）
```

不破坏 M2.x 与 AI-Reader-V2 的工程结构，但保证最终用户体验完全中文化。

## 本仓库落地状态

- 2026-08-15：`ui-frontend/src/constants/displayDictionary.ts` 显示字典基础设施（进行中）
- 2026-08-15：功能面板英文文案一轮中文化完成（详见 `.trae/rules/project_memory.md` 2026-08-15 记录）
