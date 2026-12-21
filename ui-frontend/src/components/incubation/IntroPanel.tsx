/**
 * IntroPanel - 作品简介模块（方案九/十/十一）
 *
 * - 最大 500 字硬限制，实时计数（如 372 / 500），达到 500 禁止继续输入；
 * - AI 生成超长时自动压缩/重写（后端生成候选 ≤500 字，前端兜底截断）；
 * - 简介商业化诊断：书名扩充度/核心卖点/情绪缺口/情绪满足/读者期待/自嗨/劝退/剧透/一致性；
 * - 书名—简介联动诊断：书名承诺 → 简介兑现 → 简介期待 → 符合实际故事。
 */
import React, { useEffect, useState } from 'react';
import { Alert, Input, Button } from 'antd';
import { ThunderboltOutlined, LinkOutlined } from '@ant-design/icons';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { diagnoseThesis, type DiagnoseResult } from '@/api/thesis';
import { zhErr } from '@/api/client';
import { countChars } from '@/utils/textCount';
import BusinessDiagnosis, { DiagnosisLoading } from './BusinessDiagnosis';
import { SHORT_LEAD_BANNED_TERMS, isLeadFlat, leadConflictSignals, leadHookSignals } from '@/utils/incubationCheck';
import StageAiGenerateButton from './StageAiGenerateButton';

interface IntroPanelProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

const MAX_INTRO_LONG = 500;
const MAX_LEAD_SHORT = 300;

