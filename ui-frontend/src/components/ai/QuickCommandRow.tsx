/**
 * 快捷指令行 —— 三处 AI 面板共用的一行「点一下就填/发」的预置任务。
 *
 * 语义边界（本阶段刻意收窄）：点击**只**触发 onPick 回调，组件自己不执行任何写操作、
 * 不发请求。想「填入输入框」还是「直接发一条消息」由调用方决定。
 *
 * T-213：一排 chip 全是「分析 / 找问题 / 润色建议」这种近义动词，用户看不出该点哪一颗，
 * 而且原来是一条横向滚动的窄带，最后几颗直接被切在可视区外。现在：
 *   1. 每颗的 tooltip 必须写「什么时候用它」（when 字段），近义动作靠场景区分；
 *   2. 换行而不是横向滚动 —— 一整排都看得见，不存在「最后一项被截断」。
 */
import React from 'react';

export interface QuickCommand {
  key: string;
  /** 完整语义（说清它会做什么） */
  label: string;
  /** chip 上的短文案 */
  short: string;
  /** 什么时候该用它（近义动作之间唯一的区分依据） */
  when: string;
  /** 点击后填入输入框（或直接发送）的指令正文 */
  prompt: string;
}

/** chip 上真正的悬停提示：做什么 + 什么时候用。测试与渲染共用同一个函数，不许两处各拼一份。 */
export function quickCommandTooltip(cmd: QuickCommand): string {
  return cmd.label + '（适合：' + cmd.when + '）';
}

/** 创作面板（正文语境）的一组指令：面向已有正文的读、诊、馊主意，不自动改写 */
export const CREATIVE_BODY_COMMANDS: readonly QuickCommand[] = [
  {
    key: 'analyze-chapter',
    label: '分析本章正文（结构 / 人物 / 信息密度，只分析不改写）',
    short: '分析本章',
    when: '想先知道这一章好在哪、差在哪，又不想被改稿时',
    prompt:
      '请分析当前这一章的正文：结构与推进节奏、人物表现、信息密度。指出写得好的地方和明显短板，只做分析，不要改写正文。',
  },
  {
    key: 'find-problems',
    label: '找出正文里的问题（逻辑矛盾 / 设定冲突 / 动机断裂）',
    short: '找问题',
    when: '读着别扭却说不出是逻辑、设定还是动机出了问题',
    prompt:
      '请找出当前章节正文里的问题：逻辑矛盾、与既有设定冲突、人物动机断裂、叙述漏洞。逐条列出并说明在哪一段能看出来，不要直接给改写稿。',
  },
  {
    key: 'polish-suggest',
    label: '润色建议（具体到句子的改法，保留原意与风格）',
    short: '润色建议',
    when: '骨架已经满意，只想逐句打磨措辞时',
    prompt:
      '请给出本章的润色建议：挑出最值得改的 5～8 处，逐条写清原句、问题和改法（保留原意与个人风格）。只给建议，不要输出整章重写稿。',
  },
  {
    key: 'next-direction',
    label: '续写方向（下一章往哪走，各写卖点与风险）',
    short: '续写方向',
    when: '这一章快收尾、还没想好下一章往哪走时',
    prompt:
      '请给出下一章的 3 个续写方向：各自的看点、风险、以及需要先补的伏笔或设定。只给方案，不要写正文。',
  },
  {
    key: 'foreshadow-check',
    label: '伏笔检查（已埋 / 已回收 / 悬空未回收）',
    short: '伏笔检查',
    when: '埋过伏笔，想弄清哪些还没回收时',
    prompt:
      '请检查本章的伏笔状态：已埋伏笔、已回收伏笔、尚未回收的伏笔分别列出，并指出埋得太久、回收太急或互相打架的地方。只做检查，不要直接改写正文。',
  },
  {
    key: 'rhythm-diagnose',
    label: '节奏诊断（哪里拖 / 哪里赶 / 断章钩子够不够）',
    short: '节奏诊断',
    when: '自己读着累，或读者说「看不下去」时',
    prompt:
      '请诊断当前章节的节奏：哪里读起来拖、哪里赶、章末断章钩子够不够。给出可执行的调整建议，不要直接改写正文。',
  },
];

