/**
 * T-474 e · 溯源断言：三个入口不许再有自己的匹配逻辑
 *
 * 从 T-474 起，「命令面板 / 斜杠菜单 / 全局助手的 / 菜单」只有一份排序实现：
 *   utils/rankByName.ts        ← 唯一的打分与高亮区间
 *   utils/commandRanking.ts    ← 唯一的三个适配层
 * 本文件扫源码把这条钉死：谁再往入口里塞一套 includes / startsWith 过滤，这里会红。
 */
import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const read = (relative: string) => fs.readFileSync(path.resolve(HERE, relative), 'utf-8');

const PALETTE = read('../../components/layout/CommandPalette.tsx');
const ASSISTANT = read('../../components/GlobalAIAssistant.tsx') + '\n' + read('../../components/ai/assistant/SlashAndContextMenus.tsx');
const ADAPTERS = read('../commandRanking.ts');
const RANKER = read('../rankByName.ts');

/** 去掉注释，避免注释里提到旧写法就误报 */
const stripComments = (source: string) =>
  source.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

const PALETTE_CODE = stripComments(PALETTE);
const ASSISTANT_CODE = stripComments(ASSISTANT);

describe('T-474 e · 入口源码里只剩一套实现', () => {
  it('命令面板：不再有 includes 子串过滤，也没有本地 matches 助手', () => {
    expect(PALETTE_CODE).not.toMatch(/\.includes\(/);
    expect(PALETTE_CODE).not.toMatch(/function matches\(/);
    expect(PALETTE).toContain("from '@/utils/commandRanking'");
    expect(PALETTE_CODE).toContain('rankPaletteEntries(');
  });

  it('斜杠菜单：不再有 startsWith 过滤', () => {
    expect(ASSISTANT_CODE).not.toMatch(/startsWith\(state\.slashFilter\)/);
    expect(ASSISTANT_CODE).not.toMatch(/SLASH_COMMANDS\.filter\(/);
    expect(ASSISTANT).toContain("from '@/utils/commandRanking'");
    expect(ASSISTANT_CODE).toContain('rankSlashCommands(');
    expect(ASSISTANT_CODE).toContain('rankCustomSlashCommands(');
  });

  it('适配层只调 rankByName，自己不算分', () => {
    expect(ADAPTERS).toContain("from './rankByName'");
    expect(stripComments(ADAPTERS)).toMatch(/rankByName\(/);
    expect(stripComments(ADAPTERS)).not.toMatch(/alignmentScore|boundaryBonus|startsWith\(|\.includes\(/);
  });

  it('打分与边界加权只在 rankByName.ts 里存在一份', () => {
    for (const [name, source] of Object.entries({ PALETTE_CODE, ASSISTANT_CODE, ADAPTERS })) {
      expect({ name, hit: /alignmentScore|boundaryBonus/.test(source) }).toEqual({ name, hit: false });
    }
    expect(RANKER).toContain('function alignmentScore');
    expect(RANKER).toContain('function boundaryBonus');
  });

  it('高亮只走统一组件，入口里没有裸 <mark', () => {
    for (const source of [PALETTE_CODE, ASSISTANT_CODE]) {
      expect(source).not.toMatch(/<mark/);
      expect(source).toContain("from '@/design-system/primitives/HighlightMatch'");
      expect(source).toContain('<HighlightMatch');
    }
  });
});
