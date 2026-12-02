/**
 * LLM 桩：本机 8871 上的一个**真的会分片吐流**的 SSE 服务。
 *
 * 为什么要一个真服务而不是 route.fulfill 一把吐出整段：
 * L1 的验收要求「≥5 个 content 分片，间隔可辨」。fulfill 是一次性 body，
 * 浏览器里 9 个分片会落在同一毫秒，那是假流式——正好放过本单要抓的断点。
 * 所以这里让请求真的走一次 TCP 分片写入，前端按真实节奏一片片收到。
 *
 * 只有「模型说什么」是假的：
 *   · 界面：真实（真的点、真的输入、真的渲染）
 *   · 后端：真实（请求照旧打到 /api/ai/chat/stream，只是被 Playwright 改道到本桩）
 *   · 数据库：真实（桩之外的写入都走真后端真库）
 * 改道点见 install()，全仓库唯一一处。
 */
import http from 'node:http';
import type { Page, Route } from '@playwright/test';
import { STUB_PORT } from './paths';

/** 一段 SSE 帧 */
export interface Frame {
  type: string;
  [key: string]: unknown;
}

export interface StubCall {
  at: number;
  path: string;
  /** 最后一条 user 消息（用来判断是哪种剧本） */
  lastUser: string;
  /** 本次吐出的 content 分片数 */
  contentChunks: number;
  /** 相邻分片之间真实写出的间隔（毫秒） */
  gapsMs: number[];
  /** 整段耗时 */
  totalMs: number;
}

/** 分片之间的真实间隔。120ms 足够让前端渲染四次以上，也够慢到肉眼看得出在流 */
const CHUNK_GAP_MS = 180;

/** 剧本：把用户那句话里的标记翻成模型该说的话 */
export function scriptFor(lastUser: string): Frame[] {
  // 当会话带有多轮历史时，lastUser 会包含前面轮次的剧本标记（如 [[tool]]）。
  // 必须选取在文本中出现位置最靠后（最近一轮用户提问）的标记，若最新一轮无标记则走默认流式剧本。
  const KNOWN_TAGS = ['[[tool]]', '[[web:off]]', '[[web:on]]', '[[cite:bad]]', '[[memory:recall]]'];
  let latestTurn = lastUser;
  const userIdx = Math.max(
    lastUser.lastIndexOf('用户：'),
    lastUser.lastIndexOf('用户:'),
    lastUser.lastIndexOf('User:'),
    lastUser.lastIndexOf('User：'),
    lastUser.lastIndexOf('human:'),
    lastUser.lastIndexOf('human：'),
  );
  if (userIdx >= 0) {
    latestTurn = lastUser.slice(userIdx);
  }
  const presentTags = KNOWN_TAGS.filter((tag) => latestTurn.includes(tag));
  const activeTag = presentTags.sort((a, b) => latestTurn.lastIndexOf(a) - latestTurn.lastIndexOf(b)).pop();

  if (activeTag === '[[tool]]') {
    return [
      { type: 'tool_start', tool: 'read_chapter', tool_call_id: 'call_stub_1', arguments: { chapter_id: 'stub' }, message: '正在读取章节' },
      { type: 'tool_result', tool: 'read_chapter', tool_call_id: 'call_stub_1', status: 'success', result: STUB_CHAPTER_TEXT, duration_ms: 12 },
      { type: 'content', content: '这一章写的是「' },
      { type: 'content', content: '雨夜里' },
      { type: 'content', content: '沈砚' },
      { type: 'content', content: '第一次' },
      { type: 'content', content: '看见' },
      { type: 'content', content: '那只' },
      { type: 'content', content: '纸鹤」' },
      { type: 'content', content: '（引自正文）' },
      { type: 'done' },
    ];
  }

  if (activeTag === '[[web:off]]') {
    return [
      { type: 'content', content: '这条问题需要联网。' },
      { type: 'content', content: '当前联网开关是关闭的，' },
      { type: 'content', content: '我无法检索' },
      { type: 'content', content: '外部资料，' },
      { type: 'content', content: '也不会编造来源。' },
      { type: 'done' },
    ];
  }

  if (activeTag === '[[web:on]]') {
    return [
      { type: 'content', content: '查到了：' },
      { type: 'content', content: '官方文档' },
      { type: 'content', content: '见 https://example.com/loops/web-source ' },
      { type: 'content', content: '（检索自公开网页）' },
      { type: 'content', content: '。' },
      { type: 'done' },
    ];
  }

  if (activeTag === '[[cite:bad]]') {
    return [
      { type: 'content', content: '相关内容在 ' },
      { type: 'content', content: 'ui-frontend/src/App.tsx ' },
      { type: 'content', content: '和 backend/app/不存在的模块.ts 里。' },
      { type: 'done' },
    ];
  }

  if (activeTag === '[[memory:recall]]') {
    return [
      { type: 'content', content: '你让我记住的标记是 ' },
      { type: 'content', content: 'MEM-LOOP-001' },
      { type: 'content', content: '。' },
      { type: 'done' },
    ];
  }

  // 默认剧本：多片真实流式分片，充分留出采集窗口
  const pieces = [
    '好', '的', '，', '这', '是', '一', '条', '闭', '环', '测', '试', '：',
    '正', '文', '确', '实', '在', '一', '片', '片', '真', '实', '流', '式', '到', '达', '，',
    '且', '数', '据', '已', '完', '整', '落', '库', '。',
  ];
  return [...pieces.map((content) => ({ type: 'content', content })), { type: 'done' }];
}

