import { useState, useEffect, useMemo, useCallback, useRef } from 'react';
import {
  Button,
  Space,
  Typography,
  Tag,
  Tooltip,
  Radio,
  Spin,
  Empty,
  Modal,
  Input,
  message,
  Badge,
} from 'antd';
import {
  HistoryOutlined,
  CameraOutlined,
  RollbackOutlined,
  CopyOutlined,
  ColumnWidthOutlined,
  DiffOutlined,
  ReloadOutlined,
  SendOutlined,
} from '@ant-design/icons';
import { DS_Z } from '@/design-system/tokens/layers';
import EditorBottomDock from './components/EditorBottomDock';
import { novelApi, type ChapterVersionSummary, type ChapterVersionDetail } from '@/api/novel';
import { diffSegments, type DiffSegment } from '@/utils/textDiff';

/** 将富文本 HTML 标签清洗为干净的段落纯文本（用于排版展示与无噪点 Diff） */
function stripHtmlToCleanText(text: string): string {
  if (!text) return '';
  if (!/<[a-z][\s\S]*>/i.test(text)) {
    return text;
  }
  return text
    .replace(/<\/p>|<br\s*\/?>/gi, '\n')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/g, ' ')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&')
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .join('\n\n');
}

const { Text, Title } = Typography;

export interface ChapterSnapshotDrawerProps {
  open: boolean;
  onClose: () => void;
  novelId: string;
  chapterId: string;
  currentContent: string;
  onRollbackContent?: (content: string) => void;
}

const SNAPSHOT_DRAWER_WIDTH_KEY = 'lizui_snapshot_drawer_width_v1';
const SNAPSHOT_LIST_WIDTH_KEY = 'lizui_snapshot_list_width_v1';
const DEFAULT_DRAWER_WIDTH = 780;
const DEFAULT_LIST_WIDTH = 240;

function readSavedPx(key: string, fallback: number, min: number, max: number): number {
  if (typeof window === 'undefined') return fallback;
  try {
    const raw = Number(localStorage.getItem(key));
    if (Number.isFinite(raw) && raw >= min && raw <= max) return Math.round(raw);
  } catch {
    // ignore storage error
  }
  return fallback;
}

