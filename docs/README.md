# 梨最好食小说创作软件 — 项目文档库

> 本文档库按「核心系统重建总指令」组织，作为项目长期、统一的知识与资料中心。
> 最后更新：2026-08-15

## 目录结构

```
docs/
├── README.md                     ← 本文件
├── PROJECT_CONTEXT.md            ← 项目上下文（目标/技术栈/架构/进度/已知问题）★必读
├── PROJECT_FILE_MIGRATION_MAP.md ← 文件迁移映射（归档执行依据）
│
├── ai-reader-v2/                 ← AI-Reader-V2 源码审计（第二阶段产物）
│   ├── AI-Reader-V2_SOURCE_AUDIT.md         源码审计
│   ├── AI-Reader-V2_FUNCTION_INVENTORY.md   功能清单
│   ├── AI-Reader-V2_TECH_ASSET_MAP.md       技术资产分类（A/B/C/D）
│   ├── AI-Reader-V2_DATA_MODEL.md           数据模型
│   └── AI-Reader-V2_INTEGRATION_ANALYSIS.md 融合分析
│
├── m2x/                          ← M2.x 审计（第三阶段产物）
│   └── M2X_COMPLETENESS_AND_USABILITY_AUDIT.md   M2.x 完整性与可用性审计
│
├── core-tools/                   ← 核心工具（第五/六阶段产物）
│   └── CORE_TOOLS_DELETION_MANIFEST.md      旧核心工具删除清单
│
├── contracts/                    ← 架构契约（统一知识模型/扩展接口/API 领域化）
├── audits/                       ← 审计（根目录扫描、能力审计等）
├── plans/                        ← 计划（阶段计划、迁移计划）
├── reports/                      ← 报告（阶段报告、验收报告）
├── tests/                        ← 测试计划与验收记录
├── agent-context/                ← Agent 上下文说明（trae/qoder/codex/claude/cursor/zcode）
└── archive/                      ← 历史资料归档（第七阶段：不删除、统一归档）
```

## 核心项目信息速览

| 项 | 值 |
|----|-----|
| 项目 | 梨最好食小说创作软件（统一创作环境，无 AI-Reader-V2/M2.x 子品牌感知） |
| 后端 | Python 3.12 + FastAPI（端口 8000），SQLite（backend/data/app.db 等） |
| 前端 | React 18 + Vite + antd + zustand + d3-force/three.js（端口 5200） |
| Redis | 端口 6379（start-redis.ps1） |
| 启动 | `start-all.ps1` |
| 主入口 | `/editor`（作者创作界面） |
| 测试 | 后端 pytest（backend/tests/，约 1370 用例）；前端 vitest + tsc |
| 决策矩阵 | 根目录 `ai-reader-v2-lihaoshi-stitch-plan.md`（v4.0/v4.1，50 项验收） |

## 各阶段状态

| 阶段 | 状态 | 产物 |
|------|------|------|
| 一、项目扫描 | ✅ 完成 | `audits/PROJECT_ROOT_SCAN.md` |
| 二、AI-Reader-V2 审计 | 🔄 进行中 | `ai-reader-v2/`（五份文档） |
| 三、M2.x 审计 | 🔄 进行中 | `m2x/` |
| 四、融合架构 | ⏳ | `contracts/` |
| 五、旧工具删除清单 | ⏳ | `core-tools/` |
| 六、核心工具重建 | ⏳ | `contracts/` + 源码 |
| 七、资料归档 | ⏳ | `archive/` |

## 铁律（本库维护约束）

1. 不删除任何文件；未知用途文件标记 UNKNOWN 保留。
2. Agent 目录（.trae/.qoder/.superpowers/.codegraph/.reasonix 等）一律不移动。
3. 前端功能注释统一简体中文；用户可见 UI 文字统一简体中文。
4. 所有文档先写入对应分类目录，再在 PROJECT_CONTEXT.md 登记。
5. 删除任何旧核心工具前，必须先在 CORE_TOOLS_DELETION_MANIFEST.md 登记并验收。
