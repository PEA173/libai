import React, { useState } from 'react';
import { Button, Card, Input, Select, Space, Tag, Typography, message } from 'antd';
import {
  PlusOutlined,
  DeleteOutlined,
  ExperimentOutlined,
  CheckCircleOutlined,
  LoadingOutlined,
} from '@ant-design/icons';
import { meme3Api, type CandidateView } from '../../api/meme3';
import { mechanismLabel } from './mechanics/mappings';
import { classifyFailure } from './failure';

const { Title, Text, Paragraph } = Typography;

/** 失败分级 → antd message 展示（具体原因 + 可能成因 + 可操作建议） */
function failMsg(e: unknown): React.ReactNode {
  const f = classifyFailure(e);
  return (
    <div>
      <div style={{ fontWeight: 600 }}>{f.title}</div>
      <div>{f.reason}</div>
      {f.advice ? <div style={{ color: 'var(--ds-text-secondary)', marginTop: 4 }}>建议：{f.advice}</div> : null}
    </div>
  );
}

const PLATFORMS = ['douyin', 'xiaohongshu', 'bilibili', 'weibo', 'zhihu', 'tieba', '其他'];

interface RowItem {
  content: string;
  user: string;
  parent_seq: number | null;
}

interface MemeUploadV3Props {
  /** 识别完成后回调（把候选 id 返回给父级用于确认/跳转） */
  onRecognized?: (cand: CandidateView) => void;
}

