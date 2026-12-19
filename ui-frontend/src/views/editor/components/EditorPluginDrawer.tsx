import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { App, Button, Empty, Modal, Select, Space, Spin, Tag, Typography } from 'antd';
import { EyeInvisibleOutlined, ReloadOutlined, ToolOutlined } from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import type { Editor } from '@tiptap/react';
import client, { unwrapData } from '@/api/client';
import { charactersApi, outlinesApi } from '@/api/creative';
import { useNovelStore } from '@/stores/useNovelStore';
import { DS_Z } from '@/design-system/tokens/layers';
import {
  MicroPluginHost,
  type MicroPluginChapterDiffProposal,
  microPluginPermissionLabel,
  type MicroPluginContextHandlers,
} from '@/components/plugins/MicroPluginHost';

const { Text } = Typography;

interface InstalledEditorPlugin {
  slug: string;
  name: string;
  description?: string;
  version?: string;
}

interface EditorPluginRuntimeData {
  slug: string;
  name: string;
  version: string;
  permissions?: string[];
  html: string;
  file_contents?: Record<string, string>;
  fileContents?: Record<string, string>;
}

export interface EditorPluginDrawerProps {
  open: boolean;
  onClose: () => void;
  editor: Editor | null;
  novelId: string;
  novelTitle: string;
  novelSummary?: string;
  chapterId: string;
  chapterTitle: string;
  onAfterApply?: () => void;
  plainTextToHtml: (text: string) => string;
}

const MAX_CHAPTER_READ_CHARS = 300_000;

/** 在 ProseMirror 文档中定位精确纯文本片段对应的 [from, to] 位置 */
function findTextRangeInDoc(editor: Editor, targetText: string): { from: number; to: number } | null {
  const needle = targetText;
  if (!needle) return null;
  let result: { from: number; to: number } | null = null;
  editor.state.doc.descendants((node, pos) => {
    if (result) return false;
    if (node.isTextblock) {
      const blockText = node.textContent;
      const idx = blockText.indexOf(needle);
      if (idx !== -1) {
        result = { from: pos + 1 + idx, to: pos + 1 + idx + needle.length };
        return false;
      }
    }
    return true;
  });
  return result;
}

/** creative 接口返回 {code,data} 或已解包数组，统一取数组；非数组如实报错不造假 */
function extractCreativeList(resp: unknown, what: string): Record<string, unknown>[] {
  const raw = (resp as any)?.data ?? resp;
  if (!Array.isArray(raw)) throw new Error(`${what}接口返回异常（非列表），已拒绝向插件提供数据`);
  return raw as Record<string, unknown>[];
}

const MAX_CONTEXT_ITEMS = 200;
const MAX_CONTEXT_ITEM_CHARS = 4000;

function trimCreativeItems(list: Record<string, unknown>[]) {
  return list.slice(0, MAX_CONTEXT_ITEMS).map((it) => {
    const title = String(it.title ?? it.name ?? '');
    const content = String(it.content ?? '').slice(0, MAX_CONTEXT_ITEM_CHARS);
    // name/description 别名供官方模板（人物关系）直接渲染，与共享 handlers 同口径
    return { id: it.id, title, name: title, content, description: content, order: it.order };
  });
}

