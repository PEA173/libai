/**
 * 漫剧工坊 · 项目列表与三源立项
 *
 * 路由 /creative/drama（活动栏「漫剧工坊」默认落点）。
 * 这里每个控件都必须真的改到后端状态：没有装饰按钮（防回退规则 89）。
 */
import { useEffect, useMemo, useState } from 'react';
import { EmptyState } from '@/design-system/feedback';
import { useNavigate } from 'react-router-dom';
import {
  Alert, Button, Card, Col, InputNumber, Row, Segmented, Select, Space,
  Statistic, Table, Tag, Tooltip, Typography, Upload,
} from 'antd';
import { useDramaStore } from '../../stores/useDramaStore';
import RankingPicker from './RankingPicker';
import SourceTextGate from './SourceTextGate';
import { probeRankingAvailability, type RankingAvailability } from '../../api/drama';
import type { RankingBook } from '../../components/ranking/RankingBookCard';
import type {
  CreateProjectPayload, DramaProject, DramaRightsStatus, DramaSourceType,
} from '../../api/drama';

const { Text, Title } = Typography;

const SOURCE_LABEL: Record<DramaSourceType, string> = {
  novel: '站内作品',
  ranking: 'AI 扫榜作品',
  import: '导入小说文本',
};

const RIGHTS_LABEL: Record<string, string> = {
  unknown: '未确认',
  open_ip: '平台开放 IP',
  licensed: '已取得授权',
  owned: '本人作品',
  public_domain: '公版',
  expired: '授权已过期',
};

const rightsColor = (s: string) =>
  (s === 'unknown' || s === 'expired' ? 'warning' : s === 'open_ip' ? 'processing' : 'success');

