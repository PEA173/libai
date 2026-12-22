/**
 * InspirationSelectorDrawer.tsx
 * 素材箱（2026-12-20 菜单合并线B：素材只留一箱）——三页签：
 * - 灵感：全局灵感列表（搜索 + 多选，插入正文 / 发给创作AI）
 * - 本章备忘：原底部常驻备忘录面板并入（EditorMemoPanel embedded）
 * - 手机备忘：原手机备忘同步弹窗并入（MobileMemoSyncPanel）
 * 创作评审团已下线（无菜单入口、与审稿菜单重叠）。
 */
import { searchMatch } from '@/utils/pinyinSearch';
import { useEffect, useMemo, useState } from 'react';
import {
  Modal,
  Input,
  List,
  Checkbox,
  Button,
  Space,
  Tag,
  Typography,
  Empty,
  Spin,
  Badge,
  Tabs,
  message,
} from 'antd';
import { DS_Z } from '@/design-system/tokens/layers';
import {
  BulbOutlined,
  SearchOutlined,
  RobotOutlined,
} from '@ant-design/icons';
import { listInspirations, type InspirationObject } from '../../api/inspirationBox';
import { zhErr } from '../../api/client';
import type { ThemeColors, MemoItem } from './editorTypes';
import EditorMemoPanel from './EditorMemoPanel';
import { MobileMemoSyncPanel } from './MobileMemoSyncPanel';
import PlotLibraryPanel from '../inspiration/PlotLibraryPanel';

const { Text } = Typography;

const SOURCE_TYPE_LABEL: Record<string, string> = {
  manual: '手动',
  imported_work: '作品导入',
  ai_generated: 'AI 生成',
  analysis_result: '分析结果',
  reading: '阅读收藏',
  ai_reader: 'AI 阅读',
  ranking: '扫榜对标',
  book_analysis: '拆书分析',
  fusion_result: '融合产物',
  mixed: '混合',
};

function excerpt(text: string, max = 80): string {
  const s = (text || '').replace(/\s+/g, ' ').trim();
  return s.length > max ? `${s.slice(0, max)}…` : s;
}

interface InspirationSelectorDrawerProps {
  theme: ThemeColors;
  isDark: boolean;
  open: boolean;
  onClose: () => void;
  /** 当前作品 ID（自动继承，不要求用户选择） */
  novelId?: string | number;
  /** 当前章节标题（用于显示上下文） */
  chapterTitle?: string;
  /** 当前章节内容摘要（用于展示上下文） */
  chapterContent?: string;
  /** 插入当前编辑器正文回调 */
  onInsertToEditor?: (text: string) => void;
  /** 发给创作AI 后回调（父组件预填对话输入框） */
  onSent?: (result: { type: 'ai'; text: string }) => void;
  /** 本章备忘（素材箱页签，状态真源在 ChapterEditor） */
  memo: {
    memos: MemoItem[];
    setMemos: React.Dispatch<React.SetStateAction<MemoItem[]>>;
    memoInput: string;
    setMemoInput: (v: string) => void;
    memoTag: MemoItem['tag'];
    setMemoTag: (v: MemoItem['tag']) => void;
    memoFilter: string;
    setMemoFilter: (v: string) => void;
    selectedChapter: string;
  };
  /** 手机备忘（素材箱页签） */
  mobileMemo: {
    currentChapterId?: string;
    onInsertToEditor?: (memoContent: string) => void;
  };
}

