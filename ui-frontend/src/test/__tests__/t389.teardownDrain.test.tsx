// @vitest-environment jsdom
/**
 * T-389 · 收尾机制回归（守护「环境拆除前必须把调度器冲干净」这条约定）。
 *
 * 这不是业务用例，是给测试基建自己上锁：一旦有人把 setup-cleanup 里的 drainReactWork 去掉、
 * 或者把收敛判据改回「固定冲 N 次」，这里会直接红 —— 而不是又变成全量结尾那条没有文件名的 Errors。
 *
 * 断言的是**机制**，不是某个组件：
 *   1. antd 的 Modal.confirm / destroyAll 会在 scheduler 的宏任务队列里压上没跑的 flush
 *      （它们渲染在自己建的 React root 上，RTL 的 cleanup() 够不到；T-385 时代漏的就是这一笔）；
 *   2. drainReactWork() 连冲到这个队列不再产生新任务，判定静止后队列清空。
 */
import { describe, expect, it } from 'vitest';
import { Modal } from 'antd';
import { drainReactWork, macroScheduled, pendingOneShotCount } from '../scheduler-teardown-guard';

describe('T-389 调度器收尾', () => {
  it('Modal 销毁会在宏任务队列里留下还没跑的 flush', () => {
    const before = macroScheduled();
    Modal.confirm({ title: 'T-389 机制自检', content: '不渲染任何东西给用户看，只用它排一次副作用 flush' });
    Modal.destroyAll();
    expect(macroScheduled()).toBeGreaterThan(before);
    expect(pendingOneShotCount()).toBeGreaterThan(0);
  });

  it('drainReactWork 冲完之后队列里 0 笔、且判定为静止（拆环境前必须达到的状态）', async () => {
    Modal.confirm({ title: 'T-389 机制自检', content: '同上' });
    Modal.destroyAll();
    const result = await drainReactWork();
    expect(result.drained).toBe(true);
    expect(pendingOneShotCount()).toBe(0);
    expect(result.growth.slice(-2)).toEqual([0, 0]);
  });
});
