// @vitest-environment jsdom
/**
 * /incubate 旧路由只做一件事：replace 到孵化唯一入口（书架「作品孵化」页签）。
 * 不再有第二套空态/创建按钮，也不再按有无项目分叉到不同页面。
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter, Routes, Route, useLocation } from 'react-router-dom';
import IncubateEntry from '../IncubateEntry';

function LocationProbe() {
  const loc = useLocation();
  return <div data-testid="loc">{loc.pathname + loc.search}</div>;
}

describe('/incubate 入口收敛', () => {
  it('重定向到书架孵化页签，且不渲染自己的空态/创建入口', () => {
    render(
      <MemoryRouter initialEntries={['/incubate']}>
        <Routes>
          <Route path="/incubate" element={<IncubateEntry />} />
          <Route path="/" element={<LocationProbe />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByTestId('loc')).toHaveTextContent('/?tab=incubation');
    expect(screen.queryByText('还没有孵化项目')).toBeNull();
    expect(screen.queryByRole('button')).toBeNull();
  });
});
