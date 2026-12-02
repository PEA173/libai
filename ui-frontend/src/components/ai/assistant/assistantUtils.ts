import { nudgeApprovalPull } from '@/components/ai/AIWriteApprovalHost';
import { useWorkbenchConsoleStore } from '@/stores/useWorkbenchConsoleStore';
import type { Message, ToolProgressEvent } from '@/components/GlobalAIAssistant.types';

/** 消息用时片段：返回「 · 2.3s」这样的可拼接字符串，无有效值返回空串 */
export function formatMsgDuration(ms?: number): string {
  if (ms == null || !Number.isFinite(ms) || ms < 0) return '';
  if (ms < 1000) return ` · ${Math.round(ms)}ms`;
  if (ms < 60_000) return ` · ${(ms / 1000).toFixed(1)}s`;
  const s = Math.round(ms / 1000);
  return ` · ${Math.floor(s / 60)}m ${s % 60}s`;
}

/** 剥离系统注入的上下文感知前缀，提取用户原始指令（用于轮次显示与历史消息传递） */
export function stripContextPrefix(text: string): string {
  if (!text) return '';
  return text.replace(/^【(?:系统感知|参考资料|当前感知)[^]*?(?:用户指令】|模型回答用户指令：)\s*/s, '').trim();
}

/**
 * 多版本池归一。不变式：`alternatives` 池包含**全部**版本（含当前显示的 content），
 * `alternativeIndex` 指向池中当前显示的那条。
 * 旧编码（content 不在池里 / 索引错位，2026-10-02 前的存量会话）在读取时自愈，
 * 否则切换一次就会把正在显示的版本从历史里挤丢。
 */
export function normalizeAlternativeVersions(msg: Message): { pool: string[]; idx: number } {
  const alts = msg.alternatives || [];
  if (alts.includes(msg.content)) {
    const idx = msg.alternativeIndex != null && alts[msg.alternativeIndex] === msg.content
      ? msg.alternativeIndex
      : alts.indexOf(msg.content);
    return { pool: alts, idx: Math.max(0, idx) };
  }
  return { pool: [msg.content, ...alts], idx: 0 };
}

/**
 * T-393：每一处工具进度回调的公共入口 —— 除了把日志投影进控制台，
 * 还要**叫醒审批宿主**：写工具被权限门拦下的那一刻，工单就在后端生成了，
 * 而这张卡不该等 4 秒轮询（后端没有推送通道，SSE 的工具事件就是这里唯一的「有动静」信号）。
 */
export function onToolProgressShared(progress: ToolProgressEvent): void {
  nudgeApprovalPull();
  projectToolToWorkbenchConsole(progress);
}

/** 实时将终端或底层工具日志投影至工作台控制台 */
export function projectToolToWorkbenchConsole(progress: ToolProgressEvent): void {
  const toolName = (progress.tool || '').toLowerCase();
  const isTerminalTool =
    toolName === 'terminal' ||
    toolName === 'cmd' ||
    toolName === 'bash' ||
    toolName === 'pwsh' ||
    toolName === 'shell' ||
    toolName.startsWith('terminal_');

  const consoleStore = useWorkbenchConsoleStore.getState();

  if (isTerminalTool) {
    if (progress.message) {
      const lineType =
        progress.status === 'error'
          ? 'stderr'
          : progress.status === 'success' || progress.status === 'done'
          ? 'success'
          : 'stdout';
      consoleStore.appendTerminalLine(lineType, progress.message);
    }
  }

  // 工具完成或失败时，刷新控制台的任务监控与审计流水线
  if (progress.status === 'done' || progress.status === 'success' || progress.status === 'error') {
    void consoleStore.fetchTaskEvents();
  }
}

/** T-348：底部常驻审批舱最多铺几张卡片，其余收进「还有 N 条」 */
export const MAX_VISIBLE_ACTION_DOCKS = 2;
