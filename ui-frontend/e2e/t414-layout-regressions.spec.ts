/**
 * T-414 —— 两个「布局边界」回归的**真跑**验收：
 *   ① AI 面板壳把 AI_CHAT_MIN_WIDTH=320 吃成 319（borderLeft 1px + border-box）
 *   ② 状态栏里模型名把最后一项顶出右沿 9px（与名字长度相关 ⇒ 时红时绿）
 *
 * 为什么断言量盒子、不量常量：
 *   `computeEffectivePanelWidth` 给的是**外框** 320。契约「聊天列 ≥ 320」只有在
 *   壳自己不吃宽度时才成立；把常量改成 319 就是把 bug 抄进契约（任务明令禁止）。
 *   所以这里量的是 DOM 实测宽度，且断言里写死 320 这个契约值。
 *
 * 为什么模型名要给「长名字夹具」：短名字（agnes-2.0-flash ≈ 110px）根本不触发
 *   180px 上限，量出来永远是绿的。要证明「不是等名字变短」，夹具必须在 40 字符以上。
 *
 * 视口档位为什么有 1024 和 900 两档而不是只有 1100：
 *   桌面壳的最窄档是 1024（MainLayout 的 isMobileLayout 断点 = <1024；
 *   styles/mobile.css 在 ≤1023 时把整条状态栏 display:none）。
 *   所以 1100 是 T-412 现场，1024 是「再窄档仍不许裁字」，900 已经落到移动端约定里，
 *   那里能断言的只有「状态栏整条不显示、且长名字不把 document 顶宽」。
 */
import { test, expect, type Page, type APIRequestContext } from '@playwright/test';
import { MOUNT_TIMEOUT } from './openProject';

/** 契约值，写死在这里：任何「改成 319 就绿了」的修法都会被这条拦下 */
const CHAT_MIN_WIDTH = 320;

/** 40+ 字符的长模型名夹具（超过 180px 上限即触发旧 bug） */
const LONG_MODEL_NAME = 'nvidia/nemotron-3.5-lightning-30b-a3b-instruct-preview';
/** 短名字夹具：用来证明修法没有顺手给所有人加截断 */
const SHORT_MODEL_NAME = 'agnes-2.0-flash';

/** 只替换模型配置这一条读接口：状态栏的模型名来自它（useSettingsStore.loadFromBackend） */
async function mockModelName(page: Page, name: string) {
  await page.route('**/api/ai/model-config', async (route) => {
    if (route.request().method() !== 'GET') {
      // 写回也吞掉：门禁不该往开发库里写配置（与 blockIncubationWrites 同一条纪律）
      return route.fulfill({ json: { code: 0, data: {} } });
    }
    return route.fulfill({
      json: {
        code: 0,
        data: {
          models: [
            {
              id: 't414-model',
              name,
              provider: 't414',
              baseUrl: 'http://127.0.0.1:1/v1',
              modelId: name,
              maxTokens: 8192,
              temperature: 0.7,
              isDefault: true,
              enabled: true,
              capabilities: ['chat'],
              providerId: 't414',
              inputTypes: ['text'],
              providerName: 'T414',
              protocol: 'openai',
              apiKeyMasked: '****',
              apiKeys: [
                {
                  keyId: 't414-key',
                  maskedKey: 'sk-****414',
                  label: 't414',
                  enabled: true,
                  status: 'normal',
                  statusLabel: '正常',
                  cooldownUntil: 0,
                  failCount: 0,
                  lastError: '',
                  lastUsedAt: 0,
                },
              ],
            },
          ],
          local_models: [],
          defaultModelId: 't414-model',
        },
      },
    });
  });
}

/** 等状态栏把夹具名字渲染出来（否则量的是旧模型名，整条断言白做） */
async function waitModelName(page: Page, name: string) {
  await expect
    .poll(
      async () =>
        page.evaluate(
          () =>
            document.querySelector('[data-status-id="status.model.current"] .ant-typography')
              ?.textContent?.trim() ?? '',
        ),
      { timeout: MOUNT_TIMEOUT, message: `状态栏没渲染出模型名夹具 ${name}` },
    )
    .toBe(name);
}