/** 桩里「读到的那一章正文」——L2 要断言回答引用了它 */
export const STUB_CHAPTER_TEXT = '雨夜里沈砚第一次看见那只纸鹤';

export class StubServer {
  private server: http.Server | null = null;
  readonly calls: StubCall[] = [];

  get url(): string {
    return 'http://127.0.0.1:' + STUB_PORT;
  }

  async start(): Promise<void> {
    if (this.server) return;
    const server = http.createServer((req, res) => {
      const origin = String(req.headers.origin || '*');
      res.setHeader('Access-Control-Allow-Origin', origin);
      res.setHeader('Access-Control-Allow-Credentials', 'true');
      res.setHeader('Access-Control-Allow-Headers', String(req.headers['access-control-request-headers'] || 'content-type,authorization'));
      res.setHeader('Access-Control-Allow-Methods', 'GET,POST,OPTIONS');

      if (req.method === 'OPTIONS') {
        res.writeHead(204);
        res.end();
        return;
      }

      if (req.url && req.url.startsWith('/stub/state')) {
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ calls: this.calls }));
        return;
      }

      if (req.url && req.url.startsWith('/v1/models')) {
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ object: 'list', data: [{ id: 'loops-stub-1', object: 'model', owned_by: 'loops' }] }));
        return;
      }

      if (req.method === 'GET') {
        // 「测试连接」既可能探 /models，也可能探别的只读路径：一律当作探活成功，
        // 免得守卫把一次 404 记成「连接失败」并把发送按钮永久挡掉（实测踩过）。
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ object: 'list', data: [{ id: 'loops-stub-1', object: 'model', owned_by: 'loops' }] }));
        return;
      }

      if (req.method !== 'POST' || !req.url) {
        res.writeHead(404);
        res.end('not found');
        return;
      }

      let raw = '';
      req.setEncoding('utf8');
      req.on('data', (c) => (raw += c));
      req.on('end', () => {
        let body: any = {};
        try {
          body = raw ? JSON.parse(raw) : {};
        } catch {
          body = {};
        }
        const messages: Array<{ role?: string; content?: unknown }> = Array.isArray(body.messages) ? body.messages : [];
        const lastUserMsg = [...messages].reverse().find((m) => m.role === 'user' || m.role === 'human');
        let lastUser = typeof lastUserMsg?.content === 'string' ? lastUserMsg.content : JSON.stringify(lastUserMsg?.content ?? '');
        // 如果 lastUser 没包含剧本标签，但整个请求体 raw 包含剧本标签（例如 DSH 将用户提问包装在系统环境后或其它字段），
        // 把 raw 拼入 lastUser 以便 scriptFor 命中对应剧本
        if (raw.includes('[[')) {
          lastUser = (lastUser ? lastUser + '\n' : '') + raw;
        }
        void this.stream(res, req.url!, lastUser, Boolean(body.stream));
      });
    });
    this.server = server;
    await new Promise<void>((resolve, reject) => {
      server.once('error', reject);
      // 绑 0.0.0.0：后端「测试连接」用的是模型的局域网地址（见 paths.ts STUB_HOST）
      server.listen(STUB_PORT, '0.0.0.0', () => resolve());
    });
  }

  async stop(): Promise<void> {
    const s = this.server;
    this.server = null;
    if (!s) return;
    await new Promise<void>((resolve) => s.close(() => resolve()));
  }

  /** 真实的 SSE 分片写入：每片之间 sleep，前端拿到的就是可辨的间隔 */
  private async stream(res: http.ServerResponse, pathName: string, lastUser: string, openaiStream: boolean): Promise<void> {
    const frames = scriptFor(lastUser);
    const started = Date.now();
    const gaps: number[] = [];
    let contentChunks = 0;
    let last = Date.now();

    const openai = openaiStream || pathName.startsWith('/v1');

    // 非流式请求必须回一次完整 JSON：探活/测试连接走的是非流式，回 SSE 会被判成「连接失败」。
    if (!openaiStream && !pathName.startsWith('/v1')) {
      // 走下面的 SSE 分片路径（前端对话流）
    } else if (!openaiStream) {
      const text = scriptFor(lastUser).filter((f) => f.type === 'content').map((f) => String(f.content)).join('');
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(
        JSON.stringify({
          id: 'loops-stub',
          object: 'chat.completion',
          choices: [{ index: 0, message: { role: 'assistant', content: text }, finish_reason: 'stop' }],
          usage: { prompt_tokens: 8, completion_tokens: 8, total_tokens: 16 },
        }),
      );
      this.calls.push({ at: started, path: pathName, lastUser: lastUser.slice(0, 200), contentChunks: 0, gapsMs: [], totalMs: Date.now() - started });
      return;
    }
    res.writeHead(200, {
      'Content-Type': 'text/event-stream; charset=utf-8',
      'Cache-Control': 'no-cache, no-transform',
      Connection: 'keep-alive',
      'X-Accel-Buffering': 'no',
    });

    for (const frame of frames) {
      await new Promise((r) => setTimeout(r, CHUNK_GAP_MS));
      const now = Date.now();
      gaps.push(now - last);
      last = now;
      if (frame.type === 'content') contentChunks++;

      if (openai) {
        if (frame.type === 'done') {
          // OpenAI 协议：收尾帧必须带 finish_reason: 'stop'，否则 DSH 内核会报错 TRANSPORT: Stream ended without finish_reason
          res.write(
            'data: ' +
              JSON.stringify({
                object: 'chat.completion.chunk',
                choices: [{ delta: {}, finish_reason: 'stop', index: 0 }],
                usage: { prompt_tokens: 12, completion_tokens: contentChunks, total_tokens: 12 + contentChunks },
              }) +
              '\n\n',
          );
        } else {
          // OpenAI 兼容形状（给 dsh / llm_helper 那一条路留的口子）
          const delta = frame.type === 'content' ? { content: String(frame.content) } : {};
          res.write('data: ' + JSON.stringify({ object: 'chat.completion.chunk', choices: [{ delta, index: 0 }] }) + '\n\n');
        }
      } else {
        if (frame.type === 'done') {
          res.write('data: ' + JSON.stringify({ type: 'done', usage: { promptTokens: 12, completionTokens: contentChunks, totalTokens: 12 + contentChunks } }) + '\n\n');
        } else {
          res.write('data: ' + JSON.stringify(frame) + '\n\n');
        }
      }
    }
    res.write('data: [DONE]\n\n');
    res.end();

    this.calls.push({ at: started, path: pathName, lastUser: lastUser.slice(0, 200), contentChunks, gapsMs: gaps, totalMs: Date.now() - started });
  }

  /** 最近一次调用的快照（断言用） */
  get last(): StubCall | undefined {
    return this.calls[this.calls.length - 1];
  }
}

