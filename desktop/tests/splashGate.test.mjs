/**
 * splashGate.test.mjs — 桌面壳启动页门禁的行为测试（T-365）
 *
 * 只测 splashPolicy.mjs 里的纯判定，用**假时钟**（注入 now/set/setTimeout）
 * 把「60s 超时 → 显示重试」这条路径在毫秒内走完，不需要真等一分钟。
 *
 * 跑法：node --test desktop/tests/
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  SPLASH_FILE,
  SPLASH_STAGE,
  SPLASH_TEXT,
  STARTUP_TIMEOUT_MS,
  STARTUP_POLL_MS,
  createStartupGate,
  isRetrySignal,
  resolveStage,
} from '../splashPolicy.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const DESKTOP = path.resolve(__dirname, '..');

const flush = async () => {
  for (let i = 0; i < 5; i += 1) await new Promise((r) => setImmediate(r));
};

/** 假时钟：now 手动推进，定时器排队；advance 会把到期定时器按时间顺序跑完 */
function createFakeClock(start = 0) {
  let now = start;
  let seq = 1;
  const queue = new Map();
  return {
    now: () => now,
    set: (fn, ms) => {
      const id = seq++;
      queue.set(id, { at: now + (ms || 0), fn });
      return id;
    },
    clear: (id) => queue.delete(id),
    pending: () => queue.size,
    async advance(ms) {
      const target = now + ms;
      for (;;) {
        const due = [...queue.entries()]
          .filter(([, t]) => t.at <= target)
          .sort((a, b) => a[1].at - b[1].at)[0];
        if (!due) break;
        queue.delete(due[0]);
        now = due[1].at;
        due[1].fn();
        await flush();
      }
      now = target;
      await flush();
    },
  };
}

function makeGate({ clock, probeResults, timeoutMs = STARTUP_TIMEOUT_MS }) {
  const stages = [];
  const navigations = [];
  const timeouts = [];
  let call = 0;
  const gate = createStartupGate({
    probe: async () => {
      const r = probeResults[Math.min(call, probeResults.length - 1)];
      call += 1;
      return r;
    },
    navigate: async () => {
      navigations.push(clock.now());
    },
    onStage: (stage, text) => stages.push({ stage, text, at: clock.now() }),
    onTimeout: (elapsed) => timeouts.push(elapsed),
    timeoutMs,
    intervalMs: STARTUP_POLL_MS,
    timers: { set: clock.set, clear: clock.clear },
    now: clock.now,
  });
  return { gate, stages, navigations, timeouts };
}

test('阶段判定：后端未起=启动服务，只有前端=加载界面，两个都起=就绪', () => {
  assert.equal(resolveStage({ frontendUp: false, backendUp: false }), SPLASH_STAGE.SERVICES);
  assert.equal(resolveStage({ frontendUp: true, backendUp: false }), SPLASH_STAGE.UI);
  assert.equal(resolveStage({ frontendUp: true, backendUp: true }), SPLASH_STAGE.READY);
});

test('启动即显示「正在启动服务…」，随后按实际进度换文案', async () => {
  const clock = createFakeClock();
  const { gate, stages, navigations } = makeGate({
    clock,
    probeResults: [{ frontendUp: false, backendUp: false }],
  });
  gate.start();
  assert.equal(stages[0].stage, SPLASH_STAGE.SERVICES);
  assert.equal(stages[0].text, SPLASH_TEXT.services);

  await clock.advance(STARTUP_POLL_MS + 10);
  assert.equal(stages.at(-1).stage, SPLASH_STAGE.SERVICES);
  assert.equal(navigations.length, 0, '服务未就绪时不许切到应用页');
  gate.stop();
});

test('前端先就绪 → 先报「正在加载界面…」，等后端就绪才切到 5200', async () => {
  const clock = createFakeClock();
  const { gate, stages, navigations } = makeGate({
    clock,
    probeResults: [
      { frontendUp: true, backendUp: false },
      { frontendUp: true, backendUp: false },
      { frontendUp: true, backendUp: true },
    ],
  });
  gate.start();
  await clock.advance(STARTUP_POLL_MS + 10);
  assert.equal(stages.at(-1).stage, SPLASH_STAGE.UI);
  assert.equal(stages.at(-1).text, SPLASH_TEXT.ui);
  assert.equal(navigations.length, 0);

  await clock.advance(STARTUP_POLL_MS * 3);
  assert.ok(stages.some((s) => s.stage === SPLASH_STAGE.READY), '两个都就绪后要报就绪');
  assert.equal(navigations.length, 1, '就绪后只切一次');
  assert.equal(gate.state, 'done');
  assert.equal(clock.pending(), 0, '切页后不再排下一次轮询');
});

test('60s 仍不就绪 → 超时兜底显示重试（假时钟，不真等）', async () => {
  const clock = createFakeClock();
  const { gate, stages, navigations, timeouts } = makeGate({
    clock,
    probeResults: [{ frontendUp: false, backendUp: false }],
    timeoutMs: STARTUP_TIMEOUT_MS,
  });
  gate.start();
  await clock.advance(STARTUP_TIMEOUT_MS - STARTUP_POLL_MS);
  assert.equal(gate.state, 'waiting', '没到 60s 前不许判超时');
  await clock.advance(STARTUP_POLL_MS * 2);
  assert.equal(gate.state, 'timeout');
  assert.equal(stages.at(-1).stage, SPLASH_STAGE.TIMEOUT);
  assert.equal(stages.at(-1).text, SPLASH_TEXT.timeout);
  assert.ok(timeouts.length >= 1 && timeouts[0] >= STARTUP_TIMEOUT_MS, '超时时间要 ≥ 60s');
  assert.equal(navigations.length, 0, '超时不许切到应用页（否则又是白屏）');
});

