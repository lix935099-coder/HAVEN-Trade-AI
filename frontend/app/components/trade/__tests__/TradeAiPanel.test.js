import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import TradeAiPanel from '../TradeAiPanel';
import { workspaceRequest } from '../../../../services/tradeApi';
vi.mock('../../../../services/tradeApi', () => ({ workspaceRequest: vi.fn(), saveEvidenceFile: vi.fn() }));
afterEach(cleanup);
const user = { id: 'admin', role: 'admin', display_name: '管理员' };
const status = { configured: false, live_verified: false, provider: 'ark', model: 'test', user };
const result = { method: 'deterministic_rules', manual_review_required: true, usable_for_calculation: false,
  attributes: [{ name: 'connector', value: 'USB-C', quote: 'USB-C cable', source: 'product_description' }],
  missing_attributes: ['voltage'], hs_suggestions: [], policy_findings: [], warnings: [], steps: [],
  official_readiness: { blockers: [{ message: '完整税号待核查。' }] } };
const run = { id: 'run', status: 'COMPLETED', mode: 'offline', result, started_at: '2026-11-22' };
beforeEach(() => {
  sessionStorage.clear();
  workspaceRequest.mockReset();
  workspaceRequest.mockImplementation(async (path) => path.endsWith('/status') ? status : path.startsWith('/policy-data') ? { sources: [] } : { runs: [] });
});

it('restores a queued run on reload and polls through completion', async () => {
  const queued = { ...run, status: 'QUEUED', result: null };
  let reads = 0;
  workspaceRequest.mockImplementation(async (path) => {
    if (path.endsWith('/status')) return status;
    if (path === '/trade-ai/runs/run') return ++reads === 1 ? queued : run;
    if (path.startsWith('/trade-ai/runs?')) return { runs: [queued] };
    return { sources: [] };
  });
  render(<TradeAiPanel getRequest={() => null} requestKey="a" />);
  await waitFor(() => expect(screen.getByRole('status').textContent).toBe('排队中'));
  fireEvent.click(screen.getByRole('button', { name: '执行分析' }));
  expect(screen.getByText('等待前序阶段结束。')).toBeTruthy();
  await screen.findByText('USB-C');
  expect(screen.getByRole('status').textContent).toBe('已完成，待人工确认');
});

it('labels offline assistance honestly and disables unconfigured model calls', async () => {
  render(<TradeAiPanel getRequest={() => ({ product: { description: 'USB-C cable' } })} requestKey="a" />);
  await screen.findByText(/管理员/);
  expect(screen.getByRole('button', { name: '调用豆包分析' }).disabled).toBe(true);
  expect(screen.getByRole('button', { name: '运行本机规则辅助' }).disabled).toBe(false);
  expect(screen.getByText(/尚未配置模型密钥/)).toBeTruthy();
});

it('shows grounded suggestions and required review without changing the product', async () => {
  workspaceRequest.mockImplementation(async (path, options) => path.endsWith('/status') ? status
    : path === '/trade-ai/runs' && options?.method === 'POST' ? run
    : path.startsWith('/policy-data') ? { sources: [] } : { runs: [] });
  render(<TradeAiPanel getRequest={() => ({ product: { description: 'USB-C cable' } })} requestKey="a" />);
  await screen.findByText(/管理员/);
  fireEvent.click(screen.getByText('运行本机规则辅助'));
  await screen.findByText('USB-C');
  expect(screen.getByText('本机规则结果（未调用模型）')).toBeTruthy();
  expect(screen.getByText('完整税号待核查。')).toBeTruthy();
  expect(workspaceRequest.mock.calls.some(([path]) => path.includes('/products/'))).toBe(false);
});

it('does not offer analysis writes to viewers', async () => {
  workspaceRequest.mockImplementation(async (path) => path.endsWith('/status') ? { ...status, user: { ...user, role: 'viewer' } }
    : path.startsWith('/policy-data') ? { sources: [] } : { runs: [] });
  render(<TradeAiPanel getRequest={() => null} requestKey="a" />);
  await screen.findByText(/管理员/);
  expect(screen.getByRole('button', { name: '运行本机规则辅助' }).disabled).toBe(true);
});

it('reuses the request id after a lost response rather than issuing a new paid request', async () => {
  let calls = 0;
  workspaceRequest.mockImplementation(async (path, options) => {
    if (path.endsWith('/status')) return status;
    if (path.startsWith('/policy-data')) return { sources: [] };
    if (path === '/trade-ai/runs' && options?.method === 'POST') {
      if (calls++ === 0) throw new Error('等待超时，请从历史确认');
      return run;
    }
    return { runs: [] };
  });
  const request = { product: { description: 'USB-C cable' } };
  render(<TradeAiPanel getRequest={() => request} requestKey="a" />);
  await screen.findByText(/管理员/);
  fireEvent.click(screen.getByText('运行本机规则辅助'));
  await screen.findByText('等待超时，请从历史确认');
  fireEvent.click(screen.getByText('运行本机规则辅助'));
  await screen.findByText('USB-C');
  const bodies = workspaceRequest.mock.calls.filter(([path, options]) => path === '/trade-ai/runs' && options?.method === 'POST').map(([, options]) => options.body);
  expect(bodies[0].request_id).toBe(bodies[1].request_id);
});
