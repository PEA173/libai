/**
 * T-363 三处 AI 面板的**共享能力清单**（机器可读的契约）。
 *
 * 为什么要有这个文件：用户反复指出「孵化ai、创作ai，总是和全局ai不一样」。根因不是某处
 * 写错了一个按钮，而是**同一件事在三处各写一遍**——只要没有一份「必须一致的能力清单」，
 * 下次给全局面板加能力还会漏掉另外两处。
 *
 * 用法：
 *   - 测试（__tests__/t375.threePanelParity.test.tsx）**真的存在**，逐条遍历本清单断言：
 *     三处都 import 了 owner 这个共享件、都真的渲染了它、DOM 标记由共享件自己写；
 *     缺一条就红，失败信息直接点名「哪个面板缺哪条能力」。
 *     （T-363 时期这里写的 t363.threePanelParity.test.tsx 全仓不存在 —— 声明了一个没人
 *      执行的闸门，等于没有闸门。T-375 补上真文件，并把这句注释指向它。）
 *   - 文档（docs/T-363-三面板一致.md）直接从这份清单生成，不再手抄；
 *   - 以后要给 AI 面板加能力：先往这里加一条（owner + dom 标记 + 允许缺席的面板与原因），
 *     再加共享件，最后三个面板各接一次。清单里没有的能力，等于「没人保证三处一致」。
 *
 * 标记纪律：dom 标记由**共享件自己**写，面板不许手写。面板只要漏接共享件，标记就不见了，
 * 测试立刻红——这样「一致」是被结构保证的，不是靠人记得。
 */

export type AiPanelId = 'global' | 'incubation' | 'creative';

export interface AiPanelFileSpec {
  id: AiPanelId;
  /** 人话名字（报告 / 失败信息里用） */
  label: string;
  /** 相对 ui-frontend/src/ 的路径 */
  file: string;
}

export const AI_PANEL_FILES: readonly AiPanelFileSpec[] = [
  { id: 'global', label: '全局 AI 面板', file: 'components/GlobalAIAssistant.tsx' },
  { id: 'incubation', label: '孵化 AI 副驾', file: 'components/incubation/AICopilotPanel.tsx' },
  { id: 'creative', label: '创作 AI 面板', file: 'views/editor/AIChatPanel.tsx' },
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
 * 「交互骨架」清单：三处必须一致（除 exempt 写明的原因）。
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
    owner: 'components/ai/ModelEffortControl.tsx',
    importFrom: [
      '@/components/ai/ModelEffortControl',
      '@/components/ai/AiPanelAnatomy',
      './AiPanelAnatomy',
      // 创作面板不自己 import 模型条：它由 ComposerBar 渲染（modelId + onModelChange 两个 prop），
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
    exempt: {
      // T-375：豁免原来是漏的 —— 孵化面板同样没有附件通道（AICopilotPanel 的 ComposerBar
      // 不传 onAttach），清单却只给创作写了豁免。补上后「声明 = 事实」由测试保证。
      // T-409：这两条**复核后仍然成立**（不是没人修）：豁免的成立条件是「后端通道能不能收附件」，
      // 而 /incubate/assistant/chat 与 /ai/chat 至今都没有附件入参。卡号写进理由里，
      // 由 t409 的测试强制「每条豁免都必须带卡号」，免得以后变成无主的永久豁免。
      incubation:
        '孵化对话通道（runAssistantChat → /incubate/assistant/chat）没有附件传输能力；' +
        '按「能用的才展示」纪律不放大按钮，也不假装能传。要补就先补后端通道，再删掉这条豁免。' +
        '［卡号 T-375（补记豁免）/ T-409（复核仍成立）］',
      creative:
        '创作面板的发送通道（ChapterEditor.handleSendMessage → /ai/chat）没有附件传输能力；' +
        '按「能用的才展示」纪律不放大按钮，也不假装能传。要补就先补后端通道，再删掉这条豁免。' +
        '［卡号 T-375（初始豁免）/ T-409（复核仍成立）］',
    },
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
    name: '联网开关（输入卡底行 · 自判 / 强制 / 关）',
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
    importFrom: ['@/components/ai/MemoryCapsuleEntry', '@/components/ai/MemoryCapsule', './MemoryCapsule'],
    dom: { kind: 'capability', value: 'memory' },
  },
] as const;

/**
 * 允许差异（业务差异，不是缺陷）。这些不进上面的清单：抹平它们会把业务功能抹掉。
 * 报告里的「保留 vs 统一」差异表就是这个数组 + AI_PANEL_CAPABILITIES。
 */
export const AI_PANEL_BUSINESS_DIFFS: readonly { key: string; name: string; why: string }[] = [
  {
    key: 'stage-tasks',
    name: '阶段任务 chip（孵化）',
    why: '孵化按阶段给 3 个预置任务，任务内容来自 constants/incubationStageTasks，属业务数据，三处不可能同名',
  },
  {
    key: 'context-inject',
    name: '上下文注入（引用上文 / @锚定 / 跨书参考）',
    why: '三处读的上下文不同：全局读当前页面，孵化读阶段草稿 + 全项目诊断，创作读章节正文 + 锚定',
  },
  {
    key: 'anchors',
    name: '引用上文 / 群聊胶囊',
    why:
      '创作面板是 @锚定 + 跨书参考，全局面板是引用上下文 + 群聊，孵化是阶段任务；能力集不同，不统一。' +
      '（联网曾经也在这条差异里 —— T-364 已统一成输入卡底行的共享件，见上面的 web-search）',
  },
  {
    key: 'business-actions',
    name: '业务动作（采纳候选 / 插入正文 / 生图）',
    why: '各面板的落点不同：孵化写阶段草稿，创作插入章节正文，全局只做对话',
  },
] as const;

/** 给定面板 + 能力：允许缺席时返回原因，否则 null */
export function capabilityExemption(
  spec: AiPanelCapabilitySpec,
  panel: AiPanelId,
): string | null {
  return spec.exempt?.[panel] ?? null;
}

/** 某个面板在清单里「应该具备」的能力（去掉豁免的） */
export function requiredCapabilities(panel: AiPanelId): readonly AiPanelCapabilitySpec[] {
  return AI_PANEL_CAPABILITIES.filter((spec) => !capabilityExemption(spec, panel));
}
