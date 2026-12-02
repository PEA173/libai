/**
 * T-388 · 源码棘轮：弹窗/抽屉的尺寸不许再写死超过 640 的宽度
 *
 * 这条测试拦的是「改造回退」——只要有人再写 `<Modal width={760}>`，
 * 小窗口就又会顶出屏外，而 jsdom 量不出像素，真机用例也不一定当场跑到。
 * 允许的写法只有两种：
 *   width={480}                     // ≤ 640：天然装得下（且仍受 panelBounds.css 兜底）
 *   width={panelWidth(760)}         // > 640：走共享约束件，实际落成 min(760px, calc(100vw - 32px))
 */
import { describe, expect, it } from 'vitest';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const SRC = fileURLToPath(new URL('../..', import.meta.url)); // → ui-frontend/src
const CSS = fileURLToPath(new URL('../layout/panelBounds.css', import.meta.url));
const MAIN = fileURLToPath(new URL('../../main.tsx', import.meta.url));

function walk(dir: string, acc: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    if (name === 'node_modules' || name === '__tests__' || name.startsWith('.')) continue;
    const p = join(dir, name);
    const st = statSync(p);
    if (st.isDirectory()) walk(p, acc);
    else if (/\.tsx?$/.test(name)) acc.push(p);
  }
  return acc;
}

const FILES = walk(SRC).filter(p => !p.includes(join('src', 'design-system', '__tests__')));

/** 只认字面量数字：width={760} / width={ 980 } */
const LITERAL_WIDTH = /width=\{\s*(\d{3,})\s*\}/g;

/** 设计高度超过这个值就不算「天然装得下」，Modal/Drawer 上一律不许写死（T-419 棘轮） */
const HEIGHT_CAP = 600;

/** 注释里写反例教学（"不要写 width={760}"）不算违规，先剥掉注释再扫 */
function stripComments(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/(^|[^:])\/\/[^\n]*/g, '$1');
}

describe('源码：Modal / Drawer 的 width 不许写死超过 640', () => {
  it('扫全 src，超过 640 的字面量宽度为 0 处', () => {
    const offenders: string[] = [];
    for (const file of FILES) {
      const text = stripComments(readFileSync(file, 'utf8'));
      LITERAL_WIDTH.lastIndex = 0;
      let m: RegExpExecArray | null;
      while ((m = LITERAL_WIDTH.exec(text))) {
        const n = Number(m[1]);
        if (n > 640) {
          const line = text.slice(0, m.index).split('\n').length;
          offenders.push(`${file.replace(SRC, 'src')}:${line}  width={${n}}`);
        }
      }
    }
    expect(offenders, `以下位置仍在写死超大宽度，请改成 width={panelWidth(N)}：\n${offenders.join('\n')}`).toEqual([]);
  });

  it('改造过的文件都从共享约束件取 panelWidth（不是各自造一套）', () => {
    const converted = [
      'components/browser/WebCaptureModal.tsx',
      'views/cover/CoverStudio.tsx',
      'views/fusion/FusionWorkspace.tsx',
      'views/incubation/BookAnalysisSourceProcessor.tsx',
      'views/incubation/InspirationIdeationWorkbench.tsx',
      'views/ranking/Ranking.tsx',
      'views/settings/ObsidianSettings.tsx',
      'views/settings/MobileSyncSection.tsx',
      'views/editor/AiChangeBar.tsx',
      'views/editor/EditorToolbar.tsx',
      'views/incubation/RankingSourceLink.tsx',
      'views/ai-tools/DiagnosisResultModal.tsx',
      'views/ai-tools/LocalModelEditModal.tsx',
      'components/ai/ModelManagerModal.tsx',
    ];
    const missing: string[] = [];
    for (const rel of converted) {
      const text = readFileSync(join(SRC, rel), 'utf8');
      const usesShared =
        text.includes('panelWidth(') || text.includes('panelModalProps(') || text.includes('panelDrawerProps(');
      if (!text.includes("from '@/design-system/layout/panelBounds'") || !usesShared) {
        missing.push(rel);
      }
    }
    expect(missing, `这些文件还没接上共享约束件：\n${missing.join('\n')}`).toEqual([]);
  });
});

/** 取 <Modal / <Drawer 的开口标签（含跨行 props），跳过字符串里的 '>' */
function openingTagAt(text: string, from: number): string {
  let depth = 0;
  let quote: string | null = null;
  for (let i = from; i < text.length; i++) {
    const c = text[i];
    if (quote) {
      if (c === quote && text[i - 1] !== '\\') quote = null;
      continue;
    }
    if (c === '"' || c === "'" || c === '`') { quote = c; continue; }
    if (c === '{' || c === '(' || c === '[') depth++;
    else if (c === '}' || c === ')' || c === ']') depth--;
    else if (c === '>' && depth === 0) return text.slice(from, i);
  }
  return text.slice(from);
}

