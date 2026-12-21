// @vitest-environment jsdom
/**
 * 编辑器菜单合并线 C（AI 入口）回归闸门：
 * 续写只留工具栏门禁版、改写只留选区浮条、检查只留审稿菜单（面板侧）；
 * @专家/空态推荐卡/面板选区菜单/#引用双入口/CreativeAIPanels 下线；
 * 面板写回接 AiChangeBar 留痕；风格配置并入策略。
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { INLINE_AI_ACTIONS } from '../editorTypes';
import { AssistantEmptyState } from '@/components/ai/assistant/AssistantEmptyState';

const SRC = resolve(__dirname, '../../..');
const read = (rel: string) => readFileSync(resolve(SRC, rel), 'utf8');

describe('线C 续写/改写/检查唯一入口（面板侧）', () => {
  it('选区浮条动作表没有「续写」（续写只留工具栏门禁版），改写类保留', () => {
    const labels = INLINE_AI_ACTIONS.map((a) => a.label);
    expect(labels).not.toContain('续写');
    expect(labels).toEqual(expect.arrayContaining(['改写', '润色', '去AI味']));
  });
  it('编辑器上下文不再注入快捷芯片（续写/润色/检查/推演）', () => {
    const src = read('views/editor/hooks/useEditorAIAdapter.ts');
    expect(src).not.toContain('quickPrompts');
    for (const label of ['续写下一段', '润色去AI味', '检查节奏与人设', '推演章末钩子']) {
      expect(src).not.toContain(label);
    }
  });
  it('面板选区智能菜单整删（组件+动作表+划词监听）', () => {
    expect(existsSync(resolve(SRC, 'components/ai/SelectionSmartMenu.tsx'))).toBe(false);
    expect(read('components/GlobalAIAssistant.types.ts')).not.toContain('SELECTION_ACTIONS');
    const panel = read('components/GlobalAIAssistant.tsx');
    expect(panel).not.toContain('selectionPopup');
    expect(panel).not.toContain('handleSelectionAction');
  });
});

describe('线C @专家 / 空态推荐卡 / #引用双入口下线', () => {
  it('@ 只剩添加标签页，无专家角色表与定向注入', () => {
    const panel = read('components/GlobalAIAssistant.tsx');
    expect(panel).not.toContain('expertList');
    expect(panel).not.toContain('expertDirectives');
    expect(panel).not.toContain('黄金三章推演');
    expect(panel).toContain('添加标签页');
  });
  it('# 引用选择器下线，引用只留按钮菜单且含跨会话记忆', () => {
    const panel = read('components/GlobalAIAssistant.tsx');
    expect(panel).not.toContain('showContextPicker');
    expect(panel).not.toContain('contextPickerOptions');
    expect(panel).toContain('addMemoryAnchor');
    expect(panel).toContain('跨会话记忆库');
  });
  it('空态推荐池整删，空态只留引导句', () => {
    expect(read('components/GlobalAIAssistant.types.ts')).not.toContain('getPageRecommendationPool');
    expect(existsSync(resolve(SRC, 'components/__tests__/pageRecommendations.test.ts'))).toBe(false);
    render(<AssistantEmptyState locationPathname="/chapters/1" activeTabTitle="第 1 章" />);
    expect(screen.getByText(/续写用工具栏「AI续写」，改写选中正文，检查走审稿菜单/)).toBeInTheDocument();
    expect(screen.queryByText(/换一换|AI 实时深度定制/)).not.toBeInTheDocument();
  });
});

describe('线C 死文件 / 写回留痕 / 风格并入策略', () => {
  it('CreativeAIPanels 死文件整删且无引用', () => {
    expect(existsSync(resolve(SRC, 'views/editor/CreativeAIPanels.tsx'))).toBe(false);
  });
  it('面板写回发留痕事件，useInlineAI 并入 AiChangeBar 快照', () => {
    const adapter = read('views/editor/hooks/useEditorAIAdapter.ts');
    expect(adapter).toContain('PANEL_AI_WRITE_EVENT');
    expect(adapter).toContain('highlightAiChange');
    const inline = read('views/editor/hooks/useInlineAI.ts');
    expect(inline).toContain('libai:panel-ai-write');
    expect(inline).toContain('setAiChangeSnapshots');
  });
  it('风格配置只在策略面板出现，工具菜单/抽屉旧入口下线', () => {
    expect(read('views/editor/PolicySettingsPanel.tsx')).toContain('文风（风格配置');
    expect(read('views/editor/PolicySettingsPanel.tsx')).toContain('embedded');
    expect(read('views/editor/EditorToolbar.tsx')).not.toContain('onOpenStyleProfile');
    expect(read('views/editor/components/EditorDrawerCluster.tsx')).not.toContain('StyleProfileSelector');
    expect(read('views/editor/ChapterEditor.tsx')).not.toContain('styleProfileSelectorOpen');
  });
});
