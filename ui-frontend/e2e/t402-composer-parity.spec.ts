/**
 * T-402 —— 三个面板的输入卡**并排**真机验收（真 Chromium + 真 antd + 真 CSS）。
 *
 * 为什么单开一个 spec：jsdom 没有布局引擎，窄面板「不横溢」只能靠样式约束间接断言
 * （见 t402.composerBottomRow / t375 的 f 段）。这里量真实 scrollWidth / clientWidth，
 * 并落三张并排截图（docs/audit/t402/）。
 *
 * 实测台：/t402-harness.html（src/t402-harness.tsx）—— 挂的是**同一份 ComposerBar**，
 * 每个面板用它自己的真实接线（全局有附件+字数、孵化只有联网、创作另有 @ / 生图 两颗业务钮）。
 */
import { test, expect } from '@playwright/test';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { mkdirSync } from 'node:fs';

/** 本 spec 在 ui-frontend/e2e/ ⇒ 截图落到仓库的 docs/audit/t402/ */
const HERE = dirname(fileURLToPath(import.meta.url));
const OUT = resolve(HERE, '../../docs/audit/t402');
mkdirSync(OUT, { recursive: true });

const PANES = [
  { key: 'global', bottomRow: ['attach', 'web-search', 'model-effort', 'send'] },
  { key: 'incubation', bottomRow: ['web-search', 'model-effort', 'send'] },
  { key: 'creative', bottomRow: ['web-search', 'model-effort', 'send'] },
] as const;

const pane = (key: string, row: string) => `[data-row="${row}"] [data-pane="${key}"]`;

test.describe('T-402 三面板输入卡并排', () => {
  test.beforeEach(async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 1600 });
    await page.goto('/t402-harness.html');
    await page.waitForSelector('[data-row="360"] [data-pane="global"] [data-ai-capability="composer"]');
    // 等模型胶囊渲染出模型名（store 已灌假模型）
    await page.waitForSelector('[data-testid="model-select-trigger"]');
  });

  test('底行顺序 + 320px 不横溢（三处各一条）+ 并排截图', async ({ page }) => {
    for (const row of ['360', '320']) {
      for (const p of PANES) {
        const card = page.locator(`${pane(p.key, row)} [data-ai-capability="composer"]`);
        await expect(card).toBeVisible();

        // b) DOM 顺序：左 →（空隙）→ 模型·强度 → 发送
        const order = await card.locator('[data-ai-capability]').evaluateAll((els) =>
          els
            .map((el) => el.getAttribute('data-ai-capability') || '')
            .filter((cap) => ['attach', 'web-search', 'model-effort', 'send'].includes(cap)),
        );
        expect(order, `${p.key}@${row} 底行顺序`).toEqual([...p.bottomRow]);

        const geometry = await card.locator('[data-composer-row]').evaluate((rowEl) => {
          const r = (sel: string) => rowEl.querySelector(sel) as HTMLElement | null;
          const left = r('[data-composer-left]')!;
          const spacer = r('[data-composer-spacer]')!;
          const right = r('[data-composer-right]')!;
          return {
            leftRight: left.getBoundingClientRect().right,
            leftBottom: left.getBoundingClientRect().bottom,
            spacerLeft: spacer.getBoundingClientRect().left,
            spacerWidth: spacer.getBoundingClientRect().width,
            rightTop: right.getBoundingClientRect().top,
            rightLeft: right.getBoundingClientRect().left,
            rightRight: right.getBoundingClientRect().right,
            rowRight: rowEl.getBoundingClientRect().right,
            rowScroll: rowEl.scrollWidth,
            rowClient: rowEl.clientWidth,
          };
        });
        // 右组（模型 · 强度 → 发送）永远贴住行右端 —— 一行放得下时靠空隙顶过去，
        // 放不下时按本体 .trailing 的口径整组折行并重新贴右（InputBar.module.css:298-307）。
        expect(Math.abs(geometry.rightRight - geometry.rowRight), `${p.key}@${row} 右组贴右端`).toBeLessThan(2);
        const wrapped = geometry.rightTop > geometry.leftBottom - 1;
        if (wrapped) {
          // 折行：右组在自己的下一行，左组右边到行右端之间是空隙
          expect(geometry.spacerWidth, `${p.key}@${row} 折行时空隙应吃满上一行剩余宽度`).toBeGreaterThan(0);
        } else {
          // 一行：左组 → 空隙 → 右组，且空隙真的有宽度
          expect(geometry.spacerLeft, `${p.key}@${row} 空隙应在左组右侧`).toBeGreaterThanOrEqual(
            geometry.leftRight - 1,
          );
          expect(geometry.rightLeft, `${p.key}@${row} 右组应在空隙右侧`).toBeGreaterThanOrEqual(
            geometry.spacerLeft + geometry.spacerWidth - 1,
          );
          expect(geometry.spacerWidth, `${p.key}@${row} 空隙要有实际宽度`).toBeGreaterThan(0);
        }
        // f) 320px 不横溢
        expect(geometry.rowScroll, `${p.key}@${row} 底行横向溢出`).toBeLessThanOrEqual(geometry.rowClient + 1);

        // 每一颗零件都完整落在卡片内（没有半颗按钮被裁掉）
        const overflow = await card.evaluate((el) => {
          const box = el.getBoundingClientRect();
          return [...el.querySelectorAll('[data-ai-capability="attach"],[data-ai-capability="web-search"],[data-ai-capability="model-effort"],[data-ai-capability="send"]')]
            .map((n) => {
              const b = n.getBoundingClientRect();
              return { cap: n.getAttribute('data-ai-capability'), over: b.right - box.right };
            })
            .filter((x) => x.over > 1);
        });
        expect(overflow, `${p.key}@${row} 有零件超出卡片右边界`).toEqual([]);
      }
    }

    // h) 三张并排截图（同屏宽 360；另附 320 窄面板与生成中形态）
    await page.screenshot({ path: resolve(OUT, 'composers-360.png'), fullPage: true });
    for (const p of PANES) {
      await page
        .locator(`${pane(p.key, '360')} [data-ai-capability="composer"]`)
        .screenshot({ path: resolve(OUT, `composer-${p.key}-360.png`) });
    }
    await page.locator('[data-row="320"]').screenshot({ path: resolve(OUT, 'composers-320.png') });
  });

  test('生成中：发送键变停止（aria-label + 图标 + 可点）', async ({ page }) => {
    const send = page.locator('[data-busy-demo] [data-ai-capability="send"]');
    await expect(send).toHaveAttribute('aria-label', '发送');
    await expect(send.locator('svg')).toHaveAttribute('data-icon', 'send');

    await page.locator('[data-testid="toggle-busy"]').click();
    await expect(send).toHaveAttribute('aria-label', '停止生成');
    await expect(send.locator('svg')).toHaveAttribute('data-icon', 'stop');
    await expect(send.locator('svg rect')).toHaveAttribute('rx', '3');
    await expect(send).toBeEnabled();
    await page.locator('[data-busy-demo]').screenshot({ path: resolve(OUT, 'composer-busy-stop.png') });
  });
});
