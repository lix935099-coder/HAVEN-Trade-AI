import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import ScenarioLab from '../ScenarioLab';

const product = { sku: 'USB-01', currency: 'USD', first_mile: '2.00', last_mile: '3.00' };
const money = (amount) => ({ amount, currency: 'USD' });
function outcome(mode, price, profit, margin, monthly = null, threshold = null) {
  return {
    mode,
    status: 'COMPUTED',
    profit: {
      revenue: money(price),
      contribution_profit: money(profit),
      contribution_margin: margin,
    },
    monthly_contribution_at_reference_volume: monthly && money(monthly),
    max_sales_volume_decline: threshold,
  };
}

const full = outcome('FULL', '44.00', '12.34', '0.28', '1234.00', '0.053');
const initial = {
  status: 'COMPUTED',
  review_reasons: [],
  comparison: {
    baseline: outcome(null, '40.00', '11.69', '0.29'),
    scenarios: [full, outcome('PARTIAL', '42.00', '11.29', '0.27'), outcome('ABSORB', '40.00', '10.21', '0.25')],
    target_margin: outcome(null, '45.00', '13.20', '0.29'),
  },
  actions: [{
    kind: 'full_pass_through',
    result: full,
    feasibility: 'infeasible',
    implementation_cost: money('5.00'),
    response_days: 0,
    risk_notes: ['Buyer demand may fall after a price increase.'],
    evidence_status: 'hypothetical_inputs',
    reasons: ['MAX_PRICE_INCREASE_EXCEEDED'],
    price_increase: '0.10',
  }, {
    kind: 'market_migration',
    result: null,
    feasibility: 'requires_market_validation',
    implementation_cost: null,
    response_days: null,
    risk_notes: ['Destination demand, tax treatment, and fulfillment costs need validation.'],
    evidence_status: 'requires_market_validation',
    reasons: [],
  }],
};

function fill(name, value) {
  fireEvent.change(screen.getByLabelText(name), { target: { value } });
}

function setup() {
  const fetchMock = vi.fn();
  vi.stubGlobal('fetch', fetchMock);
  render(<ScenarioLab product={product} baselineAsOf="2026-11-16" />);
  fill('最高允许涨价 (%)', '9');
  return fetchMock;
}

function response(payload) {
  return { ok: true, json: async () => payload };
}

