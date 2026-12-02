import { describe, it, expect } from 'vitest';
import {
  getPageRecommendationPool,
  shufflePick,
  RECOMMENDATION_DISPLAY_COUNT,
} from '../GlobalAIAssistant.types';

describe('GlobalAIAssistant - 页面感知推荐内容测试', () => {
  it('1. 内置浏览器页面 (/browser/:tabId 或 activeTabKind=browser) 返回网页考据、设定提取与总结', () => {
    // 纯路径（新标签页状态）
    const poolPath = getPageRecommendationPool('/browser/tab-1785351239165');
    const poolTab = getPageRecommendationPool('/', 'browser');

    expect(poolPath.length).toBeGreaterThanOrEqual(RECOMMENDATION_DISPLAY_COUNT);
    expect(poolTab.length).toBeGreaterThanOrEqual(RECOMMENDATION_DISPLAY_COUNT);

    const labels = poolPath.map((r) => r.label);
    expect(labels).toContain('搜索同题材爆款竞品');
    expect(labels).toContain('背景资料考据检索指引');

    // 动态网页上下文
    const poolLive = getPageRecommendationPool({
      pathname: '/browser/tab-1785351239165',
      browser: { title: '明代锦衣卫官制考', url: 'https://baike.baidu.com/item/1' },
    });
    const liveLabels = poolLive.map((r) => r.label);
    expect(liveLabels).toContain('提炼《明代锦衣卫官制考》设定');
    expect(liveLabels).toContain('基于本页构思情节转折');
  });

  it('2. 小说孵化页面 (/incubate 或 activeTabKind=project) 返回立项与设定推荐', () => {
    const poolPath = getPageRecommendationPool('/incubate/ip_99/workspace');
    const poolEntry = getPageRecommendationPool('/incubate');
    const poolTab = getPageRecommendationPool('/', 'project');

    expect(poolPath.length).toBeGreaterThanOrEqual(RECOMMENDATION_DISPLAY_COUNT);
    expect(poolEntry.length).toBeGreaterThanOrEqual(RECOMMENDATION_DISPLAY_COUNT);
    expect(poolTab.length).toBeGreaterThanOrEqual(RECOMMENDATION_DISPLAY_COUNT);

    const labels = poolPath.map((r) => r.label);
    expect(labels).toContain('构思差异化核心看点');
    expect(labels).toContain('设计主线大纲前十万字冲突');

    // 动态孵化上下文（金手指阶段）
    const poolGold = getPageRecommendationPool({
      pathname: '/incubate/ip_99/workspace',
      incubation: { blueprintTitle: '万古第一仙', stage: 'gold_finger' },
    });
    const goldLabels = poolGold.map((r) => r.label);
    expect(goldLabels).toContain('为《万古第一仙》设计金手指');
    expect(goldLabels).toContain('权衡金手指限制与代价');
  });

  it('3. 学习引擎页面 (/learning 或 /ai/learning) 返回范文拆解与方法卡提炼', () => {
    const pool = getPageRecommendationPool('/learning');
    const poolOld = getPageRecommendationPool('/ai/learning');

    expect(pool.length).toBeGreaterThanOrEqual(RECOMMENDATION_DISPLAY_COUNT);
    expect(poolOld.length).toBeGreaterThanOrEqual(RECOMMENDATION_DISPLAY_COUNT);

    const labels = pool.map((r) => r.label);
    expect(labels).toContain('拆解范文前三章节奏');
    expect(labels).toContain('爽点与节奏心电图');
    expect(labels).toContain('提炼可复用方法卡');
  });

  it('4. 梗库页面 (/meme3 或 /trope-library) 返回梗库检索与反套路创意', () => {
    const poolV3 = getPageRecommendationPool('/meme3/workshop');
    const poolOld = getPageRecommendationPool('/trope-library');

    expect(poolV3.length).toBeGreaterThanOrEqual(RECOMMENDATION_DISPLAY_COUNT);
    expect(poolOld.length).toBeGreaterThanOrEqual(RECOMMENDATION_DISPLAY_COUNT);

    const labels = poolV3.map((r) => r.label);
    expect(labels).toContain('梗库智能搜索');
    expect(labels).toContain('反套路设计');
    expect(labels).toContain('梗变异推导');
  });

  it('5. 灵感暂存箱 (/inspirations) 返回灵感串联与推演', () => {
    const pool = getPageRecommendationPool('/inspirations');
    expect(pool.length).toBeGreaterThanOrEqual(RECOMMENDATION_DISPLAY_COUNT);

    const labels = pool.map((r) => r.label);
    expect(labels).toContain('碎片灵感串联');
    expect(labels).toContain('核心灵感深度推演');
  });

  it('6. 融合工作台 (/fusion 或 activeTabKind=session) 返回跨题材融合与概念试写', () => {
    const pool = getPageRecommendationPool('/fusion/fs_1');
    const poolTab = getPageRecommendationPool('/', 'session');

    expect(pool.length).toBeGreaterThanOrEqual(RECOMMENDATION_DISPLAY_COUNT);
    expect(poolTab.length).toBeGreaterThanOrEqual(RECOMMENDATION_DISPLAY_COUNT);

    const labels = pool.map((r) => r.label);
    expect(labels).toContain('跨题材元素杂交');
    expect(labels).toContain('生成融合概念试写');
  });

  it('7. 漫剧工坊 (/creative/drama) 返回分镜与3秒抓手设计', () => {
    const pool = getPageRecommendationPool('/creative/drama/dp_1');
    expect(pool.length).toBeGreaterThanOrEqual(RECOMMENDATION_DISPLAY_COUNT);

    const labels = pool.map((r) => r.label);
    expect(labels).toContain('文本转分镜脚本');
    expect(labels).toContain('3秒黄金开篇抓手');
  });

  it('9. 章节编辑器 (/chapters/:id 或 activeTabKind=novel) 返回续写与审计', () => {
    const pool = getPageRecommendationPool('/chapters/ch_1');
    const poolTab = getPageRecommendationPool('/', 'novel');

    expect(pool.length).toBeGreaterThanOrEqual(RECOMMENDATION_DISPLAY_COUNT);
    expect(poolTab.length).toBeGreaterThanOrEqual(RECOMMENDATION_DISPLAY_COUNT);

    const labels = pool.map((r) => r.label);
    expect(labels).toContain('续写《当前章节》后文');
    expect(labels).toContain('检查《当前章节》战力与逻辑');

    // 动态章节上下文（含末尾对话）
    const poolLive = getPageRecommendationPool({
      pathname: '/chapters/ch_1',
      chapter: {
        novelTitle: '仙道求索',
        chapterTitle: '第1章 宗门剧变',
        contentSnippet: '陈玄冷笑一声：“就凭你们几个，也配染指此物？”',
      },
    });
    const liveLabels = poolLive.map((r) => r.label);
    expect(liveLabels).toContain('强化角色对话潜台词');
    expect(liveLabels).toContain('续写《宗门剧变》后文');
  });

  it('10. 扫榜与排行榜 (/market, /ranking) 返回市场洞察与竞品拆解', () => {
    const poolMarket = getPageRecommendationPool('/market');
    const poolRanking = getPageRecommendationPool('/ranking');

    expect(poolMarket.some((r) => r.label === '榜单趋势解读')).toBe(true);
    expect(poolRanking.some((r) => r.label === '头部作品拆解')).toBe(true);
  });

  it('11. 书架与作品管理 (/) 返回作品数据与创作计划', () => {
    const pool = getPageRecommendationPool('/');
    expect(pool.some((r) => r.label === '分析作品数据')).toBe(true);
  });

  it('12. 兜底页面返回通用创作助手，且 shufflePick 正常工作无重复', () => {
    const pool = getPageRecommendationPool('/unknown-path-999');
    expect(pool.length).toBeGreaterThanOrEqual(RECOMMENDATION_DISPLAY_COUNT);

    const picked = shufflePick(pool, RECOMMENDATION_DISPLAY_COUNT);
    expect(picked).toHaveLength(RECOMMENDATION_DISPLAY_COUNT);

    // 抽取的元素在同一屏内不应有重复 label
    const labels = picked.map((p) => p.label);
    const uniqueLabels = new Set(labels);
    expect(uniqueLabels.size).toBe(picked.length);
  });
});