export default function DramaWorkshop() {
  const navigate = useNavigate();
  const {
    projects, novelSources, loadingList, loadingSources, submitting,
    error, loadProjects, loadSources, submitProject, clearError,
  } = useDramaStore();

  const [sourceType, setSourceType] = useState<DramaSourceType>('novel');
  const [novelId, setNovelId] = useState<string | undefined>();
  const [bookId, setBookId] = useState<string | null>(null);
  const [pickedTitle, setPickedTitle] = useState('');
  const [bookText, setBookText] = useState<RankingAvailability | null>(null);
  const [importFile, setImportFile] = useState<{ filename: string; content: string } | null>(null);
  const [episodeSeconds, setEpisodeSeconds] = useState(120);
  const [totalSeconds, setTotalSeconds] = useState(7200);
  const [rightsStatus, setRightsStatus] = useState<DramaRightsStatus>('unknown');
  const [budgetCents, setBudgetCents] = useState(0);

  useEffect(() => { void loadProjects(); void loadSources(); }, [loadProjects, loadSources]);

  /** 选完书立刻问一次"本地有没有正文"——没正文的书解析必失败，不能等点解析才炸 */
  const onPickBook = async (book: RankingBook) => {
    const id = String(book.id);
    setBookId(id);
    setPickedTitle(book.name);
    setBookText(null);
    try {
      const [a] = await probeRankingAvailability([id]);
      setBookText(a ?? null);
    } catch {
      setBookText(null);  // 探测不到就是不知道，闸门会照常提示未入库，不假装已入库
    }
  };

  const episodeHint = useMemo(() => {
    if (episodeSeconds > 300) return '超出平台口径（单集 ≤5 分钟），后端会拒绝';
    if (episodeSeconds < 60) return '低于 60 秒，一般撑不住一个钩子—回报闭环';
    return '平台口径内（单集 ≤5 分钟）';
  }, [episodeSeconds]);

  const totalHint = useMemo(() => {
    const minutes = totalSeconds / 60;
    if (minutes < 100 || minutes > 150) return `平台常见单部 100~150 分钟，当前 ${minutes.toFixed(0)} 分钟`;
    return `单部 ${minutes.toFixed(0)} 分钟，约 ${Math.round(totalSeconds / episodeSeconds)} 集`;
  }, [totalSeconds, episodeSeconds]);

  const canSubmit =
    (sourceType === 'novel' && !!novelId)
    || (sourceType === 'ranking' && !!bookId)
    || (sourceType === 'import' && !!importFile);

  const onSubmit = async () => {
    const payload: CreateProjectPayload = {
      source_type: sourceType,
      novel_id: sourceType === 'novel' ? novelId : '',
      book_id: sourceType === 'ranking' ? bookId ?? '' : '',
      filename: sourceType === 'import' ? importFile?.filename ?? '' : '',
      content: sourceType === 'import' ? importFile?.content ?? '' : '',
      target_episode_seconds: episodeSeconds,
      target_total_seconds: totalSeconds,
      rights_status: rightsStatus,
      budget_cents: budgetCents,
    };
    const id = await submitProject(payload);
    if (id) navigate(`/creative/drama/${id}`);
  };

  return (
    <div style={{ padding: '20px 24px 48px' }}>
      <Title level={4} style={{ marginBottom: 4 }}>漫剧工坊</Title>
      <Text type="secondary">
        支持站内作品、AI 扫榜作品与本地小说文本三源立项，自动生成分集改编与单集剧本。
      </Text>

      {error && (
        <Alert
          style={{ marginTop: 12 }}
          type="error"
          showIcon
          closable
          message="操作失败"
          description={error}
          onClose={clearError}
        />
      )}

      <Card size="small" title="新建漫剧项目" style={{ marginTop: 16 }}>
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <Segmented
            value={sourceType}
            onChange={(v) => setSourceType(v as DramaSourceType)}
            options={(Object.keys(SOURCE_LABEL) as DramaSourceType[]).map((k) => ({
              label: SOURCE_LABEL[k], value: k,
            }))}
          />

          {sourceType === 'novel' && (
            <Select
              style={{ width: '100%' }}
              placeholder={loadingSources ? '正在读取站内作品…' : '选择站内已有作品'}
              loading={loadingSources}
              value={novelId}
              onChange={setNovelId}
              showSearch
              optionFilterProp="label"
              options={novelSources.map((n) => ({
                value: n.id,
                label: `${n.title}（${n.chapter_count} 章）`,
              }))}
              notFoundContent={loadingSources ? '加载中' : '站内没有可读到的作品'}
            />
          )}

          {sourceType === 'ranking' && (
            <Space direction="vertical" size={8} style={{ width: '100%' }}>
              <Space wrap>
                <RankingPicker onPick={onPickBook} pickedId={bookId} />
                {bookId && (
                  <Button size="small" type="text" onClick={() => { setBookId(null); setPickedTitle(''); setBookText(null); }}>
                    清除选择
                  </Button>
                )}
              </Space>
              {bookId ? (
                <>
                  <Text>已选：《{pickedTitle}》</Text>
                  <SourceTextGate
                    bookId={bookId}
                    title={pickedTitle}
                    hasText={!!bookText?.has_text}
                    textComplete={bookText?.text_complete ?? true}
                    chapterCount={bookText?.chapter_count ?? 0}
                    missingChapters={bookText?.missing_chapters ?? 0}
                    store={bookText?.store ?? null}
                  />
                </>
              ) : (
                <Text type="secondary">还没选书。榜单、名次与"正文在不在库"都在面板里看。</Text>
              )}
            </Space>
          )}

          {sourceType === 'import' && (
            <Upload
              accept=".txt,.md"
              maxCount={1}
              showUploadList={false}
              beforeUpload={async (file) => {
                const text = await (file as unknown as File).text();
                setImportFile({ filename: file.name, content: text });
                return false; // 不自动上传，内容随立项请求一起提交
              }}
            >
              <Button>选择 .txt / .md 小说文件</Button>
            </Upload>
          )}
          {sourceType === 'import' && importFile && (
            <Text type="secondary">
              已读取《{importFile.filename}》{importFile.content.length} 字
              {importFile.content.length < 200 && '（少于 200 字，后端会拒绝立项）'}
            </Text>
          )}

          <Row gutter={12}>
            <Col span={6}>
              <Text type="secondary" style={{ fontSize: 12 }}>单集时长（分钟）</Text>
              <InputNumber
                style={{ width: '100%' }} min={0.5} max={10} step={0.5}
                value={episodeSeconds / 60} onChange={(v) => setEpisodeSeconds(Math.round((v ?? 2) * 60))}
              />
              <Text type={episodeSeconds > 300 ? 'danger' : 'secondary'} style={{ fontSize: 12 }}>
                {episodeHint}
              </Text>
            </Col>
            <Col span={6}>
              <Text type="secondary" style={{ fontSize: 12 }}>整部总时长（分钟）</Text>
              <InputNumber
                style={{ width: '100%' }} min={10} max={200} step={10}
                value={totalSeconds / 60} onChange={(v) => setTotalSeconds(Math.round((v ?? 120) * 60))}
              />
              <Text type="secondary" style={{ fontSize: 12 }}>{totalHint}</Text>
            </Col>
            <Col span={6}>
              <Text type="secondary" style={{ fontSize: 12 }}>权利状态</Text>
              {sourceType === 'ranking' ? (
                <>
                  <div><Tag color="green">平台 IP 库 · 直接放行</Tag></div>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    AI 扫榜来的作品都在平台 IP 库内，确权由平台侧处理，这里不要求授权证据
                  </Text>
                </>
              ) : (
                <>
                  <Select
                    style={{ width: '100%' }}
                    value={rightsStatus}
                    onChange={(v) => setRightsStatus(v as DramaRightsStatus)}
                    options={Object.entries(RIGHTS_LABEL).map(([value, label]) => ({ value, label }))}
                  />
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    仅作提示，不阻断生产
                  </Text>
                </>
              )}
            </Col>
            <Col span={6}>
              <Text type="secondary" style={{ fontSize: 12 }}>预算记录（元，0=未设）</Text>
              <InputNumber
                style={{ width: '100%' }} min={0} step={10}
                value={budgetCents / 100} onChange={(v) => setBudgetCents(Math.round((v ?? 0) * 100))}
              />
              <Text type="secondary" style={{ fontSize: 12 }}>
                {budgetCents === 0 ? '仅作记录：花费未计量、不会拦截生成' : `记录 ¥${(budgetCents / 100).toFixed(0)}（花费未计量，不拦截）`}
              </Text>
            </Col>
          </Row>

          <Tooltip title={canSubmit ? '' : '先把输入源选出来'}>
            <Button type="primary" disabled={!canSubmit} loading={submitting} onClick={onSubmit}>
              立项并进入工作台
            </Button>
          </Tooltip>
        </Space>
      </Card>

      <Card
        size="small"
        style={{ marginTop: 16 }}
        title={`项目（${projects.length}）`}
        extra={<Button size="small" autoInsertSpace={false} loading={loadingList} onClick={() => void loadProjects()}>刷新</Button>}
      >
        {!loadingList && projects.length === 0 ? (
          <EmptyState icon="library" title="还没有项目 —— 用上方表单选一个输入源立项" size="compact" />
        ) : (
          <Table<DramaProject>
            rowKey="id"
            size="small"
            loading={loadingList}
            dataSource={projects}
            pagination={{ pageSize: 10 }}
            columns={[
              {
                title: '作品', dataIndex: 'title', ellipsis: true,
                render: (t: string, r) => (
                  <Space direction="vertical" size={0}>
                    <a onClick={() => navigate(`/creative/drama/${r.id}`)}>{t}</a>
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      {SOURCE_LABEL[r.source_type]}｜{(r.word_count / 10000).toFixed(1)} 万字
                    </Text>
                  </Space>
                ),
              },
              {
                title: '权利', dataIndex: 'rights_status', width: 110,
                render: (s: string) => <Tag color={rightsColor(s)}>{RIGHTS_LABEL[s] ?? s}</Tag>,
              },
              {
                title: '镜头进度', width: 230,
                render: (_: unknown, r) => {
                  const c = (r as DramaProject & { counts?: { requested: number; success: number; failed: number; effective: number } }).counts;
                  if (!c) return <Text type="secondary">未取到</Text>;
                  return (
                    <Space size={4}>
                      <Statistic title="" value={c.requested} suffix="请求" valueStyle={{ fontSize: 14 }} />
                      <Text type="secondary">/</Text>
                      <Statistic value={c.success} suffix="成功" valueStyle={{ fontSize: 14 }} />
                      <Text type="secondary">/</Text>
                      <Text type={c.failed > 0 ? 'danger' : 'secondary'}>{c.failed} 失败</Text>
                      <Text type="secondary">/</Text>
                      <Text type="success">{c.effective} 有效</Text>
                    </Space>
                  );
                },
              },
              { title: '阶段', dataIndex: 'status', width: 90 },
              {
                title: '', width: 96,
                render: (_: unknown, r) => (
                  <Button size="small" onClick={() => navigate(`/creative/drama/${r.id}`)}>进入</Button>
                ),
              },
            ]}
          />
        )}
      </Card>
    </div>
  );
}
