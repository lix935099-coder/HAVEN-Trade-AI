import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import ProductWorkbench from '../ProductWorkbench';
import goldSkus from '../../../../../backend/tests/fixtures/trade/gold_skus.json';

const manualReview = {
  snapshot_id: '1f9a2751-f7f2-4bf0-afe3-b27ccf70798b',
  as_of: '2026-11-16',
  status: 'MANUAL_REVIEW',
  matched_policies: [],
  tax: { status: 'MANUAL_REVIEW', tax_items: [], reason: 'MISSING_HS_CODE' },
  profit: null,
  review_reasons: ['MISSING_HS_CODE'],
  assumptions: [],
};

let fetchMock;

beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function fill(label, value) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

function fillRequired() {
  fillProductBasics();
  for (const [label] of assumptions) fill(label, '0');
}

const assumptions = [
  ['单件包装成本', 'packaging'],
  ['单件头程物流', 'first_mile'],
  ['单件尾程配送', 'last_mile'],
  ['平台佣金率 (%)', 'platform_fee_rate'],
  ['广告费率 (%)', 'ad_fee_rate'],
  ['退货损失率 (%)', 'return_loss_rate'],
  ['目标贡献利润率 (%)', 'target_contribution_margin'],
];

function fillProductBasics() {
  fill('SKU', 'USB-01');
  fill('目标市场', 'US');
  fill('单件售价', '40.00');
  fill('单件采购成本', '9.50');
  fill('结算币种', 'USD');
  fill('政策基准日期', '2026-11-16');
}

function submit() {
  fireEvent.click(screen.getByRole('button', { name: '测算贡献利润' }));
}

function respond(payload) {
  fetchMock.mockResolvedValue({ ok: true, json: async () => payload });
}

