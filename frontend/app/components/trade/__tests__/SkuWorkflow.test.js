import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import ProductWorkbench from '../ProductWorkbench';
import goldSkus from '../../../../../backend/tests/fixtures/trade/gold_skus.json';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('cancels CSV import without adding a late result to the SKU list', async () => {
  let finish;
  const fetchMock = vi.fn(() => new Promise((resolve) => { finish = resolve; }));
  vi.stubGlobal('fetch', fetchMock);
  render(<ProductWorkbench />);
  fireEvent.change(screen.getByLabelText('选择 CSV 文件'), { target: { files: [new File(['sku'], 'products.csv')] } });
  fireEvent.click(screen.getByRole('button', { name: '导入 CSV' }));
  const signal = fetchMock.mock.calls[0][1].signal;
  fireEvent.click(screen.getByText('取消导入请求'));
  expect(signal.aborted).toBe(true);
  await screen.findByRole('alert');
  finish({ ok: true, json: async () => ({ imported: 1, errors: [], products: [{ product: samples[0], row: 2 }] }) });
  await waitFor(() => expect(screen.queryByText('成功导入 1 条商品')).toBeNull());
  expect(within(screen.getByRole('region', { name: 'SKU 商品列表' })).queryByText('DEMO-US')).toBeNull();
});

const samples = goldSkus.cases.slice(0, 2).map((item) => item.request.product);
const money = (amount, currency) => ({ amount, currency });

function calculated(product) {
  const amount = product.market === 'US' ? '45.50' : '47.00';
  return {
    snapshot_id: `${product.sku}-snapshot`, as_of: '2026-11-16', status: 'COMPUTED',
    assumptions: [], review_reasons: [], matched_policies: [], evidence_pack: {},
    tax: { status: 'COMPUTED', reason: null, tax_items: [], coverage: null },
    profit: { status: 'COMPUTED', contribution_profit: money(amount, product.currency),
      contribution_margin: product.market === 'US' ? '0.455' : '0.47', controllable_costs: {} },
  };
}

