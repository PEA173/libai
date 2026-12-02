/**
 * TitlePanel - 书名模块（方案七/八）
 *
 * - 最大 15 字硬限制：中文字符/英文字母/数字/标点均计 1 字，书名号《》不计入；
 * - 实时字数统计（如 12 / 15），达到 15 禁止继续输入；
 * - 书名可用户手动输入 / AI 生成（诊断后的优化候选即 AI 生成入口）；
 * - 商业化诊断：评级（不合格/合格/优秀）+ 检查项 + 直接优化候选（≤15 字）。
 */
import React, { useEffect, useState } from 'react';
import { Alert, Input, Button, Divider } from 'antd';
import { ThunderboltOutlined } from '@ant-design/icons';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { diagnoseThesis, type DiagnoseResult } from '@/api/thesis';
import { zhErr } from '@/api/client';
import { countTitleChars, truncateTitle } from '@/utils/textCount';
import BusinessDiagnosis, { DiagnosisLoading } from './BusinessDiagnosis';
import StageAiGenerateButton from './StageAiGenerateButton';

interface TitlePanelProps {
  project: IncubationProject;
  isDark?: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

const MAX_TITLE = 15;

export const TitlePanel: React.FC<TitlePanelProps> = ({ project, isDark: _isDark, autoSave }) => {
  const [title, setTitle] = useState(project.blueprint.title);
  const [diagnosing, setDiagnosing] = useState(false);
  const [result, setResult] = useState<DiagnoseResult | null>(null);
  const [diagError, setDiagError] = useState('');

  // 外部写入（如蓝图条编辑/采用候选）后回填
  useEffect(() => {
    setTitle(project.blueprint.title);
  }, [project.blueprint.title]);

  /** 恢复上次持久化的诊断结果（刷新不丢；用户重新诊断后覆盖；本次诊断失败时不得翻旧结果盖掉报错） */
  useEffect(() => {
    if (result || diagError) return;
    const saved = project.stage_contents.title?.fields?.diagnosis;
    if (!saved) return;
    try {
      const parsed = JSON.parse(saved) as Partial<DiagnoseResult>;
      if (parsed && parsed.rating && parsed.checks) {
        setResult({
          scope: parsed.scope ?? 'title',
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
  }, [project.stage_contents.title?.fields?.diagnosis, result, diagError]);

  const handleChange = (v: string) => {
    const next = truncateTitle(v, MAX_TITLE); // 硬限制：超过 15 字的部分丢弃
    setTitle(next);
    const bp = { title: next };
    autoSave.schedule({
      // 只提交被改字段：spread 整份 project.blueprint 会把同一防抖窗口内
      // 别的面板刚写入的字段（简介/作者）用渲染时快照盖回去。
      blueprint: bp,
      stage_contents: {
        ...project.stage_contents,
        title: { ...project.stage_contents.title, draft: next },
      },
    });
  };

  const handleDiagnose = async () => {
    const currentTitle = (title || project.blueprint.title || '').trim();
    if (!currentTitle) {
      setDiagError('请先输入书名再执行商业化诊断');
      return;
    }
    setDiagnosing(true);
    setResult(null);
    setDiagError('');
    try {
      await autoSave.flushNow();
      const res = await diagnoseThesis({
        scope: 'title',
        title: currentTitle,
        intro: project.blueprint.intro,
        channel: project.blueprint.channel,
        category: project.blueprint.category,
        genres: project.blueprint.core_genres,
        tags: project.blueprint.key_tags,
      });
      setResult(res);
      // 持久化诊断结果（刷新不丢）+ 卖点写回作品蓝图（仅原字段为空，不覆盖用户内容）
      autoSave.schedule({
        stage_contents: {
          ...project.stage_contents,
          title: {
            ...project.stage_contents.title,
            fields: {
              ...(project.stage_contents.title?.fields ?? {}),
              diagnosis: JSON.stringify({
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
          selling_point: project.blueprint.selling_point || (res.advice || '').slice(0, 200),
        },
      });
    } catch (err) {
      // 诊断失败必须写到脸上：以前静默返回 null，界面只剩一片空白
      console.error('商业诊断失败:', err);
      setDiagError(zhErr(err));
    } finally {
      setDiagnosing(false);
    }
  };

  /** 采用优化候选：写入书名（候选已由后端校验 ≤15 字，仍做前端兜底） */
  const handleAdopt = (candidate: string) => {
    const next = truncateTitle(candidate.replace(/[《》]/g, ''), MAX_TITLE);
    setTitle(next);
    setResult(null);
    // 采用后清除持久化诊断（避免挂载恢复旧结果）
    const fields = { ...(project.stage_contents.title?.fields ?? {}) };
    delete fields.diagnosis;
    autoSave.schedule(
      {
        blueprint: { title: next },
        stage_contents: {
          title: { ...project.stage_contents.title, draft: next, fields },
        },
      },
      { flush: true }
    );
  };

  const count = countTitleChars(title);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {/* 书名输入 + 实时计数 */}
      <div
        style={{
          borderRadius: 12,
          border: '1px solid var(--ds-border)',
          background: 'var(--ds-surface)',
          padding: '16px',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
          <span style={{ fontSize: 13.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
            书名（最大 15 字）
          </span>
          <span
            style={{
              fontSize: 12.5,
              fontWeight: 600,
              color: count >= MAX_TITLE ? 'var(--ds-error)' : 'var(--ds-text-secondary)',
            }}
          >
            {count} / {MAX_TITLE}
          </span>
          <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
            书名号《》不计入
          </span>
        </div>
        <Input
          size="large"
          value={title}
          placeholder="输入作品书名，如《黑暗西游》"
          onChange={(e) => handleChange(e.target.value)}
          onPressEnter={handleDiagnose}
          style={{
            borderRadius: 10,
            fontSize: 16,
            fontWeight: 600,
            background: 'var(--ds-surface)',
            color: 'var(--ds-text-primary)',
            borderColor: 'var(--ds-border)',
          }}
        />
        <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', marginTop: 8 }}>
          书名可以手动输入，也可以先用 AI 生成候选再从中选择（见下方「商业化诊断」的优化候选）。
        </div>
      </div>

      {/* AI 生成 + 商业诊断入口 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <StageAiGenerateButton project={project} autoSave={autoSave} stage="title" />
        <Button
          type="primary"
          icon={<ThunderboltOutlined />}
          loading={diagnosing}
          onClick={handleDiagnose}
          disabled={!project.blueprint.title.trim()}
          style={{ borderRadius: 8 }}
        >
          AI 商业诊断书名
        </Button>
        <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
          生成基于前面流程（来源/定位/分类/世界观/金手指等）；诊断评级：不合格 / 合格 / 优秀，可一键采用优化候选
        </span>
      </div>

      {diagnosing && <DiagnosisLoading isDark={_isDark} />}
      {!diagnosing && result && (
        <BusinessDiagnosis
          result={result}
          isDark={_isDark}
          title="书名商业化诊断"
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

      <Divider style={{ margin: '2px 0 0', borderColor: 'var(--ds-border)' }} />
      <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
        切换到其他阶段或离开页面时自动保存，书名实时同步到下方「作品当前蓝图」。
      </div>
    </div>
  );
};

export default TitlePanel;
