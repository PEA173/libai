/**
 * IntroPanel - 作品简介模块（方案九/十/十一）
 *
 * - 最大 500 字硬限制，实时计数（如 372 / 500），达到 500 禁止继续输入；
 * - AI 生成超长时自动压缩/重写（后端生成候选 ≤500 字，前端兜底截断）；
 * - 简介商业化诊断：书名扩充度/核心卖点/情绪缺口/情绪满足/读者期待/自嗨/劝退/剧透/一致性；
 * - 书名—简介联动诊断：书名承诺 → 简介兑现 → 简介期待 → 符合实际故事。
 */
import React, { useEffect, useState } from 'react';
import { Alert, Input, Button, Divider } from 'antd';
import { ThunderboltOutlined, LinkOutlined } from '@ant-design/icons';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { diagnoseThesis, type DiagnoseResult } from '@/api/thesis';
import { zhErr } from '@/api/client';
import { countChars } from '@/utils/textCount';
import BusinessDiagnosis, { DiagnosisLoading } from './BusinessDiagnosis';
import StageAiGenerateButton from './StageAiGenerateButton';

interface IntroPanelProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

const MAX_INTRO = 500;

export const IntroPanel: React.FC<IntroPanelProps> = ({ project, isDark, autoSave }) => {
  const [intro, setIntro] = useState(project.blueprint.intro);
  const [diagnosing, setDiagnosing] = useState<'intro' | 'linkage' | null>(null);
  const [result, setResult] = useState<DiagnoseResult | null>(null);
  const [diagError, setDiagError] = useState('');

  useEffect(() => {
    setIntro(project.blueprint.intro);
  }, [project.blueprint.intro]);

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
    const next = v.slice(0, MAX_INTRO); // 硬限制：超过 500 字丢弃
    setIntro(next);
    autoSave.schedule({
      blueprint: { intro: next },
      stage_contents: {
        intro: { ...project.stage_contents.intro, draft: next },
      },
    });
  };

  const handleDiagnose = async (scope: 'intro' | 'linkage') => {
    const currentIntro = (intro || project.blueprint.intro || '').trim();
    if (!currentIntro) {
      setDiagError('请先输入作品简介再执行商业化诊断');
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
      });
      setResult(res);
      // 持久化诊断结果（刷新不丢）+ 故事核心写回作品蓝图（仅原字段为空，不覆盖用户内容）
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
        blueprint: {
          story_core: project.blueprint.story_core || (res.advice || '').slice(0, 200),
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

  /** 采用优化候选：写入简介（候选已由后端校验 ≤500 字，前端兜底截断） */
  const handleAdopt = (candidate: string) => {
    const next = candidate.slice(0, MAX_INTRO);
    setIntro(next);
    setResult(null);
    // 采用后清除持久化诊断（避免挂载恢复旧结果）
    const fields = { ...(project.stage_contents.intro?.fields ?? {}) };
    delete fields.diagnosis;
    autoSave.schedule(
      {
        blueprint: { intro: next },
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
      {/* 简介输入 + 实时计数 */}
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
            作品简介（最大 500 字）
          </span>
          <span
            style={{
              fontSize: 12.5,
              fontWeight: 600,
              color: count >= MAX_INTRO ? 'var(--ds-error)' : 'var(--ds-text-tertiary)',
            }}
          >
            {count} / {MAX_INTRO}
          </span>
        </div>
        <Input.TextArea
          value={intro}
          onChange={(e) => handleChange(e.target.value)}
          placeholder={
            '用 500 字内讲清楚：这本书讲什么、主角是谁、最吸引人的卖点是什么。\n可参考书名/分类/流派/标签生成，内容自动保存。'
          }
          autoSize={{ minRows: 8, maxRows: 20 }}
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
          AI 生成超长时会自动压缩/重写至 500 字内再展示。
        </div>
      </div>

      {/* AI 生成 + 诊断入口 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <StageAiGenerateButton project={project} autoSave={autoSave} stage="intro" />
        <Button
          type="primary"
          icon={<ThunderboltOutlined />}
          loading={diagnosing === 'intro'}
          onClick={() => handleDiagnose('intro')}
          disabled={!project.blueprint.intro.trim()}
          style={{ borderRadius: 8 }}
        >
          AI 商业诊断简介
        </Button>
        <Button
          icon={<LinkOutlined />}
          loading={diagnosing === 'linkage'}
          onClick={() => handleDiagnose('linkage')}
          disabled={!project.blueprint.intro.trim() || !project.blueprint.title.trim()}
          style={{ borderRadius: 8 }}
        >
          书名—简介一致性诊断
        </Button>
        <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
          检查书名承诺 → 简介兑现 → 期待是否符合实际故事
        </span>
      </div>

      {diagnosing && <DiagnosisLoading isDark={isDark} />}
      {!diagnosing && result && (
        <BusinessDiagnosis
          result={result}
          isDark={isDark}
          title={result.scope === 'linkage' ? '书名—简介联动诊断' : '简介商业化诊断'}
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

      <Divider style={{ margin: '2px 0 0', borderColor: 'var(--ds-separator)' }} />
      <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
        切换到其他阶段或离开页面时自动保存，简介实时同步到下方「作品当前蓝图」。
      </div>
    </div>
  );
};

export default IntroPanel;
