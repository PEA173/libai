/**
 * CoverPanel - 封面制作（书名与简介合并阶段内）
 *
 * - 前置门禁：必须已有书名 + 已填作者名（禁用 + Tooltip 提示，与 checkStagePrereqs 同风格）；
 * - 作者名跨项目记忆：写入 localStorage「lizuihaoshi_author_name」，
 *   新建孵化项目时由 createEmptyProject 自动带入，随时可改；
 * - 复用封面创作 V2 全栈：/cover/director（孵化蓝图模式）→ /cover/generate-v2（600×800）；
 * - AI 只出底图，书名/作者名由前端 Canvas 叠加（cover.py 硬性原则）；
 * - 封面结果持久化到 stage_contents.title.fields，刷新不丢。
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Button, Input, Tag, Tooltip, message } from 'antd';
import {
  PictureOutlined,
  DownloadOutlined,
  SaveOutlined,
  ReloadOutlined,
  CheckCircleOutlined,
} from '@ant-design/icons';
import type { IncubationProject } from '@/types/incubation';
import { preferredSize } from '@/views/cover/coverPlatformSpecs';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { AUTHOR_MEMORY_KEY } from '@/stores/useIncubationStore';
import {
  coverDirector,
  generateCoverV2,
  type CoverConcept,
} from '@/api/cover';

interface CoverPanelProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

/* 尺寸取平台注册表番茄导出规格（唯一真源），不在此再写一份 600×800（批2D） */
const FANQIE_SIZE = preferredSize('fanqie');
const CANVAS_W = FANQIE_SIZE.width;
const CANVAS_H = FANQIE_SIZE.height;

