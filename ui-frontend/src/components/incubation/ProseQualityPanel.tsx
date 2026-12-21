/**
 * ProseQualityPanel - 孵化成品质感黄牌（0 token 本地检测）
 *
 * 出现在两处：
 *   ① AI 生成预览弹窗——检的是**还没采纳**的那份预览文本（传 text），采纳前就能看到黄牌；
 *   ② 长篇第 6 步「孵化完成」检查之后，作为第三道门检全案。
 *
 * 为什么要有：机械门查"填没填"、AI 门查"自不自洽"。一部 25 处设定腔套话、抽象词密度
 * 是真人正文 5.4 倍的拼贴方案，两道门都给绿灯（2026-09-24 实测复盘）。这一条查的是
 * "新不新、实不实"。
 *
 * 口径：**只提示，不阻断**（用户拍定）。零 token，所以作者改完可以随时重跑。
 */
import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Button, Tag, Tooltip } from 'antd';
import { AuditOutlined, ReloadOutlined } from '@ant-design/icons';
import type { IncubationProject } from '@/types/incubation';
import { proseCheck, type ProseQualityCard, type ProseQualityResult } from '@/api/incubate';
import { incubationContentFingerprint } from '@/utils/incubationGate';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

const STATUS_META: Record<ProseQualityCard['status'], { color: string; text: string }> = {
  pass: { color: 'green', text: '通过' },
  warning: { color: 'orange', text: '黄牌' },
  fail: { color: 'red', text: '不合格' },
  skipped: { color: 'default', text: '未检测' },
};

const scoreColor = (s: number | null) => (s === null ? 'default' : s >= 80 ? 'green' : s >= 60 ? 'orange' : 'red');

const Card: React.FC<{ c: ProseQualityCard; isDark?: boolean }> = ({ c, isDark: _isDark }) => {
  const meta = STATUS_META[c.status] ?? STATUS_META.skipped;
  return (
    <div
      style={{
        display: 'flex', alignItems: 'flex-start', gap: 8, flexWrap: 'wrap',
        padding: '7px 10px', borderRadius: 8, fontSize: 12.5,
        background: 'var(--ds-surface-secondary)',
        color: 'var(--ds-text-primary)',
      }}
    >
      <Tag color={meta.color} style={{ margin: 0, fontSize: 11 }}>{meta.text}</Tag>
      <b style={{ fontSize: 12.5 }}>{c.name}</b>
      <span style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)' }}>
        {c.score === null || c.score === undefined ? '未评分' : `${c.score} 分`}
      </span>
      <span style={{ flex: 1, minWidth: 220, lineHeight: 1.65 }}>{c.headline}</span>
      {c.evidence.length > 0 && (
        <Tooltip title={c.evidence.map((e, i) => `${i + 1}. ${e}`).join('\n')}>
          <span style={{ color: 'var(--ds-accent)', cursor: 'help', fontSize: 11.5 }}>看原句（{c.evidence.length}）</span>
        </Tooltip>
      )}
    </div>
  );
};

interface ProseQualityPanelProps {
  project: IncubationProject;
  isDark?: boolean;
  /** 只检某一阶段的分区；留空检整案 */
  onlyStage?: string;
  /** 直接检这段文本（预览弹窗用：检还没采纳的那一份） */
  text?: string;
  /** 挂载/文本变化后自动跑一次 */
  autoRun?: boolean;
  title?: string;
  autoSave?: ReturnType<typeof useAutoSaveIncubation>;
}

