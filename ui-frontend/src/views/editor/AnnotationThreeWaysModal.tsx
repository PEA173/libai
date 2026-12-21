import React, { useEffect, useMemo, useState } from 'react';
import { Modal, Input, Button, Tag, Space, Checkbox, Empty, Spin, message as antdMessage } from 'antd';
import { aiClient } from '@/api/client';
import { DS_Z } from '@/design-system/tokens/layers';

export interface ThreeWayVariant {
  style: string;
  summary: string;
  revisedText: string;
}

const MAX_THREE_WAYS_CHARS = 2500;

/** 轻量字符级 LCS Diff（红删绿增），用于精准审阅段落改稿差异 */
function computeCharDiff(oldText: string, newText: string): Array<{ type: 'same' | 'del' | 'add'; text: string }> {
  const a = Array.from(oldText);
  const b = Array.from(newText);
  // 超长段落降级整段比对，防止 O(N*M) 卡顿（2000×2000 约几十毫秒内完成）
  if (a.length * b.length > 4_000_000) {
    const out: Array<{ type: 'same' | 'del' | 'add'; text: string }> = [];
    if (oldText) out.push({ type: 'del', text: oldText });
    if (newText) out.push({ type: 'add', text: newText });
    return out;
  }
  const n = a.length;
  const m = b.length;
  const dp: number[][] = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      if (a[i] === b[j]) dp[i][j] = dp[i + 1][j + 1] + 1;
      else dp[i][j] = Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }
  const chunks: Array<{ type: 'same' | 'del' | 'add'; text: string }> = [];
  const push = (type: 'same' | 'del' | 'add', ch: string) => {
    const last = chunks[chunks.length - 1];
    if (last && last.type === type) last.text += ch;
    else chunks.push({ type, text: ch });
  };
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) {
      push('same', a[i]);
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      push('del', a[i]);
      i++;
    } else {
      push('add', b[j]);
      j++;
    }
  }
  while (i < n) push('del', a[i++]);
  while (j < m) push('add', b[j++]);
  return chunks;
}

