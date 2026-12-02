import { describe, expect, it } from 'vitest';

import {
  STEP_ICON,
  STEP_TEXT,
  mergeStepTexts,
  stepKindFromToolName,
  stepPhaseFromStatus,
  stepText,
  type StepKind,
  type StepPhase,
} from '../stepProcess';

/**
 * 这些断言的作用是**钉住与 DeepSeek Harness 的一致性**：
 * 文案逐字取自 DSH 的 `message.stepProcess*` 语言包，改动这里就等于偏离 DSH。
 */
describe('步骤进程状态机（对齐 DeepSeek Harness）', () => {
  it('三种阶段文案与 DSH 语言包逐字一致（抽样）', () => {
    expect(stepText('webSearch', 'prepare')).toBe('准备搜索网页');
    expect(stepText('webSearch', 'running')).toBe('正在搜索网页');
    expect(stepText('webSearch', 'done')).toBe('已搜索网页');

    expect(stepText('read', 'done')).toBe('已读取文件');
    expect(stepText('edit', 'done')).toBe('修改了文件');
    expect(stepText('commands', 'done')).toBe('执行了命令');
    expect(stepText('plan', 'done')).toBe('更新了计划');
    expect(stepText('questions', 'running')).toBe('等待你的操作');
    expect(stepText('subagents', 'running')).toBe('正在协调子智能体');
  });

  it('13 种类型都有图标与三阶段文案，不留空洞', () => {
    const kinds = Object.keys(STEP_TEXT) as StepKind[];
    expect(kinds).toHaveLength(14); // thinking + 13 类动作（DSH 同表）
    for (const kind of kinds) {
      expect(STEP_ICON[kind], kind).toBeTruthy();
      for (const phase of ['prepare', 'running', 'done'] as StepPhase[]) {
        expect(STEP_TEXT[kind][phase], `${kind}.${phase}`).toBeTruthy();
      }
    }
  });

  it('工具状态 → 阶段：pending 准备、running 进行中、success/error 均算完成', () => {
    expect(stepPhaseFromStatus('pending')).toBe('prepare');
    expect(stepPhaseFromStatus('pending_confirm')).toBe('prepare');
    expect(stepPhaseFromStatus('running')).toBe('running');
    expect(stepPhaseFromStatus('searching')).toBe('running');
    expect(stepPhaseFromStatus('success')).toBe('done');
    // 失败也要显示成「完成」（DSH 不为失败另立徽标状态）
    expect(stepPhaseFromStatus('error')).toBe('done');
    expect(stepPhaseFromStatus(undefined)).toBe('done');
  });

  it('多步合并复刻 DSH 的 joinTwo / sharedPrefix / more', () => {
    // 单步：原文
    expect(mergeStepTexts('done', ['read'])).toBe('已读取文件');
    // 两步：剥掉共享的「已」再并
    expect(mergeStepTexts('done', ['read', 'webSearch'])).toBe('已读取文件并搜索网页');
    // 三步及以上：{title}等 N 项
    expect(mergeStepTexts('done', ['read', 'webSearch', 'edit'])).toBe('已读取文件等 3 项');
    // 无步：空串
    expect(mergeStepTexts('done', [])).toBe('');
    // 非 done 阶段（没有共享前缀）不能误剥字符
    expect(mergeStepTexts('running', ['read', 'webSearch'])).toBe('正在读取文件并正在搜索网页');
  });

  it('工具名映射到 DSH 类型：联网/读取/写入/命令/子智能体/计划/提问/兜底', () => {
    expect(stepKindFromToolName('web_search')).toBe('webSearch');
    expect(stepKindFromToolName('reach_exa_search')).toBe('webSearch');
    expect(stepKindFromToolName('reach_web_read')).toBe('webFetch');
    expect(stepKindFromToolName('hybrid_search')).toBe('search');
    expect(stepKindFromToolName('read_chapter_content')).toBe('read');
    expect(stepKindFromToolName('save_chapter_content')).toBe('write');
    expect(stepKindFromToolName('update_character')).toBe('edit');
    expect(stepKindFromToolName('terminal')).toBe('commands');
    expect(stepKindFromToolName('ask_user_question')).toBe('questions');
    // 认不出来必须落到 tools（DSH 的兜底类型），不能抛错或返回空
    expect(stepKindFromToolName('whatever_unknown')).toBe('tools');
    expect(stepKindFromToolName(undefined)).toBe('tools');
  });
});
