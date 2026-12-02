import { test, expect } from '@playwright/test';

/**
 * 自然语言操作软件真实浏览器 E2E 闭环测试
 *
 * 验证链路：
 * 1. 真实浏览器加载前端应用并在 React Router 上下文中就绪
 * 2. 模拟从 WebSocket / Agent 分发进入前端运行时的 'agent-a2ui' CustomEvent
 * 3. 验证 GlobalMessageListener 物理驱动 React Router 进行 URL 切换与对应视图渲染
 * 4. 验证恶意/非法路径 (javascript:、外部网址、相对路径) 被严格拦截且应用不崩溃
 * 5. 验证 A2UI 消息通知能够正确触达 Ant Design 真实全局浮层
 */

test.describe('自然语言驱动软件界面真实浏览器 E2E 闭环', () => {
  test.beforeEach(async ({ page }) => {
    // 访问首页书架
    await page.goto('/');
    await page.waitForLoadState('domcontentloaded');
  });

  test('场景1：智能体导航指令驱动真实浏览器切换至系统设置页', async ({ page }) => {
    // 触发 A2UI 页面导航事件
    await page.evaluate(() => {
      window.dispatchEvent(
        new CustomEvent('agent-a2ui', {
          detail: {
            type: 'navigate',
            path: '/settings',
          },
        })
      );
    });

    // 验证路由实际变更
    await expect(page).toHaveURL(/\/settings/, { timeout: 10_000 });
    // 验证目标页面元素已渲染（包含设置相关文本或卡片）
    await expect(page.locator('body')).toContainText('设置', { timeout: 10_000 });
  });

  test('场景2：智能体导航指令驱动真实浏览器切换至模型配置与灵感暂存页', async ({ page }) => {
    // 切换至模型配置页
    await page.evaluate(() => {
      window.dispatchEvent(
        new CustomEvent('agent-a2ui', {
          detail: {
            type: 'navigate',
            path: '/ai/models',
          },
        })
      );
    });
    await expect(page).toHaveURL(/\/ai\/models/, { timeout: 10_000 });
    await expect(page.locator('body')).toContainText('模型', { timeout: 10_000 });

    // 再次切换至灵感箱
    await page.evaluate(() => {
      window.dispatchEvent(
        new CustomEvent('agent-a2ui', {
          detail: {
            type: 'navigate',
            path: '/inspiration',
          },
        })
      );
    });
    await expect(page).toHaveURL(/\/inspiration/, { timeout: 10_000 });
  });

  test('场景3：恶意与非法路径安全防御拦截', async ({ page }) => {
    // 先导航到设置页作为基线
    await page.evaluate(() => {
      window.dispatchEvent(
        new CustomEvent('agent-a2ui', {
          detail: {
            type: 'navigate',
            path: '/settings',
          },
        })
      );
    });
    await expect(page).toHaveURL(/\/settings/, { timeout: 10_000 });

    const currentUrl = page.url();

    // 尝试注入 javascript 伪协议
    await page.evaluate(() => {
      window.dispatchEvent(
        new CustomEvent('agent-a2ui', {
          detail: {
            type: 'navigate',
            path: 'javascript:alert("xss")',
          },
        })
      );
    });
    // 尝试传入非以 / 开头的路径
    await page.evaluate(() => {
      window.dispatchEvent(
        new CustomEvent('agent-a2ui', {
          detail: {
            type: 'navigate',
            path: 'http://malicious-external-site.com',
          },
        })
      );
    });
    // 尝试传入非法结构
    await page.evaluate(() => {
      window.dispatchEvent(
        new CustomEvent('agent-a2ui', {
          detail: {
            type: 'navigate',
            path: 12345,
          },
        })
      );
    });

    // 等待 1 秒确认无滞后跳转
    await page.waitForTimeout(1000);

    // 验证 URL 依然停留在受控的安全路径，没有被外部或恶意指令劫持
    expect(page.url()).toBe(currentUrl);
  });

  test('场景4：A2UI 智能体通知在真实界面浮层渲染', async ({ page }) => {
    const testMessage = '【AI Agent 测试通知】自然语言闭环就绪';

    await page.evaluate((msg) => {
      window.dispatchEvent(
        new CustomEvent('agent-a2ui', {
          detail: {
            type: 'notification',
            notificationType: 'success',
            message: msg,
          },
        })
      );
    }, testMessage);

    // 验证 Ant Design 消息浮层出现并且文字匹配
    const noticeLocator = page.locator('.ant-message-notice', { hasText: testMessage });
    await expect(noticeLocator).toBeVisible({ timeout: 10_000 });
  });
});
