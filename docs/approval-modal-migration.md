# 旧确认弹窗下线准备（批2确认链收敛后更新，2026-12-18）

现状（批2后）：确认通道收敛为两条真源——
1. 工单通道（ai_write_permission.decide_write）：所有写工具（含
   save_chapter_content / outline.update 领域写）统一裁决，界面工单卡
   （AIWriteApprovalHost/ApprovalHost 轮询 pending）批准/拒绝；
   领域写批准后签发一次性执行凭据，write-tools 核销才执行。
   甲通道（/agent/approvals 五端点 + WriteApprovalHost 订阅宿主）已删除，
   需确认档不再报「没有可用的界面在等确认」。
2. tool_confirm 一次性凭据 + confirm 卡镜像：流内/快轨同源建卡，
   卡 payload 带参数预览，拒绝/执行结果回写卡面；批准仍走
   AgentActionConfirmModal 审查弹窗（卡上「审查并批准」打开同一弹窗）。

下线前置条件（缺一不可）与现状：
1. 界面真机验通卡片路径：触发需确认的写，卡片出现、批准、执行结果与
   写验结论回写卡片、下一轮任务摘要带确认结果。
   —— 代码侧已通（卡轮询刷新、参数预览、拒绝/执行回写、摘要回灌）；
   真机验通未做（UNVERIFIED），条件未满足。
2. 高危预览（弹窗看 diff 再批）在卡片内有等价形态。
   —— confirm 卡已带参数预览（长串截断标注），工单卡有目标/参数摘要；
   diff 前后对照仍只在弹窗/工单卡，卡内无 diff 形态，条件未完全满足。
3. 孵化/编辑器面板的确认入口迁到卡片或明示保留理由。
   —— 明示保留：三面板仍挂 ApprovalHost（工单卡宿主本身即确认入口），
   AgentCardRenderer 只挂全局面板；孵化/编辑器迁卡未做，条件未满足。

结论：三条件 0/3 完全满足（条件1/2 代码侧大部就绪、差真机与 diff），
旧弹窗（AgentActionConfirmModal）与工单宿主暂不下线。相关前端测试文件
11 个（批2核数，旧文档 8 个已过期）。

满足后拆分顺序：停 ApprovalHost 轮询 → 删 AgentActionConfirmModal
与 AIWriteApprovalHost → 工单端点下线 → 相关测试迁移到卡片测试。
