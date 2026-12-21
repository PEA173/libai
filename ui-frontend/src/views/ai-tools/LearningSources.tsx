/**
 * 学习来源面板 — 「创作思想与方法学习引擎」原文层 UI。
 *
 * 通用来源库：经典著作 / 文学作品 / 文艺理论 / 创作技法均可导入
 * （粘贴或上传 .txt/.md）。方法提炼（原文→方法卡→创作技能）是下一层管线。
 * 全局库不挂作品；与「作品分析」（流水线产物）在学习引擎顶层分列两个 tab。
 */
import { useCallback, useEffect, useState } from 'react';
import {
  App, Alert, Button, Card, Input, List, Modal,
  Segmented, Select, Space, Tag, Typography, Upload,
} from 'antd';
import { InlineSplitPanel } from '@/components/layout/InlineSplitPanel';
import { EmptyState } from '@/design-system/feedback';
import {
  DeleteOutlined, FileAddOutlined, PlusOutlined, ReadOutlined,
  ReloadOutlined, SearchOutlined, ThunderboltOutlined,
} from '@ant-design/icons';
import {
  CATEGORY_OPTIONS, categoryLabel, learningSourcesApi,
  type LearningSourceItem,
} from '@/api/learning';

const { Text, Paragraph } = Typography;
const { TextArea } = Input;

/**
 * 取后端失败原因。HTTPException 会被全局异常处理器改写成
 * `{success:false, msg:'…'}`，`detail` 只在原生形状里存在——只读 detail 就永远拿到兜底文案。
 */
function apiReason(e: any): string {
  const d = e?.response?.data;
  return d?.msg || d?.detail || d?.message || e?.message || '未知原因';
}

/** 分类 Tag 配色 */
const CATEGORY_COLOR: Record<string, string> = {
  classic: 'purple',
  literature: 'geekblue',
  theory: 'cyan',
  craft: 'orange',
  other: 'default',
};

