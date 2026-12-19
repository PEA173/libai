/**
 * GoldFingerPanel - 金手指模块（核心爽点引擎，确认版完整定义）
 *
 * 金手指不是「主角有什么外挂」，而是：
 * 主角相对于这个世界其他人的核心不对称优势，以及这个优势如何持续转化为爽点、冲突和剧情。
 * 13 项结构（确认版文档一~二十三）：
 * 外在构型 / 内在内核 / 核心机制 / 获取方式 / 使用规则 / 限制 / 成长方式 /
 * 独特性与机制差异 / 势能来源 / 主角适配 / 世界观适配 / 商业化三原则 / 叙事功能审查。
 * - 内在内核统一为五类不对称优势（信息差/资源差/时间差/角色差/能力差），允许多层组合但必须确定主内核；
 * - 「市场常见度」与「作品创新度」分开判断：签到系统完全可以优秀，检查的是放进你的世界/主角/故事后是否变成新东西；
 * - 「叙事功能三定律」正式条文待用户提供后启用。
 */
import React, { useMemo, useState } from 'react';
import { Tag, Tooltip } from 'antd';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import FrameworkFieldsPanel, { type FieldSection } from './FrameworkFieldsPanel';

interface GoldFingerPanelProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

type FormGroupKey = 'visual' | 'engine' | 'artifact' | 'rule';

interface ExternalFormItem {
  label: string;
  group: FormGroupKey;
  /** 点击后写入第 1 维「外在构型」的半成品画面引导句（满足：①形态词 ②可拍摄触发画面） */
  template: string;
  /** 适配题材权重标签，用于按当前定位动态排序 */
  genres: ('xianxia' | 'urban' | 'scifi' | 'all')[];
}

const FORM_GROUPS: { key: 'all' | FormGroupKey; label: string; color: string }[] = [
  { key: 'all', label: '推荐排序', color: 'geekblue' },
  { key: 'visual', label: '视觉信息', color: 'blue' },
  { key: 'engine', label: '机制爽点', color: 'purple' },
  { key: 'artifact', label: '奇物空间', color: 'gold' },
  { key: 'rule', label: '时空异能', color: 'cyan' },
];

const GROUP_COLOR_MAP: Record<FormGroupKey, string> = {
  visual: 'blue',
  engine: 'purple',
  artifact: 'gold',
  rule: 'cyan',
};

