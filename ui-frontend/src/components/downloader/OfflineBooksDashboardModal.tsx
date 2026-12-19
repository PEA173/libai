import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { openBookReadTab } from '@/utils/openBookReadTab';
import {
  Modal,
  Button,
  Space,
  Typography,
  Tag,
  List,
  Checkbox,
  App,
  Spin,
  Empty,
  Tooltip,
} from 'antd';
import {
  BookOutlined,
  ReadOutlined,
  FolderOpenOutlined,
  ReloadOutlined,
  ExportOutlined,
  InfoCircleOutlined,
  InboxOutlined,
} from '@ant-design/icons';
import {
  listOfflineBooks,
  batchImportOfflineBooks,
  importNovelToBookshelf,
  exportNovelEpub,
  openDownloadFolder,
  type OfflineBookItem,
} from '../../api/downloader';
import { FanqieNovelDetailModal } from './FanqieNovelDetailModal';
import { DS_Z } from '../../design-system/tokens/layers';

const { Text, Paragraph } = Typography;

interface OfflineBooksDashboardModalProps {
  open: boolean;
  onClose: () => void;
  onNovelImported?: (novelId: string) => void;
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let size = bytes;
  let idx = 0;
  while (size >= 1024 && idx < units.length - 1) {
    size /= 1024;
    idx++;
  }
  return `${size.toFixed(1)} ${units[idx]}`;
}

