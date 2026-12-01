import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import OfficialPolicyData from '../OfficialPolicyData';
import { workspaceRequest } from '../../../../services/tradeApi';

vi.mock('../../../../services/tradeApi', () => ({ workspaceRequest: vi.fn(), downloadOfficialDocument: vi.fn() }));
afterEach(cleanup);
const source = { source_id: 'us-hts-usb', title: 'USITC HTS 8544.42', url: 'https://hts.usitc.gov/',
  latest_attempt: { status: 'CAPTURED' }, document: { id: 'doc', sha256: 'a'.repeat(64), retrieved_at: '2026-11-21' }, versions: [],
  candidates: [{ id: 'candidate', revision: 1, review_status: 'DRAFT', payload: { description: 'USB cable', raw_rate: 'Free',
    rate_fraction: '0', kind: 'general_duty_candidate', limitations: ['附加税待核查'], usable_for_calculation: false }, events: [] }] };

beforeEach(() => { workspaceRequest.mockReset(); });

it('shows real-source candidates as pending and keeps viewers read-only', async () => {
  workspaceRequest.mockResolvedValue({ sources: [source], user: { role: 'viewer', display_name: '只读者' } });
  render(<OfficialPolicyData getRequest={() => null} />);
  await screen.findByText('USITC HTS 8544.42');
  expect(screen.getByText('Free')).toBeTruthy();
  expect(screen.getByText('附加税待核查')).toBeTruthy();
  expect(screen.queryByRole('button', { name: '核查此候选' })).toBeNull();
});

it('requires the frozen document hash and exact revision for authenticated review', async () => {
  workspaceRequest.mockResolvedValue({ sources: [source], user: { role: 'reviewer', display_name: '审核员' } });
  render(<OfficialPolicyData getRequest={() => null} />);
  fireEvent.click(await screen.findByText('核查此候选'));
  fireEvent.change(screen.getByLabelText('资料核查说明'), { target: { value: '仅核查原文，适用性待确认。' } });
  fireEvent.click(screen.getByText('记录来源已核查'));
  await waitFor(() => expect(workspaceRequest).toHaveBeenCalledWith('/policy-data/candidates/candidate/review', expect.objectContaining({
    method: 'POST', body: { expected_revision: 1, document_sha256: 'a'.repeat(64), status: 'SOURCE_CHECKED', note: '仅核查原文，适用性待确认。' },
  })));
});

it('shows official readiness blockers instead of a simulated profit', async () => {
  workspaceRequest.mockImplementation(async (path) => path === '/policy-data/check'
    ? { status: 'NOT_COMPUTABLE', blockers: [{ code: 'RULESET_NOT_PUBLISHED', message: '完整官方规则尚未发布。' }] }
    : { sources: [source] });
  const request = { product: { sku: 'USB' }, as_of: '2026-11-16' };
  render(<OfficialPolicyData getRequest={() => request} />);
  await screen.findByText('USITC HTS 8544.42');
  fireEvent.click(screen.getByText('检查上方商品的官方政策覆盖'));
  await screen.findByText('完整官方规则尚未发布。');
  expect(screen.getByText('尚不能进行完整真实政策测算')).toBeTruthy();
  expect(workspaceRequest).toHaveBeenCalledWith('/policy-data/check', expect.objectContaining({ body: request }));
});

it('ignores a late scope check after the product form changes', async () => {
  let finish;
  workspaceRequest.mockImplementation((path) => path === '/policy-data/check'
    ? new Promise((resolve) => { finish = resolve; }) : Promise.resolve({ sources: [source] }));
  const getRequest = () => ({ product: { sku: 'old' }, as_of: '2026-11-16' });
  const { rerender } = render(<OfficialPolicyData getRequest={getRequest} requestKey="old" />);
  await screen.findByText('USITC HTS 8544.42');
  fireEvent.click(screen.getByText('检查上方商品的官方政策覆盖'));
  rerender(<OfficialPolicyData getRequest={getRequest} requestKey="new" />);
  await act(async () => finish({ status: 'NOT_COMPUTABLE', blockers: [{ code: 'OLD', message: '旧商品缺口' }] }));
  expect(screen.queryByText('旧商品缺口')).toBeNull();
});
