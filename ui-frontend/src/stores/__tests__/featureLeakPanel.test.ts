/**
 * 功能漏修复批1（A1/A5/A6/A7/A8/A9）：统一面板上下文切换与静默隐藏。
 * 行为测 store/计数/文案；巨型 GlobalAIAssistant 用源码守卫钉住关键接线
 * （常驻宿主、空态快捷指令、detached 写回置灰、作者规则不串书、菜单按 scope）。
 */
import { readFileSync } from 'fs';
import { resolve } from 'path';
import { beforeEach, describe, expect, it } from 'vitest';
import { useAIContextStore } from '../useAIContextStore';
import {
  __resetPendingApprovalCountForTest,
  getPendingApprovalCount,
  setPendingApprovalCount,
} from '@/components/ai/AIWriteApprovalHost';
import { authorRulesHint } from '@/components/ai/ComposerAuthorRulesToggle';

const globalSrc = readFileSync(
  resolve(__dirname, '../../components/GlobalAIAssistant.tsx'),
  'utf8',
);
const modalsSrc = readFileSync(
  resolve(__dirname, '../../components/ai/assistant/AssistantModalsHost.tsx'),
  'utf8',
);

const ctx = (over: Record<string, unknown> = {}) => ({
  scope: 'editor' as const,
  targetId: 'novel-1',
  targetTitle: '书一',
  ...over,
});

beforeEach(() => {
  useAIContextStore.setState({
    activeContext: null,
    detached: false,
    sessionFilter: 'context',
    missingContext: null,
    lastTargetKey: null,
  });
  __resetPendingApprovalCountForTest();
});

describe('A9 注册缺失明示 + cleanup 不冲 detached/filter', () => {
  it('setMissingContext 与通用模式可区分，register 同 scope 清除缺失', () => {
    const st = useAIContextStore.getState();
    st.setMissingContext({ scope: 'editor', reason: '未绑定作品' });
    expect(useAIContextStore.getState().missingContext?.scope).toBe('editor');
    expect(useAIContextStore.getState().activeContext).toBeNull();
    st.registerContext(ctx());
    expect(useAIContextStore.getState().missingContext).toBeNull();
  });

  it('clearContext 保留手动解绑与筛选；同目标重注册不冲', () => {
    const st = useAIContextStore.getState();
    st.registerContext(ctx());
    st.setDetached(true);
    st.setSessionFilter('all');
    st.clearContext('editor', 'novel-1');
    expect(useAIContextStore.getState().activeContext).toBeNull();
    expect(useAIContextStore.getState().detached).toBe(true);
    expect(useAIContextStore.getState().sessionFilter).toBe('all');
    st.registerContext(ctx({ subLabel: '第 2 章' }));
    expect(useAIContextStore.getState().detached).toBe(true);
    expect(useAIContextStore.getState().sessionFilter).toBe('all');
  });

  it('clearContext 带 targetId 时不误清新目标；换目标注册重置解绑/筛选', () => {
    const st = useAIContextStore.getState();
    st.registerContext(ctx());
    st.setDetached(true);
    st.clearContext('editor', 'other-novel');
    expect(useAIContextStore.getState().activeContext?.targetId).toBe('novel-1');
    st.registerContext(ctx({ targetId: 'novel-2', targetTitle: '书二' }));
    expect(useAIContextStore.getState().detached).toBe(false);
    expect(useAIContextStore.getState().sessionFilter).toBe('context');
  });
});

describe('A1 待审批计数', () => {
  it('计数上报/清零（悬浮球 waiting 依据）', () => {
    setPendingApprovalCount(3);
    expect(getPendingApprovalCount()).toBe(3);
    setPendingApprovalCount(0);
    expect(getPendingApprovalCount()).toBe(0);
    setPendingApprovalCount(-1);
    expect(getPendingApprovalCount()).toBe(0);
  });

  it('ApprovalHost 在 GlobalAIAssistant 常驻（收起分支也在），ModalsHost 不重复挂', () => {
    const earlyReturn = globalSrc.slice(
      globalSrc.indexOf('if (!isOpen && !hasAnyModalOrPopup)'),
      globalSrc.indexOf('return createPortal('),
    );
    expect(earlyReturn).toContain('<ApprovalHost />');
    expect(earlyReturn).toContain('pendingApprovalCount');
    expect(modalsSrc).not.toContain('<ApprovalHost');
  });
});

describe('A5/A6/A7/A8 面板接线守卫', () => {
  it('A5 快捷指令不再被 messages.length>0 守卫藏掉', () => {
    expect(globalSrc).not.toContain(
      'state.messages.length > 0 && activeAIContext && !aiContextDetached && !state.isStreaming && activeAIContext.quickPrompts',
    );
    expect(globalSrc).toContain('activeAIContext.quickPrompts.length > 0');
  });

  it('A6 写回动作 detached 时置灰而非消失', () => {
    expect(globalSrc).toContain('disabled={aiContextDetached}');
    expect(globalSrc).toContain('已解绑，写回已关');
    const actionsGuard = globalSrc.slice(
      globalSrc.indexOf('contextMessageActions={'),
      globalSrc.indexOf('ai-context-message-actions'),
    );
    expect(actionsGuard).not.toContain('!aiContextDetached');
  });

  it('A7 作者规则 novelId 随 editor targetId，不用残留 currentNovel', () => {
    expect(globalSrc).toContain('novelId={authorRulesNovelId}');
    expect(globalSrc).not.toContain('novelId={currentNovel?.id}');
    expect(globalSrc).toContain('孵化上下文不注入作品铁律');
    expect(authorRulesHint('on', false, '孵化上下文不注入作品铁律')).toContain('不注入');
  });

  it('A8 引用菜单按 scope：孵化给阶段草稿，通用/解绑明示', () => {
    expect(globalSrc).toContain('context-anchor-incubation');
    expect(globalSrc).toContain('context-anchor-unbound-note');
    expect(globalSrc).toContain("bound?.scope !== 'editor'");
  });

  it('A9 未绑定胶囊明示', () => {
    expect(globalSrc).toContain('ai-context-missing-pill');
    expect(globalSrc).toContain('未绑定作品');
  });
});
