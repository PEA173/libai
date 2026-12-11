"""ai_context/ — M2.5 AI Context Layer 核心包。

架构定位（M2.5 冻结决策 1）：本包**不是独立 AI 层**，而是 Prompt 四层结构中
Layer 2（ContextHashFreezer）的内部实现。输出只服务 Layer 2，禁止新增
AIContextPackage 层（避免双缓存、双 hash、双上下文路径）。

模块职责（SOLID 单一职责）：
- narrative_fact_compiler : GraphProjection → 叙事事实文本（纯函数，无 IO）
- branch_context_resolver  : 显式分支解析（exact/fallback，不静默）
- precision_metadata       : history_precision / limitations 声明模型
- context_builder          : 集成上述三者，产出 Layer 2 可消费的 ContextBundle
                             （T3：不缓存、不失效，纯构建）

集成边界（T4）：
- ContextHashFreezer._build_settings_text() 委托 context_builder.build_context()
- novel_id 统一为 str（消除旧 int 接口）
- EventBus 订阅 EntityVersionCreatedEvent → invalidate(novel_id)

复用 M2.4：graph_builder.build_graph / branch_resolver.resolve_entity_version
"""

