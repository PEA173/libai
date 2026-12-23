import { describe, expect, it } from 'vitest';
import { collectRecommendBasis, parseSchemeBasis } from '../tagRecommendBasis';

const projectWithCards = {
  ai_content: {
    fusion_session_id: 'sess1',
    source_cards: [
      {
        type: 'ranking',
        book_title: '十日终焉',
        category: '悬疑脑洞',
        tags: ['智斗', '规则怪谈'],
      },
      {
        type: 'book_analysis',
        book_title: '十日终焉',
        coverage: {
          report: {
            genre_track: '规则怪谈智斗',
            one_line_story: '主角在轮回中靠推理破局',
            reusable_techniques: [{ label: '信息差反转' }],
            golden_finger: { name: '回响' },
          },
        },
      },
      {
        type: 'ai_ideation',
        title: '废土词条合成',
        content: '捡残骸合成词条，越捡越强，代价是记忆磨损。',
      },
    ],
  },
};

describe('collectRecommendBasis', () => {
  it('选书后依据含书名/分类/标签/基因与选题方向，prompt 要求逐项标注', () => {
    const basis = collectRecommendBasis(projectWithCards, {
      assets: [
        { source_work_title: '残骸词条合成', content: '第一章正文原文不应出现' },
        { source_work_title: '十日终焉', content: '正文' },
      ],
      decisions: [{ verdict: 'adopt', chosen: '金手指用词条合成', topic: '金手指' }],
      picked_title: '残骸词条合成器',
    });
    expect(basis.hasBasis).toBe(true);
    expect(basis.books.map((b) => b.title)).toEqual(['十日终焉', '残骸词条合成']);
    expect(basis.summary).toContain('《十日终焉》');
    expect(basis.summary).toContain('《残骸词条合成》');
    expect(basis.promptText).toContain('分类：悬疑脑洞');
    expect(basis.promptText).toContain('标签：智斗、规则怪谈');
    expect(basis.promptText).toContain('金手指：回响');
    expect(basis.promptText).toContain('选题方向「废土词条合成」');
    expect(basis.promptText).toContain('熔炼已拍板：金手指用词条合成');
    expect(basis.promptText).toContain('"basis"');
    // 源书章节正文绝不带入
    expect(basis.promptText).not.toContain('第一章正文原文不应出现');
  });

  it('没选书没选题时明示仅按分类推荐，不假装结合', () => {
    const basis = collectRecommendBasis({ ai_content: { source_cards: [] } }, null);
    expect(basis.hasBasis).toBe(false);
    expect(basis.summary).toContain('仅按频道/分类推荐');
    expect(basis.summary).toContain('推荐更准');
    expect(basis.promptText).toContain('不许编造参考书来源');
  });

  it('只有熔炼会话书名也算依据', () => {
    const basis = collectRecommendBasis(
      { ai_content: {} },
      { assets: [{ source_work_title: '某源书' }] },
    );
    expect(basis.hasBasis).toBe(true);
    expect(basis.promptText).toContain('百书熔炼已选源书，仅有书名');
  });
});

describe('parseSchemeBasis', () => {
  it('数组/字符串归一化并截断', () => {
    expect(parseSchemeBasis(['词条合成 ← 《残骸词条合成》金手指基因', '  '])).toEqual([
      '词条合成 ← 《残骸词条合成》金手指基因',
    ]);
    expect(parseSchemeBasis('智斗 ← 《十日终焉》；囤物资 ← 分类通用')).toEqual([
      '智斗 ← 《十日终焉》',
      '囤物资 ← 分类通用',
    ]);
    expect(parseSchemeBasis(undefined)).toEqual([]);
  });
});
