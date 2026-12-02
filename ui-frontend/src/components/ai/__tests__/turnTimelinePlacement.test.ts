/**
 * 轮次导航轨位置守卫 —— 必须固定在对话面板右侧
 *
 * 背景：导航轨此前渲染在消息区左侧，32px 宽占住面板左边缘，遮挡了
 * 「对话列表展开」按钮。现在它作为消息区之后的 flex 兄弟节点渲染在最右侧，
 * 气泡也从「向右浮出」改为「向左浮出」。
 *
 * 没测到的部分：真实面板里的像素位置需要浏览器截图；这里守的是
 * 「DOM 顺序 + 边框/气泡方向」，防止有人把节点又挪回消息区前面。
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const ASSISTANT = readFileSync(resolve(__dirname, '../../GlobalAIAssistant.tsx'), 'utf-8');
const TIMELINE = readFileSync(resolve(__dirname, '../ConversationTurnTimeline.tsx'), 'utf-8');

describe('对话记录轮次节点导航轨固定在右侧', () => {
  it('GlobalAIAssistant 中导航轨渲染在消息区之后（即面板右侧）', () => {
    const messagesIdx = ASSISTANT.indexOf('className="ai-panel-messages"');
    const railIdx = ASSISTANT.indexOf('<ConversationTurnTimeline');
    expect(messagesIdx, '没有找到消息区，测试的锚点失效了').toBeGreaterThan(-1);
    expect(railIdx, '没有找到导航轨节点').toBeGreaterThan(-1);
    expect(railIdx, '导航轨又跑到消息区左侧了').toBeGreaterThan(messagesIdx);
  });

  it('导航轨使用左边框分隔，气泡向左浮出（不再占左侧）', () => {
    expect(TIMELINE).toContain('borderLeft:');
    expect(TIMELINE).not.toContain('borderRight:');
    expect(TIMELINE).toContain('right: 28');
    expect(TIMELINE).not.toContain('left: 28');
    expect(TIMELINE, '气泡箭头应朝右指向节点').toContain("borderLeft: '5px solid var(--ds-surface-overlay)'");
  });
});
