// @vitest-environment jsdom
/**
 * T-337：按钮按「来源」分开摆。
 *
 * 用户口径：「内置技能不能彻底删除，其他技能可以」。
 * 所以界面上两类技能的动作必须长得不一样（这不是纯样式偏好，是能力边界）：
 *   内置 → 编辑正文（保存正文）/ 恢复默认 / 停用
 *   我的 → 编辑正文（保存正文）/ 删除
 * 本文件按两例参数化钉住抽屉与行内按钮，并顺带钉住「已修改」「已停用」两处标记。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, waitFor, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';

const listMock = vi.fn();
const detailMock = vi.fn();
const historyMock = vi.fn();
const archivedMock = vi.fn();

vi.mock('@/api/skill', () => ({
  skillApi: {
    list: (...a: any[]) => listMock(...a),
    getActive: async () => ({ code: 0, data: { is_configured: false, active_skill_ids: [] } }),
    storage: async () => ({
      code: 0,
      data: {
        root: 'G:/skills', exists: true, writable: true, env_override: false,
        stats: { builtin: 1, custom: 1, learned: 0, total_bytes: 64 }, layout: [],
      },
    }),
    archived: (...a: any[]) => archivedMock(...a),
    usage: async () => ({ code: 0, data: { usage: [] } }),
    builtinDetail: (...a: any[]) => detailMock(...a),
    builtinHistory: (...a: any[]) => historyMock(...a),
    saveBuiltin: async () => ({ code: 0, data: { changed: true } }),
    restoreBuiltin: async () => ({ code: 0 }),
    disableBuiltin: async () => ({ code: 0 }),
    enableBuiltin: async () => ({ code: 0 }),
    delete: async () => ({ code: 0 }),
    setActive: async () => ({ code: 0 }),
    openStorage: async () => ({ code: 0 }),
    rescanStorage: async () => ({ code: 0 }),
    exportUrl: (id: string) => '/api/skills/export/' + id,
    save: async () => ({ code: 0 }),
    import: async () => ({ code: 0 }),
    setHistoryDefault: async () => ({ code: 0 }),
    setBuiltinDefault: async () => ({ code: 0 }),
  },
}));

import SkillManagerPro from '@/views/ai-tools/SkillManagerPro';
import {
  SKILL_ACTION_DELETE, SKILL_ACTION_DISABLE, SKILL_ACTION_ENABLE, SKILL_ACTION_RESTORE_DEFAULT,
  SKILL_ACTION_SAVE_BODY, SKILL_ARCHIVED_SECTION, SKILL_MODIFIED_TAG,
  SKILL_SOURCE_LABEL_BUILTIN, SKILL_SOURCE_LABEL_MINE,
} from '@/design-system/copy/plainCopy';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;
if (!window.matchMedia) {
  (window as any).matchMedia = () => ({
    matches: false, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  });
}

const BUILTIN = {
  id: 'builtin_alpha', name: '结构编辑（内置）', display_name: '结构编辑', slug: 'builtin_alpha',
  description: '内置技能示例', when_to_use: '改结构时', type: 'builtin', origin: 'builtin',
  source: '内置', active: true, modified: true, deletable: false, editable: true, restorable: true,
};
const MINE = {
  id: 'mine_skill', name: '我的技能', display_name: '我的技能', slug: 'mine_skill',
  description: '我自己建的', when_to_use: '随时', type: 'curator', origin: 'mine',
  source: '我的', active: true, modified: false, deletable: true, editable: true, restorable: false,
};

function renderPage() {
  return render(
    <App>
      <MemoryRouter>
        <SkillManagerPro />
      </MemoryRouter>
    </App>,
  );
}

function rowOf(id: string): HTMLElement {
  const el = document.querySelector('[data-skill-row="' + id + '"]');
  if (!el) throw new Error('row not found: ' + id);
  return el as HTMLElement;
}

beforeEach(() => {
  listMock.mockReset();
  detailMock.mockReset();
  historyMock.mockReset();
  archivedMock.mockReset();
  listMock.mockResolvedValue({ code: 0, data: { skills: [BUILTIN, MINE], total: 2 } });
  historyMock.mockResolvedValue({ code: 0, data: { items: [] } });
  archivedMock.mockResolvedValue({ code: 0, data: { items: [], total: 0 } });
  detailMock.mockImplementation(async (id: string) => ({
    code: 0,
    data: {
      id,
      kind: id === 'builtin_alpha' ? 'builtin' : 'mine',
      meta: {},
      content: id === 'builtin_alpha' ? '内置原版正文' : '我的正文',
      original_content: '内置原版正文',
      path: 'skills/' + id + '/SKILL.md',
      editable: true,
      edits: 0,
      has_default: false,
      modified: id === 'builtin_alpha',
      can_delete: id !== 'builtin_alpha',
      can_disable: id === 'builtin_alpha',
      can_restore: id === 'builtin_alpha',
    },
  }));
});

async function openDrawerFor(id: string) {
  renderPage();
  await waitFor(() => expect(document.querySelector('[data-skill-row="' + id + '"]')).toBeTruthy());
  const row = rowOf(id);
  fireEvent.click(within(row).getByLabelText('详情'));
  await waitFor(() => expect(detailMock).toHaveBeenCalledWith(id));
  return row;
}

/**
 * 抽屉按钮按文字找。antd 的按钮图标自带 aria-label（"edit" 之类），
 * 可访问名会变成「edit 保存正文」，所以这里用包含匹配而不是全等。
 */
