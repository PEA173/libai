/**
 * 技能管理 Pro（2026-10-23 重构）
 *
 * 设计口径（用户拍板）：
 * - 技能真源 = 软件根目录 skills/（内置 <id>/SKILL.md + 自定义 <name>.md + 学习 _learned/*.md）
 * - 内置技能纳入本页；仅当「全局 AI = 完全权限」时允许改正文，改动留痕（修改记录）
 * - 内置技能支持「恢复默认」（首次编辑前的快照）
 * - 默认视图 = 行列表（密度高、百余条不臃肿），可切卡片
 */
import { searchMatch } from '@/utils/pinyinSearch';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  Alert, App, Button, Card, Empty, Form, Input, List, Modal, Segmented,
  Select, Space, Spin, Switch, Tag, Tooltip, Typography,
} from 'antd';
import { InlineSplitPanel } from '@/components/layout/InlineSplitPanel';
import { panelWidth } from '@/design-system/layout/panelBounds';
import {
  DeleteOutlined, EditOutlined, ExportOutlined, EyeOutlined,
  FolderOpenOutlined, HistoryOutlined, ImportOutlined, PlusOutlined, ReloadOutlined,
  CheckOutlined, RollbackOutlined, SearchOutlined, StopOutlined, ThunderboltOutlined,
} from '@ant-design/icons';
import {
  skillApi, type ArchivedSkill, type BackendSkill, type BuiltinSkillEdit,
  type SkillStorageInfo, type SkillUsageEntry,
} from '@/api/skill';
import {
  SKILL_ACTION_DELETE, SKILL_ACTION_DISABLE, SKILL_ACTION_DISCARD, SKILL_ACTION_EDIT_BODY,
  SKILL_ACTION_ENABLE, SKILL_ACTION_RESTORE_DEFAULT, SKILL_ACTION_SAVE_BODY,
  SKILL_ARCHIVED_HINT, SKILL_ARCHIVED_SECTION,
  SKILL_BUILTIN_UNDELETABLE, SKILL_DELETE_CONFIRM_BODY, SKILL_DELETE_CONFIRM_OK, SKILL_DELETE_OK,
  SKILL_DISABLE_CONFIRM_BODY, SKILL_DISABLE_CONFIRM_TITLE, SKILL_DISABLE_OK, SKILL_ENABLE_OK,
  SKILL_MODIFIED_HINT, SKILL_MODIFIED_TAG, SKILL_ORIGINAL_KEPT_HINT,
  SKILL_PANEL_DETAIL_ERROR, SKILL_PANEL_RESTORE_ERROR, SKILL_PANEL_SAVE_ERROR, SKILL_RESTORE_OK,
  SKILL_SAVE_OK, SKILL_SOURCE_LABEL_BUILTIN, SKILL_SOURCE_LABEL_LEARNED,
  SKILL_SOURCE_LABEL_MINE, skillDeleteConfirmTitle,
} from '@/design-system/copy/plainCopy';
import { usePageCapability } from '../../hooks/usePageCapability';
import SkillVersionHistoryPanel from '../../components/skill/SkillVersionHistoryPanel';

const { Text, Paragraph } = Typography;
const { TextArea } = Input;

type SourceKey = 'all' | 'builtin' | 'curator' | 'gepa';

/**
 * 来源标签（T-337：只认「内置 / 我的 / 自动学习」三档）。
 * 内置技能不能删除，只能停用——标签要让人一眼看出这不是自己的东西。
 */
const SOURCE_META: Record<string, { label: string; color: string }> = {
  builtin: { label: SKILL_SOURCE_LABEL_BUILTIN, color: 'blue' },
  curator: { label: SKILL_SOURCE_LABEL_MINE, color: 'purple' },
  gepa: { label: SKILL_SOURCE_LABEL_LEARNED, color: 'green' },
};

function sourceMeta(type: string) {
  return SOURCE_META[type] ?? { label: SKILL_SOURCE_LABEL_MINE, color: 'default' };
}

/**
 * 系统提示词的真实使用场景：只登记能从调用点证实的项目，其余在抽屉里只显示描述。
 * 这里写「什么时候用 / 开始前往哪读什么 / 写完后记什么 / 哪些不能改」，不写施工说明。
 */
const SYSTEM_SKILL_USAGE: Record<string, { when: string; reads: string; writes: string; fixed: string }> = {
  humanizer_de_ai_audit: {
    when: '正文去 AI 味审计时',
    reads: '当前章节正文与本次创作策略',
    writes: '审计结论与改写建议，不直接改正文',
    fixed: '输出字段与痕迹模式库',
  },
  plot_detail_planner: {
    when: '把章节梗概细化为剧情大纲时',
    reads: '章节上下文、全书大纲与上章结尾',
    writes: '剧情大纲草案，采纳后才进正式设定',
    fixed: '四段节奏与章末钩子要求',
  },
  review_chief_editor: {
    when: '多位审读编辑给出结论后做终审',
    reads: '各审读结果',
    writes: '终审报告里的必改与建议改项',
    fixed: '必改 / 建议改的字段结构',
  },
  review_de_ai: {
    when: '去 AI 味与毒点专项质检时',
    reads: '当前章节正文',
    writes: '质检结论与可引用的原文证据',
    fixed: '毒点分类与输出字段',
  },
  ai_optimize_editor: {
    when: '按指定维度优化已有文本时',
    reads: '待优化文本与本次维度',
    writes: '优化后文本与简要改动理由',
    fixed: '原文事实与维度占位符',
  },
  narrative_chapter_evaluator: {
    when: '新章节生成后做章末语义评估',
    reads: '章节阶段、字数、重复率与正文节选',
    writes: '七项评估结论',
    fixed: '评估字段名与布尔取值',
  },
};