/** 外在构型词库（24 个高频强画面感构型，分为 4 大类，点击带出形态+画面模板） */
const EXTERNAL_FORMS: ExternalFormItem[] = [
  // ── 视觉信息类 ──
  {
    label: '每日情报',
    group: 'visual',
    genres: ['urban', 'xianxia', 'all'],
    template: '【每日情报】每天子时，主角在（当前处境）看到眼前浮现出三条关于明日机缘或凶险的小字情报。',
  },
  {
    label: '词条 / 命格',
    group: 'visual',
    genres: ['xianxia', 'urban', 'all'],
    template: '【词条/命格】主角望向他人头顶时，能看见不同颜色的命格词条（如白色凡品、金色奇缘），并可掠夺或融合。',
  },
  {
    label: '旁白 / 提示',
    group: 'visual',
    genres: ['urban', 'scifi', 'all'],
    template: '【旁白/提示】每当遭遇隐秘危机或关键抉择，主角视野边缘会浮现一行只有自己能看见的毒舌攻略旁白。',
  },
  {
    label: '破妄 / 鉴定眼',
    group: 'visual',
    genres: ['xianxia', 'urban'],
    template: '【破妄/鉴定眼】主角凝视废丹、古宝或对手破绽时，双瞳泛起微光，物体表面浮现隐藏属性与真实弱点。',
  },
  {
    label: '天书 / 图鉴',
    group: 'visual',
    genres: ['xianxia', 'all'],
    template: '【天书/图鉴】识海（或怀中）悬浮一卷无字天书，每接触新妖兽、功法或秘境便自动翻页收录并标注弱点。',
  },
  {
    label: '预知 / 读心',
    group: 'visual',
    genres: ['urban', 'xianxia'],
    template: '【预知/读心】主角在与人对视或触碰关键物件时，脑中瞬间闪过对方三息后的真实杀意或下一刻画面。',
  },

  // ── 机制爽点类 ──
  {
    label: '熟练度面板',
    group: 'engine',
    genres: ['xianxia', 'all'],
    template: '【熟练度面板】主角每挥出一剑或运转一周天，眼前半透明面板的功法进度条便实打实跳动 +1，肝到圆满必生异变。',
  },
  {
    label: '投资 / 返还',
    group: 'engine',
    genres: ['xianxia', 'urban', 'all'],
    template: '【投资/返还】主角向潜力对象赠予丹药、功法或资源时，眼前跳出红光暴击提示，按倍率返还更高阶奖励。',
  },
  {
    label: '合成 / 强化',
    group: 'engine',
    genres: ['xianxia', 'scifi', 'all'],
    template: '【合成/强化】主角眼前展开九宫格合成栏，将两件废品/低阶灵草放入格中，金光一闪融合成高阶奇珍。',
  },
  {
    label: '氪命推演',
    group: 'engine',
    genres: ['xianxia'],
    template: '【氪命推演】主角主动燃烧面板上的剩余寿元，刹那间在幻境中苦修数十年，强行将残缺功法推演至大圆满。',
  },
  {
    label: '抽卡 / 盲盒',
    group: 'engine',
    genres: ['urban', 'xianxia', 'all'],
    template: '【抽卡/盲盒】达成特定条件或每日零点，主角面前展开旋转的命运转盘/卡池，抽出不同品级的随机道具或技能。',
  },
  {
    label: '签到 / 模拟器',
    group: 'engine',
    genres: ['xianxia', 'urban'],
    template: '【签到/模拟器】主角抵达关键地标或消耗灵石开启文字推演，眼前滚动人生模拟记录并在结束后提取一项收益。',
  },

  // ── 奇物空间类 ──
  {
    label: '古宝 / 器灵',
    group: 'artifact',
    genres: ['xianxia'],
    template: '【古宝/器灵】主角在绝境中意外滴血认主一枚残破古宝（如神秘小瓶/青铜古镜/石鼎），器物亮起微光显现逆天异能。',
  },
  {
    label: '灵田 / 随身空间',
    group: 'artifact',
    genres: ['xianxia', 'urban'],
    template: '【灵田/随身空间】主角心念一动便遁入一处时间流速异于外界的随身秘境，其中黑土灵泉可催熟万年灵药。',
  },
  {
    label: '双穿门',
    group: 'artifact',
    genres: ['urban', 'scifi', 'xianxia'],
    template: '【双穿门】主角独处房间时，墙面突然浮现一道泛着水波光晕的异界之门，推门即可往返两界倒卖差价资源。',
  },
  {
    label: '聊天群 / 交易行',
    group: 'artifact',
    genres: ['urban', 'scifi', 'all'],
    template: '【聊天群/交易行】主角意识中响起提示音，拉入连接诸天万界的匿名群聊/黑市界面，可跨界交换情报与物资。',
  },
  {
    label: '沙盘 / 微缩世界',
    group: 'artifact',
    genres: ['urban', 'xianxia', 'scifi'],
    template: '【沙盘/微缩世界】主角桌案上出现一方不断自行演化的微缩沙盘，沙盘内生灵的修为与文明成果可具现回现实。',
  },
  {
    label: '老爷爷 / 残魂',
    group: 'artifact',
    genres: ['xianxia'],
    template: '【老爷爷/残魂】主角佩戴的旧戒/残玉在危急关头飘出一缕苍老虚影，以毒舌指点破局并传授失传秘法。',
  },

  // ── 时空异能类 ──
  {
    label: '存档读档（SL）',
    group: 'rule',
    genres: ['urban', 'scifi', 'xianxia', 'all'],
    template: '【存档读档】主角在踏入险境前按下虚空存档键，身死或决策失误瞬间眼前画面倒卷，带着记忆回到存档点重来。',
  },
  {
    label: '长生 / 不死',
    group: 'rule',
    genres: ['xianxia'],
    template: '【长生/不死】主角拥有无限寿元（或假死脱身机制），在漫长岁月中苟道发育，眼看昔日强敌一一老死坐化。',
  },
  {
    label: '分身 / 化身',
    group: 'rule',
    genres: ['xianxia', 'scifi'],
    template: '【分身/化身】主角以神念凝出可独立行动的化身潜伏各方势力/秘境修炼，本体闭关时不断涌入分身同步回传的修为。',
  },
  {
    label: '香火 / 功德',
    group: 'rule',
    genres: ['xianxia'],
    template: '【香火/功德】主角脑后浮现唯己可见的功德金轮/香火神像，每渡化众生或收割信仰便有金色香火丝线汇聚加身。',
  },
  {
    label: '灵宠 / 伴生兽',
    group: 'rule',
    genres: ['xianxia', 'urban'],
    template: '【灵宠/伴生兽】主角体内（或肩头）共生一只可吞噬万物不断进化的本命灵宠，随灵宠蜕变反哺主角战力与天赋。',
  },
  {
    label: '重生 / 血脉体质',
    group: 'rule',
    genres: ['xianxia', 'urban'],
    template: '【重生/血脉体质】主角在宗门大比/绝境受辱瞬间觉醒前世记忆（或远古特殊体质），周身异象初显改写命运走向。',
  },
];

