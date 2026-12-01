import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { CapabilitiesProvider } from '../../../../contexts/CapabilitiesContext';
import ModernHeader from '../../ModernHeader';
import ProductWorkbench from '../ProductWorkbench';

const demo = {
  application_mode: 'demo', policy_dataset: 'simulated', policy_dataset_version: 'haven-demo.v1',
  storage_type: 'memory', database_status: 'not_configured', policy_rules_available: true,
  ai_configured: false, ai_available: false, supported_features: ['trade_calculation', 'product_import'],
  unavailable_features: ['market_insight', 'session_history'], unverified_features: [],
};
const respond = (data) => ({ ok: true, json: async () => data });

function mount() {
  render(<CapabilitiesProvider initial={{ connection: 'unknown_features', data: null }}>
    <ModernHeader /><ProductWorkbench />
  </CapabilitiesProvider>);
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

it('uses the backend dataset with the demo flag off and keeps AI and DB readiness independent', async () => {
  vi.stubEnv('NEXT_PUBLIC_HAVEN_DEMO', '0');
  const fetchMock = vi.fn().mockResolvedValue(respond(demo));
  vi.stubGlobal('fetch', fetchMock);
  mount();
  expect(await screen.findByText(/模拟演示。政策、日期与税率均为虚构/)).toBeTruthy();
  expect(screen.getByText('AI 未配置，市场洞察不可用')).toBeTruthy();
  expect(screen.getByText('数据库未配置')).toBeTruthy();
  expect(screen.getByRole('button', { name: '测算贡献利润' }).disabled).toBe(false);
  expect(fetchMock.mock.calls[0][0]).toMatch(/\/capabilities$/);
});

it('stops advertising readiness after a failed poll and recovers without losing the draft', async () => {
  vi.useFakeTimers();
  const request = vi.fn().mockResolvedValueOnce(respond(demo))
    .mockRejectedValueOnce(new TypeError('connection refused')).mockResolvedValue(respond(demo));
  vi.stubGlobal('fetch', request);
  await act(async () => mount());
  fireEvent.click(screen.getByRole('button', { name: '填入德国虚构样例' }));
  await act(async () => { await vi.advanceTimersByTimeAsync(15000); });
  expect(screen.getByText('后端离线或连接失败')).toBeTruthy();
  expect(screen.queryByText('后端在线')).toBeNull();
  expect(screen.getByRole('button', { name: '测算贡献利润' }).disabled).toBe(true);
  await act(async () => window.dispatchEvent(new Event('online')));
  expect(screen.getByText('后端在线')).toBeTruthy();
  expect(screen.getByLabelText('SKU').value).toBe('DEMO-EU-DE');
  expect(screen.getByRole('button', { name: '测算贡献利润' }).disabled).toBe(false);
});

it('does not carry a demo label or claim AI availability from configuration alone', async () => {
  vi.stubEnv('NEXT_PUBLIC_HAVEN_DEMO', '1');
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(respond({
    ...demo, application_mode: 'standard', policy_dataset: 'unspecified', ai_configured: true,
    ai_available: null, unavailable_features: ['session_history'], unverified_features: ['market_insight'],
  })));
  mount();
  expect(await screen.findByText('AI 已配置，连接待验证')).toBeTruthy();
  expect(screen.queryByText(/模拟演示。政策、日期与税率均为虚构/)).toBeNull();
  expect(screen.getByText('政策库来源未注明。')).toBeTruthy();
});

it('distinguishes an HTTP error from an unreachable backend', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 503 }));
  await act(async () => mount());
  expect(screen.getByText('后端已响应，功能状态未知')).toBeTruthy();
  expect(screen.queryByText('后端离线或连接失败')).toBeNull();
});
