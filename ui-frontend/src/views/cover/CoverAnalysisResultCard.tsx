/**
 * CoverAnalysisResultCard - the single "analysis result" surface (T-265).
 *
 * Before: the analysis answer was three fields in a tiny div at the very
 * bottom of the right column, while the backend returns 8+ fields. Users
 * concluded "nothing came back".
 *
 * Now: one card directly under the reference-image area. It prints whatever
 * the backend returned (palette swatches with copy, every text field, keyword
 * tags, collapsible composition detail), marks missing fields with an em dash,
 * states the source honestly, and reveals itself after each analysis run.
 *
 * Every user-visible string comes from plainCopy.ts - this file must stay free
 * of CJK literals (asserted by tests).
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import type { CompositionData, StyleData } from '../../api/cover';
import {
  COVER_ANALYSIS_CARD_TITLE,
  COVER_ANALYSIS_COMPOSITION_FIELDS,
  COVER_ANALYSIS_COMPOSITION_TOGGLE,
  COVER_ANALYSIS_COPIED,
  COVER_ANALYSIS_COPY_HINT,
  COVER_ANALYSIS_EMPTY,
  COVER_ANALYSIS_KEYWORDS_LABEL,
  COVER_ANALYSIS_MISSING,
  COVER_ANALYSIS_PALETTE_LABEL,
  COVER_ANALYSIS_SOURCE_COLOR_STATS,
  COVER_ANALYSIS_SOURCE_VISION,
  COVER_ANALYSIS_TEXT_FIELDS,
  COVER_ANALYZE_COLOR_STATS_NOTICE,
} from '../../design-system/copy/plainCopy';
import './coverAnalysisCard.css';

/** Class kept on the card for the highlight window (see coverAnalysisCard.css). */
export const COVER_ANALYSIS_FLASH_CLASS = 'cover-analysis-card--flash';
/** How long the highlight stays before it is removed. */
export const COVER_ANALYSIS_FLASH_MS = 2000;

export type CoverAnalysisSource = 'vision' | 'color_stats' | '';

interface Props {
  style: StyleData | null;
  composition?: CompositionData | null;
  source: CoverAnalysisSource;
  /** Rendered from backend source + actual model name; falls back to plainCopy wording. */
  sourceLabel?: string;
  /** Bumped by CoverStudio on every successful analysis; drives scroll + flash. */
  revealToken?: number;
}

const cardStyle: CSSProperties = {
  marginTop: 8,
  marginBottom: 12,
  padding: '10px 12px',
  borderRadius: 'var(--ds-radius-card)',
  border: '1px solid var(--ds-accent)',
  background: 'var(--ds-surface)',
  boxSizing: 'border-box',
};

const sectionLabelStyle: CSSProperties = {
  display: 'block',
  fontSize: 11,
  fontWeight: 600,
  color: 'var(--ds-text-secondary)',
  marginTop: 8,
  marginBottom: 4,
};

const rowStyle: CSSProperties = {
  display: 'flex',
  gap: 8,
  alignItems: 'baseline',
  padding: '2px 0',
  fontSize: 12,
  lineHeight: 1.5,
};

const rowLabelStyle: CSSProperties = {
  flex: '0 0 auto',
  minWidth: 58,
  color: 'var(--ds-text-secondary)',
  fontSize: 11,
};

const rowValueStyle: CSSProperties = {
  flex: '1 1 auto',
  minWidth: 0,
  color: 'var(--ds-text-primary)',
  wordBreak: 'break-word',
};

const asRecord = (value: unknown): Record<string, unknown> =>
  value && typeof value === 'object' ? (value as Record<string, unknown>) : {};

/** Backend value -> one readable line; nothing readable becomes an em dash. */
const asText = (value: unknown): string => {
  if (Array.isArray(value)) {
    const parts = value
      .map((item) => (typeof item === 'string' ? item.trim() : ''))
      .filter((item) => item.length > 0);
    return parts.length > 0 ? parts.join(' / ') : COVER_ANALYSIS_MISSING;
  }
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  if (typeof value === 'string' && value.trim().length > 0) return value.trim();
  return COVER_ANALYSIS_MISSING;
};