export const CoverPanel: React.FC<CoverPanelProps> = ({ project, isDark: _isDark, autoSave }) => {
  const fields = project.stage_contents.title?.fields ?? {};
  const hasTitle = !!project.blueprint.title.trim();
  const savedAuthor = project.blueprint.author || '';

  const [author, setAuthor] = useState(savedAuthor);
  const [concepts, setConcepts] = useState<CoverConcept[]>(() =>
    ((project.ai_content as Record<string, any> | undefined)?.cover_concepts ?? []) as CoverConcept[],
  );
  const [conceptLoading, setConceptLoading] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [activeConceptTitle, setActiveConceptTitle] = useState('');
  const [savedUrl, setSavedUrl] = useState(fields.cover_image_url || '');
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  // 蓝图外部写入（如其他面板改了作者名）后回填
  useEffect(() => {
    setAuthor(project.blueprint.author || '');
  }, [project.blueprint.author]);

  // 恢复已保存封面
  useEffect(() => {
    setSavedUrl(fields.cover_image_url || '');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fields.cover_image_url]);

  /** 作者名修改：随蓝图持久化 + 跨项目记忆 */
  const handleAuthorChange = (v: string) => {
    setAuthor(v);
    try {
      localStorage.setItem(AUTHOR_MEMORY_KEY, v.trim());
    } catch {
      /* ignore */
    }
    autoSave.schedule({ blueprint: { author: v } });
  };

  /** Canvas 叠加书名 + 作者名（AI 底图 + 前端文字，cover.py 硬性原则） */
  const drawCover = useCallback((url: string, title: string, authorName: string) => {
    if (!url) return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => {
      canvas.width = CANVAS_W;
      canvas.height = CANVAS_H;
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      // 底图按 3:4 居中裁切铺满
      const scale = Math.max(CANVAS_W / img.naturalWidth, CANVAS_H / img.naturalHeight);
      const dw = img.naturalWidth * scale;
      const dh = img.naturalHeight * scale;
      ctx.drawImage(img, (CANVAS_W - dw) / 2, (CANVAS_H - dh) / 2, dw, dh);
      // 底部渐变压暗，保证文字可读（番茄规范：核心信息清晰、对比度足够）
      const toRgba = (r: number, g: number, b: number, a: number) => `rgba(${r},${g},${b},${a})`;
      const grad = ctx.createLinearGradient(0, CANVAS_H * 0.55, 0, CANVAS_H);
      grad.addColorStop(0, toRgba(0, 0, 0, 0));
      grad.addColorStop(1, toRgba(0, 0, 0, 0.55));
      ctx.fillStyle = grad;
      ctx.fillRect(0, CANVAS_H * 0.55, CANVAS_W, CANVAS_H * 0.45);
      // 书名（字号 > 作者名，官方规范）
      const titleSize = Math.round(CANVAS_W * 0.072);
      const titleY = CANVAS_H * 0.78;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      // 书名过长时降字号（一行放不下拆两行）
      ctx.font = `bold ${titleSize}px "PingFang SC", "Microsoft YaHei", sans-serif`;
      const maxTextW = CANVAS_W * 0.88;
      let drawTitle = title;
      let useSize = titleSize;
      if (ctx.measureText(drawTitle).width > maxTextW) {
        useSize = Math.round(titleSize * 0.72);
        ctx.font = `bold ${useSize}px "PingFang SC", "Microsoft YaHei", sans-serif`;
      }
      if (ctx.measureText(drawTitle).width > maxTextW && drawTitle.length > 8) {
        // 极长书名拆两行
        const mid = Math.ceil(drawTitle.length / 2);
        const lines = [drawTitle.slice(0, mid), drawTitle.slice(mid)];
        lines.forEach((line, i) => {
          ctx.strokeStyle = toRgba(0, 0, 0, 0.8);
          ctx.lineWidth = Math.round(useSize * 0.08);
          ctx.strokeText(line, CANVAS_W / 2, titleY - useSize * 0.65 + i * useSize * 1.25);
          ctx.fillStyle = 'white';
          ctx.fillText(line, CANVAS_W / 2, titleY - useSize * 0.65 + i * useSize * 1.25);
        });
      } else {
        ctx.strokeStyle = toRgba(0, 0, 0, 0.8);
        ctx.lineWidth = Math.round(useSize * 0.08);
        ctx.strokeText(drawTitle, CANVAS_W / 2, titleY);
        ctx.fillStyle = 'white';
        ctx.fillText(drawTitle, CANVAS_W / 2, titleY);
      }
      // 作者名
      if (authorName.trim()) {
        const authorSize = Math.round(CANVAS_W * 0.035);
        const authorY = CANVAS_H * 0.87;
        ctx.font = `${authorSize}px "PingFang SC", "Microsoft YaHei", sans-serif`;
        ctx.strokeStyle = toRgba(0, 0, 0, 0.6);
        ctx.lineWidth = Math.round(authorSize * 0.08);
        ctx.strokeText(authorName.trim(), CANVAS_W / 2, authorY);
        ctx.globalAlpha = 0.9;
        ctx.fillStyle = 'white';
        ctx.fillText(authorName.trim(), CANVAS_W / 2, authorY);
        ctx.globalAlpha = 1;
      }
    };
    img.onerror = () => {
      message.error('封面底图加载失败');
    };
    img.src = url;
  }, []);

  // 生成完成后/恢复保存封面后重绘
  useEffect(() => {
    if (savedUrl && project.blueprint.title) {
      drawCover(savedUrl, project.blueprint.title, author);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [savedUrl, project.blueprint.title, author, drawCover]);

  /** AI Director：基于孵化蓝图生成视觉概念 */
  const handleDirector = async () => {
    setConceptLoading(true);
    setConcepts([]);
    try {
      const res = await coverDirector({
        gender:
          project.blueprint.channel === 'male'
            ? 'male'
            : project.blueprint.channel === 'female'
              ? 'female'
              : 'neutral',
        num_concepts: 4,
        incubation: {
          title: project.blueprint.title,
          category: project.blueprint.category,
          genres: project.blueprint.core_genres,
          tags: project.blueprint.key_tags,
          intro: project.blueprint.intro,
          channel: project.blueprint.channel || '',
        },
      });
      const nextConcepts = res.data?.concepts ?? [];
      setConcepts(nextConcepts);
      // 概念即时落盘，刷新恢复（此前纯本地 state，刷新全丢）
      if (nextConcepts.length) {
        autoSave.schedule(
          { ai_content: { cover_concepts: nextConcepts as unknown as Array<Record<string, unknown>> } },
          { flush: true },
        );
      }
      if (!nextConcepts.length) message.warning('未生成可用概念，请重试');
    } catch (e: any) {
      message.error(`封面概念生成失败：${e?.response?.data?.detail || e?.message || '未知错误'}`);
    } finally {
      setConceptLoading(false);
    }
  };

  /** 选定概念 → text2img 出底图 */
  const handleGenerate = async (concept: CoverConcept) => {
    setGenerating(true);
    setActiveConceptTitle(concept.title);
    try {
      const res = await generateCoverV2({
        concept,
        width: CANVAS_W,
        height: CANVAS_H,
        quality: 'standard',
      });
      const url = res.data?.image_url;
      if (!url) throw new Error('后端未返回图片地址');
      setSavedUrl(url);
      drawCover(url, project.blueprint.title, author);
      message.success('封面已生成，确认效果后点击「保存到项目」');
    } catch (e: any) {
      message.error(`封面生成失败：${e?.response?.data?.detail || e?.message || '未知错误'}`);
    } finally {
      setGenerating(false);
    }
  };

  /** 保存到项目：随 stage_contents.title.fields 持久化 */
  const handleSave = () => {
    if (!savedUrl) return;
    autoSave.schedule(
      {
        stage_contents: {
          ...project.stage_contents,
          title: {
            ...project.stage_contents.title,
            fields: {
              ...fields,
              cover_image_url: savedUrl,
              cover_author: author.trim(),
              cover_concept: activeConceptTitle || fields.cover_concept || '',
            },
          },
        },
      },
      { flush: true }
    );
    message.success('封面已保存到项目');
  };

  /** 下载含文字的成品封面 */
  const handleDownload = () => {
    const canvas = canvasRef.current;
    if (!canvas || !savedUrl) return;
    try {
      const link = document.createElement('a');
      link.download = `cover-${project.blueprint.title || Date.now()}.png`;
      link.href = canvas.toDataURL('image/png');
      link.click();
    } catch {
      message.error('导出失败（图片跨域受限），请右键另存底图');
    }
  };

  const gateOk = hasTitle && !!author.trim();

  const panelStyle: React.CSSProperties = {
    borderRadius: 12,
    border: '1px solid var(--ds-border)',
    background: 'var(--ds-surface)',
    padding: 16,
    display: 'flex',
    flexDirection: 'column',
    gap: 12,
  };

  return (
    <div style={panelStyle}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
        <PictureOutlined style={{ color: 'var(--ds-accent)' }} />
        <span style={{ fontSize: 13.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
          封面制作
        </span>
        <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
          AI 出底图，书名与作者名由排版叠加（按番茄 600×800 导出；其它平台尺寸去封面创作页按平台导出）
        </span>
        {savedUrl && fields.cover_image_url === savedUrl ? (
          <Tag color="green" icon={<CheckCircleOutlined />}>
            已保存到项目
          </Tag>
        ) : savedUrl ? (
          <Tag color="orange">已生成底图，未保存</Tag>
        ) : null}
      </div>

      {/* 作者名（跨项目记忆） */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <span style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)', flexShrink: 0 }}>
          作者名
        </span>
        <Input
          size="small"
          value={author}
          maxLength={20}
          placeholder="输入作者名（自动记忆，下个项目不用重填）"
          onChange={(e) => handleAuthorChange(e.target.value)}
          style={{ width: 260 }}
        />
      </div>

      {/* 前置门禁提示 */}
      {!gateOk && (
        <div
          style={{
            fontSize: 12,
            color: 'var(--ds-warning)',
            background: 'var(--ds-warning-soft)',
            borderRadius: 8,
            padding: '8px 10px',
          }}
        >
          {!hasTitle && '① 请先完成书名（手动输入或 AI 生成）；'}
          {!author.trim() && '② 请填写作者名。两项就绪后即可生成封面概念。'}
        </div>
      )}

      {/* 概念生成入口 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <Tooltip title={gateOk ? 'AI 基于书名/分类/流派/标签/简介 生成 4 个差异化视觉概念' : '需先完成书名并填写作者名'}>
          <Button
            type="primary"
            icon={<PictureOutlined />}
            loading={conceptLoading}
            disabled={!gateOk}
            onClick={handleDirector}
            style={{ borderRadius: 8 }}
          >
            {concepts.length > 0 ? '重新生成概念' : '生成封面概念'}
          </Button>
        </Tooltip>
        {concepts.length > 0 && (
          <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
            点选一个概念出图；不满意可「重新生成概念」换一批
          </span>
        )}
      </div>

      {/* 概念卡片 */}
      {conceptLoading && (
        <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', padding: '8px 0' }}>
          AI 正在按题材/流派/标签设计封面概念…
        </div>
      )}
      {concepts.length > 0 && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(250px, 1fr))', gap: 8 }}>
          {concepts.map((c) => (
            <div
              key={c.concept_id}
              style={{
                borderRadius: 10,
                border: '1px solid var(--ds-border)',
                padding: 10,
                display: 'flex',
                flexDirection: 'column',
                gap: 6,
                background: 'var(--ds-surface-hover)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                  {c.title}
                </span>
                <Tag style={{ fontSize: 10.5, marginRight: 0 }}>
                  {{ character: '人物', scene: '场景', conflict: '冲突', concept: '意象' }[c.concept_type] || c.concept_type}
                </Tag>
                {(c.color_palette || []).slice(0, 3).map((hex, i) => (
                  <span key={i} style={{ width: 12, height: 12, borderRadius: 3, background: hex, display: 'inline-block', border: '1px solid var(--ds-border)' }} />
                ))}
              </div>
              <div style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)', lineHeight: 1.5 }}>
                {c.rationale || c.visual_story}
              </div>
              <Button
                size="small"
                type="dashed"
                loading={generating && activeConceptTitle === c.title}
                disabled={generating && activeConceptTitle !== c.title}
                onClick={() => handleGenerate(c)}
              >
                用这个概念出图
              </Button>
            </div>
          ))}
        </div>
      )}

      {/* 封面预览 + 操作 */}
      {savedUrl && (
        <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', alignItems: 'flex-start' }}>
          <canvas
            ref={canvasRef}
            style={{
              width: 180,
              height: 240,
              borderRadius: 8,
              border: '1px solid var(--ds-border)',
              background: 'var(--ds-surface-hover)',
            }}
          />
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <Button size="small" icon={<SaveOutlined />} onClick={handleSave}>
              保存到项目
            </Button>
            <Button size="small" icon={<DownloadOutlined />} onClick={handleDownload}>
              下载封面
            </Button>
            <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', maxWidth: 200 }}>
              保存后刷新不丢；换概念/重新生成会覆盖当前预览，记得保存满意的版本。
            </span>
          </div>
        </div>
      )}

      {/* 空态占位（紧凑，不占大面积） */}
      {!savedUrl && !conceptLoading && concepts.length === 0 && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
          <ReloadOutlined style={{ fontSize: 11 }} />
          尚未生成封面。完成书名与作者名后，点「生成封面概念」开始。
        </div>
      )}
    </div>
  );
};

export default CoverPanel;
