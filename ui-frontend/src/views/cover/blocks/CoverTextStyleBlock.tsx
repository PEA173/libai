/**
 * CoverTextStyleBlock - T-313: three independent text color layers
 * (main title / label / author name) plus the live hint bars.
 *
 * Copy lives in plainCopy; this file must stay CJK-free. Every judgement
 * (hierarchy, genre signal, readability) is delegated to the T-281 pure
 * functions through coverTextStyleState, so the panel only renders verdicts.
 */
import React, { useState } from 'react';
import { Button, Slider, Switch, Typography } from 'antd';
import type { CoverBlockTheme } from './blockTheme';
import {
  COVER_TEXT_CATEGORY_OTHER_CHANNEL,
  COVER_TEXT_CHANNEL_FEMALE,
  COVER_TEXT_CHANNEL_MALE,
  COVER_TEXT_FIX_BUTTON,
  COVER_TEXT_GLOW,
  COVER_TEXT_GENRE_LABEL,
  COVER_TEXT_PLATFORM_LABEL,
  COVER_TEXT_SCRIM,
  COVER_TEXT_SCRIM_OPACITY,
  COVER_TEXT_STROKE,
  COVER_TEXT_STROKE_WIDTH,
} from '../../../design-system/copy/plainCopy';
import {
  COVER_TEXT_PLATFORMS,
  DEFAULT_COVER_PLATFORM,
  categoriesOfPlatformChannel,
  channelOfCategory,
  isCategoryInChannel,
  paletteGenreOf,
  type CoverChannelId,
  type CoverTextPlatformId,
} from '../coverCategoryPalette';
import {
  MAX_SCRIM_OPACITY,
  MAX_STROKE_WIDTH,
  MIN_SCRIM_OPACITY,
  MIN_STROKE_WIDTH,
  techniqueFix,
  textStyleHints,
  type CoverTextStyleState,
} from '../coverTextStyleState';

const { Text } = Typography;

export interface CoverTextStyleBlockProps {
  theme: CoverBlockTheme;
  value: CoverTextStyleState;
  onChange: (patch: Partial<CoverTextStyleState>) => void;
}

const rowStyle: React.CSSProperties = {
  display: 'flex',
  flexWrap: 'wrap',
  alignItems: 'center',
  gap: 6,
  marginBottom: 8,
  minWidth: 0,
};

const rowLabelStyle: React.CSSProperties = {
  fontSize: 11,
  minWidth: 56,
  whiteSpace: 'normal',
};

/** Two channels = two tabs; labels come from plainCopy (this file stays CJK-free) */
const CHANNEL_TABS: readonly { id: CoverChannelId; label: string }[] = [
  { id: 'male', label: COVER_TEXT_CHANNEL_MALE },
  { id: 'female', label: COVER_TEXT_CHANNEL_FEMALE },
];

const channelTabsStyle: React.CSSProperties = {
  display: 'flex',
  flex: '1 1 140px',
  gap: 4,
  minWidth: 0,
};

const channelTabStyle = (active: boolean, theme: CoverBlockTheme): React.CSSProperties => ({
  flex: '1 1 0',
  minWidth: 0,
  padding: '2px 0',
  fontSize: 11,
  lineHeight: 1.5,
  cursor: 'pointer',
  borderRadius: 6,
  border: '1px solid ' + (active ? theme.accent : theme.panelBorder),
  background: active ? theme.softBg : 'transparent',
  color: active ? theme.textPrimary : theme.textSecondary,
});

/** Category chips: wrap inside the narrow panel, never overflow horizontally */
const genreChipsStyle: React.CSSProperties = {
  display: 'flex',
  flexWrap: 'wrap',
  gap: 4,
  marginBottom: 8,
  minWidth: 0,
};

