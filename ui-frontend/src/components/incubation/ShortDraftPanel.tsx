/**
 * ShortDraftPanel - 短篇孵化第 4 步「完整短篇成稿」闭环工作台
 *
 * 特点（对齐 19 篇真实知乎盐选/番茄短篇）：
 * - 不建正式作品、不写 chapters 表、不跳长篇编辑器；成稿直接存在孵化项目 ai_content.short_draft；
 * - 导语（无编号）+ 纯数字分节（1 / 2 / 3…）完整成稿；
 * - 支持一键生成完整短篇 / 断点继续生成 / 随时停止；
 * - 支持阅读模式（竖屏短句排版）与编辑模式（标题、导语、每节正文均可手动直接修改，自动保存）；
 * - 支持单节 AI 按意见重写、一键复制全文、导出 .txt / .md。
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { App as AntdApp, Alert, Button, Input, Progress, Segmented, Space, Tag, Typography } from 'antd';
import {
  CopyOutlined,
  DownloadOutlined,
  EditOutlined,
  EyeOutlined,
  ReloadOutlined,
  RocketOutlined,
  StopOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import type { CompletenessIssue } from '@/utils/incubationCheck';
import { uiStageForIssue } from '@/utils/incubationGate';
import type {
  IncubationProject,
  IncubationStageKey,
  ShortDraftData,
  ShortDraftSection,
  ShortWordTier,
} from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { shortWordTierLabel } from '@/constants/creationLexicon';
import { saveMarkdownFile } from '@/components/ai/ConversationExport';

const { Text } = Typography;

interface ShortDraftPanelProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
  /** 门禁阻断原因：非空时禁止生成/重写完整成稿 */
  gateReasons?: CompletenessIssue[];
  onGotoStage?: (stage: IncubationStageKey, anchor?: string) => void;
}

const TIER_TOTAL_SECTIONS: Record<ShortWordTier, number> = {
  under_1w: 8,
  '1w_3w': 12,
  '3w_8w': 18,
};

function countNetWords(text: string): number {
  return (text || '').replace(/\s+/g, '').length;
}

function stageTextOf(project: IncubationProject, key: 'characters' | 'outline'): string {
  const sc = project.stage_contents?.[key];
  if (!sc) return '';
  if (sc.fields && Object.keys(sc.fields).length > 0) {
    return Object.entries(sc.fields)
      .filter(([, v]) => Boolean(v && String(v).trim()))
      .map(([k, v]) => `${k}：${v}`)
      .join('\n\n');
  }
  return sc.draft || '';
}

function buildExportPlainText(title: string, lead: string, sections: ShortDraftSection[]): string {
  const lines: string[] = [];
  if (title.trim()) {
    lines.push(title.trim(), '');
  }
  if (lead.trim()) {
    lines.push(lead.trim(), '');
  }
  const sorted = [...sections].sort((a, b) => a.index - b.index);
  for (const sec of sorted) {
    lines.push(String(sec.index), sec.content.trim(), '');
  }
  return lines.join('\n').trim() + '\n';
}

function buildExportMarkdown(title: string, lead: string, sections: ShortDraftSection[]): string {
  const lines: string[] = [];
  if (title.trim()) {
    lines.push(`# ${title.trim()}`, '');
  }
  if (lead.trim()) {
    lines.push(
      lead
        .trim()
        .split(/\r?\n/)
        .map((l) => `> ${l}`)
        .join('\n'),
      '',
    );
  }
  const sorted = [...sections].sort((a, b) => a.index - b.index);
  for (const sec of sorted) {
    lines.push(`## ${sec.index}`, '', sec.content.trim(), '');
  }
  return lines.join('\n').trim() + '\n';
}

