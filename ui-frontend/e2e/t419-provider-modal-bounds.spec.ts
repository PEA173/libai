/**
 * T-419 · 「提供商与模型」弹窗（ModelManagerModal）真机边界用例
 *
 * 回归背景：T-388 只把 max-height 收成 calc(100vh - 32px)，漏掉了 antd Modal 的 top:100px
 * 顶部偏移 —— 「高度 ≤ 视口」为真，top + 高度却比视口高 68px，弹窗底部（含按钮）被推出窗口。
 * 所以这里量的是**四条边界**（l/t/r/b）而不只是宽高，并且单独钉住 footer / 底部按钮可见。
 *
 * 真机：/t388-harness.html?panel=model-manager（src/t388-harness.tsx，只用于验证）
 */
import { expect, test } from '@playwright/test';

const VIEWPORTS = [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 800, height: 600 },
  { width: 480, height: 800 },
];

type Measured = {
  innerW: number;
  innerH: number;
  box: { l: number; t: number; r: number; b: number; w: number; h: number } | null;
  body: { sh: number; ch: number; sw: number; cw: number; overflowY: string } | null;
  footer: { t: number; b: number } | null;
  save: { t: number; b: number; visible: boolean } | null;
};

const measure = (): Measured => {
  const visible = (el: Element | null) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const pick = (sel: string) => Array.from(document.querySelectorAll(sel)).find(visible) || null;
  const rect = (el: Element | null) => {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return { l: Math.round(r.left), t: Math.round(r.top), r: Math.round(r.right), b: Math.round(r.bottom), w: Math.round(r.width), h: Math.round(r.height) };
  };
  // 视觉框是 .ant-modal-container（v6）；退一步也量 .ant-modal 定位盒
  const boxEl = pick('.ant-modal-container') || pick('.ant-modal');
  const body = pick('.ant-modal-body') as HTMLElement | null;
  const footer = pick('.ant-modal-footer');
  const save = pick('[data-testid="mm-save"]');
  return {
    innerW: window.innerWidth,
    innerH: window.innerHeight,
    box: rect(boxEl),
    body: body
      ? {
          sh: body.scrollHeight,
          ch: body.clientHeight,
          sw: body.scrollWidth,
          cw: body.clientWidth,
          overflowY: getComputedStyle(body).overflowY,
        }
      : null,
    footer: footer ? { t: Math.round(footer.getBoundingClientRect().top), b: Math.round(footer.getBoundingClientRect().bottom) } : null,
    save: save ? { t: Math.round(save.getBoundingClientRect().top), b: Math.round(save.getBoundingClientRect().bottom), visible: visible(save) } : null,
  };
};

for (const vp of VIEWPORTS) {
  test(`「提供商与模型」弹窗 ${vp.width}×${vp.height}：不超出窗口 + footer 可见 + 内部滚动`, async ({ page }) => {
    await page.setViewportSize(vp);
    await page.goto('/t388-harness.html?panel=model-manager', { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(
      () => Array.from(document.querySelectorAll('.ant-modal-container')).some(el => el.getBoundingClientRect().height > 0),
      undefined,
      { timeout: 60_000 },
    );
    await page.waitForTimeout(400);

    const m = await page.evaluate(measure);
    const tag = `${vp.width}×${vp.height}`;
    expect(m.box, tag + ' 弹窗未渲染').toBeTruthy();

    // 1) 四条边界都在视口内（T-419 的核心：bottom，而不只是 height）
    expect(m.box!.t, tag + ' 上边界不得为负').toBeGreaterThanOrEqual(0);
    expect(m.box!.l, tag + ' 左边界不得为负').toBeGreaterThanOrEqual(0);
    expect(m.box!.r, tag + ' 右边界不得超出窗口').toBeLessThanOrEqual(m.innerW);
    expect(m.box!.b, tag + ' 下边界不得超出窗口（底部按钮会被截断）').toBeLessThanOrEqual(m.innerH);

    // 2) 底部按钮（保存/连接）必须可见且在视口内
    expect(m.save, tag + ' 找不到底部保存按钮').toBeTruthy();
    expect(m.save!.visible, tag + ' 保存按钮不可见').toBe(true);
    expect(m.save!.b, tag + ' 保存按钮底部超出窗口').toBeLessThanOrEqual(m.innerH);
    expect(m.footer, tag + ' footer 必须存在（底部按钮不能放在滚动区里）').toBeTruthy();
    expect(m.footer!.b, tag + ' footer 底部超出窗口').toBeLessThanOrEqual(m.innerH);

    // 3) 内容区内部滚动（不横向滚动；纵向 overflow auto）
    expect(m.body, tag + ' 找不到内容区').toBeTruthy();
    expect(m.body!.sw, tag + ' 内容区不得横向滚动').toBe(m.body!.cw);
    expect(m.body!.overflowY, tag + ' 内容区必须自己滚').toBe('auto');

    // 4) 塞满内容后：高度仍受限，内部滚动生效，footer 依然在视口内
    await page.evaluate(() => {
      const body = Array.from(document.querySelectorAll('.ant-modal-body')).find(el => el.getBoundingClientRect().height > 0);
      if (body) {
        const filler = document.createElement('div');
        filler.setAttribute('data-t419-filler', '1');
        filler.style.height = '3200px';
        body.appendChild(filler);
      }
    });
    await page.waitForTimeout(300);
    const f = await page.evaluate(measure);
    expect(f.box!.b, tag + ' 塞满内容后下边界仍不得超出窗口').toBeLessThanOrEqual(f.innerH);
    expect(f.body!.sh, tag + ' 塞满后内容区应可滚动').toBeGreaterThan(f.body!.ch);
    expect(f.footer!.b, tag + ' 塞满后 footer 仍须在视口内').toBeLessThanOrEqual(f.innerH);
    expect(f.save!.b, tag + ' 塞满后保存按钮仍须在视口内').toBeLessThanOrEqual(f.innerH);

    // 5) 滚到内容区底部，footer 与按钮位置不变
    await page.evaluate(() => {
      const body = Array.from(document.querySelectorAll('.ant-modal-body')).find(el => el.getBoundingClientRect().height > 0) as HTMLElement | undefined;
      if (body) body.scrollTop = body.scrollHeight;
    });
    await page.waitForTimeout(200);
    const scrolled = await page.evaluate(measure);
    expect(scrolled.footer!.b, tag + ' 滚动内容后 footer 不得移动').toBe(f.footer!.b);
    expect(scrolled.save!.b).toBe(f.save!.b);

    if (vp.width === 480 || vp.width === 800) {
      await page.screenshot({ path: `_t419_provider_${vp.width}.png` });
    }
  });
}