export const EditorPluginDrawer: React.FC<EditorPluginDrawerProps> = ({
  open,
  onClose,
  editor,
  novelId,
  novelTitle,
  novelSummary = '',
  chapterId,
  chapterTitle,
  onAfterApply,
  plainTextToHtml,
}) => {
  const { modal, message } = App.useApp();
  const navigate = useNavigate();

  const [plugins, setPlugins] = useState<InstalledEditorPlugin[]>([]);
  const [selectedSlug, setSelectedSlug] = useState<string>('');
  const [runtime, setRuntime] = useState<EditorPluginRuntimeData | null>(null);
  const [loading, setLoading] = useState(false);
  const [runNonce, setRunNonce] = useState(() => `ed_${Date.now()}`);
  // 专注隐藏：抽屉一键藏起（不卸载插件，状态保留），右下角悬浮钮或 Alt+P 恢复
  const [hiddenForFocus, setHiddenForFocus] = useState(false);
  const [loadError, setLoadError] = useState('');
  const chapters = useNovelStore((st) => st.chapters);

  useEffect(() => {
    if (!open) setHiddenForFocus(false);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.altKey && !e.ctrlKey && !e.metaKey && e.key.toLowerCase() === 'p') {
        e.preventDefault();
        setHiddenForFocus((v) => !v);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);

  const loadList = useCallback(async () => {
    try {
      const resp: any = await client.get('/plugins/workbench/installed', { params: { slot: 'editor_panel' } });
      const raw = unwrapData(resp);
      const arr: InstalledEditorPlugin[] = Array.isArray(raw) ? raw : [];
      setPlugins(arr);
      setLoadError('');
      if (arr.length > 0 && (!selectedSlug || !arr.some((x) => x.slug === selectedSlug))) {
        setSelectedSlug(arr[0].slug);
      } else if (arr.length === 0) {
        setSelectedSlug('');
        setRuntime(null);
      }
    } catch (err: any) {
      setLoadError(err?.response?.data?.detail || err?.message || '加载编辑器扩展失败');
    }
  }, [selectedSlug]);

  useEffect(() => {
    void loadList();
    const onChanged = () => void loadList();
    window.addEventListener('libai:micro-plugins-changed', onChanged);
    return () => window.removeEventListener('libai:micro-plugins-changed', onChanged);
  }, [loadList]);

  const loadRuntime = useCallback(async (slug: string) => {
    if (!slug) {
      setRuntime(null);
      return;
    }
    setLoading(true);
    try {
      const resp: any = await client.get(`/plugins/workbench/${encodeURIComponent(slug)}/runtime`, { params: { slot: 'editor_panel' } });
      setRuntime(unwrapData<EditorPluginRuntimeData>(resp) || null);
      setLoadError('');
    } catch (err: any) {
      setRuntime(null);
      setLoadError(err?.response?.data?.detail || err?.message || '加载扩展工具失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open && selectedSlug) {
      void loadRuntime(selectedSlug);
    }
  }, [open, selectedSlug, loadRuntime]);

  const novelContext = useMemo(
    () => ({
      novelId,
      novelTitle,
      novelSummary,
      chapterId,
      chapterTitle,
    }),
    [chapterId, chapterTitle, novelId, novelSummary, novelTitle],
  );

  const contextHandlers = useMemo<MicroPluginContextHandlers>(
    () => ({
      getBook: () => ({ novelId, novelTitle, novelSummary }),
      getChapter: (opts) => {
        const fullText = editor?.getText() || '';
        const offset = Math.max(0, Number(opts?.offset || 0));
        const limit = Math.min(MAX_CHAPTER_READ_CHARS, Math.max(100, Number(opts?.limit || MAX_CHAPTER_READ_CHARS)));
        const slice = fullText.slice(offset, offset + limit);
        return {
          chapterId,
          chapterTitle,
          content: slice,
          offset,
          totalLength: fullText.length,
          truncated: offset + slice.length < fullText.length,
        };
      },
      getSelection: () => {
        if (!editor) return { text: '' };
        const { from, to } = editor.state.selection;
        const text = from === to ? '' : editor.state.doc.textBetween(from, to, '\n');
        return { text, from, to };
      },
      getCharacters: async () => {
        if (!novelId) throw new Error('当前未打开作品，无法读取人物表');
        const list = extractCreativeList(await charactersApi.list(novelId), '人物');
        return {
          characters: trimCreativeItems(list),
          count: list.length,
          truncated: list.length > MAX_CONTEXT_ITEMS,
          source: 'charactersApi.list',
        };
      },
      getOutline: async () => {
        if (!novelId) throw new Error('当前未打开作品，无法读取大纲');
        try {
          const list = extractCreativeList(await outlinesApi.list(novelId), '大纲');
          return {
            outlines: trimCreativeItems(list),
            count: list.length,
            truncated: list.length > MAX_CONTEXT_ITEMS,
            source: 'outlinesApi.list',
          };
        } catch (err: any) {
          // 大纲接口不可用时如实降级：只给作品简介+章节目录，并明示不是大纲正文
          const mine = (chapters || []).filter((c: any) => String(c.novelId) === String(novelId));
          return {
            outlines: [],
            count: 0,
            degraded: true,
            note: `大纲接口读取失败（${err?.message || '未知错误'}），以下仅为作品简介与章节目录，不是大纲内容`,
            novelSummary,
            chapters: mine.map((c: any) => ({ id: c.id, title: c.title, order: c.order })),
            source: 'fallback:novelSummary+chapterList',
          };
        }
      },
      getStats: () => {
        const liveText = editor?.getText() || '';
        const chapterWordCount = liveText.replace(/\s/g, '').length;
        const mine = (chapters || []).filter((c: any) => String(c.novelId) === String(novelId));
        // 全书字数：各章存量字数求和，当前章用编辑器实时字数替换存量值，避免改了没存时对不上
        let totalWordCount = 0;
        let sawCurrent = false;
        for (const c of mine as any[]) {
          if (String(c.id) === String(chapterId)) {
            totalWordCount += chapterWordCount;
            sawCurrent = true;
          } else {
            totalWordCount += Number(c.wordCount || 0);
          }
        }
        if (!sawCurrent) totalWordCount += chapterWordCount;
        return {
          chapterId,
          chapterTitle,
          chapterWordCount,
          totalWordCount,
          totalWords: totalWordCount,
          chapterCount: mine.length || (chapterId ? 1 : 0),
          degraded: mine.length === 0,
          ...(mine.length === 0
            ? { note: '章节列表尚未载入，全书字数仅含当前章实时字数' }
            : {}),
          source: 'editor live text + chapter list wordCount',
        };
      },
      proposeChapterWrite: (proposal: MicroPluginChapterDiffProposal) =>
        new Promise((resolve) => {
          if (!editor) {
            resolve({ applied: false, reason: '编辑器尚未就绪' });
            return;
          }
          const { from, to } = editor.state.selection;
          const selectedText = from === to ? '' : editor.state.doc.textBetween(from, to, '\n');
          const beforeText = proposal.targetText || selectedText || '（在当前光标处插入）';
          modal.confirm({
            title: `插件「${runtime?.name || selectedSlug}」提议修改正文`,
            zIndex: DS_Z.modal,
            width: 560,
            okText: '确认写入正文',
            cancelText: '取消',
            content: (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 8 }}>
                {proposal.reason ? <Text type="secondary">{proposal.reason}</Text> : null}
                <div
                  style={{
                    padding: 8,
                    borderRadius: 6,
                    border: '1px solid var(--ds-border)',
                    background: 'var(--ds-surface)',
                    maxHeight: 120,
                    overflowY: 'auto',
                    fontSize: 12,
                    whiteSpace: 'pre-wrap',
                  }}
                >
                  <Text type="secondary" style={{ display: 'block', marginBottom: 4 }}>
                    原片段 / 位置：
                  </Text>
                  {beforeText}
                </div>
                <div
                  style={{
                    padding: 8,
                    borderRadius: 6,
                    border: '1px solid var(--ds-success-border)',
                    background: 'var(--ds-success-soft)',
                    maxHeight: 160,
                    overflowY: 'auto',
                    fontSize: 12,
                    whiteSpace: 'pre-wrap',
                  }}
                >
                  <Text strong style={{ display: 'block', marginBottom: 4 }}>
                    建议写入内容：
                  </Text>
                  {proposal.replacementText}
                </div>
              </div>
            ),
            onOk: () => {
              const htmlChunk = plainTextToHtml(proposal.replacementText);
              if (proposal.mode === 'append') {
                const endPos = editor.state.doc.content.size;
                editor.chain().focus().insertContentAt(endPos, htmlChunk).run();
              } else if (proposal.mode === 'replace_text' && proposal.targetText) {
                const range = findTextRangeInDoc(editor, proposal.targetText);
                if (!range) {
                  message.warning('未在正文中找到待替换的原片段，已取消写入');
                  resolve({ applied: false, reason: '未在正文中找到待替换的原片段' });
                  return;
                }
                editor.chain().focus().insertContentAt(range, htmlChunk).run();
              } else {
                // 使用弹窗发起时捕获的选区/光标位置 { from, to }，避免弹窗抢焦点后写偏位置
                editor.chain().focus().insertContentAt({ from, to }, htmlChunk).run();
              }
              onAfterApply?.();
              message.success('已按确认内容写入正文（可通过撤销或历史快照回滚）');
              resolve({ applied: true });
            },
            onCancel: () => {
              resolve({ applied: false, reason: '用户已取消写入' });
            },
          });
        }),
    }),
    [
      chapterId,
      chapterTitle,
      chapters,
      editor,
      message,
      modal,
      novelId,
      novelSummary,
      novelTitle,
      onAfterApply,
      plainTextToHtml,
      runtime?.name,
      selectedSlug,
    ],
  );

  const files = runtime ? (runtime.fileContents ?? runtime.file_contents ?? {}) : {};

  return (
    <>
    {open && hiddenForFocus && (
      <Button
        type="primary"
        size="small"
        icon={<ToolOutlined />}
        onClick={() => setHiddenForFocus(false)}
        style={{ position: 'fixed', right: 20, bottom: 20, zIndex: DS_Z.modal }}
        title="恢复插件抽屉（Alt+P）"
      >
        恢复插件
      </Button>
    )}
    <Modal
      title={
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', paddingRight: 24 }}>
          <Space size={8}>
            <span>扩展工具面板</span>
            {plugins.length > 1 ? (
              <Select
                size="small"
                value={selectedSlug}
                onChange={(v) => setSelectedSlug(v)}
                style={{ minWidth: 160 }}
                options={plugins.map((p) => ({ value: p.slug, label: p.name }))}
              />
            ) : runtime ? (
              <span style={{ fontSize: 13, fontWeight: 600 }}>{runtime.name}</span>
            ) : null}
            {runtime && <Tag style={{ margin: 0 }}>v{runtime.version}</Tag>}
            {(runtime?.permissions || []).map((perm) => (
              <Tag key={perm} color={perm === 'context.chapter.write' ? 'orange' : 'blue'} style={{ margin: 0, fontSize: 10 }} title={perm}>
                {microPluginPermissionLabel(perm)}
              </Tag>
            ))}
          </Space>
          <Space size={6}>
            <Button
              size="small"
              icon={<EyeInvisibleOutlined />}
              title="专注写作时一键隐藏插件抽屉（Alt+P），插件不卸载，右下角可恢复"
              onClick={() => setHiddenForFocus(true)}
            >
              专注隐藏
            </Button>
            <Button size="small" icon={<ReloadOutlined />} onClick={() => { setRunNonce(`ed_${Date.now()}`); void loadList(); if (selectedSlug) void loadRuntime(selectedSlug); }}>
              刷新
            </Button>
            <Button size="small" icon={<ToolOutlined />} onClick={() => navigate('/plugins?tab=workbench')}>
              插件工坊
            </Button>
          </Space>
        </div>
      }
      open={open}
      style={hiddenForFocus ? { display: 'none' } : undefined}
      maskStyle={hiddenForFocus ? { display: 'none' } : undefined}
      onCancel={onClose}
      footer={null}
      centered
      width="min(560px, calc(100vw - 32px))"
      zIndex={DS_Z.modal}
      styles={{ body: { padding: 0, display: 'flex', flexDirection: 'column', minHeight: 360, maxHeight: '72vh', overflowY: 'auto' } }}
    >
      {loading ? (
        <div style={{ margin: 'auto' }}>
          <Spin tip="正在加载扩展工具…" />
        </div>
      ) : !runtime ? (
        <div style={{ margin: 'auto', padding: 24 }}>
          <Empty description={loadError ? `扩展工具加载失败：${loadError}` : '暂无已启用的编辑器扩展插件（在工作台把安装位置选为「编辑器扩展」并安装后会出现在这里）'}>
            <Button type="primary" size="small" onClick={() => navigate('/plugins?tab=workbench')}>
              去插件工坊制作
            </Button>
          </Empty>
        </div>
      ) : (
        <MicroPluginHost
          pluginId={runtime.slug}
          title={runtime.name}
          html={runtime.html}
          fileContents={files}
          permissions={runtime.permissions || []}
          novelContext={novelContext}
          contextHandlers={contextHandlers}
          mode="installed"
          nonce={runNonce}
          paused={!open || hiddenForFocus}
          style={{ flex: 1, minHeight: 420 }}
        />
      )}
    </Modal>
    </>
  );
};

export default EditorPluginDrawer;
