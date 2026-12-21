/**
 * z-index 纪律守卫（纯源码扫描 + antd 自己的层级算术）
 *
 * 钉三件事：
 *  1. 不许再出现越界野值（历史上是 GlobalAIAssistant 里的 9998/9999——它要压住 antd
 *     的提示条，但没人把"该多高"写下来，于是每个人看到都想改成更大）；
 *  2. `DS_Z.topmost` 必须真的高于 antd 自己算出来的最高层（这条从 antd 源码现算，
 *     不是把 2050 抄进测试——antd 改了算术，这里就红，提醒重估档位）；
 *  3. 那两个全屏确认层必须引用 DS_Z，而不是留一个看着安全的数字。
 *
 * 没测到的部分（别把这条当"浏览器里已验证"）：助手右键菜单与权限确认层的**实际叠放**
 * 需要在真浏览器里把它们调出来，而调出来要先有一条 AI 消息（要烧 token），
 * jsdom 里 antd 的 message/notification 根本不渲染。所以这里钉的是"档位算术"，
 * 不是"像素压住了"。
 */
import { describe, it, expect } from 'vitest';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { DS_Z, DS_Z_MAX } from '../tokens/layers';

const SRC = resolve(__dirname, '../..');
const ANTD = resolve(__dirname, '../../../node_modules/antd');

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    const st = statSync(p);
    if (st.isDirectory()) {
      // 测试里出现"故意写坏的野值"是正常的，扫它只会自打
      if (name === '__tests__' || name === 'node_modules') continue;
      walk(p, out);
    } else if (/\.(ts|tsx|css)$/.test(name)) {
      out.push(p);
    }
  }
  return out;
}

const Z_RE = /(?:z-index|zIndex)\s*[:=]\s*(-?\d+)/g;

/**
 * antd 弹层（`<Modal>` / `<Drawer>`）上写死的数字 zIndex。
 *
 * 为什么单独扫这一类：显式值会**顶掉** ConfigProvider 的 `zIndexPopupBase`，
 * 于是这个弹层又脱离档位表——之前正是基准默认 1000 落在停靠面板(1001)之下，
 * 弹窗被切成「不随主窗口自适应」的样子（2026-10-19 实机复现）。
 * 这里按仓库的 JSX 写法逐行扫：一个 `<Modal`/`<Drawer` 开标签到它的 `>`/`/>` 之间
 * 出现 `zIndex={数字}` 就算违规。
 */
function antdPopupZIndexPins() {
  const hits: Array<{ file: string; line: number; value: number }> = [];
  for (const file of walk(SRC)) {
    const text = readFileSync(file, 'utf-8');
    let inPopupTag = false;
    text.split('\n').forEach((ln, i) => {
      const push = (m: RegExpMatchArray) => hits.push({
        file: file.slice(SRC.length + 1).replace(/\\/g, '/'),
        line: i + 1,
        value: Number(m[1]),
      });
      if (inPopupTag) {
        const pin = ln.match(/zIndex=\{(-?\d+)\}/);
        if (pin) push(pin);
        if (/^\s*(\/>|>)/.test(ln)) inPopupTag = false;
        return;
      }
      if (!/<(Modal|Drawer)\b/.test(ln)) return;
      // 单行写法（`<Modal zIndex={1002} />`）也要抓
      const pin = ln.match(/zIndex=\{(-?\d+)\}/);
      if (pin) push(pin);
      if (!/\/>\s*$/.test(ln)) inPopupTag = true;
    });
  }
  return hits;
}

function allZDeclarations() {
  const hits: Array<{ file: string; line: number; value: number }> = [];
  for (const file of walk(SRC)) {
    const text = readFileSync(file, 'utf-8');
    text.split('\n').forEach((ln, i) => {
      for (const m of ln.matchAll(Z_RE)) {
        hits.push({ file: file.slice(SRC.length + 1).replace(/\\/g, '/'), line: i + 1, value: Number(m[1]) });
      }
    });
  }
  return hits;
}

/** 从 antd 源码现算它自己的最高层：notification = zIndexPopupBase + CONTAINER_OFFSET*MAX_COUNT + 50 */
function antdZArithmetic() {
  const seed = readFileSync(join(ANTD, 'es/theme/themes/seed.js'), 'utf-8');
  const useZ = readFileSync(join(ANTD, 'es/_util/hooks/useZIndex.js'), 'utf-8');
  const base = Number(seed.match(/zIndexPopupBase:\s*(\d+)/)?.[1]);
  const offset = Number(useZ.match(/CONTAINER_OFFSET\s*=\s*(\d+)/)?.[1]);
  const count = Number(useZ.match(/CONTAINER_OFFSET_MAX_COUNT\s*=\s*(\d+)/)?.[1]);
  expect([base, offset, count], `没从 antd 源码里读出层级算术：${base}/${offset}/${count}`).not.toContain(NaN);
  return { base, offset, count, ceiling: base + offset * count + 50 };
}

function antdTopZIndex() {
  const { base, ceiling } = antdZArithmetic();
  return { base, ceiling };
}

