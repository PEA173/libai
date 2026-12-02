// @vitest-environment jsdom
/**
 * T-420：诊断面板渲染（任务书 c）。
 *   给不同 reason ⇒ 标题与建议不同；给空字段 ⇒ 那一行不渲染（连标签都不出现）。
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { DiagnosisPanel } from '../DiagnosisPanel';
import type { DiagnosisResult } from '../diagnosisView';

// jsdom 没有这两个观察器，antd 的栅格/描述列表要用
class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver ??= ROStub as unknown as typeof ResizeObserver;
window.matchMedia ??= ((q: string) => ({
  matches: false, media: q, onchange: null,
  addListener: () => {}, removeListener: () => {},
  addEventListener: () => {}, removeEventListener: () => {}, dispatchEvent: () => false,
})) as unknown as typeof window.matchMedia;

const base: DiagnosisResult = {
  status: 'error',
  provider: 'nvidia',
  requestedModel: 'nvidia/nemotron-3-super-120b-a12b',
};

function renderPanel(result: DiagnosisResult, onCopy?: (text: string) => void) {
  return render(
    <DiagnosisPanel result={result} providerLabel="NVIDIA NIM" onCopy={onCopy} />,
  );
}

describe('结论分行', () => {
  it.each([
    ['auth', '密钥没有通过验证'],
    ['model_not_entitled', '这个模型当前账户用不了'],
    ['dns', '域名解析失败'],
  ])('reason=%s 时标题是「%s」', (reason, expected) => {
    renderPanel({ ...base, reason });
    expect(screen.getByTestId('diagnosis-step')).toHaveTextContent(expected);
    expect(screen.getByTestId('diagnosis-advice').textContent).not.toBe('');
  });

  it('成功时标题说连接正常', () => {
    renderPanel({ ...base, status: 'connected', reason: 'ok' });
    expect(screen.getByTestId('diagnosis-step')).toHaveTextContent('连接正常');
  });
});

describe('空字段整行不渲染', () => {
  it('失败且无真值：只有提供商与请求模型两行，没有「实际模型 / 请求 ID / 响应延迟」', () => {
    renderPanel(base);
    expect(screen.getByTestId('diagnosis-row-provider')).toBeInTheDocument();
    expect(screen.getByTestId('diagnosis-row-requestedModel')).toBeInTheDocument();
    expect(screen.queryByTestId('diagnosis-row-actualModel')).not.toBeInTheDocument();
    expect(screen.queryByTestId('diagnosis-row-requestId')).not.toBeInTheDocument();
    expect(screen.queryByTestId('diagnosis-row-latencyMs')).not.toBeInTheDocument();
    expect(screen.queryByTestId('diagnosis-row-totalTokens')).not.toBeInTheDocument();
    // 页面上不该出现占位横杠
    expect(document.body.textContent).not.toContain(' - ');
  });

  it('成功时有真值：模型名 / 状态码 / 延迟 / tokens / 请求 ID 都渲染', () => {
    renderPanel({
      ...base,
      status: 'connected',
      reason: 'ok',
      actualModel: 'nvidia/nemotron-3.5-lightning-30b-a3b',
      httpStatus: 200,
      latencyMs: 823,
      requestId: 'req-abcdef',
      usage: { promptTokens: 12, completionTokens: 3, totalTokens: 15 },
    });
    expect(screen.getByTestId('diagnosis-row-actualModel')).toHaveTextContent('nemotron-3.5-lightning');
    expect(screen.getByTestId('diagnosis-row-httpStatus')).toHaveTextContent('HTTP 200');
    expect(screen.getByTestId('diagnosis-row-latencyMs')).toHaveTextContent('823 ms');
    expect(screen.getByTestId('diagnosis-row-promptTokens')).toHaveTextContent('12');
    expect(screen.getByTestId('diagnosis-row-totalTokens')).toHaveTextContent('15');
    expect(screen.getByTestId('diagnosis-row-requestId')).toHaveTextContent('req-abcdef');
  });
});

describe('复制诊断信息', () => {
  it('按钮把「原因 + 建议」拼好交出去，且不含密钥', () => {
    const onCopy = vi.fn();
    renderPanel(
      {
        ...base,
        reason: 'model_not_entitled',
        httpStatus: 404,
        providerMessage: 'key nvapi-supersecret-abcdef123456 rejected',
      },
      onCopy,
    );

    fireEvent.click(screen.getByTestId('diagnosis-copy'));

    expect(onCopy).toHaveBeenCalledTimes(1);
    const text = onCopy.mock.calls[0][0] as string;
    expect(text).toContain('这个模型当前账户用不了');
    expect(text).toContain('换一个模型');
    expect(text).toContain('HTTP 404');
    expect(text).not.toContain('nvapi-supersecret-abcdef123456');
  });
});