/** 内置技能不能删除：唯一的收起方式是「停用」（可恢复） */
function isBuiltinSkill(s: { type?: string; origin?: string } | null | undefined): boolean {
  if (!s) return false;
  return s.type === 'builtin' || s.origin === 'builtin';
}

function fmtBytes(n: number): string {
  if (!n) return '0 B';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

export default function SkillManagerPro() {
  usePageCapability('/ai/skills', 'SkillManager', 'ai-tools', [
    { id: 'skills.list', description: '列出所有技能', type: 'query', permission: 'auto' },
    { id: 'skills.toggle', description: '启用/禁用技能', type: 'mutation', permission: 'confirm' },
    { id: 'skills.edit_builtin', description: '修改创作技能正文', type: 'mutation', permission: 'confirm' },
  ], () => []);

  const { message, modal } = App.useApp();
  const [loading, setLoading] = useState(false);
  const [skills, setSkills] = useState<BackendSkill[]>([]);
  const [activeIds, setActiveIds] = useState<string[]>([]);
  const [configured, setConfigured] = useState(false);
  /** 启用状态读不到时为 true：开关状态未知，禁止按「默认全开」谎报（批2D） */
  const [activeUnknown, setActiveUnknown] = useState(false);
  const [storage, setStorage] = useState<SkillStorageInfo | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [source, setSource] = useState<SourceKey>('all');
  const [keyword, setKeyword] = useState('');
  const [statusFilter, setStatusFilter] = useState<'all' | 'on' | 'off'>('all');
  const [sortBy, setSortBy] = useState<'default' | 'name' | 'source'>('default');
  const [showMoreFilters, setShowMoreFilters] = useState(false);
  const [view, setView] = useState<'rows' | 'cards'>('rows');

  // 创建
  const [createOpen, setCreateOpen] = useState(false);
  const [createForm] = Form.useForm();
  const [importing, setImporting] = useState(false);

  // 详情 / 编辑
  const [detail, setDetail] = useState<BackendSkill | null>(null);
  const [detailContent, setDetailContent] = useState('');
  const [detailEdits, setDetailEdits] = useState<BuiltinSkillEdit[]>([]);
  const [detailLoading, setDetailLoading] = useState(false);
  /** 详情抽屉的三态：内置能改/能恢复/能停用，我的能改/能删，学习只读 */
  const [detailKind, setDetailKind] = useState<'builtin' | 'mine' | 'learned'>('builtin');
  const [detailModified, setDetailModified] = useState(false);
  const [detailEditable, setDetailEditable] = useState(true);
  const [detailContractFields, setDetailContractFields] = useState<string[]>([]);
  const [systemDrawerOpen, setSystemDrawerOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  /** 「已停用」区：停用的内置技能，随时能恢复 */
  const [archived, setArchived] = useState<ArchivedSkill[]>([]);
  /** 正文有没有未保存的改动（按钮禁用状态要跟着变，所以用 state 不是 ref） */
  const [dirty, setDirty] = useState(false);

  // 技能使用地图（功能 → 技能）：详情抽屉展示「被使用于」
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [usage, setUsage] = useState<SkillUsageEntry[]>([]);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [res, activeRes, storageRes, archivedRes] = await Promise.all([
        skillApi.list(),
        skillApi.getActive().catch(() => null),
        skillApi.storage().catch(() => null),
        skillApi.archived().catch(() => null),
      ]);
      const data = res?.data;
      const list = data?.skills ?? [];
      setSkills(list);
      // 停用列表以后端为准；老后端没有这个字段时按空处理（不谎报）
      setArchived(archivedRes?.data?.items ?? data?.archived ?? []);
      if (storageRes?.data) setStorage(storageRes.data);
      const activeOk = Boolean(activeRes) && activeRes?.code === 0;
      setActiveUnknown(!activeOk);
      const configuredNow = Boolean(activeRes?.data?.is_configured);
      setConfigured(configuredNow);
      setActiveIds(activeRes?.data?.active_skill_ids ?? []);
      if (res?.code !== 0) {
        setLoadError(res?.message || '技能列表读取失败');
      }
    } catch (e: unknown) {
      setLoadError(e instanceof Error ? e.message : '技能列表读取失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  // 使用地图加载失败不阻塞页面（降级为空，仅少一个「被使用于」标签）
  useEffect(() => {
    let alive = true;
    skillApi.usage().catch(() => null).then((r) => {
      if (alive && r?.code === 0) setUsage(r.data?.usage ?? []);
    });
    return () => { alive = false; };
  }, []);

  const isActive = useCallback((s: BackendSkill) => {
    if (!configured) return true; // 未配置 = 默认全开（与后端一致）
    return activeIds.includes(s.id) || activeIds.includes(s.name);
  }, [configured, activeIds]);

  const toggle = useCallback(async (s: BackendSkill, next: boolean) => {
    const all = skills.map((x) => x.id);
    const current = configured ? [...activeIds] : all;
    const nextIds = next
      ? Array.from(new Set([...current, s.id]))
      : current.filter((id) => id !== s.id && id !== s.name);
    try {
      const r = await skillApi.setActive(nextIds);
      if (r?.code === 0 || r?.code === 2) {
        setConfigured(true);
        setActiveUnknown(false);
        setActiveIds(nextIds);
        if (r.code === 2 || r.data?.dsh_catalog_ok === false) {
          // 已保存但对话侧目录没同步上：明示，不报假成功
          message.warning(
            `${r.message || '已保存，但对话侧技能目录同步失败'}${r.data?.dsh_catalog ? `（${r.data.dsh_catalog}）` : ''}`,
          );
        }
      } else {
        message.error(r?.message || '切换失败');
      }
    } catch (e: unknown) {
      message.error(e instanceof Error ? e.message : '切换失败');
    }
  }, [skills, configured, activeIds, message]);

  const filtered = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    let list = skills.filter((s) => {
      if (source !== 'all' && s.type !== source) return false;
      if (statusFilter === 'on' && !isActive(s)) return false;
      if (statusFilter === 'off' && isActive(s)) return false;
      if (!kw) return true;
      return [s.name, s.id, s.description, s.when_to_use, s.category]
        .filter(Boolean).some((v) => searchMatch(String(v), kw));
    });
    if (sortBy === 'name') list = [...list].sort((a, b) => a.name.localeCompare(b.name, 'zh'));
    if (sortBy === 'source') list = [...list].sort((a, b) => a.type.localeCompare(b.type));
    return list;
  }, [skills, source, keyword, statusFilter, sortBy, isActive]);

  const productFiltered = useMemo(() => filtered.filter((s) => s.tier !== 'system'), [filtered]);
  const systemFiltered = useMemo(() => filtered.filter((s) => s.tier === 'system'), [filtered]);
  // 对话可用 = 已进 DSH 目录白名单（后端 dialogue_available），启停即时改变
  // 对话里模型能加载的技能集；其余是内部流水线技能，后端按名直读、
  // 不看启停，给开关就是假开关，故分区明示且不渲染开关。
  const dialogueFiltered = useMemo(
    () => productFiltered.filter((s) => s.dialogue_available), [productFiltered]);
  const pipelineFiltered = useMemo(
    () => productFiltered.filter((s) => !s.dialogue_available), [productFiltered]);

  const stats = useMemo(() => {
    const productList = skills.filter((s) => s.tier !== 'system');
    const systemList = skills.filter((s) => s.tier === 'system');
    const active = productList.filter((s) => isActive(s)).length;
    const builtin = productList.filter((s) => s.type === 'builtin').length;
    const custom = skills.filter((s) => s.type === 'curator').length;
    const learned = skills.filter((s) => s.type === 'gepa').length;
    return {
      total: productList.length,
      systemTotal: systemList.length,
      active,
      builtin,
      custom,
      learned,
    };
  }, [skills, isActive]);

  /** 应用某条历史版本（内置技能写覆盖层，原文件不动） */
  const applyHistoryVersion = useCallback(async (it: BuiltinSkillEdit) => {
    if (!detail) return;
    modal.confirm({
      title: '用这一版的正文？',
      content: '会把技能正文切回这条记录的版本（操作留痕，随时可以再换）。',
      okText: '用这一版', cancelText: '取消',
      onOk: async () => {
        const r = await skillApi.setHistoryDefault(detail.id, it.id);
        if (r?.code === 0) {
          message.success(SKILL_SAVE_OK);
          const [d, h] = await Promise.all([
            skillApi.builtinDetail(detail.id),
            skillApi.builtinHistory(detail.id),
          ]);
          if (d?.code === 0 && d.data) {
            setDetailContent(d.data.content ?? '');
            setDetailModified(Boolean(d.data.modified));
            setDirty(false);
          }
          if (h?.code === 0 && h.data) setDetailEdits(h.data.items ?? []);
          await load();
        } else {
          message.error(SKILL_PANEL_SAVE_ERROR);
        }
      },
    });
  }, [detail, modal, message, load]);

  const openDetail = useCallback(async (s: BackendSkill) => {
    setDetail(s); setDetailContent(''); setDetailEdits([]); setDetailModified(false);
    setDetailEditable(s.tier !== 'system' && s.type !== 'gepa');
    setDetailContractFields([]);
    setDetailKind(isBuiltinSkill(s) ? 'builtin' : s.type === 'gepa' ? 'learned' : 'mine');
    setDetailLoading(true);
    try {
      const [d, h] = await Promise.all([
        skillApi.builtinDetail(s.id),
        skillApi.builtinHistory(s.id),
      ]);
      if (d?.code === 0 && d.data) {
        const data = d.data;
        setDetailContent(data.content ?? '');
        setDetailModified(Boolean(data.modified));
        setDetailEditable(Boolean(data.editable));
        setDetailContractFields(Array.isArray(data.contract_fields) ? data.contract_fields : []);
        if (data.kind) setDetailKind(data.kind);
        setDirty(false);
      } else {
        message.error(SKILL_PANEL_DETAIL_ERROR);
      }
      if (h?.code === 0 && h.data) setDetailEdits(h.data.items ?? []);
    } finally {
      setDetailLoading(false);
    }
  }, [message]);

  /** 放弃未保存的改动：把编辑器内容读回当前生效正文 */
  const discardDraft = useCallback(async () => {
    if (!detail) return;
    const d = await skillApi.builtinDetail(detail.id);
    if (d?.code === 0 && d.data) {
      setDetailContent(d.data.content ?? '');
      setDirty(false);
    }
  }, [detail]);

  // 当前技能被哪些功能使用（用于详情抽屉「被使用于」标签）
  const usedBy = useMemo(() => {
    if (!detail) return [];
    return usage.filter((e) => e.skills.some((sk) => sk.id === detail.id));
  }, [detail, usage]);

  // 支持外部功能页跳入：/ai/skills?focus=<skill_id> 自动打开对应技能详情
  useEffect(() => {
    const focusId = searchParams.get('focus');
    if (!focusId || !skills.length) return;
    const target = skills.find((s) => s.id === focusId || s.slug === focusId || s.name === focusId);
    if (target) {
      void openDetail(target);
      setSearchParams({}, { replace: true });
    }
  }, [searchParams, skills, openDetail, setSearchParams]);

  const saveBuiltin = useCallback(async () => {
    if (!detail) return;
    setSaving(true);
    try {
      const r = await skillApi.saveBuiltin(detail.id, detailContent);
      if (r?.code === 0) {
        message.success(r.data?.changed ? SKILL_SAVE_OK : '内容没变，不用保存');
        const [d, h] = await Promise.all([
          skillApi.builtinDetail(detail.id),
          skillApi.builtinHistory(detail.id),
        ]);
        if (d?.code === 0 && d.data) {
          setDetailContent(d.data.content ?? '');
          setDetailModified(Boolean(d.data.modified));
          setDirty(false);
        }
        if (h?.code === 0 && h.data) setDetailEdits(h.data.items ?? []);
        await load();
      } else {
        const errMsg = typeof r?.message === 'string' && (r.message.includes('保存被拦截') || r.message.includes('只读保护'))
          ? r.message
          : SKILL_PANEL_SAVE_ERROR;
        message.error(errMsg);
      }
    } catch {
      message.error(SKILL_PANEL_SAVE_ERROR);
    } finally {
      setSaving(false);
    }
  }, [detail, detailContent, message, load]);

  /** 恢复默认：丢掉覆盖版，回到内置原版（原版一直在，所以这一步一定成） */
  const restoreBuiltin = useCallback(() => {
    if (!detail) return;
    modal.confirm({
      title: `${SKILL_ACTION_RESTORE_DEFAULT}？`,
      content: '会丢掉你的覆盖版，正文回到内置原版（内置原版一直没被改过）。',
      okText: SKILL_ACTION_RESTORE_DEFAULT, cancelText: '取消',
      onOk: async () => {
        const r = await skillApi.restoreBuiltin(detail.id);
        if (r?.code === 0) {
          message.success(SKILL_RESTORE_OK);
          const d = await skillApi.builtinDetail(detail.id);
          if (d?.code === 0 && d.data) {
            setDetailContent(d.data.content ?? '');
            setDetailModified(Boolean(d.data.modified));
          }
          const h = await skillApi.builtinHistory(detail.id);
          if (h?.code === 0 && h.data) setDetailEdits(h.data.items ?? []);
          await load();
        } else {
          message.error(SKILL_PANEL_RESTORE_ERROR);
        }
      },
    });
  }, [detail, modal, message, load]);

  /** 停用（只对内置技能）：收起来，随时能恢复，原文件不丢 */
  const disableSkill = useCallback((s: { id: string; name: string }) => {
    modal.confirm({
      title: SKILL_DISABLE_CONFIRM_TITLE,
      content: SKILL_DISABLE_CONFIRM_BODY,
      okText: SKILL_ACTION_DISABLE, cancelText: '取消',
      onOk: async () => {
        try {
          const r = await skillApi.disableBuiltin(s.id);
          if (r?.code === 0) {
            message.success(SKILL_DISABLE_OK);
            setDetail(null);
            await load();
          } else {
            message.error('没停用成功，请稍后再试');
          }
        } catch {
          message.error('没停用成功，请稍后再试');
        }
      },
    });
  }, [modal, message, load]);

  /** 恢复启用（「已停用」区） */
  const enableSkill = useCallback(async (s: { id: string }) => {
    try {
      const r = await skillApi.enableBuiltin(s.id);
      if (r?.code === 0) { message.success(SKILL_ENABLE_OK); await load(); }
      else message.error('没恢复成功，请稍后再试');
    } catch {
      message.error('没恢复成功，请稍后再试');
    }
  }, [message, load]);

  /** 删除（只对「我的」技能；内置技能后端会拒，这里连入口都不给） */
  const removeSkill = useCallback((s: BackendSkill) => {
    modal.confirm({
      title: skillDeleteConfirmTitle(s.name),
      content: SKILL_DELETE_CONFIRM_BODY,
      okText: SKILL_DELETE_CONFIRM_OK, okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        try {
          const r = await skillApi.delete(s.id);
          if (r?.code === 0) {
            message.success(SKILL_DELETE_OK);
            setDetail(null);
            await load();
          } else {
            message.error(SKILL_BUILTIN_UNDELETABLE);
          }
        } catch (e: unknown) {
          // 后端硬拒内置技能删除（400）：回显中性原因，不回显端点/错误码
          const detailMsg = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
          message.error(typeof detailMsg === 'string' && detailMsg ? detailMsg : SKILL_BUILTIN_UNDELETABLE);
        }
      },
    });
  }, [modal, message, load]);

  const openStorage = useCallback(async () => {
    const r = await skillApi.openStorage();
    if (r?.code !== 0) message.error(r?.message || '打开目录失败');
  }, [message]);

  const rescan = useCallback(async () => {
    const r = await skillApi.rescanStorage();
    if (r?.code === 0) { message.success('技能列表已刷新'); await load(); }
    else message.error(r?.message || '刷新失败');
  }, [message, load]);

  /** 批4D 自适应：用户只写中文名，英文编号自动生成（原样英文名保留） */
  const autoSkillId = (raw: string): string => {
    const s = String(raw || '').trim();
    if (/^[a-z0-9][a-z0-9_-]*$/i.test(s)) return s.toLowerCase().replace(/_/g, '-');
    let h = 0; for (const ch of s) h = ((h * 31) + ch.codePointAt(0)!) >>> 0;
    const ascii = s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
    return `${ascii ? ascii + '-' : 'skill-'}${h.toString(36)}`;
  };

  const submitCreate = useCallback(async () => {
    const v = await createForm.validateFields();
    const r = await skillApi.save({ name: autoSkillId(v.name), description: v.description, when_to_use: v.when_to_use, prompt: v.prompt });
    if (r?.code === 0) { message.success('技能已创建'); setCreateOpen(false); createForm.resetFields(); await load(); }
    else message.error(r?.message || '创建失败');
  }, [createForm, message, load]);

  const pickImport = useCallback(() => {
    const input = document.createElement('input');
    input.type = 'file'; input.accept = '.zip';
    input.onchange = async (e) => {
      const file = (e.target as HTMLInputElement).files?.[0];
      if (!file) return;
      setImporting(true);
      try {
        const r = await skillApi.import(file);
        if (r?.code === 0) { message.success('导入成功'); await load(); }
        else message.error(r?.message || '导入失败');
      } finally { setImporting(false); }
    };
    input.click();
  }, [message, load]);

  const renderRow = (s: BackendSkill) => {
    const meta = sourceMeta(s.type);
    const active = isActive(s);
    const builtin = isBuiltinSkill(s);
    return (
      <div
        key={`${s.type}:${s.id}`}
        data-skill-row={s.id}
        data-skill-source={s.type}
        style={{
          display: 'flex', alignItems: 'center', gap: 10, padding: '9px 12px',
          borderBottom: '1px solid var(--ds-border-subtle)',
          opacity: active ? 1 : 0.55,
        }}
      >
        <span style={{
          width: 7, height: 7, borderRadius: '50%', flex: '0 0 7px',
          background: active ? 'var(--ds-success-500)' : 'var(--ds-neutral-400)',
        }} />
        <div style={{ width: 210, flexShrink: 0, minWidth: 0 }}>
          <div style={{ fontSize: 13, fontWeight: 600, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
            {s.name}
          </div>
        </div>
        <span style={{ width: 88, flexShrink: 0, display: 'inline-flex', alignItems: 'center', gap: 4, overflow: 'hidden' }}>
          <Tag color={meta.color} style={{ margin: 0, fontSize: 11 }}>{meta.label}</Tag>
          {s.modified && <Tag color="gold" style={{ margin: 0, fontSize: 11 }}>{SKILL_MODIFIED_TAG}</Tag>}
        </span>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
            {s.description || '（无描述）'}
          </div>
          {s.when_to_use && (
            <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
              时机：{s.when_to_use}
            </div>
          )}
        </div>
        <span style={{ width: 72, flexShrink: 0, display: 'inline-flex', justifyContent: 'center' }}>
          {s.dialogue_available ? (
            <Switch size="small" checked={active} disabled={s.tier === 'system' || activeUnknown} onChange={(v) => void toggle(s, v)} />
          ) : (
            <Tag style={{ margin: 0, fontSize: 11 }}>内部流水线</Tag>
          )}
        </span>
        <Space size={2} style={{ width: 96, flexShrink: 0, justifyContent: 'flex-end' }}>
          <Tooltip title="详情">
            <Button size="small" type="text" aria-label="详情" icon={<EyeOutlined />} onClick={() => void openDetail(s)} />
          </Tooltip>
          <Tooltip title="导出">
            <Button size="small" type="text" aria-label="导出" icon={<ExportOutlined />} onClick={() => window.open(skillApi.exportUrl(s.id))} />
          </Tooltip>
          {/* 创作内置：可停用（可恢复）；系统底层规则与自动学习：只读；我的：真删 */}
          {s.tier === 'system' || s.type === 'gepa' ? null : builtin ? (
            <Tooltip title={SKILL_ACTION_DISABLE}>
              <Button size="small" type="text" aria-label={SKILL_ACTION_DISABLE} icon={<StopOutlined />} onClick={() => disableSkill(s)} />
            </Tooltip>
          ) : (
            <Tooltip title={SKILL_ACTION_DELETE}>
              <Button size="small" type="text" danger aria-label={SKILL_ACTION_DELETE} icon={<DeleteOutlined />} onClick={() => removeSkill(s)} />
            </Tooltip>
          )}
        </Space>
      </div>
    );
  };

  return (
    <div style={{ padding: '18px 24px' }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 10, marginBottom: 4 }}>
        <ThunderboltOutlined style={{ color: 'var(--ds-primary)' }} />
        <Text strong style={{ fontSize: 17 }}>技能管理</Text>
        <Text type="secondary" style={{ fontSize: 12 }}>
          创作技能 {stats.total} 项（{activeUnknown ? '开启状态未知' : `已开启 ${stats.active}`}）· 我的 {stats.custom} · 自动学习 {stats.learned}
        </Text>
      </div>
      <Text type="secondary" style={{ fontSize: 12 }}>
        「对话可用」的技能开关即时生效：开启后在对话相关场景按需加载（不是每轮全量注入），关掉就不会被加载。「内部流水线」技能由各功能按名调用、常开运行，启停不影响它们，所以不设开关。内置技能可以改正文并随时恢复默认，自定义技能支持新建与删除。
      </Text>

      {loadError && <Alert type="error" showIcon description={loadError} style={{ marginTop: 12 }} />}
      {activeUnknown && (
        <Alert
          type="warning" showIcon style={{ marginTop: 12 }}
          description="技能开启状态暂时读不到，下面的开关位置不代表真实状态，已暂时禁用切换；点「刷新技能列表」重试。"
        />
      )}

      {/* 本地技能目录快捷操作（去除技术实现细节与重复冲突统计） */}
      <Card size="small" style={{ marginTop: 12, borderRadius: 10 }} styles={{ body: { padding: '10px 14px' } }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <FolderOpenOutlined style={{ color: 'var(--ds-warning-500)' }} />
          <Text strong style={{ fontSize: 13 }}>技能文件夹</Text>
          <Tag color={storage ? (storage.exists ? 'green' : 'red') : 'default'} style={{ margin: 0 }}>
            {storage ? (storage.exists ? '已就绪' : '目录缺失') : '状态未知'}
          </Tag>
          <Text type="secondary" style={{ fontSize: 12 }}>
            创作技能占用 {fmtBytes(storage?.stats.product_bytes ?? 0)} · 系统提示词 {fmtBytes(storage?.stats.system_bytes ?? 0)}，所有修改均保留历史记录，可随时恢复默认
          </Text>
          <div style={{ flex: 1 }} />
          <Button size="small" icon={<FolderOpenOutlined />} onClick={() => void openStorage()}>打开目录</Button>
          <Button size="small" icon={<ReloadOutlined />} onClick={() => void rescan()}>刷新技能列表</Button>
          <Button size="small" onClick={() => setSystemDrawerOpen(true)}>系统提示词</Button>
        </div>
      </Card>

      {/* 筛选条 */}
      <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', margin: '14px 0 10px' }}>
        <Input
          prefix={<SearchOutlined />} allowClear placeholder="搜索技能名称 / 分类 / 用途"
          style={{ width: 260 }} value={keyword} onChange={(e) => setKeyword(e.target.value)}
        />
        <Segmented
          value={source}
          onChange={(v) => setSource(v as SourceKey)}
          options={[
            { label: `创作技能 ${stats.total}`, value: 'all' },
            { label: `内置 ${stats.builtin}`, value: 'builtin' },
            { label: `我的 ${stats.custom}`, value: 'curator' },
            { label: `学习 ${stats.learned}`, value: 'gepa' },
          ]}
        />
        <Button type="text" size="small" onClick={() => setShowMoreFilters((v) => !v)}>
          {showMoreFilters ? '收起筛选' : '更多筛选'}
        </Button>
        {showMoreFilters && (<>
        <Select
          value={statusFilter} style={{ width: 120 }}
          onChange={(v) => setStatusFilter(v)}
          options={[{ value: 'all', label: '全部状态' }, { value: 'on', label: '已开启' }, { value: 'off', label: '未开启' }]}
        />
        <Select
          value={sortBy} style={{ width: 120 }}
          onChange={(v) => setSortBy(v)}
          options={[{ value: 'default', label: '默认排序' }, { value: 'name', label: '按名称' }, { value: 'source', label: '按来源' }]}
        />
        <Segmented
          value={view} onChange={(v) => setView(v as 'rows' | 'cards')}
          options={[{ label: '行列表', value: 'rows' }, { label: '卡片', value: 'cards' }]}
        />
        </>)}
        <div style={{ flex: 1 }} />
        <Button icon={<ImportOutlined />} onClick={pickImport} loading={importing}>导入</Button>
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>创建技能</Button>
      </div>

      <InlineSplitPanel
        testId="skill-manager-split"
        detailOpen={Boolean(detail)}
        detailTitle={detail ? `${detail.name}${isBuiltinSkill(detail) ? '（内置）' : ''}` : ''}
        onCloseDetail={() => setDetail(null)}
        detailWidth="min(600px, 48%)"
        detailContent={
          detail ? (
            <div data-skill-drawer={detail.id}>
              <Spin spinning={detailLoading}>
                <Space size={6} wrap style={{ marginBottom: 10 }}>
                  <Tag color={sourceMeta(detail.type).color}>{sourceMeta(detail.type).label}</Tag>
                  {detailModified && <Tag color="gold">{SKILL_MODIFIED_TAG}</Tag>}
                  {detailKind !== 'learned' && <Tag color="green">{SKILL_ACTION_EDIT_BODY}</Tag>}
                </Space>
                <Paragraph style={{ fontSize: 12, marginBottom: 4 }}>{detail.description}</Paragraph>
                {detail.when_to_use && <div style={{ fontSize: 12, marginBottom: 8 }}>触发时机：{detail.when_to_use}</div>}
                {usedBy.length > 0 && (
                  <div style={{ fontSize: 12, marginBottom: 8 }}>
                    <span style={{ color: 'var(--ds-text-tertiary)', marginRight: 6 }}>被使用于：</span>
                    {usedBy.map((e) => (
                      <Tag
                        key={e.key}
                        color="geekblue"
                        style={{ cursor: 'pointer', marginInlineEnd: 6, marginBottom: 4 }}
                        onClick={() => { setDetail(null); navigate(e.path); }}
                        title={`前往 ${e.page}`}
                      >
                        {e.page}
                      </Tag>
                    ))}
                  </div>
                )}

                {detailKind === 'learned' ? (
                  <Alert type="info" showIcon description="自动学习到的技能为只读记录，不支持手动编辑。" />
                ) : !detailEditable ? (
                  <>
                    <Alert
                      type="info"
                      showIcon
                      description="该项属于系统底层规则，为保障软件稳定运行已设为只读保护。"
                      style={{ marginBottom: 8 }}
                    />
                    <TextArea
                      value={detailContent}
                      readOnly
                      rows={16}
                      style={{ fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace', fontSize: 12 }}
                    />
                  </>
                ) : (
                  <>
                    {detailContractFields.length > 0 && (
                      <Alert
                        type="warning"
                        showIcon
                        description={`本技能包含结构化输出字段（${detailContractFields.slice(0, 5).join('、')}${detailContractFields.length > 5 ? ' 等' : ''}），请保留字段名不变，仅调整风格与写作要求。`}
                        style={{ marginBottom: 8 }}
                      />
                    )}
                    {detailKind === 'builtin' && (
                      <Text type="secondary" style={{ display: 'block', fontSize: 11, marginBottom: 6 }}>
                        {detailModified ? SKILL_MODIFIED_HINT : SKILL_ORIGINAL_KEPT_HINT}
                      </Text>
                    )}
                    <TextArea
                      value={detailContent}
                      onChange={(e) => { setDetailContent(e.target.value); setDirty(true); }}
                      rows={16}
                      style={{ fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace', fontSize: 12 }}
                    />
                    <Space style={{ marginTop: 10 }} wrap>
                      <Button type="primary" icon={<EditOutlined />} loading={saving} onClick={() => void saveBuiltin()}>
                        {SKILL_ACTION_SAVE_BODY}
                      </Button>
                      <Button icon={<CheckOutlined />} disabled={!dirty} onClick={() => void discardDraft()}>
                        {SKILL_ACTION_DISCARD}
                      </Button>
                      {detailKind === 'builtin' ? (
                        <>
                          <Button icon={<RollbackOutlined />} disabled={!detailModified} onClick={restoreBuiltin}>
                            {SKILL_ACTION_RESTORE_DEFAULT}
                          </Button>
                          <Button icon={<StopOutlined />} danger onClick={() => disableSkill(detail)}>
                            {SKILL_ACTION_DISABLE}
                          </Button>
                        </>
                      ) : (
                        <Button icon={<DeleteOutlined />} danger onClick={() => removeSkill(detail)}>
                          {SKILL_ACTION_DELETE}
                        </Button>
                      )}
                      <Text type="secondary" style={{ fontSize: 11 }}>修改记录 {detailEdits.length} 条</Text>
                    </Space>

                    <div style={{ marginTop: 16 }}>
                      <Space size={6}><HistoryOutlined /><Text strong style={{ fontSize: 13 }}>修改记录</Text></Space>
                      {detailEdits.length === 0 ? (
                        <div style={{ marginTop: 8, fontSize: 12, color: 'var(--ds-text-tertiary)' }}>暂无修改记录</div>
                      ) : (
                        <List
                          size="small"
                          dataSource={detailEdits}
                          style={{ marginTop: 6 }}
                          renderItem={(it) => (
                            <List.Item
                              actions={[
                                <Button
                                  key="setdef" size="small" icon={<CheckOutlined />}
                                  onClick={() => void applyHistoryVersion(it)}
                                >
                                  设为默认
                                </Button>,
                              ]}
                            >
                              <div style={{ width: '100%' }}>
                                <Space size={6} wrap>
                                  <Tag color={it.action === 'restore' ? 'orange' : (it.action === 'set_default' ? 'green' : 'blue')} style={{ margin: 0 }}>
                                    {it.action === 'restore'
                                      ? '恢复默认'
                                      : it.action === 'set_default'
                                        ? '设为默认'
                                        : it.action === 'override_edit'
                                          ? '改正文（覆盖版）'
                                          : it.action === 'disable'
                                            ? '停用'
                                            : it.action === 'enable'
                                              ? '恢复启用'
                                              : '编辑'}
                                  </Tag>
                                  <Text type="secondary" style={{ fontSize: 11 }}>{it.created_at} · {it.actor} · {it.before_len}→{it.after_len} 字</Text>
                                </Space>
                                {it.diff && (
                                  <pre style={{
                                    marginTop: 6, maxHeight: 120, overflow: 'auto', fontSize: 11,
                                    background: 'var(--ds-bg-subtle)', padding: 8, borderRadius: 6,
                                  }}>{it.diff}</pre>
                                )}
                              </div>
                            </List.Item>
                          )}
                        />
                      )}
                    </div>

                    <SkillVersionHistoryPanel
                      skillId={detail.id}
                      onRolledBack={() => void openDetail(detail)}
                    />
                  </>
                )}
              </Spin>
            </div>
          ) : null
        }
      >
      <Spin spinning={loading}>
        {productFiltered.length === 0 ? (
          <Empty description="没有匹配的创作技能" />
        ) : (
          <>
            {([
              {
                key: 'dialogue',
                title: `对话可用（${dialogueFiltered.length}）`,
                hint: '开关即时生效：开启后对话里能按需加载，关掉就不会被加载',
                list: dialogueFiltered,
              },
              {
                key: 'pipeline',
                title: `内部流水线（${pipelineFiltered.length}）`,
                hint: '由各功能按名调用、常开运行，启停不影响它们，故不设开关；仍可查看/编辑正文',
                list: pipelineFiltered,
              },
            ] as const).filter((sec) => sec.list.length > 0).map((sec) => {
              const list = sec.list;
              return (
                <div key={sec.key} data-skill-section={sec.key} style={{ marginBottom: 14 }}>
                  <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, margin: '2px 0 8px' }}>
                    <Text strong style={{ fontSize: 13 }}>{sec.title}</Text>
                    <Text type="secondary" style={{ fontSize: 11 }}>{sec.hint}</Text>
                  </div>
                  {view === 'rows' ? (
          <Card size="small" style={{ borderRadius: 10 }} styles={{ body: { padding: 0 } }}>
            <div style={{
              display: 'flex', gap: 10, padding: '7px 12px', fontSize: 11,
              color: 'var(--ds-text-tertiary)', borderBottom: '1px solid var(--ds-border-subtle)',
            }}>
              <span style={{ width: 7, flexShrink: 0 }} />
              <span style={{ width: 210, flexShrink: 0 }}>技能名称</span>
              <span style={{ width: 88, flexShrink: 0 }}>来源</span>
              <span style={{ flex: 1, minWidth: 0 }}>用途说明</span>
              <span style={{ width: 72, flexShrink: 0, textAlign: 'center' }}>开关</span>
              <span style={{ width: 96, flexShrink: 0, textAlign: 'right' }}>操作</span>
            </div>
            {list.map(renderRow)}
          </Card>
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(320px, 1fr))', gap: 12 }}>
            {list.map((s) => {
              const meta = sourceMeta(s.type);
              const builtin = isBuiltinSkill(s);
              return (
                <Card
                  key={`${s.type}:${s.id}`} size="small" style={{ borderRadius: 'var(--ds-radius-control)', opacity: isActive(s) ? 1 : 0.55 }}
                  title={<span style={{ fontSize: 13 }}>{s.name}</span>}
                  extra={s.dialogue_available
                    ? <Switch size="small" checked={isActive(s)} disabled={activeUnknown} onChange={(v) => void toggle(s, v)} />
                    : <Tag style={{ margin: 0, fontSize: 11 }}>内部流水线</Tag>}
                >
                  <Space size={4} style={{ marginBottom: 6 }}>
                    <Tag color={meta.color} style={{ margin: 0, fontSize: 11 }}>{meta.label}</Tag>
                    {s.category && <Tag style={{ margin: 0, fontSize: 11 }}>{s.category}</Tag>}
                    {s.modified && <Tag color="gold" style={{ margin: 0, fontSize: 11 }}>{SKILL_MODIFIED_TAG}</Tag>}
                  </Space>
                  <Paragraph ellipsis={{ rows: 2 }} style={{ fontSize: 12, marginBottom: 4 }}>{s.description}</Paragraph>
                  {s.when_to_use && <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>时机：{s.when_to_use}</div>}
                  <div style={{ marginTop: 8, display: 'flex', gap: 4 }}>
                    <Button size="small" icon={<EyeOutlined />} onClick={() => void openDetail(s)}>详情</Button>
                    <Button size="small" icon={<ExportOutlined />} onClick={() => window.open(skillApi.exportUrl(s.id))}>导出</Button>
                    {builtin ? (
                      <Button size="small" icon={<StopOutlined />} onClick={() => disableSkill(s)}>{SKILL_ACTION_DISABLE}</Button>
                    ) : s.type === 'gepa' ? null : (
                      <Button size="small" danger icon={<DeleteOutlined />} onClick={() => removeSkill(s)}>{SKILL_ACTION_DELETE}</Button>
                    )}
                  </div>
                </Card>
              );
            })}
          </div>)}
                </div>
              );
            })}
          </>
        )}
      </Spin>
      </InlineSplitPanel>

      {/* 系统提示词按需打开；默认视图只呈现作者能改能关的技能 */}
      <Modal
        title={`系统提示词（${systemFiltered.length}）`}
        open={systemDrawerOpen}
        width={panelWidth(720)}
        footer={null}
        centered
        onCancel={() => setSystemDrawerOpen(false)}
      >
        <List
          size="small"
          dataSource={systemFiltered}
          locale={{ emptyText: '没有匹配的提示词' }}
          style={{ maxHeight: '65vh', overflowY: 'auto' }}
          renderItem={(s) => {
            const usage = SYSTEM_SKILL_USAGE[s.id];
            return (
              <List.Item
                key={`${s.type}:${s.id}`}
                actions={[<Tag key="always-on" color="blue">系统规则 · 常开</Tag>]}
              >
                <List.Item.Meta
                  title={<span style={{ fontSize: 13 }}>{s.name}</span>}
                  description={
                    <div style={{ fontSize: 11 }}>
                      <div>{s.description}</div>
                      {usage ? (
                        <>
                          <div>何时用：{usage.when}</div>
                          <div>开始前读：{usage.reads}</div>
                          <div>完成后记：{usage.writes}</div>
                          <div>不可改：{usage.fixed}</div>
                        </>
                      ) : null}
                    </div>
                  }
                />
              </List.Item>
            );
          }}
        />
      </Modal>

      {/* 已停用：内置技能收起来的地方（随时能恢复，原文件不丢） */}
      {archived.length > 0 && (
        <Card
          size="small"
          style={{ marginTop: 12, borderRadius: 10 }}
          title={<Space size={6}><StopOutlined /><Text strong style={{ fontSize: 13 }}>{SKILL_ARCHIVED_SECTION}（{archived.length}）</Text></Space>}
          extra={<Text type="secondary" style={{ fontSize: 11 }}>{SKILL_ARCHIVED_HINT}</Text>}
        >
            <List
              size="small"
              dataSource={archived}
              renderItem={(it) => (
                <List.Item
                  actions={[
                    <Button key="enable" size="small" icon={<RollbackOutlined />} onClick={() => void enableSkill(it)}>
                      {SKILL_ACTION_ENABLE}
                    </Button>,
                  ]}
                >
                  <div style={{ width: '100%' }}>
                    <Space size={6} wrap>
                      <Text strong style={{ fontSize: 12.5 }}>{it.display_name || it.name}</Text>
                      <Tag color="blue" style={{ margin: 0, fontSize: 11 }}>{SKILL_SOURCE_LABEL_BUILTIN}</Tag>
                      <Text type="secondary" style={{ fontSize: 11 }}>{it.id}</Text>
                    </Space>
                    <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                      {it.archived_at}{it.actor ? ` · ${it.actor}` : ''}
                    </div>
                  </div>
                </List.Item>
              )}
            />
        </Card>
      )}

      {/* 创建技能 */}
      <Modal
        title="创建技能" open={createOpen} onCancel={() => setCreateOpen(false)}
        onOk={() => void submitCreate()} okText="创建" width={640} destroyOnClose
      >
        <Form form={createForm} layout="vertical">
          <Form.Item name="name" label="技能名称" rules={[{ required: true, message: '请输入技能名称' }]}>
            <Input placeholder="例如：高潮节奏把控（编号会自动生成）" />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input placeholder="一句话说明这个技能做什么" />
          </Form.Item>
          <Form.Item name="when_to_use" label="什么时候用它（可不填）">
            <Input placeholder="例如：高潮设计，伏笔回收" />
          </Form.Item>
          <Form.Item name="prompt" label="技能正文" rules={[{ required: true, message: '请输入正文' }]}>
            <TextArea rows={10} placeholder="输入技能说明与写作要求" />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
