/**
 * TitlePanel - 书名模块（方案七/八）
 *
 * - 最大 15 字硬限制：中文字符/英文字母/数字/标点均计 1 字，书名号《》不计入；
 * - 实时字数统计（如 12 / 15），达到 15 禁止继续输入；
 * - 书名可用户手动输入 / AI 生成（诊断后的优化候选即 AI 生成入口）；
 * - 商业化诊断：评级（不合格/合格/优秀）+ 检查项 + 直接优化候选（≤15 字）。
 */
import React, { useEffect, useMemo, useState } from 'react';
import { Alert, Input, Button, Select } from 'antd';
import { ThunderboltOutlined } from '@ant-design/icons';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { diagnoseThesis, type DiagnoseResult } from '@/api/thesis';
import { aiClient } from '@/api/client';
import { zhErr } from '@/api/client';
import { countTitleChars, truncateTitle } from '@/utils/textCount';
import BusinessDiagnosis, { DiagnosisLoading } from './BusinessDiagnosis';
import StageAiGenerateButton from './StageAiGenerateButton';

interface TitlePanelProps {
  project: IncubationProject;
  isDark?: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

const MAX_TITLE_LONG = 15;
const MAX_TITLE_SHORT = 25;

export const TitlePanel: React.FC<TitlePanelProps> = ({ project, isDark: _isDark, autoSave }) => {
  const isShort = project.blueprint?.story_length === 'short';
  const maxTitle = isShort ? MAX_TITLE_SHORT : MAX_TITLE_LONG;
  const [title, setTitle] = useState(project.blueprint.title);
  const [diagnosing, setDiagnosing] = useState(false);
  const [result, setResult] = useState<DiagnoseResult | null>(null);
  const [diagError, setDiagError] = useState('');
  /** 本轮出几条：3/6/12，与后端 TITLE_COUNT_ALLOWED 三档对齐 */
  const [titleCount, setTitleCount] = useState(12);
  // 40簇线C · 书名读者投票：候选一行一个，虚拟读者（榜池画像）投票排名；
  // 语料/模型不可用时后端明示 unavailable，不造票。
  const [voteCandidates, setVoteCandidates] = useState('');
  const [voting, setVoting] = useState(false);
  const [voteResult, setVoteResult] = useState<any>(null);
  const [voteError, setVoteError] = useState('');
  const handleVote = async () => {
    const titles = voteCandidates.split('\n').map((t) => t.trim()).filter(Boolean);
    if (titles.length < 2) { setVoteError('至少填 2 个候选书名（一行一个）再投票'); return; }
    setVoting(true); setVoteError(''); setVoteResult(null);
    try {
      const res: any = await aiClient.post('/incubate/title/vote', {
        candidates: titles.map((t) => ({ title: t })),
        brief: { category: project.blueprint.category || project.blueprint.genre || '' },
        mode: 'title_only',
      });
      const data = res?.data ?? res;
      if (data?.unavailable) {
        setVoteError(`这次投不了：${data.unavailable.detail || data.unavailable.reason || '投票不可用'}（没有生成任何票数）`);
      } else {
        setVoteResult(data);
      }
    } catch (e: any) {
      setVoteError(`投票失败：${e?.message || '请求异常'}（没有生成任何票数）`);
    } finally { setVoting(false); }
  };

  const titleOptions = useMemo(
    () => ({
      fuse: false,
      titleCount,
    }),
    [titleCount]
  );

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
    const next = truncateTitle(v, maxTitle); // 硬限制：短篇 25 字 / 长篇 15 字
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
        intro: isShort ? (project.blueprint.lead || project.blueprint.intro) : project.blueprint.intro,
        channel: project.blueprint.channel,
        category: project.blueprint.category,
        genres: project.blueprint.core_genres,
        tags: project.blueprint.key_tags,
        story_length: isShort ? 'short' : 'long',
      });
      setResult(res);
      // 持久化诊断结果（刷新不丢）；不再把 advice 塞进无 UI 的 selling_point（看不见字段不自动塞值）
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
      });
    } catch (err) {
      // 诊断失败必须写到脸上：以前静默返回 null，界面只剩一片空白
      console.error('商业诊断失败:', err);
      setDiagError(zhErr(err));
    } finally {
      setDiagnosing(false);
    }
  };

  /** 采用优化候选：写入书名/标题（短篇 ≤25 字 / 长篇 ≤15 字，前端兜底） */
  const handleAdopt = (candidate: string) => {
    const next = truncateTitle(candidate.replace(/[《》]/g, ''), maxTitle);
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
            {isShort ? `短篇标题（最大 ${maxTitle} 字）` : `书名（最大 ${maxTitle} 字）`}
          </span>
          <span
            style={{
              fontSize: 12.5,
              fontWeight: 600,
              color: count >= maxTitle ? 'var(--ds-error)' : 'var(--ds-text-secondary)',
            }}
          >
            {count} / {maxTitle}
          </span>
          <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
            {isShort ? '公式 16~25 字：人物关系+核心事件+情绪结果（AI 候选偏离公式不进推荐）' : '书名号《》不计入'}
          </span>
        </div>
        <Input
          size="large"
          value={title}
          placeholder={
            isShort
              ? '输入短篇爆款标题，如：火灾时，邻居妹妹要坐电梯逃命'
              : '输入作品书名，如《黑暗西游》'
          }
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
          {isShort
            ? '短篇标题可手动输入，或先用 AI 按盐选/番茄短篇爆款公式生成候选后一键采纳。'
            : '书名可以手动输入，也可以先用 AI 生成候选再从中选择（见下方「商业化诊断」的优化候选）。'}
        </div>
      </div>

      {/* AI 生成 + 商业诊断入口 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <StageAiGenerateButton
          project={project}
          autoSave={autoSave}
          stage="title"
          titleOptions={titleOptions}
        />
        <Button
          type="primary"
          icon={<ThunderboltOutlined />}
          loading={diagnosing}
          onClick={handleDiagnose}
          disabled={!project.blueprint.title.trim()}
          style={{ borderRadius: 8 }}
        >
          {isShort ? 'AI 诊断短篇标题' : 'AI 商业诊断书名'}
        </Button>
        <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
          {isShort
            ? '基于短篇题材、流派与标签生成（不依赖长篇世界观/金手指）；诊断后可一键采纳优化候选'
            : '生成基于创作来源与定位分类（此时世界观/金手指还没做，不假装已基于它们）；诊断评级：不合格 / 合格 / 优秀，可一键采用优化候选'}
        </span>
      </div>

      {/* AI 生成书名条数（爆款熔炉融合已移至上方「AI 围绕这段扩展」环节） */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        <span style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)' }}>AI 生成数量</span>
        <Select
          size="small"
          value={titleCount}
          onChange={(v) => setTitleCount(v)}
          style={{ width: 92 }}
          data-testid="title-count-select"
          options={[
            { value: 3, label: '3 条' },
            { value: 6, label: '6 条' },
            { value: 12, label: '12 条' },
          ]}
        />
        <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
          条数会写进提示词并按此截断，不多塞
        </span>
      </div>

      {/* 书名读者投票（候选纠结时用） */}
      <div style={{
        borderRadius: 12, border: '1px solid var(--ds-border)',
        background: 'var(--ds-surface)', padding: '16px',
      }}>
        <div style={{ fontSize: 13.5, fontWeight: 600, color: 'var(--ds-text-primary)', marginBottom: 6 }}>
          候选书名让读者投票
        </div>
        <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', marginBottom: 8 }}>
          一行一个候选（至少 2 个），虚拟读者按榜单读者画像投票并与本地结构分融合排名；语料或模型不可用时会明说，不会编票数。
        </div>
        <Input.TextArea
          rows={3}
          value={voteCandidates}
          onChange={(e) => setVoteCandidates(e.target.value)}
          placeholder={'候选书名一\n候选书名二\n候选书名三'}
          aria-label="候选书名（一行一个）"
        />
        <div style={{ marginTop: 8, display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <Button loading={voting} onClick={() => void handleVote()} style={{ borderRadius: 8 }}>
            开始投票
          </Button>
          {voteResult?.disclaimer ? (
            <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>{voteResult.disclaimer}</span>
          ) : null}
        </div>
        {voteError ? (
          <Alert type="warning" showIcon description={voteError}
            style={{ borderRadius: 8, fontSize: 12.5, marginTop: 8 }} />
        ) : null}
        {voteResult?.fusion?.length ? (
          <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 6 }}>
            {[...voteResult.fusion]
              .sort((a: any, b: any) => (a.rank ?? 99) - (b.rank ?? 99))
              .map((f: any, i: number) => (
                <div key={f.index ?? i} style={{
                  display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap',
                  fontSize: 12.5, color: 'var(--ds-text-primary)',
                }}>
                  <span style={{ fontWeight: 700 }}>{f.admitted === false ? '已排除' : `第 ${f.rank ?? i + 1} 名`}</span>
                  <span>{f.title}</span>
                  <span style={{ color: 'var(--ds-text-secondary)' }}>
                    {f.votes !== undefined ? `${f.votes} 票` : ''}
                    {f.final !== undefined && f.final !== null ? ` · 综合分 ${Number(f.final).toFixed(2)}` : ''}
                    {f.why ? ` · ${f.why}` : ''}
                  </span>
                  {f.admitted !== false ? (
                    <Button size="small" type="link" onClick={() => handleAdopt(f.title)}>
                      采用这个
                    </Button>
                  ) : null}
                </div>
              ))}
          </div>
        ) : null}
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
    </div>
  );
};

export default TitlePanel;
