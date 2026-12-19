/** 批3D 死控件死代码：四八章域死文件已删、手机假审批/假指令不回潮、下载假默认不回潮。 */
import { describe, it, expect } from 'vitest';
import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const SRC = resolve(__dirname, '../../..');
const read = (rel: string) => readFileSync(resolve(SRC, rel), 'utf-8');

describe('批3D 死文件已删', () => {
  const dead = [
    'reader/components/AnalysisGatePanel.tsx',
    'views/drama/DramaLocked.tsx',
    'constants/dramaAccess.ts',
  ];
  it.each(dead)('%s 不存在', (rel) => {
    expect(existsSync(resolve(SRC, rel))).toBe(false);
  });
});

describe('批3D 手机无假审批/假指令', () => {
  const code = read('views/mobile/MobileCompanionView.tsx');
  it('无审批卡、无 SEND_CHAT、无 AI 快捷指令', () => {
    expect(code).not.toContain('activeApproval');
    expect(code).not.toContain('SEND_CHAT');
    expect(code).not.toContain('生成本章大纲');
    expect(code).not.toContain('审批与指令');
  });
  it('发送真同步到电脑备忘', () => {
    expect(code).toContain('/settings/mobile/memo/sync');
  });
});

describe('批3D 下载详情无假默认', () => {
  const code = read('components/downloader/FanqieNovelDetailModal.tsx');
  it('无 17 秒/9.0 分/官方进度待同步', () => {
    expect(code).not.toContain('本机阅读 17 秒');
    expect(code).not.toContain("score: '9.0'");
    expect(code).not.toContain('官方进度待同步');
  });
});

describe('批3D 技能系统规则不用假开关', () => {
  it('系统提示词列表显示常开标签而非禁用开关', () => {
    const code = read('views/ai-tools/SkillManagerPro.tsx');
    expect(code).toContain('系统规则 · 常开');
    expect(code).not.toContain('checked disabled');
  });
});