describe('z-index 纪律', () => {
  it('全站没有越界浮层值，也没有 9998/9999 这类历史野值', () => {
    const hits = allZDeclarations();
    const over = hits.filter((h) => h.value > DS_Z_MAX);
    const wild = hits.filter((h) => [9998, 9999, 99999, 2147483584].includes(h.value));
    expect(over, `越界浮层：${over.map((o) => `${o.file}:${o.line}=${o.value}`).join('，')}`).toHaveLength(0);
    expect(wild, `历史野值复活：${wild.map((o) => `${o.file}:${o.line}`).join('，')}`).toHaveLength(0);
  });

  it('DS_Z.topmost 确实压得住 antd 自己的最高层（从 antd 源码现算）', () => {
    const { base, ceiling } = antdTopZIndex();
    expect(DS_Z.topmost, `antd 最高层已到 ${ceiling}（base=${base}），档位表得重估`).toBeGreaterThan(ceiling);
    expect(DS_Z.topmost - ceiling, '留的余量太大就又变成野值了').toBeLessThanOrEqual(100);
  });

  it('助手面板的两个全屏确认层与右键菜单引用档位表，不写裸数字', () => {
    const src = readFileSync(join(SRC, 'components/GlobalAIAssistant.tsx'), 'utf-8');
    const menuSrc = readFileSync(join(SRC, 'components/ai/AIContextMenu.tsx'), 'utf-8');
    const groupModalSrc = readFileSync(join(SRC, 'components/ai/assistant/GroupModelSelectorModal.tsx'), 'utf-8');
    const combined = src + '\n' + menuSrc + '\n' + groupModalSrc;
    expect(src).toContain("import { DS_Z } from '@/design-system/tokens/layers'");
    expect(menuSrc).toContain("import { DS_Z } from '@/design-system/tokens/layers'");
    expect(groupModalSrc).toContain("import { DS_Z } from '@/design-system/tokens/layers'");
    // topmostBackdrop 也以 topmost 开头，必须带负向断言，否则两条计数会互相吃
    expect(combined.match(/zIndex:\s*DS_Z\.topmost(?!Backdrop)/g), '确认层没接上档位表').toHaveLength(3);
    expect(combined.match(/zIndex:\s*DS_Z\.topmostBackdrop/g), '遮罩没接上档位表').toHaveLength(1);
  });

  it('档位表自身：≤1003 仍是仓库原规则的那一档，越靠后越高', () => {
    expect(DS_Z.assistantBall, '悬浮球必须低于遮罩档与一切浮层档').toBeLessThan(DS_Z.fab);
    expect(DS_Z.fab).toBeLessThan(DS_Z.drawer);
    expect(DS_Z.drawer).toBeLessThan(DS_Z.modal);
    expect(DS_Z.modal).toBeLessThan(DS_Z.panel);
    expect(DS_Z.panel, '原规则：悬浮面板 ≤1003').toBeLessThanOrEqual(1003);
    expect(DS_Z_MAX).toBe(DS_Z.topmost);
  });

  /* 2026-10-19：停靠的 AI 面板（fixed + 1001）盖住了 antd 弹窗与它的遮罩——
     弹窗被切成「不随主窗口自适应」的样子。修法是把 antd 弹层基准整体抬到面板档之上。 */
  it('antd 弹层基准高于所有浮动面板档（否则面板会盖住弹窗）', () => {
    expect(DS_Z.antdPopupBase, '弹窗/遮罩与面板同层时，DOM 次序说了算——必须严格更高').toBeGreaterThan(DS_Z.panel);
  });

  it('ConfigProvider 真的把弹层基准接到了档位表上（不是写裸数字）', () => {
    const src = readFileSync(join(SRC, 'App.tsx'), 'utf-8');
    expect(src).toContain("import { DS_Z } from './design-system/tokens/layers'");
    // 两条都要接档位表：组件树里的 token，以及静态方法读的全局主题
    expect(src.match(/zIndexPopupBase:\s*DS_Z\.antdPopupBase/g), '弹层基准没接上档位表').toHaveLength(2);
  });

  it('antd 静态方法（Modal.confirm / message）也拿到同一条基准', () => {
    const src = readFileSync(join(SRC, 'App.tsx'), 'utf-8');
    // 静态方法不读组件树的 ConfigProvider，只读 ConfigProvider.config 的全局主题；
    // 少了这行，静态弹窗会退回默认基准 1000，又被停靠面板盖住
    expect(src, '静态方法的全局主题没设，静态弹窗会退回默认 1000').toContain('ConfigProvider.config({');
  });

  it('antd 弹层（Modal/Drawer）不写死数字 zIndex——写死就脱离档位表', () => {
    const pins = antdPopupZIndexPins();
    expect(
      pins,
      `这些 antd 弹层写死了 zIndex，会顶掉基准档：${pins.map((p) => `${p.file}:${p.line}=${p.value}`).join('，')}`,
    ).toHaveLength(0);
  });

  it('抬高弹层基准后，antd 自己的最高层仍低于 DS_Z.topmost', () => {
    const { offset, count } = antdZArithmetic();
    const effectiveCeiling = DS_Z.antdPopupBase + offset * count + 50;
    expect(
      DS_Z.topmost,
      `按 ${DS_Z.antdPopupBase} 的基准算，antd 提示条会到 ${effectiveCeiling}，压过确认层`,
    ).toBeGreaterThan(effectiveCeiling);
  });
});
