// ui-frontend/src/utils/__tests__/incubationCheck.test.ts
import { describe, it, expect } from 'vitest';
import { checkIncubationCompleteness } from '@/utils/incubationCheck';
import { createEmptyBlueprint, type IncubationProject } from '@/types/incubation';

function baseProject(): IncubationProject {
  return {
    project_id: 'ip_test',
    project_name: '黑暗西游',
    status: 'in_progress',
    incubation_step: 1,
    current_step: 'workspace',
    source_selection_status: 'confirmed',
    selected_sources: ['inspiration'],
    source_processing_status: {},
    stage_progress: {},
    current_stage: 'complete',
    stage_contents: {
      world: {
        fields: {
          cognition: '黑暗神话宇宙',
          core_variable: '香火与业力可交易',
          iron_rules: '天道守恒\n生死有定\n因果必偿',
          three_layers: '核心层：天道运行',
        },
      },
      gold_finger: {
        fields: {
          external_form: '业火金瞳',
          mechanism: '焚烧业力换取力量',
          inner_core: '信息差',
          protagonist_fit: '与主角复仇欲绑定',
        },
      },
      characters: {
        fields: {
          protagonist: '大圣：身份/起点/核心性格/核心目标',
          growth_path: '从暴戾走向守序',
        },
      },
      outline: {
        fields: {
          starting_point: '大圣归来',
          core_conflict: '天道与自由',
          main_goal: '推翻天庭',
          development_stages: '开局→崛起→决战',
          final_direction: '重建新秩序',
        },
      },
    },
    blueprint: {
      ...createEmptyBlueprint(),
      channel: 'male',
      category: '黑暗修仙',
      title: '黑暗西游',
      intro: '大圣归来，却见世界堕入黑暗。',
    },
    ai_content: {},
    ai_versions: {},
    user_versions: {},
    last_saved_at: null,
    linked_novel_id: null,
    archived: false,
    created_at: '',
    updated_at: '',
  };
}

describe('checkIncubationCompleteness 孵化完成质量门（完成判定规则 v1.0）', () => {
  it('七大模块齐备 → 通过且无阻断', () => {
    const report = checkIncubationCompleteness(baseProject());
    expect(report.passed).toBe(true);
    expect(report.blocking).toHaveLength(0);
    expect(report.summary.every((m) => m.ok)).toBe(true);
  });

  it('核心流派/关键标签为空不阻断（合法留白）', () => {
    const p = baseProject();
    p.blueprint.core_genres = [];
    p.blueprint.key_tags = [];
    expect(checkIncubationCompleteness(p).passed).toBe(true);
  });

  it('未选频道 → 阻断并定位到分类与标签', () => {
    const p = baseProject();
    p.blueprint.channel = '';
    const report = checkIncubationCompleteness(p);
    expect(report.passed).toBe(false);
    expect(report.blocking.some((b) => b.stage === 'category')).toBe(true);
  });

  it('书名缺失 → 阻断', () => {
    const p = baseProject();
    p.blueprint.title = '';
    const report = checkIncubationCompleteness(p);
    expect(report.blocking.some((b) => b.stage === 'title')).toBe(true);
  });

  it('简介缺失 → 阻断（合并模块定位到书名与简介阶段）', () => {
    const p = baseProject();
    p.blueprint.intro = '';
    const report = checkIncubationCompleteness(p);
    expect(report.blocking.some((b) => b.stage === 'title')).toBe(true);
    expect(report.blocking.every((b) => b.module !== '作品简介')).toBe(true);
  });

  it('世界观铁则以「暂无」绕过 → 阻断', () => {
    const p = baseProject();
    p.stage_contents.world!.fields!.iron_rules = '暂无';
    const report = checkIncubationCompleteness(p);
    expect(report.blocking.some((b) => b.stage === 'world')).toBe(true);
  });

  it('铁则不足 3 条 → 建议不阻断', () => {
    const p = baseProject();
    p.stage_contents.world!.fields!.iron_rules = '天道守恒';
    const report = checkIncubationCompleteness(p);
    expect(report.passed).toBe(true);
    expect(report.suggestions.some((s) => /铁则仅 1 条/.test(s.message))).toBe(true);
  });

  it('金手指全空 → 阻断（无传统金手指也须说明优势来源）', () => {
    const p = baseProject();
    delete p.stage_contents.gold_finger!.fields!.external_form;
    delete p.stage_contents.gold_finger!.fields!.mechanism;
    delete p.stage_contents.gold_finger!.fields!.inner_core;
    delete p.stage_contents.gold_finger!.fields!.protagonist_fit;
    const report = checkIncubationCompleteness(p);
    expect(report.blocking.some((b) => b.stage === 'gold_finger')).toBe(true);
  });

  it('核心人设缺成长路线 → 阻断', () => {
    const p = baseProject();
    delete p.stage_contents.characters!.fields!.growth_path;
    const report = checkIncubationCompleteness(p);
    expect(report.blocking.some((b) => b.stage === 'characters')).toBe(true);
  });

  it('大纲缺结局方向 → 阻断', () => {
    const p = baseProject();
    delete p.stage_contents.outline!.fields!.final_direction;
    const report = checkIncubationCompleteness(p);
    expect(report.blocking.some((b) => b.stage === 'outline')).toBe(true);
  });
});

