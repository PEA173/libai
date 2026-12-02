import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { App, Empty, Spin } from 'antd';
import DownloadedNovelDrawer from './DownloadedNovelDrawer';
import { client } from '@/api/client';
import { exportNovelTxt } from '@/api/downloader';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';

/**
 * 已下载小说详情管理 — 独立工作区标签页（/bookshelf/downloaded/:bookId）
 * 复用 DownloadedNovelDrawer 的目录对齐、章节阅读、概览质检与 TXT 导出能力。
 */
const DownloadedNovelPage: React.FC = () => {
  const { bookId = '' } = useParams<{ bookId: string }>();
  const navigate = useNavigate();
  const { message } = App.useApp();
  const isDark = useSettingsStore((s) => s.theme === 'dark');

  const [novel, setNovel] = useState<any | null>(null);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState(false);

  const loadNovel = useCallback(async () => {
    if (!bookId) {
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const res: any = await client.get('/v1/downloader/novels');
      const list = Array.isArray(res?.data?.novels)
        ? res.data.novels
        : Array.isArray(res?.novels)
          ? res.novels
          : Array.isArray(res?.data)
            ? res.data
            : [];
      const found = list.find((n: any) => String(n?.id) === String(bookId)) || null;
      setNovel(found);
    } catch (err) {
      console.error('[DownloadedNovelPage] 加载下载书籍详情失败:', err);
      setNovel(null);
    } finally {
      setLoading(false);
    }
  }, [bookId]);

  useEffect(() => {
    void loadNovel();
  }, [loadNovel]);

  const closeCurrentTab = useCallback(() => {
    const tabStore = useEditorTabsStore.getState();
    const cur = tabStore.tabs.find((t) => t.path === `/bookshelf/downloaded/${encodeURIComponent(bookId)}` || t.path === `/bookshelf/downloaded/${bookId}`);
    const returnTo = cur?.returnTo;
    if (cur) {
      const next = tabStore.closeTab(cur.key);
      if (returnTo) {
        navigate(returnTo);
        return;
      }
      if (next?.path) {
        navigate(next.path);
        return;
      }
    }
    navigate('/');
  }, [bookId, navigate]);

  const handleExportTxt = async (novelId: string) => {
    if (exporting) return;
    setExporting(true);
    try {
      const res = await exportNovelTxt(novelId);
      if ('success' in res && res.success) {
        message.success(`已导出 TXT（共 ${res.chapter_count} 章）`);
      } else if ('status' in res && res.status === 'healing') {
        message.info(`检测到 ${res.missing_count} 章缺失，正在后台补齐并导出`);
      }
    } catch (err) {
      console.error('[DownloadedNovelPage] TXT 导出失败:', err);
      message.error('导出失败，请稍后再试');
    } finally {
      setExporting(false);
    }
  };

  if (loading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '100%', minHeight: 320 }}>
        <Spin size="large" />
      </div>
    );
  }

  if (!novel) {
    return (
      <div style={{ padding: 48 }}>
        <Empty description="未找到该下载书籍，可能已被删除" />
      </div>
    );
  }

  return (
    <DownloadedNovelDrawer
      asPage
      open
      novel={novel}
      isDark={isDark}
      exporting={exporting}
      onClose={closeCurrentTab}
      onDeleted={closeCurrentTab}
      onExportTxt={handleExportTxt}
    />
  );
};

export default DownloadedNovelPage;
