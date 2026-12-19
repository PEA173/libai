// @vitest-environment jsdom
/** 全修批3A：假开关死控件+死代码（设置/对话/模型域）回归闸门。 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { ASSISTANT_HEADER_TOOL_ORDER } from '../AssistantHeaderTools';
import { SlashAndContextMenus } from '../assistant/SlashAndContextMenus';
import { flashAttnText } from '@/views/settings/localEngineTelemetry';

const SRC = resolve(__dirname, '../../..');
const read = (rel: string) => readFileSync(resolve(SRC, rel), 'utf8');

describe('批3A 死文件已删', () => {
  const dead = [
    'views/settings/ObsidianSettings.tsx',
    'views/settings/RankingSourceDiagnosticSection.tsx',
    'views/editor/chapter/ChapterAiPanel.tsx',
    'components/ai/QuickCommandRow.tsx',
    'components/ai/ChatTransportSettings.tsx',
  ];
  it.each(dead)('%s 不存在', (rel) => {
    expect(existsSync(resolve(SRC, rel))).toBe(false);
  });
  it('ChapterEditor 不再有写死关闭的 AI 面板块', () => {
    const src = read('views/editor/ChapterEditor.tsx');
    expect(src).not.toContain('ChapterAiPanel');
    expect(src).not.toContain('{false && (');
  });
});

describe('批3A 头部工具目录只剩活面板真用的 2 件', () => {
  it('目录 = sessions + newChat', () => {
    expect([...ASSISTANT_HEADER_TOOL_ORDER]).toEqual(['sessions', 'newChat']);
  });
});

describe('批3A 下载残留字段与空卡已删', () => {
  it('前后端都不再有 auto_check/batch 字段，设置页没有下载方式空卡', () => {
    for (const rel of [
      'views/settings/DownloadExportSettingsSection.tsx',
      'api/downloader.ts',
    ]) {
      const src = read(rel);
      expect(src).not.toContain('auto_check_book_updates');
      expect(src).not.toContain('batch_download_long_books');
    }
    expect(read('views/settings/DownloadExportSettingsSection.tsx')).not.toContain("title: '下载方式'");
  });
});

describe('批3A 自定义指令管理有真入口', () => {
  it('斜杠菜单「管理我的模板」点击触发 onOpenManageCommands', () => {
    const onOpen = vi.fn();
    render(
      <SlashAndContextMenus
        slashMenuPos={{ top: 400, left: 10, width: 320 }}
        showSlashMenu
        slashSelectedIdx={0}
        filteredCommands={[]}
        filteredCustomCmds={[]}
        onOpenManageCommands={onOpen}
        onSelectSlashIdx={() => {}}
        onExecuteSlashCommand={() => {}}
        onSelectCustomCommand={() => {}}
        showContextPicker={false}
        contextPickerIdx={0}
        contextPickerOptions={[]}
        onSelectContextPickerIdx={() => {}}
        onSelectContextPickerItem={() => {}}
        showMentionMenu={false}
        mentionIdx={0}
        mentionOptions={[]}
        onSelectMentionIdx={() => {}}
        onSelectMentionItem={() => {}}
      />,
    );
    fireEvent.click(screen.getByTestId('slash-manage-custom-commands'));
    expect(onOpen).toHaveBeenCalledTimes(1);
  });
});

describe('批3A 规划模式单路径 / 连接手动档 / video_gen / Flash / 推荐折叠', () => {
  it('/plan 与头部菜单同一 isPlanMode 面板，不再走内核 plan 拦截', () => {
    const src = read('components/GlobalAIAssistant.tsx');
    expect(src).not.toContain('setChatPlanMode');
    expect(src).toContain('setIsPlanMode(true)');
    expect(src).toContain('handleRegeneratePlan(goal)');
  });
  it('联网设置里没有对话连接方式手动档', () => {
    expect(read('components/ai/WebSearchSettings.tsx')).not.toContain('对话连接方式');
  });
  it('video_gen 不再被绑定区过滤掉', () => {
    expect(read('views/ai-tools/ModelConfig.tsx')).not.toContain("domain.key !== 'video_gen'");
  });
  it('Flash Attention 未开启指引不再指向不存在的模型配置开关', () => {
    expect(flashAttnText('off').note).not.toContain('模型配置里调整');
    expect(flashAttnText('off').note).toContain('没有手动开关');
  });
  it('按显卡推荐折叠区用户可控，按钮先展开再滚动', () => {
    const src = read('views/settings/LocalEngine.tsx');
    expect(src).toContain('onToggle={(e) => setRecommendOpen');
    expect(src).toContain('setRecommendOpen(true)');
    expect(src).not.toContain('open={data.engines.some((e) => e.running)}');
  });
});