/** Modal / Drawer 开口标签里写死的高度（>600）与 style 里的裸 height 简写 */
export function findHardcodedHeights(tag: string): string[] {
  const offenders: string[] = [];
  const numeric = /(?<![-\w])(maxHeight|minHeight|height)\s*[:=]\s*\{?\s*(\d{3,})/g;
  let m: RegExpExecArray | null;
  while ((m = numeric.exec(tag))) {
    const n = Number(m[2]);
    if (n > HEIGHT_CAP) offenders.push(m[1] + '=' + n);
  }
  // 读不到数值的写法等于把高度交给了别人（<Modal style={{ height }}>）——同样不许
  const styles = /styles?=\{\{[\s\S]*?\}\}/g;
  while ((m = styles.exec(tag))) {
    if (/(?<![-\w])height\s*[,}]/.test(m[0])) offenders.push('style 里裸 height 简写');
  }
  return offenders;
}

describe('源码棘轮：Modal / Drawer 不许写死高度（T-419）', () => {
  it('全 src 扫描：写死 height > ' + HEIGHT_CAP + ' 或 style={{ height }} 为 0 处', () => {
    const offenders: string[] = [];
    for (const file of FILES) {
      const text = stripComments(readFileSync(file, 'utf8'));
      const re = /<(Modal|Drawer|AntModal)\b/g;
      let m: RegExpExecArray | null;
      while ((m = re.exec(text))) {
        const tag = openingTagAt(text, re.lastIndex);
        const hits = findHardcodedHeights(tag);
        if (hits.length) {
          const line = text.slice(0, m.index).split('\n').length;
          offenders.push(file.replace(SRC, 'src') + ':' + line + '  ' + m[1] + ' → ' + hits.join(', '));
        }
      }
    }
    expect(
      offenders,
      'Modal/Drawer 不许写死高度：高度只能来自 panelModalProps（视口高 − 顶部偏移 − 留白），' +
        '否则 top + 高度会超出窗口，底部按钮被截断。\n' + offenders.join('\n'),
    ).toEqual([]);
  });

  it('棘轮自检：写死 height=900 / style={{ height }} 必须被抓到', () => {
    expect(findHardcodedHeights(' style={{ height: 900 }}')).toEqual(['height=900']);
    expect(findHardcodedHeights(' height={900}')).toEqual(['height=900']);
    expect(findHardcodedHeights(' styles={{ container: { maxHeight: 1200 } }}')).toEqual(['maxHeight=1200']);
    expect(findHardcodedHeights(' style={{ height }}')).toEqual(['style 里裸 height 简写']);
    // 正常写法不误报：设计高 ≤600、viewport 算式、maxWidth
    expect(findHardcodedHeights(' width={560} style={{ maxWidth: \'calc(100vw - 32px)\' }}')).toEqual([]);
    expect(findHardcodedHeights(' height={480}')).toEqual([]);
  });
});

describe('CSS：共享约束覆盖所有浮层家族', () => {
  const css = readFileSync(CSS, 'utf8');

  it('Modal / Drawer / 弹层 / 自绘面板都在范围内', () => {
    for (const sel of [
      '.ant-modal',
      '.ant-modal-container',
      '.ant-modal-body',
      '.ant-modal-header',
      '.ant-modal-footer',
      '.ant-drawer-content-wrapper',
      '.ant-drawer-section',
      '.ant-drawer-body',
      '.ant-popover',
      '.ant-dropdown',
      '.ant-popconfirm',
      '.ds-panel-bounds',
    ]) {
      expect(css, `panelBounds.css 缺少 ${sel}`).toContain(sel);
    }
  });

  it('两档留白 + 内部滚动 + 内容按比例缩放', () => {
    expect(css).toContain('--ds-panel-gutter: 32px');
    // 高度预算必须扣掉 Modal 的顶部偏移（T-419 根因）
    expect(css).toContain('--ds-panel-modal-top: 100px');
    expect(css).toContain('@media (max-width: 1023.98px)');
    expect(css).toContain('calc(100vh - var(--ds-panel-modal-top) - var(--ds-panel-gutter))');
    expect(css).toContain('max-height: var(--ds-panel-modal-max-h)');
    expect(css).toContain('@media (max-width: 639.98px)');
    expect(css).toContain('--ds-panel-gutter: 16px');
    expect(css).toContain('calc(100vw - var(--ds-panel-gutter))');
    expect(css).toContain('calc(100vh - var(--ds-panel-gutter))');
    expect(css).toContain('overflow: auto');
    expect(css).toContain('object-fit: contain');
  });

  it('main.tsx 真的把这份 CSS 引入了（否则全局兜底等于没写）', () => {
    expect(readFileSync(MAIN, 'utf8')).toContain("import './design-system/layout/panelBounds.css'");
  });

  it('所有弹窗默认水平垂直居中（禁止回退 top:100px 或 flex-start）', () => {
    expect(css).toContain('.ant-modal-wrap');
    expect(css).toContain('display: flex');
    expect(css).toContain('top: 0 !important');
    expect(css).toContain('margin: auto !important');

    const compCss = readFileSync(join(SRC, 'styles', 'components.css'), 'utf8');
    expect(compCss).not.toMatch(/\.ant-modal-wrap\.ant-modal-centered\s*\{[^}]*align-items:\s*flex-start/);
  });
});
