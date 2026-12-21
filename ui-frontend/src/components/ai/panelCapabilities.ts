/**
 * 统一 AI 面板的**共享能力清单 + 上下文接线清单**（机器可读的契约）。
 *
 * 口径（2026-12-19 用户纠正）：AI 面板只有一个（GlobalAIAssistant），
 * 全局 / 孵化 / 创作是同一面板切换上下文，不是三处独立面板。旧创作面板
 * 旧创作面板 views/editor/AIChatPanel.tsx 已于 2026-12-20 死代码清理批删除，
 * 本清单不指向它——此前 parity 测试逐条断言死文件 import 共享件，
 * 给的是假保证，上下文切换漏接（如全局写脑洞没合同）测不出来。
 *
 * 用法：
 *   - 测试（__tests__/t375.threePanelParity.test.tsx）遍历本清单断言：
 *     统一面板 import 并渲染了每条能力的共享件；三种上下文的接线标记
 *     （scene / novelId / incubationProjectId / fusionSessionId）真的
 *     出现在面板与 api/ai.ts 里；MainLayout 只挂一个面板。
 *   - 以后给 AI 面板加能力：先往这里加一条（owner + dom 标记），再接
 *     共享件。清单里没有的能力，等于「没人保证上下文切换时还在」。
 *
 * 标记纪律：dom 标记由**共享件自己**写，面板不许手写。
 */

export type AiPanelId = 'global' | 'incubation' | 'creative';

export interface AiPanelFileSpec {
  id: AiPanelId;
  /** 人话名字（报告 / 失败信息里用） */
  label: string;
  /** 相对 ui-frontend/src/ 的路径：三种上下文同一个文件 */
  file: string;
}

/** 统一面板：三种上下文都落在 GlobalAIAssistant，不再有第二份面板文件。 */
export const AI_PANEL_FILES: readonly AiPanelFileSpec[] = [
  { id: 'global', label: '统一面板·全局上下文', file: 'components/GlobalAIAssistant.tsx' },
  { id: 'incubation', label: '统一面板·孵化上下文', file: 'components/GlobalAIAssistant.tsx' },
  { id: 'creative', label: '统一面板·创作上下文', file: 'components/GlobalAIAssistant.tsx' },
] as const;

export interface AiPanelContextSpec {
  id: AiPanelId;
  label: string;
  /** 本上下文发消息时必须带的参数（人话，失败信息用） */
  carries: string;
  /** 接线标记：必须出现在对应源码里（相对 ui-frontend/src/ 的文件 + 子串） */
  wiring: readonly { file: string; marker: string }[];
}

/**
 * 上下文接线清单：切换上下文时参数不能丢。标记取自真实接线点，
 * 谁删了接线，t375 的 g 段立刻红并点名哪个上下文丢了什么。
 */
export const AI_PANEL_CONTEXTS: readonly AiPanelContextSpec[] = [
  {
    id: 'global',
    label: '全局上下文',
    carries: '不带作品/项目参数；scene 为空（后端按意图带裁剪合同）',
    wiring: [
      // 全软件只挂一个面板
      { file: 'layouts/MainLayout.tsx', marker: '<GlobalAIAssistant />' },
    ],
  },
  {
    id: 'incubation',
    label: '孵化上下文',
    carries: 'incubationProjectId（+ scene=incubate）；熔炼轮带 fusionSessionId',
    wiring: [
      { file: 'components/GlobalAIAssistant.tsx', marker: "scope === 'incubation'" },
      { file: 'components/GlobalAIAssistant.tsx', marker: 'incubationProjectId: ctx.activeContext.targetId' },
      { file: 'components/GlobalAIAssistant.tsx', marker: 'fusionSessionId' },
      { file: 'api/ai.ts', marker: "payload.scene = 'incubate'" },
      { file: 'api/ai.ts', marker: 'payload.fusion_session_id = options.fusionSessionId' },
    ],
  },
  {
    id: 'creative',
    label: '创作上下文',
    carries: 'novelId（当前作品）；选区/引用走上下文锚点显式带入，正文不自动进模型',
    wiring: [
      { file: 'components/GlobalAIAssistant.tsx', marker: "scope === 'editor'" },
      { file: 'components/GlobalAIAssistant.tsx', marker: 'novelId: Number(currentNovel.id)' },
      { file: 'api/ai.ts', marker: 'payload.novel_id = options.novelId' },
    ],
  },
] as const;