test('超时后即使不点重试，后台探针持续检测，服务一旦就绪也会自动切到应用页（杜绝用户死等）', async () => {
  const clock = createFakeClock();
  const navigations = [];
  let servicesUp = false;
  const gate = createStartupGate({
    probe: async () => ({ frontendUp: servicesUp, backendUp: servicesUp }),
    navigate: async () => navigations.push(clock.now()),
    intervalMs: STARTUP_POLL_MS,
    timers: { set: clock.set, clear: clock.clear },
    now: clock.now,
  });
  gate.start();
  await clock.advance(STARTUP_TIMEOUT_MS + 1000);
  assert.equal(gate.state, 'timeout');
  assert.equal(navigations.length, 0);

  // 服务在 65s 时终于起来了
  servicesUp = true;
  await clock.advance(2000);
  assert.equal(navigations.length, 1);
  assert.equal(gate.state, 'done');
});

test('超时后点「重试」→ 重新计时，服务起来就切到应用页', async () => {
  const clock = createFakeClock();
  const stages = [];
  const navigations = [];
  let servicesUp = false;
  const gate = createStartupGate({
    probe: async () => ({ frontendUp: servicesUp, backendUp: servicesUp }),
    navigate: async () => navigations.push(clock.now()),
    onStage: (stage) => stages.push({ stage, at: clock.now() }),
    intervalMs: STARTUP_POLL_MS,
    timers: { set: clock.set, clear: clock.clear },
    now: clock.now,
  });
  gate.start();
  await clock.advance(STARTUP_TIMEOUT_MS + STARTUP_POLL_MS);
  assert.equal(gate.state, 'timeout');

  servicesUp = true;
  gate.retry();
  assert.equal(stages.at(-1).stage, SPLASH_STAGE.SERVICES, '重试要把文案退回启动中');
  await clock.advance(STARTUP_POLL_MS * 2);
  assert.equal(navigations.length, 1);
  assert.equal(gate.state, 'done');
});

test('阶段只前进不回退：一次探测抖动不会让进度倒退', async () => {
  const clock = createFakeClock();
  const results = [
    { frontendUp: true, backendUp: false }, // ui
    { frontendUp: false, backendUp: false }, // 抖动：不许退回 services
    { frontendUp: false, backendUp: false },
    { frontendUp: true, backendUp: true }, // ready
  ];
  const { gate, stages, navigations } = makeGate({ clock, probeResults: results });
  gate.start();
  await clock.advance(STARTUP_POLL_MS * results.length + 10);
  const seen = stages.map((s) => s.stage);
  assert.deepEqual(seen, ['services', 'ui', 'ready'], '阶段序列要单调');
  assert.equal(navigations.length, 1);
});

test('探测函数抛错当作未就绪，不会把门禁卡死或提前切页', async () => {
  const clock = createFakeClock();
  const navigations = [];
  let first = true;
  const gate = createStartupGate({
    probe: async () => {
      if (first) {
        first = false;
        throw new Error('ECONNREFUSED');
      }
      return { frontendUp: true, backendUp: true };
    },
    navigate: async () => navigations.push(1),
    intervalMs: STARTUP_POLL_MS,
    timers: { set: clock.set, clear: clock.clear },
    now: clock.now,
  });
  gate.start();
  await clock.advance(STARTUP_POLL_MS * 2);
  assert.equal(navigations.length, 1);
});

test('启动页是本地静态页：无网络依赖，且三阶段文案与重试按钮都在', () => {
  const html = fs.readFileSync(path.join(DESKTOP, SPLASH_FILE), 'utf8');
  assert.match(html, /正在启动服务/);
  assert.match(html, /正在加载界面/);
  assert.match(html, /就绪/);
  assert.match(html, /id="retry"/, '超时要给「重试」按钮');
  assert.match(html, /window\.lizuiSplash/, '壳要能通过 executeJavaScript 改阶段');
  assert.match(html, /beginExit/, '切入工作台前必须提供独立退场钩子');
  assert.match(html, /body\.leaving/, '启动页必须具备可验证的淡出转场状态');
  assert.doesNotMatch(html, /https?:\/\//, '启动页不许有任何网络依赖');
  assert.doesNotMatch(html, /<script[^>]+src=/, '启动页不许外链脚本');
  assert.equal(isRetrySignal('file:///x/splash.html#retry'), true);
  assert.equal(isRetrySignal('http://127.0.0.1:5200/#/bookshelf'), false);
});

test('main.mjs 的接线顺序：先上启动页，再等就绪切 5200；打包清单带上启动页', () => {
  const main = fs.readFileSync(path.join(DESKTOP, 'main.mjs'), 'utf8');
  const splashAt = main.indexOf('await win.loadFile(path.join(__dirname, SPLASH_FILE))');
  const navigateAt = main.indexOf('const ok = await loadWithRetry(win, DEV_URL, 120, async () => {');
  assert.ok(splashAt > 0, '必须先 loadFile 启动页');
  assert.ok(navigateAt > splashAt, '启动页之后才允许 loadURL(5200)');
  assert.match(main, /createStartupGate/, '门禁要接到真实窗口上');
  assert.match(main, /isRetrySignal/, '启动页重试信号要有人监听');
  assert.match(main, /lizuiSplash\?\.beginExit/, '真正导航前必须调用启动页退场动画');

  const pkg = JSON.parse(fs.readFileSync(path.join(DESKTOP, 'package.json'), 'utf8'));
  assert.ok(pkg.build.files.includes(SPLASH_FILE), '打包清单要含启动页，否则装出来还是白屏');
  assert.ok(pkg.build.files.includes('splashPolicy.mjs'));
});