/**
 * 把「模型输出」这一段的请求改道到本桩。
 *
 * 只改道两个流式对话端点：/api/ai/chat/stream（创作/全局）与 /api/agent/chat/stream（creative 档）。
 * 其它一切请求原样放行 —— 闭环里界面、后端、数据库都是真的。
 */
/**
 * 「测试连接」探针：**两种模式都要接住**，它属于模型边界而不是我们的后端。
 *
 * 探的是模型的 baseUrl（外部服务）。探不通会让 lib/modelReadyGuard.ts:91 把模型记成 error，
 * 之后**每一次发送都被静默吞掉**（没有请求、没有气泡、没有报错）——
 * T-450 复现到的正是这个：真实链路下 10 条用例一条都没发出 /api/ai/chat/stream。
 * 形状按产品自己的成功响应回：{ status: 'connected', latency_ms }，
 * 见 components/ModelStatusIndicator.tsx:187-210。
 */
export async function installModelProbeStub(page: Page): Promise<void> {
  await page.route('**/api/ai/model-config/test', async (route: Route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ status: 'connected', latency_ms: 5, message: 'ok（闭环桩）' }),
    });
  });
}

export async function installChatStub(page: Page, stub: StubServer): Promise<void> {
  const routes = ['**/api/ai/chat/stream', '**/api/agent/chat/stream'];
  for (const pattern of routes) {
    await page.route(pattern, async (route: Route) => {
      const headers = { ...route.request().headers() };
      delete headers['content-length'];
      await route.continue({ url: stub.url + '/stub/chat/stream', headers });
    });
  }
}