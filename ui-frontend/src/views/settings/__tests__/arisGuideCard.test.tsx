// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import ArisGuideCard from '../ArisGuideCard';
import { personaCenterApi } from '@/api/personaCenter';

vi.mock('@/api/personaCenter', () => ({
  personaCenterApi: { authorProfile: vi.fn(), guideAuthorProfile: vi.fn() },
}));

const profile = (status: string) => ({ profile: { guide: { status, fields: [], skipped_fields: [] } } });

beforeEach(() => { vi.clearAllMocks(); });

describe('ArisGuideCard', () => {
  it('pending 时显示三项，保存后消失', async () => {
    vi.mocked(personaCenterApi.authorProfile).mockResolvedValue(profile('pending') as never);
    vi.mocked(personaCenterApi.guideAuthorProfile).mockResolvedValue(profile('done') as never);
    render(<App><ArisGuideCard /></App>);
    expect(await screen.findByTestId('aris-guide-card')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('笔名'), { target: { value: '阿白' } });
    fireEvent.click(screen.getByText('就这样'));
    await waitFor(() => expect(screen.queryByTestId('aris-guide-card')).not.toBeInTheDocument());
    expect(personaCenterApi.guideAuthorProfile).toHaveBeenCalledWith(
      'complete', expect.objectContaining({ pen_name: '阿白' }));
  });

  it('done/skipped 不显示', async () => {
    vi.mocked(personaCenterApi.authorProfile).mockResolvedValue(profile('skipped') as never);
    render(<App><ArisGuideCard /></App>);
    await waitFor(() => expect(personaCenterApi.authorProfile).toHaveBeenCalled());
    expect(screen.queryByTestId('aris-guide-card')).not.toBeInTheDocument();
  });
});