/** 上传市场内容 → 四段识别 → 候选呈现 → 确认成梗 */
const MemeUploadV3: React.FC<MemeUploadV3Props> = ({ onRecognized }) => {
  const [platform, setPlatform] = useState('douyin');
  const [title, setTitle] = useState('');
  const [sourceNote, setSourceNote] = useState('');
  const [rows, setRows] = useState<RowItem[]>([{ content: '', user: '', parent_seq: null }]);
  const [loading, setLoading] = useState(false);
  const [candidate, setCandidate] = useState<CandidateView | null>(null);
  const [confirmed, setConfirmed] = useState<boolean>(false);
  const [confirmName, setConfirmName] = useState('');

  const updateRow = (idx: number, patch: Partial<RowItem>) => {
    setRows((prev) => prev.map((r, i) => (i === idx ? { ...r, ...patch } : r)));
  };

  const addRow = () => setRows((prev) => [...prev, { content: '', user: '', parent_seq: prev.length > 0 ? prev.length - 1 : null }]);

  const removeRow = (idx: number) => setRows((prev) => prev.filter((_, i) => i !== idx));

  const validItems = rows.filter((r) => r.content.trim());
  const canSubmit = validItems.length > 0 && !loading;

  const handleAnalyze = async () => {
    if (!canSubmit) return;
    if (validItems.length === 1 && validItems[0].content.length < 4) {
      message.warning('内容过短，建议输入至少一句话再分析');
      return;
    }
    setLoading(true);
    setCandidate(null);
    setConfirmed(false);
    try {
      const res = await meme3Api.analyze({
        input_type: 'text_paste',
        title: title || undefined,
        platform,
        source_note: sourceNote || undefined,
        raw_items: validItems.map((r, i) => ({
          content: r.content,
          content_type: 'text',
          user: r.user || `发言者${i + 1}`,
          parent_seq: r.parent_seq,
        })),
      });
      if (res.count === 0) {
        message.info(res.note || '未识别出候选梗：这可能是普通内容，暂不强制生成 Mechanism');
        setCandidate(null);
      } else {
        const cand = res.candidates[0];
        setCandidate(cand);
        setConfirmName(cand.candidate?.name || '');
        onRecognized?.(cand);
        message.success('识别出候选梗，请核对证据后确认');
      }
    } catch (e: any) {
      message.error(e?.message || '识别失败，请稍后重试');
    } finally {
      setLoading(false);
    }
  };

  const handleConfirm = async () => {
    if (!candidate) return;
    try {
      const res = await meme3Api.confirmCandidate(candidate.candidate.id, {
        name: confirmName || candidate.candidate.name,
        description: '作者核对证据后确认',
      });
      if (res?.meme) {
        setConfirmed(true);
        message.success(`已确认为正式梗：${res.meme.name || ''}`);
      }
    } catch (e: any) {
      message.error(failMsg(e));
    }
  };

  const cand = candidate?.candidate;
  const mechCategory = cand?.mechanism_category ?? '';
  const mechLabel = mechanismLabel(mechCategory);

  return (
    <Card
      bordered={false}
      style={{
        background: 'transparent',
        border: '1px solid var(--ds-border-subtle)',
        borderRadius: 12,
      }}
    >
      <Title level={4} style={{ color: 'var(--ds-text-primary)', marginTop: 0 }}>
        <ExperimentOutlined /> 上传市场内容 · 精准识别梗机制
      </Title>
      <Paragraph type="secondary" style={{ color: 'var(--ds-text-secondary)' }}>
        粘贴评论区/帖子内容（支持多节点与会回复链）。系统执行「事实重建 → 信息状态重建 → 现象解释 → 证据验证」四步，只把有明确认知机制的样本识别为梗，普通内容会如实告知。
      </Paragraph>

      <Space wrap style={{ marginBottom: 12 }}>
        <Select
          value={platform}
          onChange={setPlatform}
          style={{ width: 140 }}
          options={PLATFORMS.map((p) => ({ value: p, label: p }))}
        />
        <Input
          placeholder="标题/上下文（可选）"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          style={{ width: 220 }}
        />
        <Input
          placeholder="来源备注（可选，如：某剧评论区）"
          value={sourceNote}
          onChange={(e) => setSourceNote(e.target.value)}
          style={{ width: 240 }}
        />
      </Space>

      {rows.map((r, i) => (
        <Space key={i} style={{ display: 'flex', marginBottom: 8 }} align="center">
          <Input
            placeholder="发言内容"
            value={r.content}
            onChange={(e) => updateRow(i, { content: e.target.value })}
            style={{ flex: 1 }}
          />
          <Input
            placeholder="发言人"
            value={r.user}
            onChange={(e) => updateRow(i, { user: e.target.value })}
            style={{ width: 120 }}
          />
          <Select
            value={r.parent_seq}
            onChange={(v) => updateRow(i, { parent_seq: v })}
            style={{ width: 130 }}
            placeholder="回复谁"
            allowClear
            options={rows.slice(0, i).map((_, j) => ({ value: j, label: `回复第${j + 1}条` }))}
          />
          <Button
            type="text"
            danger
            icon={<DeleteOutlined />}
            onClick={() => removeRow(i)}
            disabled={rows.length === 1}
          />
        </Space>
      ))}

      <Space style={{ marginTop: 8 }}>
        <Button type="dashed" icon={<PlusOutlined />} onClick={addRow}>
          添加一条内容
        </Button>
        <Button type="primary" onClick={handleAnalyze} loading={loading} disabled={!canSubmit}
          icon={loading ? <LoadingOutlined /> : undefined}>
          {loading ? '分析中…' : '开始识别'}
        </Button>
      </Space>

      {cand && !confirmed && (
        <Card
          style={{ marginTop: 16, background: 'var(--ds-status-info-bg)', borderColor: 'var(--ds-status-info-border)' }}
          size="small"
        >
          <Space direction="vertical" style={{ width: '100%' }}>
            <Space wrap>
              <Tag color="blue">{mechLabel}</Tag>
              <Tag color={cand.confidence >= 0.7 ? 'green' : 'gold'}>
                置信度 {(cand.confidence ?? 0).toFixed(2)}
              </Tag>
              <Tag>{cand.status === 'candidate' ? '候选梗' : cand.status}</Tag>
            </Space>
            <Text style={{ color: 'var(--ds-text-primary)' }}>
              形成：{candidate.cluster?.formation_type || '—'}
            </Text>
            <Text style={{ color: 'var(--ds-text-primary)' }}>
              表层载体：{cand.surface_carrier || '—'}
            </Text>
            {candidate.evidence?.length > 0 && (
              <Text type="secondary" style={{ color: 'var(--ds-text-secondary)' }}>
                已绑定证据 {candidate.evidence.length} 条，机制假设 {candidate.hypotheses?.length || 0} 条
              </Text>
            )}
            <Space>
              <Input
                placeholder="给梗取名"
                value={confirmName}
                onChange={(e) => setConfirmName(e.target.value)}
                style={{ width: 220 }}
              />
              <Button type="primary" icon={<CheckCircleOutlined />} onClick={handleConfirm}>
                确认为正式梗
              </Button>
            </Space>
          </Space>
        </Card>
      )}

      {confirmed && cand && (
        <Card size="small" style={{ marginTop: 16, background: 'var(--ds-status-success-bg)', borderColor: 'var(--ds-status-success-border)' }}>
          <Text style={{ color: 'var(--ds-success)' }}>✔ 已确认为正式梗：{confirmName || cand.name}</Text>
          <div>
            <Text type="secondary" style={{ color: 'var(--ds-text-secondary)' }}>
              可前往「作品应用」页为此梗匹配当前作品并生成原创迁移方案。
            </Text>
          </div>
        </Card>
      )}
    </Card>
  );
};

export default MemeUploadV3;