function detectGenreBucket(project: IncubationProject): 'xianxia' | 'urban' | 'scifi' {
  const cat = String(
    project.blueprint?.category
      || project.blueprint?.genre
      || project.stage_contents?.category?.fields?.category
      || '',
  );
  if (/仙侠|玄幻|武侠|修仙|洪荒|奇幻|西幻|古言|宫斗/.test(cat)) return 'xianxia';
  if (/科幻|末世|赛博|星际|无限/.test(cat)) return 'scifi';
  return 'urban';
}

export const SECTIONS: FieldSection[] = [
  {
    key: 'external_form',
    label: '外在构型',
    hint: '金手指以什么形式出现？可从下方词库点选，也可自由描述。｜必须两件：①读者一眼看懂的形态词 ②一个可拍摄的触发画面（谁、在什么处境下、看到什么）。只写「系统」两字按未填完处理。',
    placeholder: '如：绑定签到系统，每日在指定地点签到领取奖励',
  },
  {
    key: 'inner_core',
    label: '内在内核',
    hint: '统一使用五类不对称优势：信息差 / 资源差 / 时间差 / 角色差 / 能力差。允许多层组合，但必须确定「主内核」。例：重生 = 主内核时间差 + 次级信息差；预知未来 = 信息差；神级血脉 = 能力差/角色差。',
    placeholder: '主内核是什么？次级组合是什么？',
  },
  {
    key: 'mechanism',
    label: '核心机制',
    hint: '这个金手指到底「怎么玩」：如何触发？如何获得收益？收益是什么？为什么别人不能复制？如何影响主角行动？例：不是「签到系统」，而是「必须在世界历史发生重大改变的地点签到，获得的是该地点『原本未来』的信息」。',
    placeholder: '触发、收益、不可复制性、对主角行动的约束…',
  },
  {
    key: 'acquisition',
    label: '获取方式',
    hint: '出生自带 / 意外获得 / 主动选择 / 完成事件获得 / 死亡·重生获得 / 继承 / 交换 / 契约。并检查：获取成本是否与故事开局匹配？｜必须三件：怎么得到 + 为此付出/失去了什么 + 为什么别人没得到；获取成本要与开局强度匹配。',
    placeholder: '主角怎么得到它？为此付出/失去过什么？',
  },
  {
    key: 'usage_rules',
    label: '使用规则',
    hint: '建立可执行的规则：触发条件 / 使用频率 / 资源消耗 / 冷却 / 失败条件。｜必须四项各给数值或明确写「无」：触发条件 / 使用频率或次数 / 消耗什么 / 冷却或失效条件。',
    placeholder: '什么情况下能用、多久用一次、消耗什么、什么时候失灵？',
  },
  {
    key: 'limits',
    label: '限制',
    hint: '边界与不可做的事情。限制不是为了削弱金手指，而是让它形成可持续剧情机制——有边界才有选择、才有冲突。｜必须≥2 条「绝对做不到」，且每条配一句越界后果——后果要能直接反推成一个冲突场面。',
    placeholder: '哪些事情金手指做不到？越界会怎样？',
  },
  {
    key: 'growth',
    label: '成长方式',
    hint: '金手指不能只设计「开局有多强」：初始能力 → 第一次扩展 → 中期能力 → 高级能力 → 终局能力。每次扩展必须通过剧情获得，不能作者随时加功能救场。',
    placeholder: '能力随剧情如何分阶段解锁？',
  },
  {
    key: 'uniqueness',
    label: '独特性与机制差异',
    hint: '「市场常见度」与「作品创新度」分开判断：市场验证度 / 机制创新度 / 角色适配度 / 世界适配度 / 剧情驱动力。签到系统完全可以优秀——真正要检查的是：这个金手指为什么放进你的世界、你的主角、你的故事里之后，变成了一个新的东西？｜必须两句：①它比常见款多出的那一个机制 ②删掉这个差异点就退回烂大街——写清退回到什么样。',
    placeholder: '常见类型之上，靠什么让人记住、变成新的东西？',
  },
  {
    key: 'potential',
    label: '势能来源',
    hint: '为什么主角能持续获得超越普通人的优势？等级差/资源差/信息差/行动效率差/成长速度差/生存能力差/环境优势。｜必须写明优势来源属于哪一类（信息差/资源差/时间差/角色差/能力差）+ 为什么不会随对手变强而消失 + 一个它会失效的条件。',
    placeholder: '优势从哪里来、如何持续？',
  },
  {
    key: 'protagonist_fit',
    label: '主角适配',
    hint: '金手指与主角的性格/处境/目标是否匹配？给错人就是废设定。同一个金手指 + 不同主角 = 不同故事（谨慎型→提前布局；莽夫型→重新冲战力；商人型→提前囤资源；复仇型→精准寻找旧敌）。｜必须回答「换一个主角为什么不成立」，并用主角的一个具体缺陷或经历做绑定证据；只夸「很配」视为空。',
    placeholder: '为什么这个金手指必须长在这个主角身上？',
  },
  {
    key: 'world_fit',
    label: '世界观适配',
    hint: '金手指在世界规则下是否自洽？会不会破坏世界观根基？世界规则既限制主角，也让金手指成为优势来源（如「灵气有毒」世界里的免疫体质）。｜必须三件：世界规则如何限制它 + 它如何反噬主角 + 世界为什么不能批量复制它。',
    placeholder: '世界如何容纳、限制或反噬这个金手指？',
  },
  {
    key: 'commercial',
    label: '商业化三原则（Cost/Risk/Return）',
    hint: '低成本（获取/使用/学习/理解成本低，操作不复杂）、低风险（不强迫作死、不高风险赌博）、高回报（能力/资源/剧情/情绪/爽点收益）。｜必须按 Cost / Risk / Return 各写一行结论，每行给一个读者能直接感知的例子（少花什么、少冒什么、多爽什么）。',
    placeholder: 'Cost / Risk / Return 逐项自查结论',
  },
  {
    key: 'story_function',
    label: '叙事功能审查',
    hint: '金手指在剧情中承担什么：制造冲突 / 提供机会 / 改变利益关系 / 推动人物选择 / 形成爽点。黄金判断标准：删掉这个金手指，主线与核心爽点是否完全不受影响？「叙事功能三定律」正式条文待提供后启用。｜必须做删掉测试：写「删掉它主线与核心爽点如何不成立」+ 它驱动的≥2 个具体节点（节点—制造了什么冲突或机会）。',
    placeholder: '这个金手指将驱动哪些关键剧情节点？',
  },
];

