// @vitest-environment jsdom
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import {
  extractPlanCardMeta,
  InlinePlanProceedCard,
} from '../InlinePlanProceedCard';

describe('InlinePlanProceedCard', () => {
  it('普通短回复不误判为方案卡', () => {
    expect(extractPlanCardMeta('好的，我明白你的意思了。')).toBeNull();
  });

  it('分析/讨论段落里提到「3-5 套方案」不误判成「继续执行」卡', () => {
    const md = [
      '### 关键分歧（决定 3-5 套方案怎么分叉）',
      '- 事件推进：陆风契约垫底人族，觉醒千分之一彩色天赋【人类帝皇】，表面看只给“忠诚度MAX”毫无战力。',
      '- 金手指：战锤系统绑定后首抽克里格军团，40 狂热信徒 500% 效率。',
      '1. 第一条约束：不贴源书角色类型标签。',
      '2. 第二条约束：不写伪精确数值。',
      '3. 第三条约束：只依据数据包与选定章节。',
      '本轮到此。确认后继续下一步；或告诉我哪条约束要改。',
    ].join('\n');
    expect(extractPlanCardMeta(md)).toBeNull();
  });

  it('结构化方案回复能准确提取标题与摘要', () => {
    const md = [
      '## 第一卷升级改造方案',
      '',
      '1. 先完成主角退婚冲突与金手指觉醒的黄金三章。',
      '2. 第四章起切入宗门外门大比，埋下长老暗线伏笔。',
      '',
      '确认无误后回复「继续」即可开始执行。',
    ].join('\n');
    const meta = extractPlanCardMeta(md);
    expect(meta).not.toBeNull();
    expect(meta!.title).toBe('第一卷升级改造方案');
    expect(meta!.summary).toContain('主角退婚冲突');
    expect(meta!.proceedPrompt).toContain('第一卷升级改造方案');
  });

  it('点击继续执行触发一次回调并锁定防重复触发', () => {
    const onProceed = vi.fn();
    const onOpenCanvas = vi.fn();
    render(
      <InlinePlanProceedCard
        meta={{
          title: '三章改稿方案',
          summary: '精简开篇铺垫并强化第一章结尾悬念钩子。',
          proceedPrompt: '同意「三章改稿方案」，请继续执行下一步。',
        }}
        isActive={true}
        onOpenCanvas={onOpenCanvas}
        onProceed={onProceed}
      />,
    );

    const btn = screen.getByTestId('inline-plan-proceed-btn');
    expect(btn.textContent).toContain('继续执行');
    expect(btn.textContent).toContain('Ctrl+↵');

    fireEvent.click(btn);
    expect(onProceed).toHaveBeenCalledTimes(1);
    expect(onOpenCanvas).not.toHaveBeenCalled();
    expect(btn.textContent).toContain('已继续执行');

    fireEvent.click(btn);
    expect(onProceed).toHaveBeenCalledTimes(1);
  });

  it('活跃卡片响应 Ctrl+Enter 快捷键触发继续执行', () => {
    const onProceed = vi.fn();
    render(
      <InlinePlanProceedCard
        meta={{
          title: '大纲续卷方案',
          summary: '追加第二卷北境争霸主线并收束旧伏笔。',
          proceedPrompt: '同意「大纲续卷方案」，请继续执行下一步。',
        }}
        isActive={true}
        onProceed={onProceed}
      />,
    );

    fireEvent.keyDown(window, { key: 'Enter', ctrlKey: true });
    expect(onProceed).toHaveBeenCalledTimes(1);
    expect(onProceed).toHaveBeenCalledWith('同意「大纲续卷方案」，请继续执行下一步。');
  });

  it('多套方案+拍板对比卡按正文生成拍板卡：标题/选项/摘要都来自交付内容而非过程旁白', () => {
    const md = [
      '先给结论：这轮任务是多书融合拆解（5 本、约 14 万字），按纪律必须先用 `` 逐本通读选定范围原文后才能动笔。',
      '两个工具都在目录里，走 `` 直调。现在逐本通读。',
      '### 结论',
      '这 5 本书可以提炼成三条可复用主线。',
      '### 金手指设计',
      '- 名称建议：残骸合成者 / 规则熔炉 / 末日圣所。',
      '### 下一步',
      '我建议下一轮直接生成 3 个备选书名。',
      '---',
      '结论已出：补齐 3 套完整方案（每套含 2 个交叉点、3 个漏洞与 A/B 修复），末尾给 6 行对比卡。',
      '### 方案A：规则熔合型「我能重构末世」',
      '- 概念一句话：末世里的天灾都是坏掉的规则。',
      '### 方案B：信仰领域型「末世里我是人族至高神」',
      '- 概念一句话：信仰领域被外界判定为废物面板。',
      '### 方案C：死考流型「全世界都是考场」',
      '- 概念一句话：末世显形为全球应考。',
      '### 拍板对比卡（6 行）',
      '| 对比维度 | 方案A 规则熔合 | 方案B 信仰领域 | 方案C 死考流 |',
      '|---|---|---|---|',
      '| 一句话卖点 | 废物「回收工」重构末世规则 | 废物面板实为「至高神」生产外挂 | 末世即考场，主角握出题人权限 |',
      '| 金手指与代价 | 熔合＋改一条小条款 | 信仰领域 | 出题人权限 |',
      '| 第一章钩子 | 觉醒日被判定回收废物 | 判定日面板被嘲 | 被吸进考场 |',
      '拍板点只有一个：哪套的爽点频率匹配你的目标读者——选定一套，我按它进入阶段二。',
    ].join('\n');

    const meta = extractPlanCardMeta(md);
    expect(meta).not.toBeNull();
    expect(meta!.kind).toBe('decision');
    expect(meta!.title).toBe('拍板对比卡（6 行）');
    expect(meta!.summary).not.toContain('先给结论');
    expect(meta!.summary).toContain('回收工');
    expect(meta!.options).toHaveLength(3);
    expect(meta!.options![0].label).toContain('方案A');
    expect(meta!.options![0].label).toContain('规则熔合型');
    expect(meta!.options![0].description).toContain('回收工');
    expect(meta!.options![0].prompt).toContain('方案A');
    expect(meta!.proceedPrompt).toBeUndefined();
  });

  it('拍板卡渲染并排选项：点选触发对应 prompt，锁定后不重复触发，Ctrl+Enter 不代选', () => {
    const onProceed = vi.fn();
    render(
      <InlinePlanProceedCard
        meta={{
          kind: 'decision',
          title: '拍板对比卡（6 行）',
          summary: '方案A：规则熔合；方案B：信仰领域；方案C：死考流。',
          options: [
            { label: '方案A · 规则熔合型', description: '重构末世规则', prompt: '我选方案A，请按它推进。' },
            { label: '方案B · 信仰领域型', description: '至高神生产外挂', prompt: '我选方案B，请按它推进。' },
          ],
        }}
        isActive={true}
        onProceed={onProceed}
      />,
    );

    expect(screen.queryByTestId('inline-plan-proceed-btn')).toBeNull();
    const buttons = screen.getAllByTestId('inline-plan-option-btn');
    expect(buttons).toHaveLength(2);

    fireEvent.keyDown(window, { key: 'Enter', ctrlKey: true });
    expect(onProceed).not.toHaveBeenCalled();

    fireEvent.click(buttons[1]);
    expect(onProceed).toHaveBeenCalledTimes(1);
    expect(onProceed).toHaveBeenCalledWith('我选方案B，请按它推进。');

    fireEvent.click(buttons[0]);
    expect(onProceed).toHaveBeenCalledTimes(1);
  });

  it('旧的质检补全分隔标题也能被跳过，不把过程旁白当标题', () => {
    const md = [
      '先给结论：按纪律必须先用 `` 逐本通读原文。',
      '### 金手指设计',
      '- 名称建议：残骸合成者',
      '---',
      '### 阶段一质检补全',
      '结论已出：补齐 3 套完整方案。',
      '### 方案A：规则熔合型「我能重构末世」',
      '概念一句话：末世天灾都是坏掉的规则。',
      '### 方案B：信仰领域型「末世里我是人族至高神」',
      '概念一句话：信仰领域。',
      '### 拍板对比卡（6 行）',
      '| 对比维度 | 方案A | 方案B |',
      '|---|---|---|',
      '| 一句话卖点 | 重构规则 | 至高神外挂 |',
      '拍板点：选定一套。',
    ].join('\n');
    const meta = extractPlanCardMeta(md);
    expect(meta).not.toBeNull();
    expect(meta!.kind).toBe('decision');
    expect(meta!.title).not.toContain('金手指设计');
    expect(meta!.options!.map((o) => o.label).join('|')).not.toContain('金手指设计');
  });
});
