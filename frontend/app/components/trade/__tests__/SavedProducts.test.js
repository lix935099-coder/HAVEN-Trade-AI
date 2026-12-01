import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import SavedProducts from '../SavedProducts';
import { workspaceRequest } from '../../../../services/tradeApi';

vi.mock('../../../../services/tradeApi', () => ({ workspaceRequest: vi.fn(), downloadSnapshot: vi.fn() }));
afterEach(cleanup);
const record = { product_id: 'p', product_version_id: 12, destination_key: 'US', business_version_no: 2,
  profile: { sku: 'Cable', currency: 'USD', purchase_cost: '20' } };

beforeEach(() => {
  workspaceRequest.mockReset();
  workspaceRequest.mockImplementation(async (path) => path.startsWith('/products?') ? { products: [record] } : { snapshots: [] });
});

it('loads persisted versions and passes exact version for edit and calculation', async () => {
  const onEdit = vi.fn();
  render(<SavedProducts getRequest={() => ({ product: record.profile })} onEdit={onEdit} />);
  await screen.findByText('Cable');
  fireEvent.click(screen.getByText('回填并编辑'));
  expect(onEdit).toHaveBeenCalledWith(record.profile);
  workspaceRequest.mockResolvedValueOnce({ ...record, disposition: 'UNCHANGED' });
  fireEvent.click(screen.getByText('确认保存当前编辑为新版本'));
  await waitFor(() => expect(workspaceRequest).toHaveBeenCalledWith('/products/p/variants/US', expect.objectContaining({
    method: 'PATCH', body: { profile: record.profile, expected_product_version_id: 12 },
  })));
});

it('does not silently retry stale version conflicts', async () => {
  workspaceRequest.mockImplementation(async (path, options) => {
    if (options?.method === 'PATCH') throw new Error('商品版本已变化，请刷新。');
    return path.startsWith('/products?') ? { products: [record] } : { snapshots: [] };
  });
  render(<SavedProducts getRequest={() => ({ product: record.profile })} onEdit={() => {}} />);
  await screen.findByText('Cable');
  fireEvent.click(screen.getByText('回填并编辑'));
  fireEvent.click(screen.getByText('确认保存当前编辑为新版本'));
  await screen.findByText('商品版本已变化，请刷新。');
  expect(workspaceRequest.mock.calls.filter(([, options]) => options?.method === 'PATCH')).toHaveLength(1);
});

it('uses offsets to retrieve products and history beyond the first hundred', async () => {
  workspaceRequest.mockImplementation(async (path) => path.startsWith('/products?')
    ? { products: Array.from({ length: 100 }, (_, index) => ({ ...record, product_version_id: index })) }
    : { snapshots: [] });
  render(<SavedProducts getRequest={() => null} onEdit={() => {}} />);
  await waitFor(() => expect(screen.getAllByText('Cable')).toHaveLength(100));
  fireEvent.click(screen.getByText('下一页商品与历史'));
  await waitFor(() => expect(workspaceRequest).toHaveBeenCalledWith('/products?limit=100&offset=100', expect.anything()));
  expect(workspaceRequest).toHaveBeenCalledWith('/calculations?limit=100&offset=100', expect.anything());
});
