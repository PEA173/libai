import { useEffect } from 'react';
import { Navigate, useParams } from 'react-router-dom';
import { Spin } from 'antd';

/**
 * 作品详情页已删除（B54）：它与书架卡、编辑器重复，信息量低。
 * 旧路由 /books/:id/detail 重定向到编辑器（带上次编辑章节），
 * 书架卡点击本就直达编辑器，不再多一跳。
 */
export default function NovelDetail() {
  const { id: novelId } = useParams<{ id: string }>();
  useEffect(() => {
    document.title = '打开作品…';
  }, []);
  if (!novelId) return <Navigate to="/" replace />;
  let chapter = '';
  try {
    chapter = localStorage.getItem(`lzh_last_chapter_${novelId}`) || '';
  } catch {
    chapter = '';
  }
  const target = chapter
    ? `/chapters/${novelId}?chapter=${encodeURIComponent(chapter)}`
    : `/chapters/${novelId}`;
  return (
    <>
      <div style={{ padding: 32, textAlign: 'center' }}>
        <Spin /> 正在打开编辑器…
      </div>
      <Navigate to={target} replace />
    </>
  );
}
