/**
 * 挡住 e2e 对孵化项目同步端的**写入**。
 *
 * 为什么需要：孵化项目是「本地 IndexedDB + 后台轮询双写」，
 * `useIncubationStore.ensureSyncPolling()` 每个 tick 会把脏数据 `PUT /api/incubate/sync/projects/{id}`
 * 推上去（last-write-wins）。Playwright 起的浏览器连的是同一个后端，所以测试里点「新建作品」
 * 建出来的项目会落进**开发用的真库**；测试浏览器一关，它的 IndexedDB 没了，服务端那行留着
 * ——实测一次门禁 +1 个只有壳、没有创作来源的空项目。
 *
 * 用 fulfill 而不是 abort：abort 会在控制台留 `net::ERR_FAILED`，
 * 而 novel-app 3.2「无 JavaScript 错误」正是靠控制台判定的，别给它制造噪声。
 *
 * 只挡写入，**不挡 GET**：GET 被挡会让 store 把远端读成空列表。
 *
 * 这是独立测试库落地之前的临时通道；那套做完就该删掉本文件。
 */
import type { Page } from '@playwright/test';

/** 与 incubationSyncApi 的 SyncWriteResp 对齐，store 只读 version/ok 两个字段 */
const WRITE_OK = { code: 0, message: 'success', data: { version: 0, ok: true } };

/**
 * 对照组开关：设 `E2E_ALLOW_INCUBATION_WRITE=1` 就不拦。
 * 留着它是因为"拦住了"这种断言必须能做反证——不拦一次看版本涨不涨，
 * 就分不清是没写还是写了别处。独立测试库落地后本文件连同这个开关一起删。
 */
export async function blockIncubationWrites(page: Page): Promise<void> {
  if (process.env.E2E_ALLOW_INCUBATION_WRITE === '1') return;
  await page.route('**/api/incubate/sync/projects/**', (route) => {
    const method = route.request().method();
    if (method === 'PUT' || method === 'POST' || method === 'DELETE') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(WRITE_OK),
      });
    }
    return route.fallback();
  });
}
