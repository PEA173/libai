/**
 * T-475：fs_change 帧的解析与分发（域C D1-6）。
 * 这里不开真 WebSocket：注入 socketFactory 或直接喂 handleFrame。
 */
import { describe, expect, it, vi } from 'vitest';
import { FsWatchClient, parseFsChange, FS_CHANGE_TYPE } from '@/api/fsWatch';

function frame(over: Record<string, any> = {}) {
  return {
    type: 'fs_change',
    v: 1,
    ts: 1700000000000,
    engine: 'watchfiles',
    batch: {
      total: 2,
      truncated: false,
      roots: ['exports'],
      dirs: [{ root: 'exports', dir: '书', count: 2, kinds: ['created', 'modified'] }],
      files: [
        { root: 'exports', path: '书/第1章.md', kind: 'created' },
        { root: 'exports', path: '书/第2章.md', kind: 'modified' },
      ],
      ...over,
    },
  };
}

describe('parseFsChange', () => {
  it('解析 JSON 字符串帧', () => {
    const message = parseFsChange(JSON.stringify(frame()));
    expect(message).not.toBeNull();
    expect(message!.type).toBe(FS_CHANGE_TYPE);
    expect(message!.batch.total).toBe(2);
    expect(message!.batch.dirs[0].dir).toBe('书');
    expect(message!.batch.files[1].kind).toBe('modified');
  });

  it('非 fs_change 的帧一概不管（pong / 主动对话通知 / 坏 JSON）', () => {
    expect(parseFsChange('pong')).toBeNull();
    expect(parseFsChange(JSON.stringify({ type: 'proactive_notification', data: {} }))).toBeNull();
    expect(parseFsChange('{不是 json')).toBeNull();
    expect(parseFsChange(null)).toBeNull();
    expect(parseFsChange({ type: 'fs_change' })).toBeNull();
  });

  it('字段残缺时给安全默认值，不抛异常', () => {
    const message = parseFsChange({
      type: 'fs_change',
      batch: { dirs: [{ dir: '书' }, {}], files: [{ path: 'a.md' }] },
    });
    expect(message!.batch.total).toBe(1);
    expect(message!.batch.dirs).toHaveLength(1);       // 没有 dir 的脏条目被丢掉
    expect(message!.batch.dirs[0].count).toBe(0);
    expect(message!.batch.files[0].kind).toBe('modified');
    expect(message!.batch.truncated).toBe(false);
  });
});

describe('FsWatchClient 分发', () => {
  it('订阅者只收到 fs_change 帧', () => {
    const client = new FsWatchClient();
    const listener = vi.fn();
    client.subscribe(listener);
    client.handleFrame(JSON.stringify(frame()));
    client.handleFrame('pong');
    client.handleFrame(JSON.stringify({ type: 'other' }));
    expect(listener).toHaveBeenCalledTimes(1);
    expect(client.status.received).toBe(1);
  });

  it('退订之后不再收到', () => {
    const client = new FsWatchClient();
    const listener = vi.fn();
    const off = client.subscribe(listener);
    off();
    client.handleFrame(frame());
    expect(listener).not.toHaveBeenCalled();
  });

  it('某个订阅者抛错不影响其它订阅者', () => {
    const client = new FsWatchClient();
    const good = vi.fn();
    client.subscribe(() => {
      throw new Error('炸了');
    });
    client.subscribe(good);
    expect(() => client.handleFrame(frame())).not.toThrow();
    expect(good).toHaveBeenCalledTimes(1);
  });

  it('start 只连一次（同源 /ws/notifications），stop 关掉', () => {
    const sockets: any[] = [];
    const factory = (url: string) => {
      const socket = {
        url,
        readyState: 0,
        sent: [] as string[],
        send(data: string) { this.sent.push(data); },
        close: vi.fn(function (this: any) { this.readyState = 3; }),
        onopen: null as any,
        onmessage: null as any,
        onclose: null as any,
        onerror: null as any,
      };
      sockets.push(socket);
      return socket;
    };
    const client = new FsWatchClient({ socketFactory: factory, urlFactory: () => 'ws://test/ws/notifications' });
    client.start();
    client.start();
    expect(sockets).toHaveLength(1);
    expect(sockets[0].url).toBe('ws://test/ws/notifications');
    sockets[0].readyState = 1;                        // 浏览器在 onopen 前就把 readyState 置 1
    sockets[0].onopen?.({});
    expect(client.status.connected).toBe(true);
    client.stop();
    expect(sockets[0].close).toHaveBeenCalled();
    expect(client.status.running).toBe(false);
  });
});

/**
 * 性能：事件风暴的帧长什么样、前端解析要多久。
 *
 * 帧的形状不是编的：2026-11-05 在隔离实例（8122）上写 200 个文件，后端实际推出
 * 的就是 total=200 / files=40（明细封顶）/ dirs=1 / truncated=true / 3200 字节 一帧。
 * 界面不卡的根因是**后端把它压成了一帧**，前端只需要解析一次。
 */
describe('事件风暴：一帧 200 个变更的解析与分发开销', () => {
  function stormFrame() {
    const files = Array.from({ length: 40 }, (_, i) => ({
      root: 'workspace',
      path: `整批/第${String(i).padStart(3, '0')}章.md`,
      kind: 'created',
    }));
    return {
      type: 'fs_change',
      v: 1,
      ts: 1700000000000,
      engine: 'watchfiles',
      batch: {
        total: 200,
        truncated: true,
        roots: ['workspace'],
        dirs: [{ root: 'workspace', dir: '整批', count: 200, kinds: ['created'] }],
        files,
      },
    };
  }

  it('解析 + 分发的单帧耗时远低于一帧预算（16ms）', () => {
    const client = new FsWatchClient();
    let batches = 0;
    client.subscribe(() => {
      batches += 1;
    });
    const payload = JSON.stringify(stormFrame());
    const samples: number[] = [];
    for (let i = 0; i < 200; i += 1) {
      const t0 = performance.now();
      client.handleFrame(payload);
      samples.push(performance.now() - t0);
    }
    const max = Math.max(...samples);
    const avg = samples.reduce((a, b) => a + b, 0) / samples.length;
    process.stdout.write(
      `[T-475][perf] 一帧 200 变更：平均 ${avg.toFixed(3)}ms 最大 ${max.toFixed(3)}ms（n=200）\n`,
    );
    expect(batches).toBe(200);
    expect(max).toBeLessThan(16);
    expect(avg).toBeLessThan(2);
  });
});