export const OfflineBooksDashboardModal: React.FC<OfflineBooksDashboardModalProps> = ({
  open,
  onClose,
  onNovelImported,
}) => {
  const { message } = App.useApp();
  const navigate = useNavigate();
  const [books, setBooks] = useState<OfflineBookItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [batchImporting, setBatchImporting] = useState(false);

  const [loadError, setLoadError] = useState('');
  const [busyBookId, setBusyBookId] = useState('');

  const [detailOpen, setDetailOpen] = useState(false);
  const [activeBookForDetail, setActiveBookForDetail] = useState<OfflineBookItem | null>(null);

  const loadOfflineBooks = useCallback(async () => {
    setLoading(true);
    setLoadError('');
    try {
      const res = await listOfflineBooks();
      setBooks(Array.isArray(res?.books) ? res.books : []);
    } catch (err: any) {
      console.warn('获取离线书库失败:', err);
      // 读失败与真空分开：保留已有列表，错误态明示原因可重试
      setLoadError(err?.response?.data?.detail || err?.message || '请稍后再试');
    } finally {
      setLoading(false);
    }
  }, [message]);

  useEffect(() => {
    if (open) {
      void loadOfflineBooks();
      setSelectedIds([]);
    }
  }, [open, loadOfflineBooks]);

  const totalBytes = books.reduce((acc, b) => acc + (b.total_size_bytes || 0), 0);

  const handleSelectAll = (checked: boolean) => {
    if (checked) {
      setSelectedIds(books.map((b) => b.book_id));
    } else {
      setSelectedIds([]);
    }
  };

  const handleToggleSelect = (bookId: string) => {
    setSelectedIds((prev) =>
      prev.includes(bookId) ? prev.filter((id) => id !== bookId) : [...prev, bookId]
    );
  };

  // 批量导入书架
  const handleBatchImport = async () => {
    if (selectedIds.length === 0) {
      message.warning('请先勾选需要导入书架的离线书籍');
      return;
    }
    setBatchImporting(true);
    try {
      message.loading({ content: `正在批量导入 ${selectedIds.length} 本小说...`, key: 'batch_imp' });
      const res = await batchImportOfflineBooks(selectedIds);
      const firstErr = Array.isArray(res.errors) && res.errors.length > 0
        ? `；首个失败：${res.errors[0]?.error || '未知原因'}`
        : '';
      if (res.failed_count > 0) {
        message.warning({
          content: `批量导入完成：成功 ${res.imported_count} 本，失败 ${res.failed_count} 本${firstErr}`,
          key: 'batch_imp',
        });
      } else {
        message.success({
          content: `批量导入完成！成功 ${res.imported_count} 本`,
          key: 'batch_imp',
        });
      }

      // 刷新本地全局小说 Store
      try {
        const { useNovelStore } = await import('../../stores/useNovelStore');
        await useNovelStore.getState().loadNovels();
      } catch (storeErr) {
        console.warn('刷新书架列表失败:', storeErr);
      }
      setSelectedIds([]);
    } catch (err: any) {
      message.error({ content: `批量导入异常: ${err?.message || '请稍后再试'}`, key: 'batch_imp' });
    } finally {
      setBatchImporting(false);
    }
  };

  // 单本导入书架
  const handleSingleImport = async (book: OfflineBookItem) => {
    if (busyBookId) return;
    setBusyBookId(book.book_id);
    try {
      message.loading({ content: `正在将《${book.title}》导入书架...`, key: 'single_imp' });
      const res = await importNovelToBookshelf(book.book_id, {
        title: book.title,
        author: book.author,
        description: book.description,
        cover_url: book.cover_url,
      });

      try {
        const { useNovelStore } = await import('../../stores/useNovelStore');
        await useNovelStore.getState().loadNovels();
      } catch (storeErr) {
        console.warn('刷新书架失败:', storeErr);
      }

      if (onNovelImported) {
        onNovelImported(res.novel_id || book.book_id);
      }
      message.success({
        content: `成功将《${book.title}》导入书架（共 ${res.total_chapters} 章节）`,
        key: 'single_imp',
      });
    } catch (err: any) {
      message.error({ content: `导入失败: ${err?.response?.data?.detail || err?.message || '请稍后再试'}`, key: 'single_imp' });
    } finally {
      setBusyBookId('');
    }
  };

  // 导出 EPUB
  const handleExportEpub = async (book: OfflineBookItem) => {
    if (busyBookId) return;
    setBusyBookId(book.book_id);
    try {
      message.loading({ content: `正在打包《${book.title}》为 EPUB...`, key: 'exp_epub' });
      const res = await exportNovelEpub(book.book_id, { include_comments: true });
      message.success({ content: `EPUB 导出成功: ${res.file_name}`, key: 'exp_epub' });
    } catch (err: any) {
      message.error({ content: `EPUB 导出失败: ${err?.response?.data?.detail || err?.message || '请稍后再试'}`, key: 'exp_epub' });
    } finally {
      setBusyBookId('');
    }
  };

  // 打开所在目录
  const handleOpenFolder = async () => {
    try {
      await openDownloadFolder();
      message.success('已调起资源管理器打开默认保存目录');
    } catch (e: any) {
      console.warn('调起资源管理器失败:', e);
      message.error('打开下载目录失败，请检查文件夹路径权限');
    }
  };

  return (
    <>
      <Modal
        open={open}
        onCancel={onClose}
        footer={null}
        width="min(920px, calc(100vw - 32px))"
        zIndex={DS_Z.inPanel}
        styles={{
          body: {
            backgroundColor: 'var(--ds-bg-container)',
            color: 'var(--ds-text-primary)',
            padding: 24,
            maxHeight: '82vh',
            display: 'flex',
            flexDirection: 'column',
          },
        }}
        title={
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <InboxOutlined style={{ fontSize: 20, color: 'var(--ds-accent)' }} />
            <Text strong style={{ fontSize: 17, color: 'var(--ds-text-primary)' }}>
              宿主机本地离线书库
            </Text>
            <Tag color="cyan">共 {books.length} 本</Tag>
            {totalBytes > 0 && <Tag color="blue">缓存占用 {formatBytes(totalBytes)}</Tag>}
          </div>
        }
      >
        {/* 工具栏 */}
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: 8,
            marginBottom: 16,
            paddingBottom: 12,
            borderBottom: '1px solid var(--ds-border)',
          }}
        >
          <Space>
            <Checkbox
              checked={selectedIds.length === books.length && books.length > 0}
              indeterminate={selectedIds.length > 0 && selectedIds.length < books.length}
              onChange={(e) => handleSelectAll(e.target.checked)}
            >
              全选 ({selectedIds.length}/{books.length})
            </Checkbox>
            <Button
              type="primary"
              size="small"
              icon={<BookOutlined />}
              onClick={handleBatchImport}
              loading={batchImporting}
              disabled={selectedIds.length === 0}
            >
              批量导入书架
            </Button>
          </Space>

          <Space>
            <Button
              size="small"
              icon={<FolderOpenOutlined />}
              onClick={handleOpenFolder}
              style={{
                backgroundColor: 'var(--ds-bg-container-secondary)',
                borderColor: 'var(--ds-border)',
                color: 'var(--ds-text-primary)',
              }}
            >
              打开目录
            </Button>
            <Button
              size="small"
              icon={<ReloadOutlined />}
              onClick={loadOfflineBooks}
              loading={loading}
              style={{
                backgroundColor: 'var(--ds-bg-container-secondary)',
                borderColor: 'var(--ds-border)',
                color: 'var(--ds-text-primary)',
              }}
            >
              刷新
            </Button>
          </Space>
        </div>

        {/* 书籍列表容器 */}
        <div style={{ flex: 1, overflowY: 'auto', paddingRight: 4 }}>
          {loading ? (
            <div style={{ padding: '60px 0', textAlign: 'center' }}>
              <Spin tip="正在扫描宿主机已缓存离线书籍..." />
            </div>
          ) : loadError && books.length === 0 ? (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={`读取离线书库失败：${loadError}`}
            >
              <Button size="small" type="primary" onClick={() => void loadOfflineBooks()}>重试</Button>
            </Empty>
          ) : books.length === 0 ? (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description="暂未检测到宿主机离线缓存书籍（可通过搜索详情页高速下载）"
            />
          ) : (
            <List
              dataSource={books}
              renderItem={(book) => {
                const isSelected = selectedIds.includes(book.book_id);
                return (
                  <div
                    key={book.book_id}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      flexWrap: 'wrap',
                      gap: 14,
                      padding: '12px 16px',
                      borderRadius: 8,
                      marginBottom: 10,
                      backgroundColor: isSelected
                        ? 'var(--ds-bg-container-secondary)'
                        : 'var(--ds-bg-subtle)',
                      border: isSelected
                        ? '1px solid var(--ds-accent)'
                        : '1px solid var(--ds-border)',
                      transition: 'all 0.2s ease',
                    }}
                  >
                    <Checkbox
                      checked={isSelected}
                      onChange={() => handleToggleSelect(book.book_id)}
                    />

                    {/* 封面 */}
                    <div
                      style={{
                        width: 52,
                        height: 72,
                        borderRadius: 4,
                        overflow: 'hidden',
                        backgroundColor: 'var(--ds-bg-container-secondary)',
                        flexShrink: 0,
                      }}
                    >
                      {book.cover_url ? (
                        <img
                          src={book.cover_url}
                          alt={book.title}
                          onError={(e) => { (e.currentTarget as HTMLImageElement).style.display = 'none'; }}
                          style={{ width: '100%', height: '100%', objectFit: 'cover' }}
                        />
                      ) : (
                        <div
                          style={{
                            width: '100%',
                            height: '100%',
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            color: 'var(--ds-text-tertiary)',
                          }}
                        >
                          <BookOutlined style={{ fontSize: 22 }} />
                        </div>
                      )}
                    </div>

                    {/* 详情 */}
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4, flexWrap: 'wrap' }}>
                        <Text strong style={{ fontSize: 15, color: 'var(--ds-text-primary)' }}>
                          {book.title}
                        </Text>
                        <Tag color="purple">{book.author}</Tag>
                        <Tag color="green">{book.status}</Tag>
                        {book.category && <Tag>{book.category}</Tag>}
                      </div>

                      <Paragraph
                        ellipsis={{ rows: 2 }}
                        style={{
                          fontSize: 12,
                          color: 'var(--ds-text-secondary)',
                          marginBottom: 6,
                        }}
                      >
                        {book.description || '暂无简介'}
                      </Paragraph>

                      <div style={{ display: 'flex', alignItems: 'center', gap: 12, fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                        <span>
                          已离线: <strong style={{ color: 'var(--ds-accent)' }}>{book.downloaded_chapters}</strong> / {book.total_chapters} 章
                        </span>
                        <span>文件占用: {formatBytes(book.total_size_bytes)}</span>
                        <span>书籍 ID: {book.book_id}</span>
                      </div>
                    </div>

                    {/* 动作按钮 */}
                    <Space size="small" style={{ flexShrink: 0 }}>
                      <Button
                        type="primary"
                        size="small"
                        icon={<ReadOutlined />}
                        onClick={() => {
                          onClose();
                          openBookReadTab(navigate, {
                            bookId: book.book_id,
                            title: book.title,
                          });
                        }}
                      >
                        阅读
                      </Button>

                      <Button
                        size="small"
                        icon={<BookOutlined />}
                        loading={busyBookId === book.book_id}
                        disabled={Boolean(busyBookId) && busyBookId !== book.book_id}
                        onClick={() => handleSingleImport(book)}
                        style={{
                          backgroundColor: 'var(--ds-bg-container-secondary)',
                          borderColor: 'var(--ds-border)',
                          color: 'var(--ds-text-primary)',
                        }}
                      >
                        入书架
                      </Button>

                      <Tooltip title="导出为标准 EPUB 电子书">
                        <Button
                          size="small"
                          icon={<ExportOutlined />}
                          loading={busyBookId === book.book_id}
                          disabled={Boolean(busyBookId) && busyBookId !== book.book_id}
                          onClick={() => handleExportEpub(book)}
                          style={{
                            backgroundColor: 'var(--ds-bg-container-secondary)',
                            borderColor: 'var(--ds-border)',
                            color: 'var(--ds-text-primary)',
                          }}
                        />
                      </Tooltip>

                      <Tooltip title="查看完整详情">
                        <Button
                          size="small"
                          icon={<InfoCircleOutlined />}
                          onClick={() => {
                            setActiveBookForDetail(book);
                            setDetailOpen(true);
                          }}
                          style={{
                            backgroundColor: 'var(--ds-bg-container-secondary)',
                            borderColor: 'var(--ds-border)',
                            color: 'var(--ds-text-primary)',
                          }}
                        />
                      </Tooltip>
                    </Space>
                  </div>
                );
              }}
            />
          )}
        </div>
      </Modal>

      {/* 联动 1:1 详情弹窗 */}
      {activeBookForDetail && (
        <FanqieNovelDetailModal
          open={detailOpen}
          bookId={activeBookForDetail.book_id}
          initialTitle={activeBookForDetail.title}
          initialAuthor={activeBookForDetail.author}
          initialCover={activeBookForDetail.cover_url}
          onClose={() => setDetailOpen(false)}
          onAddedToBookshelf={onNovelImported}
        />
      )}
    </>
  );
};