const genreChipStyle = (active: boolean, theme: CoverBlockTheme): React.CSSProperties => ({
  maxWidth: '100%',
  padding: '2px 8px',
  fontSize: 11,
  lineHeight: 1.5,
  textAlign: 'left',
  cursor: 'pointer',
  borderRadius: 999,
  whiteSpace: 'normal',
  wordBreak: 'break-word',
  border: '1px solid ' + (active ? theme.accent : theme.panelBorder),
  background: active ? theme.accent : 'transparent',
  color: active ? theme.bg : theme.textPrimary,
});

const hintBarStyle = (screen: string): React.CSSProperties => ({
  display: 'flex',
  flexWrap: 'wrap',
  alignItems: 'center',
  gap: 6,
  marginBottom: 6,
  padding: '6px 8px',
  borderRadius: 6,
  border: '1px solid ' + screen,
  fontSize: 11,
  lineHeight: 1.5,
  minWidth: 0,
  whiteSpace: 'normal',
  wordBreak: 'break-word',
});

export const CoverTextStyleBlock: React.FC<CoverTextStyleBlockProps> = ({
  theme,
  value,
  onChange,
}) => {
  const hints = textStyleHints(value);
  const platform: CoverTextPlatformId = value.platform ?? DEFAULT_COVER_PLATFORM;
  /**
   * Channel is UI-only state: seeded from the selected category, and switching it
   * never rewrites the selection (no storage, no request field).
   */
  const [channel, setChannel] = useState<CoverChannelId>(() => channelOfCategory(value.category, platform));
  const categories = categoriesOfPlatformChannel(platform, channel);
  const selectedChannel = channelOfCategory(value.category, platform);
  const selectedOutside = !isCategoryInChannel(value.category, channel, platform);
  const selectedChannelLabel =
    selectedChannel === 'male' ? COVER_TEXT_CHANNEL_MALE : COVER_TEXT_CHANNEL_FEMALE;

  const handlePlatformChange = (nextPlatform: CoverTextPlatformId) => {
    if (nextPlatform === platform) return;
    const nextCats = categoriesOfPlatformChannel(nextPlatform, channel);
    if (nextCats.includes(value.category)) {
      onChange({ platform: nextPlatform });
      return;
    }
    const first = nextCats[0] ?? '';
    onChange({
      platform: nextPlatform,
      category: first,
      genre: paletteGenreOf(first),
    });
  };

  return (
    <div data-testid="cover-text-style" style={{ display: 'flex', flexDirection: 'column', minWidth: 0 }}>
      <div style={rowStyle}>
        <Text style={rowLabelStyle}>{COVER_TEXT_PLATFORM_LABEL}</Text>
        <div
          data-testid="cover-genre-platforms"
          role="tablist"
          aria-label={COVER_TEXT_PLATFORM_LABEL}
          style={{ display: 'flex', flexWrap: 'wrap', gap: 4, flex: '1 1 140px', minWidth: 0 }}
        >
          {COVER_TEXT_PLATFORMS.map((p) => (
            <button
              key={p.id}
              type="button"
              role="tab"
              aria-selected={platform === p.id}
              data-testid={'cover-genre-platform-' + p.id}
              onClick={() => handlePlatformChange(p.id)}
              style={genreChipStyle(platform === p.id, theme)}
            >
              {p.label}
            </button>
          ))}
        </div>
      </div>

      <div style={rowStyle}>
        <Text style={rowLabelStyle}>{COVER_TEXT_GENRE_LABEL}</Text>
        <div
          data-testid="cover-genre-channels"
          role="tablist"
          aria-label={COVER_TEXT_GENRE_LABEL}
          style={channelTabsStyle}
        >
          {CHANNEL_TABS.map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={channel === tab.id}
              data-testid={'cover-genre-channel-' + tab.id}
              onClick={() => setChannel(tab.id)}
              style={channelTabStyle(channel === tab.id, theme)}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      <div data-testid="cover-genre-chips" style={genreChipsStyle}>
        {categories.map((category) => (
          <button
            key={category}
            type="button"
            aria-pressed={value.category === category}
            data-testid={'cover-genre-chip-' + category}
            onClick={() => onChange({ category, genre: paletteGenreOf(category) })}
            style={genreChipStyle(value.category === category, theme)}
          >
            {category}
          </button>
        ))}
      </div>
      {selectedOutside && (
        <Text
          data-testid="cover-genre-other-channel"
          style={{
            display: 'block',
            marginBottom: 8,
            fontSize: 10,
            lineHeight: 1.5,
            color: theme.textSecondary,
            whiteSpace: 'normal',
            wordBreak: 'break-word',
          }}
        >
          {COVER_TEXT_CATEGORY_OTHER_CHANNEL(selectedChannelLabel)}
        </Text>
      )}

      {hints.hierarchy && (
        <div data-testid="cover-text-hint-hierarchy" style={hintBarStyle(theme.accent)}>
          <Text style={{ fontSize: 11, color: theme.textPrimary }}>{hints.hierarchy.text}</Text>
        </div>
      )}
      {hints.genre && (
        <div data-testid="cover-text-hint-genre" style={hintBarStyle(theme.accent)}>
          <Text style={{ fontSize: 11, color: theme.textPrimary }}>{hints.genre.text}</Text>
        </div>
      )}
      {hints.readability.map((item) => (
        <div
          key={item.technique}
          data-testid={'cover-text-hint-' + item.technique}
          style={hintBarStyle(theme.panelBorder)}
        >
          <Text style={{ fontSize: 11, color: theme.textPrimary, flex: '1 1 140px', minWidth: 0 }}>
            {item.text}
          </Text>
          <Button
            size="small"
            data-testid={'cover-text-fix-' + item.technique}
            onClick={() => onChange(techniqueFix(item.technique))}
          >
            {COVER_TEXT_FIX_BUTTON}
          </Button>
        </div>
      ))}

      <div style={rowStyle}>
        <Text style={{ fontSize: 11, color: theme.textSecondary }}>{COVER_TEXT_STROKE}</Text>
        <Switch
          size="small"
          data-testid="cover-title-stroke"
          checked={value.stroke}
          onChange={(checked) => onChange({ stroke: checked })}
        />
        {value.stroke && (
          <div style={{ flex: '1 1 110px', minWidth: 0 }} data-testid="cover-text-stroke-width">
            <Text style={{ fontSize: 10, color: theme.textSecondary }}>{COVER_TEXT_STROKE_WIDTH}</Text>
            <Slider
              min={MIN_STROKE_WIDTH}
              max={MAX_STROKE_WIDTH}
              step={0.01}
              value={value.strokeWidth}
              onChange={(next) => onChange({ strokeWidth: typeof next === 'number' ? next : value.strokeWidth })}
            />
          </div>
        )}
      </div>
      <div style={rowStyle}>
        <Text style={{ fontSize: 11, color: theme.textSecondary }}>{COVER_TEXT_GLOW}</Text>
        <Switch
          size="small"
          data-testid="cover-text-glow"
          checked={value.glow}
          onChange={(checked) => onChange({ glow: checked })}
        />
        <Text style={{ fontSize: 11, color: theme.textSecondary }}>{COVER_TEXT_SCRIM}</Text>
        <Switch
          size="small"
          data-testid="cover-text-scrim"
          checked={value.scrim}
          onChange={(checked) => onChange({ scrim: checked })}
        />
      </div>
      {value.scrim && (
        <div style={{ ...rowStyle, flex: '1 1 140px', minWidth: 0 }} data-testid="cover-text-scrim-opacity">
          <Text style={{ fontSize: 10, color: theme.textSecondary }}>{COVER_TEXT_SCRIM_OPACITY}</Text>
          <Slider
            min={MIN_SCRIM_OPACITY}
            max={MAX_SCRIM_OPACITY}
            step={0.05}
            value={value.scrimOpacity}
            onChange={(next) => onChange({ scrimOpacity: typeof next === 'number' ? next : value.scrimOpacity })}
          />
        </div>
      )}
    </div>
  );
};
