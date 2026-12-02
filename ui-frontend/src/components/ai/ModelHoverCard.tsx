import React, { useEffect, useState } from 'react';
import type { ModelConfig } from '@/stores/useSettingsStore';
import { getModelReasoningOptions, hasDeclaredReasoningOptions } from '@/lib/reasoning';
import { lookupPresetContextWindow } from '@/data/providerPresets';
import { ensureContextCatalog, lookupModelsDevContext } from '@/lib/contextCatalog';

export interface ModelHoverCardProps {
  model: ModelConfig;
  isDark?: boolean;
  /**
   * 提供商展示名。由调用方从**供应商目录**（后端 GET /api/ai/providers）取来传进来；
   * 不传就显示标识本身。卡片自己不再持有名字表，也不为每次悬停多打一次目录请求（T-216）。
   */
  providerName?: string;
}

export const ModelHoverCard: React.FC<ModelHoverCardProps> = ({ model, isDark: _isDark = false, providerName }) => {
  const providerLabel = providerName || model.provider;

  // 输入能力标注
  const caps = model.capabilities || [];
  let inputLabel = '文本';
  if (caps.includes('image') && caps.includes('chat')) {
    inputLabel = '文本、图像';
  } else if (caps.includes('image')) {
    inputLabel = '生图提示词';
  } else if (caps.includes('video')) {
    inputLabel = '视频提示词';
  }

  // 推理能力标注（2026-10-22 对齐放宽后的语义：未声明的自定义模型也可选通用档位）
  const declared = hasDeclaredReasoningOptions(model);
  const reasoningLevels = getModelReasoningOptions(model);
  const reasoningLabel = declared
    ? (reasoningLevels.length > 0 ? `支持深度思考 (${reasoningLevels.join('/')})` : '支持深度思考')
    : '未声明 · 可选通用档位';

  // 上下文长度（T-219 四级来源，先准的、后旁的、都没有才说未知）：
  //   ① 模型自己声明的 contextWindow（可编辑，最权威）
  //   ② models.dev 目录（后端代理缓存 24h）
  //   ③ 内置模型目录（providerPresets.ts，与后端同值）
  //   ④ 都查不到 ⇒ 未知。绝不拿 maxTokens 冒充上下文——8,192 是输出预算，跟 512K 上下文两回事。
  const [, setCatalogTick] = useState(0);
  useEffect(() => {
    let alive = true;
    ensureContextCatalog().then((ok) => {
      if (ok && alive) setCatalogTick((t) => t + 1); // 目录异步到位后重查一次
    });
    return () => { alive = false; };
  }, []);
  const modelKey = model.model || model.id || '';
  // 声明值同样要过区间校验（与后端 MIN/MAX_DECLARED_CONTEXT_WINDOW 同口径）：
  // 越界的存量脏值不参与展示，继续往目录走。
  const declaredWindow =
    typeof model.contextWindow === 'number' && model.contextWindow >= 1000 && model.contextWindow <= 10_000_000
      ? model.contextWindow
      : undefined;
  const devWindow = lookupModelsDevContext(model.provider, modelKey)?.context;
  const builtinWindow = lookupPresetContextWindow(model.provider, modelKey);
  const contextTokens = declaredWindow ?? devWindow ?? builtinWindow;
  /** 窗口来源：声明 / 目录 / 未识别 —— 界面要说得清这个数字哪来的 */
  const windowSource: 'model' | 'catalog' | 'unknown' =
    declaredWindow ? 'model' : (devWindow ?? builtinWindow) ? 'catalog' : 'unknown';
  const windowSourceLabel = windowSource === 'model' ? '模型声明' : windowSource === 'catalog' ? '目录' : '未识别';
  const contextFormatted = contextTokens
    ? (contextTokens >= 1000 ? contextTokens.toLocaleString() : `${contextTokens}`)
    : '未知';
  const maxTokensFormatted = model.maxTokens ? model.maxTokens.toLocaleString() : '未知';

  const bg = 'var(--ds-surface-card)';
  const border = '1px solid var(--ds-border-subtle)';
  const textLabel = 'var(--ds-text-secondary)';
  const textValue = 'var(--ds-text-primary)';
  const shadow = 'var(--ds-shadow-dropdown)';

  return (
    <div
      style={{
        width: 250,
        padding: '12px 14px',
        backgroundColor: bg,
        border,
        borderRadius: 8,
        boxShadow: shadow,
        fontSize: 12,
        lineHeight: 1.8,
        color: textValue,
        pointerEvents: 'none',
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
        <span style={{ color: textLabel, flexShrink: 0, marginRight: 12 }}>模型</span>
        <span
          style={{
            fontWeight: 600,
            color: textValue,
            textAlign: 'right',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
          title={model.name || model.model}
        >
          {model.name || model.model}
        </span>
      </div>

      <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
        <span style={{ color: textLabel, flexShrink: 0, marginRight: 12 }}>提供商</span>
        <span style={{ fontWeight: 500, color: textValue, textAlign: 'right' }}>
          {providerLabel}
        </span>
      </div>

      <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
        <span style={{ color: textLabel, flexShrink: 0, marginRight: 12 }}>输入</span>
        <span style={{ color: textValue, textAlign: 'right' }}>
          {inputLabel}
        </span>
      </div>

      <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
        <span style={{ color: textLabel, flexShrink: 0, marginRight: 12 }}>思考强度</span>
        <span
          style={{
            color: declared ? 'var(--ds-success)' : textLabel,
            fontWeight: declared ? 500 : 400,
            textAlign: 'right',
          }}
        >
          {reasoningLabel}
        </span>
      </div>

      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
        <span style={{ color: textLabel, flexShrink: 0, marginRight: 12 }}>上下文</span>
        <span style={{ fontFamily: 'monospace', color: textValue, textAlign: 'right' }}>
          {contextFormatted}
          {/* 来源贴在读数后面（不另起一行：卡片高度被下拉定位常量量过） */}
          <span
            data-testid="hover-context-source"
            data-source={windowSource}
            style={{ marginLeft: 6, fontFamily: 'inherit', fontSize: 11, color: textLabel }}
          >
            {contextTokens ? windowSourceLabel : ''}
          </span>
        </span>
      </div>

      <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 4 }}>
        <span style={{ color: textLabel, flexShrink: 0, marginRight: 12 }}>输出上限</span>
        <span style={{ fontFamily: 'monospace', color: textValue, textAlign: 'right' }}>
          {maxTokensFormatted}
        </span>
      </div>
    </div>
  );
};