describe('ProductWorkbench', () => {
  it('guides missing origin and value, then preserves an explicit zero taxable amount', async () => {
    respond(manualReview);
    render(<ProductWorkbench />);
    fireEvent.click(screen.getByRole('button', { name: '填入美国虚构样例' }));
    fill('原产地代码', '');
    fill('计税价格', '');
    submit();
    expect(screen.getByText('MISSING_ORIGIN')).toBeTruthy();
    expect(screen.getByText(/无法判断原产地条件/).textContent).toContain('填写实际原产国');
    expect(screen.getByText('MISSING_TAXABLE_VALUE')).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
    fill('原产地代码', 'CN');
    fill('计税价格', '0');
    submit();
    await screen.findByText('人工复核');
    expect(JSON.parse(fetchMock.mock.calls[0][1].body).product.taxable_value).toEqual({ amount: '0', currency: 'USD' });
  });

  it.each([['美国', 'us'], ['德国', 'eu-de']])('submits the %s synthetic sample using the golden inputs', async (country, caseName) => {
    respond(manualReview);
    render(<ProductWorkbench />);
    fireEvent.click(screen.getByRole('button', { name: `填入${country}虚构样例` }));
    expect(fetchMock).not.toHaveBeenCalled();
    submit();
    await screen.findByText('人工复核');
    const expected = structuredClone(goldSkus.cases.find((item) => item.case === caseName).request);
    for (const key of ['platform_fee_rate', 'ad_fee_rate', 'return_loss_rate', 'target_contribution_margin']) {
      expected.product[key] = String(Number(expected.product[key]));
    }
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ ...expected, include_announced: false });
    fireEvent.click(screen.getByRole('button', { name: '填入美国虚构样例' }));
    expect(screen.queryByText('人工复核')).toBeNull();
    expect(screen.queryByLabelText('进口 VAT 抵扣')).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('blocks submission when SKU, market, sale price, cost or currency is missing', () => {
    render(<ProductWorkbench />);
    submit();

    for (const message of ['请输入 SKU', '请选择目标市场', '请输入单件售价', '请输入单件采购成本', '请输入结算币种']) {
      expect(screen.getByText(message)).toBeTruthy();
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('requires every cost and rate assumption and accepts explicit zero', async () => {
    respond(manualReview);
    render(<ProductWorkbench />);
    fillProductBasics();
    fill('HS 编码候选', '854442');

    for (const [label] of assumptions) expect(screen.getByLabelText(label).value).toBe('');
    submit();
    for (const [label] of assumptions) expect(screen.getByLabelText(label).getAttribute('aria-invalid')).toBe('true');
    expect(fetchMock).not.toHaveBeenCalled();

    for (const [label] of assumptions) fill(label, '0');
    submit();
    await screen.findByText('人工复核');
    const product = JSON.parse(fetchMock.mock.calls[0][1].body).product;
    for (const [, key] of assumptions) expect(product[key]).toBe('0');
  });

  it('requires an EU member state only for EU and submits the VAT setting', async () => {
    respond(manualReview);
    render(<ProductWorkbench />);
    fillRequired();

    expect(screen.queryByLabelText('欧盟成员国')).toBeNull();
    fill('目标市场', 'EU');
    submit();
    expect(screen.getByText('请选择欧盟成员国')).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();

    fill('欧盟成员国', 'DE');
    fill('进口 VAT 抵扣', 'false');
    submit();
    await screen.findByText('人工复核');
    const payload = JSON.parse(fetchMock.mock.calls[0][1].body);
    expect(payload.product).toMatchObject({
      market: 'EU', eu_member_state: 'DE', import_vat_recoverable: false,
    });
    fill('目标市场', 'US');
    expect(screen.queryByLabelText('欧盟成员国')).toBeNull();
    expect(screen.queryByLabelText('进口 VAT 抵扣')).toBeNull();
  });

  it('enforces all percentage bounds before making the v3 request', () => {
    render(<ProductWorkbench />);
    fillRequired();
    fill('平台佣金率 (%)', '101');
    fill('广告费率 (%)', '-1');
    fill('退货损失率 (%)', '100.001');
    fill('目标贡献利润率 (%)', '-0.01');
    submit();

    expect(screen.getAllByText('请输入 0 至 100 之间的百分比')).toHaveLength(4);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('displays manual review when the HS code is missing and sends exact v3 fields', async () => {
    respond(manualReview);
    render(<ProductWorkbench />);
    fillRequired();
    fill('平台佣金率 (%)', '12.345');
    fill('计税价格', '12.00');
    fill('计税币种', 'USD');
    submit();

    expect(await screen.findByText('人工复核')).toBeTruthy();
    expect(screen.getByText('缺少 HS 编码')).toBeTruthy();
    const [url, options] = fetchMock.mock.calls[0];
    expect(url).toMatch(/\/api\/v3\/trade\/calculate$/);
    expect(options.method).toBe('POST');
    expect(JSON.parse(options.body)).toEqual({
      as_of: '2026-11-16',
      include_announced: false,
      product: {
        sku: 'USB-01',
        description: '',
        market: 'US',
        origin: 'CN',
        currency: 'USD',
        sale_price: '40.00',
        purchase_cost: '9.50',
        taxable_value: { amount: '12.00', currency: 'USD' },
        packaging: '0',
        first_mile: '0',
        last_mile: '0',
        platform_fee_rate: '0.12345',
        ad_fee_rate: '0',
        return_loss_rate: '0',
        fulfillment_mode: 'direct',
        target_contribution_margin: '0',
      },
    });
  });

  it('displays the API policy, money, rates, and every assumption', async () => {
    respond({
      ...manualReview,
      status: 'COMPUTED',
      review_reasons: [],
      matched_policies: [{
        policy_id: 'US-PARCEL',
        version: 'v1',
        status: 'EFFECTIVE',
        source_authority: 'U.S. Customs and Border Protection',
        source_url: 'https://www.cbp.gov/',
        effective_from: '2026-01-01',
        effective_to: null,
        rules: [{ fee_type: 'FIXED_PARCEL_FEE', hs_prefix: null }],
      }],
      tax: {
        status: 'COMPUTED',
        tax_items: [{
          fee_type: 'FIXED_PARCEL_FEE',
          amount: { amount: '3.01', currency: 'USD' },
          contribution_cost: { amount: '2.01', currency: 'USD' },
          policy_id: 'US-PARCEL',
          policy_version: 'v1',
          formula: 'fixed_amount',
        }],
      },
      profit: {
        contribution_profit: { amount: '9007199254740993.27', currency: 'USD' },
        contribution_margin: '0.234567',
        break_even_price: { amount: '18.75', currency: 'USD' },
        target_price: { amount: '27.96', currency: 'USD' },
      },
      assumptions: ['价格包含运费', '固定成本未分摊'],
    });
    render(<ProductWorkbench />);
    fillRequired();
    fill('HS 编码候选', '854442');
    submit();

    expect(await screen.findByText('U.S. Customs and Border Protection')).toBeTruthy();
    for (const value of [
      '2026-01-01', '正式生效', '854442', '本次响应缺少可确认的规则明细', '已计算税费', '固定包裹费',
      'USD 3.01', 'USD 2.01', 'USD 9007199254740993.27', '23.46%',
      'USD 18.75', 'USD 27.96', '价格包含运费', '固定成本未分摊',
    ]) {
      expect(screen.getByText(value)).toBeTruthy();
    }
    expect(screen.queryByText(/净利润/)).toBeNull();
    expect(screen.queryByText(/已匹配（HS 候选/)).toBeNull();
  });

  it('shows a returned policy version even when missing VAT recoverability blocks the tax calculation', async () => {
    respond({
      ...manualReview,
      status: 'NOT_COMPUTABLE',
      matched_policies: [{
        policy_id: 'EU-VAT',
        version: 'v1',
        status: 'EFFECTIVE',
        source_authority: 'EU VAT authority',
        source_url: 'https://example.test/vat',
        effective_from: '2026-01-01',
        effective_to: null,
        rules: [{ fee_type: 'IMPORT_VAT', hs_prefix: '8544' }],
      }],
      tax: { status: 'NOT_COMPUTABLE', tax_items: [], reason: 'MISSING_VAT_RECOVERABILITY' },
      review_reasons: ['MISSING_VAT_RECOVERABILITY'],
    });
    render(<ProductWorkbench />);
    fillRequired();
    fill('目标市场', 'EU');
    fill('欧盟成员国', 'DE');
    fill('HS 编码候选', '854442');
    submit();

    expect(await screen.findByText('EU VAT authority')).toBeTruthy();
    expect(screen.getByRole('list', { name: '接口返回的政策版本' })).toBeTruthy();
    expect(screen.getByText('854442')).toBeTruthy();
    // A policy version alone does not identify which of its rules matched.
    expect(screen.queryByRole('list', { name: '命中规则依据' })).toBeNull();
    expect(screen.getByText('税费无法计算')).toBeTruthy();
    expect(screen.getByText('进口 VAT 抵扣情况待确认')).toBeTruthy();
    expect(screen.queryByText(/待核验（HS 候选/)).toBeNull();
  });

  it('preserves field-level API errors on the form', async () => {
    fetchMock.mockResolvedValue({
      ok: false,
      status: 422,
      json: async () => ({
        detail: [{ loc: ['body', 'product', 'US', 'currency'], msg: 'Invalid ISO code' }],
      }),
    });
    render(<ProductWorkbench />);
    fillRequired();
    submit();
    expect(await screen.findByText('Invalid ISO code')).toBeTruthy();
    expect(screen.getByLabelText('结算币种').getAttribute('aria-invalid')).toBe('true');
  });

  it('posts the CSV as multipart and displays every row-level error', async () => {
    respond({
      imported: 1,
      errors: [{ row: 3, sku: 'BAD-2', errors: [
        { field: 'EU.eu_member_state', message: 'Field required' },
        { field: null, message: 'The product could not be stored.' },
      ] }],
    });
    render(<ProductWorkbench />);
    const file = new File(['sku,market\nUSB-01,US\nBAD-2,EU'], 'products.csv', { type: 'text/csv' });
    fireEvent.change(screen.getByLabelText('选择 CSV 文件'), { target: { files: [file] } });
    fireEvent.click(screen.getByRole('button', { name: '导入 CSV' }));

    expect(await screen.findByText('成功导入 1 条商品')).toBeTruthy();
    expect(screen.getByText('第 3 行 · BAD-2')).toBeTruthy();
    expect(screen.getByText('EU.eu_member_state · Field required')).toBeTruthy();
    expect(screen.getByText('The product could not be stored.')).toBeTruthy();
    const [url, options] = fetchMock.mock.calls[0];
    expect(url).toMatch(/\/api\/v3\/trade\/products\/import$/);
    expect(options.body.get('file')).toBe(file);
    expect(options.headers).toBeUndefined();
  });
});


it('opens scenario comparison from the submitted product and clears it when the product changes', async () => {
  fetchMock.mockResolvedValueOnce({
    ok: true,
    json: async () => ({ ...manualReview, status: 'COMPUTED', review_reasons: [] }),
  });
  fetchMock.mockImplementationOnce(() => new Promise(() => {}));
  render(<ProductWorkbench />);
  fillRequired();
  fill('HS 编码候选', '854442');
  submit();
  await screen.findByRole('heading', { name: '情景实验室' });
  expect(screen.getByLabelText('情景政策日期').value).toBe('2026-11-16');
  fill('最高允许涨价 (%)', '0');
  fireEvent.click(screen.getByRole('button', { name: '重新测算' }));

  const baseline = JSON.parse(fetchMock.mock.calls[0][1].body);
  const scenario = JSON.parse(fetchMock.mock.calls[1][1].body);
  expect(scenario.product).toEqual(baseline.product);
  expect(scenario.baseline_as_of).toBe(baseline.as_of);
  fill('SKU', 'USB-02');
  expect(screen.getByRole('link', { name: /前往基准测算/ })).toBeTruthy();
});


it.each([
  { name: 'announced-only', status: 'MANUAL_REVIEW', withAnnounced: 'COMPUTED' },
  { name: 'mixed effective and announced fees', status: 'COMPUTED', withAnnounced: 'COMPUTED' },
  { name: 'effective and announced same-fee conflict', status: 'COMPUTED', withAnnounced: 'MANUAL_REVIEW' },
])('keeps the effective baseline and gates Scenario Lab for $name', async ({ name, status, withAnnounced }) => {
  const money = (amount) => ({ amount, currency: 'USD' });
  const effectiveProfit = {
    revenue: money('40.00'), contribution_profit: money('26.50'), contribution_margin: '0.66',
  };
  const review = {
    ...manualReview,
    tax: { ...manualReview.tax, reason: 'NO_APPLICABLE_RULE' },
    review_reasons: ['NO_APPLICABLE_RULE'],
  };
  const calculated = {
    ...manualReview, status: 'COMPUTED', review_reasons: [], profit: effectiveProfit,
    tax: { status: 'COMPUTED', tax_items: [], reason: null },
  };
  const effectiveOnly = status === 'COMPUTED' ? calculated : review;
  const mixed = withAnnounced === 'COMPUTED'
    ? { ...calculated, profit: { ...effectiveProfit, contribution_profit: money('24.50') } }
    : { ...review, review_reasons: ['CONFLICTING_RULES'] };
  fetchMock.mockImplementation(async (url, options) => {
    const payload = JSON.parse(options.body);
    const response = url.endsWith('/calculate')
      ? (payload.include_announced ? mixed : effectiveOnly)
      : {
        comparison: {
          baseline: { status, profit: effectiveProfit },
          scenarios: [{ mode: 'FULL', status: withAnnounced, profit: mixed.profit }],
          target_margin: { status: withAnnounced, profit: mixed.profit },
        },
        review_reasons: mixed.review_reasons,
        actions: [],
      };
    return { ok: true, json: async () => response };
  });
  render(<ProductWorkbench />);
  fillRequired();
  fill('HS 编码候选', '854442');
  const formerWorkbenchOption = screen.queryByRole('checkbox', { name: '纳入已公布待生效的政策' });
  if (formerWorkbenchOption) fireEvent.click(formerWorkbenchOption);
  submit();
  await screen.findByRole('region', { name: '贡献利润看板' });

  expect(JSON.parse(fetchMock.mock.calls[0][1].body).include_announced).toBe(false);
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole('checkbox', { name: '纳入已公布待生效的政策' })).toBeNull();
  if (status === 'MANUAL_REVIEW') {
    expect(screen.getByRole('link', { name: /前往基准测算/ })).toBeTruthy();
    expect(screen.getByText('未找到适用的政策规则')).toBeTruthy();
    return;
  }

  const dashboard = within(screen.getByRole('region', { name: '贡献利润看板' }));
  expect(dashboard.getByText('USD 26.50')).toBeTruthy();
  expect(dashboard.queryByText('USD 24.50')).toBeNull();
  const scenario = within(screen.getByRole('region', { name: '情景实验室' }));
  const announced = scenario.getByRole('checkbox', { name: '情景纳入已公布待生效的政策' });
  expect(announced.checked).toBe(false);
  fireEvent.click(announced);
  fill('最高允许涨价 (%)', '10');
  fireEvent.click(scenario.getByRole('button', { name: '重新测算' }));

  const [url, options] = fetchMock.mock.calls[1];
  expect(url).toMatch(/\/scenarios$/);
  expect(JSON.parse(options.body).include_announced).toBe(true);
  const table = within(await scenario.findByRole('table'));
  const contributionRow = table.getByRole('rowheader', { name: '调整后单件贡献利润' }).parentElement;
  expect(within(contributionRow).getAllByRole('cell')[0].textContent).toBe('USD 26.50');
  expect(dashboard.getByText('USD 26.50')).toBeTruthy();
  if (name === 'effective and announced same-fee conflict') {
    expect(scenario.getByText('CONFLICTING_RULES')).toBeTruthy();
    expect(screen.getByRole('heading', { name: '情景实验室' })).toBeTruthy();
  }
});


it('downloads the shown snapshot evidence without running the decision again', async () => {
  const pack = { snapshot_id: manualReview.snapshot_id, status: manualReview.status };
  respond({ ...manualReview, evidence_pack: pack });
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  const createObjectURL = vi.fn(() => 'blob:haven-test');
  const revokeObjectURL = vi.fn();
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = createObjectURL;
    static revokeObjectURL = revokeObjectURL;
  });

  try {
    render(<ProductWorkbench />);
    fillRequired();
    submit();
    fireEvent.click(await screen.findByRole('button', { name: '下载证据包（JSON）' }));
    expect(createObjectURL.mock.calls[0][0].type).toBe('application/json');
    expect(click.mock.contexts[0].download).toBe(`haven-${manualReview.snapshot_id}.json`);
    await waitFor(() => expect(revokeObjectURL).toHaveBeenCalledWith('blob:haven-test'), { timeout: 2000 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  } finally {
    click.mockRestore();
  }
});


it('offers only direct fulfillment', () => {
  render(<ProductWorkbench />);
  const fulfillment = screen.getByLabelText('履约方式');
  expect(fulfillment.value).toBe('direct');
  expect([...fulfillment.options].map((option) => option.value).filter(Boolean)).toEqual(['direct']);
});


it.each([
  ['单件采购成本', '', '请输入单件采购成本'],
  ['单件采购成本', '-0.001', '请输入大于或等于 0 的金额'],
  ['单件采购成本', '10000000000', '金额按分舍入后不得超过'],
  ['单件售价', '0.004', '单件售价按分舍入后必须至少'],
  ['目标贡献利润率 (%)', '100.01', '请输入 0 至 100'],
  ['结算币种', 'RMB', '人民币币种代码请填写 CNY'],
  ['计税币种', 'EUR', 'CURRENCY_MISMATCH'],
])('validates financial input %s=%s without losing the draft', (label, value, message) => {
  render(<ProductWorkbench />);
  fireEvent.click(screen.getByRole('button', { name: '填入美国虚构样例' }));
  fill(label, value);
  submit();
  expect(fetchMock).not.toHaveBeenCalled();
  expect(screen.getByLabelText(label).getAttribute('aria-invalid')).toBe('true');
  expect(screen.getByLabelText(label).value).toBe(value);
  expect(screen.getByText(new RegExp(message))).toBeTruthy();
});

it.each(['0', '20', '45.50', '99', '100'])('submits %s percent without rounding the input', async (percent) => {
  respond(manualReview);
  render(<ProductWorkbench />);
  fireEvent.click(screen.getByRole('button', { name: '填入美国虚构样例' }));
  fill('目标贡献利润率 (%)', percent);
  fill('单件采购成本', '0');
  submit();
  await screen.findByText('人工复核');
  const product = JSON.parse(fetchMock.mock.calls[0][1].body).product;
  expect(Number(product.target_contribution_margin)).toBe(Number(percent) / 100);
  expect(product.purchase_cost).toBe('0');
  expect(screen.getByLabelText('财务输入口径').textContent).toContain('修改币种代码不会换算金额');
});
