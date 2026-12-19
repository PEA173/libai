/**
 * 漫剧工坊 · 项目工作台（详情）
 *
 * 路由 /creative/drama/:projectId。
 * 首屏只放「真正生效的量」：四级计数 + 缺口点名 + 权利黄牌 + 内容自动化四步。
 * 每一步的抽样比例与未验证折算假设都必须写到脸上，不许把"看了前 3 章"说成"读完整本"。
 */
import { useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import {
  Alert, Button, Card, Descriptions, Empty, Input, InputNumber, Select, Space, Statistic, Table, Tag, message,
  Tooltip, Typography,
} from 'antd';
import { useDramaStore } from '../../stores/useDramaStore';
import SourceTextGate from './SourceTextGate';
import { addRightsRecord, type DramaCandidate, type DramaCounts, type DramaEpisodeProduction } from '../../api/drama';

const { Text, Title } = Typography;

const STAGE_LABEL: Record<string, string> = {
  draft: '草稿', needs_text: '待补正文', adapting: '改编中', ready: '已就绪',
  scripting: '写剧本中', generating: '生成中', rendering: '合成中',
  completed: '已完成', failed: '失败', archived: '已归档',
};
const VERIFY_LABEL: Record<string, string> = {
  unverified: '未校验', verified: '已校验', pending: '校验中', rejected: '校验未通过',
};
const RIGHTS_LABEL: Record<string, string> = {
  unknown: '未确认', open_ip: '平台开放 IP', licensed: '已取得授权',
  owned: '本人作品', public_domain: '公版', expired: '授权已过期',
};

function CountRow({ c }: { c: DramaCounts }) {
  return (
    <Space size={28} wrap>
      <Statistic title="镜头总数" value={c.total} valueStyle={{ fontSize: 20 }} />
      <Statistic title="已请求生成" value={c.requested} valueStyle={{ fontSize: 20 }} />
      <Statistic title="生成成功" value={c.success} valueStyle={{ fontSize: 20, color: c.success ? 'var(--ds-success)' : undefined }} />
      <Statistic title="生成失败" value={c.failed} valueStyle={{ fontSize: 20, color: c.failed ? 'var(--ds-error)' : undefined }} />
      <Statistic title="生成中/重试中" value={c.generating} valueStyle={{ fontSize: 20 }} />
      <Statistic title="有效（过质检）" value={c.effective} valueStyle={{ fontSize: 20, color: 'var(--ds-success)' }} />
    </Space>
  );
}

function EpisodeTable({ rows }: { rows: DramaEpisodeProduction[] }) {
  const { running, runningEpisodeId, bible, runWriteScript, detailId } = useDramaStore();
  if (rows.length === 0) {
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="还没有集 —— 先在下方选定分集方案" />;
  }
  return (
    <Table<DramaEpisodeProduction>
      rowKey="id"
      size="small"
      pagination={rows.length > 20 ? { pageSize: 20, size: 'small' } : false}
      dataSource={rows}
      columns={[
        { title: '集', width: 70, render: (_, r) => `第 ${r.seq} 集` },
        { title: '标题', dataIndex: 'title', render: (v: string) => v || <Text type="secondary">未命名</Text> },
        { title: '时长', width: 110, render: (_, r) => `${r.duration_seconds}s${r.duration_override ? '（手动改过）' : ''}` },
        {
          title: '剧本',
          width: 260,
          render: (_, r) => (r.script ? (
            <Space size={4} wrap>
              <Tag color="green">v{r.script.version}</Tag>
              <Text type="secondary">
                台词 {r.script.dialogue_count} ｜旁白 {r.script.narration_count} ｜{r.script.line_count} 行
                {r.script.scenes_total !== null ? `｜${r.script.scenes_total} 场` : ''}
              </Text>
              <Text type="secondary">
                口播 {r.script.est_speech_seconds}s/{r.duration_seconds}s
              </Text>
              {r.script.over_budget && <Tag color="orange" title="估算台词时长超过本集时长预算，与花费无关">台词超时长</Tag>}
              {r.script.scenes_degenerate && (
                <Tooltip title="每一行都被当成独立一场，说明剧本没有分场。分镜需要「场」这个层级，重写本集或手工合并场号。">
                  <Tag color="orange">未分场</Tag>
                </Tooltip>
              )}
              {r.script.scene_out_of_order && <Tooltip title="场号倒退，跨切顺序无法直接生成分镜"><Tag color="orange">场号乱序</Tag></Tooltip>}
              {r.script.cold_open_seconds !== null && r.script.cold_open_seconds > 3
                && <Tag color="orange">开场 {r.script.cold_open_seconds}s&gt;3s</Tag>}
            </Space>
          ) : <Text type="secondary">无</Text>),
        },
        {
          title: '镜头',
          width: 90,
          render: (_, r) => <Text type="secondary">{r.shots_imaged}/{r.shots_total}</Text>,
        },
        {
          title: '操作',
          width: 120,
          render: (_, r) => (
            <Tooltip title={bible ? '' : '必须先定改编规矩：剧本要照着「改了什么/禁止改什么」写，否则等于让模型自由改编'}>
              <span>
                <Button
                  size="small"
                  disabled={!bible}
                  loading={running === 'script' && runningEpisodeId === r.id}
                  onClick={() => { if (detailId) void runWriteScript(r.id); }}
                >
                  {r.script ? '重写本集' : '写本集'}
                </Button>
              </span>
            </Tooltip>
          ),
        },
      ]}
    />
  );
}

function PipelinePanel({ projectId }: { projectId: string }) {
  const {
    analyze, candidates, bible, running, pickedLabel, setPickedLabel,
    runAnalyze, runPlanEpisodes, runChoosePlan, runBuildBible,
  } = useDramaStore();
  const [sampleChapters, setSampleChapters] = useState(3);
  const picked = pickedLabel;

  const busy = running !== null;
  const basis = analyze?.category_basis;

  return (
    <Card size="small" style={{ marginTop: 12 }} title="一步步做：解析原著 → 分集 → 定改编规矩 → 写单集剧本">
      <Space direction="vertical" size={12} style={{ width: '100%' }}>
        <Space wrap>
          <Text>先读多少章来分析</Text>
          <InputNumber size="small" min={1} max={30} value={sampleChapters}
            onChange={(v) => setSampleChapters(Number(v) || 1)} />
          <Tooltip title="只有这一步会读原文给模型；台词字数不在此抽样范围内，是对全部章节实测的。">
            <Button size="small" type="primary" loading={running === 'analyze'} disabled={busy}
              onClick={() => void runAnalyze(projectId, sampleChapters)}>
              {analyze ? '重新解析原著' : '解析原著'}
            </Button>
          </Tooltip>
        </Space>

        {analyze && basis && (
          <Alert
            type="info"
            showIcon
            message={`可影视化 ${(analyze.estimated_runtime_seconds / 60).toFixed(1)} 分钟`}
            description={(
              <Space direction="vertical" size={2}>
                <Text>
                  文本构成：台词 <Text strong>{(basis.dialogue_ratio_measured * 100).toFixed(1)}%</Text>
                  （全书 {basis.measured_chars} 字里实测出 {basis.measured_dialogue_chars} 字引号内文字）
                  ，模型自报 {(basis.dialogue_ratio_model * 100).toFixed(1)}% 只作对照、不进计算。
                </Text>
                <Text>
                  结构分析只读了 {Math.round(analyze.sample_ratio * 100)}% 的书（抽样比例如实标注）；
                  心理/环境/旁白/不可视化四类占比由模型判定后分摊到非台词部分。
                </Text>
                <Text type="warning">
                  折算锚点 {analyze.assumption.chars_per_screen_second} 有效字/秒 ——{' '}
                  {analyze.assumption.verified ? '已验证' : '未验证假设'}（{analyze.assumption.source}）
                </Text>
                {basis.note && <Text type="secondary">{basis.note}</Text>}
              </Space>
            )}
          />
        )}

        <Space wrap>
          <Tooltip title={analyze ? '' : '要先有故事图谱'}>
            <span>
              <Button size="small" loading={running === 'plan'} disabled={busy || !analyze}
                onClick={() => void runPlanEpisodes(projectId)}>
                生成分集方案（不花模型费用）
              </Button>
            </span>
          </Tooltip>
          <Tooltip title={picked ? '' : '先在上表点一行'}>
            <span>
              <Button size="small" type="primary" loading={running === 'choose'}
                disabled={busy || !picked} onClick={() => { if (picked) void runChoosePlan(projectId, picked); }}>
                选定方案 {picked ?? ''} 并建集
              </Button>
            </span>
          </Tooltip>
          <Tooltip title={analyze ? '' : '要先有故事图谱'}>
            <span>
              <Button size="small" loading={running === 'bible'} disabled={busy || !analyze}
                onClick={() => void runBuildBible(projectId)}>
                {bible ? '重定改编规矩' : '定改编规矩'}
              </Button>
            </span>
          </Tooltip>
        </Space>

        {candidates.length > 0 && (
          <Table<DramaCandidate>
            rowKey="candidate_label"
            size="small"
            pagination={false}
            dataSource={candidates}
            rowSelection={{
              type: 'radio',
              selectedRowKeys: picked ? [picked] : [],
              onChange: (keys) => setPickedLabel(String(keys[0] ?? '') || null),
            }}
            columns={[
              { title: '方案', dataIndex: 'candidate_label', width: 60 },
              { title: '单集', render: (_, c) => `${c.episode_seconds}s`, width: 80 },
              { title: '集数', dataIndex: 'episode_count', width: 70 },
              { title: '计划总时长', render: (_, c) => `${(c.planned_total_seconds / 60).toFixed(0)} 分钟`, width: 110 },
              {
                title: '平台单部 100~150 分钟',
                width: 150,
                render: (_, c) => (c.within_platform_total
                  ? <Tag color="green">在区间内</Tag>
                  : <Tooltip title={c.notes}><Tag color="orange">超界</Tag></Tooltip>),
              },
              {
                title: '空窗集',
                width: 90,
                render: (_, c) => {
                  const empty = c.windows.filter((w) => w.beat_count === 0).length;
                  return empty
                    ? <Tooltip title="节拍清单不足以覆盖全部集数，这些集需要人工指定原著范围"><Tag color="orange">{empty}</Tag></Tooltip>
                    : <Tag color="green">0</Tag>;
                },
              },
              { title: '每集最少镜头', dataIndex: 'shots_per_episode_min', width: 110 },
            ]}
          />
        )}

        {bible && (
          <Alert
            type="success"
            showIcon
            message={`改编规矩第 ${bible.version} 版`}
            description={(
              <Space direction="vertical" size={2}>
                <Text>风格：{bible.bible.narrative_style || '（模型未填）'}</Text>
                <Text>
                  改动 {bible.changes_total} 条（
                  {Object.entries(bible.changes_by_operation)
                    .filter(([, n]) => n > 0)
                    .map(([k, n]) => `${k}×${n}`).join('、') || '无'}
                  ）｜禁止改动 {bible.forbidden_total} 条｜人物规则 {bible.character_rules_total} 条
                </Text>
                <Text type="secondary">
                  政策写死在代码里、不由模型决定：{Object.entries(bible.policies)
                    .map(([k, v]) => `${k}=${v}`).join('；')}
                </Text>
              </Space>
            )}
          />
        )}
      </Space>
    </Card>
  );
}

export default function DramaProjectDetail() {
  const { projectId = '' } = useParams();
  const navigate = useNavigate();
  const { detail, episodes, loadingDetail, error, openProject, clearError } = useDramaStore();
  const [rightsForm, setRightsForm] = useState({ holder: '', type: '', scope: '', evidence: '', status: 'licensed' });
  const [rightsSaving, setRightsSaving] = useState(false);
  const submitRights = async () => {
    if (!rightsForm.holder.trim() && !rightsForm.type.trim() && !rightsForm.evidence.trim()) {
      message.warning('权利人、授权类型、证据至少填一项');
      return;
    }
    setRightsSaving(true);
    try {
      await addRightsRecord(projectId, {
        rights_holder: rightsForm.holder.trim(),
        authorization_type: rightsForm.type.trim(),
        evidence_path: rightsForm.evidence.trim(),
        scope: rightsForm.scope.trim(),
        rights_status: rightsForm.status,
      });
      message.success('权利记录已补录');
      setRightsForm({ holder: '', type: '', scope: '', evidence: '', status: 'licensed' });
      await openProject(projectId);
    } catch (e: any) {
      message.error(e?.message || '补录失败');
    } finally {
      setRightsSaving(false);
    }
  };

  useEffect(() => { if (projectId) void openProject(projectId); }, [projectId, openProject]);

  const counts = detail?.counts;
  const gapUnknown = counts ? counts.asset_gap === null : true;

  return (
    <div style={{ padding: 24 }}>
      <Space style={{ marginBottom: 8 }}>
        <Button size="small" onClick={() => navigate('/creative/drama')}>← 项目列表</Button>
      </Space>
      <Title level={4} style={{ margin: 0 }}>
        {detail ? detail.title : loadingDetail ? '读取中…' : '项目读取失败'}
      </Title>

      {error && (
        <Alert style={{ marginTop: 12 }} type="error" showIcon closable
          message="项目详情没读到" description={error} onClose={clearError} />
      )}

      {detail && (
        <>
          {detail.rights_status === 'unknown' && (
            <Alert
              style={{ marginTop: 12 }}
              type="warning"
              showIcon
              message="权利状态未确认（黄牌，不阻断）"
              description="该作品尚未提报确权。未确权也能做完片，但上架时可能因权属被拒。在下方「权利记录」里补一条授权证据即可消掉本提示。"
            />
          )}

          {detail.text_status && (
            <div style={{ marginTop: 12 }}>
              <SourceTextGate
                bookId={detail.source_type === 'ranking' ? detail.source_ref : null}
                title={detail.title}
                author={detail.author}
                projectId={detail.id}
                hasText={detail.text_status.has_text}
                textComplete={(detail.text_status.missing_chapters ?? 0) === 0}
                chapterCount={detail.text_status.chapter_count}
                missingChapters={detail.text_status.missing_chapters ?? 0}
                store={detail.text_status.store}
                onLinked={() => void openProject(projectId)}
              />
            </div>
          )}

          <Card size="small" style={{ marginTop: 12 }} title="生产进度（只算真正生效的量）">
            {counts ? (
              <>
                <CountRow c={counts} />
                {counts.total === 0 && (
                  <div style={{ marginTop: 12 }}>
                    <Empty
                      image={Empty.PRESENTED_IMAGE_SIMPLE}
                      description="暂无镜头记录"
                    />
                  </div>
                )}
                {!gapUnknown && (
                  <div style={{ marginTop: 12 }}>
                    <Text type={counts.asset_gap ? 'danger' : 'success'}>
                      待补充素材：{counts.asset_gap} 条
                    </Text>
                  </div>
                )}
              </>
            ) : <Text type="secondary">计数未取到</Text>}
          </Card>

          <Card size="small" style={{ marginTop: 12 }} title="项目参数">
            <Descriptions column={2} size="small">
              <Descriptions.Item label="输入源">
                {detail.source_type === 'novel' ? '站内作品' : detail.source_type === 'ranking' ? 'AI 扫榜作品' : '导入文本'}
                （{detail.source_ref || '—'}）
              </Descriptions.Item>
              <Descriptions.Item label="字数">{(detail.word_count / 10000).toFixed(1)} 万</Descriptions.Item>
              <Descriptions.Item label="单集时长">{detail.target_episode_seconds} 秒
                {detail.target_episode_seconds > 300 && <Text type="danger">（超平台上限）</Text>}
              </Descriptions.Item>
              <Descriptions.Item label="单部总时长">{(detail.target_total_seconds / 60).toFixed(0)} 分钟</Descriptions.Item>
              <Descriptions.Item label="画幅">{detail.aspect_ratio}</Descriptions.Item>
              <Descriptions.Item label="权利状态">
                <Tag>{RIGHTS_LABEL[detail.rights_status] ?? detail.rights_status}</Tag>
              </Descriptions.Item>
              <Descriptions.Item label="预算记录">
                {detail.budget_cents === 0 ? '未设' : `¥${(detail.budget_cents / 100).toFixed(0)}`}
                （花费未计量，不拦截生成）
              </Descriptions.Item>
              <Descriptions.Item label="项目阶段">{STAGE_LABEL[detail.status] ?? detail.status}</Descriptions.Item>
            </Descriptions>
          </Card>

          <Card size="small" style={{ marginTop: 12 }} title={`分集（${episodes.length}）`}>
            <EpisodeTable rows={episodes} />
          </Card>

          <Card size="small" style={{ marginTop: 12 }} title={`权利记录（${detail.rights_records.length}）`}>
            {detail.rights_records.length === 0 ? (
              <Text type="secondary">暂无记录。当前不阻断任何操作，仅在未确认时显示上方黄牌。</Text>
            ) : detail.rights_records.map((r) => (
              <div key={r.id} style={{ padding: '4px 0' }}>
                <Tag>{r.authorization_type || '未填类型'}</Tag>
                {r.rights_holder || '权利人未填'}
                <Text type="secondary"> ｜ 范围 {r.scope || '—'} ｜ {r.territory} ｜ 校验 {VERIFY_LABEL[r.verification_status] ?? r.verification_status}</Text>
              </div>
            ))}
            <Space wrap style={{ marginTop: 12 }}>
              <Input size="small" placeholder="权利人" style={{ width: 140 }} value={rightsForm.holder}
                onChange={(e) => setRightsForm((f) => ({ ...f, holder: e.target.value }))} />
              <Input size="small" placeholder="授权类型（如 独家改编）" style={{ width: 170 }} value={rightsForm.type}
                onChange={(e) => setRightsForm((f) => ({ ...f, type: e.target.value }))} />
              <Input size="small" placeholder="范围" style={{ width: 120 }} value={rightsForm.scope}
                onChange={(e) => setRightsForm((f) => ({ ...f, scope: e.target.value }))} />
              <Input size="small" placeholder="证据路径/链接" style={{ width: 190 }} value={rightsForm.evidence}
                onChange={(e) => setRightsForm((f) => ({ ...f, evidence: e.target.value }))} />
              <Select size="small" style={{ width: 130 }} value={rightsForm.status}
                onChange={(v) => setRightsForm((f) => ({ ...f, status: v }))}
                options={Object.entries(RIGHTS_LABEL).map(([value, label]) => ({ value, label }))} />
              <Button size="small" type="primary" loading={rightsSaving} onClick={() => void submitRights()}>
                补录权利记录
              </Button>
            </Space>
          </Card>

          <PipelinePanel projectId={projectId} />
        </>
      )}
    </div>
  );
}