export const AnnotationThreeWaysModal: React.FC<{
  open: boolean;
  selectedText: string;
  contextBefore?: string;
  contextAfter?: string;
  novelId?: string | number;
  onCancel: () => void;
  onApply: (revisedText: string) => void;
}> = ({ open, selectedText, contextBefore, contextAfter, novelId, onCancel, onApply }) => {
  const [annotation, setAnnotation] = useState('');
  const [loading, setLoading] = useState(false);
  const [variants, setVariants] = useState<ThreeWayVariant[]>([]);
  const [activeIdx, setActiveIdx] = useState(0);

  // 每次重开弹窗或更换选区时重置旧改法，防止跨选区误替换正文
  useEffect(() => {
    setVariants([]);
    setActiveIdx(0);
    if (!open) {
      setAnnotation('');
    }
  }, [open, selectedText]);

  const activeVariant = variants[activeIdx] || null;
  const diffChunks = useMemo(
    () => (activeVariant ? computeCharDiff(selectedText, activeVariant.revisedText) : []),
    [selectedText, activeVariant],
  );

  const handleGenerate = async () => {
    if (!selectedText.trim()) {
      antdMessage.warning('请先在编辑器中选中要改写的段落');
      return;
    }
    if (selectedText.length > MAX_THREE_WAYS_CHARS) {
      antdMessage.warning(`单次三改法最多支持 ${MAX_THREE_WAYS_CHARS} 字，当前已选 ${selectedText.length} 字，请分段选中后再改写`);
      return;
    }
    setLoading(true);
    try {
      const resp: any = await aiClient.post('/creative/revision/three-ways', {
        selected_text: selectedText,
        annotation: annotation.trim() || '增强画面感与网文节奏，去掉僵硬表达',
        context_before: contextBefore || '',
        context_after: contextAfter || '',
        novel_id: novelId ? String(novelId) : undefined,
      });
      const list = resp?.data?.data?.variants ?? resp?.data?.variants ?? [];
      if (Array.isArray(list) && list.length > 0) {
        setVariants(
          list.map((v: any) => ({
            style: String(v.style || '改法'),
            summary: String(v.summary || ''),
            revisedText: String(v.revisedText ?? v.revised_text ?? ''),
          })),
        );
        setActiveIdx(0);
      } else {
        antdMessage.warning('未能生成改法，请稍后再试');
      }
    } catch (err) {
      console.error('[AnnotationThreeWaysModal] 生成三改法失败:', err);
      antdMessage.error('生成改法失败，请稍后再试');
    } finally {
      setLoading(false);
    }
  };

  return (
    <Modal
      open={open}
      onCancel={onCancel}
      title="划段批注 · 三改法红绿 Diff 选优"
      width={780}
      zIndex={DS_Z.modal}
      footer={
        <Space>
          <Button onClick={onCancel}>退回不改</Button>
          {activeVariant && (
            <Button
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(activeVariant.revisedText);
                  antdMessage.success('已复制该版正文');
                } catch {
                  antdMessage.error('复制失败');
                }
              }}
            >
              复制这版
            </Button>
          )}
          <Button
            type="primary"
            disabled={!activeVariant}
            onClick={() => {
              if (!activeVariant) return;
              onApply(activeVariant.revisedText);
              antdMessage.success(`已采用「${activeVariant.style}」替换选中正文`);
              onCancel();
            }}
          >
            用这一版替换正文
          </Button>
        </Space>
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div
          style={{
            padding: '8px 12px',
            borderRadius: 8,
            background: 'var(--ds-surface-subtle)',
            border: '1px solid var(--ds-border)',
            fontSize: 12.5,
            maxHeight: 110,
            overflowY: 'auto',
            lineHeight: 1.7,
            color: 'var(--ds-text-secondary)',
          }}
        >
          <strong style={{ color: 'var(--ds-text-primary)' }}>选中原文：</strong>
          {selectedText || '（未选中正文）'}
        </div>

        <Space.Compact style={{ width: '100%' }}>
          <Input
            value={annotation}
            onChange={(e) => setAnnotation(e.target.value)}
            onPressEnter={() => void handleGenerate()}
            placeholder="写一句批注（例：这里节奏太快了，拆开加动作细节 / 换更狠一点的嘴炮）"
          />
          <Button type="primary" loading={loading} onClick={() => void handleGenerate()}>
            生成 3 种改法
          </Button>
        </Space.Compact>

        {loading && (
          <div style={{ padding: 28, textAlign: 'center' }}>
            <Spin tip="正在构思 3 种不同方向的改法…" />
          </div>
        )}

        {!loading && variants.length > 0 && (
          <>
            <Space wrap>
              {variants.map((v, idx) => (
                <Button
                  key={v.style + idx}
                  size="small"
                  type={idx === activeIdx ? 'primary' : 'default'}
                  onClick={() => setActiveIdx(idx)}
                >
                  {idx + 1}. {v.style}
                </Button>
              ))}
            </Space>

            {activeVariant && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {activeVariant.summary && (
                  <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                    改法思路：{activeVariant.summary}
                  </div>
                )}
                <div
                  style={{
                    padding: '12px 14px',
                    borderRadius: 8,
                    border: '1px solid var(--ds-border)',
                    background: 'var(--ds-surface)',
                    fontSize: 13.5,
                    lineHeight: 1.85,
                    maxHeight: 300,
                    overflowY: 'auto',
                    whiteSpace: 'pre-wrap',
                  }}
                >
                  {diffChunks.map((c, idx) => {
                    if (c.type === 'del') {
                      return (
                        <span
                          key={idx}
                          style={{
                            background: 'var(--ds-error-bg)',
                            color: 'var(--ds-error)',
                            textDecoration: 'line-through',
                            padding: '0 1px',
                          }}
                        >
                          {c.text}
                        </span>
                      );
                    }
                    if (c.type === 'add') {
                      return (
                        <span
                          key={idx}
                          style={{
                            background: 'var(--ds-success-bg)',
                            color: 'var(--ds-success)',
                            fontWeight: 500,
                            padding: '0 1px',
                          }}
                        >
                          {c.text}
                        </span>
                      );
                    }
                    return <span key={idx}>{c.text}</span>;
                  })}
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </Modal>
  );
};

export interface LedgerEntry {
  category: 'characters' | 'items_and_assets' | 'relationships' | 'foreshadowings';
  title: string;
  detail: string;
}

const CATEGORY_LABELS: Record<LedgerEntry['category'], { label: string; color: string }> = {
  characters: { label: '人物状态', color: 'blue' },
  items_and_assets: { label: '金钱/道具账', color: 'gold' },
  relationships: { label: '关系变动', color: 'purple' },
  foreshadowings: { label: '伏笔登记', color: 'cyan' },
};

/** 写完结算面板（状态账抽屉「写完结算」页签，2026-12-20 菜单合并线B：
 *  原独立弹窗并入状态账一账；active 变化时清空上一章旧条目） */
export const ChapterLedgerSettlePanel: React.FC<{
  active: boolean;
  chapterTitle: string;
  chapterContent: string;
  novelId?: string | number;
}> = ({ active, chapterTitle, chapterContent, novelId }) => {
  const [loading, setLoading] = useState(false);
  const [entries, setEntries] = useState<LedgerEntry[]>([]);
  const [checkedIdx, setCheckedIdx] = useState<Set<number>>(new Set());

  // 切换章节或重开页签时清空上一章旧条目
  useEffect(() => {
    if (!active) return;
    setEntries([]);
    setCheckedIdx(new Set());
  }, [active, chapterTitle]);

  const isContentTruncated = chapterContent.length > 8000;

  const handleSettle = async () => {
    if (!chapterContent.trim()) {
      antdMessage.warning('当前章节正文为空，无法结算');
      return;
    }
    setLoading(true);
    try {
      const resp: any = await aiClient.post('/creative/chapter/ledger-settle', {
        chapter_title: chapterTitle || '当前章节',
        chapter_content: chapterContent,
        novel_id: novelId ? String(novelId) : undefined,
      });
      const raw = resp?.data?.data?.entries ?? resp?.data?.entries ?? [];
      if (Array.isArray(raw)) {
        const list: LedgerEntry[] = raw.map((it: any) => ({
          category: (['characters', 'items_and_assets', 'relationships', 'foreshadowings'].includes(it.category)
            ? it.category
            : 'characters') as LedgerEntry['category'],
          title: String(it.title || '变动项'),
          detail: String(it.detail || ''),
        }));
        setEntries(list);
        setCheckedIdx(new Set(list.map((_, i) => i)));
      }
    } catch (err) {
      console.error('[ChapterLedgerSettlePanel] 结算人物和账失败:', err);
      antdMessage.error('结算失败，请稍后再试');
    } finally {
      setLoading(false);
    }
  };

  const handleCopyConfirmed = async () => {
    const picked = entries.filter((_, i) => checkedIdx.has(i));
    if (picked.length === 0) {
      antdMessage.warning('请先勾选需要登记的变动项');
      return;
    }
    const md = picked
      .map((p) => `- [${CATEGORY_LABELS[p.category].label}] **${p.title}**：${p.detail}`)
      .join('\n');
    try {
      await navigator.clipboard.writeText(`### ${chapterTitle || '本章'} · 人物和账结算\n${md}`);
      antdMessage.success(`已复制 ${picked.length} 条账单记录（Markdown，未自动写入数据库）`);
    } catch {
      antdMessage.error('复制失败，请稍后再试');
    }
  };

  return (
    <div>
      <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginBottom: 12 }}>
        <Button type="primary" onClick={() => void handleSettle()} loading={loading}>
          {entries.length > 0 ? '重新扫描本章' : '开始扫描本章变动'}
        </Button>
        <Button disabled={checkedIdx.size === 0} onClick={() => void handleCopyConfirmed()}>
          复制为 Markdown ({checkedIdx.size})
        </Button>
        <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', alignSelf: 'center' }}>
          人物和账 · 写后盘点清单（{chapterTitle || '当前章节'}）
        </span>
      </div>
      {isContentTruncated && (
        <div style={{ marginBottom: 10, fontSize: 12, color: 'var(--ds-warning)' }}>
          当前章节共 {chapterContent.length} 字，单次盘点仅分析前 8000 字（最多展示 30 条）。
        </div>
      )}
      {loading ? (
        <div style={{ padding: 32, textAlign: 'center' }}>
          <Spin tip="正在盘点本章新人物、状态变化、金钱道具流水与伏笔…" />
        </div>
      ) : entries.length === 0 ? (
        <Empty
          description="点击上方「开始扫描本章变动」，自动盘点本章写完后的人物状态、财产道具与伏笔账目"
          style={{ padding: '20px 0' }}
        />
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 380, overflowY: 'auto' }}>
          {entries.map((it, idx) => {
            const meta = CATEGORY_LABELS[it.category];
            const checked = checkedIdx.has(idx);
            return (
              <div
                key={idx}
                onClick={() => {
                  const next = new Set(checkedIdx);
                  if (next.has(idx)) next.delete(idx);
                  else next.add(idx);
                  setCheckedIdx(next);
                }}
                style={{
                  display: 'flex',
                  alignItems: 'flex-start',
                  gap: 10,
                  padding: '8px 12px',
                  borderRadius: 8,
                  border: `1px solid ${checked ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
                  background: checked ? 'var(--ds-surface-selected)' : 'var(--ds-surface)',
                  cursor: 'pointer',
                }}
              >
                <Checkbox checked={checked} style={{ marginTop: 2 }} />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 2 }}>
                    <Tag color={meta.color} style={{ margin: 0 }}>{meta.label}</Tag>
                    <strong style={{ fontSize: 13 }}>{it.title}</strong>
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: 1.6 }}>
                    {it.detail}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