export default function InspirationSelectorDrawer({
  theme,
  isDark,
  open,
  onClose,
  novelId,
  chapterTitle,
  onInsertToEditor,
  onSent,
  memo,
  mobileMemo,
}: InspirationSelectorDrawerProps) {
  const [activeTab, setActiveTab] = useState<'inspiration' | 'plot' | 'memo' | 'mobile'>('inspiration');
  const [items, setItems] = useState<InspirationObject[]>([]);
  const [loading, setLoading] = useState(false);
  const [keyword, setKeyword] = useState('');
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [sendingAI, setSendingAI] = useState(false);

  // 打开时重置关键词和选择（每次新开面板都是干净状态）
  useEffect(() => {
    if (open) {
      setActiveTab('inspiration');
      setKeyword('');
      setSelectedIds(new Set());
      void loadList();
    }
  }, [open]);

  const loadList = async () => {
    setLoading(true);
    try {
      const res = await listInspirations({ limit: 100 });
      const list = Array.isArray(res?.items) ? res.items : [];
      setItems(list);
    } catch (e) {
      message.warning(`灵感加载失败：${zhErr(e)}`);
      setItems([]);
    } finally {
      setLoading(false);
    }
  };

  const filteredItems = useMemo(() => {
    if (!keyword.trim()) return items;
    const q = keyword.toLowerCase();
    return items.filter(
      (it) =>
        searchMatch([it.title, it.user_note || ''], q) ||
        (Array.isArray(it.evidence)
          ? it.evidence.some((e) => (e.raw_text || '').toLowerCase().includes(q))
          : false),
    );
  }, [items, keyword]);

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleAll = () => {
    if (selectedIds.size === filteredItems.length) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(filteredItems.map((it) => it.id)));
    }
  };

  /** 组装灵感引用文本（供 AI 使用，明确标记为临时引用） */
  const buildInspirationContext = (): string => {
    const selected = items.filter((it) => selectedIds.has(it.id));
    if (selected.length === 0) return '';
    const lines = selected.map((it, i) => {
      const evidence = Array.isArray(it.evidence) ? it.evidence : [];
      const primaryText = evidence[0]?.raw_text || it.user_note || it.title;
      return [
        `【灵感 #${i + 1}】${it.title}`,
        `  来源类型：${SOURCE_TYPE_LABEL[it.source_type] || it.source_type || 'manual'}`,
        `  原始内容：${excerpt(primaryText, 200)}`,
        it.user_note ? `  作者备注：${it.user_note}` : '',
        evidence.length > 1 ? `  （共 ${evidence.length} 条证据）` : '',
      ]
        .filter(Boolean)
        .join('\n');
    });
    return lines.join('\n\n');
  };

  /**
   * 发给创作 AI
   * 行为：将灵感作为临时创作上下文，直接提交给创作 AI
   * 不修改灵感状态，不修改作品数据
   * 发送完成后清空选择状态，但保持 Drawer 打开以便查看 AI 回复
   */
  const handleSendToAI = async () => {
    if (selectedIds.size === 0) {
      message.warning('请先选择至少一条灵感');
      return;
    }
    setSendingAI(true);
    try {
      const ctx = buildInspirationContext();
      const prefix = `【素材箱灵感 · 临时引用】当前 ${selectedIds.size} 条灵感作为本次创作的参考素材，请分析是否适合当前章节并给出使用建议：\n\n${ctx}`;
      onSent?.({ type: 'ai', text: prefix });
      // 清空选择状态（防止重复发送同一批灵感）
      setSelectedIds(new Set());
    } catch (e) {
      message.error(`发送失败：${zhErr(e)}`);
    } finally {
      setSendingAI(false);
    }
  };

  return (
    <Modal
      destroyOnClose={true}
      centered
      footer={null}
      zIndex={DS_Z.modal}
      title={
        <Space>
          <BulbOutlined style={{ color: 'var(--ds-warning-500)' }} />
          <span>素材箱</span>
          {selectedIds.size > 0 && (
            <Badge count={selectedIds.size} color="var(--ds-warning-500)" />
          )}
        </Space>
      }
      open={open}
      onCancel={onClose}
      width={640}
      styles={{
        body: { padding: '12px 4px', display: 'flex', flexDirection: 'column', gap: 12, maxHeight: '70vh', overflowY: 'auto' },
      }}
    >
      <Tabs
        activeKey={activeTab}
        onChange={(k) => setActiveTab(k as typeof activeTab)}
        items={[
          {
            key: 'inspiration',
            label: '灵感',
            children: (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {/* 顶部操作栏：搜索 + 全选 */}
      <Space.Compact style={{ width: '100%' }}>
        <Input
          placeholder="搜索标题 / 备注 / 原文"
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          prefix={<SearchOutlined style={{ color: theme.textTertiary }} />}
        />
        <Button
          size="middle"
          disabled={loading || filteredItems.length === 0}
          onClick={toggleAll}
          style={{ color: theme.textSecondary }}
        >
          {selectedIds.size === filteredItems.length && filteredItems.length > 0 ? '取消全选' : '全选'}
        </Button>
      </Space.Compact>

      {/* 灵感列表 */}
      <div style={{ flex: 1, overflow: 'auto', minHeight: 0 }}>
        {loading ? (
          <div style={{ textAlign: 'center', padding: 32 }}>
            <Spin />
          </div>
        ) : filteredItems.length === 0 ? (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={keyword ? '暂无匹配的灵感' : '灵感为空，去「灵感箱」页面收藏灵感'}
          />
        ) : (
          <List
            dataSource={filteredItems}
            renderItem={(it) => {
              const isSelected = selectedIds.has(it.id);
              return (
                <List.Item
                  style={{
                    padding: '8px 10px',
                    borderRadius: 8,
                    border: `1px solid ${isSelected ? theme.accent : theme.border}`,
                    background: isSelected
                      ? 'var(--ds-brand-50)'
                      : 'transparent',
                    cursor: 'pointer',
                    marginBottom: 6,
                  }}
                  onClick={() => toggleSelect(it.id)}
                  actions={[
                    <Checkbox
                      key="cb"
                      checked={isSelected}
                      onClick={(e) => e.stopPropagation()}
                      onChange={() => toggleSelect(it.id)}
                    />,
                  ]}
                >
                  <Space direction="vertical" size={2} style={{ width: '100%' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      <BulbOutlined style={{ color: 'var(--ds-warning-500)', fontSize: 12 }} />
                      <Text
                        strong
                        style={{
                          fontSize: 13,
                          color: theme.textPrimary,
                          flex: 1,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                      >
                        {it.title}
                      </Text>
                      <Tag
                        style={{
                          margin: 0,
                          fontSize: 10,
                          lineHeight: '16px',
                          flexShrink: 0,
                        }}
                      >
                        {SOURCE_TYPE_LABEL[it.source_type] || it.source_type || 'manual'}
                      </Tag>
                      {it.ai_interpretation && (
                        <Tag color="purple" style={{ margin: 0, fontSize: 10, lineHeight: '16px' }}>
                          AI已理解
                        </Tag>
                      )}
                    </div>
                    {it.user_note && (
                      <Text
                        type="secondary"
                        style={{ fontSize: 11, display: 'block' }}
                      >
                        {excerpt(it.user_note, 90)}
                      </Text>
                    )}
                    {it.source_work && !it.user_note?.includes(it.source_work) && (
                      <Text type="secondary" style={{ fontSize: 11, display: 'block' }} data-testid="inspiration-source">
                        出处：《{it.source_work}》
                      </Text>
                    )}
                    {!it.user_note && Array.isArray(it.evidence) && it.evidence.length > 0 && it.evidence[0]?.raw_text && (
                      <Text
                        type="secondary"
                        style={{ fontSize: 11, display: 'block' }}
                      >
                        {excerpt(it.evidence[0].raw_text, 90)}
                      </Text>
                    )}
                  </Space>
                </List.Item>
              );
            }}
          />
        )}
      </div>

      {/* 底部操作栏 */}
      <div
        style={{
          borderTop: `1px solid ${theme.border}`,
          paddingTop: 12,
          flexShrink: 0,
        }}
      >
        {/* 上下文摘要 */}
        {(chapterTitle || novelId) && (
          <div
            style={{
              fontSize: 11,
              color: theme.textTertiary,
              marginBottom: 8,
              padding: '4px 8px',
              background: isDark ? 'var(--ds-alpha-white-4)' : 'var(--ds-alpha-black-3)',
              borderRadius: 4,
            }}
          >
            {chapterTitle ? `当前章节：${chapterTitle}` : novelId ? '当前作品已打开' : '未选择作品'}
          </div>
        )}

        <Space style={{ width: '100%', justifyContent: 'space-between' }} size={8}>
          <Text style={{ fontSize: 12, color: theme.textSecondary }}>
            已选 <Text strong style={{ color: theme.accent }}>{selectedIds.size}</Text> 条
          </Text>
          <Space>
            {onInsertToEditor && (
              <Button
                size="small"
                disabled={selectedIds.size === 0}
                onClick={() => {
                  const selected = items.filter((it) => selectedIds.has(it.id));
                  const combinedText = selected.map(it => {
                    const evidence = Array.isArray(it.evidence) ? it.evidence : [];
                    return it.user_note || evidence[0]?.raw_text || it.title;
                  }).filter(Boolean).join('\n\n');
                  if (combinedText) {
                    onInsertToEditor(combinedText);
                    message.success(`已将 ${selected.length} 条灵感插入正文`);
                    onClose();
                  }
                }}
              >
                插入正文
              </Button>
            )}
            <Button
              size="small"
              icon={<RobotOutlined />}
              loading={sendingAI}
              disabled={selectedIds.size === 0}
              onClick={() => void handleSendToAI()}
              style={{ color: theme.textSecondary }}
            >
              发给创作AI
            </Button>
          </Space>
        </Space>
      </div>
              </div>
            ),
          },
          {
            key: 'plot',
            label: '剧情库',
            children: (
              <PlotLibraryPanel
                compact
                onSend={(prompt) => {
                  onSent?.({ type: 'ai', text: prompt });
                  onClose();
                }}
              />
            ),
          },
          {
            key: 'memo',
            label: '本章备忘',
            children: (
              <EditorMemoPanel
                embedded
                theme={theme}
                memos={memo.memos}
                setMemos={memo.setMemos}
                memoInput={memo.memoInput}
                setMemoInput={memo.setMemoInput}
                memoTag={memo.memoTag}
                setMemoTag={memo.setMemoTag}
                memoFilter={memo.memoFilter}
                setMemoFilter={memo.setMemoFilter}
                selectedChapter={memo.selectedChapter}
                novelId={novelId ? String(novelId) : undefined}
                onInsertToEditor={onInsertToEditor}
              />
            ),
          },
          {
            key: 'mobile',
            label: '手机备忘',
            children: (
              <MobileMemoSyncPanel
                active={open && activeTab === 'mobile'}
                novelId={novelId ? String(novelId) : ''}
                currentChapterId={mobileMemo.currentChapterId}
                currentChapterTitle={chapterTitle}
                onInsertToEditor={mobileMemo.onInsertToEditor}
              />
            ),
          },
        ]}
      />
    </Modal>
  );
}
