/**
 * 全局技能设置面板（不跳页）。
 *
 * 所有功能按钮只 dispatch `skill-panel-open`，由 MainLayout 的 Host 统一打开。
 * 面板按视口居中；全局 AI 侧栏打开时，面板只占剩余区域，绝不遮住 AI。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Button, Empty, Input, Tag, Tooltip, Typography, message } from 'antd';
import {
  CheckOutlined,
  CloseOutlined,
  HistoryOutlined,
  ReloadOutlined,
  RobotOutlined,
  SaveOutlined,
} from '@ant-design/icons';
import { skillApi, type BackendSkill, type BuiltinSkillDetail, type BuiltinSkillEdit } from '@/api/skill';
import { useGlobalAIAssistantStore, computeEffectivePanelWidth } from '@/stores/useGlobalAIAssistantStore';
import { DS_Z } from '@/design-system/tokens/layers';
import { SKILL_PANEL_OPEN_EVENT, type SkillPanelOpenDetail } from './skillPanelEvents';
import {
  SKILL_MODIFIED_HINT,
  SKILL_MODIFIED_TAG,
  SKILL_PANEL_DETAIL_ERROR,
  SKILL_PANEL_ERROR,
  SKILL_PANEL_RESTORE_ERROR,
  SKILL_PANEL_SAVE_ERROR,
  SKILL_PANEL_WHEN_LABEL,
  SKILL_RESTORE_OK,
  SKILL_SAVE_OK,
  SKILL_SETTINGS,
  SKILL_SOURCE_LABEL_BUILTIN,
  SKILL_SOURCE_LABEL_LEARNED,
  SKILL_SOURCE_LABEL_MINE,
} from '@/design-system/copy/plainCopy';
import SkillVersionHistoryPanel from './SkillVersionHistoryPanel';
import SkillCatalogList from './SkillCatalogList';
import { buildSkillCards, findCardBySkillId } from './skillCatalog';

const { Text, Title } = Typography;

function useViewportWidth(): number {
  const [w, setW] = useState(() => (typeof window === 'undefined' ? 1440 : window.innerWidth));
  useEffect(() => {
    const onResize = () => setW(window.innerWidth);
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);
  return w;
}

function unwrap<T>(res: any): T | null {
  const d = res?.data ?? res;
  return (d ?? null) as T | null;
}

export default function SkillSettingPanelHost() {
  const viewportWidth = useViewportWidth();
  const { isOpen: aiOpen, panelWidth: aiPanelWidth, embeddedOpen } = useGlobalAIAssistantStore();
  const [open, setOpen] = useState(false);
  const [skillIds, setSkillIds] = useState<string[] | undefined>(undefined);
  const [activeId, setActiveId] = useState<string>('');
  const [panelTitle, setPanelTitle] = useState(SKILL_SETTINGS);
  /** 本页相关的技能（决定默认选中哪一项） */
  const [skills, setSkills] = useState<BackendSkill[]>([]);
  /** 全部技能（「查看全部」才摊开；小白默认看不到这一屏） */
  const [allSkills, setAllSkills] = useState<BackendSkill[]>([]);
  const [loading, setLoading] = useState(false);
  /** 列表读取失败：与"这里没有技能"是两件事，不许混成一句 */
  const [listError, setListError] = useState<string | null>(null);
  const [detail, setDetail] = useState<BuiltinSkillDetail | null>(null);
  const [content, setContent] = useState('');
  const [history, setHistory] = useState<BuiltinSkillEdit[]>([]);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [showDiffId, setShowDiffId] = useState<number | null>(null);
  const editorRef = useRef<any>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  const aiWidth = useMemo(() => {
    if (!(aiOpen || embeddedOpen)) return 0;
    return computeEffectivePanelWidth(aiPanelWidth || 800, 0, viewportWidth);
  }, [aiOpen, embeddedOpen, aiPanelWidth, viewportWidth]);

  /** 面板只用 AI 助手左侧那一块，绝不盖住 AI 助手（用户 2026-10-30：面板把 AI 助手挡住了） */
  const availableWidth = Math.max(320, viewportWidth - aiWidth);
  /** 窄屏退化成贴着左边的抽屉（依旧是同一套面板，不另开入口） */
  const narrow = availableWidth < 720;
  const panelWidth = narrow
    ? Math.max(300, availableWidth - 16)
    : Math.min(900, Math.max(340, availableWidth - 32));
  const panelLeft = narrow ? 8 : Math.max(8, Math.round((availableWidth - panelWidth) / 2));

  const loadDetail = useCallback(async (id: string) => {
    if (!id) return;
    setActiveId(id);
    setDetail(null);
    setHistory([]);
    setShowDiffId(null);
    try {
      const res = await skillApi.builtinDetail(id);
      const d = unwrap<BuiltinSkillDetail>(res);
      if (d && (d as any).content !== undefined) {
        setDetail(d);
        let initialContent = d.content || '';
        let hasDraft = false;
        try {
          const draft = typeof window !== 'undefined' ? sessionStorage.getItem(`skill_draft_${id}`) : null;
          if (draft !== null && draft !== initialContent) {
            initialContent = draft;
            hasDraft = true;
          }
        } catch (err) {
          console.warn('[SkillSettingPanelHost] 读取草稿缓存失败:', err);
        }
        setContent(initialContent);
        setDirty(hasDraft);
        const h = await skillApi.builtinHistory(id);
        setHistory(unwrap<{ items: BuiltinSkillEdit[] }>(h)?.items || []);
      } else {
        setDetail(null);
        setContent('');
      }
    } catch {
      message.error(SKILL_PANEL_DETAIL_ERROR);
    }
  }, []);

  const loadSkills = useCallback(async (ids?: string[], focusId?: string) => {
    setLoading(true);
    setListError(null);
    try {
      const res = await skillApi.list();
      const all = unwrap<{ skills: BackendSkill[] }>(res)?.skills || [];
      const filtered = ids && ids.length > 0
        ? ids.map((id) => all.find((s) => s.id === id)).filter(Boolean) as BackendSkill[]
        : all;
      setAllSkills(all);
      setSkills(filtered);
      const next = focusId || filtered[0]?.id || '';
      if (next) void loadDetail(next);
    } catch {
      setAllSkills([]);
      setSkills([]);
      setListError(SKILL_PANEL_ERROR);
    } finally {
      setLoading(false);
    }
  }, [loadDetail]);

  useEffect(() => {
    const handler = (e: Event) => {
      const detail = (e as CustomEvent<SkillPanelOpenDetail>).detail || {};
      const ids = detail.skillIds?.length ? detail.skillIds : (detail.skillId ? [detail.skillId] : undefined);
      setSkillIds(ids);
      setPanelTitle(detail.title || SKILL_SETTINGS);
      setOpen(true);
      void loadSkills(ids, detail.skillId);
    };
    window.addEventListener(SKILL_PANEL_OPEN_EVENT, handler);
    return () => window.removeEventListener(SKILL_PANEL_OPEN_EVENT, handler);
  }, [loadSkills]);

  const handleRequestClose = useCallback(() => {
    if (dirty) {
      if (typeof window !== 'undefined' && !window.confirm('当前技能有未保存的修改，关闭后将保留草稿但不会生效，确定关闭吗？')) {
        return;
      }
    }
    setOpen(false);
  }, [dirty]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') handleRequestClose();
    };
    window.addEventListener('keydown', onKey);
    /* 点面板外的空白关掉；点到 AI 助手那一列不算"点外面"——面板开着也要能继续跟 AI 对话 */
    const onDown = (e: MouseEvent) => {
      const target = e.target as HTMLElement | null;
      if (!target) return;
      if (panelRef.current?.contains(target)) return;
      if (target.closest('[data-ai-assistant-shell]')) return;
      handleRequestClose();
    };
    document.addEventListener('mousedown', onDown, true);
    return () => {
      window.removeEventListener('keydown', onKey);
      document.removeEventListener('mousedown', onDown, true);
    };
  }, [open, handleRequestClose]);

  useEffect(() => {
    if (!dirty) return;
    const handleBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', handleBeforeUnload);
    return () => window.removeEventListener('beforeunload', handleBeforeUnload);
  }, [dirty]);

  /** 全部技能 > 本页相关：P0-1 过滤掉底层 system 规则（除非当前业务页显式指定），只展示面向作者的创作技能卡片 */
  const rawPool = allSkills.length > 0 ? allSkills : skills;
  const pageIdSet = useMemo(() => new Set(skillIds || []), [skillIds]);
  const pool = useMemo(
    () => rawPool.filter((s) => s.tier !== 'system' || pageIdSet.has(s.id)),
    [rawPool, pageIdSet],
  );
  const activeSkill = pool.find((s) => s.id === activeId) || null;
  /** T-337：任何技能都能改正文（内置改出来存覆盖层，原版保留）；自动学习的只读 */
  const canEdit = !!detail?.editable;
  const isBuiltinSkill = (detail?.kind ?? (activeSkill?.type === 'builtin' ? 'builtin' : 'mine')) === 'builtin';
  const modified = Boolean(detail?.modified);

  /** 人话卡片：分组 + 一句话作用 + 什么时候用（文案在 plainCopy） */
  const catalogCards = useMemo(() => buildSkillCards(pool), [pool]);
  const activeCard = useMemo(() => findCardBySkillId(catalogCards, activeId), [catalogCards, activeId]);
  /** 本页相关 = 入口带过来的 id 组；没有就交给组件按前几条兜底 */
  const pageIds = skillIds && skillIds.length > 0 ? skillIds : undefined;

  const handleSave = async () => {
    if (!activeId || !content.trim()) return;
    setSaving(true);
    try {
      const res = await skillApi.saveBuiltin(activeId, content, 'settings_panel');
      const code = (res as any)?.code ?? (res as any)?.data?.code;
      if (code !== undefined && code !== 0) {
        const msg = (res as any)?.message || '';
        throw new Error(msg.includes('保存被拦截') || msg.includes('只读保护') ? msg : SKILL_PANEL_SAVE_ERROR);
      }
      message.success(SKILL_SAVE_OK);
      setDirty(false);
      try {
        if (typeof window !== 'undefined') sessionStorage.removeItem(`skill_draft_${activeId}`);
      } catch (err) {
        console.warn('[SkillSettingPanelHost] sessionStorage cleanup failed:', err);
      }
      await loadDetail(activeId);
    } catch (err: unknown) {
      const msg = err instanceof Error && (err.message.includes('保存被拦截') || err.message.includes('只读保护'))
        ? err.message
        : SKILL_PANEL_SAVE_ERROR;
      message.error(msg);
    } finally {
      setSaving(false);
    }
  };

  const handleRestore = async () => {
    if (!activeId) return;
    setSaving(true);
    try {
      const res = await skillApi.restoreBuiltin(activeId);
      const code = (res as any)?.code ?? (res as any)?.data?.code;
      if (code !== undefined && code !== 0) throw new Error((res as any)?.message || '恢复失败');
      message.success(SKILL_RESTORE_OK);
      setDirty(false);
      try {
        if (typeof window !== 'undefined') sessionStorage.removeItem(`skill_draft_${activeId}`);
      } catch (err) {
        console.warn('[SkillSettingPanelHost] sessionStorage cleanup failed:', err);
      }
      await loadDetail(activeId);
    } catch {
      message.error(SKILL_PANEL_RESTORE_ERROR);
    } finally {
      setSaving(false);
    }
  };

  if (!open) return null;

  return (
    <div
      data-skill-panel="host"
      data-skill-panel-layer="1"
      style={{
        /* 不铺整屏遮罩：容器只占 AI 助手左侧那一列，且整列 pointer-events:none，
           于是面板外的点击照常落到下面的页面上；面板本体单独 pointer-events:auto。 */
        position: 'fixed', left: 0, top: 0, bottom: 0,
        width: availableWidth, zIndex: DS_Z.panel,
        pointerEvents: 'none', background: 'transparent',
      }}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-label={panelTitle}
        data-skill-panel-dialog="1"
        style={{
          position: 'absolute', left: panelLeft,
          ...(narrow
            ? { top: 0, bottom: 0 }
            : { top: '50%', transform: 'translateY(-50%)', maxHeight: 'min(88vh, 920px)' }),
          width: panelWidth,
          display: 'flex', flexDirection: 'column',
          pointerEvents: 'auto',
          background: 'var(--ds-surface)', color: 'var(--ds-text-primary)',
          border: '1px solid var(--ds-border)',
          borderRadius: narrow ? 0 : 14, boxShadow: 'var(--ds-shadow-modal)',
          overflow: 'hidden',
        }}
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '12px 16px', borderBottom: '1px solid var(--ds-border-subtle)' }}>
          <RobotOutlined style={{ color: 'var(--ds-accent)' }} />
          <div style={{ display: 'flex', flexDirection: 'column', lineHeight: 1.3 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Title level={5} style={{ margin: 0, fontSize: 15 }}>{panelTitle}</Title>
              {dirty && (
                <Tag color="warning" data-testid="skill-unsaved-badge" style={{ margin: 0, fontSize: 11, padding: '0 4px', lineHeight: '18px' }}>
                  有未保存草稿
                </Tag>
              )}
            </div>
            <Text type="secondary" style={{ fontSize: 10 }}>
              改完保存就生效 · 改过什么都有记录
            </Text>
          </div>
          <div style={{ flex: 1 }} />
          <Tooltip title="重新加载">
            <Button size="small" type="text" icon={<ReloadOutlined />} onClick={() => loadSkills(skillIds, activeId)} />
          </Tooltip>
          <Button size="small" type="text" icon={<CloseOutlined />} onClick={handleRequestClose} />
        </div>

        <div style={{ display: 'flex', flex: 1, minHeight: 0 }}>
          <div style={{
            width: panelWidth < 560 ? 208 : panelWidth < 760 ? 264 : 320,
            borderRight: '1px solid var(--ds-border)',
            overflowY: 'auto', padding: 10,
          }}>
            <SkillCatalogList
              cards={catalogCards}
              pageIds={pageIds}
              activeId={activeId}
              loading={loading}
              error={listError}
              onRetry={() => void loadSkills(skillIds, activeId)}
              onSelect={(id) => {
                if (dirty && !window.confirm('当前修改未保存，确定切换？')) return;
                void loadDetail(id);
              }}
            />
          </div>

          <div style={{ flex: 1, minWidth: 0, padding: 14, overflowY: 'auto' }}>
            {!activeSkill ? (
              <Empty description="选择左侧技能" image={Empty.PRESENTED_IMAGE_SIMPLE} />
            ) : (
              <>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <Text strong style={{ fontSize: 13 }}>
                    {activeCard?.plainName || activeSkill.display_name || activeSkill.name || activeSkill.id}
                  </Text>
                  <Tag color="blue">
                    {detail?.kind === 'builtin' || (!detail?.kind && activeSkill?.type === 'builtin')
                      ? SKILL_SOURCE_LABEL_BUILTIN
                      : detail?.kind === 'learned' || activeSkill?.type === 'gepa'
                        ? SKILL_SOURCE_LABEL_LEARNED
                        : SKILL_SOURCE_LABEL_MINE}
                  </Tag>
                  {modified && <Tag color="gold">{SKILL_MODIFIED_TAG}</Tag>}
                  <Tag color={canEdit ? 'green' : 'default'}>{canEdit ? '可编辑' : '只读'}</Tag>
                  <div style={{ flex: 1 }} />
                  <Text type="secondary" style={{ fontSize: 11 }}>{content.length} 字</Text>
                </div>
                <Text type="secondary" style={{ display: 'block', fontSize: 11.5, marginTop: 2 }}>
                  {activeSkill.display_name || activeSkill.name || activeSkill.id}
                  {modified && isBuiltinSkill ? ` · ${SKILL_MODIFIED_HINT}` : ''}
                </Text>
                <Text style={{ display: 'block', fontSize: 11.5, marginTop: 6, lineHeight: 1.55 }}>
                  {activeCard?.purpose || '—'}
                </Text>
                <Text type="secondary" style={{ display: 'block', fontSize: 11 }}>
                  {SKILL_PANEL_WHEN_LABEL}：{activeCard?.trigger || '—'}
                </Text>
                <details style={{ marginTop: 8 }}>
                  <summary style={{ fontSize: 11, cursor: 'pointer', opacity: 0.7 }}>高级信息</summary>
                  <div style={{
                    display: 'grid', gridTemplateColumns: '72px 1fr', gap: '4px 10px',
                    marginTop: 6, padding: '8px 10px', borderRadius: 8,
                    background: 'var(--ds-canvas-secondary)', fontSize: 11,
                  }}>
                    <Text type="secondary">原名</Text>
                    <Text>{activeSkill.display_name || activeSkill.name || activeSkill.id}</Text>
                    <Text type="secondary">技能文件</Text>
                    <Text style={{ wordBreak: 'break-all', fontSize: 10 }}>{detail?.path || activeSkill.path || '—'}</Text>
                    <Text type="secondary">修改记录</Text>
                    <Text>{history.length} 条{modified ? ' · 已改为你的版本' : ''}</Text>
                  </div>
                </details>

                {canEdit && Array.isArray(detail?.contract_fields) && detail.contract_fields.length > 0 && (
                  <div
                    style={{
                      marginTop: 8,
                      padding: '6px 10px',
                      borderRadius: 6,
                      background: 'var(--ds-canvas-secondary)',
                      border: '1px solid var(--ds-border)',
                      fontSize: 11,
                      lineHeight: 1.5,
                    }}
                  >
                    <Text type="warning" strong>格式保护提示：</Text>
                    <Text type="secondary">
                      本项包含结构化输出字段（{detail.contract_fields.slice(0, 5).join('、')}
                      {detail.contract_fields.length > 5 ? ' 等' : ''}），请保留字段名不变，仅修改分析角度与写作要求。
                    </Text>
                  </div>
                )}

                <Input.TextArea
                  ref={editorRef}
                  data-testid="skill-content-editor"
                  value={content}
                  onChange={(e) => {
                    const val = e.target.value;
                    setContent(val);
                    setDirty(true);
                    try {
                      if (typeof window !== 'undefined' && activeId) {
                        sessionStorage.setItem(`skill_draft_${activeId}`, val);
                      }
                    } catch (err) {
                      console.warn('[SkillSettingPanelHost] sessionStorage draft save failed:', err);
                    }
                  }}
                  autoSize={{ minRows: 12, maxRows: 22 }}
                  disabled={!canEdit}
                  style={{ marginTop: 10, fontFamily: 'var(--ds-font-mono, monospace)', fontSize: 12, lineHeight: 1.65 }}
                />

                <div style={{ display: 'flex', gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
                  <Button type="primary" size="small" icon={<SaveOutlined />} loading={saving} disabled={!canEdit || !dirty} onClick={handleSave}>
                    保存并留痕
                  </Button>
                  <Button size="small" icon={<CheckOutlined />} onClick={() => {
                    setDirty(false);
                    try {
                      if (typeof window !== 'undefined' && activeId) {
                        sessionStorage.removeItem(`skill_draft_${activeId}`);
                      }
                    } catch (err) {
                      console.warn('[SkillSettingPanelHost] sessionStorage draft cleanup failed:', err);
                    }
                    setContent(detail?.content || '');
                  }} disabled={!dirty}>
                    放弃修改
                  </Button>
                  {isBuiltinSkill && (
                    <Button size="small" icon={<ReloadOutlined />} loading={saving} disabled={!canEdit || !modified} onClick={handleRestore}>
                      恢复默认
                    </Button>
                  )}
                  <div style={{ flex: 1 }} />
                  <Text type="secondary" style={{ fontSize: 10 }}>
                    也可让全局 AI 修改；保存后会自动打开本面板确认
                  </Text>
                </div>

                <div style={{ marginTop: 14, borderTop: '1px solid var(--ds-border-subtle)', paddingTop: 10 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 6 }}>
                    <HistoryOutlined />
                    <Text strong style={{ fontSize: 12 }}>修改记录</Text>
                    <Text type="secondary" style={{ fontSize: 11 }}>{history.length} 条</Text>
                  </div>
                  {history.length === 0 ? (
                    <Text type="secondary" style={{ fontSize: 11 }}>暂无修改记录</Text>
                  ) : history.slice(0, 8).map((h) => (
                    <div key={h.id} style={{ padding: '6px 0', borderBottom: '1px dashed var(--ds-border-subtle)' }}>
                      <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                        <Tag style={{ margin: 0 }}>{h.action}</Tag>
                        <Text style={{ fontSize: 11 }}>{h.actor || '未知'}</Text>
                        <Text type="secondary" style={{ fontSize: 10 }}>{h.created_at}</Text>
                        <Text type="secondary" style={{ fontSize: 10 }}>{h.before_len}→{h.after_len} 字</Text>
                        {!!h.diff && (
                          <Button size="small" type="link" style={{ fontSize: 10, height: 18, padding: 0 }}
                            onClick={() => setShowDiffId(showDiffId === h.id ? null : h.id)}>
                            {showDiffId === h.id ? '收起' : '查看 diff'}
                          </Button>
                        )}
                      </div>
                      {showDiffId === h.id && (
                        <pre style={{ margin: '6px 0 0', maxHeight: 180, overflow: 'auto', fontSize: 10, background: 'var(--ds-canvas-secondary)', padding: 8, borderRadius: 6 }}>
                          {h.diff}
                        </pre>
                      )}
                    </div>
                  ))}
                </div>

                {activeSkill.type === 'builtin' && (
                  <SkillVersionHistoryPanel
                    skillId={activeId}
                    onRolledBack={() => void loadDetail(activeId)}
                  />
                )}
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
