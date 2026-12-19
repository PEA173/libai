import React, { useEffect, useState } from 'react';
import {
  Card, Form, Input, Select, Button, Space, Typography, Tag,
  Divider, Spin, Collapse, Result, message,
} from 'antd';
import {
  DashboardOutlined, RocketOutlined, CopyOutlined, DownSquareOutlined,
} from '@ant-design/icons';
import { meme3Api, type ApplyPlan, type WorkContextInput, type UsageTraceView } from '../../api/meme3';
import { novelApi } from '../../api/novel';
import { useSearchParams } from 'react-router-dom';
import { Alert } from 'antd';
import { classifyFailure, type FailureInfo } from './failure';

const { Title, Text, Paragraph } = Typography;

const COLOR = { text: 'var(--ds-text-primary)', sub: 'var(--ds-text-secondary)', border: 'var(--ds-border-subtle)' };

const ADOPTIONS = [
  { value: 'into_existing_plot', label: '放入现有剧情' },
  { value: 'rework_existing_scene', label: '改造现有场景' },
  { value: 'new_plot_bridge', label: '新增剧情承接' },
  { value: 'inspiration_only', label: '仅作为灵感' },
  { value: 'direct_use', label: '直接使用' },
];

const DEFAULT_JSON = {
  characters: '[{"name":"主角"},{"name":"配角"}]',
  scenes: '[{"id":"s1","title":"高潮场景","desc":"身份错位"}]',
  plot_nodes: '[{"id":"n1","title":"公共对象出现","desc":"读者能识别"}]',
};

interface WorkState {
  workId: string;
  workTitle: string;
  positioning: string;
  worldview: string;
  coreSetting: string;
  readerPositioning: string;
  currentChapter: string;
  characters: string;
  scenes: string;
  plotNodes: string;
}

const EMPTY: WorkState = {
  workId: '',
  workTitle: '',
  positioning: '',
  worldview: '',
  coreSetting: '',
  readerPositioning: '',
  currentChapter: '',
  characters: DEFAULT_JSON.characters,
  scenes: DEFAULT_JSON.scenes,
  plotNodes: DEFAULT_JSON.plot_nodes,
};

