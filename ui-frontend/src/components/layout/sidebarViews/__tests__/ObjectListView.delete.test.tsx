// @vitest-environment jsdom
/**
 * 侧栏行上那个 ✕：点它**必须先弹确认**，确认之前一条都不许少。
 *
 * 钉的是"删除入口比确认框更近"这类缺陷——以前侧栏的确认只有一句回填名字的问句，
 * 而这里要保证的是更基本的两件事：① 没确认不删；② 弹出来的框能认出是哪一条。
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App as AntApp } from 'antd';
import ObjectListView, { type ListRow } from '../ObjectListView';

const rows: ListRow[] = [
  { id: 'ip_aaa111', title: '新建孵化项目', meta: '主线大纲' },
  { id: 'ip_bbb222', title: '新建孵化项目', meta: '世界观' },
  { id: 'ip_ccc333', title: '另一个项目', meta: '书名与简介', badge: '已转正式作品' },
];

function renderList(onDelete: (id: string) => void, deleteSpec?: (row: ListRow, remove: () => void) => any) {
  return render(
    <AntApp>
      <ObjectListView
        rows={rows}
        activeId={null}
        onSelect={() => {}}
        searchPlaceholder="搜索孵化项目"
        emptyText="还没有孵化项目"
        onDelete={onDelete}
        deleteSpec={deleteSpec}
      />
    </AntApp>,
  );
}

/** antd 的确认框挂在 body 上，异步出现：等到出现为止 */
async function dialog() {
  const el = await screen.findByRole('dialog');
  return el;
}

afterEach(() => { vi.clearAllMocks(); });

describe('侧栏 ✕ 的删除确认', () => {
  it('点 ✕ 只弹框，不删；按下「删除」才真删，且删的是这一行', async () => {
    const onDelete = vi.fn();
    renderList(onDelete);
    fireEvent.click(screen.getByLabelText('删除 新建孵化项目（主线大纲）'));

    const d = await dialog();
    expect(onDelete, '没确认就删了').not.toHaveBeenCalled();
    expect(within(d).getByText(/有 2 个条目的名字都叫「新建孵化项目」/)).toBeInTheDocument();
    expect(within(d).getByText('编号 …aaa111')).toBeInTheDocument();

    fireEvent.click(within(d).getByRole('button', { name: '删 除' }));
    expect(onDelete).toHaveBeenCalledWith('ip_aaa111');
  });

  it('只有一个同名条目时不许端出"名字分不开"这句假话（编号仍然要给）', async () => {
    const onDelete = vi.fn();
    renderList(onDelete);
    fireEvent.click(screen.getByLabelText('删除 另一个项目（书名与简介）'));
    const d = await dialog();
    expect(within(d).queryByText(/名字分不开/)).toBeNull();
    expect(within(d).getByText('状态：已转正式作品')).toBeInTheDocument();
    expect(within(d).getByText('内容：书名与简介')).toBeInTheDocument();
    expect(within(d).getByText('编号 …ccc333')).toBeInTheDocument();
    // 默认焦点在「取消」这件事在 props 层守（见 confirmDestructive.test.tsx）：
    // jsdom 里 rc-dialog 会自己搬焦点，组件级断言测的是 antd 而不是我们的决定。
  });

  it('搜索框把兄弟行筛掉之后，同名数仍按全量报（少报一次就白点名一次）', async () => {
    renderList(vi.fn());
    fireEvent.change(screen.getByLabelText('搜索孵化项目'), { target: { value: '主线大纲' } });
    // 此刻屏幕上只剩一行，但库里那两个字一样的名字仍然有两个主人
    expect(screen.getAllByRole('button', { name: /^删除 新建孵化项目/ })).toHaveLength(1);
    fireEvent.click(screen.getByLabelText('删除 新建孵化项目（主线大纲）'));
    const d = await dialog();
    expect(within(d).getByText(/有 2 个条目的名字都叫「新建孵化项目」/)).toBeInTheDocument();
  });

  it('业务侧给了 deleteSpec 就用它（侧栏与 ⋮ 菜单同一份文案），remove 仍由列表握着', async () => {
    const onDelete = vi.fn();
    const deleteSpec = (row: ListRow, remove: () => void) => ({
      title: `删掉《${row.title}》`,
      identity: ['业务侧身份行'],
      consequence: [],
      warning: '业务侧后果行',
      onConfirm: remove,
    });
    renderList(onDelete, deleteSpec);
    fireEvent.click(screen.getByLabelText('删除 新建孵化项目（世界观）'));
    const d = await dialog();
    expect(within(d).getByText('业务侧身份行')).toBeInTheDocument();
    expect(within(d).getByText('业务侧后果行')).toBeInTheDocument();
    fireEvent.click(within(d).getByRole('button', { name: '删 除' }));
    expect(onDelete).toHaveBeenCalledWith('ip_bbb222');
  });
});
