import { useEffect } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { Button, Empty } from 'antd';
import { NovelReaderModal } from '@/components/downloader/NovelReaderModal';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';

/**
 * 独立小说阅读标签页（/read/:bookId）
 * 铺满整个工作区，不阻塞切回书架/扫榜/AI 助手等其他标签页。
 */
export default function BookReadTab() {
  const { bookId = '' } = useParams<{ bookId: string }>();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();

  const cleanId = decodeURIComponent(bookId).replace(/^fanqie_/, '').trim();
  const bookTitle = (searchParams.get('title') || '').trim() || '在线阅读';
  const rawChap = Number(searchParams.get('chapter') || '1');
  const initialChapter = Number.isFinite(rawChap) && rawChap >= 1 ? Math.floor(rawChap) : 1;

  // 刷新或直接通过 URL 进入时，确保顶部标签栏存在对应标签
  useEffect(() => {
    if (!cleanId) return;
    const qs = searchParams.toString();
    const path = `/read/${encodeURIComponent(cleanId)}${qs ? `?${qs}` : ''}`;
    useEditorTabsStore.getState().openTab({
      key: `page:/read/${cleanId}`,
      kind: 'page',
      id: `/read/${cleanId}`,
      path,
      title: `阅读 · ${bookTitle}`,
    });
  }, [cleanId, bookTitle, searchParams]);

  if (!cleanId) {
    return (
      <div
        style={{
          height: '100%',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 12,
        }}
      >
        <Empty description="未指定要阅读的作品" />
        <Button onClick={() => navigate('/market')}>返回 AI 扫榜</Button>
      </div>
    );
  }

  return (
    <div
      data-testid="book-read-tab"
      style={{
        width: '100%',
        height: '100%',
        minHeight: 0,
        display: 'flex',
        flexDirection: 'column',
        overflow: 'hidden',
      }}
    >
      <NovelReaderModal
        key={cleanId}
        open
        embedded
        novelId={cleanId}
        bookTitle={bookTitle}
        initialChapterNumber={initialChapter}
        onClose={() => {
          const next = useEditorTabsStore.getState().closeTab(`page:/read/${cleanId}`);
          navigate(next?.path || '/market');
        }}
      />
    </div>
  );
}
