import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import PolicyReleasePanel from '../PolicyReleasePanel';
import { workspaceRequest } from '../../../../services/tradeApi';

vi.mock('../../../../services/tradeApi', () => ({ workspaceRequest: vi.fn() }));
afterEach(cleanup);
const payload = { title: 'USB 规则包', market: 'US', hs_code: '8544429090', currency: 'USD', effective_from: '2026-01-01', effective_to: '2026-12-31', components: [] };
const detail = { id: 'release', author_id: 'author', author_name: '起草人', payload, status: 'IN_REVIEW', revision: 2, issues: [], events: [] };
beforeEach(() => { workspaceRequest.mockReset(); });

it('keeps viewers read-only and shows the rule package scope', async () => {
  workspaceRequest.mockImplementation(async (path) => path.endsWith('/release') ? detail : { packages: [detail] });
  render(<PolicyReleasePanel user={{ id: 'view', role: 'viewer' }} sources={[]} getRequest={() => null} />);
  fireEvent.click(await screen.findByRole('button', { name: /USB 规则包/ }));
  await screen.findByText(/8544429090/);
  expect(screen.queryByRole('button', { name: '确认复核并发布' })).toBeNull();
  expect(screen.queryByRole('button', { name: '新建规则包草稿' })).toBeNull();
});

it('posts the expected revision when a different administrator publishes', async () => {
  workspaceRequest.mockImplementation(async (path) => path.endsWith('/events') ? { ...detail, status: 'PUBLISHED', revision: 3 }
    : path.endsWith('/release') ? detail : { packages: [detail] });
  render(<PolicyReleasePanel user={{ id: 'publisher', role: 'admin' }} sources={[]} getRequest={() => null} />);
  fireEvent.click(await screen.findByRole('button', { name: /USB 规则包/ }));
  fireEvent.change(await screen.findByLabelText('规则包处理说明'), { target: { value: '核查范围和完整证据后发布。' } });
  fireEvent.click(screen.getByText('确认复核并发布'));
  await waitFor(() => expect(workspaceRequest).toHaveBeenCalledWith('/policy-releases/release/events', expect.objectContaining({
    method: 'POST', body: { expected_revision: 2, status: 'PUBLISHED', note: '核查范围和完整证据后发布。' },
  })));
});

it('does not offer self-publication and displays unresolved conditions', async () => {
  const blocked = { ...detail, issues: [{ code: 'SOURCE_NOT_CHECKED', message: '来源尚未核查。' }] };
  workspaceRequest.mockImplementation(async (path) => path.endsWith('/release') ? blocked : { packages: [detail] });
  render(<PolicyReleasePanel user={{ id: 'author', role: 'admin' }} sources={[]} getRequest={() => null} />);
  fireEvent.click(await screen.findByRole('button', { name: /USB 规则包/ }));
  await screen.findByText('来源尚未核查。');
  expect(screen.queryByRole('button', { name: '确认复核并发布' })).toBeNull();
});

it('does not invent a full tariff code or pre-confirm a new draft', async () => {
  workspaceRequest.mockImplementation(async (path, options) => options?.method === 'POST'
    ? { ...detail, payload: options.body, status: 'DRAFT', issues: [{ code: 'COVERAGE_INCOMPLETE', message: '仍需核查。' }] }
    : { packages: [] });
  render(<PolicyReleasePanel user={{ id: 'author', role: 'reviewer' }} sources={[]} getRequest={() => ({
    product: { origin: 'CN', market: 'US', currency: 'USD', hs_code_candidate: '854442', description: 'Cable' }, as_of: '2026-11-16',
  })} />);
  fireEvent.click(screen.getByText('新建规则包草稿'));
  expect(screen.getByLabelText('已确认的完整十位税号').value).toBe('854442');
  expect(screen.getByLabelText('已核实完整税号与实际商品归类').checked).toBe(false);
  fireEvent.change(screen.getByLabelText('已确认的完整十位税号'), { target: { value: '8544429090' } });
  fireEvent.change(screen.getByLabelText('有效结束日期'), { target: { value: '2026-12-31' } });
  fireEvent.change(screen.getByLabelText('仍未解决的条件（每行一项）'), { target: { value: '归类待核查\n附加税待核查' } });
  fireEvent.click(screen.getByText('保存不可变草稿'));
  await waitFor(() => expect(workspaceRequest).toHaveBeenCalledWith('/policy-releases', expect.objectContaining({
    method: 'POST', body: expect.objectContaining({ classification_confirmed: false, additional_measures_resolved: false,
      unresolved_conditions: ['归类待核查', '附加税待核查'] }),
  })));
});
