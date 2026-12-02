/**
 * 闭环测试的统一夹具：桩服务 + 证据记录器。
 *
 * 纪律：证据在夹具 teardown 里落盘，所以**断言失败也会留下记录**——
 * 断点清单要的就是失败现场，不是失败之后什么都没有。
 */
import { test as base, expect, type TestInfo } from '@playwright/test';
import { LoopRecorder, type Suspect } from './evidence';
import { StubServer, installChatStub, installModelProbeStub } from './llmStub';
import { LOOPS_LLM, STUB_BASE_URL } from './paths';

/** 用例里造记录器的工厂：只接 id 与「产品侧可疑点」，标题自动取测试名 */
export type LoopFactory = (id: string, suspects: Suspect[]) => LoopRecorder;

/**
 * 模型配置预置：把「用户已经配好一个可用模型」这件事做进 localStorage。
 *
 * 为什么必须预置：app 的模型列表真相在 settings-storage-v9.3（zustand persist），
 * 全新浏览器上下文里它是空的，启动后前端会把空列表同步回后端 → 模型配置被清空 →
 * lib/modelReadyGuard.ts:83 直接把「发送」挡成「密钥未配置」（实测就是这样红的两个版本）。
 * provider 用 local：云端 provider 需要明文 key，而后端 GET /model-config 从不回明文。
 * baseUrl 指向本机桩端口，桩在 worker 里起（lib/llmStub.ts）。
 */
/**
 * provider 取 deepseek + 一个假 key，不是随手挑的：
 *   · provider=local/ollama 会被前端判成「本地引擎」，走的是 llama-server 那条路
 *     （界面实测显示「本地创作大脑正在从硬盘唤醒」，请求根本不发 /api/ai/chat/stream）；
 *   · 其它云端 provider 又会被 lib/modelReadyGuard.ts:80 的「没有密钥就不许发」拦下；
 *   · deepseek 是既有云端分支里最普通的一条，配上假 key 就走通用对话流（也就是本单要测的那条）。
 * key 是假的、地址指向本机桩：桩把这轮请求接住并分片吐流。
 */
const SEEDED_MODEL = {
  id: 'gemini-3.8-flash',
  name: 'loops 桩模型',
  provider: 'custom',
  model: 'gemini-3.8-flash',
  modelId: 'gemini-3.8-flash',
  baseUrl: STUB_BASE_URL,
  apiKeys: [{ keyId: 'loop-key-1', key: 'sk-loops-stub-key', label: '闭环桩密钥', enabled: true, maskedKey: 'sk-****loop' }],
  maxTokens: 4096,
  temperature: 0.7,
  isDefault: true,
};

/**
 * 用户实例的端口：闭环期间任何指向它们的请求都会被 abort 并记一笔，
 * 用例结束（teardown）时只要有一笔就让这条用例红——T-446 的事故就是从这里漏出去的。
 */
const USER_INSTANCE_URLS = [
  'http://127.0.0.1:8000/**',
  'http://localhost:8000/**',
  'http://127.0.0.1:5200/**',
  'http://localhost:5200/**',
];

/**
 * 模型边界（每条用例可声明）：
 *   real（默认）—— 浏览器请求照常打到我们的后端，后端再调上游桩；
 *   stub        —— 浏览器侧把流式请求改道到桩，跳过后端（只有 L2 需要，因为它要注入工具帧）。
 */
type ChatMode = 'real' | 'stub';

export const test = base.extend<
  { loop: LoopFactory; chat: StubServer; modelSeed: void; isolationGuard: void; chatMode: ChatMode; modelProbe: void },
  { stub: StubServer }
>({
  chatMode: ['real', { option: true }],
  /** auto：把用户实例的地址全部掐断，并在结束时断言一笔都没漏 */
  isolationGuard: [
    async ({ page }, use, testInfo) => {
      const blocked: string[] = [];
      for (const pattern of USER_INSTANCE_URLS) {
        await page.route(pattern, (route) => {
          blocked.push(route.request().url());
          return route.abort();
        });
      }
      await use();
      if (blocked.length > 0) {
        throw new Error('有一次请求打向了用户实例（已被拦截）：' + blocked.slice(0, 3).join(', '));
      }
    },
    { auto: true },
  ],

  /** auto：每条用例在首次导航前就把模型配置写进 localStorage */
  modelSeed: [
    async ({ page }, use) => {
      await page.addInitScript((model) => {
        try {
          const KEY = 'settings-storage-v9.3';
          if (window.localStorage.getItem(KEY)) return;
          window.localStorage.setItem(
            KEY,
            JSON.stringify({ state: { models: [model], currentModelId: model.id, theme: 'dark' }, version: 3 }),
          );
        } catch {
          /* 隐私模式：写不进去就让用例红在具体断言上，不在这里假装成功 */
        }
      }, SEEDED_MODEL);
      await use();
    },
    { auto: true },
  ],

  /**
   * auto：模型「测试连接」探针（模型边界）两种模式都接住。
   * 不接住时，探针失败会把模型记成 error，之后每次发送都被静默吞掉 —— 上一版就是这样全红的。
   */
  modelProbe: [
    async ({ page }, use) => {
      await installModelProbeStub(page);
      await use();
    },
    { auto: true },
  ],

  /** 桩是 worker 级：一个 worker 一个端口，用例之间只 reset 不重启 */
  stub: [
    async ({}, use) => {
      const stub = new StubServer();
      await stub.start();
      await use(stub);
      await stub.stop();
    },
    { scope: 'worker' },
  ],

  /** 每个用例一份证据，teardown 时无条件落盘并附到报告 */
  loop: async ({ stub }, use, testInfo: TestInfo) => {
    const made: LoopRecorder[] = [];
    const factory: LoopFactory = (id, suspects) => {
      stub.calls.length = 0;
      const mode = (testInfo.project.use as any)?.chatMode as ChatMode | undefined;
      const rec = new LoopRecorder(id, testInfo.title, suspects, mode === 'stub' ? 'stub' : LOOPS_LLM);
      made.push(rec);
      return rec;
    };
    await use(factory);
    for (const rec of made) {
      const last = [...stub.calls].reverse().find((c) => c.contentChunks > 0) || stub.last;
      if (last) {
        rec.data.stub = { calls: stub.calls.length, contentChunks: last.contentChunks, gapsMs: last.gapsMs };
      }
      const file = await rec.persist();
      await testInfo.attach('evidence-' + rec.data.id, { path: file, contentType: 'application/json' });
    }
  },

  /**
   * 模型边界的接线点：
   *   · 默认 real：**不动**浏览器的对话请求，让它照常打到我们的后端（后端再调桩）；
   *   · stub：只给需要注入工具帧的用例用（L2）。
   * LOOPS_LLM=stub 是整轮的降级开关（排查用），会把所有用例拉回 stub。
   */
  chat: async ({ page, stub, chatMode }, use) => {
    if (chatMode === 'stub' || LOOPS_LLM === 'stub') await installChatStub(page, stub);
    await use(stub);
  },
});

export { expect };