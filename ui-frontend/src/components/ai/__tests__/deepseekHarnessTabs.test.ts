/**
 * DeepSeek Harness 风格：对话 / 轨迹 顶栏 Tab 切换守卫测试
 *
 * 验证：
 * 1. 顶栏包含「对话」与「轨迹」两个切换 Tab 按钮
 * 2. 轨迹模式下在面板内嵌入渲染 TracePanel
 * 3. 对话模式下渲染消息区与轮次节点导航轨
 * 4. 彻底移除旧版遮挡编辑器的 400px 外部浮出伴生板
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const ASSISTANT = readFileSync(resolve(__dirname, '../../GlobalAIAssistant.tsx'), 'utf-8');
// T-037 第一阶段：tab 条容器（role=tablist / role=tab）搬进共享壳 AssistantShell，
// 全局面板只声明「对话」「轨迹」两条 tab。守卫测试因此改读两份源码——
// 断言强度不变（tab 仍存在、仍并进头部行内、仍在内容区之前），只是容器换了归属。
const SHELL = readFileSync(resolve(__dirname, '../AssistantShell.tsx'), 'utf-8');
// T-037 第二阶段：「轨迹」标签与 TracePanel 嵌入搬进可复用件 AssistantTrajectory.tsx，
// 全局面板改为声明 <TrajectoryTabLabel> / <AssistantTrajectoryView>。守卫测试因此再读一份源码——
// 断言强度不变（轨迹标签仍在、TracePanel 仍嵌在内容区、关闭仍切回对话），只换了归属文件。
const TRAJECTORY = readFileSync(resolve(__dirname, '../AssistantTrajectory.tsx'), 'utf-8');

describe('DeepSeek Harness 风格 Tab 切换与 TracePanel 嵌入', () => {
  it('对话/轨迹两个 Tab 由共享壳渲染（role=tablist / role=tab），全局面板声明这两条 tab', () => {
    expect(SHELL).toContain('role="tablist"');
    expect(SHELL).toContain('role="tab"');
    expect(ASSISTANT).toContain("key: 'chat'");
    expect(ASSISTANT).toContain("key: 'trace'");
    expect(ASSISTANT).toContain('<TrajectoryTabLabel');
    expect(TRAJECTORY).toContain('<span>轨迹</span>');
  });

  it('Tab 条并进面板头部行内（tabsPlacement="inline"），且声明在内容区之前', () => {
    const shellIdx = ASSISTANT.indexOf('<AssistantShell');
    const tabsIdx = ASSISTANT.indexOf('tabs={[');
    const contentIdx = ASSISTANT.indexOf("mainViewTab === 'trace'");

    expect(shellIdx).toBeGreaterThan(-1);
    expect(tabsIdx).toBeGreaterThan(shellIdx);
    expect(ASSISTANT).toContain('tabsPlacement="inline"');
    expect(contentIdx).toBeGreaterThan(tabsIdx);
  });

  it('TracePanel 嵌入在主内容区，关闭时切回对话', () => {
    // 面板侧：内容区用共用视图并声明「关闭回对话」
    expect(ASSISTANT).toContain('<AssistantTrajectoryView');
    expect(ASSISTANT).toContain("onClose={() => setMainViewTab('chat')}");
    // 共用件侧（T-442）：轨迹页签挂的是**会话账本**；业务审计台账退到账本里的
    // 「详细日志」二级入口后面，仍然渲染、仍然把 onClose 传下去（不新开一级导航）
    expect(TRAJECTORY).toContain('<SessionLedgerView');
    expect(TRAJECTORY).toContain('onClose={onClose}');
    const LEDGER_VIEW = readFileSync(resolve(__dirname, '../SessionLedgerView.tsx'), 'utf-8');
    expect(LEDGER_VIEW).toContain('<BusinessTraceLog onClose={() => setDetailOpen(false)} />');
    expect(LEDGER_VIEW).toContain('LEDGER_DETAIL_ENTRY');
  });

  it('已彻底移除旧版 400px 浮动伴生板（避免遮挡编辑器）', () => {
    expect(ASSISTANT).not.toContain('width: 400');
    expect(ASSISTANT).not.toContain('hasActiveTrace && (');
  });
});