function recalculate() {
  fireEvent.click(screen.getByRole('button', { name: '重新测算' }));
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('ScenarioLab', () => {
  it('cancels immediately, allows retry and ignores a late cancelled response', async () => {
    const fetchMock = setup();
    let finish;
    fetchMock.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    recalculate();
    const signal = fetchMock.mock.calls[0][1].signal;
    fireEvent.click(screen.getByRole('button', { name: '取消情景请求' }));
    expect(signal.aborted).toBe(true);
    await screen.findByRole('alert');
    fetchMock.mockResolvedValueOnce(response(initial));
    recalculate();
    await screen.findByRole('table');
    await act(async () => finish(response({ ...initial, comparison: { ...initial.comparison, scenarios: [] } })));
    expect(within(screen.getByRole('table')).getByText('新增税费全额加价')).toBeTruthy();
  });

  it('invalidates a pending request when the product changes', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const { rerender } = render(<ScenarioLab product={product} baselineAsOf="2026-11-16" />);
    fill('最高允许涨价 (%)', '9');
    let finish;
    fetchMock.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    recalculate();
    const signal = fetchMock.mock.calls[0][1].signal;
    rerender(<ScenarioLab product={{ ...product, sku: 'NEW' }} baselineAsOf="2026-11-16" />);
    expect(signal.aborted).toBe(true);
    await act(async () => finish(response(initial)));
    expect(screen.queryByRole('table')).toBeNull();
  });

  it('sends the three pass-through presets with custom assumptions and displays server metrics', async () => {
    const fetchMock = setup();
    fetchMock.mockResolvedValue(response(initial));
    for (const name of ['新增税费全额加价', '新增税费部分加价（50%）', '卖家自行承担新增税费']) {
      expect(screen.getByRole('checkbox', { name }).checked).toBe(true);
    }
    fill('情景政策日期', '2026-12-01');
    fireEvent.click(screen.getByRole('checkbox', { name: '情景纳入已公布待生效的政策' }));
    fill('假设从价关税税率 (%)', '12.5');
    fill('情景单件头程物流 (USD)', '0');
    fill('情景单件尾程配送 (USD)', '4.50');
    fill('参考月销量（件）', '100');
    recalculate();

    const [url, request] = fetchMock.mock.calls[0];
    expect(url).toMatch(/\/api\/v3\/trade\/scenarios$/);
    expect(JSON.parse(request.body)).toMatchObject({
      product,
      baseline_as_of: '2026-11-16',
      scenario_as_of: '2026-12-01',
      include_announced: true,
      baseline_monthly_volume: '100',
      modes: ['FULL', 'PARTIAL', 'ABSORB'],
      constraints: { max_price_increase: '0.09' },
      adjustments: { duty_rate: '0.125', first_mile: '0', last_mile: '4.50' },
    });

    const table = within(await screen.findByRole('table', { name: '情景测算对比' }));
    for (const text of ['基准', '新增税费全额加价', '新增税费部分加价（50%）', '卖家自行承担新增税费', 'USD 44.00', 'USD 12.34', '28.00%', 'USD 1234.00', '5.30%']) {
      expect(table.getByText(text)).toBeTruthy();
    }
    expect(table.getByRole('rowheader', { name: '相对基准的单件贡献利润损失' })).toBeTruthy();
    expect(screen.getByText('参考销量只用于计算月贡献，销量下降阈值用于敏感性分析。')).toBeTruthy();
    expect(table.queryByRole('rowheader', { name: /预计月销量|预测销量/ })).toBeNull();
  });

  it('clears superseded values, shows recalculation and requests only selected presets', async () => {
    const fetchMock = setup();
    fetchMock.mockResolvedValueOnce(response(initial));
    recalculate();
    await screen.findByRole('table');

    fireEvent.click(screen.getByRole('checkbox', { name: '新增税费部分加价（50%）' }));
    expect(screen.queryByRole('table')).toBeNull();
    let finish;
    fetchMock.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    recalculate();
    expect(screen.getByRole('status').textContent).toContain('正在重新测算');
    expect(JSON.parse(fetchMock.mock.calls[1][1].body).modes).toEqual(['FULL', 'ABSORB']);
    const updated = {
      ...initial,
      comparison: {
        ...initial.comparison,
        scenarios: [outcome('FULL', '46.50', '12.94', '0.28'), initial.comparison.scenarios[2]],
      },
    };
    await act(async () => finish(response(updated)));
    const table = within(screen.getByRole('table'));
    expect(table.getByText('USD 46.50')).toBeTruthy();
    expect(table.queryByText('新增税费部分加价（50%）')).toBeNull();
    expect(table.queryByText('USD 1234.00')).toBeNull();
  });

  it('shows price infeasibility, computed effect, cost, response time, risk and validation status', async () => {
    setup().mockResolvedValue(response(initial));
    recalculate();
    const action = within(await screen.findByRole('article', { name: '新增税费全额加价' }));
    for (const text of ['超过最高允许涨价', 'USD 12.34', 'USD 5.00', '0 天', '提价后买家需求可能下降。', '含假设输入']) {
      expect(action.getByText(text)).toBeTruthy();
    }
    const migration = within(screen.getByRole('article', { name: '转向其他市场' }));
    expect(migration.getAllByText('需要市场验证')).toHaveLength(2);
    expect(migration.getByText('预期效果待验证')).toBeTruthy();
  });

  it('keeps a server error visible and supports retry', async () => {
    const fetchMock = setup();
    fetchMock.mockRejectedValueOnce(new Error('网络连接中断')).mockResolvedValueOnce(response(initial));
    recalculate();
    expect((await screen.findByRole('alert')).textContent).toContain('网络连接中断');
    recalculate();
    expect(await screen.findByRole('table')).toBeTruthy();
  });
});