function setup(rows = samples, calculate = (product) => calculated(product)) {
  const requests = [];
  const fetchMock = vi.fn(async (url, options) => {
    if (url.endsWith('/products/import')) return { ok: true, json: async () => ({
      imported: rows.length, errors: [], products: rows.map((product, index) => ({
        row: index + 2, product, status: product.sale_price == null ? 'NEEDS_INPUT' : 'READY', issues: [],
      })),
    }) };
    if (url.endsWith('/calculate')) {
      const request = JSON.parse(options.body);
      requests.push(request);
      const result = await calculate(request.product);
      return { ok: true, json: async () => result };
    }
    throw Error(`Unexpected URL ${url}`);
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<ProductWorkbench />);
  const file = new File(['sku,description\n'], 'products.csv', { type: 'text/csv' });
  fireEvent.change(screen.getByLabelText('选择 CSV 文件'), { target: { files: [file] } });
  fireEvent.click(screen.getByRole('button', { name: '导入 CSV' }));
  return { requests, fetchMock };
}

it('shows imported US and German rows, then loads complete editable input', async () => {
  setup();
  const list = screen.getByRole('region', { name: 'SKU 商品列表' });
  await waitFor(() => expect(within(list).getAllByRole('checkbox').length).toBeGreaterThan(0));
  expect(within(list).getByText('DEMO-US')).toBeTruthy();
  expect(within(list).getByText('DEMO-EU-DE')).toBeTruthy();
  expect(within(list).getByText('USD 100.00')).toBeTruthy();
  expect(within(list).getByText('EUR 100.00')).toBeTruthy();
  const row = within(list).getByText('DEMO-EU-DE').closest('tr');
  fireEvent.click(within(row).getByRole('button', { name: '查看 / 编辑' }));
  expect(screen.getByLabelText('欧盟成员国').value).toBe('DE');
  expect(screen.getByLabelText('进口 VAT 抵扣').value).toBe('true');
  expect(screen.getByLabelText('平台佣金率 (%)').value).toBe('10');
  expect(screen.getByLabelText('计税价格').value).toBe('50.00');
});

it('measures selected SKUs independently and preserves success beside failure', async () => {
  const { requests } = setup(samples, (product) => product.market === 'EU' ? {
    snapshot_id: 'blocked', as_of: '2026-11-16', status: 'NOT_COMPUTABLE',
    assumptions: [], review_reasons: ['POLICY_COVERAGE_UNKNOWN'], matched_policies: [], evidence_pack: {},
    tax: { status: 'NOT_COMPUTABLE', reason: 'POLICY_COVERAGE_UNKNOWN', tax_items: [], coverage: null }, profit: null,
  } : calculated(product));
  const list = screen.getByRole('region', { name: 'SKU 商品列表' });
  await waitFor(() => expect(within(list).getAllByRole('checkbox').length).toBeGreaterThan(0));
  fireEvent.click(within(list).getByRole('checkbox', { name: '选择 DEMO-US' }));
  fireEvent.click(within(list).getByRole('checkbox', { name: '选择 DEMO-EU-DE' }));
  fireEvent.click(within(list).getByRole('button', { name: /批量独立测算/ }));
  await within(list).findByText('USD 45.50');
  expect(requests.map((request) => request.product.sku).sort()).toEqual(['DEMO-EU-DE', 'DEMO-US']);
  expect(requests.every((request) => request.as_of === '2026-11-16')).toBe(true);
  const us = within(list).getByText('DEMO-US').closest('tr');
  const de = within(list).getByText('DEMO-EU-DE').closest('tr');
  expect(within(us).getByText('45.50%')).toBeTruthy();
  expect(within(de).getByText(/POLICY_COVERAGE_UNKNOWN/)).toBeTruthy();
  expect(within(de).getAllByText('—')).toHaveLength(2);
  fireEvent.click(within(us).getByRole('button', { name: '查看 / 编辑' }));
  expect(within(screen.getByRole('region', { name: '贡献利润看板' })).getByText('USD 45.50')).toBeTruthy();
});

it('invalidates only the edited SKU result and revalidates its values', async () => {
  const { requests } = setup();
  const list = screen.getByRole('region', { name: 'SKU 商品列表' });
  await waitFor(() => expect(within(list).getAllByRole('checkbox').length).toBeGreaterThan(0));
  fireEvent.click(within(list).getByRole('checkbox', { name: '选择 DEMO-US' }));
  fireEvent.click(within(list).getByRole('checkbox', { name: '选择 DEMO-EU-DE' }));
  fireEvent.click(within(list).getByRole('button', { name: /批量独立测算/ }));
  await within(list).findByText('USD 45.50');
  const us = within(list).getByText('DEMO-US').closest('tr');
  const de = within(list).getByText('DEMO-EU-DE').closest('tr');
  fireEvent.click(within(us).getByRole('button', { name: '查看 / 编辑' }));
  fireEvent.change(screen.getByLabelText('单件采购成本'), { target: { value: '-1' } });
  expect(screen.getByLabelText('单件采购成本').getAttribute('aria-invalid')).toBe('true');
  expect(within(us).queryByText('USD 45.50')).toBeNull();
  expect(within(de).getByText('EUR 47.00')).toBeTruthy();
  expect(screen.queryByRole('region', { name: '贡献利润看板' })).toBeNull();
  fireEvent.change(screen.getByLabelText('单件采购成本'), { target: { value: '21.00' } });
  fireEvent.click(screen.getByRole('button', { name: '测算贡献利润' }));
  await within(us).findByText('USD 45.50');
  expect(requests.at(-1).product.purchase_cost).toBe('21.00');
  expect(requests.at(-1).product.sku).toBe('DEMO-US');
});

it('limits concurrent batch requests to three', async () => {
  const rows = Array.from({ length: 8 }, (_, index) => ({ ...samples[0], sku: `SKU-${index}` }));
  let active = 0;
  let maximum = 0;
  setup(rows, async (product) => {
    active++;
    maximum = Math.max(maximum, active);
    await new Promise((resolve) => setTimeout(resolve, 4));
    active--;
    return calculated(product);
  });
  const list = screen.getByRole('region', { name: 'SKU 商品列表' });
  await waitFor(() => expect(within(list).getAllByRole('checkbox').length).toBeGreaterThan(0));
  for (const row of rows) fireEvent.click(within(list).getByRole('checkbox', { name: `选择 ${row.sku}` }));
  fireEvent.click(within(list).getByRole('button', { name: /批量独立测算/ }));
  await within(list).findAllByText('USD 45.50');
  expect(maximum).toBeLessThanOrEqual(3);
  expect(maximum).toBeGreaterThan(1);
});

it('keeps a successful SKU when another v3 request fails', async () => {
  setup(samples, (product) => {
    if (product.market === 'EU') throw Error('德国测算服务暂时不可用');
    return calculated(product);
  });
  const list = screen.getByRole('region', { name: 'SKU 商品列表' });
  await waitFor(() => expect(within(list).getAllByRole('checkbox').length).toBeGreaterThan(0));
  fireEvent.click(within(list).getByRole('checkbox', { name: '选择 DEMO-US' }));
  fireEvent.click(within(list).getByRole('checkbox', { name: '选择 DEMO-EU-DE' }));
  fireEvent.click(within(list).getByRole('button', { name: /批量独立测算/ }));
  await within(list).findByText('USD 45.50');
  const de = within(list).getByText('DEMO-EU-DE').closest('tr');
  expect(within(de).getByText(/测算失败：德国测算服务暂时不可用/)).toBeTruthy();
  expect(within(de).getAllByText('—')).toHaveLength(2);
});

it('keeps a legacy row with missing sale price visible but blocks its request', async () => {
  const { requests } = setup([{ ...samples[0], sale_price: null }]);
  const list = screen.getByRole('region', { name: 'SKU 商品列表' });
  await waitFor(() => expect(within(list).getAllByRole('checkbox').length).toBeGreaterThan(0));
  expect(within(list).getByText('待补充输入')).toBeTruthy();
  fireEvent.click(within(list).getByRole('checkbox', { name: '选择 DEMO-US' }));
  fireEvent.click(within(list).getByRole('button', { name: /批量独立测算/ }));
  await within(list).findByText(/sale_price: 请输入单件售价/);
  expect(requests).toHaveLength(0);
});

it('rejects reimporting a duplicate SKU into the current list', async () => {
  setup([samples[0]]);
  const list = screen.getByRole('region', { name: 'SKU 商品列表' });
  await waitFor(() => expect(within(list).getAllByRole('checkbox').length).toBeGreaterThan(0));
  await within(list).findByText('DEMO-US');
  fireEvent.click(screen.getByRole('button', { name: '导入 CSV' }));
  await screen.findByText(/当前页面已有同名 SKU/);
  expect(within(list).getAllByRole('row')).toHaveLength(2);
});

it('ignores an in-flight response after the policy date changes', async () => {
  let finishFirst;
  let calls = 0;
  const { requests } = setup([samples[0]], () => {
    calls++;
    return calls === 1 ? new Promise((resolve) => { finishFirst = resolve; }) : calculated(samples[0]);
  });
  const list = screen.getByRole('region', { name: 'SKU 商品列表' });
  await waitFor(() => expect(within(list).getAllByRole('checkbox').length).toBeGreaterThan(0));
  fireEvent.click(within(list).getByRole('checkbox', { name: '选择 DEMO-US' }));
  fireEvent.click(within(list).getByRole('button', { name: /批量独立测算/ }));
  await within(list).findByText('测算中');
  fireEvent.change(within(list).getByLabelText('批量政策基准日期'), { target: { value: '2026-11-17' } });
  finishFirst(calculated(samples[0]));
  await waitFor(() => expect(within(list).getByText('未测算')).toBeTruthy());
  expect(within(list).queryByText('USD 45.50')).toBeNull();
  await waitFor(() => expect(within(list).getByRole('button', { name: /批量独立测算/ }).disabled).toBe(false));
  fireEvent.click(within(list).getByRole('button', { name: /批量独立测算/ }));
  await within(list).findByText('USD 45.50');
  expect(requests.map((request) => request.as_of)).toEqual(['2026-11-16', '2026-11-17']);
});