/**
 * 「AI 生成金手指」的提示词只产出 4 个键（后端 incubate.py 的 gold_finger 段、
 * 前端采纳映射 StageAiGenerateButton、自检 incubationCheck.gfKeys 三处都是这 4 个），
 * 而本表单铺了 13 个维度。实测采纳后 9/13 空着，用户容易误以为"AI 已经把金手指设计完了"。
 * 缺口必须写在脸上，别让人自己数。
 */
const AI_COVERED = new Set(['external_form', 'mechanism', 'inner_core', 'protagonist_fit']);
const AI_UNCOVERED = SECTIONS.filter((s) => !AI_COVERED.has(s.key));
// 名字从 SECTIONS 取：这里手写过的「外在形式/运作机制/内核/与主角适配」和表单上的
// 「外在构型/核心机制/内在内核/主角适配」不是同一批词，用户按名字找不到格子。
const COVERED_LABELS = SECTIONS.filter((s) => AI_COVERED.has(s.key)).map((s) => s.label).join('、');

export const GoldFingerPanel: React.FC<GoldFingerPanelProps> = ({ project, isDark, autoSave }) => {
  const [activeGroup, setActiveGroup] = useState<'all' | FormGroupKey>('all');
  const genreBucket = useMemo(() => detectGenreBucket(project), [project]);
  const channelLabel =
    project.blueprint?.channel === 'male'
      ? '男频'
      : project.blueprint?.channel === 'female'
        ? '女频'
        : '';
  const positioningText =
    [channelLabel, project.blueprint?.category].filter(Boolean).join('·')
    || project.blueprint?.genre
    || '';

  const sortedForms = useMemo(() => {
    const base = activeGroup === 'all'
      ? [...EXTERNAL_FORMS]
      : EXTERNAL_FORMS.filter((item) => item.group === activeGroup);
    if (activeGroup !== 'all') return base;
    // 按当前题材定位把最契合的高频爆款构型排到前排
    return base.sort((a, b) => {
      const aMatch = a.genres[0] === genreBucket ? 2 : a.genres.includes(genreBucket) ? 1 : 0;
      const bMatch = b.genres[0] === genreBucket ? 2 : b.genres.includes(genreBucket) ? 1 : 0;
      return bMatch - aMatch;
    });
  }, [activeGroup, genreBucket]);

  const handleSelectForm = (item: ExternalFormItem) => {
    const fields = { ...(project.stage_contents.gold_finger?.fields ?? {}) };
    const prev = (fields.external_form ?? '').trim();
    // 避免重复点击同一构型造成堆叠；已有内容则换行追加半成品画面句式
    if (prev.includes(`【${item.label}】`)) return;
    fields.external_form = prev ? `${prev}\n${item.template}` : item.template;
    autoSave.schedule(
      {
        stage_contents: {
          ...project.stage_contents,
          gold_finger: { ...project.stage_contents.gold_finger, fields },
        },
      },
      { flush: true }
    );
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div style={{ fontSize: 12, lineHeight: 1.75, color: 'var(--ds-text-secondary)' }}>
        「AI 生成金手指」整阶段只产 <b>{AI_COVERED.size}/{SECTIONS.length}</b> 个核心维度（{COVERED_LABELS}）；
        其余 <b>{AI_UNCOVERED.length}</b> 项（{AI_UNCOVERED.map((s) => s.label).join('、')}）
        可用下方「AI 补齐空格 / AI 写这格」生成预览后采纳，也可亲手填——限制、代价、成长节奏正是金手指会不会崩的地方，采纳前请逐项核。
      </div>
      {/* 外在构型词库快捷选择（按题材动态优先 + 4 类分组 + 点击自动带出画面句式模板） */}
      <div
        style={{
          borderRadius: 12,
          border: '1px solid var(--ds-border-subtle)',
          background: 'var(--ds-surface-card)',
          padding: '10px 14px',
          display: 'flex',
          flexDirection: 'column',
          gap: 8,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
          <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
            外在构型词库（点击自动填入「形态 + 触发画面」引导句{positioningText ? ` · 已按 ${positioningText} 优先排序` : ''}）
          </span>
          <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexWrap: 'wrap' }}>
            {FORM_GROUPS.map((g) => {
              const selected = activeGroup === g.key;
              return (
                <button
                  key={g.key}
                  type="button"
                  onClick={() => setActiveGroup(g.key)}
                  style={{
                    border: `1px solid ${selected ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
                    background: selected ? 'var(--ds-accent-soft)' : 'transparent',
                    color: selected ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
                    borderRadius: 999,
                    padding: '1px 9px',
                    fontSize: 11.5,
                    fontWeight: selected ? 600 : 400,
                    cursor: 'pointer',
                    lineHeight: '20px',
                  }}
                >
                  {g.label}
                </button>
              );
            })}
          </div>
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
          {sortedForms.map((item) => (
            <Tooltip key={item.label} title={item.template} placement="top">
              <Tag
                color={GROUP_COLOR_MAP[item.group]}
                style={{ cursor: 'pointer', margin: 0, fontSize: 12 }}
                onClick={() => handleSelectForm(item)}
              >
                {item.label}
              </Tag>
            </Tooltip>
          ))}
        </div>
      </div>
      <FrameworkFieldsPanel
        project={project}
        isDark={isDark}
        autoSave={autoSave}
        stage="gold_finger"
        note="金手指 = 主角相对这个世界其他人的核心不对称优势，以及这个优势如何持续转化为爽点、冲突和剧情。诊断逻辑：市场验证度 → 具体机制 → 主角适配 → 世界观适配 → 故事功能 → 商业回报 → 综合判断（不因「常见」直接判差）。「叙事功能三定律」条文待提供后启用。"
        sections={SECTIONS}
        aiGenerate
      />
    </div>
  );
};

export default GoldFingerPanel;
