/**
 * T-241：「从来没跑过」不许说成「跑失败」。
 *
 * 真因（T-238 已查实）：后端 GET /ranking/sync/progress 在本进程没跑过全量同步时
 * 原样返回 {isRunning:false,total:0,completed:0,success:0,failed:0,skipped:0,phase:"idle"}，
 * 旧判据 isSyncRunning===false && phase!=='done' 把它当失败，弹
 * "同步未正常结束（后端没有回报任何分类计数）" —— 拿"不知道"冒充具体原因（B 类）。
 *
 * 钉住这些事：
 *  a) phase=idle、isRunning=false、本轮没发起同步 ⇒ 一个黄条都不许有；
 *  b) 本轮发起过、completed=0、isRunning=false ⇒ 「这次同步没有推进」，中性可重试；
 *  c) last_sync_error 非空 ⇒ 真实失败的中性文案，且不含内部口径；
 *  d) 前端不再读 /sync/now 那三个硬编码 0 的字段（totalCategories/successCount/failCount）；
 *  e) T-239 的进度面板行为不变（同步中/完成/失败三档照旧）；
 *  f) 判据不许回退成 phase !== 'done'。
 */
// @vitest-environment jsdom
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
}
if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

vi.mock('../../../services/rankingApi', () => ({
  getSyncProgress: async () => ({ isRunning: false, total: 0, completed: 0, success: 0, failed: 0, skipped: 0, phase: 'idle', current_category: '', started_at: null }),
  getSyncStatus: async () => ({ platform: 'fanqie', isRunning: false, lastSyncAt: null, nextSyncAt: null, syncFrequency: '6hours', isAutoSync: true, progress: null, last_sync_error: null }),
  getRanking: async () => ({ books: [], total: 0 }),
  triggerSyncNow: async () => ({ success: true, message: '', totalCategories: 0, successCount: 0, failCount: 0, duration: 0 }),
  getSyncConfig: async () => ({ platform: 'fanqie', syncFrequency: '6hours', isAutoSync: true, lastSyncAt: null, nextSyncAt: null }),
  updateSyncConfig: async () => ({ platform: 'fanqie', syncFrequency: '6hours', isAutoSync: true, lastSyncAt: null, nextSyncAt: null }),
  clearRankingCache: async () => {},
}));

import SyncOutcomeNotice from '../SyncOutcomeNotice';
import SyncProgressPanel from '../SyncProgressPanel';
import { judgeSyncNotice } from '../syncProgressModel';
import { SYNC_LAST_FAILED, SYNC_NOT_ADVANCED } from '../../../design-system/copy/plainCopy';
import type { SyncProgress } from '../../../services/rankingApi';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(HERE, '../../..'); // …/ui-frontend/src

/** 后端"本进程还没跑过全量同步"时原样返回的那一份（2026-10-31 实测） */
const idleProgress = (over: Partial<SyncProgress> = {}): SyncProgress => ({
  total: 0,
  completed: 0,
  success: 0,
  failed: 0,
  skipped: 0,
  current_category: '',
  phase: 'idle',
  started_at: null,
  ...over,
});

const INTERNAL_WORDING = /没有回报|分类计数|旧榜数据|可能后端重启|后端没有/;

afterEach(() => cleanup());

describe('T-241 a) phase=idle 且本轮没发起同步 ⇒ 什么都不显示', () => {
  it('判据返回 none（从没跑过不是失败）', () => {
    const notice = judgeSyncNotice({
      isRunning: false,
      progress: idleProgress(),
      requestedThisRound: false,
      lastSyncError: null,
    });
    expect(notice.kind).toBe('none');
    expect(notice.text).toBeNull();
  });

  it('页面上不出现任何黄条/错误，也没有内部口径的说法', () => {
    const notice = judgeSyncNotice({
      isRunning: false,
      progress: idleProgress(),
      requestedThisRound: false,
      lastSyncError: null,
    });
    const { container } = render(<SyncOutcomeNotice notice={notice} onRetry={() => {}} />);
    expect(screen.queryByTestId('sync-outcome-notice')).toBeNull();
    expect(container.textContent).toBe('');
    expect(container.textContent || '').not.toMatch(INTERNAL_WORDING);
  });

  it('进度面板在 idle 态同样不渲染（T-239 行为不变）', () => {
    render(<SyncProgressPanel progress={idleProgress()} isRunning={false} lastSyncError={null} progressUpdatedAt={null} />);
    expect(screen.queryByTestId('sync-progress-panel')).toBeNull();
    expect(screen.queryByTestId('sync-progress-error')).toBeNull();
  });
});

