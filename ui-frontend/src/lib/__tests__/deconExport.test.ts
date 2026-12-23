/**
 * deconExport 回归：拆书详情导出的块构建 + 三格式渲染
 *
 * 锁三件事：
 * 1. 四大节（商业拆解/开篇精拆/逐段章纲/知识资产）都在导出里——详情抽屉改字段时不能静默丢节；
 * 2. txt 不留 markdown 记号（纯文本打开就得是纯文本），md 有标题层级；
 * 3. html 是完整文档且正文转义（拆书文本常见「<5 章」式比较符，不转义会截断标签）。
 */
import { describe, expect, it } from 'vitest';
import { buildDeconExportBlocks, buildDeconExportBundle, renderDeconDoc } from '../deconExport';

const cov = {
  chars: 25000,
  report: {
    genre_track: '末世求生+系统解析流',
    one_line_story: '主角靠解析能力看破生死选项真相',
    emotion_value: '掌控命运的确定性',
    golden_finger: {
      name: '解析',
      debut: '第1章',
      mechanism: '任务触发',
      cost_limit: '每日三次',
      upgrade_path: '暂未明确',
      serves_plot: '制造打脸爽点',
    },
    characters: [{ role: '主角', name: '林羽', surface: '冷静利己', actual: '操盘手', function: '叙事核心' }],
    cool_point_formula: {
      types: ['信息差碾压', '反套路'],
      trigger_pattern: '看破必死选项',
      interval: '约每 2 章',
    },
    pacing_summary: '爽点前置',
    author_style: { signature: ['信息差'], humor_pattern: '冷幽默' },
    reusable_techniques: [{ dimension: '开篇', label: '黄金五章', description: '第一章给出必死选项' }],
  },
  opening: {
    opening_summary: '开篇即生死抉择',
    chapters: [
      {
        chapter_no: 1,
        title: '觉醒',
        hook_type: '悬念式',
        core_goal: '建立金手指',
        conflict: '生死抉择',
        ending_hook: '选择 B',
      },
    ],
  },
  pacing: {
    avg_cool_interval: 2,
    chapters_found: 10,
    cool_point_chapters: [1, 3],
    top_emotions: [['爽', 5]],
  },
  outline_segments: [
    {
      index: 1,
      chapter: '第1-10章',
      segment_summary: '开局觉醒',
      chapters: [
        {
          chapter_no: 1,
          title: '觉醒',
          summary: '主角觉醒解析能力',
          goal: '建立金手指',
          emotion_points: [
            { plot: '看破陷阱', emotion: '爽', reader_reaction: '痛快', technique: '信息差' },
          ],
          hook: '选择 B',
          cool_desc: '看破必死选项',
          hook_mechanism: '代价可见',
          techniques: [{ name: '必死选项', how: '给主角两条路', reuse: '可直接套用' }],
        },
      ],
    },
  ],
  entities: [{ name: '林羽', kind: '角色', mentions: 30, first_segment: 1, note: '主角' }],
  relations: [{ from: '林羽', type: '队友', to: '沈琉璃', description: '试探' }],
  foreshadows: [
    { title: '红衣女鬼', setup: '开局埋下', setup_chapter: 1, status: '推进中', payoff: '', payoff_chapter: null },
  ],
  character_timelines: {
    林羽: [
      { chapter: 1, emotion_intensity: 60 },
      { chapter: 5, emotion_intensity: 90, climax_level: '大高潮' },
    ],
  },
  event_cards: [
    {
      stage: '开局',
      scale: '大事件',
      title: '首次副本',
      storyline: '进入副本求生',
      highlights: ['看破必死选项'],
      hooks: ['选择 B'],
      tags: ['信息差'],
    },
  ],
  world_building: [
    {
      rule_name: '解析需代价',
      is_core_law: true,
      first_chapter: 1,
      descriptions: [{ chapter_no: 1, description: '每日三次解析机会' }],
      conflict_seed: '资源争夺',
    },
  ],
  factions_analysis: [
    {
      name: '求生小队',
      nature: '组织',
      mentions: 12,
      power_level: '中',
      stances: [{ chapter_no: 3, stance: '敌对' }],
      conflicts: [{ chapter_no: 3, conflict: '面包归属' }],
    },
  ],
  weird_plots: [{ chapter_no: 2, type: '猎奇设定', plot: '红衣女鬼守在门口' }],
  text_samples: [{ scene: '开篇', chapter_no: 1, text: '他看清了 <5 章> 之后的选项', score: 3 }],
  style_stats: {
    chars: 25000,
    avg_sentence_len: 14,
    median_sentence_len: 12,
    sentence_len_p90: 40,
    dialogue_char_ratio: 0.35,
    avg_paragraph_len: 60,
    exclamation_ratio: 0.05,
    question_ratio: 0.02,
  },
};

