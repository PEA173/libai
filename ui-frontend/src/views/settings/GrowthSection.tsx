/**
 * Aris P5 · 成长中心
 *
 * 设置「模型与 Agent」下的巩固/补全/成长评估面：每日巩固报告、
 * 缺口待确认（假设确认前不作事实）、验收指标卡、固定回放结果。
 * 亮色对齐 MemoryCenterSection（antd Card/Tag + --ds-text-primary）。
 * 后端 router 未注册进 main.py 前接口会 404，本页如实报错不假装有数据。
 */
import { useCallback, useEffect, useState } from 'react';
import { Alert, Button, Card, Space, Spin, Tag, Typography, message } from 'antd';
import {
  growthCenterApi,
  type ConsolidationReport,
  type GapQuestion,
  type GrowthMetrics,
  type Hypothesis,
  type MemoryGap,
  type ReplayCase,
  type ReplayReport,
} from '@/api/growthCenter';

const { Text, Paragraph } = Typography;

const GAP_LABEL: Record<string, string> = {
  author_profile_empty: '作者档案缺项',
  capsule_section_empty: '记忆摘要缺一段',
  entity_no_alias: '实体缺别名',
  entity_no_status: '实体缺状态',
  foreshadow_no_window: '伏笔无回收窗口',
  memory_no_source: '记忆无来源',
};

const METRIC_LABEL: Array<[keyof GrowthMetrics, string]> = [
  ['recall_correction_rate', '召回纠正率'],
  ['candidate_acceptance_rate', '候选接受率'],
  ['hypothesis_acceptance_rate', '待确认接受率'],
  ['conflict_ratio', '冲突比例'],
  ['expired_ratio', '过期比例'],
  ['persona_rollback_rate', '人设回滚率'],
];

function formatTime(epochSeconds: number): string {
  if (!epochSeconds) return '';
  return new Date(epochSeconds * 1000).toLocaleString('zh-CN', { hour12: false });
}

/* 内部 ID 不直出：novel:<id>/project:<id>/global 换成人话（B33） */
export function humanizeScopeText(text: string): string {
  return text
    .replace(/novel:[\w-]+/g, '这部作品')
    .replace(/project:[\w-]+/g, '这个孵化项目')
    .replace(/fusion:[\w-]+/g, '这次熔炼')
    .replace(/\bglobal\b/g, '全局')
    .replace(/胶囊/g, '记忆摘要');
}

function metricText(metrics: GrowthMetrics | null, key: keyof GrowthMetrics): string {
  const metric = metrics?.[key];
  if (!metric || typeof metric !== 'object') return '暂无数据';
  if (metric.value === null) return '暂无数据';
  return `${(metric.value * 100).toFixed(1)}%（${metric.numerator}/${metric.denominator}）`;
}