export const ShortDraftPanel: React.FC<ShortDraftPanelProps> = ({
  project,
  autoSave,
  gateReasons = [],
  onGotoStage,
}) => {
  const { message, modal } = AntdApp.useApp();
  const bp = project.blueprint;
  const wordTier: ShortWordTier = bp.word_count_tier || '1w_3w';
  // 精确分节/字数真生效：定位卡设了就按它，不再只认档位固定节数
  const expectedTotal = Math.max(3, Math.min(30, Number(bp.short_section_count) || TIER_TOTAL_SECTIONS[wordTier] || 12));
  const targetWords = Math.max(3000, Math.min(50000, Number(bp.short_target_words) || 12000));
  const gateBlocked = gateReasons.length > 0;

  const savedDraft: ShortDraftData | undefined = project.ai_content?.short_draft;
  const [sections, setSections] = useState<ShortDraftSection[]>(() => savedDraft?.sections || []);
  const [viewMode, setViewMode] = useState<'edit' | 'read'>('edit');
  const [generating, setGenerating] = useState(false);
  const [rewritingSec, setRewritingSec] = useState<number | null>(null);
  const [rewriteNotes, setRewriteNotes] = useState<Record<number, string>>(() =>
    Object.fromEntries(
      Object.entries(savedDraft?.rewrite_notes ?? {}).map(([k, v]) => [Number(k), String(v)]),
    ),
  );
  // 外部同步：另一页面/合并回来的成稿要进界面（生成中不打断本地流）
  const savedUpdatedAt = savedDraft?.updated_at;
  useEffect(() => {
    if (generating || rewritingSec !== null) return;
    const incoming = project.ai_content?.short_draft?.sections ?? [];
    setSections((prev) =>
      JSON.stringify(prev) === JSON.stringify(incoming) ? prev : incoming,
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [savedUpdatedAt]);
  const [progress, setProgress] = useState<{ percent: number | null; message: string } | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const title = (bp.title || savedDraft?.title || project.project_name || '').trim();
  const lead = (bp.lead || bp.intro || savedDraft?.lead || '').trim();

  const totalWords = useMemo(() => {
    const leadWords = countNetWords(lead);
    const secWords = sections.reduce((sum, s) => sum + countNetWords(s.content), 0);
    return leadWords + secWords;
  }, [lead, sections]);

  const persistDraft = (nextSections: ShortDraftSection[], flush = false) => {
    const sorted = [...nextSections].sort((a, b) => a.index - b.index);
    const total = countNetWords(lead) + sorted.reduce((sum, s) => sum + countNetWords(s.content), 0);
    const payload: ShortDraftData = {
      title,
      lead,
      word_count_tier: wordTier,
      sections: sorted,
      total_words: total,
      updated_at: new Date().toISOString(),
      target_words: targetWords,
      section_count: expectedTotal,
      rewrite_notes: Object.fromEntries(
        Object.entries(rewriteNotes).map(([k, v]) => [String(k), v]),
      ),
    };
    autoSave.schedule(
      {
        ai_content: {
          short_draft: payload,
        },
      },
      flush ? { flush: true } : undefined,
    );
  };

  const runStream = async (opts: { startSection?: number; onlySection?: number; instruction?: string }) => {
    if (generating || rewritingSec !== null) return;
    if (gateBlocked) {
      message.error(`检查没过，不能生成完整成稿：${gateReasons.map((r) => `${r.module}：${r.message}`).join('；')}`);
      return;
    }
    if (!bp.title?.trim()) {
      message.warning('请先在第 1 步填写短篇标题');
      return;
    }

    const controller = new AbortController();
    abortRef.current = controller;
    if (opts.onlySection !== undefined) {
      setRewritingSec(opts.onlySection);
    } else {
      setGenerating(true);
    }
    setProgress({ percent: null, message: '正在连接 AI 生成短篇正文…' });

    let workingSections = [...sections];
    try {
      const resp = await fetch('/api/incubate/short-draft/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({
          title,
          lead,
          genre: bp.genre || bp.category || '',
          core_genres: bp.core_genres || [],
          key_tags: bp.key_tags || [],
          word_count_tier: wordTier,
          target_words: targetWords,
          section_count: expectedTotal,
          characters: stageTextOf(project, 'characters'),
          outline: stageTextOf(project, 'outline'),
          start_section: opts.startSection ?? 1,
          only_section: opts.onlySection ?? null,
          existing_sections: workingSections.map((s) => ({ index: s.index, content: s.content })),
          instruction: opts.instruction || '',
        }),
      });
      if (!resp.ok || !resp.body) {
        throw new Error(`生成请求失败 (${resp.status})`);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buf = '';
      let eventName = '';
      let sawDoneOrError = false;

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split('\n');
        buf = lines.pop() ?? '';
        for (const rawLine of lines) {
          const line = rawLine.trimEnd();
          if (line.startsWith('event:')) {
            eventName = line.slice(6).trim();
          } else if (line.startsWith('data:')) {
            const rawData = line.slice(5).trim();
            if (!rawData) continue;
            try {
              const evt = JSON.parse(rawData);
              if (eventName === 'progress') {
                setProgress({
                  percent: typeof evt.percent === 'number' ? evt.percent : null,
                  message: String(evt.message || '正在撰写短篇…'),
                });
              } else if (eventName === 'section') {
                const nextItem: ShortDraftSection = {
                  index: Number(evt.section),
                  beat: String(evt.beat || ''),
                  content: String(evt.content || ''),
                  words: Number(evt.words || countNetWords(String(evt.content || ''))),
                };
                const filtered = workingSections.filter((s) => s.index !== nextItem.index);
                workingSections = [...filtered, nextItem].sort((a, b) => a.index - b.index);
                setSections(workingSections);
                persistDraft(workingSections, true);
                setProgress({
                  percent: typeof evt.percent === 'number' ? evt.percent : null,
                  message: String(evt.message || `已写完第 ${nextItem.index} 节`),
                });
              } else if (eventName === 'error') {
                sawDoneOrError = true;
                message.warning(String(evt.message || '短篇生成中断，已保存已完成节'));
              } else if (eventName === 'done') {
                sawDoneOrError = true;
                message.success(String(evt.message || '完整短篇成稿已完成'));
              }
            } catch (parseErr) {
              console.warn('[ShortDraftPanel] SSE 解析忽略:', parseErr);
            }
          }
        }
      }
      if (!sawDoneOrError && !controller.signal.aborted) {
        message.warning('生成连接提前结束，已完成的分节已自动保存，可点击继续生成');
      }
    } catch (err: any) {
      if (err?.name !== 'AbortError') {
        console.error('[ShortDraftPanel] 短篇生成失败:', err);
        message.error('生成短篇失败，请稍后重试');
      } else {
        message.info('已停止生成，已完成的分节已自动保存');
      }
    } finally {
      abortRef.current = null;
      setGenerating(false);
      setRewritingSec(null);
      setProgress(null);
    }
  };

  const handleStop = () => {
    abortRef.current?.abort();
  };

  const handleSectionEdit = (secIndex: number, nextContent: string) => {
    const next = sections.map((s) =>
      s.index === secIndex ? { ...s, content: nextContent, words: countNetWords(nextContent) } : s,
    );
    setSections(next);
    persistDraft(next, false);
  };

  const handleLeadEdit = (nextLead: string) => {
    const trimmed = nextLead.slice(0, 300);
    autoSave.schedule({
      blueprint: { lead: trimmed, intro: trimmed },
      stage_contents: {
        intro: { ...project.stage_contents.intro, draft: trimmed },
      },
    });
  };

  const isCompleteDraft = sections.length >= expectedTotal && sections.every((s) => countNetWords(s.content) > 0);
  const handleCopyAll = () => {
    const txt = buildExportPlainText(title, lead, sections);
    navigator.clipboard
      .writeText(txt)
      .then(() => message.success(isCompleteDraft ? `已复制完整短篇（约 ${totalWords} 字）` : `已复制已成稿部分（${sections.length}/${expectedTotal} 节，约 ${totalWords} 字）`))
      .catch(() => message.warning('复制失败，请手动选中复制'));
  };

  const handleExport = async (ext: 'txt' | 'md') => {
    const safeName = (title || '短篇成稿').replace(/[\\/:*?"<>|]/g, '_').slice(0, 36);
    const content = ext === 'txt'
      ? buildExportPlainText(title, lead, sections)
      : buildExportMarkdown(title, lead, sections);
    const res = await saveMarkdownFile(`${safeName}.${ext}`, content);
    if (res.canceled) return;
    if (res.ok) {
      message.success(res.savedPath ? `已导出到 ${res.savedPath}` : `已导出 ${safeName}.${ext}`);
    } else {
      message.warning('导出失败，请稍后重试');
    }
  };

  const nextMissingSection = useMemo(() => {
    const have = new Set(sections.map((s) => s.index));
    for (let i = 1; i <= expectedTotal; i++) {
      if (!have.has(i)) return i;
    }
    return null;
  }, [sections, expectedTotal]);

  const busy = generating || rewritingSec !== null;

  return (
    <div
      style={{
        borderRadius: 12,
        border: '1px solid var(--ds-border)',
        background: 'var(--ds-surface)',
        padding: 16,
        display: 'flex',
        flexDirection: 'column',
        gap: 14,
      }}
    >
      {/* 顶部控制栏 */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <span style={{ fontSize: 15, fontWeight: 700, color: 'var(--ds-text-primary)' }}>
            完整短篇成稿
          </span>
          <Tag color="blue" style={{ margin: 0 }}>
            {shortWordTierLabel(wordTier)} · 目标 {targetWords} 字 · 共 {expectedTotal} 节
          </Tag>
          <Tag color={sections.length >= expectedTotal ? 'green' : 'default'} style={{ margin: 0 }}>
            已成稿 {sections.length}/{expectedTotal} 节 · 约 {totalWords} 字
          </Tag>
        </div>

        <Space size={8} wrap>
          {busy ? (
            <Button danger size="small" icon={<StopOutlined />} onClick={handleStop}>
              停止生成
            </Button>
          ) : (
            <>
              {sections.length === 0 ? (
                <Button
                  type="primary"
                  icon={<RocketOutlined />}
                  disabled={gateBlocked}
                  title={gateBlocked ? `检查没过：${gateReasons.map((r) => r.message).join('；')}` : undefined}
                  onClick={() => void runStream({ startSection: 1 })}
                >
                  一键生成完整短篇{gateBlocked ? `（${gateReasons.length} 项检查没过）` : ''}
                </Button>
              ) : nextMissingSection !== null ? (
                <Button
                  type="primary"
                  icon={<RocketOutlined />}
                  disabled={gateBlocked}
                  onClick={() => void runStream({ startSection: nextMissingSection })}
                >
                  继续生成第 {nextMissingSection}~{expectedTotal} 节
                </Button>
              ) : null}
              {sections.length > 0 && (
                <Button
                  size="small"
                  icon={<ReloadOutlined />}
                  disabled={gateBlocked}
                  onClick={() =>
                    modal.confirm({
                      title: '重新生成全文？',
                      content: `现有 ${sections.length} 节成稿将被新生成内容逐节覆盖（手动改过的也会被盖掉）。`,
                      okText: '重新生成',
                      cancelText: '取消',
                      onOk: () => void runStream({ startSection: 1 }),
                    })
                  }
                >
                  重新生成全文
                </Button>
              )}
            </>
          )}
          <Segmented
            size="small"
            value={viewMode}
            onChange={(v) => setViewMode(v as 'edit' | 'read')}
            options={[
              { label: '编辑模式', value: 'edit', icon: <EditOutlined /> },
              { label: '阅读模式', value: 'read', icon: <EyeOutlined /> },
            ]}
          />
          <Button
            size="small"
            icon={<CopyOutlined />}
            disabled={sections.length === 0}
            onClick={handleCopyAll}
          >
            {isCompleteDraft ? '复制全文' : '复制已成稿部分'}
          </Button>
          <Button
            size="small"
            icon={<DownloadOutlined />}
            disabled={sections.length === 0}
            onClick={() => void handleExport('txt')}
          >
            导出 TXT
          </Button>
          <Button
            size="small"
            icon={<DownloadOutlined />}
            disabled={sections.length === 0}
            onClick={() => void handleExport('md')}
          >
            导出 MD
          </Button>
        </Space>
      </div>

      <Text type="secondary" style={{ fontSize: 12 }}>
        按知乎盐选 / 番茄爆款短篇标准直接成稿（导语 + 纯数字分节 1/2/3…，无需转入长篇正式作品）。生成后可随时手动修改任意段落或让 AI 重写单节，修改自动保存。
      </Text>
      {gateBlocked && (
        <Alert
          type="error"
          showIcon
          style={{ borderRadius: 10 }}
          message={`检查没过（${gateReasons.length} 项），不能生成完整成稿`}
          description={
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              {gateReasons.map((r, i) => (
                <span key={i}>
                  ✕ {r.module}：{r.message}{' '}
                  <Button size="small" type="link" style={{ padding: 0, height: 'auto' }} onClick={() => onGotoStage?.(uiStageForIssue(r), r.anchor)}>
                    直达修改
                  </Button>
                </span>
              ))}
            </div>
          }
        />
      )}
      {sections.length > expectedTotal && (
        <Alert
          type="warning"
          showIcon
          style={{ borderRadius: 10 }}
          message={`现有 ${sections.length} 节超过当前分节数 ${expectedTotal} 节（改过分节设置）`}
          description={
            <Button
              size="small"
              onClick={() => {
                const trimmed = sections.filter((sec) => sec.index <= expectedTotal);
                setSections(trimmed);
                persistDraft(trimmed, true);
              }}
            >
              裁掉超出部分（保留前 {expectedTotal} 节）
            </Button>
          }
        />
      )}

      {progress && (
        <div>
          <Text type="secondary" style={{ fontSize: 12 }}>
            {progress.message}
          </Text>
          {progress.percent !== null && <Progress percent={progress.percent} size="small" style={{ marginTop: 4 }} />}
        </div>
      )}

      {/* 成稿展示与在线修改区 */}
      {sections.length === 0 && !busy ? (
        <div
          style={{
            padding: '36px 20px',
            textAlign: 'center',
            borderRadius: 10,
            background: 'var(--ds-canvas)',
            border: '1px dashed var(--ds-border)',
            color: 'var(--ds-text-secondary)',
            fontSize: 13,
          }}
        >
          点击上方「一键生成完整短篇」，系统将基于你的标题、导语、人设冲突与节拍大纲，顺序生成全部 {expectedTotal} 节完整正文。
        </div>
      ) : viewMode === 'read' ? (
        <div
          style={{
            maxWidth: 720,
            margin: '0 auto',
            width: '100%',
            padding: '20px 24px',
            borderRadius: 10,
            background: 'var(--ds-canvas)',
            border: '1px solid var(--ds-border)',
            lineHeight: 1.9,
            fontSize: 14.5,
            color: 'var(--ds-text-primary)',
            whiteSpace: 'pre-wrap',
          }}
        >
          {title && (
            <div style={{ fontSize: 20, fontWeight: 700, marginBottom: 14 }}>{title}</div>
          )}
          {lead && (
            <div
              style={{
                padding: '12px 14px',
                borderRadius: 8,
                background: 'var(--ds-surface)',
                borderLeft: '3px solid var(--ds-accent)',
                marginBottom: 20,
                fontSize: 14,
              }}
            >
              {lead}
            </div>
          )}
          {sections.map((sec) => (
            <div key={sec.index} style={{ marginBottom: 22 }}>
              <div style={{ fontSize: 16, fontWeight: 700, marginBottom: 8, color: 'var(--ds-accent)' }}>
                {sec.index}
              </div>
              <div>{sec.content}</div>
            </div>
          ))}
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div style={{ padding: 12, borderRadius: 10, background: 'var(--ds-canvas)', border: '1px solid var(--ds-border)' }}>
            <div style={{ fontSize: 12.5, fontWeight: 600, marginBottom: 6, color: 'var(--ds-text-primary)' }}>短篇标题（可直接修改）</div>
            <Input
              value={bp.title || ''}
              maxLength={25}
              onChange={(e) => autoSave.schedule({ blueprint: { title: e.target.value } })}
              placeholder="短篇标题（≤25 字）"
            />
          </div>
          {/* 开篇导语（可直接修改） */}
          <div
            style={{
              padding: 12,
              borderRadius: 10,
              background: 'var(--ds-canvas)',
              border: '1px solid var(--ds-border)',
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6 }}>
              <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                开篇导语（位于第 1 节前，无编号）
              </span>
              <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                {countNetWords(lead)} / 300 字
              </span>
            </div>
            <Input.TextArea
              value={lead}
              onChange={(e) => handleLeadEdit(e.target.value)}
              autoSize={{ minRows: 3, maxRows: 8 }}
              style={{ fontSize: 13.5, lineHeight: 1.8 }}
            />
          </div>

          {/* 纯数字分节逐节编辑 + 单节 AI 重写 */}
          {sections.map((sec) => (
            <div
              key={sec.index}
              style={{
                padding: 12,
                borderRadius: 10,
                background: 'var(--ds-canvas)',
                border: '1px solid var(--ds-border)',
                display: 'flex',
                flexDirection: 'column',
                gap: 8,
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <Tag color="blue" style={{ margin: 0, fontWeight: 700 }}>
                    {sec.index}
                  </Tag>
                  <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                    {sec.beat || `第 ${sec.index} 节`}
                  </span>
                  <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                    {countNetWords(sec.content)} 字
                  </span>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <Input
                    size="small"
                    placeholder="可选：本节修改要求（如加强冲突/加反转）"
                    value={rewriteNotes[sec.index] || ''}
                    onChange={(e) => {
                      const nextNotes = { ...rewriteNotes, [sec.index]: e.target.value };
                      setRewriteNotes(nextNotes);
                      autoSave.schedule({
                        ai_content: {
                          short_draft: {
                            ...(savedDraft ?? { title, lead, word_count_tier: wordTier, sections, total_words: totalWords, updated_at: new Date().toISOString() }),
                            rewrite_notes: Object.fromEntries(Object.entries(nextNotes).map(([k, v]) => [String(k), v])),
                          },
                        },
                      });
                    }}
                    style={{ width: 240 }}
                  />
                  <Button
                    size="small"
                    icon={<ThunderboltOutlined />}
                    loading={rewritingSec === sec.index}
                    disabled={gateBlocked || (busy && rewritingSec !== sec.index)}
                    onClick={() =>
                      void runStream({
                        onlySection: sec.index,
                        instruction: rewriteNotes[sec.index] || '',
                      })
                    }
                  >
                    AI 重写本节
                  </Button>
                </div>
              </div>
              <Input.TextArea
                value={sec.content}
                onChange={(e) => handleSectionEdit(sec.index, e.target.value)}
                autoSize={{ minRows: 6, maxRows: 24 }}
                style={{ fontSize: 13.5, lineHeight: 1.85 }}
              />
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

export default ShortDraftPanel;
