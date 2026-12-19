// @vitest-environment jsdom
/** Aris 设置页瘦身（2026-12-19）：三节单页、旧六深链落点、最近学会的自适应。 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import ArisSettingsSection from '../ArisSettingsSection';
import { resolveArisSection, LEGACY_ARIS_TAB_MAP } from '../settingsNav';
import { personaCenterApi } from '@/api/personaCenter';

vi.mock('../PersonaHexagonSection', () => ({ default: () => <div data-testid="sec-persona" /> }));
vi.mock('../AuthorProfileSection', () => ({ default: () => <div data-testid="sec-profile" /> }));
vi.mock('../MemoryCenterSection', () => ({ default: () => <div data-testid="sec-memory" /> }));
vi.mock('../StoryLedgerSection', () => ({ default: () => <div data-testid="sec-ledger" /> }));
vi.mock('../ConnectorsSection', () => ({ default: () => <div data-testid="sec-connectors" /> }));
vi.mock('../GrowthSection', () => ({ default: () => <div data-testid="sec-growth" /> }));
vi.mock('@/api/personaCenter', () => ({
  personaCenterApi: {
    candidates: vi.fn(),
    acceptCandidate: vi.fn(),
    rejectCandidate: vi.fn(),
  },
}));

const pendingCandidate = {
  id: 'c1', topic_key: 't', statement: '喜欢短句', category: 'preference',
  scope_key: 'global', status: 'accepted', confidence: 0.9, occurrences: 3,
  sessions: [], projects: [], evidence: [],
};

beforeEach(() => {
  vi.mocked(personaCenterApi.candidates).mockResolvedValue({ candidates: [] } as never);
  Element.prototype.scrollIntoView = vi.fn();
});

function renderAt(search: string) {
  return render(
    <MemoryRouter initialEntries={[`/settings?tab=aris${search}`]}>
      <App><ArisSettingsSection /></App>
    </MemoryRouter>,
  );
}

describe('resolveArisSection 旧深链落点', () => {
  it('六种旧 ?aris= 全部有落点', () => {
    expect(resolveArisSection('persona')).toBe('persona');
    expect(resolveArisSection('profile')).toBe('memory');
    expect(resolveArisSection('capsules')).toBe('memory');
    expect(resolveArisSection('ledger')).toBe('advanced-ledger');
    expect(resolveArisSection('connectors')).toBe('obsidian');
    expect(resolveArisSection('growth')).toBe('advanced-growth');
    expect(resolveArisSection('pending')).toBe('pending');
    expect(resolveArisSection('memory')).toBe('memory');
    expect(resolveArisSection('nope')).toBeNull();
    expect(resolveArisSection(null)).toBeNull();
  });

  it('旧 ?tab= 分区 key 映射到的页签也都有落点', () => {
    for (const sub of Object.values(LEGACY_ARIS_TAB_MAP)) {
      expect(resolveArisSection(sub)).not.toBeNull();
    }
  });
});

describe('ArisSettingsSection 单页三节', () => {
  it('默认只露性格/最近学会的/记忆，高级与 Obsidian 收起不加载', async () => {
    renderAt('');
    expect(await screen.findByTestId('sec-persona')).toBeInTheDocument();
    expect(screen.getByTestId('sec-profile')).toBeInTheDocument();
    expect(screen.getByTestId('sec-memory')).toBeInTheDocument();
    expect(screen.getByText(/还没学到新偏好/)).toBeInTheDocument();
    expect(screen.queryByTestId('sec-ledger')).not.toBeInTheDocument();
    expect(screen.queryByTestId('sec-growth')).not.toBeInTheDocument();
    expect(screen.queryByTestId('sec-connectors')).not.toBeInTheDocument();
    // 六页签不再出现
    for (const label of ['作者档案', '记忆胶囊', '故事账', '连接器', '成长']) {
      expect(screen.queryByText(label)).not.toBeInTheDocument();
    }
  });

  it('?aris=ledger 展开高级并渲染故事账', async () => {
    renderAt('&aris=ledger');
    expect(await screen.findByTestId('sec-ledger')).toBeInTheDocument();
    expect(screen.getByTestId('sec-growth')).toBeInTheDocument();
  });

  it('?aris=connectors 展开连接 Obsidian', async () => {
    renderAt('&aris=connectors');
    expect(await screen.findByTestId('sec-connectors')).toBeInTheDocument();
  });

  it('已学会的自动生效并可撤销，无确认门', async () => {
    vi.mocked(personaCenterApi.candidates).mockResolvedValue(
      { candidates: [pendingCandidate] } as never,
    );
    renderAt('');
    expect(await screen.findByText('喜欢短句')).toBeInTheDocument();
    expect(screen.getByText('已学会')).toBeInTheDocument();
    expect(screen.getByText('撤销这条')).toBeInTheDocument();
    expect(screen.queryByText('就这么记')).not.toBeInTheDocument();
  });
});