export default function GrowthSection() {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [reports, setReports] = useState<ConsolidationReport[]>([]);
  const [gaps, setGaps] = useState<MemoryGap[]>([]);
  const [questions, setQuestions] = useState<GapQuestion[]>([]);
  const [skipped, setSkipped] = useState<string[]>([]);
  const [hypotheses, setHypotheses] = useState<Hypothesis[]>([]);
  const [metrics, setMetrics] = useState<GrowthMetrics | null>(null);
  const [cases, setCases] = useState<ReplayCase[]>([]);
  const [replay, setReplay] = useState<ReplayReport | null>(null);
  const [replayNote, setReplayNote] = useState('');
  const [growthMarkdown, setGrowthMarkdown] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [cons, gapRes, hypRes, metricRes, caseRes] = await Promise.all([
        growthCenterApi.consolidationReports(),
        growthCenterApi.gaps(),
        growthCenterApi.hypotheses('pending'),
        growthCenterApi.metrics(),
        growthCenterApi.replayCases(),
      ]);
      setReports(cons.reports || []);
      setGaps(gapRes.gaps || []);
      setQuestions(gapRes.questions || []);
      setSkipped(gapRes.skipped || []);
      setHypotheses(hypRes.hypotheses || []);
      setMetrics(metricRes.metrics || null);
      setCases(caseRes.cases || []);
    } catch (e) {
      setError(
        e instanceof Error
          ? `成长自检加载失败：${e.message}（后端 router 未注册时会出现此提示）`
          : '成长自检加载失败',
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const runConsolidation = async () => {
    setBusy('consolidation');
    try {
      const { report } = await growthCenterApi.runConsolidation();
      message.success(
        `整理完成：合并 ${report.counts.merged} · 冲突建议 ${report.counts.conflicts}` +
          ` · 过期 ${report.counts.expired} · 新主题 ${report.counts.topics_created}`,
      );
      await load();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '整理失败');
    } finally {
      setBusy('');
    }
  };

  const decideHypothesis = async (hyp: Hypothesis, accept: boolean) => {
    setBusy(hyp.id);
    try {
      if (accept) {
        await growthCenterApi.acceptHypothesis(hyp.id);
        message.success('已接受，转为正式记忆条目');
      } else {
        await growthCenterApi.rejectHypothesis(hyp.id);
        message.success('已拒绝');
      }
      setHypotheses((prev) => prev.filter((h) => h.id !== hyp.id));
    } catch (e) {
      message.error(e instanceof Error ? e.message : '操作失败');
    } finally {
      setBusy('');
    }
  };

  const runReplay = async () => {
    setBusy('replay');
    try {
      const res = await growthCenterApi.runReplay({});
      setReplay(res.replay);
      setReplayNote(res.note || '');
      if (res.cases) setCases(res.cases);
    } catch (e) {
      message.error(e instanceof Error ? e.message : '检查运行失败');
    } finally {
      setBusy('');
    }
  };

  const generateReport = async () => {
    setBusy('report');
    try {
      const { report } = await growthCenterApi.generateReport();
      setGrowthMarkdown(report.markdown);
      message.success('成长报告已生成');
    } catch (e) {
      message.error(e instanceof Error ? e.message : '报告生成失败');
    } finally {
      setBusy('');
    }
  };

  if (loading) {
    return (
      <div style={{ padding: 32, textAlign: 'center' }}>
        <Spin /> <Text type="secondary">正在加载…</Text>
      </div>
    );
  }

  const latest = reports[0];

  return (
    <div>
      {error ? <Alert type="warning" showIcon message={error} style={{ marginBottom: 12 }} /> : null}

      <Card
        size="small"
        title="自检指标"
        style={{ marginBottom: 12 }}
        extra={
          <Button size="small" loading={busy === 'report'} onClick={() => void generateReport()}>
            导出成长报告
          </Button>
        }
      >
        {METRIC_LABEL.every(([key]) => metricText(metrics, key) === '暂无数据') ? (
          <Text type="secondary">暂无自检数据（记忆条目 {metrics?.registry_total ?? 0} 条，用起来后这里会显示召回与确认情况）。</Text>
        ) : (
          <Space wrap>
            {METRIC_LABEL.filter(([key]) => metricText(metrics, key) !== '暂无数据').map(([key, label]) => (
              <Tag key={key}>{label} {metricText(metrics, key)}</Tag>
            ))}
            <Text type="secondary">记忆条目 {metrics?.registry_total ?? 0} 条</Text>
          </Space>
        )}
        {growthMarkdown ? (
          <pre
            style={{
              margin: '12px 0 0', whiteSpace: 'pre-wrap', wordBreak: 'break-word',
              fontFamily: 'inherit', fontSize: 13, lineHeight: 1.7,
              color: 'var(--ds-text-primary)',
            }}
          >
            {growthMarkdown}
          </pre>
        ) : null}
      </Card>

      <Card
        size="small"
        title="自动整理"
        style={{ marginBottom: 12 }}
        extra={
          <Button
            size="small"
            type="primary"
            loading={busy === 'consolidation'}
            onClick={() => void runConsolidation()}
          >
            立即整理
          </Button>
        }
      >
        {latest ? (
          <Space direction="vertical" size={6} style={{ width: '100%' }}>
            <Space wrap>
              <Tag>扫描 {latest.counts.scanned}</Tag>
              <Tag color="green">合并重复 {latest.counts.merged}</Tag>
              <Tag color={latest.counts.conflicts ? 'orange' : 'default'}>
                冲突建议 {latest.counts.conflicts}（新 {latest.counts.conflicts_new}）
              </Tag>
              <Tag>过期清理 {latest.counts.expired}</Tag>
              <Tag color="blue">主题记忆 +{latest.counts.topics_created}</Tag>
              <Text type="secondary">
                {latest.trigger === 'scheduled' ? '调度' : '手动'} · {formatTime(latest.run_at)}
              </Text>
            </Space>
            {(latest.details.conflicts || []).map((c) => (
              <Paragraph key={`${c.newer_id}-${c.older_id}`} type="secondary" style={{ margin: 0 }}>
                冲突待裁决：{c.reason}，建议新条目取代旧条目
                （未自动改状态）。
              </Paragraph>
            ))}
            {(latest.details.topics || []).map((t) => (
              <Paragraph key={t.topic_id} type="secondary" style={{ margin: 0 }}>
                主题记忆由 {t.source_ids.length} 条碎片聚合，来源可查。
              </Paragraph>
            ))}
          </Space>
        ) : (
          <Text type="secondary">还没有整理记录，点右上角「立即整理」跑第一轮。</Text>
        )}
      </Card>

      <Card size="small" title="拿不准的，先问你" style={{ marginBottom: 12 }}>
        {skipped.length ? (
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 12 }}
            message={`以下几项暂未检查，已跳过不猜：${[...new Set(skipped.map((t) => GAP_LABEL[t] || '其他'))].join('；')}`}
          />
        ) : null}
        {questions.length ? (
          <Space direction="vertical" size={4} style={{ width: '100%', marginBottom: 12 }}>
            <Text strong>想问你的（限量）</Text>
            {questions.map((q) => (
              <Paragraph key={q.gap_id} style={{ margin: 0 }}>
                <Tag>{GAP_LABEL[q.type] || '待确认'}</Tag> {humanizeScopeText(q.question)}
              </Paragraph>
            ))}
          </Space>
        ) : null}
        {hypotheses.length ? (
          <Space direction="vertical" size={8} style={{ width: '100%' }}>
            {hypotheses.map((hyp) => (
              <Card key={hyp.id} size="small">
                <Space wrap>
                  <Tag color="orange">待确认 · 确认前不当事实</Tag>
                  <Tag>{hyp.scope_key === 'global' ? '全局记忆' : hyp.scope_key.startsWith('novel:') ? '作品记忆' : hyp.scope_key.startsWith('project:') ? '项目记忆' : '记忆'}</Tag>
                  <Text type="secondary">把握 {(hyp.confidence * 100).toFixed(0)}%</Text>
                </Space>
                <Paragraph style={{ margin: '6px 0 0' }}>{humanizeScopeText(hyp.statement)}</Paragraph>
                <Paragraph type="secondary" style={{ margin: '4px 0 8px' }}>
                  依据：{humanizeScopeText(hyp.basis.join('；')) || '无'}
                </Paragraph>
                <Space>
                  <Button
                    size="small"
                    type="primary"
                    loading={busy === hyp.id}
                    onClick={() => void decideHypothesis(hyp, true)}
                  >
                    确认是事实
                  </Button>
                  <Button size="small" loading={busy === hyp.id} onClick={() => void decideHypothesis(hyp, false)}>
                    拒绝
                  </Button>
                </Space>
              </Card>
            ))}
          </Space>
        ) : questions.length || gaps.length || skipped.length ? null : (
          <Text type="secondary">暂无待确认事项。</Text>
        )}
        {gaps.length ? (
          <Paragraph type="secondary" style={{ margin: '12px 0 0' }}>
            待补共 {gaps.length} 项：
            {Object.entries(
              gaps.reduce<Record<string, number>>((acc, g) => {
                acc[g.type] = (acc[g.type] || 0) + 1;
                return acc;
              }, {}),
            )
              .map(([type, n]) => `${GAP_LABEL[type] || '其他'} ${n}`)
              .join(' · ')}
          </Paragraph>
        ) : null}
      </Card>

      <Card
        size="small"
        title="回放检查"
        extra={
          <Button size="small" loading={busy === 'replay'} onClick={() => void runReplay()}>
            运行检查
          </Button>
        }
      >
        {replayNote ? (
          <Alert type="info" showIcon message={replayNote} style={{ marginBottom: 12 }} />
        ) : null}
        {replay ? (
          <Space direction="vertical" size={4} style={{ width: '100%' }}>
            <Text strong>
              通过 {replay.passed}/{replay.total} 题
            </Text>
            {replay.results.map((r) => (
              <Paragraph key={r.case_id} style={{ margin: 0 }}>
                <Tag color={r.passed ? 'green' : 'red'}>{r.passed ? '通过' : '失败'}</Tag>
                {r.title}
                {r.failures.length ? (
                  <Text type="secondary"> — {r.failures.join('；')}</Text>
                ) : null}
              </Paragraph>
            ))}
          </Space>
        ) : cases.length ? (
          <Space direction="vertical" size={4} style={{ width: '100%' }}>
            {cases.map((c) => (
              <Paragraph key={c.id} style={{ margin: 0 }}>
                <Tag>{c.category}</Tag> {c.title}
                <Text type="secondary"> — {c.prompt}</Text>
              </Paragraph>
            ))}
          </Space>
        ) : (
          <Text type="secondary">暂无检查题。</Text>
        )}
      </Card>
    </div>
  );
}
