/* ========================================
 * ProjectListView — 侧栏「孵化项目」视图
 * ======================================== */
import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { App } from 'antd';
import { useIncubationStore } from '@/stores/useIncubationStore';
import ObjectListView, { type ListRow } from './ObjectListView';
import { stageLabel } from '@/constants/incubationStages';
import { projectDeleteSpec, projectDisplayName } from '@/components/incubation/projectDelete';

/* 阶段显示名统一走 constants/incubationStages 的 stageLabel（那里是注册表）。
   这里原来另立过一张 STAGE_LABEL：同一个阶段在侧栏写「书名」、在工作区写
   「书名与简介」，两张表必然漂移。回落值仍写成中文而不是英文 key——
   把 'gold_finger' 这种 key 露到界面上是可见缺陷，「阶段未知」才会把缺口暴露出来。 */
function stageMeta(stage: string): string {
  const label = stageLabel(stage as never);
  return label === stage ? '阶段未知' : label;
}

export default function ProjectListView({ activeId }: { activeId: string | null }) {
  const navigate = useNavigate();
  const { message } = App.useApp();
  const projects = useIncubationStore((s) => s.projects);
  const isLoaded = useIncubationStore((s) => s.isLoaded);
  const loadError = useIncubationStore((s) => s.loadError);
  const loadProjects = useIncubationStore((s) => s.loadProjects);
  const createProject = useIncubationStore((s) => s.createProject);
  const deleteProject = useIncubationStore((s) => s.deleteProject);
  // 状态筛选：与书架孵化 tab 同口径
  const [statusFilter, setStatusFilter] = useState('all');
  const [creating, setCreating] = useState(false);
  /* ObjectListView 的 action.onClick 是 () => void：异步创建期间连点会生成
     多个空项目容器（V26 中转页时代踩过的坑），用 ref 挡住重入。 */
  const creatingRef = useRef(false);

  useEffect(() => {
    if (!isLoaded && !loadError) void loadProjects();
  }, [isLoaded, loadError, loadProjects]);

  const handleCreate = async () => {
    if (creatingRef.current) return;
    creatingRef.current = true;
    setCreating(true);
    try {
      const project = await createProject();
      navigate(`/incubate/${project.project_id}/workspace`);
    } catch (err) {
      console.error('创建孵化项目失败:', err);
      message.error('创建孵化项目失败，请重试');
    } finally {
      creatingRef.current = false;
      setCreating(false);
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await deleteProject(id);
      message.success('孵化项目已删除');
      // 删除的是当前打开的工作区项目 → 就地切换到剩余的第一个项目
      //（不跳书架——用户还在孵化流程里，回书架打断工作流）；
      // 一个项目都不剩时才回书架（空工作区显示已删项目是幽灵数据）。
      if (activeId === id) {
        const remaining = useIncubationStore
          .getState()
          .projects.filter((p) => !p.archived);
        const next = remaining[0];
        navigate(next ? `/incubate/${next.project_id}/workspace` : '/');
      }
    } catch (err) {
      console.error('删除孵化项目失败:', err);
      message.error('删除失败，请重试');
    }
  };

  /* 归档项目也显示（badge 标识）：书架孵化 tab 的口径是「可见 + 已归档」，
     侧栏把归档藏掉会造成两边对不上（一边显示已归档 1、一边显示还没有项目）。
     状态筛选与书架孵化 tab 同一套口径（status + archived）。 */
  const STATUS_FILTERS = [
    { label: '全部', value: 'all' },
    { label: '未开始', value: 'not_started' },
    { label: '进行中', value: 'in_progress' },
    { label: '已完成', value: 'completed' },
    { label: '已归档', value: 'archived' },
  ];
  const rows: ListRow[] = projects
    .filter((p) => {
      switch (statusFilter) {
        case 'not_started':
          return !p.archived && p.status === 'not_started';
        case 'in_progress':
          return !p.archived && p.status === 'in_progress';
        case 'completed':
          return !p.archived && (p.status === 'completed_pending' || p.status === 'completed_linked');
        case 'archived':
          return p.archived;
        default:
          return true;
      }
    })
    .map((p) => ({
      id: p.project_id,
      // 与卡片（IncubationCard）同一份名字口径：书名优先，没书名才用项目名。
      // 侧栏以前只读 project_name，于是六个未命名的项目在这里全叫「新建孵化项目」，
      // 删除确认里那句"确定删除「新建孵化项目」吗"就成了一句没有指称的话。
      title: projectDisplayName(p),
      meta: stageMeta(p.current_stage),
      badge: p.linked_novel_id ? '已转正式作品' : p.archived ? '已归档' : undefined,
    }));

  /** 删除确认要的是对象本体，rows 只有展示字段，所以另建一张 id → 项目 的表 */
  const byId = useMemo(
    () => new Map(projects.map((p) => [p.project_id, p])),
    [projects],
  );

  return (
    <ObjectListView
      rows={rows}
      totalCount={projects.length}
      filters={STATUS_FILTERS}
      activeFilter={statusFilter}
      onFilterChange={setStatusFilter}
      activeId={activeId}
      onSelect={(id) => navigate(`/incubate/${id}/workspace`)}
      searchPlaceholder="搜索孵化项目"
      emptyText="还没有孵化项目"
      loading={!isLoaded && !loadError}
      /* 2026-09-30 C1：不再跳 /incubate 中转页（已退役），就地创建后直进工作区 */
      action={{ label: creating ? '创建中…' : '新建孵化项目', onClick: () => void handleCreate() }}
      onDelete={(id) => void handleDelete(id)}
      deleteSpec={(row, remove) => {
        const p = byId.get(row.id);
        // 查不到本体时返回 null，让列表用兜底 spec——宁可不报代价，也不许编一份代价
        return p ? projectDeleteSpec(p, remove, { active: activeId === row.id }) : null;
      }}
    />
  );
}