const asList = (value: unknown): string[] =>
  Array.isArray(value)
    ? value.map((item) => (typeof item === 'string' ? item.trim() : '')).filter((item) => item.length > 0)
    : [];

export default function CoverAnalysisResultCard({ style, composition, source, sourceLabel: sourceLabelProp, revealToken = 0 }: Props) {
  const rootRef = useRef<HTMLDivElement>(null);
  const [flashing, setFlashing] = useState(false);
  const [copiedHex, setCopiedHex] = useState('');

  const styleRecord = asRecord(style);
  const compositionRecord = asRecord(composition);

  const palette = useMemo(() => asList(styleRecord.color_palette), [styleRecord.color_palette]);
  const keywords = useMemo(() => asList(styleRecord.style_keywords), [styleRecord.style_keywords]);

  const textRows = useMemo(
    () => COVER_ANALYSIS_TEXT_FIELDS.map((field) => ({
      key: field.key,
      label: field.label,
      value: asText(styleRecord[field.key]),
    })),
    [styleRecord],
  );

  const compositionRows = useMemo(
    () => COVER_ANALYSIS_COMPOSITION_FIELDS.map((field) => ({
      key: field.key,
      label: field.label,
      value: asText(compositionRecord[field.key]),
    })),
    [compositionRecord],
  );

  const hasComposition = useMemo(
    () => compositionRows.some((row) => row.value !== COVER_ANALYSIS_MISSING),
    [compositionRows],
  );

  const hasContent = useMemo(
    () => palette.length > 0
      || keywords.length > 0
      || textRows.some((row) => row.value !== COVER_ANALYSIS_MISSING)
      || hasComposition,
    [palette.length, keywords.length, textRows, hasComposition],
  );

  /* Scroll into view + highlight for two seconds after each analysis run. */
  useEffect(() => {
    if (revealToken <= 0) return;
    const el = rootRef.current;
    if (el && typeof el.scrollIntoView === 'function') {
      el.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
    setFlashing(true);
    const timer = setTimeout(() => setFlashing(false), COVER_ANALYSIS_FLASH_MS);
    return () => clearTimeout(timer);
  }, [revealToken]);

  const copyHex = useCallback(async (hex: string) => {
    try {
      await navigator.clipboard?.writeText(hex);
      setCopiedHex(hex);
    } catch (err) {
      console.warn('cover analysis swatch copy failed', err);
      setCopiedHex('');
    }
  }, []);

  if (!style) return null;

  const className = flashing ? `cover-analysis-card ${COVER_ANALYSIS_FLASH_CLASS}` : 'cover-analysis-card';

  /* Honest empty state: no shell, just the sentence (+ the way out). */
  if (!hasContent) {
    return (
      <div
        ref={rootRef}
        className={className}
        data-testid="cover-analysis-empty"
        style={{ ...cardStyle, borderStyle: 'dashed', borderColor: 'var(--ds-border)' }}
      >
        <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>{COVER_ANALYSIS_EMPTY}</span>
      </div>
    );
  }

  const sourceLabel = sourceLabelProp || (source === 'color_stats'
    ? COVER_ANALYSIS_SOURCE_COLOR_STATS
    : COVER_ANALYSIS_SOURCE_VISION);

  return (
    <div ref={rootRef} className={className} data-testid="cover-analysis-card" style={cardStyle}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <span data-testid="cover-analysis-title" style={{ fontSize: 13, fontWeight: 700, color: 'var(--ds-text-primary)' }}>
          {COVER_ANALYSIS_CARD_TITLE}
        </span>
        <span
          data-testid="cover-analysis-source"
          style={{
            fontSize: 10,
            lineHeight: '16px',
            padding: '0 6px',
            borderRadius: 'var(--ds-radius-pill)',
            color: source === 'color_stats' ? 'var(--ds-text-secondary)' : 'var(--ds-accent)',
            background: source === 'color_stats' ? 'var(--ds-warning-soft)' : 'var(--ds-accent-soft)',
          }}
        >
          {sourceLabel}
        </span>
      </div>

      {/* Palette: swatch + hex, click a swatch to copy its value */}
      <div data-testid="cover-analysis-palette">
        <span style={sectionLabelStyle}>{COVER_ANALYSIS_PALETTE_LABEL}</span>
        {palette.length === 0 ? (
          <span data-testid="cover-analysis-palette-empty" style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
            {COVER_ANALYSIS_MISSING}
          </span>
        ) : (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
            {palette.map((hex) => (
              <button
                key={hex}
                type="button"
                data-testid="cover-analysis-swatch"
                data-hex={hex}
                title={hex}
                onClick={() => { void copyHex(hex); }}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 5,
                  padding: '2px 6px 2px 2px',
                  borderRadius: 'var(--ds-radius-small)',
                  border: '1px solid var(--ds-border)',
                  background: 'var(--ds-canvas-secondary)',
                  cursor: 'pointer',
                  color: 'var(--ds-text-primary)',
                }}
              >
                <span
                  aria-hidden="true"
                  style={{
                    width: 16,
                    height: 16,
                    borderRadius: 'var(--ds-radius-small)',
                    border: '1px solid var(--ds-border)',
                    background: hex,
                  }}
                />
                <span style={{ fontSize: 10, fontFamily: 'var(--ds-font-mono)' }}>{hex}</span>
              </button>
            ))}
          </div>
        )}
        <span style={{ display: 'block', marginTop: 4, fontSize: 10, color: 'var(--ds-text-tertiary)' }}>
          {COVER_ANALYSIS_COPY_HINT}
          {copiedHex ? (
            <span data-testid="cover-analysis-copied" style={{ marginLeft: 6, color: 'var(--ds-success)' }}>
              {COVER_ANALYSIS_COPIED}
            </span>
          ) : null}
        </span>
      </div>

      {/* Every text field; a missing one is an em dash, never a disappearing row */}
      <div data-testid="cover-analysis-fields" style={{ marginTop: 4 }}>
        {textRows.map((row) => (
          <div key={row.key} data-testid={`cover-analysis-row-${row.key}`} style={rowStyle}>
            <span style={rowLabelStyle}>{row.label}</span>
            <span data-testid={`cover-analysis-value-${row.key}`} style={rowValueStyle}>{row.value}</span>
          </div>
        ))}
      </div>

      {/* Style keywords as tags */}
      <div data-testid="cover-analysis-keywords">
        <span style={sectionLabelStyle}>{COVER_ANALYSIS_KEYWORDS_LABEL}</span>
        {keywords.length === 0 ? (
          <span data-testid="cover-analysis-keywords-empty" style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
            {COVER_ANALYSIS_MISSING}
          </span>
        ) : (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {keywords.map((word) => (
              <span
                key={word}
                data-testid="cover-analysis-keyword"
                style={{
                  fontSize: 10,
                  padding: '1px 6px',
                  borderRadius: 'var(--ds-radius-pill)',
                  color: 'var(--ds-accent)',
                  background: 'var(--ds-accent-soft)',
                }}
              >
                {word}
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Composition sub-object, collapsed by default */}
      {hasComposition ? (
        <div data-testid="cover-analysis-composition" style={{ marginTop: 6 }}>
          <details>
            <summary
              data-testid="cover-analysis-composition-toggle"
              style={{ fontSize: 11, cursor: 'pointer', color: 'var(--ds-text-secondary)' }}
            >
              {COVER_ANALYSIS_COMPOSITION_TOGGLE(compositionRows.length)}
            </summary>
            <div data-testid="cover-analysis-composition-body" style={{ marginTop: 4 }}>
              {compositionRows.map((row) => (
                <div key={row.key} data-testid={`cover-analysis-comp-${row.key}`} style={rowStyle}>
                  <span style={rowLabelStyle}>{row.label}</span>
                  <span style={rowValueStyle}>{row.value}</span>
                </div>
              ))}
            </div>
          </details>
        </div>
      ) : null}

      {/* color_stats never pretends a model looked at the image */}
      {source === 'color_stats' ? (
        <span
          data-testid="cover-color-stats-notice"
          style={{ display: 'block', marginTop: 6, fontSize: 11, color: 'var(--ds-text-secondary)' }}
        >
          {COVER_ANALYZE_COLOR_STATS_NOTICE}
        </span>
      ) : null}
    </div>
  );
}
