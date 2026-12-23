/**
 * 孵化槽位（incubation_widget）宿主：装了该槽位的微插件直接出现在
 * 孵化项目工作区里，带当前项目上下文（context.book.read / __LIBAI_CONTEXT__）。
 * 没有这类插件时整块不渲染，不占地方。
 *
 * 只读上下文（characters/outline/stats/foreshadows）真数据口径：
 * - 项目已关联正式作品（linked_novel_id）：与编辑器抽屉同口径走
 *   charactersApi.list / outlinesApi.list / 章节字数求和；
 * - 未关联：人物/大纲给孵化阶段真实内容（stage_contents 人设/大纲草稿与
 *   分区字段 + 蓝图方向摘要），明示来源、不是人物库/大纲库条目；
 *   字数统计无章节可算、真书伏笔库无来源，明示错误，绝不造假。
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Button, Spin, Tag } from 'antd';
import { ReloadOutlined } from '@ant-design/icons';
import client, { unwrapData } from '@/api/client';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { useNovelStore } from '@/stores/useNovelStore';
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import { MicroPluginHost, microPluginPermissionLabel, type MicroPluginContextHandlers } from './MicroPluginHost';
import {
  buildNovelContextHandlers,
  MAX_CONTEXT_ITEM_CHARS,
} from './microPluginContextHandlers';

interface InstalledWidget {
  slug: string;
  name: string;
  description?: string;
  version?: string;
}

interface WidgetRuntime {
  slug: string;
  name: string;
  version: string;
  permissions?: string[];
  html: string;
  file_contents?: Record<string, string>;
  fileContents?: Record<string, string>;
}

export interface IncubationPluginWidgetsProps {
  projectId: string;
  projectName: string;
  /** 蓝图里可公开给插件的只读字段（书名/频道/分类/简介等） */
  blueprintSummary?: Record<string, unknown>;
  currentStage?: string;
}

/** 把孵化阶段真实内容（草稿 + 分区字段 + 蓝图方向）整理成只读条目，不编造 */
function stageItems(
  project: IncubationProject | undefined,
  stage: IncubationStageKey,
  draftTitle: string,
  directionTitle: string,
  direction: string,
) {
  const items: Array<Record<string, unknown>> = [];
  const content = project?.stage_contents?.[stage];
  const push = (title: string, text: string) => {
    const trimmed = text.trim();
    if (!trimmed) return;
    const clipped = trimmed.slice(0, MAX_CONTEXT_ITEM_CHARS);
    items.push({
      id: `${stage}-${items.length}`,
      title,
      name: title,
      content: clipped,
      description: clipped,
      order: items.length,
    });
  };
  push(draftTitle, content?.draft || '');
  for (const [key, value] of Object.entries(content?.fields || {})) {
    push(key, String(value || ''));
  }
  push(directionTitle, direction || '');
  return items;
}

export function buildIncubationContextHandlers(
  projectId: string,
  projectName: string,
  projectContext: Record<string, unknown>,
  chapters: Array<Record<string, any>>,
  currentChapter: { id?: string; novelId?: string; title?: string; content?: string } | null,
): MicroPluginContextHandlers {
  // 调用时现取项目，保证拿到最新阶段内容与关联作品
  const resolve = () => useIncubationStore.getState().getProject(projectId);
  const linkedHandlers = (project: IncubationProject | undefined) =>
    project?.linked_novel_id
      ? buildNovelContextHandlers({
          novelId: project.linked_novel_id,
          novelTitle: project.blueprint?.title || projectName,
          novelSummary: project.blueprint?.intro || '',
          chapters,
          currentChapter,
          unboundMessage: '孵化项目尚未关联正式作品',
        })
      : null;

  return {
    getBook: () => ({ ...projectContext, linkedNovelId: resolve()?.linked_novel_id || null }),
    getCharacters: async () => {
      const project = resolve();
      const linked = linkedHandlers(project);
      if (linked?.getCharacters) return linked.getCharacters();
      const characters = stageItems(
        project,
        'characters',
        '核心人设（孵化阶段草稿）',
        '人物方向（蓝图摘要）',
        project?.blueprint?.character_direction || '',
      );
      return {
        characters,
        count: characters.length,
        truncated: false,
        degraded: true,
        note:
          characters.length > 0
            ? '孵化项目尚未关联正式作品，以下为孵化阶段人设内容，不是人物库条目'
            : '孵化项目尚未关联正式作品，且核心人设阶段还没有填写内容',
        source: 'incubation stage_contents.characters + blueprint.character_direction',
      };
    },
    getOutline: async () => {
      const project = resolve();
      const linked = linkedHandlers(project);
      if (linked?.getOutline) return linked.getOutline();
      const outlines = stageItems(
        project,
        'outline',
        '主线大纲（孵化阶段草稿）',
        '剧情方向（蓝图摘要）',
        project?.blueprint?.plot_direction || '',
      );
      return {
        outlines,
        count: outlines.length,
        truncated: false,
        degraded: true,
        note:
          outlines.length > 0
            ? '孵化项目尚未关联正式作品，以下为孵化阶段大纲内容，不是大纲库条目'
            : '孵化项目尚未关联正式作品，且主线大纲阶段还没有填写内容',
        source: 'incubation stage_contents.outline + blueprint.plot_direction',
      };
    },
    getStats: async () => {
      const project = resolve();
      const linked = linkedHandlers(project);
      if (linked?.getStats) return linked.getStats();
      throw new Error('孵化项目尚未关联正式作品，没有章节字数统计；孵化完成并关联作品后可用');
    },
    getForeshadows: async () => {
      const project = resolve();
      const linked = linkedHandlers(project);
      if (linked?.getForeshadows) return linked.getForeshadows();
      throw new Error('孵化项目尚未关联正式作品，读不到真书伏笔库；孵化完成并关联作品后可用（插件本地记录不受影响）');
    },
  };
}