export default function LearningSources({
  onDistill,
}: {
  /** 点「提炼方法」时由父级切到方法卡那一屏并预选这篇来源 */
  onDistill?: (sourceId: number, title: string) => void;
} = {}) {
  const { message, modal } = App.useApp();

  const [items, setItems] = useState<LearningSourceItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [category, setCategory] = useState<string>('all');
  const [keyword, setKeyword] = useState('');

  const [importOpen, setImportOpen] = useState(false);
  const [importForm, setImportForm] = useState({
    title: '', author: '', category: 'classic', content: '',
  });
  const [importing, setImporting] = useState(false);
  const [uploading, setUploading] = useState(false);

  const [reading, setReading] = useState<LearningSourceItem | null>(null);
  const [readingLoading, setReadingLoading] = useState(false);
  const [readingContent, setReadingContent] = useState('');
  // 失败原因钉在面板上，不靠一闪而过的 toast：拿错误冒充空库是这个面板最早会犯的错
  const [loadError, setLoadError] = useState('');
  const [readError, setReadError] = useState('');
  const [rowError, setRowError] = useState('');

  const load = useCallback(async (cat = category, kw = keyword) => {
    setLoading(true);
    try {
      const r = await learningSourcesApi.list({
        category: cat === 'all' ? undefined : cat,
        keyword: kw.trim() || undefined,
      });
      setItems(r.items);
      setLoadError('');
      setRowError('');
    } catch (e: any) {
      // 拦截器已经把后端原因弹过一次，这里不再重复弹，只把「没取到」留在原地
      setItems([]);
      setLoadError(`学习来源列表没取到：${apiReason(e)}`);
      console.warn('[learning-sources] 列表加载失败', e);
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [category, keyword]);

  useEffect(() => { load(); }, []); // 首次挂载加载

  // ---------- 导入（粘贴） ----------
  const openImport = () => {
    setImportForm({ title: '', author: '', category: category === 'all' ? 'classic' : category, content: '' });
    setImportOpen(true);
  };

  const submitImport = async () => {
    if (!importForm.title.trim()) { message.warning('请填写标题'); return; }
    if (!importForm.content.trim()) { message.warning('请粘贴正文内容'); return; }
    setImporting(true);
    try {
      const r = await learningSourcesApi.create({
        title: importForm.title.trim(),
        author: importForm.author.trim(),
        category: importForm.category,
        content: importForm.content,
      });
      if (!r?.id || typeof r.char_count !== 'number') throw new Error('后端没回导入结果');
      message.success(`已导入「${importForm.title.trim()}」（${r.char_count.toLocaleString()} 字）`);
      setImportOpen(false);
      await load();
    } catch (e: any) {
      // 弹窗保持打开、已填内容不丢；后端原因由拦截器统一弹出，这里不重复报一次
      console.warn('[learning-sources] 粘贴导入失败', apiReason(e));
    } finally {
      setImporting(false);
    }
  };

  // ---------- 导入（上传文件） ----------
  // antd 传给 beforeUpload 的 RcFile 运行时就是 File 本体（多一个 uid），
  // 早先按 UploadFile 标注要绕一层 `as unknown as File` 才编译得过，纯属自找。
  const beforeUpload = async (file: File) => {
    setUploading(true);
    try {
      const r = await learningSourcesApi.upload(file,
        category === 'all' ? 'classic' : category);
      if (!r?.id || typeof r.char_count !== 'number') throw new Error('后端没回导入结果');
      message.success(`已导入「${r.title}」（${r.char_count.toLocaleString()} 字）`);
      await load();
    } catch (e: any) {
      console.warn('[learning-sources] 文件导入失败', apiReason(e));
    } finally {
      setUploading(false);
    }
    return false; // 阻止 antd 自动上传
  };

  // ---------- 详情 ----------
  const openReading = async (item: LearningSourceItem) => {
    setReading(item);
    setReadingLoading(true);
    setReadingContent('');
    setReadError('');
    try {
      const d = await learningSourcesApi.get(item.id);
      const text = d?.content || '';
      setReadingContent(text);
      if (!text) setReadError('后端返回的正文为空（来源可能在库里被截断或已删）');
    } catch (e: any) {
      setReadError(`正文没取到：${apiReason(e)}`);
      console.warn('[learning-sources] 详情加载失败', apiReason(e));
    } finally {
      setReadingLoading(false);
    }
  };

  // ---------- 删除 ----------
  const confirmRemove = (item: LearningSourceItem) => {
    modal.confirm({
      title: `删除学习来源「${item.title}」？`,
      content: '删除后不再出现在来源库（数据保留可追溯）。',
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          const out = await learningSourcesApi.remove(item.id);
          if (!out?.id) throw new Error('后端没回删除结果');
          message.success('已删除');
          await load();
        } catch (e: any) {
          // 不能 throw：modal.confirm 的 onOk 被 reject 时 antd 不吞，浏览器里就是一条
          // Unhandled Rejection（还会污染 e2e 的"无 JS 错误"判定）。
          // 失败就地写在面板上，行也留在列表里——删除失败不能长得像已经删掉了。
          setRowError(`删除「${item.title}」没删掉：${apiReason(e)}`);
          console.warn('[learning-sources] 删除失败', apiReason(e));
        }
      },
    });
  };

  return (
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Alert
        type="info"
        showIcon
        title="学习来源库：导入经典著作与理论文本，作为「方法提炼」的原文基础"
        description="学习的是方法而不是结论——原文在这里入库，之后由方法提炼管线拆解成可执行的创作方法卡与技能（下一步）。学习内容与作品数据分离，全局可用。"
      />

      {/* 工具行：导入 / 上传 / 筛选（边角批1 第11项：工具行不再套卡，
          与说明条/来源列表卡三卡叠放收敛为说明+工具行+列表卡） */}
      <div>
        <Space wrap>
          <Button type="primary" icon={<PlusOutlined />} onClick={openImport}>
            粘贴导入
          </Button>
          <Upload
            accept=".txt,.md"
            showUploadList={false}
            beforeUpload={beforeUpload}
            disabled={uploading}
          >
            <Button icon={<FileAddOutlined />} loading={uploading}>
              上传文件（.txt/.md）
            </Button>
          </Upload>
          <Segmented
            value={category}
            onChange={(v) => { setCategory(v as string); load(v as string, keyword); }}
            options={[{ value: 'all', label: '全部' }, ...CATEGORY_OPTIONS]}
          />
          <Input
            allowClear
            prefix={<SearchOutlined />}
            placeholder="搜标题 / 作者 / 正文"
            style={{ width: 200 }}
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            onPressEnter={() => load(category, keyword)}
          />
          <Button icon={<ReloadOutlined />} loading={loading} onClick={() => load()}>
            刷新
          </Button>
        </Space>
      </div>

      {/* 来源列表 + 页内全文阅读分栏 (Scheme D) */}
      <InlineSplitPanel
        testId="learning-sources-split"
        detailOpen={!!reading}
        detailTitle={
          reading ? (
            <Space wrap>
              <span>{reading.title}</span>
              {reading.author && <Text type="secondary">{reading.author}</Text>}
              <Tag color={CATEGORY_COLOR[reading.category] || 'default'}>
                {categoryLabel(reading.category)}
              </Tag>
            </Space>
          ) : '学习来源'
        }
        onCloseDetail={() => setReading(null)}
        detailWidth="min(580px, 48%)"
        detailContent={
          readingLoading ? (
            <Text type="secondary">加载中…</Text>
          ) : readError ? (
            <Alert
              type="error"
              showIcon
              title="这篇的正文没读出来"
              description={readError}
              action={reading
                ? <Button size="small" onClick={() => openReading(reading)}>重试</Button>
                : undefined}
            />
          ) : (
            <Paragraph style={{ whiteSpace: 'pre-wrap', lineHeight: 1.9 }}>
              {readingContent}
            </Paragraph>
          )
        }
      >
      <Card size="small" title={
        <Space>
          <ReadOutlined /> 来源列表
          <Text type="secondary">（{loadError ? '未知' : items.length}）</Text>
        </Space>
      }>
        {loadError ? (
          <Alert
            type="error"
            showIcon
            title="这一栏现在没有可信的计数"
            description={loadError}
            action={<Button size="small" onClick={() => load()}>重新取一次</Button>}
          />
        ) : (
          <>
            {/* 动作失败时列表必须照常显示：藏掉列表就等于把"行还在"这条证据也藏了 */}
            {rowError && (
              <Alert
                type="error"
                showIcon
                style={{ marginBottom: 12 }}
                title="这一步没做成，下面这列表还是操作前的样子"
                description={rowError}
                action={<Button size="small" onClick={() => load()}>重新取一次</Button>}
              />
            )}
            {loading ? (
              <div style={{ textAlign: 'center', padding: 32 }}><Text type="secondary">加载中…</Text></div>
            ) : items.length === 0 ? (
              <EmptyState className="ds-empty-state-fill-card" icon="book-marked" title="还没有学习来源" description="点上方「粘贴导入」贴原文，或「上传文件」导入 .txt/.md" />
            ) : (
          <List
            itemLayout="vertical"
            size="small"
            dataSource={items}
            renderItem={(item) => (
              <List.Item
                key={item.id}
                actions={[
                  <Button key="read" type="link" size="small" icon={<ReadOutlined />}
                    onClick={() => openReading(item)}>阅读全文</Button>,
                  ...(onDistill
                    ? [
                      <Button key="distill" type="link" size="small" icon={<ThunderboltOutlined />}
                        onClick={() => onDistill(item.id, item.title)}>提炼方法</Button>,
                    ]
                    : []),
                  <Button key="del" type="link" size="small" danger icon={<DeleteOutlined />}
                    onClick={() => confirmRemove(item)}>删除</Button>,
                ]}
              >
                <List.Item.Meta
                  title={
                    <Space wrap>
                      <Text strong>{item.title}</Text>
                      {item.author && <Text type="secondary">{item.author}</Text>}
                      <Tag color={CATEGORY_COLOR[item.category] || 'default'}>
                        {categoryLabel(item.category)}
                      </Tag>
                      <Tag>{item.source_type === 'file' ? '文件' : '粘贴'}</Tag>
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        {item.char_count.toLocaleString()} 字
                      </Text>
                    </Space>
                  }
                  description={
                    <Paragraph
                      type="secondary"
                      style={{ marginBottom: 0 }}
                      ellipsis={{ rows: 2, expandable: false }}
                    >
                      {item.content_preview}
                    </Paragraph>
                  }
                />
              </List.Item>
            )}
          />
            )}
          </>
        )}
      </Card>
      </InlineSplitPanel>

      {/* 导入弹窗（粘贴文本） */}
      <Modal
        title="导入学习来源（粘贴文本）"
        open={importOpen}
        onCancel={() => setImportOpen(false)}
        onOk={submitImport}
        okText="导入"
        confirmLoading={importing}
        width={640}
        destroyOnHidden
      >
        <Space direction="vertical" size="middle" style={{ width: '100%', marginTop: 8 }}>
          <Input
            placeholder="标题（必填，如：实践论）"
            value={importForm.title}
            onChange={(e) => setImportForm({ ...importForm, title: e.target.value })}
          />
          <Space.Compact style={{ width: '100%' }}>
            <Input
              placeholder="作者（可选）"
              style={{ width: '40%' }}
              value={importForm.author}
              onChange={(e) => setImportForm({ ...importForm, author: e.target.value })}
            />
            <Select
              style={{ width: '60%' }}
              value={importForm.category}
              onChange={(v) => setImportForm({ ...importForm, category: v })}
              options={CATEGORY_OPTIONS}
            />
          </Space.Compact>
          <TextArea
            placeholder="粘贴原文正文（必填；自动清理控制字符，\r\n 统一为 \n）"
            autoSize={{ minRows: 10, maxRows: 20 }}
            value={importForm.content}
            onChange={(e) => setImportForm({ ...importForm, content: e.target.value })}
          />
          {importForm.content.length > 0 && (
            <Text type="secondary">{importForm.content.length.toLocaleString()} 字</Text>
          )}
        </Space>
      </Modal>
    </Space>
  );
}