export interface AiPanelCapabilitySpec {
  /** 稳定键（测试 id 用） */
  key: string;
  /** 人话名字 */
  name: string;
  /** 共享件唯一真源（相对 ui-frontend/src/） */
  owner: string;
  /** 面板源码里必须出现的 import 模块之一（相对 src/ 的路径或 npm 风格别名） */
  importFrom: readonly string[];
  /** 共享件写进 DOM 的标记；approval 只在真有工单时出现，故只做源码断言 */
  dom: { kind: 'capability' | 'testid'; value: string } | null;
  /** 允许缺席的面板 + 必须写清的原因（缺席也要被测试看见，不许悄悄不同） */
  exempt?: Partial<Record<AiPanelId, string>>;
}

/**
 * 「交互骨架」清单：统一面板三种上下文必须一致（除 exempt 写明的原因）。
 *
 * T-409（本清单自身的一次体检）：用户点名的三件「好像只有全局有」——消息排队、轨迹面板、
 * 记忆胶囊 —— 复核结论是**三处都该有、也都已经有了**，因此这三条**没有**exempt：
 *   · queue  —— 三处面板都有长对话，生成中再发是常态 ⇒ 同步（孵化/创作各接一次共享件）；
 *   · trace  —— 三处都是长对话，都要能看时间线与表格 ⇒ 同步（同一个 TracePanel）；
 *   · memory —— 记忆在后端只有一份（/api/ai/memory/*），三处看到的必须是同一批 ⇒ 同步。
 * 唯一一处「曾经声明了同步、实际没接线」的是孵化面板的记忆胶囊（写死 count=0 + 一句
 * 「本面板尚未接入记忆库」）：T-409 把它接到 useMemoryCapsule 上，理由与证据落在
 * docs/T-409-三面板排队轨迹记忆一致.md，防止下次又变成一句注释。 */
