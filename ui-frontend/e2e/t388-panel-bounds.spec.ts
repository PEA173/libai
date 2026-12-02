/**
 * T-388 · 面板边界真机用例（Playwright + 本机 Chrome）
 *
 * 为什么要有这一层：jsdom 没有布局引擎，量不出像素；「弹窗是否比窗口大」只有真机
 * getBoundingClientRect 能回答。这里把**真实组件**挂到 dev server 的 /t388-harness.html
 * （src/t388-harness.tsx，只用于验证、不参与应用路由）上，在 1024 / 800 / 480 三档视口
 * 逐一断言：
 *   1. 面板 rect 不超过 innerWidth / innerHeight；
 *   2. 内容区没有横向滚动（scrollWidth === clientWidth）；
 *   3. 内容塞满后仍然高度受限、内容区内部滚动、footer（若存在）仍在视口内。
 */
import { expect, test } from '@playwright/test';

const VIEWPORTS = [
  { width: 1024, height: 768 },
  { width: 800, height: 600 },
  { width: 480, height: 800 },
];

const PANELS = [
  { key: 'model-manager', name: '模型配置（提供商/密钥）' },
  { key: 'approval', name: '审批卡（Agent 动作确认）' },
  { key: 'model-config', name: '编辑 / 添加模型' },
];

type Measured = {
  boxW: number; boxH: number; boxL: number; boxT: number;
  boxR: number; boxB: number;
  bodySW: number; bodyCW: number; bodySH: number; bodyCH: number;
  footerBottom: number | null; innerW: number; innerH: number;
};

const measure = (): Measured => {
  // 只量**当前可见**的那一层：模型配置页里有 forceRender 的隐藏弹窗（预渲染但零尺寸）
  const visible = (el: Element | null) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const pick = (sel: string) => Array.from(document.querySelectorAll(sel)).find(visible) || null;
  const el = pick('.ant-modal') as HTMLElement | null;
  const body = pick('.ant-modal-body') as HTMLElement | null;
  const footer = pick('.ant-modal-footer') as HTMLElement | null;
  const r = el ? el.getBoundingClientRect() : ({} as DOMRect);
  return {
    boxW: Math.round(r.width || 0), boxH: Math.round(r.height || 0),
    boxL: Math.round(r.left || 0), boxT: Math.round(r.top || 0),
    boxR: Math.round(r.right || 0), boxB: Math.round(r.bottom || 0),
    bodySW: body?.scrollWidth ?? 0, bodyCW: body?.clientWidth ?? 0,
    bodySH: body?.scrollHeight ?? 0, bodyCH: body?.clientHeight ?? 0,
    footerBottom: footer ? Math.round(footer.getBoundingClientRect().bottom) : null,
    innerW: window.innerWidth, innerH: window.innerHeight,
  };
};

for (const panel of PANELS) {
  test.describe(`${panel.name}`, () => {
    for (const vp of VIEWPORTS) {
      test(`${vp.width}×${vp.height}：不超出窗口、无横向滚动、高度受限`, async ({ page }) => {
        await page.setViewportSize(vp);
        await page.goto(`/t388-harness.html?panel=${panel.key}`, { waitUntil: 'domcontentloaded' });
        if (panel.key === 'model-config') {
          /* T-419：入口按钮只存在于「已配置模型」的行里（「添加模型」卡片已按用户要求移除，
             见 ModelConfig.tsx:2650），而验证台只挂 ModelConfig、不注入 store 数据，
             没有模型行时这个弹窗根本打不开。此时跳过而不是假红——
             「提供商与模型」弹窗本身由 e2e/t419-provider-modal-bounds.spec.ts 单独覆盖。 */
          const btn = page.getByRole('button', { name: /添加模型|编辑模型|新增模型/ }).first();
          if ((await btn.count()) === 0) {
            test.skip(true, '验证台没有已配置模型（模型行来自 store），无法打开「编辑模型」弹窗');
          }
          await btn.waitFor({ state: 'visible', timeout: 60_000 });
          await btn.click();
        }
        await page.waitForFunction(
          () => Array.from(document.querySelectorAll('.ant-modal')).some(mod => {
            const r = mod.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
          }),
          undefined,
          { timeout: 60_000 },
        );
        await page.waitForTimeout(400);

        const m = await page.evaluate(measure);
        expect(m.boxW, '宽度不得超过视口').toBeLessThanOrEqual(m.innerW);
        expect(m.boxH, '高度不得超过视口').toBeLessThanOrEqual(m.innerH);
        expect(m.boxL, '左边界不得为负').toBeGreaterThanOrEqual(0);
        expect(m.boxT, '上边界不得为负').toBeGreaterThanOrEqual(0);
        // T-419：只比 height 不够——antd Modal 是 top 相对定位，top+height 会把底部（含按钮）推出窗口
        expect(m.boxR, '右边界不得超出窗口').toBeLessThanOrEqual(m.innerW);
        expect(m.boxB, '下边界不得超出窗口').toBeLessThanOrEqual(m.innerH);
        expect(m.bodySW, '内容区不得出现横向滚动').toBe(m.bodyCW);

        // 塞满内容：仍受约束 + 内容区内部滚动 + footer 可见
        await page.evaluate(() => {
          const body = Array.from(document.querySelectorAll('.ant-modal-body'))
            .find(b => b.getBoundingClientRect().height > 0);
          if (body) {
            const filler = document.createElement('div');
            filler.style.height = '3200px';
            filler.style.width = '120px';
            body.appendChild(filler);
          }
        });
        await page.waitForTimeout(300);
        const f = await page.evaluate(measure);
        expect(f.boxH, '塞满内容后高度仍不得超过视口').toBeLessThanOrEqual(f.innerH);
        expect(f.boxB, '塞满内容后下边界仍不得超出窗口').toBeLessThanOrEqual(f.innerH);
        expect(f.bodySH, '塞满后内容区应可滚动').toBeGreaterThan(f.bodyCH);
        expect(f.bodySW, '塞满后仍不得横向滚动').toBe(f.bodyCW);
        if (f.footerBottom !== null) expect(f.footerBottom, 'footer 必须留在视口内').toBeLessThanOrEqual(f.innerH);
      });
    }
  });
}