const build = (extra: Partial<Parameters<typeof buildDeconExportBlocks>[0]> = {}) =>
  buildDeconExportBlocks({ title: '末世选择', summaryParts: ['2.5 万字', '入库 10 章'], cov, ...extra });

describe('buildDeconExportBlocks', () => {
  it('四大节齐全，且与详情抽屉同源的字段都进了文档', () => {
    const texts = build()
      .filter((b) => b.type === 'h2' || b.type === 'h3')
      .map((b) => (b as { text: string }).text);
    expect(texts).toContain('① 全书商业拆解');
    expect(texts).toContain('② 开篇精拆（黄金前五章）');
    expect(texts.some((t) => t.startsWith('③ 逐段章纲'))).toBe(true);
    expect(texts).toContain('④ 知识资产');
    expect(texts).toContain('金手指逻辑卡 · 解析');
    expect(texts).toContain('伏笔台账（1 条）');

    const all = JSON.stringify(build());
    expect(all).toContain('题材赛道');
    expect(all).toContain('看破必死选项'); // 爽点公式类型
    expect(all).toContain('红衣女鬼守在门口'); // 恶趣味台账
    expect(all).toContain('解析需代价'); // 世界观体系
  });

  it('人设卡/章纲不截断：导出没有版面限制，抽屉截断的部分要全量带出', () => {
    const manyChars = {
      ...cov,
      report: { ...cov.report, characters: Array.from({ length: 12 }, (_, i) => ({ role: '配角', name: `角色${i}` })) },
    };
    const blocks = buildDeconExportBlocks({ title: 'X', cov: manyChars });
    const charLines = blocks.filter((b) => b.type === 'li' && b.text.includes('配角·'));
    expect(charLines).toHaveLength(12); // 详情抽屉只显示前 8 个
  });

  it('过程日志默认不进导出，勾选后作为附录', () => {
    const logs = ['下载正文 10/10 章', 'AI 深度分析中…'];
    const plain = build({ logs });
    expect(JSON.stringify(plain)).not.toContain('下载正文 10/10 章');
    const withLogs = build({ logs, includeLogs: true });
    expect(JSON.stringify(withLogs)).toContain('附：拆书过程日志');
    expect(JSON.stringify(withLogs)).toContain('下载正文 10/10 章');
  });

  it('旧版拆书结果（无 v3 成果、无知识资产）给出降级说明而不是空文档', () => {
    const blocks = buildDeconExportBlocks({
      title: '旧书',
      cov: { report: {}, opening: {}, pacing: {}, outline_segments: [] },
      genes: { trope_tags: [{ dimension: '开篇', label: '老手法' }] },
    });
    expect(JSON.stringify(blocks)).toContain('旧版拆书结果');
    expect(blocks.some((b) => b.type === 'h2')).toBe(false);
  });
});

