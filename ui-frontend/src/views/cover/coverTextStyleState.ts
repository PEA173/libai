/**
 * T-313 - cover text style state: three independent color layers plus the
 * live hint bars that sit on top of them.
 *
 * Pure data/logic only (no React, no DOM): the panel is a thin shell, and every
 * judgement here comes from the T-281 pure functions instead of being re-derived.
 *
 * Layer order is the one the user fixed: main title > label > author name.
 */
import {
  COVER_TEXT_GENRES,
  checkGenreSignal,
  checkTextHierarchy,
  hexColor,
  resolveGenreId,
  suggestReadability,
  type CoverLabelPair,
  type CoverReadabilityTechniqueId,
  type CoverTextGenreId,
  type TextPaletteRecommendation,
} from './coverTextStyleSpecs';
import {
  DEFAULT_COVER_CATEGORY,
  DEFAULT_COVER_PLATFORM,
  type CoverTextPlatformId,
} from './coverCategoryPalette';
import { lookupPlatformCategoryPalette } from './coverPlatformPaletteData';
import {
  COVER_TEXT_GENRE_WARN_LEAD,
  COVER_TEXT_HIERARCHY_WARN,
  COVER_TEXT_LABEL_PRESET_RED,
  COVER_TEXT_LABEL_PRESET_YELLOW,
} from '../../design-system/copy/plainCopy';

/** No sample available (no image yet) - assume a dark cover, the market default. */
export const DEFAULT_BACKGROUND_LUMINANCE = 0.08;
/** Stroke width is relative to the glyph size so it scales with the canvas. */
export const DEFAULT_STROKE_WIDTH = 0.08;
export const MIN_STROKE_WIDTH = 0.02;
export const MAX_STROKE_WIDTH = 0.2;
export const DEFAULT_SCRIM_OPACITY = 0.45;
export const MIN_SCRIM_OPACITY = 0.1;
export const MAX_SCRIM_OPACITY = 0.85;
/** Fixed slot counts keep a 320px panel on the same grid for every genre. */
export const MAIN_TITLE_SLOT_COUNT = 4;
export const AUTHOR_SLOT_COUNT = 3;
export const LABEL_SLOT_COUNT = 3;
export const DEFAULT_GENRE: CoverTextGenreId = 'xuanhuan';

export interface CoverTextStyleState {
  /** Platform for category options (fanqie / qimao / qidian / jinjiang / 17k / zongheng / feilu). */
  platform?: CoverTextPlatformId;
  /**
   * T-424: the channel category the user picked - a category name from the
   * platform ranking table (list + channel split come from coverCategoryPalette,
   * which mirrors the backend category table verbatim).
   */
  category: string;
  /** Genre drive for the palette, derived from `category`; any string resolveGenreId understands. */
  genre: string;
  mainTitleColor: string;
  labelBgColor: string;
  labelFgColor: string;
  authorColor: string;
  stroke: boolean;
  strokeWidth: number;
  glow: boolean;
  scrim: boolean;
  scrimOpacity: number;
  backgroundLuminance: number;
}

/**
 * Defaults are deliberately plain: white title, dark red label, neutral grey
 * author name. They are a starting point, not a recommendation - the palette
 * button is what writes a genre-specific set.
 */
export const DEFAULT_COVER_TEXT_STYLE: CoverTextStyleState = {
  platform: DEFAULT_COVER_PLATFORM,
  category: DEFAULT_COVER_CATEGORY,
  genre: DEFAULT_GENRE,
  mainTitleColor: hexColor('FFFFFF'),
  labelBgColor: hexColor('8B1A1A'),
  labelFgColor: hexColor('FFFFFF'),
  authorColor: hexColor('A8A8A8'),
  stroke: true,
  strokeWidth: DEFAULT_STROKE_WIDTH,
  glow: false,
  scrim: false,
  scrimOpacity: DEFAULT_SCRIM_OPACITY,
  backgroundLuminance: DEFAULT_BACKGROUND_LUMINANCE,
};

/** resolveGenreId throws on unknown input; the panel must never crash on a stale value. */
export function safeGenreId(genre: string): CoverTextGenreId {
  try {
    return resolveGenreId(genre);
  } catch {
    return DEFAULT_GENRE;
  }
}

export interface GenreOption {
  /** resolveGenreId accepts the id itself, so the select value stays machine-safe. */
  value: CoverTextGenreId;
  label: string;
  hint: string;
}

export function genreOptions(): readonly GenreOption[] {
  return Object.values(COVER_TEXT_GENRES).map((spec) => ({
    value: spec.id,
    label: spec.genreLabel,
    hint: spec.signalHint,
  }));
}

export interface TextLayerColorOptions {
  mainTitle: readonly string[];
  label: readonly CoverLabelPair[];
  authorName: readonly string[];
}

function uniqueColors(colors: readonly string[]): readonly string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const color of colors) {
    const key = color.toUpperCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(color);
  }
  return out;
}

