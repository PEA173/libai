/**
 * 「AI 助手形象」不许复活（源码级 tripwire）。
 *
 * 2026-10-01 用户要求删除 AI 助手悬浮窗相关内容，悬浮球那轮删干净了，
 * 但 `WisdomPearIcon`（渐变方块 + 一个「梨」字）作为助手形象留在面板里：
 * 面板标题、空态大头像、每条助手消息的头像位、流式占位行、会话列表行图标，共 5 处。
 * 用户 2026-10-02 指出这点。删干净之后用这条钉住，防止哪天"顺手加个 logo"把它带回来。
 *
 * 为什么查源码而不是渲染 DOM：面板是 5000+ 行的重组件，jsdom 起它要 mock 掉
 * 一半依赖，测出来的"没有梨"其实只覆盖了渲染路径的一支；源码级断言反过来——
 * 任何一处重新引用都会红，包括那些还没渲染到的分支。
 */
import { describe, it, expect } from 'vitest';
import * as fs from 'node:fs';
import * as path from 'node:path';

const ROOT = path.resolve(__dirname, '..', '..');
const FILES = [
  'components/GlobalAIAssistant.tsx',
  'components/GlobalAIAssistant.components.tsx',
  'components/GlobalAIAssistant.css.ts',
];
/** 助手形象的标识符与只服务于它的样式钩子 */
const BANNED = [
  'WisdomPearIcon',
  'ai-panel-title-icon',
  'ai-panel-empty-avatar-row',
  'ai-panel-empty-icon',
  'ai-panel-empty-status-dot',
  'statusPulse',
];

describe('AI 助手形象已彻底移除', () => {
  for (const rel of FILES) {
    it(`${rel} 里不再引用助手形象`, () => {
      const raw = fs.readFileSync(path.join(ROOT, rel), 'utf-8');
      // 只看代码，不看散文：本文件里"某某已删除"的注释必须能写下被删者的名字，
      // 否则这条守卫会一直红在自己的说明上（第一版就是这么自伤的）。
      const src = raw.replace(/\/\*[\s\S]*?\*\//g, '');
      const hits = BANNED.filter((token) => src.includes(token));
      expect(hits, `${rel} 又出现了助手形象的残留：${hits.join(', ')}`).toEqual([]);
    });
  }
});