function drawerRoot(): HTMLElement {
  const el = document.querySelector('[data-skill-drawer]');
  if (!el) throw new Error('drawer not open');
  return el as HTMLElement;
}

function drawerHas(text: string): boolean {
  return within(drawerRoot()).queryAllByRole('button', { name: new RegExp(text) }).length > 0;
}

describe('T-337 内置 / 我的 动作分开', () => {
  it('a. 内置技能行：有「停用」，没有「删除」', async () => {
    renderPage();
    await waitFor(() => expect(document.querySelector('[data-skill-row="builtin_alpha"]')).toBeTruthy());
    const row = rowOf('builtin_alpha');
    expect(within(row).getByLabelText(SKILL_ACTION_DISABLE)).toBeInTheDocument();
    expect(within(row).queryByLabelText(SKILL_ACTION_DELETE)).toBeNull();
    expect(within(row).getByText(SKILL_SOURCE_LABEL_BUILTIN)).toBeInTheDocument();
    expect(within(row).getByText(SKILL_MODIFIED_TAG)).toBeInTheDocument();
  });

  it('b. 我的技能行：有「删除」，没有「停用」', async () => {
    renderPage();
    await waitFor(() => expect(document.querySelector('[data-skill-row="mine_skill"]')).toBeTruthy());
    const row = rowOf('mine_skill');
    expect(within(row).getByLabelText(SKILL_ACTION_DELETE)).toBeInTheDocument();
    expect(within(row).queryByLabelText(SKILL_ACTION_DISABLE)).toBeNull();
    expect(within(row).getByText(SKILL_SOURCE_LABEL_MINE)).toBeInTheDocument();
    expect(within(row).queryByText(SKILL_MODIFIED_TAG)).toBeNull();
  });

  it('c. 内置抽屉：保存正文 / 恢复默认 / 停用，且没有「删除」', async () => {
    await openDrawerFor('builtin_alpha');
    await waitFor(() => expect(drawerHas(SKILL_ACTION_SAVE_BODY)).toBe(true));
    expect(drawerHas(SKILL_ACTION_RESTORE_DEFAULT)).toBe(true);
    expect(drawerHas(SKILL_ACTION_DISABLE)).toBe(true);
    expect(drawerHas(SKILL_ACTION_DELETE)).toBe(false);
  });

  it('d. 我的抽屉：保存正文 / 删除，且没有「停用」「恢复默认」', async () => {
    await openDrawerFor('mine_skill');
    await waitFor(() => expect(drawerHas(SKILL_ACTION_SAVE_BODY)).toBe(true));
    expect(drawerHas(SKILL_ACTION_DELETE)).toBe(true);
    expect(drawerHas(SKILL_ACTION_DISABLE)).toBe(false);
    expect(drawerHas(SKILL_ACTION_RESTORE_DEFAULT)).toBe(false);
  });

  it('e. 已停用区：列出停用的内置技能并给「恢复启用」', async () => {
    archivedMock.mockResolvedValue({
      code: 0,
      data: {
        items: [{
          id: 'builtin_beta', name: '停用的那个', display_name: '停用的那个',
          description: '', archived_at: '2026-11-01T10:00:00', actor: 'tester',
          reason: '', sha256: 'abc', content: '', path: 'skills/.archived/builtin_beta/SKILL.md',
          modified: false,
        }],
        total: 1,
      },
    });
    renderPage();
    await waitFor(() => expect(screen.getByText(new RegExp(SKILL_ARCHIVED_SECTION))).toBeInTheDocument());
    expect(screen.getByText('停用的那个')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: new RegExp(SKILL_ACTION_ENABLE) })).toBeInTheDocument();
  });

  it('f. 页面说明写清两类技能的差别（不出现「内置技能可删除」这类谎话）', async () => {
    renderPage();
    await waitFor(() => expect(screen.getByText(/内置技能可以改正文/)).toBeInTheDocument());
  });
});
