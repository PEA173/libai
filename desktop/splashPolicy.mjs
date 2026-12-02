/**
 * splashPolicy.mjs — 桌面壳启动门禁（T-365）
 *
 * 为什么单独成文件：启动页的「什么时候换阶段 / 什么时候切到应用 / 超时怎么办」
 * 全是纯判定，和 Electron API 无关。抽出来才能用假时钟把 60s 超时路径测掉
 * （真等一分钟的测试没人会跑），main.mjs 只负责把判定接到真实窗口上。
 */

/** 启动页文件名（相对 desktop/），也是「白屏不再出现」的唯一兜底页面 */
export const SPLASH_FILE = 'splash.html';

/** 阶段名：services（等后端）→ ui（等前端）→ ready（都好了）→ timeout（超时兜底） */
export const SPLASH_STAGE = Object.freeze({
  SERVICES: 'services',
  UI: 'ui',
  READY: 'ready',
  TIMEOUT: 'timeout',
});

/** 启动页文案：中性、不暴露内部细节（界面文案纪律：不解释内部历史、不回显端点名） */
export const SPLASH_TEXT = Object.freeze({
  services: '正在启动服务…',
  ui: '正在加载界面…',
  ready: '就绪',
  timeout: '启动时间比预期长，请稍后重试',
});

/** 默认等待上限：60s 仍不就绪就显示重试（不白屏、不弹系统对话框） */
export const STARTUP_TIMEOUT_MS = 60000;
/** 就绪轮询间隔：300ms —— 冷启动下最多多等 300ms，比 1s 固定等待线性省时间 */
export const STARTUP_POLL_MS = 300;

/**
 * 阶段判定：前端没起来就是"启动服务"，只有前端起来才是"加载界面"，
 * 两个都起来才算 ready。前端先起也先报 ui，让用户看到进度在动。
 */
export function resolveStage({ frontendUp, backendUp }) {
  if (frontendUp && backendUp) return SPLASH_STAGE.READY;
  if (frontendUp) return SPLASH_STAGE.UI;
  return SPLASH_STAGE.SERVICES;
}

/**
 * 启动门禁：按 intervalMs 轮询 probe()，阶段变化就通知，两个都就绪就 navigate()。
 *
 * 计时器与时钟全部可注入 —— 单测传假时钟即可在毫秒内走完 60s 超时路径。
 *
 * @param {object} opts
 * @param {() => Promise<{frontendUp: boolean, backendUp: boolean}>} opts.probe 就绪探测
 * @param {() => Promise<void>|void} opts.navigate 切换到应用页面
 * @param {(stage: string, text: string) => void} [opts.onStage] 阶段变化回调
 * @param {(elapsedMs: number) => void} [opts.onTimeout] 超时回调
 * @param {number} [opts.timeoutMs]
 * @param {number} [opts.intervalMs]
 * @param {{set: Function, clear: Function}} [opts.timers]
 * @param {() => number} [opts.now]
 */
export function createStartupGate({
  probe,
  navigate,
  onStage = () => {},
  onTimeout = () => {},
  timeoutMs = STARTUP_TIMEOUT_MS,
  intervalMs = STARTUP_POLL_MS,
  timers = { set: setTimeout, clear: clearTimeout },
  now = Date.now,
}) {
  let startedAt = now();
  let timer = null;
  let state = 'idle'; // idle | waiting | done | timeout
  let lastStage = null;
  let ticks = 0;

  const clearTimer = () => {
    if (timer !== null) {
      timers.clear(timer);
      timer = null;
    }
  };

  /**
   * 阶段只许前进不许回退：探测是网络调用，Vite 正忙时一次 1s 超时就会让
   * 「已显示加载界面」倒退回「正在启动服务」，用户看到进度条来回跳（实测 2026-11-02）。
   * 启动期的语义是单向的，回退没有任何信息价值。
   */
  const STAGE_RANK = { services: 0, ui: 1, ready: 2, timeout: 3 };
  const emitStage = (stage) => {
    if (stage === lastStage) return;
    if (lastStage && STAGE_RANK[stage] < STAGE_RANK[lastStage] && stage !== SPLASH_STAGE.TIMEOUT) return;
    lastStage = stage;
    onStage(stage, SPLASH_TEXT[stage]);
  };

  async function tick() {
    timer = null;
    if (state !== 'waiting' && state !== 'timeout') return;
    const isTimeout = now() - startedAt >= timeoutMs;
    if (isTimeout && state !== 'timeout') {
      state = 'timeout';
      emitStage(SPLASH_STAGE.TIMEOUT);
      onTimeout(now() - startedAt);
    }
    ticks += 1;
    let ready = { frontendUp: false, backendUp: false };
    try {
      ready = await probe();
    } catch (e) {
      ready = { frontendUp: false, backendUp: false };
    }
    if (state !== 'waiting' && state !== 'timeout') return; // 探测期间被 stop/retry
    const stage = resolveStage(ready);
    if (state !== 'timeout') emitStage(stage);
    if (stage === SPLASH_STAGE.READY) {
      state = 'done';
      await navigate();
      return;
    }
    timer = timers.set(tick, state === 'timeout' ? 1000 : intervalMs);
  }

  return {
    start() {
      state = 'waiting';
      startedAt = now();
      lastStage = null;
      emitStage(SPLASH_STAGE.SERVICES);
      clearTimer();
      timer = timers.set(tick, 0);
    },
    /** 启动页「重试」：清掉超时状态重新计时（不重启进程、不弹系统对话框） */
    retry() {
      clearTimer();
      state = 'waiting';
      startedAt = now();
      lastStage = null;
      emitStage(SPLASH_STAGE.SERVICES);
      timer = timers.set(tick, 0);
    },
    stop() {
      clearTimer();
      state = 'idle';
    },
    get state() {
      return state;
    },
    get stage() {
      return lastStage;
    },
    get ticks() {
      return ticks;
    },
  };
}

/**
 * 启动页里要让「重试」按钮真的有用：启动页是静态本地页面，没有 preload 桥，
 * 所以按钮只改地址栏 hash，主进程监听 in-page 导航即可。这个函数是那份约定的唯一真源。
 */
export const SPLASH_RETRY_HASH = '#retry';

export function isRetrySignal(url) {
  return typeof url === 'string' && url.includes(SPLASH_RETRY_HASH);
}