const WidgetCard: React.FC<{
  widget: InstalledWidget;
  projectId: string;
  projectName: string;
  projectContext: Record<string, unknown>;
}> = ({ widget, projectId, projectName, projectContext }) => {
  const chapters = useNovelStore((s) => s.chapters);
  const currentChapter = useNovelStore((s) => s.currentChapter);
  const [runtime, setRuntime] = useState<WidgetRuntime | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorText, setErrorText] = useState('');
  const [nonce, setNonce] = useState(() => `inc_${Date.now()}`);

  const loadRuntime = useCallback(() => {
    setLoading(true);
    client
      .get(`/plugins/workbench/${encodeURIComponent(widget.slug)}/runtime`, { params: { slot: 'incubation_widget' } })
      .then((resp: any) => {
        setRuntime(unwrapData<WidgetRuntime>(resp) || null);
        setErrorText('');
      })
      .catch((err: any) => {
        setRuntime(null);
        setErrorText(err?.response?.data?.detail || err?.message || '小部件加载失败');
      })
      .finally(() => setLoading(false));
  }, [widget.slug]);

  useEffect(() => {
    loadRuntime();
  }, [loadRuntime]);

  const contextHandlers = useMemo<MicroPluginContextHandlers>(
    () =>
      buildIncubationContextHandlers(projectId, projectName, projectContext, chapters, currentChapter),
    [chapters, currentChapter, projectContext, projectId, projectName],
  );

  return (
    <div
      data-testid={`incubation-widget-${widget.slug}`}
      style={{
        border: '1px solid var(--ds-border)',
        borderRadius: 12,
        background: 'var(--ds-surface)',
        overflow: 'hidden',
        display: 'flex',
        flexDirection: 'column',
      }}
    >
      <div
        style={{
          padding: '8px 12px',
          borderBottom: '1px solid var(--ds-border)',
          display: 'flex',
          alignItems: 'center',
          gap: 8,
        }}
      >
        <strong style={{ fontSize: 13 }}>{widget.name}</strong>
        <Tag style={{ margin: 0, fontSize: 10 }}>孵化小部件</Tag>
        {(runtime?.permissions || []).map((perm) => (
          <Tag key={perm} color={perm === 'context.chapter.write' ? 'orange' : 'blue'} style={{ margin: 0, fontSize: 10 }} title={perm}>
            {microPluginPermissionLabel(perm)}
          </Tag>
        ))}
        {widget.version ? <Tag style={{ margin: 0, fontSize: 10 }}>v{widget.version}</Tag> : null}
        <Button
          size="small"
          type="text"
          icon={<ReloadOutlined />}
          aria-label={`刷新${widget.name}`}
          style={{ marginLeft: 'auto' }}
          onClick={() => { setNonce(`inc_${Date.now()}`); loadRuntime(); }}
        />
      </div>
      <div style={{ height: 320, minHeight: 0 }}>
        {loading ? (
          <div style={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
            <Spin size="small" />
          </div>
        ) : runtime ? (
          <MicroPluginHost
            pluginId={runtime.slug}
            title={runtime.name}
            html={runtime.html}
            fileContents={runtime.fileContents ?? runtime.file_contents ?? {}}
            permissions={runtime.permissions || []}
            novelContext={projectContext}
            contextHandlers={contextHandlers}
            mode="installed"
            nonce={nonce}
          />
        ) : (
          <div style={{ padding: 16, fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>
            小部件加载失败：{errorText || '请到插件工作台检查该插件'}
          </div>
        )}
      </div>
    </div>
  );
};

export const IncubationPluginWidgets: React.FC<IncubationPluginWidgetsProps> = ({
  projectId,
  projectName,
  blueprintSummary,
  currentStage,
}) => {
  const [widgets, setWidgets] = useState<InstalledWidget[]>([]);
  const [listError, setListError] = useState('');

  const load = useCallback(async () => {
    try {
      const resp: any = await client.get('/plugins/workbench/installed', {
        params: { slot: 'incubation_widget' },
      });
      const raw = unwrapData(resp);
      setWidgets(Array.isArray(raw) ? raw : []);
      setListError('');
    } catch (err: any) {
      setWidgets([]);
      setListError(err?.response?.data?.detail || err?.message || '孵化小部件清单加载失败');
    }
  }, []);

  useEffect(() => {
    void load();
    const onChanged = () => void load();
    window.addEventListener('libai:micro-plugins-changed', onChanged);
    return () => window.removeEventListener('libai:micro-plugins-changed', onChanged);
  }, [load]);

  const projectContext = useMemo<Record<string, unknown>>(
    () => ({
      kind: 'incubation_project',
      projectId,
      projectName,
      novelTitle: projectName,
      currentStage: currentStage || '',
      ...(blueprintSummary || {}),
    }),
    [blueprintSummary, currentStage, projectId, projectName],
  );

  if (widgets.length === 0) {
    return listError ? (
      <div style={{ padding: '8px 16px', fontSize: 12, color: 'var(--ds-text-secondary)' }}>
        孵化小部件加载失败：{listError}
      </div>
    ) : null;
  }

  return (
    <div
      data-testid="incubation-plugin-widgets"
      style={{ display: 'flex', flexDirection: 'column', gap: 12, padding: '12px 16px 16px' }}
    >
      {widgets.map((w) => (
        <WidgetCard
          key={w.slug}
          widget={w}
          projectId={projectId}
          projectName={projectName}
          projectContext={projectContext}
        />
      ))}
    </div>
  );
};

export default IncubationPluginWidgets;
