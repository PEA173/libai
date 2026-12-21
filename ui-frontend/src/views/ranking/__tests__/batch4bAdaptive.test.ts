/** @vitest-environment jsdom */
/** 批4B 自适应+重复（扫榜/书架/编辑器/阅读器域）：持久化真值 + 重复入口已删。 */
import { describe, it, expect, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import {
  loadDeconstructDepthKey,
  saveDeconstructDepthKey,
  DEFAULT_DECONSTRUCT_DEPTH_KEY,
} from '../../../constants/deconstructDepth';

const SRC = resolve(__dirname, '../../..');
const read = (rel: string) => readFileSync(resolve(SRC, rel), 'utf-8');

describe('批4B 拆书深度共享持久化', () => {
  beforeEach(() => localStorage.clear());
  it('无记录回退默认档，保存后两页读同一份', () => {
    expect(loadDeconstructDepthKey()).toBe(DEFAULT_DECONSTRUCT_DEPTH_KEY);
    saveDeconstructDepthKey('std');
    expect(loadDeconstructDepthKey()).toBe('std');
  });
  it('非法值不落库、读回默认档', () => {
    saveDeconstructDepthKey('bogus');
    expect(loadDeconstructDepthKey()).toBe(DEFAULT_DECONSTRUCT_DEPTH_KEY);
    localStorage.setItem('libai_deconstruct_depth', 'bogus');
    expect(loadDeconstructDepthKey()).toBe(DEFAULT_DECONSTRUCT_DEPTH_KEY);
  });
  it('排行榜与 AI 扫榜都接共享持久化', () => {
    expect(read('views/ranking/Ranking.tsx')).toContain('loadDeconstructDepthKey()');
    expect(read('views/market/MarketRadar.tsx')).toContain('loadDeconstructDepthKey()');
  });
});

describe('批4B 自适应接线', () => {
  it('排行榜过期自动同步且 fetch_failed 不自动重试', () => {
    const s = read('views/ranking/Ranking.tsx');
    expect(s).toContain("data.stale_reason === 'stale_snapshot'");
    expect(s).toContain('autoSyncTriedRef');
    // fetch_failed 只进过期横幅文案（质量环 P0-3），不进自动同步条件
    const autoSyncStart = s.indexOf('!forceRefresh && data.stale === true');
    const autoSyncBlock = s.slice(autoSyncStart, s.indexOf('triggerLiveSync(selectedPlatformId)', autoSyncStart));
    expect(autoSyncBlock).not.toContain('fetch_failed');
  });
  it('跨平台样本不足自动同步所需平台', () => {
    const s = read('views/ranking/CrossPlatformIPModal.tsx');
    expect(s).toContain('triggerLiveSync');
    expect(s).toContain('正在自动同步');
  });
  it('书架频道/排序持久化、导出偏好持久化、补齐自动轮询', () => {
    expect(read('views/bookshelf/Bookshelf.tsx')).toContain('libai_bookshelf_sort');
    expect(read('views/editor/ExportModal.tsx')).toContain('libai_export_prefs');
    const d = read('views/bookshelf/DownloadedNovelDrawer.tsx');
    expect(d).toContain('retryPollRef');
    expect(d).not.toContain('完成后可点击"刷新报告"');
  });
});

describe('批4B 重复入口已删', () => {
  it('排行榜更多菜单不再重复 /market 入口', () => {
    expect(read('views/ranking/Ranking.tsx')).not.toContain('题材与全网趋势 →');
  });
  it('书架网格不再有虚线新建卡（页头主按钮保留）', () => {
    const s = read('views/bookshelf/Bookshelf.tsx');
    expect(s).not.toContain('1.5px dashed');
    expect(s).toContain('新建作品');
  });
  it('快照界面明示自动留版、不再说沉淀', () => {
    const s = read('views/editor/ChapterSnapshotDrawer.tsx');
    expect(s).toContain('保存时已自动留版本');
    expect(s).not.toContain('沉淀');
  });
});