/** 状态栏几何：整行 + 两组 + 每个条目的右沿 + 模型名文本的可视/内容宽度 */
const readStatusBar = (page: Page) =>
  page.evaluate(() => {
    const footer = document.querySelector('footer.ant-layout-footer') as HTMLElement | null;
    if (!footer) return { missing: true as const };
    const fr = footer.getBoundingClientRect();
    const cs = getComputedStyle(footer);
    const padRight = parseFloat(cs.paddingRight) || 0;
    // 内容的右边界 = 行盒右沿 - 右内边距（越到这里就是「画到内边距外面」）
    const contentRight = fr.right - padRight;
    const left = footer.querySelector('[data-status-group="left"]') as HTMLElement | null;
    const lr = left?.getBoundingClientRect();
    const items = [...left!.querySelectorAll(':scope > .ant-space-item')]
      .filter((el) => {
        const s = getComputedStyle(el);
        return s.display !== 'none' && el.getBoundingClientRect().width >= 1;
      })
      .map((el) => {
        const r = el.getBoundingClientRect();
        return {
          name: (el.textContent || '').trim().slice(0, 14),
          right: Math.round(r.right * 10) / 10,
          width: Math.round(r.width * 10) / 10,
        };
      });
    const text = footer.querySelector(
      '[data-status-id="status.model.current"] .ant-typography',
    ) as HTMLElement | null;
    const icon = footer.querySelector(
      '[data-status-id="status.model.current"] .ant-space-item',
    ) as HTMLElement | null;
    return {
      missing: false as const,
      display: cs.display,
      footer: {
        w: Math.round(fr.width),
        right: Math.round(fr.right * 10) / 10,
        clientW: footer.clientWidth,
        scrollW: footer.scrollWidth,
        contentRight: Math.round(contentRight * 10) / 10,
      },
      leftW: lr ? Math.round(lr.width) : 0,
      leftRight: lr ? Math.round(lr.right * 10) / 10 : 0,
      items,
      // 越出「状态栏内容右边界」的条目 = 用户看到的「右沿越出 Npx」
      overrun: items.filter((i) => i.right > contentRight + 0.5),
      // 越出自己的组 = 被 overflow:hidden 硬裁的条目（T-412 那 9px 就是这种）
      clipped: lr ? items.filter((i) => i.right > lr.right + 0.5) : [],
      modelText: text
        ? { clientW: text.clientWidth, scrollW: text.scrollWidth, left: text.getBoundingClientRect().left }
        : null,
      iconRight: icon ? icon.getBoundingClientRect().right : null,
      docOverflow: document.documentElement.scrollWidth - window.innerWidth,
    };
  });

/** 打开全局面板并等宽度收敛（过渡 0.2s；量中途会误报） */
async function openGlobalPanel(page: Page) {
  await page.goto('/');
  await expect(page.locator('.ds-ai-avatar')).toBeVisible({ timeout: MOUNT_TIMEOUT });
  await expect
    .poll(
      async () => {
        if (await page.locator('.ai-panel-open').count()) return true;
        await page.locator('.ds-ai-avatar').click();
        return (await page.locator('.ai-panel-open').count()) > 0;
      },
      { timeout: MOUNT_TIMEOUT, message: '开不出对话面板' },
    )
    .toBe(true);
  let prev = -1;
  await expect
    .poll(
      async () => {
        const w = await page.evaluate(
          () => document.querySelector('[data-ai-assistant-shell]')?.getBoundingClientRect().width ?? -1,
        );
        const stable = w > 0 && w === prev;
        prev = w;
        return stable ? w : -1;
      },
      { timeout: 8000, message: '面板宽度一直在动' },
    )
    .toBeGreaterThan(0);
}

async function firstNovelId(request: APIRequestContext): Promise<string | null> {
  const res = await request.get('/api/novel/list');
  if (!res.ok()) return null;
  const body = (await res.json()) as { data?: { novels?: Array<{ id?: string | number }> } };
  const id = body?.data?.novels?.[0]?.id;
  return id === undefined || id === null ? null : String(id);
}