/**
 * Recommended swatches per layer: when platform is given, pulls calibrated swatches
 * from real platform ranking cover datasets; otherwise falls back to genre schemes.
 * Main title keeps a fixed slot count so the row never reflows between genres/platforms.
 */
export function layerColorOptions(
  genre: string,
  platform?: CoverTextPlatformId,
  category?: string,
): TextLayerColorOptions {
  const genreId = safeGenreId(genre);
  const spec = COVER_TEXT_GENRES[genreId];
  if (platform) {
    const calibrated = lookupPlatformCategoryPalette(platform, genreId, category);
    const mainTitle = uniqueColors([
      ...calibrated.mainTitle,
      ...spec.schemes[0].mainTitle,
      hexColor('FFFFFF'),
      hexColor('000000'),
    ]).slice(0, MAIN_TITLE_SLOT_COUNT);
    const authorName = uniqueColors([
      ...calibrated.authorName,
      ...spec.authorName,
    ]).slice(0, AUTHOR_SLOT_COUNT);
    return {
      mainTitle,
      label: spec.label.slice(0, LABEL_SLOT_COUNT),
      authorName,
    };
  }
  const mainTitle = uniqueColors([
    ...spec.schemes[0].mainTitle,
    ...spec.mainTitle,
    hexColor('FFFFFF'),
    hexColor('000000'),
  ]).slice(0, MAIN_TITLE_SLOT_COUNT);
  return {
    mainTitle,
    label: spec.label.slice(0, LABEL_SLOT_COUNT),
    authorName: spec.authorName.slice(0, AUTHOR_SLOT_COUNT),
  };
}

export type LabelPresetId = 'redWhite' | 'yellowBlack';

export interface LabelPreset {
  id: LabelPresetId;
  label: string;
  bg: string;
  fg: string;
}

/** The two one-click pairs the genre data itself uses for labels. */
export const LABEL_PRESETS: readonly LabelPreset[] = [
  { id: 'redWhite', label: COVER_TEXT_LABEL_PRESET_RED, bg: hexColor('8B1A1A'), fg: hexColor('FFFFFF') },
  { id: 'yellowBlack', label: COVER_TEXT_LABEL_PRESET_YELLOW, bg: hexColor('FFD700'), fg: hexColor('1A1208') },
];

/** The only fields a palette recommendation is allowed to write. */
export interface PalettePatch {
  mainTitleColor: string;
  labelBgColor: string;
  labelFgColor: string;
  authorColor: string;
}

export function palettePatchFromRecommendation(rec: TextPaletteRecommendation): PalettePatch {
  return {
    mainTitleColor: rec.mainTitle,
    labelBgColor: rec.label.bg,
    labelFgColor: rec.label.fg,
    authorColor: rec.authorName,
  };
}

export function withPalette(state: CoverTextStyleState, patch: PalettePatch): CoverTextStyleState {
  return { ...state, ...patch };
}

export interface TextHint {
  readonly text: string;
}

export interface ReadabilityHint {
  readonly technique: CoverReadabilityTechniqueId;
  readonly text: string;
}

/**
 * Only failing checks produce a hint: a passing check says nothing, per the
 * "don't nag when it's fine" rule.
 */
export interface TextStyleHints {
  readonly hierarchy: TextHint | null;
  readonly genre: TextHint | null;
  readonly readability: readonly ReadabilityHint[];
}

export function textStyleHints(state: CoverTextStyleState): TextStyleHints {
  const hierarchy = checkTextHierarchy({
    mainTitleColor: state.mainTitleColor,
    authorNameColor: state.authorColor,
    label: { bg: state.labelBgColor, fg: state.labelFgColor },
    backgroundLuminance: state.backgroundLuminance,
  });
  const genre = checkGenreSignal(state.genre, {
    mainTitleColor: state.mainTitleColor,
    backgroundLuminance: state.backgroundLuminance,
  });
  const readability = suggestReadability({
    backgroundLuminance: state.backgroundLuminance,
    hasStroke: state.stroke,
    hasGlow: state.glow,
    hasDarkScrim: state.scrim,
  });
  return {
    hierarchy: hierarchy.ok ? null : { text: COVER_TEXT_HIERARCHY_WARN + hierarchy.hint },
    genre: genre.ok ? null : { text: COVER_TEXT_GENRE_WARN_LEAD + genre.hint },
    readability: readability.suggestions.map((text, index) => ({
      technique: readability.missing[index],
      text,
    })),
  };
}

/** One-click repair: turn the missing technique on, nothing else. */
export function techniqueFix(
  technique: CoverReadabilityTechniqueId,
): Partial<CoverTextStyleState> {
  if (technique === 'stroke') return { stroke: true };
  if (technique === 'glow') return { glow: true };
  if (technique === 'darkScrim') return { scrim: true };
  return {};
}

export function clampNumber(value: number, min: number, max: number, fallback: number): number {
  if (!Number.isFinite(value)) return fallback;
  return Math.min(max, Math.max(min, value));
}