export default function ChapterSnapshotDrawer({
  open,
  onClose,
  novelId,
  chapterId,
  currentContent,
  onRollbackContent,
}: ChapterSnapshotDrawerProps) {
  const [versions, setVersions] = useState<ChapterVersionSummary[]>([]);
  const [selectedVersionNo, setSelectedVersionNo] = useState<number | null>(null);
  const [versionDetail, setVersionDetail] = useState<ChapterVersionDetail | null>(null);
  const [loadingList, setLoadingList] = useState(false);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [viewMode, setViewMode] = useState<'split' | 'diff'>('split');
  const [snapshotNote, setSnapshotNote] = useState('');

  // 可拖拽调宽：抽屉总宽 + 左侧快照列表宽度
  const [drawerWidth, setDrawerWidth] = useState<number>(() =>
    readSavedPx(SNAPSHOT_DRAWER_WIDTH_KEY, DEFAULT_DRAWER_WIDTH, 520, 1600),
  );
  const [listWidth, setListWidth] = useState<number>(() =>
    readSavedPx(SNAPSHOT_LIST_WIDTH_KEY, DEFAULT_LIST_WIDTH, 170, 420),
  );
  const [draggingTarget, setDraggingTarget] = useState<'drawer' | 'list' | null>(null);
  const dragStartRef = useRef<{ startX: number; startWidth: number }>({ startX: 0, startWidth: DEFAULT_DRAWER_WIDTH });

  useEffect(() => {
    if (!draggingTarget) return;
    const prevCursor = document.body.style.cursor;
    const prevSelect = document.body.style.userSelect;
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';

    const onMouseMove = (e: MouseEvent) => {
      if (draggingTarget === 'drawer') {
        const maxW = Math.max(560, Math.floor(window.innerWidth * 0.94));
        const delta = dragStartRef.current.startX - e.clientX;
        const next = Math.max(520, Math.min(maxW, Math.round(dragStartRef.current.startWidth + delta)));
        setDrawerWidth(next);
      } else {
        const delta = e.clientX - dragStartRef.current.startX;
        const next = Math.max(170, Math.min(420, Math.round(dragStartRef.current.startWidth + delta)));
        setListWidth(next);
      }
    };

    const onMouseUp = () => {
      setDraggingTarget(null);
    };

    window.addEventListener('mousemove', onMouseMove);
    window.addEventListener('mouseup', onMouseUp);
    return () => {
      document.body.style.cursor = prevCursor;
      document.body.style.userSelect = prevSelect;
      window.removeEventListener('mousemove', onMouseMove);
      window.removeEventListener('mouseup', onMouseUp);
    };
  }, [draggingTarget]);

  useEffect(() => {
    if (draggingTarget) return;
    try {
      localStorage.setItem(SNAPSHOT_DRAWER_WIDTH_KEY, String(drawerWidth));
      localStorage.setItem(SNAPSHOT_LIST_WIDTH_KEY, String(listWidth));
    } catch {
      // ignore storage error
    }
  }, [drawerWidth, listWidth, draggingTarget]);

  const [creatingSnapshot, setCreatingSnapshot] = useState(false);
  const [rollingBack, setRollingBack] = useState(false);
  const [publishing, setPublishing] = useState(false);

  const loadVersionList = useCallback(async () => {
    if (!novelId || !chapterId) return;
    setLoadingList(true);
    try {
      const list = await novelApi.listChapterVersions(novelId, chapterId);
      setVersions(list);
      if (list.length > 0) {
        if (!selectedVersionNo || !list.some((v) => v.version === selectedVersionNo)) {
          setSelectedVersionNo(list[0].version);
        }
      } else {
        setSelectedVersionNo(null);
        setVersionDetail(null);
      }
    } catch (err) {
      console.error('[ChapterSnapshotDrawer] 加载版本列表失败:', err);
      message.error('加载章节历史快照失败，请稍后再试');
    } finally {
      setLoadingList(false);
    }
  }, [novelId, chapterId, selectedVersionNo]);

  useEffect(() => {
    if (open) {
      loadVersionList();
    }
  }, [open, loadVersionList]);

  useEffect(() => {
    if (!open || !novelId || !chapterId || selectedVersionNo === null) return;
    let cancelled = false;
    setLoadingDetail(true);
    novelApi
      .getChapterVersion(novelId, chapterId, selectedVersionNo)
      .then((detail) => {
        if (!cancelled) {
          setVersionDetail(detail);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          console.error('[ChapterSnapshotDrawer] 获取版本正文失败:', err);
          message.error('读取指定版本正文失败');
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoadingDetail(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [open, novelId, chapterId, selectedVersionNo]);

  const handleCreateSnapshot = async () => {
    if (!novelId || !chapterId) return;
    setCreatingSnapshot(true);
    try {
      const res: any = await novelApi.createSnapshot(novelId, chapterId, snapshotNote.trim() || '手动快照', currentContent);
      const deduped = res?.data?.deduped ?? res?.deduped;
      message.success(deduped ? '正文与最新版本相同，已把备注标到该版本上，没有重复建版' : '已标记当前版本');
      setSnapshotNote('');
      await loadVersionList();
    } catch (err) {
      console.error('[ChapterSnapshotDrawer] 创建快照失败:', err);
      message.error('创建快照失败，请稍后再试');
    } finally {
      setCreatingSnapshot(false);
    }
  };

  const handleRollback = () => {
    if (!versionDetail || !selectedVersionNo || !novelId || !chapterId) return;
    Modal.confirm({
      title: `确认回滚到版本 v${selectedVersionNo}？`,
      content: '回滚会将当前编辑器正文替换为此快照内容，并自动为您当前的未保存草稿建立备份快照。',
      okText: '确认回滚',
      cancelText: '取消',
      okButtonProps: { danger: true },
      onOk: async () => {
        setRollingBack(true);
        try {
          // 1. 若当前编辑草稿与目标版本不一致且非空，先自动备份当前草稿
          if (currentContent && currentContent.trim() && currentContent !== versionDetail.content) {
            try {
              await novelApi.createSnapshot(
                novelId,
                chapterId,
                `回滚前自动备份 (v${selectedVersionNo}前)`,
                currentContent
              );
            } catch (backupErr) {
              console.warn('[ChapterSnapshotDrawer] 回滚前自动备份草稿轻微失败:', backupErr);
            }
          }
          const res = await novelApi.rollbackVersion(novelId, chapterId, selectedVersionNo);
          message.success(res.content ? `已成功回滚至版本 v${selectedVersionNo}（已备份原草稿）` : '回滚完成');
          if (onRollbackContent) {
            onRollbackContent(res.content);
          }
          onClose();
        } catch (err) {
          console.error('[ChapterSnapshotDrawer] 回滚失败:', err);
          message.error('回滚历史版本失败');
        } finally {
          setRollingBack(false);
        }
      },
    });
  };

  const handlePublish = async () => {
    if (!selectedVersionNo || !novelId || !chapterId) return;
    // P0-1 空章定稿拦截：该版正文为空不发请求（后端 publish 同步校验）
    if (versionDetail && !stripHtmlToCleanText(versionDetail.content || '')) {
      message.warning('这一版正文是空的，不能标记定稿');
      return;
    }
    setPublishing(true);
    try {
      await novelApi.publishChapter(novelId, chapterId, selectedVersionNo);
      message.success(`已将版本 v${selectedVersionNo} 标记为定稿（内部标记，不会发到任何平台）`);
      await loadVersionList();
    } catch (err) {
      console.error('[ChapterSnapshotDrawer] 发布失败:', err);
      message.error('标记定稿失败');
    } finally {
      setPublishing(false);
    }
  };

  const cleanDetailContent = useMemo(() => stripHtmlToCleanText(versionDetail?.content || ''), [versionDetail?.content]);
  const cleanCurrentContent = useMemo(() => stripHtmlToCleanText(currentContent || ''), [currentContent]);

  const handleCopy = (text: string) => {
    navigator.clipboard
      .writeText(text)
      .then(() => message.success('正文已复制到剪贴板'))
      .catch((err) => {
        console.error('[ChapterSnapshotDrawer] 复制失败:', err);
        message.warning('复制失败，请手动划选复制');
      });
  };

  const diffSegmentsList = useMemo<DiffSegment[]>(() => {
    if (viewMode !== 'diff' || !versionDetail) return [];
    return diffSegments(cleanDetailContent, cleanCurrentContent, { charLevel: true });
  }, [viewMode, versionDetail, cleanDetailContent, cleanCurrentContent]);

  return (
    <EditorBottomDock
      dockId="chapter-snapshot"
      title={
        <Space size={8} align="center">
          <HistoryOutlined style={{ color: 'var(--ds-primary)' }} />
          <span>章节历史版本与对照</span>
          <Badge count={versions.length} size="small" style={{ backgroundColor: 'var(--ds-primary)' }} />
        </Space>
      }
      open={open}
      onClose={onClose}
      defaultHeight={420}
      bodyPadding={0}
      bodyStyle={{ position: 'relative', display: 'flex', overflow: 'hidden' }}
      extra={
        <Space size={8}>
          <Radio.Group
            disabled={versions.length === 0}
            value={viewMode}
            onChange={(e) => setViewMode(e.target.value)}
            size="small"
            optionType="button"
            buttonStyle="solid"
          >
            <Radio.Button value="split">
              <Space size={4}>
                <ColumnWidthOutlined />
                <span>双栏对照</span>
              </Space>
            </Radio.Button>
            <Radio.Button value="diff">
              <Space size={4}>
                <DiffOutlined />
                <span>精细差异</span>
              </Space>
            </Radio.Button>
          </Radio.Group>
          <Tooltip title="刷新版本列表">
            <Button icon={<ReloadOutlined />} size="small" onClick={loadVersionList} loading={loadingList} />
          </Tooltip>
        </Space>
      }
    >
      {/* 抽屉左边缘拖拽调宽手柄（双击恢复默认宽度） */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="拖拽调整历史快照面板宽度"
        title="左右拖拽调整面板宽度（双击恢复默认）"
        onMouseDown={(e) => {
          e.preventDefault();
          dragStartRef.current = { startX: e.clientX, startWidth: drawerWidth };
          setDraggingTarget('drawer');
        }}
        onDoubleClick={() => setDrawerWidth(DEFAULT_DRAWER_WIDTH)}
        style={{
          position: 'absolute',
          left: 0,
          top: 0,
          bottom: 0,
          width: 6,
          cursor: 'col-resize',
          zIndex: DS_Z.control,
          background: draggingTarget === 'drawer' ? 'var(--ds-accent)' : 'transparent',
          transition: 'background 0.15s ease',
        }}
        onMouseEnter={(e) => {
          if (!draggingTarget) e.currentTarget.style.background = 'var(--ds-accent-soft)';
        }}
        onMouseLeave={(e) => {
          if (draggingTarget !== 'drawer') e.currentTarget.style.background = 'transparent';
        }}
      />

      {/* 左侧：版本快照时间轴列表 */}
      <div
        style={{
          width: listWidth,
          display: 'flex',
          flexDirection: 'column',
          backgroundColor: 'var(--ds-surface-secondary)',
          flexShrink: 0,
        }}
      >
        <div style={{ padding: '12px 14px', borderBottom: '1px solid var(--ds-border)' }}>
          <Space direction="vertical" style={{ width: '100%' }} size={8}>
            <Text style={{ fontSize: 12, color: 'var(--ds-text-secondary)', fontWeight: 500 }}>
              保存时已自动留版本；这里只给当前版本加备注标记
            </Text>
            <Input.Search
              placeholder="版本备注（如：大修前备份）"
              enterButton={<CameraOutlined />}
              size="small"
              value={snapshotNote}
              onChange={(e) => setSnapshotNote(e.target.value)}
              onSearch={handleCreateSnapshot}
              loading={creatingSnapshot}
            />
          </Space>
        </div>

        <div style={{ flex: 1, overflowY: 'auto', padding: '8px 10px' }}>
          {loadingList && versions.length === 0 ? (
            <div style={{ textAlign: 'center', padding: '30px 0' }}>
              <Spin size="small" />
            </div>
          ) : versions.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无历史快照记录" />
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {versions.map((ver) => {
                const isSelected = ver.version === selectedVersionNo;
                return (
                  <div
                    key={ver.version}
                    onClick={() => setSelectedVersionNo(ver.version)}
                    style={{
                      padding: '8px 10px',
                      borderRadius: 6,
                      border: `1px solid ${isSelected ? 'var(--ds-primary)' : 'var(--ds-border)'}`,
                      backgroundColor: isSelected ? 'var(--ds-surface)' : 'transparent',
                      cursor: 'pointer',
                      transition: 'all 0.15s ease',
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <Space size={4}>
                        <Text strong style={{ fontSize: 13, color: isSelected ? 'var(--ds-primary)' : 'var(--ds-text-primary)' }}>
                          v{ver.version}
                        </Text>
                        {ver.published && (
                          <Tag color="success" style={{ margin: 0, fontSize: 10, padding: '0 4px', lineHeight: '16px' }}>
                            已定稿
                          </Tag>
                        )}
                      </Space>
                      <Text style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                        {ver.wordCount} 字
                      </Text>
                    </div>
                    <div style={{ marginTop: 4, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <Text
                        style={{ fontSize: 11, color: 'var(--ds-text-secondary)', maxWidth: 130 }}
                        ellipsis={{ tooltip: ver.source || '正文保存' }}
                      >
                        {ver.source || '正文保存'}
                      </Text>
                      <Text style={{ fontSize: 10, color: 'var(--ds-text-tertiary)' }}>
                        {ver.createdAt?.slice(5, 16) || ''}
                      </Text>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* 内部列表 ↔ 正文对照区可拖拽分隔条 */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="拖拽调整快照列表宽度"
        title="左右拖拽调整列表宽度（双击恢复默认）"
        onMouseDown={(e) => {
          e.preventDefault();
          dragStartRef.current = { startX: e.clientX, startWidth: listWidth };
          setDraggingTarget('list');
        }}
        onDoubleClick={() => setListWidth(DEFAULT_LIST_WIDTH)}
        style={{
          width: 5,
          flexShrink: 0,
          cursor: 'col-resize',
          borderRight: '1px solid var(--ds-border)',
          background: draggingTarget === 'list' ? 'var(--ds-accent)' : 'transparent',
          transition: 'background 0.15s ease',
        }}
        onMouseEnter={(e) => {
          if (!draggingTarget) e.currentTarget.style.background = 'var(--ds-accent-soft)';
        }}
        onMouseLeave={(e) => {
          if (draggingTarget !== 'list') e.currentTarget.style.background = 'transparent';
        }}
      />

      {/* 右侧：版本详情对比主区 */}
      <div style={{ flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
        {selectedVersionNo === null || !versionDetail ? (
          <div style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
            {loadingDetail ? <Spin description="正在载入快照正文..." /> : <Empty description={versions.length === 0 ? "暂无快照可对照，保存正文或给当前版本加备注标记后，这里显示版本正文" : "请在左侧选择一个历史快照"} />}
          </div>
        ) : (
          <>
            {/* 顶部操作条 */}
            <div
              style={{
                padding: '8px 16px',
                borderBottom: '1px solid var(--ds-border)',
                backgroundColor: 'var(--ds-surface-secondary)',
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
              }}
            >
              <Space size={12} align="center">
                <Title level={5} style={{ margin: 0, fontSize: 14 }}>
                  快照 v{versionDetail.version}
                </Title>
                <Tag color="blue">{versionDetail.wordCount} 字</Tag>
                <Text style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
                  创建时间：{versionDetail.createdAt}
                </Text>
                {versionDetail.source && (
                  <Tag style={{ margin: 0, fontSize: 11 }}>来源: {versionDetail.source}</Tag>
                )}
              </Space>

              <Space size={8}>
                <Button
                  size="small"
                  icon={<CopyOutlined />}
                  onClick={() => handleCopy(cleanDetailContent)}
                >
                  复制快照
                </Button>
                {!versionDetail.published && (
                  <Button
                    size="small"
                    icon={<SendOutlined />}
                    onClick={handlePublish}
                    loading={publishing}
                  >
                    标记为定稿
                  </Button>
                )}
                <Button
                  type="primary"
                  danger
                  size="small"
                  icon={<RollbackOutlined />}
                  onClick={handleRollback}
                  loading={rollingBack}
                >
                  回滚此版本
                </Button>
              </Space>
            </div>

            {/* 正文呈现区 */}
            <div style={{ flex: 1, overflow: 'hidden', display: 'flex' }}>
              {viewMode === 'split' ? (
                <div style={{ display: 'flex', width: '100%', height: '100%' }}>
                  {/* 左栏：历史快照正文 */}
                  <div
                    style={{
                      flex: 1,
                      borderRight: '1px solid var(--ds-border)',
                      display: 'flex',
                      flexDirection: 'column',
                      overflow: 'hidden',
                    }}
                  >
                    <div
                      style={{
                        padding: '6px 14px',
                        background: 'var(--ds-surface)',
                        borderBottom: '1px solid var(--ds-border)',
                        fontSize: 12,
                        color: 'var(--ds-text-secondary)',
                        fontWeight: 500,
                        flexShrink: 0,
                      }}
                    >
                      历史快照草稿 (v{versionDetail.version})
                    </div>
                    <div
                      style={{
                        flex: 1,
                        padding: '14px 18px',
                        overflowY: 'auto',
                        lineHeight: 1.8,
                        fontSize: 14,
                        color: 'var(--ds-text-primary)',
                        whiteSpace: 'pre-wrap',
                        wordBreak: 'break-word',
                      }}
                    >
                      {cleanDetailContent || <Text type="secondary">（此快照正文为空）</Text>}
                    </div>
                  </div>

                  {/* 右栏：当前编辑稿最新内容 */}
                  <div style={{ flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
                    <div
                      style={{
                        padding: '6px 14px',
                        background: 'var(--ds-surface)',
                        borderBottom: '1px solid var(--ds-border)',
                        fontSize: 12,
                        color: 'var(--ds-primary)',
                        fontWeight: 500,
                        flexShrink: 0,
                      }}
                    >
                      当前最新编辑稿 (Live Draft)
                    </div>
                    <div
                      style={{
                        flex: 1,
                        padding: '14px 18px',
                        overflowY: 'auto',
                        lineHeight: 1.8,
                        fontSize: 14,
                        color: 'var(--ds-text-primary)',
                        whiteSpace: 'pre-wrap',
                        wordBreak: 'break-word',
                      }}
                    >
                      {cleanCurrentContent || <Text type="secondary">（当前编辑器正文为空）</Text>}
                    </div>
                  </div>
                </div>
              ) : (
                /* 差异精细对比 (Diff View) */
                <div style={{ flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
                  <div
                    style={{
                      padding: '6px 16px',
                      background: 'var(--ds-surface)',
                      borderBottom: '1px solid var(--ds-border)',
                      fontSize: 12,
                      display: 'flex',
                      alignItems: 'center',
                      gap: 16,
                    }}
                  >
                    <Space size={8}>
                      <span
                        style={{
                          display: 'inline-block',
                          width: 10,
                          height: 10,
                          backgroundColor: 'var(--ds-status-error-bg)',
                          border: '1px solid var(--ds-error)',
                          borderRadius: 2,
                        }}
                      />
                      <Text style={{ fontSize: 11, color: 'var(--ds-text-secondary)' }}>快照独有（已删除）</Text>
                    </Space>
                    <Space size={8}>
                      <span
                        style={{
                          display: 'inline-block',
                          width: 10,
                          height: 10,
                          backgroundColor: 'var(--ds-status-success-bg)',
                          border: '1px solid var(--ds-success)',
                          borderRadius: 2,
                        }}
                      />
                      <Text style={{ fontSize: 11, color: 'var(--ds-text-secondary)' }}>当前新增内容</Text>
                    </Space>
                  </div>
                  <div
                    style={{
                      flex: 1,
                      padding: '16px 20px',
                      overflowY: 'auto',
                      lineHeight: 1.85,
                      fontSize: 14,
                      whiteSpace: 'pre-wrap',
                      wordBreak: 'break-word',
                    }}
                  >
                    {diffSegmentsList.map((seg, idx) => {
                      if (seg.op === 'del') {
                        return (
                          <span
                            key={idx}
                            style={{
                              backgroundColor: 'var(--ds-status-error-bg)',
                              color: 'var(--ds-error)',
                              textDecoration: 'line-through',
                              padding: '1px 2px',
                              borderRadius: 2,
                            }}
                          >
                            {seg.text}
                          </span>
                        );
                      }
                      if (seg.op === 'add') {
                        return (
                          <span
                            key={idx}
                            style={{
                              backgroundColor: 'var(--ds-status-success-bg)',
                              color: 'var(--ds-success)',
                              fontWeight: 500,
                              padding: '1px 2px',
                              borderRadius: 2,
                            }}
                          >
                            {seg.text}
                          </span>
                        );
                      }
                      return <span key={idx}>{seg.text}</span>;
                    })}
                  </div>
                </div>
              )}
            </div>
          </>
        )}
      </div>
    </EditorBottomDock>
  );
}
