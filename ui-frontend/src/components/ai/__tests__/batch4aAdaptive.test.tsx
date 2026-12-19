/** 批4A 自适应+重复收敛门禁：源码级断言，防回潮。 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const read = (rel: string) => readFileSync(resolve(__dirname, rel), 'utf-8');

describe('批4A 自适应收敛', () => {
  it('下载导出：微调折叠、保存位置只露一处', () => {
    const s = read('../../../views/settings/DownloadExportSettingsSection.tsx');
    expect(s).toContain('高级微调');
    expect(s).toContain('保存位置（下载与导出）');
  });
  it('通用页：无用量跳转卡，低频卡折叠', () => {
    const s = read('../../../views/settings/Settings.tsx');
    expect(s).not.toContain('查看用量');
    expect(s).toContain('低频，点开设置');
  });
  it('MCP 表单人话 + 网址自动识别', () => {
    const s = read('../../../views/settings/MCPSettingsSection.tsx');
    expect(s).toContain('在本机运行一个程序');
    expect(s).toContain('inferTransport');
    expect(s).not.toContain('传输协议类型');
    expect(s).not.toContain('STDIO（');
  });
  it('故事账跟随当前作品', () => {
    const s = read('../../../views/settings/StoryLedgerSection.tsx');
    expect(s).toContain('followingCurrent');
    expect(s).toContain('已跟随当前作品');
  });
  it('群聊恒自动、引用单入口、斜杠死命令清理', () => {
    const g = read('../../GlobalAIAssistant.tsx');
    expect(g).toContain("mode: 'auto'");
    expect(g).not.toContain("case 'audit'");
    expect(g).not.toContain('showStyleMenu');
    expect(g).not.toContain('当前页默认不引用（正文不自动进模型）；点击后');
    const modal = read('../assistant/GroupModelSelectorModal.tsx');
    expect(modal).not.toContain('group-chat-mode-');
  });
  it('模型可见性只留一处开关', () => {
    const s = read('../../../views/ai-tools/ModelConfig.tsx');
    expect(s).toContain('管理在对话中显示的模型');
    expect(s).not.toContain('onChange={(checked) => toggleModelEnabled(model.id, checked)}');
  });
  it('推荐一条路：完整库/全网折叠兜底', () => {
    const s = read('../../../views/settings/LocalEngine.tsx');
    expect(s).toContain('推荐里没有合适的');
    expect(s).not.toContain("label: '按显存分级'");
  });
});