export const IntroPanel: React.FC<IntroPanelProps> = ({ project, isDark, autoSave }) => {
  const isShort = project.blueprint?.story_length === 'short';
  const maxLen = isShort ? MAX_LEAD_SHORT : MAX_INTRO_LONG;
  const initialText = isShort ? (project.blueprint.lead || project.blueprint.intro || '') : project.blueprint.intro;
  const [intro, setIntro] = useState(initialText);
  const [diagnosing, setDiagnosing] = useState<'intro' | 'linkage' | null>(null);
  const [result, setResult] = useState<DiagnoseResult | null>(null);
  const [diagError, setDiagError] = useState('');

  useEffect(() => {
    setIntro(isShort ? (project.blueprint.lead || project.blueprint.intro || '') : project.blueprint.intro);
  }, [isShort, project.blueprint.lead, project.blueprint.intro]);

  /** 恢复上次持久化的诊断结果（刷新不丢；用户重新诊断后覆盖；本次诊断失败时不得翻旧结果盖掉报错） */
  useEffect(() => {
    if (result || diagError) return;
    const saved = project.stage_contents.intro?.fields?.diagnosis;
    if (!saved) return;
    try {
      const parsed = JSON.parse(saved) as Partial<DiagnoseResult>;
      if (parsed && parsed.rating && parsed.checks) {
        setResult({
          scope: parsed.scope ?? 'intro',
          rating: parsed.rating,
          checks: parsed.checks,
          candidates: Array.isArray(parsed.candidates) ? parsed.candidates : [],
          advice: parsed.advice ?? '',
          degraded: !!parsed.degraded,
        });
      }
    } catch {
      /* 损坏的历史诊断数据直接忽略 */
    }
  }, [project.stage_contents.intro?.fields?.diagnosis, result, diagError]);

  const handleChange = (v: string) => {
    const next = v.slice(0, maxLen); // 硬限制：短篇导语 300 字 / 长篇简介 500 字
    setIntro(next);
    autoSave.schedule({
      blueprint: isShort ? { lead: next, intro: next } : { intro: next },
      stage_contents: {
        intro: { ...project.stage_contents.intro, draft: next },
      },
    });
  };

  const handleDiagnose = async (scope: 'intro' | 'linkage') => {
    const currentIntro = (intro || (isShort ? project.blueprint.lead : '') || project.blueprint.intro || '').trim();
    if (!currentIntro) {
      setDiagError(isShort ? '请先输入开篇导语再执行诊断' : '请先输入作品简介再执行商业化诊断');
      return;
    }
    setDiagnosing(scope);
    setResult(null);
    setDiagError('');
    try {
      await autoSave.flushNow();
      const res = await diagnoseThesis({
        scope,
        title: project.blueprint.title,
        intro: currentIntro,
        channel: project.blueprint.channel,
        category: project.blueprint.category,
        genres: project.blueprint.core_genres,
        tags: project.blueprint.key_tags,
        story_length: isShort ? 'short' : 'long',
      });
      setResult(res);
      // 持久化诊断结果（刷新不丢）；不再把 advice 塞进无 UI 的 story_core
      autoSave.schedule({
        stage_contents: {
          ...project.stage_contents,
          intro: {
            ...project.stage_contents.intro,
            fields: {
              ...(project.stage_contents.intro?.fields ?? {}),
              diagnosis: JSON.stringify({
                scope,
                rating: res.rating,
                checks: res.checks,
                candidates: res.candidates ?? [],
                advice: res.advice,
                degraded: res.degraded,
              }),
            },
          },
        },
      });
    } catch (err) {
      // 诊断失败必须写到脸上：以前静默返回 null，界面停在「正在诊断…」然后一片空白
      console.error('商业诊断失败:', err);
      setDiagError(zhErr(err));
    } finally {
      setDiagnosing(null);
    }
  };

  /** 采用优化候选：写入导语/简介 */
  const handleAdopt = (candidate: string) => {
    const next = candidate.slice(0, maxLen);
    setIntro(next);
    setResult(null);
    const fields = { ...(project.stage_contents.intro?.fields ?? {}) };
    delete fields.diagnosis;
    autoSave.schedule(
      {
        blueprint: isShort ? { lead: next, intro: next } : { intro: next },
        stage_contents: {
          intro: { ...project.stage_contents.intro, draft: next, fields },
        },
      },
      { flush: true }
    );
  };

  const count = countChars(intro);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {/* 导语 / 简介输入 + 实时计数 */}
      <div
        style={{
          borderRadius: 12,
          border: '1px solid var(--ds-border-light)',
          background: 'var(--ds-surface)',
          padding: '16px',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
          <span style={{ fontSize: 13.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
            {isShort ? `开篇导语（建议 100~${maxLen} 字）` : `作品简介（最大 ${maxLen} 字）`}
          </span>
          <span
            style={{
              fontSize: 12.5,
              fontWeight: 600,
              color: count >= maxLen ? 'var(--ds-error)' : 'var(--ds-text-tertiary)',
            }}
          >
            {count} / {maxLen}
          </span>
        </div>
        <Input.TextArea
          value={intro}
          onChange={(e) => handleChange(e.target.value)}
          placeholder={
            isShort
              ? '用第一人称直接抛极端冲突与悬念钩子（作为完整短篇的开篇引子，不是长篇简介）：\n例：楼房起火，邻居妹妹要坐电梯逃命……再睁眼，看着她往电梯跑过去时，我没再拦她。'
              : '用 500 字内讲清楚：这本书讲什么、主角是谁、最吸引人的卖点是什么。\n可参考书名/分类/流派/标签生成，内容自动保存。'
          }
          autoSize={{ minRows: isShort ? 6 : 8, maxRows: 20 }}
          style={{
            borderRadius: 10,
            fontSize: 13.5,
            lineHeight: 1.8,
            background: 'var(--ds-surface)',
            color: 'var(--ds-text-primary)',
            borderColor: 'var(--ds-border)',
          }}
        />
        <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', marginTop: 8 }}>
          {isShort
            ? '导语直接作为短篇正文开篇（无编号），前三句直给极端冲突，最后一句卡死悬念/反转点。'
            : 'AI 生成超长时会自动压缩/重写至 500 字内再展示。'}
        </div>
        {isShort && intro.trim() && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 2, marginTop: 6, fontSize: 12 }}>
            {count < 100 && <span style={{ color: 'var(--ds-error)' }}>✕ 偏短：{count}/100 字起（检查没过，不能继续）</span>}
            {SHORT_LEAD_BANNED_TERMS.filter((t) => intro.includes(t)).length > 0 && (
              <span style={{ color: 'var(--ds-error)' }}>
                ✕ 含长篇套话「{SHORT_LEAD_BANNED_TERMS.filter((t) => intro.includes(t)).join('」「')}」（检查没过，不能继续）
              </span>
            )}
            {((intro.match(/我/g) ?? []).length < 2 || !intro.slice(0, 30).includes('我')) && (
              <span style={{ color: 'var(--ds-error)' }}>✕ 须第一人称「我」至少 2 次且前 30 字内出现（检查没过，不能继续）</span>
            )}
            {isLeadFlat(intro) && (
              <span style={{ color: 'var(--ds-error)' }}>✕ 未检出强冲突与反转钩子信号（疑似流水账，检查没过）：前三句直给贴身压迫，末句卡证据底牌/悬念</span>
            )}
            {!isLeadFlat(intro) && (leadConflictSignals(intro).length === 0 || leadHookSignals(intro).length === 0) && (
              <span style={{ color: 'var(--ds-warning)' }}>! 冲突/钩子信号只检出一类——强冲突无法机械判定，请人工确认贴身压迫与末句悬念</span>
            )}
            {count >= 100 && SHORT_LEAD_BANNED_TERMS.every((t) => !intro.includes(t)) &&
              (intro.match(/我/g) ?? []).length >= 2 && intro.slice(0, 30).includes('我') && !isLeadFlat(intro) && (
              <span style={{ color: 'var(--ds-success)' }}>✓ 导语基本检查已过（只查字面信号，强冲突仍需人工/AI 判断）</span>
            )}
          </div>
        )}
        {!isShort && (
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, marginTop: 12 }}>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: 'var(--ds-text-secondary)' }}>
              一句话概念（可选，进转书）
              <Input
                value={project.blueprint.one_liner || ''}
                onChange={(e) => autoSave.schedule({ blueprint: { one_liner: e.target.value } })}
                placeholder="一句话说清这本书的钩子"
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: 'var(--ds-text-secondary)' }}>
              目标读者（可选，进转书）
              <Input
                value={project.blueprint.target_reader || ''}
                onChange={(e) => autoSave.schedule({ blueprint: { target_reader: e.target.value } })}
                placeholder="如：喜欢种田经营的男频读者"
              />
            </label>
          </div>
        )}
      </div>

      {/* AI 生成 + 诊断入口 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <StageAiGenerateButton project={project} autoSave={autoSave} stage="intro" />
        <Button
          type="primary"
          icon={<ThunderboltOutlined />}
          loading={diagnosing === 'intro'}
          onClick={() => handleDiagnose('intro')}
          disabled={!intro.trim()}
          style={{ borderRadius: 8 }}
        >
          {isShort ? 'AI 诊断开篇导语' : 'AI 商业诊断简介'}
        </Button>
        <Button
          icon={<LinkOutlined />}
          loading={diagnosing === 'linkage'}
          onClick={() => handleDiagnose('linkage')}
          disabled={!intro.trim() || !project.blueprint.title.trim()}
          style={{ borderRadius: 8 }}
        >
          {isShort ? '标题—导语一致性诊断' : '书名—简介一致性诊断'}
        </Button>
        <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
          {isShort
            ? '检查标题悬念 → 导语开篇钩子是否立刻拉满第一人称冲突'
            : '检查书名承诺 → 简介兑现 → 期待是否符合实际故事'}
        </span>
      </div>

      {diagnosing && <DiagnosisLoading isDark={isDark} />}
      {!diagnosing && result && (
        <BusinessDiagnosis
          result={result}
          isDark={isDark}
          title={
            result.scope === 'linkage'
              ? (isShort ? '标题—导语联动诊断' : '书名—简介联动诊断')
              : (isShort ? '开篇导语诊断' : '简介商业化诊断')
          }
          onAdopt={handleAdopt}
        />
      )}
      {!diagnosing && !result && !!diagError && (
        <Alert
          type="error"
          showIcon
          description={`商业诊断失败：${diagError}`}
          style={{ borderRadius: 8, fontSize: 12.5 }}
        />
      )}
    </div>
  );
};

export default IntroPanel;
