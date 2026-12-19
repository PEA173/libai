/**
 * V11.4: 下载书库详情抽屉
 *
 * 补全下载书库前端能力，对接后端 /api/v1/downloader/library/* 已有端点：
 * - 概览与质检：质量报告（完整度、缺失/失败章节）、一键补齐缺失章、删除、导出TXT
 * - 章节阅读：分页章节列表 + 单章正文阅读
 */
import React, { useState, useEffect, useCallback, useRef } from 'react';
import { panelWidth } from '@/design-system/layout/panelBounds';
import {
  Modal,
  Tabs,
  Button,
  Tag,
  Space,
  Typography,
  Progress,
  Statistic,
  Row,
  Col,
  List,
  Spin,
  Empty,
  Popconfirm,
  App,
  Pagination,
  Collapse,
} from 'antd';
import {
  FileTextOutlined,
  DeleteOutlined,
  ToolOutlined,
  ReloadOutlined,
  ArrowLeftOutlined,
  ReadOutlined,
  LeftOutlined,
  RightOutlined,
  GlobalOutlined,
} from '@ant-design/icons';
import {
  getQualityReport,
  retryMissingChapters,
  getNovelChapters,
  getChapterContent,
  getNovelChapterNumbers,
  deleteNovel,
  type QualityReport,
} from '../../api/downloader';
import ChapterCatalogPanel from '../../components/downloader/ChapterCatalogPanel';

const { Text, Title, Paragraph } = Typography;

const CHAPTER_PAGE_SIZE = 50;

interface DownloadedNovelDrawerProps {
  open: boolean;
  novel: any | null;
  isDark: boolean;
  exporting: boolean;
  onClose: () => void;
  /** 删除成功后回调（父组件刷新书库列表） */
  onDeleted: () => void;
  /** 触发自愈型 TXT 导出（复用父组件 handleExportTxt） */
  onExportTxt: (novelId: string) => void;
  /** V22.24 试读：打开抽屉后自动打开该章节（如第 1 章） */
  autoOpenChapter?: number;
  /** 以独立工作区标签页（Tab）形态渲染 */
  asPage?: boolean;
}

