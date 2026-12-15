import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { App, Button, Empty, Modal, Select, Space, Spin, Tag, Typography } from 'antd';
import { ReloadOutlined, ToolOutlined } from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import type { Editor } from '@tiptap/react';
import client, { unwrapData } from '@/api/client';
import { DS_Z } from '@/design-system/tokens/layers';
import {
  MicroPluginHost,
  type MicroPluginChapterDiffProposal,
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

  const loadList = useCallback(async () => {
    try {
      const resp: any = await client.get('/plugins/workbench/installed', { params: { slot: 'editor_panel' } });
      const raw = unwrapData(resp);
      const arr: InstalledEditorPlugin[] = Array.isArray(raw) ? raw : [];
      setPlugins(arr);
      if (arr.length > 0 && (!selectedSlug || !arr.some((x) => x.slug === selectedSlug))) {
        setSelectedSlug(arr[0].slug);
      } else if (arr.length === 0) {
        setSelectedSlug('');
        setRuntime(null);
      }
    } catch {
      // 静默兜底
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
      const resp: any = await client.get(`/plugins/workbench/${encodeURIComponent(slug)}/runtime`);
      setRuntime(unwrapData<EditorPluginRuntimeData>(resp) || null);
    } catch {
      setRuntime(null);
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
    <Modal
      title={
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', paddingRight: 24 }}>
          <Space size={8}>
            <span>扩展工具面板</span>
            {plugins.length > 1 && (
              <Select
                size="small"
                value={selectedSlug}
                onChange={(v) => setSelectedSlug(v)}
                style={{ minWidth: 160 }}
                options={plugins.map((p) => ({ value: p.slug, label: p.name }))}
              />
            )}
            {runtime && <Tag style={{ margin: 0 }}>v{runtime.version}</Tag>}
          </Space>
          <Space size={6}>
            <Button size="small" icon={<ReloadOutlined />} onClick={() => setRunNonce(`ed_${Date.now()}`)}>
              刷新
            </Button>
            <Button size="small" icon={<ToolOutlined />} onClick={() => navigate('/plugins?tab=workbench')}>
              插件工坊
            </Button>
          </Space>
        </div>
      }
      open={open}
      onCancel={onClose}
      footer={null}
      centered
      width={560}
      zIndex={DS_Z.modal}
      styles={{ body: { padding: 0, display: 'flex', flexDirection: 'column', minHeight: 360, maxHeight: '72vh', overflowY: 'auto' } }}
    >
      {loading ? (
        <div style={{ margin: 'auto' }}>
          <Spin tip="正在加载扩展工具…" />
        </div>
      ) : !runtime ? (
        <div style={{ margin: 'auto', padding: 24 }}>
          <Empty description="暂无已启用的编辑器扩展插件">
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
          paused={!open}
        />
      )}
    </Modal>
  );
};

export default EditorPluginDrawer;