const ProseQualityPanel: React.FC<ProseQualityPanelProps> = ({
  project, isDark: _isDark, onlyStage, text, autoRun, title = '成品质感检测', autoSave,
}) => {
  const persisted = !text && !onlyStage
    ? (project.ai_content as Record<string, any> | undefined)?.prose_check
    : undefined;
  const persistedFresh = persisted && persisted.fingerprint === incubationContentFingerprint(project);
  const [data, setData] = useState<ProseQualityResult | null>(
    persistedFresh ? (persisted.result as ProseQualityResult) : null,
  );
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState('');

  const run = useCallback(async () => {
    setLoading(true);
    setErr('');
    const res = await proseCheck(project, { onlyStage, text });
    setLoading(false);
    if (!res) {
      setErr('质感检查暂时不可用，请稍后再试');
      return;
    }
    setData(res);
    if (!text && !onlyStage && autoSave) {
      autoSave.schedule(
        { ai_content: { prose_check: { fingerprint: incubationContentFingerprint(project), checked_at: new Date().toISOString(), result: res } } },
        { flush: true },
      );
    }
  }, [project, onlyStage, text, autoSave]);

  useEffect(() => {
    if (autoRun) void run();
    // 依赖里故意不放 project：自动检只在文本就绪时跑一次，
    // 否则每次自动保存都会重跑一遍检测。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoRun, text]);

  const flagged = (data?.cards ?? []).filter((c) => c.status === 'warning' || c.status === 'fail');

  return (
    <div
      style={{
        borderRadius: 12, padding: '12px 16px',
        border: '1px solid var(--ds-border)',
        background: 'var(--ds-surface)',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 8 }}>
        <AuditOutlined style={{ color: 'var(--ds-accent)' }} />
        <span style={{ fontWeight: 600, fontSize: 13.5, color: 'var(--ds-text-primary)' }}>{title}</span>
        {data && (
          <Tag style={{ margin: 0, fontSize: 11 }} color={scoreColor(data.score)}>
            {data.score === null ? '样本不足' : `${data.score} / 100`}
          </Tag>
        )}
        {data && flagged.length > 0 && !onlyStage && (
          <span style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)' }}>
            最需要改的一格：{data.worst_label || '（各格差不多）'}
          </span>
        )}
        <span style={{ flex: 1 }} />
        <Button size="small" icon={<ReloadOutlined />} loading={loading} onClick={() => void run()} style={{ fontSize: 12 }}>
          {data ? '重新检测' : '检测'}
        </Button>
      </div>

      <div style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)', marginBottom: 8 }}>
        自动检查套话、具体度、情感摘要、复读、叙事干货、查重与书名撞梗，<b>仅提示不阻断</b>。
        分数是本地规则参考分，未经榜单或读者数据校准，不是上榜预测；没查的维度会封顶总分，不默认满分。
      </div>

      {err && <Alert type="error" showIcon message={err} style={{ borderRadius: 8, marginBottom: 8 }} />}
      {!data && !err && (
        <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
          {loading ? '检测中（本地计算，通常一秒内出结果）…' : '点「检测」跑一次，不产生 AI 费用。'}
        </div>
      )}
      {data && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {data.cards.map((c) => <Card key={c.key} c={c} />)}
          {!!data.fix_hints && Object.keys(data.fix_hints).length > 0 && (
            <div
              style={{
                marginTop: 4, padding: '8px 10px', borderRadius: 8, fontSize: 12, lineHeight: 1.75,
                background: 'var(--ds-surface-elevated)',
                border: '1px dashed var(--ds-border)',
              }}
            >
              <div style={{ marginBottom: 4, color: 'var(--ds-accent)' }}>
                扣分的这几类说法，换成这样写：
              </div>
              {Object.entries(data.fix_hints).map(([label, hint]) => (
                <div key={label} style={{ color: 'var(--ds-text-primary)' }}>
                  · {label} → {hint}
                </div>
              ))}
            </div>
          )}
          {data.score_basis && (
            <div style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)', lineHeight: 1.6 }}>
              分数口径：{data.score_basis}
              {typeof data.score_cap === 'number' ? `（本次封顶 ${data.score_cap}）` : ''}
            </div>
          )}
          {data.notes.map((n, i) => (
            <div key={i} style={{ fontSize: 11.5, color: 'var(--ds-warning)', lineHeight: 1.6 }}>· {n}</div>
          ))}
        </div>
      )}
    </div>
  );
};

export default ProseQualityPanel;