/** 编辑器高阶创作特化模式：独白 / 角色对戏 / 小剧场 / 人物心理动机深挖 */
export const CREATIVE_SCENE_MODES: readonly QuickCommand[] = [
  {
    key: 'scene-monologue',
    label: '独白模式（切掉外部动作，专注角色内心意识流与感官冲击）',
    short: '独白模式',
    when: '角色面临关键抉择或情绪暗流涌动、需要深化内心戏时',
    prompt:
      '【独白模式】请结合当前章节上下文与主角/关键角色设定，写一段 300～500 字的内心独白。要求：切断外部流水账动作，不出现对白，只写角色的意识流、感官细节、信息差与克制的情绪张力，禁用空洞说教。',
  },
  {
    key: 'scene-roleplay',
    label: '角色对戏（双角色按各自人设与口癖现场互怼/博弈）',
    short: '角色对戏',
    when: '对话写得像同一个人说话、想拉满双人交锋张力时',
    prompt:
      '【角色扮演对戏】请基于当前章节的冲突与角色设定，让场上的两位核心角色按各自的性格、立场、利益诉求和口癖，直接展开 6～10 轮高质量现场对戏（仅输出剧本式对白与极简微表情/动作提示，杜绝礼貌客套与说教腔）。',
  },
  {
    key: 'scene-theater',
    label: '小剧场（轻量对话体番外/章末彩蛋/反差修罗场）',
    short: '小剧场',
    when: '正文节奏偏紧需要调剂，或想写一段高互动感的章末彩蛋时',
    prompt:
      '【小剧场模式】请结合本章角色关系，写一段 300 字左右的轻松对话体小剧场（章末彩蛋风格）：设定一个有趣的生活反差或修罗场小切口，用紧凑对白收尾留包袱，保持角色不 OOC。',
  },
  {
    key: 'scene-psychology',
    label: '心理深挖（从表层情绪挖到底层执念、核心恐惧与关系拉扯）',
    short: '心理深挖',
    when: '人物行为显得扁平或工具人，想把动机和冲突写透时',
    prompt:
      '【人物心理动机深挖】请分析当前章节核心角色的行为表象，帮我往下深挖三层：1）表层情绪与动作；2）真正驱动ta的底层需求、执念或核心恐惧（区分事实依据与待验证推演）；3）如何通过一个小细节或反常反应把这种内心拉扯写出来，让人物立住。',
  },
];

export interface QuickCommandRowProps {
  commands: readonly QuickCommand[];
  /** 点击回调：只负责把指令交给调用方（填输入框 / 发消息） */
  onPick: (command: QuickCommand) => void;
  disabled?: boolean;
  ariaLabel?: string;
  testId?: string;
}

export const QuickCommandRow: React.FC<QuickCommandRowProps> = ({
  commands,
  onPick,
  disabled = false,
  ariaLabel = '快捷指令',
  testId = 'quick-command-row',
}) => {
  if (commands.length === 0) return null;
  return (
    <div
      data-testid={testId}
      role="toolbar"
      aria-label={ariaLabel}
      style={{
        display: 'flex',
        alignItems: 'center',
        flexWrap: 'wrap',
        gap: 4,
        flexShrink: 0,
        /* 换行取代横向滚动（T-213）：一排近义 chip 本来就需要并排比较，
           横向滚动会把最后几颗切在可视区外，还要先滑一下才知道有它。 */
        overflow: 'visible',
        padding: '6px 2px 2px',
      }}
    >
      {commands.map((cmd) => {
        const tip = quickCommandTooltip(cmd);
        return (
          <button
            key={cmd.key}
            type="button"
            data-testid={'quick-command-' + cmd.key}
            data-tooltip={tip}
            title={tip}
            aria-label={tip}
            disabled={disabled}
            onClick={() => onPick(cmd)}
            style={{
              flexShrink: 0,
              fontSize: 11.5,
              borderRadius: 'var(--ds-radius-pill)',
              padding: '2px 10px',
              lineHeight: '20px',
              border: '1px solid var(--ds-border)',
              background: 'var(--ds-bg-surface)',
              color: 'var(--ds-text-secondary)',
              cursor: disabled ? 'not-allowed' : 'pointer',
              opacity: disabled ? 0.55 : 1,
              whiteSpace: 'nowrap',
              transition: 'border-color 0.15s ease, color 0.15s ease',
            }}
            onMouseEnter={(e) => {
              if (disabled) return;
              e.currentTarget.style.borderColor = 'var(--ds-accent)';
              e.currentTarget.style.color = 'var(--ds-accent)';
            }}
            onMouseLeave={(e) => {
              if (disabled) return;
              e.currentTarget.style.borderColor = 'var(--ds-border)';
              e.currentTarget.style.color = 'var(--ds-text-secondary)';
            }}
          >
            {cmd.short}
          </button>
        );
      })}
    </div>
  );
};

export default QuickCommandRow;