/** 作品应用：选梗 + 作品上下文 → 四维匹配 + 读者迁移 + 原创方案 */
const MemeApplyV3: React.FC = () => {
  const [memeOptions, setMemeOptions] = useState<Array<{ value: string; label: string }>>([]);
  const [memeId, setMemeId] = useState('');
  const [adoption, setAdoption] = useState('into_existing_plot');
  const [work, setWork] = useState<WorkState>(EMPTY);
  const [busy, setBusy] = useState<'match' | 'plan' | null>(null);
  const [workMatch, setWorkMatch] = useState<any>(null);
  const [migration, setMigration] = useState<any>(null);
  const [plan, setPlan] = useState<ApplyPlan | null>(null);
  // M8 落地追踪状态
  const [landings, setLandings] = useState<UsageTraceView[]>([]);
  const [landBusy, setLandBusy] = useState(false);
  const [landTarget, setLandTarget] = useState({ chapterId: '', plotNodeId: '', sceneId: '' });
  const [failure, setFailure] = useState<FailureInfo | null>(null);
  const [novelOptions, setNovelOptions] = useState<Array<{ value: string; label: string }>>([]);
  const [chapterOptions, setChapterOptions] = useState<Array<{ value: string; label: string }>>([]);
  const [searchParams] = useSearchParams();

  const loadCandidates = async () => {
    try {
      // 作品应用必须选「正式梗」（memes_v2），其 id 才能用于 work-match/apply；
      // 候选 id 在确认时已换成新 UUID，不能直接使用。
      const res = await meme3Api.listMemes({ limit: 200 });
      const list = res?.items ?? [];
      const opts = list.map((m: any) => ({
        value: m.id ?? '',
        label: `${m.name || '未命名梗'}（${m.mechanism_category || '未分类'}）`,
      })).filter((o: any) => o.value);
      setMemeOptions(opts);
      const wanted = searchParams.get('meme');
      if (wanted && opts.some((o) => o.value === wanted)) setMemeId(wanted);
      else if (opts.length > 0 && !memeId) setMemeId(opts[0].value);
    } catch (e: any) {
      setMemeOptions([]);
      setFailure(classifyFailure(e));
    }
  };

  useEffect(() => { loadCandidates(); /* eslint-disable-line react-hooks/exhaustive-deps */ }, []);

  // 真实作品列表（落地写正文必须选真作品/真章节，不许手填假 ID）
  useEffect(() => {
    novelApi.list({ page: 1, pageSize: 200 }).then((res: any) => {
      const items = res?.data?.items ?? res?.items ?? res?.data ?? [];
      setNovelOptions((Array.isArray(items) ? items : []).map((n: any) => ({
        value: String(n.id), label: n.title || String(n.id),
      })));
    }).catch(() => setNovelOptions([]));
  }, []);

  useEffect(() => {
    if (!work.workId) { setChapterOptions([]); return; }
    novelApi.listChapters(work.workId).then((res: any) => {
      const items = res?.data ?? res ?? [];
      setChapterOptions((Array.isArray(items) ? items : []).map((c: any) => ({
        value: String(c.id),
        label: `第${c.chapter_number ?? '?'}章 ${c.title || ''}`,
      })));
    }).catch(() => setChapterOptions([]));
  }, [work.workId]);

  const parseJson = (s: string): any[] => {
    if (!s || !s.trim()) return [];
    try {
      const v = JSON.parse(s);
      return Array.isArray(v) ? v : [];
    } catch {
      return [];
    }
  };

  const buildCtx = (): WorkContextInput => ({
    work_id: work.workId || '',
    work_title: work.workTitle,
    positioning: work.positioning,
    worldview: work.worldview,
    core_setting: work.coreSetting,
    reader_positioning: work.readerPositioning,
    current_chapter: work.currentChapter,
    characters: parseJson(work.characters),
    scenes: parseJson(work.scenes),
    plot_nodes: parseJson(work.plotNodes),
  });

  const handleMatch = async () => {
    if (!memeId) { message.warning('请先选择一个梗'); return; }
    setBusy('match');
    setPlan(null);
    setFailure(null);
    try {
      const ctx = buildCtx();
      const [mw, mg] = await Promise.all([
        meme3Api.workMatch(memeId, ctx),
        meme3Api.readerMigration(memeId, ctx),
      ]);
      setWorkMatch(mw);
      setMigration(mg);
    } catch (e: any) {
      setFailure(classifyFailure(e));
    } finally {
      setBusy(null);
    }
  };

  const handleApply = async () => {
    if (!memeId) { message.warning('请先选择一个梗'); return; }
    setBusy('plan');
    setFailure(null);
    try {
      const ctx = buildCtx();
      const pl = await meme3Api.apply({ ...ctx, meme_id: memeId, adoption_method: adoption });
      setPlan(pl);
      setLandings([]);
      if (pl?.plan_id) await loadLandings(pl.plan_id);
    } catch (e: any) {
      setFailure(classifyFailure(e));
    } finally {
      setBusy(null);
    }
  };

  /** M8 回读某方案的全部落地正文片段 */
  const loadLandings = async (planId: string) => {
    try {
      const res = await meme3Api.planLandings(planId, work.workId || '');
      setLandings(Array.isArray(res?.landings) ? res.landings : []);
    } catch (e: any) {
      setLandings([]);
      setFailure(classifyFailure(e));
    }
  };

  /** M8 落地：作者确认采纳方案 → 写入使用追踪 */
  const handleLand = async () => {
    if (!plan?.plan_id) return;
    setLandBusy(true);
    setFailure(null);
    try {
      const landed: any = await meme3Api.landPlan(plan.plan_id, {
        work_id: work.workId || '',
        chapter_id: landTarget.chapterId,
        plot_node_id: landTarget.plotNodeId,
        scene_id: landTarget.sceneId,
        text_segment: plan.original_plan || '',
        adopted_by: 'author',
      });
      if (landed?.chapter_written) {
        message.success('方案已追加写入所选章节正文');
      } else {
        message.info('已记录采纳追踪（未选章节，未写入正文）');
      }
      await loadLandings(plan.plan_id);
    } catch (e: any) {
      setFailure(classifyFailure(e));
      message.error(e?.message || '落地失败，未写入正文');
    } finally {
      setLandBusy(false);
    }
  };

  const set = (k: keyof WorkState) => (v: any) => setWork((p) => ({ ...p, [k]: v }));

  return (
    <Card bordered={false} style={{ background: 'transparent', border: `1px solid ${COLOR.border}`, borderRadius: 12 }}>
      <Title level={4} style={{ color: COLOR.text, marginTop: 0 }}>
        <RocketOutlined /> 作品应用：把梗机制原创迁移进你的作品
      </Title>
      <Paragraph type="secondary" style={{ color: COLOR.sub }}>
        选择梗 → 描述当前作品 → 四维匹配（适配/机会/融合/创作价值）→ 读者认知迁移 → 生成不照搬原梗的原创方案（含反向验证与落地信息）。
      </Paragraph>

      {failure && (
        <Alert type="error" showIcon style={{ marginBottom: 12 }}
          message={failure.title}
          description={`${failure.reason}${failure.advice ? ` ${failure.advice}` : ''}`} />
      )}
      <Form layout="vertical">
        <Form.Item label={<Text style={{ color: COLOR.text }}>选择梗（候选/已确认）</Text>}>
          <Select
            showSearch
            value={memeId || undefined}
            onChange={setMemeId}
            placeholder="选择或搜索梗"
            options={memeOptions}
            filterOption={(input, o) => (o?.label ?? '').toLowerCase().includes(input.toLowerCase())}
            optionFilterProp="label"
          />
        </Form.Item>

        <Form.Item label={<Text style={{ color: COLOR.text }}>承接方式</Text>}>
          <Select value={adoption} onChange={setAdoption} options={ADOPTIONS} style={{ width: 260 }} />
        </Form.Item>

        <Divider style={{ borderColor: COLOR.border }} plain>
          <Text style={{ color: COLOR.sub }}>作品上下文</Text>
        </Divider>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
          <Form.Item label="作品（落地写正文必填）">
            <Select showSearch allowClear value={work.workId || undefined} options={novelOptions}
              placeholder="选择你的作品" optionFilterProp="label"
              onChange={(v) => { set('workId')(v ?? ''); setLandTarget((t) => ({ ...t, chapterId: '' })); }} />
          </Form.Item>
          <Form.Item label="作品标题"><Input value={work.workTitle} onChange={(e) => set('workTitle')(e.target.value)} /></Form.Item>
          <Form.Item label="定位"><Input value={work.positioning} onChange={(e) => set('positioning')(e.target.value)} placeholder="如 都市轻喜剧" /></Form.Item>
          <Form.Item label="读者定位"><Input value={work.readerPositioning} onChange={(e) => set('readerPositioning')(e.target.value)} /></Form.Item>
        </div>
        <Form.Item label="世界观"><Input value={work.worldview} onChange={(e) => set('worldview')(e.target.value)} placeholder="如：人人传阅《更名簿》" /></Form.Item>
        <Form.Item label="核心设定"><Input value={work.coreSetting} onChange={(e) => set('coreSetting')(e.target.value)} /></Form.Item>
        <Form.Item label="当前章节"><Input value={work.currentChapter} onChange={(e) => set('currentChapter')(e.target.value)} /></Form.Item>

        <Collapse
          ghost
          items={[
            {
              key: 'advanced',
              label: <Text style={{ color: COLOR.sub }}>角色 / 场景 / 剧情节点（JSON，可选）</Text>,
              children: (
                <div style={{ display: 'grid', gap: 8 }}>
                  <Form.Item label="角色 JSON"><Input.TextArea rows={2} value={work.characters} onChange={(e) => set('characters')(e.target.value)} /></Form.Item>
                  <Form.Item label="场景 JSON"><Input.TextArea rows={2} value={work.scenes} onChange={(e) => set('scenes')(e.target.value)} /></Form.Item>
                  <Form.Item label="剧情节点 JSON"><Input.TextArea rows={2} value={work.plotNodes} onChange={(e) => set('plotNodes')(e.target.value)} /></Form.Item>
                </div>
              ),
            },
          ]}
        />

        <Space style={{ marginTop: 8 }}>
          <Button type="primary" icon={<DashboardOutlined />} onClick={handleMatch} loading={busy === 'match'}>
            四维匹配 + 读者迁移
          </Button>
          <Button icon={<RocketOutlined />} onClick={handleApply} loading={busy === 'plan'} disabled={!memeId}>
            生成原创应用方案
          </Button>
        </Space>
      </Form>

      {busy === 'plan' && (
        <div style={{ textAlign: 'center', padding: 30 }}>
          <Spin size="large" />
          <div style={{ marginTop: 12, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
            正在生成原创方案…
          </div>
        </div>
      )}

      {workMatch && (
        <Card size="small" style={{ marginTop: 16, background: 'var(--ds-status-info-bg)', borderColor: COLOR.border }}>
          <Space wrap>
            <Tag color="blue">作品适配 {(workMatch.work_fit_score ?? 0).toFixed(2)}</Tag>
            <Tag color="green">当前机会 {(workMatch.opportunity_score ?? 0).toFixed(2)}</Tag>
            <Tag color="gold">融合自然 {(workMatch.fusion_score ?? 0).toFixed(2)}</Tag>
            <Tag color="purple">创作价值 {(workMatch.creative_value_score ?? 0).toFixed(2)}</Tag>
          </Space>
          {Array.isArray(workMatch.opportunity_nodes) && workMatch.opportunity_nodes.length > 0 && (
            <Text style={{ color: COLOR.sub, display: 'block', marginTop: 6 }}>
              落点：{workMatch.opportunity_nodes.map((n: any) => `${n.type}:${n.title}`).join('；')}
            </Text>
          )}
        </Card>
      )}

      {migration && (
        <Card size="small" style={{ marginTop: 8, background: 'var(--ds-status-info-bg)', borderColor: COLOR.border }}>
          <Space wrap>
            <Tag color="cyan">读者认知迁移：{migration.migration_class_cn || migration.migration_class}</Tag>
            {migration.target_equivalent_object && (
              <Tag>等价对象：{migration.target_equivalent_object}</Tag>
            )}
          </Space>
          <Paragraph style={{ color: COLOR.sub, margin: '6px 0 0' }}>{migration.reason}</Paragraph>
        </Card>
      )}

      {plan && (
        <Card title={<Text style={{ color: COLOR.text }}>原创应用方案</Text>} size="small"
          style={{ marginTop: 16, background: 'var(--ds-status-success-bg)', borderColor: 'var(--ds-status-success-border)' }}>
          <Space wrap>
            <Tag color={plan.validation?.verdict === 'validated' ? 'success' : 'warning'}>
              反向验证：{plan.validation?.verdict === 'validated' ? '通过' : '机制相似，无法保证原梗效果'}
            </Tag>
            {plan.validation?.checks && <Text type="secondary" style={{ color: COLOR.sub }}>检查 {plan.validation.checks.length} 项</Text>}
          </Space>
          <pre style={{
            background: 'var(--ds-surface-secondary)', color: COLOR.text, padding: 12, borderRadius: 8,
            whiteSpace: 'pre-wrap', fontSize: 13, marginTop: 8,
          }}>
{plan.original_plan}
          </pre>
          <Space>
            <Text style={{ color: COLOR.sub }}>为何保留原效果：</Text>
            <Text style={{ color: COLOR.text }}>{plan.why_effect_preserved}</Text>
          </Space>
          <div style={{ marginTop: 8 }}>
            <Text type="secondary" style={{ color: COLOR.sub }}>替换槽位：</Text>
            {(plan.replacement_slots ?? []).map((s, i) => <Tag key={i} style={{ marginLeft: 4 }}>{s}</Tag>)}
          </div>
          <div style={{ marginTop: 10 }}>
            <Button size="small" icon={<CopyOutlined />} onClick={async () => { try { await navigator.clipboard.writeText(plan.original_plan || ''); message.success('方案已复制'); } catch { message.error('复制失败，请手动选中复制'); } }}>
              复制方案文本
            </Button>
          </div>

          <Divider plain style={{ borderColor: COLOR.border, margin: '12px 0' }}>
            <Text style={{ color: COLOR.sub }}><DownSquareOutlined /> 落地追踪（M8）</Text>
          </Divider>
          <Space wrap>
            <Select size="small" placeholder="选择章节（选了才写正文）" style={{ width: 220 }} allowClear showSearch
              options={chapterOptions} optionFilterProp="label"
              value={landTarget.chapterId || undefined}
              onChange={(v) => setLandTarget((p) => ({ ...p, chapterId: v ?? '' }))} />
            <Input size="small" placeholder="大纲节点ID（可选）" style={{ width: 140 }}
              value={landTarget.plotNodeId} onChange={(e) => setLandTarget((p) => ({ ...p, plotNodeId: e.target.value }))} />
            <Input size="small" placeholder="场景ID（可选）" style={{ width: 140 }}
              value={landTarget.sceneId} onChange={(e) => setLandTarget((p) => ({ ...p, sceneId: e.target.value }))} />
            <Button size="small" type="primary" icon={<DownSquareOutlined />} loading={landBusy} onClick={handleLand}>
              {landTarget.chapterId ? '确认采纳并写入该章正文' : '仅记录采纳（不写正文）'}
            </Button>
          </Space>

          {landings.length > 0 && (
            <div style={{ marginTop: 12 }}>
              <Text style={{ color: COLOR.sub }}>已落地正文片段（{landings.length} 条，可回溯）：</Text>
              <div style={{ display: 'grid', gap: 8, marginTop: 8 }}>
                {landings.map((it) => (
                  <div key={it.id} style={{
                    background: 'var(--ds-surface-secondary)', border: `1px solid ${COLOR.border}`,
                    borderRadius: 8, padding: 8,
                  }}>
                    <Space wrap style={{ marginBottom: 4 }}>
                      <Tag color="cyan">trace {it.id}</Tag>
                      {it.chapter_id && <Tag>章节 {it.chapter_id}</Tag>}
                      {it.plot_node_id && <Tag>大纲 {it.plot_node_id}</Tag>}
                      {it.scene_id && <Tag>场景 {it.scene_id}</Tag>}
                    </Space>
                    <div style={{ color: COLOR.text, fontSize: 13, whiteSpace: 'pre-wrap' }}>{it.text_segment}</div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </Card>
      )}

      {!memeOptions.length && (
        <Result status="info" title="尚无梗" subTitle="请先到「上传分析」页识别并确认梗，再回来应用" style={{ padding: 24 }} />
      )}
    </Card>
  );
};

export default MemeApplyV3;