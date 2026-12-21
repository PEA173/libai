// @vitest-environment jsdom
/**
 * T-396（T-393 遗留）：工具进度一有动静就拉审批工单。
 *
 * 病史：T-393 只把「发消息 + 工具动静 → nudgeApprovalPull()」接进了全局面板；
 * 旧创作面板不在名单里，写权限审批卡只能等 4 秒一轮的稳态轮询，首卡最坏 4s+。
 * 2026-12-20 死代码清理：旧创作面板 AIChatPanel 已删，创作即统一面板
 * GlobalAIAssistant 切上下文，本文件改钉现行两条 nudge 路径：
 *   ① 工具进度公共入口 onToolProgressShared（assistantUtils）真的叫醒审批宿主；
 *   ② 统一面板 sendMessage 一发消息就 nudge（源码断言，防只 import 不调用）。
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, it, expect, vi } from 'vitest';
import '@testing-library/jest-dom/vitest';

vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn(async () => ({ data: {} })),
    post: vi.fn(async () => ({ data: {} })),
  },
  zhErr: (e: unknown) => String(e),
}));

import { APPROVAL_NUDGE_EVENT } from '@/components/ai/AIWriteApprovalHost';
import { onToolProgressShared } from '@/components/ai/assistant/assistantUtils';

describe('T-396 统一面板 nudge（创作上下文同路）', () => {
  it('源码断言：发送与工具进度两处都调了 nudgeApprovalPull（不是只 import）', () => {
    const panel = readFileSync(
      resolve(__dirname, '../../../components/GlobalAIAssistant.tsx'),
      'utf-8',
    );
    expect(panel).toContain("from '@/components/ai/AIWriteApprovalHost'");
    const sendBlock = panel.slice(panel.indexOf('const sendMessage'));
    expect(sendBlock.slice(0, 2000)).toContain('nudgeApprovalPull()');

    const utils = readFileSync(
      resolve(__dirname, '../../../components/ai/assistant/assistantUtils.ts'),
      'utf-8',
    );
    const progressBlock = utils.slice(utils.indexOf('export function onToolProgressShared'));
    expect(progressBlock.slice(0, 300)).toContain('nudgeApprovalPull()');
  });

  it('行为断言：工具进度一到 ⇒ 窗口上真的出现唤醒事件', () => {
    const nudges: string[] = [];
    const onNudge = (e: Event) => nudges.push(e.type);
    window.addEventListener(APPROVAL_NUDGE_EVENT, onNudge);
    try {
      expect(nudges.length, '没有工具动静时不该乱叫醒').toBe(0);
      onToolProgressShared({ tool: 'novel_list', status: 'done' } as any);
      expect(nudges, '工具一有动静必须叫醒审批宿主').toEqual([APPROVAL_NUDGE_EVENT]);
    } finally {
      window.removeEventListener(APPROVAL_NUDGE_EVENT, onNudge);
    }
  });
});