describe('renderDeconDoc', () => {
  it('md：一级/二级标题有 # 层级，键值行是列表项', () => {
    const md = renderDeconDoc(build(), 'md');
    expect(md.startsWith('# 《末世选择》拆书详情')).toBe(true);
    expect(md).toContain('## ① 全书商业拆解');
    expect(md).toContain('**题材赛道**：');
    expect(md).toContain('**爽点类型**：信息差碾压、反套路'); // 爽点类型 tags
    expect(md.endsWith('\n')).toBe(true);
  });

  it('txt：不残留 markdown 记号，章节小标题用【】分层', () => {
    const txt = renderDeconDoc(build(), 'txt');
    expect(txt).not.toMatch(/^#{1,6} /m);
    expect(txt).not.toContain('**题材赛道**');
    expect(txt).toContain('【金手指逻辑卡 · 解析】');
    expect(txt).toContain('题材赛道：末世求生+系统解析流');
    expect(txt).toContain('='.repeat(46)); // 一级标题下划线
    expect(txt).toContain('· 看破陷阱〔爽〕痛快'); // 情绪点压平成清单行
  });

  it('html：完整文档 + 正文转义（比较符不截断标签）', () => {
    const html = renderDeconDoc(build(), 'html');
    expect(html.startsWith('<!DOCTYPE html>')).toBe(true);
    expect(html).toContain('<meta charset="utf-8">');
    expect(html).toContain('<h1>《末世选择》拆书详情</h1>');
    expect(html).toContain('<h2>① 全书商业拆解</h2>');
    expect(html).toContain('&lt;5 章&gt;');
    expect(html).not.toContain('<5 章>');
    expect(html.trimEnd().endsWith('</html>')).toBe(true);
  });

  it('三格式共享同一份块：任一格式丢了节都是构建侧的锅', () => {
    const blocks = build();
    for (const fmt of ['txt', 'md', 'html'] as const) {
      const out = renderDeconDoc(blocks, fmt);
      expect(out).toContain('① 全书商业拆解');
      expect(out).toContain('④ 知识资产');
      expect(out.length).toBeGreaterThan(500);
    }
  });
});

describe('buildDeconExportBundle 拆书包（合同4.23）', () => {
  it('索引范围清单+分离文件+150章一卷+番外单列', () => {
    const chapters = Array.from({ length: 320 }, (_, i) => ({
      chapter_no: i + 1, title: `章${i + 1}`, summary: `剧情${i + 1}`,
    }));
    chapters.push({ chapter_no: 321, title: '番外一', summary: '番外剧情' } as never);
    const big = {
      ...cov,
      opening: { opening_summary: '开篇', chapters: [1, 2, 3, 4, 5].map((n) => ({
        chapter_no: n, title: `开${n}`, core_goal: `目标${n}` })) },
      outline_segments: [{ index: 1, chapter: '全', chapters }],
      degraded: ['抽样模式仅覆盖部分'],
    };
    const files = buildDeconExportBundle({ title: '末世选择', cov: big }, 'md');
    const names = files.map((f) => f.filename);
    expect(names[0]).toBe('00_索引与范围清单.md');
    expect(names).toContain('01_总报告.md');
    expect(names).toContain('02_黄金三章.md');
    expect(names).toContain('03_剧情节奏.md');
    expect(names).toContain('04_人物设定.md');
    expect(names).toContain('05_文风.md');
    expect(names).toContain('章纲_第01卷_第1-150章.md');
    expect(names).toContain('章纲_第02卷_第151-300章.md');
    expect(names).toContain('章纲_第03卷_第301-450章.md');
    expect(names).toContain('章纲_番外.md');
    const index = files[0].content;
    expect(index).toContain('不包含');
    expect(index).toContain('源书全文');
    expect(index).toContain('抽样模式仅覆盖部分');
    const golden = files.find((f) => f.filename.startsWith('02_'))!.content;
    expect(golden).toContain('目标3');
    expect(golden).not.toContain('目标4');
    const vol2 = files.find((f) => f.filename.includes('第02卷'))!.content;
    expect(vol2).toContain('剧情151');
    expect(vol2).not.toContain('剧情150\n');
    expect(files.find((f) => f.filename === '章纲_番外.md')!.content).toContain('番外剧情');
  });
});
