/**
 * 只起栈、不跑用例：开发调试时把它挂在后台，配合 LOOPS_REUSE_STACK=1 反复跑单条闭环。
 * 正式门禁用不着它（npm run e2e:loops 自己起自己的栈、跑完就拆）。
 */
import setup from './stack.ts';

const teardown = await setup();
console.log('[loops-stack] 已就绪。Ctrl+C 结束。');
process.on('SIGINT', async () => {
  await teardown();
  process.exit(0);
});
setInterval(() => {}, 1 << 30);