test.describe('T-414 ① 面板壳不吃 1px', () => {
  test('1000 视口：聊天列 >= 320（外框 320 全给聊天列），分隔线仍在', async ({ page }) => {
    await page.setViewportSize({ width: 1000, height: 900 });
    await openGlobalPanel(page);

    const geo = await page.evaluate(() => {
      const shell = document.querySelector('[data-ai-assistant-shell]') as HTMLElement;
      const main = document.querySelector('[data-testid="assistant-shell-main"]') as HTMLElement;
      const cs = getComputedStyle(shell);
      const probe = document.createElement('span');
      probe.style.color = 'var(--ds-border)';
      shell.appendChild(probe);
      const borderToken = getComputedStyle(probe).color;
      probe.remove();
      return {
        shellW: shell.getBoundingClientRect().width,
        mainW: main.getBoundingClientRect().width,
        shellClientW: shell.clientWidth,
        borderLeftWidth: cs.borderLeftWidth,
        borderLeftStyle: cs.borderLeftStyle,
        boxShadow: cs.boxShadow,
        boxSizing: cs.boxSizing,
        inlineBorderLeft: shell.style.borderLeft,
        inlineBoxShadow: shell.style.boxShadow,
        borderToken,
      };
    });
    console.log('[T-414 ① 修后]', JSON.stringify(geo));

    // a. 聊天列不许被外框吃掉 1px
    expect(geo.shellW, '壳外框').toBe(320);
    expect(geo.mainW, '聊天列').toBeGreaterThanOrEqual(CHAT_MIN_WIDTH);

    // b. 视觉不退步：1px 分隔线换成「不占布局宽度」的画法，且颜色仍走令牌
    const shadow = geo.boxShadow || '';
    const inset1px = shadow.includes('inset') && shadow.includes('1px');
    const border1px = geo.borderLeftWidth === '1px' && geo.borderLeftStyle !== 'none';
    expect(
      inset1px || border1px,
      `左缘没有 1px 分隔视觉（borderLeft=${geo.borderLeftWidth}/${geo.borderLeftStyle} box-shadow=${shadow}）`,
    ).toBe(true);
    // 分隔线不许再吃布局宽度：border 吃掉 1px 就是又回到「聊天列 319」
    expect(geo.borderLeftWidth, '左缘不许用 border 占宽').toBe('0px');
    expect(geo.shellClientW, 'border-box 下没有边框 = 内容宽度就是外框 320').toBe(320);
    expect(
      geo.inlineBoxShadow + geo.inlineBorderLeft,
      '分隔线的颜色必须走 --ds-border 令牌，不许写颜色字面量',
    ).toContain('var(--ds-border)');
    // 分隔线真的画出来了（不是 none），且颜色就是令牌解析值
    expect(shadow, '左缘必须有 1px 阴影').not.toBe('none');
    expect(shadow).toContain(geo.borderToken);
  });
});

