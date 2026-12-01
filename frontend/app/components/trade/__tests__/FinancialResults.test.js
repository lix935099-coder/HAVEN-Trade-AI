import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { formatRate, formatRuleRate } from '../../../../types/trade';
import ScenarioLab from '../ScenarioLab';
import ProfitImpactDashboard from '../ProfitImpactDashboard';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const money = (amount) => ({ amount, currency: 'USD' });

it('keeps small policy rates visible at their existing four-place precision', () => {
  expect(formatRuleRate('0.000001')).toBe('0.0001%');
  expect(formatRuleRate('0.19')).toBe('19%');
  expect(formatRuleRate('0')).toBe('0%');
  expect(formatRuleRate(null)).toBe('—');
});

it.each([
  ['0', '0.00%'], ['0.20', '20.00%'], ['0.455', '45.50%'], ['0.45496', '45.50%'],
  ['0.45495', '45.50%'], ['0.99', '99.00%'], ['1', '100.00%'], ['1.01', '101.00%'],
  ['-0.00005', '-0.01%'], ['1e-7', '0.00%'], [null, '—'],
])('formats API ratio %s only at display time', (value, expected) => {
  expect(formatRate(value)).toBe(expected);
});

it('shows revenue, individual costs, VAT charge versus cost and model omissions', () => {
  render(<ProfitImpactDashboard sku="DE" result={{ assumptions: [], tax: { tax_items: [
    { fee_type: 'IMPORT_VAT', amount: money('10.83'), contribution_cost: money('0.00') },
  ] }, profit: { revenue: money('100.00'), contribution_profit: money('45.50'), contribution_margin: '0.455',
    controllable_costs: { purchase_cost: money('20.00'), packaging: money('2.00') }, total_variable_cost: money('54.50') } }} />);
  expect(screen.getByText('45.50%')).toBeTruthy();
  expect(screen.getByText('税款 USD 10.83 · 计入成本 USD 0.00')).toBeTruthy();
  expect(screen.getByText(/当前模型未纳入/).textContent).toContain('企业固定经营费用');
});

it.each(['price_search_budget_exceeded', 'price_out_of_range'])('keeps current contribution when %s prevents a price', (reason) => {
  render(<ProfitImpactDashboard sku="US" result={{ assumptions: [], profit: {
    contribution_profit: money('45.50'), target_price_reason: reason,
  } }} />);
  expect(screen.getByText('USD 45.50')).toBeTruthy();
  expect(screen.getByText(reason)).toBeTruthy();
  expect(screen.getByText(/不代表.*无解/)).toBeTruthy();
});

it.each([false, true])('displays all eight scenario values and handles nonpositive baseline=%s', async (nonpositive) => {
  const baseline = nonpositive ? '0.00' : '45.50';
  const full = {
    mode: 'FULL', status: 'COMPUTED',
    profit: { revenue: money('105.00'), contribution_profit: money('44.65'), contribution_margin: '0.425238095238095238' },
    changes: { price_adjustment: money('5.00'), contribution_change: money('-0.85'),
      contribution_change_rate: nonpositive ? null : '-0.01868131868131868',
      contribution_change_reason: nonpositive ? 'NONPOSITIVE_BASELINE_CONTRIBUTION' : null },
  };
  const keep = { ...full, mode: null, profit: { revenue: money('106.02'), contribution_profit: money('45.50'), contribution_margin: '0.42912383' },
    changes: { price_adjustment: money('6.02'), contribution_change: money('0.00'), contribution_change_rate: '0' } };
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({
    review_reasons: [], actions: [], comparison: {
      baseline: { status: 'COMPUTED', profit: { revenue: money('100.00'), contribution_profit: money(baseline) } },
      scenarios: [full], preserve_contribution: keep, target_margin: { status: 'NOT_COMPUTABLE' }, additional_tax_per_unit: money('5.00'),
    },
  }) }));
  render(<ScenarioLab product={{ sku: 'US', currency: 'USD' }} baselineAsOf="2026-11-16" />);
  fireEvent.change(screen.getByLabelText('最高允许涨价 (%)'), { target: { value: '10' } });
  fireEvent.click(screen.getByRole('button', { name: '重新测算' }));
  const table = within(await screen.findByRole('table'));
  for (const label of ['原始售价', '新增计入成本税费（负数为减少）', '售价调整额', '调整后售价',
    '原单件贡献利润', '调整后单件贡献利润', '单件贡献利润变化额', '单件贡献利润变化百分比']) {
    expect(table.getByRole('rowheader', { name: label })).toBeTruthy();
  }
  expect(table.getByText('维持原贡献利润')).toBeTruthy();
  expect(table.getByText('USD 106.02')).toBeTruthy();
  expect(table.getByText('USD -0.85')).toBeTruthy();
  expect(table.getByText(nonpositive ? '原贡献为零或负数，仅比较变化额' : '-1.87%')).toBeTruthy();
  expect(screen.getByText(/该价格仅表示/).textContent).toContain('不预测销量');
});