describe('T-241 b) 本轮发起过、completed=0、已停下 ⇒ 「这次同步没有推进」（中性）', () => {
  it('判据返回 not-advanced，文案是人话 + 可重试', () => {
    const notice = judgeSyncNotice({
      isRunning: false,
      progress: idleProgress(),
      requestedThisRound: true,
      lastSyncError: null,
    });
    expect(notice.kind).toBe('not-advanced');
    expect(notice.text).toBe(SYNC_NOT_ADVANCED);
    expect(notice.text).toContain('没有推进');
    expect(notice.text).toContain('重试');
    expect(notice.text).not.toMatch(INTERNAL_WORDING);
    expect(notice.text).not.toContain('失败');
  });

  it('渲染出带重试按钮的黄条', () => {
    const onRetry = vi.fn();
    const notice = judgeSyncNotice({
      isRunning: false,
      progress: idleProgress(),
      requestedThisRound: true,
      lastSyncError: null,
    });
    render(<SyncOutcomeNotice notice={notice} onRetry={onRetry} />);
    const bar = screen.getByTestId('sync-outcome-notice');
    expect(bar.textContent).toContain('这次同步没有推进');
    expect(bar.textContent).not.toMatch(INTERNAL_WORDING);
    screen.getByTestId('sync-outcome-retry').click();
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('真推进过（completed>0）就不报"没有推进"', () => {
    const notice = judgeSyncNotice({
      isRunning: false,
      progress: idleProgress({ total: 74, completed: 12, success: 12, phase: 'syncing' }),
      requestedThisRound: true,
      lastSyncError: null,
    });
    expect(notice.kind).toBe('none');
  });

  it('正在跑的时候黄条闭嘴（进度面板负责说）', () => {
    const notice = judgeSyncNotice({
      isRunning: true,
      progress: idleProgress({ total: 74, phase: 'syncing' }),
      requestedThisRound: true,
      lastSyncError: null,
    });
    expect(notice.kind).toBe('none');
  });
});

describe('T-241 c) last_sync_error 非空 ⇒ 真实失败的中性文案', () => {
  it('判据返回 failed，用 T-234 的中性人话，不回显后端原文', () => {
    const notice = judgeSyncNotice({
      isRunning: false,
      progress: idleProgress(),
      requestedThisRound: true,
      lastSyncError: 'HTTP 500: Internal Server Error at /ranking/sync/now',
    });
    expect(notice.kind).toBe('failed');
    expect(notice.text).toBe(SYNC_LAST_FAILED);
    expect(notice.text).not.toContain('500');
    expect(notice.text).not.toContain('/ranking');
    expect(notice.text).not.toMatch(INTERNAL_WORDING);
  });

  it('进度面板显示失败那一行，且不含"没有回报任何分类计数"这类内部说法', () => {
    render(
      <SyncProgressPanel
        progress={idleProgress()}
        isRunning={false}
        lastSyncError={'HTTP 500: Internal Server Error at /ranking/sync/now'}
        progressUpdatedAt={null}
      />,
    );
    const err = screen.getByTestId('sync-progress-error');
    expect(err.textContent).toContain('上次同步没成功');
    expect(err.textContent || '').not.toMatch(INTERNAL_WORDING);
  });
});

describe('T-241 d) 前端不再拿 /sync/now 的三个硬编码 0 当判据', () => {
  const filesUnder = (dir: string): string[] => {
    const abs = path.join(SRC, dir);
    if (!fs.existsSync(abs)) return [];
    return fs.readdirSync(abs, { withFileTypes: true })
      .filter((e) => e.isFile() && /\.(ts|tsx)$/.test(e.name))
      .map((e) => path.join(abs, e.name));
  };

  const rankingFiles = filesUnder('components/ranking');
  const marketFiles = filesUnder('views/market');

  it('样板不是空扫：确实扫到了同步相关源文件', () => {
    expect(rankingFiles.length).toBeGreaterThan(5);
    expect(marketFiles.some((p) => p.endsWith('MarketRadar.tsx'))).toBe(true);
  });

  /** 注释里提到这些字段名不算"读取"；只有真读代码才算 */
  const stripComments = (code: string) => code
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/(^|[^:])\/\/.*$/gm, '$1');

  it.each([...rankingFiles, ...marketFiles])('%s 不读取 totalCategories/successCount/failCount', (file) => {
    const code = stripComments(fs.readFileSync(file, 'utf8'));
    // 这三个名字是 /sync/now 响应里硬编码 0 的字段，只在"读属性"时才是判据风险
    expect(code).not.toMatch(/\btotalCategories\b/);
    expect(code).not.toMatch(/\.\s*successCount\b/);
    expect(code).not.toMatch(/\.\s*failCount\b/);
  });

  it('判据只用 progress.completed 与 last_sync_error 这两样事实', () => {
    const model = fs.readFileSync(path.join(SRC, 'components/ranking/syncProgressModel.ts'), 'utf8');
    const start = model.indexOf('export function judgeSyncNotice');
    expect(start).toBeGreaterThan(0);
    const body = model.slice(start, model.indexOf('/** 「下次同步」'));
    expect(body).toContain('input.progress?.completed');
    expect(body).toContain('lastSyncError');
    expect(body).not.toMatch(/totalCategories|successCount|failCount/);
  });
});

describe('T-241 f) 判据不许回退成 phase !== "done"', () => {
  const radar = fs.readFileSync(path.join(SRC, 'views/market/MarketRadar.tsx'), 'utf8');

  it('MarketRadar 用 judgeSyncNotice 判黄条，自己不做 phase 比较', () => {
    expect(radar).toContain('judgeSyncNotice(');
    expect(radar).toContain('<SyncOutcomeNotice');
    expect(radar).not.toMatch(/phase\s*!==\s*'done'/);
    expect(radar).not.toMatch(/phase\s*!==\s*"done"/);
  });

  it('黄条的旧内部文案已从市场/榜单相关源码里清掉', () => {
    const suspects = [
      ...fs.readdirSync(path.join(SRC, 'components/ranking'), { withFileTypes: true })
        .filter((e) => e.isFile() && /\.(ts|tsx)$/.test(e.name))
        .map((e) => path.join(SRC, 'components/ranking', e.name)),
      path.join(SRC, 'views/market/MarketRadar.tsx'),
      path.join(SRC, 'design-system/copy/plainCopy.ts'),
    ];
    for (const file of suspects) {
      const code = fs.readFileSync(file, 'utf8');
      expect(code, file).not.toContain('没有回报任何分类计数');
      expect(code, file).not.toContain('同步未正常结束');
    }
  });
});