export const AI_PANEL_CAPABILITIES: readonly AiPanelCapabilitySpec[] = [
  {
    key: 'composer',
    name: '输入卡（多行输入 + Enter 入队 / Ctrl+Enter 插话）',
    // 键位语义的单一真源就在 owner 里：DEFAULT_BUSY_ENTER_ACTION = 'enqueue'，
    // 面板不许各写一份（T-375 parity 测试逐个面板断言没有 override）。
    owner: 'components/ai/ComposerBar.tsx',
    importFrom: ['@/components/ai/ComposerBar'],
    dom: { kind: 'capability', value: 'composer' },
  },
  {
    key: 'model-effort',
    name: '模型 + 思考强度',
    // 真实现 AiPanelModelBar 在 AiPanelAnatomy；旧转出口 ModelEffortControl.tsx
    // 已于 2026-12-20 死代码清理批删除，清单不指向它。
    owner: 'components/ai/AiPanelAnatomy.tsx',
    importFrom: [
      '@/components/ai/AiPanelAnatomy',
      './AiPanelAnatomy',
      // 模型条由 ComposerBar 渲染（modelId + onModelChange 两个 prop），
      // 接入共享输入卡是更强的接线，不是豁免。
      '@/components/ai/ComposerBar',
    ],
    dom: { kind: 'testid', value: 'ai-panel-model-bar' },
  },
  {
    key: 'attach',
    name: '附件按钮（圆形回形针）',
    owner: 'components/ai/AiPanelAnatomy.tsx',
    importFrom: ['@/components/ai/ComposerBar', '@/components/ai/AiPanelAnatomy', './AiPanelAnatomy'],
    dom: { kind: 'capability', value: 'attach' },
    // 旧豁免（创作面板无附件通道）随统一面板失效：三种上下文同一输入卡、
    // 同一发送通道，附件在创作上下文同样可用，不再豁免。
  },
  {
    key: 'send',
    name: '发送按钮（圆形实心 ↑ / 生成中变停止）',
    owner: 'components/ai/AiPanelAnatomy.tsx',
    importFrom: ['@/components/ai/ComposerBar', '@/components/ai/AiPanelAnatomy', './AiPanelAnatomy'],
    dom: { kind: 'capability', value: 'send' },
  },
  {
    key: 'web-search',
    name: '联网开关（输入卡底行 · 自动 / 强制 / 关）',
    owner: 'components/ai/ComposerWebSearchToggle.tsx',
    importFrom: ['@/components/ai/ComposerWebSearchToggle'],
    // 三态照后端 ai.py:1889 的 web_flag（None / True / False），DOM 标记由共享件自己写
    dom: { kind: 'capability', value: 'web-search' },
  },
  {
    key: 'steps',
    name: '步骤卡（思考 / 工具 / 代码 / 结果，与对话同源）',
    owner: 'components/ai/MessageSteps.tsx',
    importFrom: ['@/components/ai/MessageSteps'],
    dom: { kind: 'testid', value: 'ai-message-steps' },
    // T-375 时期这条挂着 exempt.global：全局面板的步骤是在消息气泡里自绘的
    // （ThinkingBlock / ExecutionProcessBlock / MessageTimelineBlock 三选二自己拼），
    // 因此「三处步骤卡长得不一样」。T-398 把全局的消息渲染换成共享 MessageSteps 后，
    // 豁免失去事实依据 ⇒ 已删除。缺口的替代是**卡**不是注释：C-1（docs/改造执行方案.md §27.41）
    // 现在关闭，若再有人把全局改回自绘，t375 的遍历断言会直接点名。
  },
  {
    key: 'queue',
    name: '消息排队（编辑 / 立即发送 / 删除 / 暂停语义）',
    owner: 'components/GlobalAIAssistant.queue.tsx',
    importFrom: [
      '@/components/ai/MessageQueue',
      '@/components/GlobalAIAssistant.queue',
      './GlobalAIAssistant.queue',
    ],
    dom: { kind: 'capability', value: 'queue' },
  },
  {
    key: 'trace',
    name: '轨迹（与步骤卡同源）',
    owner: 'components/ai/AssistantTrajectory.tsx',
    importFrom: [
      '@/components/ai/TracePanel',
      '@/components/ai/AssistantTrajectory',
      './AssistantTrajectory',
    ],
    dom: { kind: 'capability', value: 'trace' },
  },
  {
    key: 'approval',
    name: '审批卡片栈',
    owner: 'components/ai/AIWriteApprovalHost.tsx',
    importFrom: [
      '@/components/ai/ApprovalHost',
      '@/components/ai/AIWriteApprovalHost',
      './AIWriteApprovalHost',
    ],
    // 宿主没有工单时返回 null：DOM 里看不到标记是正常态，故只做源码断言
    dom: null,
  },
  {
    key: 'memory',
    name: '记忆胶囊入口',
    owner: 'components/ai/MemoryCapsule.tsx',
    importFrom: ['@/components/ai/MemoryCapsuleEntry', '@/components/ai/MemoryCapsule', './MemoryCapsule', '@/components/ai/assistant/AssistantMemoryDrawer', './ai/assistant'],
    dom: { kind: 'capability', value: 'memory' },
  },
] as const;

/**
 * 允许差异（业务差异，不是缺陷）。这些不进上面的清单：抹平它们会把业务功能抹掉。
 * 报告里的「保留 vs 统一」差异表就是这个数组 + AI_PANEL_CAPABILITIES。
 */
export const AI_PANEL_BUSINESS_DIFFS: readonly { key: string; name: string; why: string }[] = [
  {
    key: 'context-inject',
    name: '上下文注入（引用上文 / @锚定 / 跨书参考）',
    why: '同一面板按上下文读不同材料：全局读当前页面，孵化带项目/熔炼会话，创作带作品与显式引用（正文不自动进模型）',
  },
  {
    key: 'anchors',
    name: '引用上文 / 群聊胶囊',
    why:
      '锚点内容随上下文变（创作 @锚定 + 跨书参考，全局引用上下文 + 群聊），入口同一套，不按上下文拆能力。' +
      '（联网曾经也在这条差异里 —— T-364 已统一成输入卡底行的共享件，见上面的 web-search）',
  },
  {
    key: 'business-actions',
    name: '业务动作（采纳候选 / 插入正文 / 生图）',
    why: '落点随上下文变：创作上下文可插入章节正文，全局/孵化只做对话与候选采纳',
  },
] as const;

/** 给定上下文 + 能力：允许缺席时返回原因，否则 null */
export function capabilityExemption(
  spec: AiPanelCapabilitySpec,
  panel: AiPanelId,
): string | null {
  return spec.exempt?.[panel] ?? null;
}

/** 某个上下文在清单里「应该具备」的能力（去掉豁免的） */
export function requiredCapabilities(panel: AiPanelId): readonly AiPanelCapabilitySpec[] {
  return AI_PANEL_CAPABILITIES.filter((spec) => !capabilityExemption(spec, panel));
}