test.describe('T-414 ② 状态栏不吃长模型名', () => {
  test('章节编辑器 @1100（T-412 现场）：模型名收窄，最后一条贴在组右沿而不是被裁', async ({ page, request }) => {
    test.setTimeout(90_000);
    const novel = await firstNovelId(request);
    test.skip(!novel, '后端没有作品');
    await mockModelName(page, LONG_MODEL_NAME);

    await page.setViewportSize({ width: 1100, height: 900 });
    await page.goto(`/chapters/${novel}`);
    await page.locator('.tiptap').waitFor({ timeout: MOUNT_TIMEOUT });
    await waitModelName(page, LONG_MODEL_NAME);

    const m = await readStatusBar(page);
    if (m.missing) throw new Error('没有状态栏');
    console.log('[T-414 ② 编辑器 1100 修后]', JSON.stringify({
      footer: m.footer, leftW: m.leftW, items: m.items, modelText: m.modelText,
    }));

    expect(m.overrun, '有状态项越出状态栏右沿').toEqual([]);
    expect(m.clipped, '有状态项被左组裁掉（T-412 的 9px 就是这种）').toEqual([]);
    expect(m.footer.scrollW, '状态栏横向溢出').toBeLessThanOrEqual(m.footer.clientW);
    expect(m.docOverflow, 'document 被顶宽').toBeLessThanOrEqual(0);
    // 让位的是模型名（省略号），不是把别的条目挤出去
    expect(m.modelText, '模型名不见了').not.toBeNull();
    expect(m.modelText!.scrollW, '模型名必须走省略号（内容宽 > 可视宽）').toBeGreaterThan(m.modelText!.clientW);
    expect(m.modelText!.clientW, '模型名至少得留一点可见宽度').toBeGreaterThan(0);
    // 收缩不许变成重叠：文字左沿必须在图标右沿之后
    expect(m.modelText!.left, '模型名压到图标上了').toBeGreaterThanOrEqual(m.iconRight! - 0.5);
  });

  test('40+ 字符模型名：1100 / 1024（桌面最窄档）都不越出右沿、整行不横向溢出', async ({ page }) => {
    test.setTimeout(90_000);
    expect(LONG_MODEL_NAME.length).toBeGreaterThanOrEqual(40);
    await mockModelName(page, LONG_MODEL_NAME);

    for (const width of [1100, 1024]) {
      await page.setViewportSize({ width, height: 800 });
      await page.goto('/');
      await expect(page.locator('footer.ant-layout-footer [data-status-group="left"]')).toBeVisible({
        timeout: MOUNT_TIMEOUT,
      });
      await waitModelName(page, LONG_MODEL_NAME);

      const m = await readStatusBar(page);
      if (m.missing) throw new Error('没有状态栏');
      console.log(`[T-414 ② vw=${width} 修后]`, JSON.stringify({
        footer: m.footer, leftW: m.leftW, modelText: m.modelText, overrun: m.overrun, clipped: m.clipped,
      }));

      // c1. 整行不横向溢出
      expect(m.footer.scrollW, `vw=${width} 状态栏横向溢出`).toBeLessThanOrEqual(m.footer.clientW);
      // c2. 没有任何条目越出右沿（越界 = 用户看到的「右沿越出 9px」）
      expect(m.overrun, `vw=${width} 有条目越出状态栏右沿`).toEqual([]);
      expect(m.clipped, `vw=${width} 有条目被左组裁掉`).toEqual([]);
      // c3. 页面本身不许被顶宽
      expect(m.docOverflow, `vw=${width} document 被顶宽`).toBeLessThanOrEqual(0);
    }
  });

  /**
   * 900 已经落在移动端约定里（mobile.css ≤1023 把整条状态栏 display:none），
   * 所以这里能断的是「长名字既没有把状态栏撑出来、也没有把 document 顶宽」。
   * 不写「看不到就算过」：先钉死它确实是被移动端约定隐藏的，不是被裁没的。
   */
  test('900 视口（移动端约定）：状态栏整条不显示，长名字不把 document 顶宽', async ({ page }) => {
    await mockModelName(page, LONG_MODEL_NAME);
    await page.setViewportSize({ width: 900, height: 800 });
    await page.goto('/');
    await page.waitForTimeout(1500);

    const m = await readStatusBar(page);
    if (m.missing) throw new Error('没有状态栏节点（连节点都没有就不是移动端约定）');
    expect(m.display, '900 视口下状态栏应走移动端隐藏').toBe('none');
    expect(m.footer.scrollW).toBeLessThanOrEqual(m.footer.clientW);
    expect(m.docOverflow, '长模型名把 mobile 布局顶宽了').toBeLessThanOrEqual(0);
  });

  test('短名字：1440 下布局不变、没有被新加的截断', async ({ page }) => {
    await mockModelName(page, SHORT_MODEL_NAME);
    await page.setViewportSize({ width: 1440, height: 800 });
    await page.goto('/');
    await expect(page.locator('footer.ant-layout-footer [data-status-group="left"]')).toBeVisible({
      timeout: MOUNT_TIMEOUT,
    });
    await waitModelName(page, SHORT_MODEL_NAME);

    const m = await readStatusBar(page);
    if (m.missing) throw new Error('没有状态栏');
    console.log('[T-414 ② 短名字 1440]', JSON.stringify({ footer: m.footer, leftW: m.leftW, modelText: m.modelText }));
    expect(m.modelText, '短名字时模型名消失了').not.toBeNull();
    // d. 短名字必须**完整**显示：scrollWidth 不超过可视宽 = 没有被省略号吃掉
    expect(
      m.modelText!.scrollW,
      `短名字被截断了（scroll=${m.modelText!.scrollW} client=${m.modelText!.clientW}）`,
    ).toBeLessThanOrEqual(m.modelText!.clientW + 1);
    expect(m.overrun, '短名字下反而越界').toEqual([]);
    expect(m.footer.scrollW).toBeLessThanOrEqual(m.footer.clientW);
  });
});