const DownloadedNovelDrawer: React.FC<DownloadedNovelDrawerProps> = ({
  open,
  novel,
  isDark: _isDark,
  exporting,
  onClose,
  onDeleted,
  onExportTxt,
  autoOpenChapter,
  asPage = false,
}) => {
  const { message } = App.useApp();
  const novelId: string = novel?.id || '';
  const chaptersContentRef = useRef<HTMLDivElement>(null);

  // ── 质量报告 ──
  const [report, setReport] = useState<QualityReport | null>(null);
  const [reportLoading, setReportLoading] = useState(false);

  const loadReport = useCallback(async () => {
    if (!novelId) return;
    setReportLoading(true);
    try {
      const r = await getQualityReport(novelId);
      setReport(r);
    } catch (e: any) {
      message.error(`获取质量报告失败: ${e?.message || '未知错误'}`);
    } finally {
      setReportLoading(false);
    }
  }, [novelId, message]);

  // ── 章节列表 ──
  const [chapters, setChapters] = useState<any[]>([]);
  const [chapterTotal, setChapterTotal] = useState(0);
  const [chapterPage, setChapterPage] = useState(1);
  const [chaptersLoading, setChaptersLoading] = useState(false);

  const loadChapters = useCallback(
    async (page: number) => {
      if (!novelId) return;
      setChaptersLoading(true);
      try {
        const res: any = await getNovelChapters(novelId, page, CHAPTER_PAGE_SIZE);
        const d = res?.data ?? res;
        setChapters(Array.isArray(d?.chapters) ? d.chapters : []);
        setChapterTotal(d?.total ?? 0);
        setChapterPage(page);
      } catch (e: any) {
        message.error(`获取章节列表失败: ${e?.message || '未知错误'}`);
      } finally {
        setChaptersLoading(false);
      }
    },
    [novelId, message]
  );

  // ── 单章阅读 ──
  const [readingChapter, setReadingChapter] = useState<any | null>(null);
  const [readingLoading, setReadingLoading] = useState(false);
  /** 已下载章节号（升序），供上一章/下一章导航 */
  const [chapterNumbers, setChapterNumbers] = useState<number[]>([]);
  /** V26.4: 完整目录 Tab 中点击已下载章节 → 跳转章节阅读并切 Tab */
  const [activeTab, setActiveTab] = useState('catalog');

  const loadChapterNumbers = useCallback(async () => {
    if (!novelId) return;
    try {
      const res: any = await getNovelChapterNumbers(novelId);
      const d = res?.data ?? res;
      if (Array.isArray(d?.numbers)) {
        setChapterNumbers(d.numbers.map((n: any) => Number(n)));
      }
    } catch {
      // 导航缺失不阻塞阅读
      setChapterNumbers([]);
    }
  }, [novelId]);

  const openChapter = useCallback(
    async (chapterNumber: number) => {
      setReadingLoading(true);
      try {
        const res: any = await getChapterContent(novelId, chapterNumber);
        const d = res?.data ?? res;
        setReadingChapter(d);
      } catch (e: any) {
        message.error(`获取章节内容失败: ${e?.message || '未知错误'}`);
      } finally {
        setReadingLoading(false);
      }
    },
    [novelId, message]
  );

  /** 上一章/下一章：基于已下载章节号序列导航（已下载才可跳） */
  const currentIdx = readingChapter ? chapterNumbers.indexOf(Number(readingChapter.chapter_number)) : -1;
  const prevChapterNumber = currentIdx > 0 ? chapterNumbers[currentIdx - 1] : null;
  const nextChapterNumber = currentIdx >= 0 && currentIdx < chapterNumbers.length - 1 ? chapterNumbers[currentIdx + 1] : null;

  // ── 补齐缺失章 ──
  const [retrying, setRetrying] = useState(false);
  /* 批4B 类别1：补齐启动后自动轮询报告（5 秒一次、最多 5 分钟），
     缺失清零自动刷新目录并提示，不再叫用户自己点「刷新报告」。 */
  const retryPollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const stopRetryPoll = useCallback(() => {
    if (retryPollRef.current) { clearInterval(retryPollRef.current); retryPollRef.current = null; }
  }, []);
  useEffect(() => () => stopRetryPoll(), [stopRetryPoll]);
  useEffect(() => { if (!open) stopRetryPoll(); }, [open, stopRetryPoll]);
  const handleRetryMissing = useCallback(async () => {
    setRetrying(true);
    try {
      const res = await retryMissingChapters(novelId);
      if (res.retry_count === 0) {
        message.success(res.message || '没有缺失章节需要补齐');
      } else {
        message.info(`补齐任务已启动（${res.retry_count} 章），正在自动跟进，补齐完会提示你`);
        stopRetryPoll();
        let polls = 0;
        retryPollRef.current = setInterval(() => {
          polls += 1;
          void (async () => {
            try {
              const r = await getQualityReport(novelId);
              setReport(r);
              const left = (r.missing_chapters?.length || 0) + (r.failed_chapters?.length || 0);
              if (left === 0) {
                stopRetryPoll();
                message.success('缺失章节已补齐');
                void loadChapterNumbers();
                void loadChapters(chapterPage);
              } else if (polls >= 60) {
                stopRetryPoll();
                message.info(`自动跟进已停（仍缺 ${left} 章），可再点「补齐缺失章节」重试`);
              }
            } catch { if (polls >= 60) stopRetryPoll(); }
          })();
        }, 5000);
      }
    } catch (e: any) {
      message.error(`补齐任务启动失败: ${e?.response?.data?.detail || e?.message || '未知错误'}`);
    } finally {
      setRetrying(false);
    }
  }, [novelId, message, stopRetryPoll, loadChapterNumbers, loadChapters, chapterPage]);

  // ── 删除 ──
  const [deleting, setDeleting] = useState(false);
  const handleDelete = useCallback(async () => {
    setDeleting(true);
    try {
      await deleteNovel(novelId);
      message.success(`《${novel?.title || ''}》已从下载书库删除`);
      onClose();
      onDeleted();
    } catch (e: any) {
      message.error(`删除失败: ${e?.response?.data?.detail || e?.message || '未知错误'}`);
    } finally {
      setDeleting(false);
    }
  }, [novelId, novel, message, onClose, onDeleted]);

  // 打开抽屉时加载数据并重置阅读态
  useEffect(() => {
    if (open && novelId) {
      setReadingChapter(null);
      setChapterNumbers([]);
      setActiveTab('catalog');
      loadReport();
      loadChapters(1);
      loadChapterNumbers();
    }
  }, [open, novelId, loadReport, loadChapters, loadChapterNumbers]);

  // 试读模式：章节号加载完成后自动打开指定章节（如第一章）
  useEffect(() => {
    if (open && autoOpenChapter && chapterNumbers.length > 0 && !readingChapter && !readingLoading) {
      void openChapter(autoOpenChapter);
    }
  }, [open, autoOpenChapter, chapterNumbers, readingChapter, readingLoading, openChapter]);

  // 章节切换时自动滚动到顶部
  useEffect(() => {
    if (chaptersContentRef.current) {
      chaptersContentRef.current.scrollTop = 0;
    }
    const drawerBody = document.querySelector('.ant-drawer-body') as HTMLElement;
    if (drawerBody) drawerBody.scrollTop = 0;
  }, [readingChapter?.chapter_number]);

  const completenessPercent = report ? Math.round((report.completeness ?? 0) * 100) : 0;
  const missingList = report?.missing_chapters ?? [];

  const overviewTab = (
    <Spin spinning={reportLoading}>
      <Row gutter={[16, 16]} align="middle">
        <Col span={8} style={{ textAlign: 'center' }}>
          <Progress
            type="circle"
            percent={completenessPercent}
            size={110}
            status={completenessPercent >= 100 ? 'success' : 'active'}
          />
          <div style={{ marginTop: 8 }}>
            <Text type="secondary">下载完整度</Text>
          </div>
        </Col>
        <Col span={16}>
          <Row gutter={[16, 16]}>
            <Col span={12}>
              <Statistic title="总章节" value={report?.total_chapters ?? novel?.total_chapters ?? 0} />
            </Col>
            <Col span={12}>
              <Statistic title="已下载" value={report?.downloaded_chapters ?? novel?.downloaded_chapters ?? 0} />
            </Col>
            <Col span={12}>
              <Statistic
                title="缺失章节"
                value={missingList.length}
                valueStyle={missingList.length > 0 ? { color: 'var(--ds-warning-500)' } : undefined}
              />
            </Col>
            <Col span={12}>
              <Statistic title="质量评分" value={report?.quality_score ?? 0} precision={1} />
            </Col>
          </Row>
        </Col>
      </Row>

      {missingList.length > 0 && (
        <div style={{ marginTop: 20 }}>
          <Text strong>缺失章节号：</Text>
          <div style={{ marginTop: 8, maxHeight: 120, overflow: 'auto' }}>
            {missingList.slice(0, 100).map((n) => (
              <Tag key={n} color="orange" style={{ marginBottom: 4 }}>
                第{n}章
              </Tag>
            ))}
            {missingList.length > 100 && <Text type="secondary">…等共 {missingList.length} 章</Text>}
          </div>
        </div>
      )}

      <Space wrap style={{ marginTop: 24 }}>
        <Button icon={<ReloadOutlined />} onClick={loadReport}>
          刷新报告
        </Button>
        <Button
          type="primary"
          ghost
          icon={<ToolOutlined />}
          loading={retrying}
          disabled={missingList.length === 0}
          onClick={handleRetryMissing}
        >
          补齐缺失章节
        </Button>
        <Button
          type="primary"
          icon={<FileTextOutlined />}
          loading={exporting}
          onClick={() => onExportTxt(novelId)}
        >
          导出TXT
        </Button>
        <Popconfirm
          title="删除下载作品"
          description={`确定删除《${novel?.title || ''}》及其全部已下载章节？此操作不可恢复。`}
          okText="删除"
          okButtonProps={{ danger: true }}
          cancelText="取消"
          onConfirm={handleDelete}
        >
          <Button danger icon={<DeleteOutlined />} loading={deleting}>
            删除
          </Button>
        </Popconfirm>
      </Space>
    </Spin>
  );

  const chaptersTab = readingChapter ? (
    <div ref={chaptersContentRef}>
      {/* 章节导航：上一章 / 下一章 + 返回列表 + 番茄原文跳转 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12, flexWrap: 'wrap' }}>
        <Button
          icon={<ArrowLeftOutlined />}
          onClick={() => setReadingChapter(null)}
          size="small"
        >
          返回列表
        </Button>
        <Button
          size="small"
          icon={<LeftOutlined />}
          disabled={prevChapterNumber === null}
          loading={readingLoading}
          onClick={() => prevChapterNumber !== null && openChapter(prevChapterNumber)}
        >
          上一章
        </Button>
        <Button
          size="small"
          disabled={nextChapterNumber === null}
          loading={readingLoading}
          onClick={() => nextChapterNumber !== null && openChapter(nextChapterNumber)}
        >
          下一章
          <RightOutlined />
        </Button>
        {(() => {
          const bookId = String(novel?.source_book_id ?? novel?.id ?? '').replace(/^fanqie_/, '');
          if (!/^\d{10,}$/.test(bookId)) return null;
          return (
            <Button
              size="small"
              type="primary"
              ghost
              icon={<GlobalOutlined />}
              style={{ marginLeft: 'auto' }}
              onClick={() => window.open(`https://fanqienovel.com/page/${bookId}`, '_blank')}
            >
              番茄原文
            </Button>
          );
        })()}
      </div>
      <Title level={5} style={{ marginTop: 0 }}>
        {readingChapter.title || `第${readingChapter.chapter_number}章`}
      </Title>
      <Paragraph
        style={{
          whiteSpace: 'pre-wrap',
          fontSize: 14,
          lineHeight: 1.9,
          color: 'var(--ds-text-primary)',
        }}
      >
        {readingChapter.content || '（本章暂无内容）'}
      </Paragraph>
      {/* 章节底部导航 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 20, flexWrap: 'wrap', borderTop: '1px solid var(--ds-border-subtle)', paddingTop: 16 }}>
        <Button
          icon={<ArrowLeftOutlined />}
          onClick={() => setReadingChapter(null)}
          size="small"
        >
          返回列表
        </Button>
        <Button
          size="small"
          icon={<LeftOutlined />}
          disabled={prevChapterNumber === null}
          loading={readingLoading}
          onClick={() => prevChapterNumber !== null && openChapter(prevChapterNumber)}
        >
          上一章
        </Button>
        <Button
          size="small"
          disabled={nextChapterNumber === null}
          loading={readingLoading}
          onClick={() => nextChapterNumber !== null && openChapter(nextChapterNumber)}
        >
          下一章
          <RightOutlined />
        </Button>
        {(() => {
          const bookId = String(novel?.source_book_id ?? novel?.id ?? '').replace(/^fanqie_/, '');
          if (!/^\d{10,}$/.test(bookId)) return null;
          return (
            <Button
              size="small"
              type="primary"
              ghost
              icon={<GlobalOutlined />}
              style={{ marginLeft: 'auto' }}
              onClick={() => window.open(`https://fanqienovel.com/page/${bookId}`, '_blank')}
            >
              番茄原文
            </Button>
          );
        })()}
      </div>
    </div>
  ) : (
    <Spin spinning={chaptersLoading || readingLoading}>
      {chapters.length === 0 && !chaptersLoading ? (
        <Empty description="暂无已下载章节" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      ) : (
        <>
          <List
            size="small"
            dataSource={chapters}
            renderItem={(ch: any) => (
              <List.Item
                style={{ cursor: 'pointer', paddingLeft: 4, paddingRight: 4 }}
                onClick={() => openChapter(ch.chapter_number)}
                actions={[
                  <Text key="wc" type="secondary" style={{ fontSize: 12 }}>
                    {ch.word_count ? `${ch.word_count} 字` : ''}
                  </Text>,
                ]}
              >
                <Space>
                   <ReadOutlined style={{ color: 'var(--ds-accent)' }} />
                  <Text>{ch.title || `第${ch.chapter_number}章`}</Text>
                </Space>
              </List.Item>
            )}
          />
          <Pagination
            style={{ marginTop: 12, textAlign: 'right' }}
            current={chapterPage}
            pageSize={CHAPTER_PAGE_SIZE}
            total={chapterTotal}
            showSizeChanger={false}
            size="small"
            onChange={(p) => loadChapters(p)}
          />
        </>
      )}
    </Spin>
  );

  const headerTitle = (
    <Space>
      {asPage && (
        <Button
          size="small"
          type="text"
          icon={<ArrowLeftOutlined />}
          onClick={onClose}
          style={{ padding: '0 6px', color: 'var(--ds-text-secondary)' }}
        >
          返回
        </Button>
      )}
      <FileTextOutlined style={{ color: 'var(--ds-accent)' }} />
      <span>{novel?.title || '下载详情'}</span>
      <Text type="secondary" style={{ fontSize: 12 }}>
        {novel?.author || ''}
      </Text>
    </Space>
  );

  const tabsBody = (
    <Tabs
      activeKey={activeTab}
      onChange={setActiveTab}
      items={[
        {
          key: 'catalog',
          label: '完整目录',
          children: (
            <>
              {/* V26.8: 简介并入完整目录（用户要求） */}
              {novel?.description && (
                <div
                  style={{
                    marginBottom: 12,
                    padding: '10px 12px',
                    borderRadius: 8,
                    background: 'var(--ds-bg-subtle)',
                    border: '1px solid var(--ds-border-subtle)',
                  }}
                >
                  <Text type="secondary" style={{ fontSize: 11, display: 'block', marginBottom: 4 }}>
                    简介
                  </Text>
                  <Text style={{ fontSize: 12.5, lineHeight: 1.7, whiteSpace: 'pre-wrap', color: 'var(--ds-text-primary)' }}>
                    {novel.description}
                  </Text>
                </div>
              )}
              {/* V26.8: 概览与质检合并进完整目录（折叠默认收起，展开看完整度/统计/质检） */}
              <Collapse
                ghost
                items={[
                  {
                    key: 'ovq',
                    label: '📊 概览与质检（下载完整度 / 章节统计 / 质检报告）',
                    children: overviewTab,
                  },
                ]}
                style={{ marginBottom: 12 }}
              />
              <ChapterCatalogPanel
                novelId={novelId}
                subtitle="官方目录 × 下载状态逐章对齐"
                onOpenChapter={(n) => {
                  setActiveTab('chapters');
                  void openChapter(n);
                }}
              />
            </>
          ),
        },
        { key: 'chapters', label: `章节阅读（${chapterTotal}）`, children: chaptersTab },
      ]}
    />
  );

  if (asPage) {
    return (
      <div
        style={{
          height: '100%',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
          background: 'var(--ds-canvas)',
        }}
      >
        <div
          style={{
            padding: '12px 20px',
            borderBottom: '1px solid var(--ds-border-subtle)',
            background: 'var(--ds-surface)',
            flexShrink: 0,
          }}
        >
          {headerTitle}
        </div>
        <div style={{ flex: 1, minHeight: 0, overflow: 'auto', padding: '14px 20px 24px' }}>
          {tabsBody}
        </div>
      </div>
    );
  }

  return (
    <Modal
      destroyOnClose={true}
      title={headerTitle}
      open={open}
      onCancel={onClose}
      footer={null}
      centered
      width={panelWidth(960)}
    >
      <div style={{ maxHeight: '72vh', overflowY: 'auto' }}>{tabsBody}</div>
    </Modal>
  );
};

export default DownloadedNovelDrawer;

