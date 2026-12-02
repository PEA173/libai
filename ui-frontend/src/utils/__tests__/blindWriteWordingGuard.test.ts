/**
 * 「未拆书」这件事只许有一种叫法：仅标题参考（#44 定的单一口径）
 *
 * 同一件事在三处各说一次话，用户就学不会这个词：注入分节标题、阶段页常显标签、
 * 素材列表的来源标注、以及无拆书时的软门禁弹窗。这里按仓库既有的源码守卫做法
 * （见 OutlineMountGuard.test.ts）直接扫源文件，禁止旧叫法回流。
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const SRC = (p: string) => resolve(__dirname, '../../..', p);

const INJECTION = 'src/utils/incubationContext.ts';
const BUTTON = 'src/components/incubation/StageAiGenerateButton.tsx';
const MATERIALS = 'src/components/incubation/SourceStagePanel.tsx';

describe('未拆书措辞单一口径', () => {
  it('旧叫法「仅扫榜卡（未拆书）」不得回流', () => {
    for (const f of [INJECTION, BUTTON, MATERIALS]) {
      expect(readFileSync(SRC(f), 'utf8'), f).not.toContain('仅扫榜卡');
    }
  });

  it('注入侧与提示词侧用同一个标记词', () => {
    expect(readFileSync(SRC(INJECTION), 'utf8')).toContain('仅标题参考');
  });

  it('无拆书软门禁也点名「仅标题参考」，不只说"没有拆书记录"', () => {
    expect(readFileSync(SRC(BUTTON), 'utf8')).toContain('仅标题参考');
  });

  it('素材列表里未拆书的来源标注不再写成"市场情报"（那是维度名，不是状态）', () => {
    const src = readFileSync(SRC(MATERIALS), 'utf8');
    expect(src).not.toContain("'仅扫榜市场情报'");
    expect(src).toContain('未拆书·仅标题参考');
  });
});