describe('短篇导语硬拦（A1）', () => {
  const lead = (text: string) => {
    const p = baseProject();
    p.blueprint.story_length = 'short';
    p.blueprint.category = '悬疑反转';
    p.blueprint.title = '我死后他疯了';
    p.blueprint.lead = text;
    p.blueprint.intro = text;
    p.stage_contents.characters!.fields!.antagonist = '前夫与婆婆';
    return checkIncubationCompleteness(p);
  };
  const okLead = '我睁开眼时，丈夫正把我的遗照挂上墙。我攥着手机里没发出的求救短信，听见他对警察说我早就疯了。门外忽然有人敲门，声音和我一模一样，她说：开门，我才是这家的女主人。那一刻我才明白，他们要埋掉的不只是我这个人，还有我活着的全部证据。';
  it('合规导语通过标题与导语检查', () => {
    const r = lead(okLead);
    expect(r.blocking.some((b) => b.stage === 'title')).toBe(false);
  });
  it.each(['金手指','系统','签到','连载','百万字','日更','世界观','境界突破','苟道流','无毒不慢热'])('黑名单「%s」阻断', (term) => {
    const r = lead(okLead.replace('遗照', `${term}遗照`));
    expect(r.blocking.some((b) => b.message.includes(term))).toBe(true);
  });
  it('裸「系统」命中阻断', () => {
    expect(lead(okLead.replace('遗照', '系统遗照')).blocking.some((b) => b.message.includes('系统'))).toBe(true);
  });
  it('「我」0 次阻断', () => {
    const r = lead('她睁开眼时，丈夫正把遗照挂上墙，手机里躺着没发出的求救短信，警察站在门外听他讲述一个完全陌生的故事，敲门声忽然响起，门外的人说自己才是这家的女主人，所有证据都在那一刻指向同一个可怕的真相，邻居们站在楼道里窃窃私语，谁也不敢先开口问一句到底发生了什么。');
    expect(r.blocking.some((b) => /第一人称/.test(b.message))).toBe(true);
  });
  it('「我」1 次阻断', () => {
    const r = lead('我睁开眼时，丈夫正把遗照挂上墙，手机里躺着没发出的求救短信，警察站在门外听他讲述一个完全陌生的故事，敲门声忽然响起，门外的人说自己才是这家的女主人，所有证据都在那一刻指向同一个可怕的真相，邻居们站在楼道里窃窃私语，谁也不敢先开口问一句到底发生了什么。');
    expect(r.blocking.some((b) => /第一人称/.test(b.message))).toBe(true);
  });
  it('「我」30 字后才出现阻断', () => {
    const r = lead('凌晨三点整栋楼的灯同时熄灭，走廊尽头传来一阵缓慢而沉重的拖拽声，声控灯一盏接一盏亮起又熄灭，我屏住呼吸贴在门后，我听见丈夫压低声音说今晚必须把事情处理干净，门锁转动的那一秒，我攥紧了藏在袖子里的录音笔，决定不再逃了，我要亲耳听他把谎话说完，再把录音交给赶来的警察。');
    expect(r.blocking.some((b) => /第一人称/.test(b.message))).toBe(true);
  });
  it('长篇简介含黑名单词不受影响', () => {
    const p = baseProject();
    p.blueprint.intro = '主角绑定系统签到升级，世界观宏大。';
    const r = checkIncubationCompleteness(p);
    expect(r.blocking.some((b) => /长篇套话|第一人称/.test(b.message))).toBe(false);
  });
});

describe('短篇导语流水账拦截（D）', () => {
  const lead = (text: string) => {
    const p = baseProject();
    p.blueprint.story_length = 'short';
    p.blueprint.category = '婚姻家庭';
    p.blueprint.title = '离婚那天他带小三回家，逼我净身出户';
    p.blueprint.lead = text;
    p.blueprint.intro = text;
    p.stage_contents.characters!.fields!.antagonist = '丈夫与婆婆';
    return checkIncubationCompleteness(p);
  };
  it('平庸流水账导语阻断（打扫不误触冲突信号）', () => {
    const r = lead('我和丈夫结婚三年了，我一直觉得日子过得还算平静。我每天做饭打扫，他上班挣钱，我们偶尔也会吵架。我想了很久，觉得这样的生活可能不是我想要的。我决定和他好好谈一谈，把心里的话都说出来，看看我们还能不能继续走下去，或者换一种方式相处。');
    expect(r.blocking.some((b) => /流水账/.test(b.message))).toBe(true);
  });
  it('强冲突+钩子导语不因流水账阻断', () => {
    const r = lead('离婚那天，我丈夫搂着怀孕的小三进门，把离婚协议摔在我脸上：“净身出户，今天就滚。”婆婆在旁边骂我是不下蛋的母鸡。我没哭，只把录音笔往桌上一放——我藏了三年的账本，记着他转移的每一分钱。婚礼那天，我要当着所有人的面，一笔一笔跟他算。');
    expect(r.blocking.some((b) => /流水账/.test(b.message))).toBe(false);
  });
});
