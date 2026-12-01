import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import PolicyMatchPanel from '../PolicyMatchPanel';
import ProfitImpactDashboard from '../ProfitImpactDashboard';
import gold from '../../../../../backend/tests/fixtures/trade/gold_policies.json';

afterEach(cleanup);
const policy = gold.policies.find((p) => p.policy_id === 'demo-us-effective');
const duty = policy.rules.find((r) => r.fee_type === 'AD_VALOREM_DUTY');

function show({ status = 'COMPUTED', reason = null, raw = '8544.42', normalized = '854442', tax = {} } = {}) {
  render(<PolicyMatchPanel hsCode={raw} result={{
    as_of: '2026-11-16', status, matched_policies: [policy], review_reasons: reason ? [reason] : [],
    tax: { status, tax_items: [], reason, ...tax },
    evidence_pack: { input_snapshot: { product: {
      hs_code_candidate: normalized, market: 'US', origin: 'CN', taxable_value: { amount: '0.00', currency: 'USD' },
    } } },
  }} />);
}

it('shows only the rule the engine selected, with input, limits and effective dates', () => {
  const rule = { ...duty, min_value: '0.00', hs_prefix: '8544' };
  show({ tax: { matched_rules: [{ rule, policy }] } });
  expect(screen.getByText('8544.42')).toBeTruthy();
  expect(screen.getByText('854442')).toBeTruthy();
  expect(screen.getByText(/符合本系统的编码格式要求/)).toBeTruthy();
  const evidence = within(screen.getByRole('list', { name: '命中规则依据' }));
  for (const value of ['8544', '美国（US）', 'CN', '≥ 0.00 且 ≤ 150.00（USD，含边界）', '2026-11-01 至 2026-11-30']) {
    expect(evidence.getByText(value)).toBeTruthy();
  }
  expect(evidence.queryByText(/固定包裹费/)).toBeNull();
  expect(screen.getByText(/未提供专业核验记录/)).toBeTruthy();
});

it('keeps both conflicting rules apart from selected rules', () => {
  const conflicts = [policy, { ...policy, version: 'another-version' }].map((p) => ({ policy: p, rule: duty }));
  show({ status: 'MANUAL_REVIEW', reason: 'CONFLICTING_RULES', tax: { conflicting_rules: conflicts } });
  const list = within(screen.getByRole('list', { name: '冲突规则依据' }));
  expect(list.getAllByRole('listitem')).toHaveLength(2);
  expect(list.getByText(/another-version/)).toBeTruthy();
  expect(screen.getByText('存在冲突')).toBeTruthy();
  expect(screen.queryByRole('list', { name: '命中规则依据' })).toBeNull();
  expect(screen.getByText('需要人工复核后重算')).toBeTruthy();
});

it('explains a longer blocking prefix without showing it as a hit', () => {
  show({ status: 'MANUAL_REVIEW', reason: 'INSUFFICIENT_HS_DETAIL', tax: {
    blocking_rules: [{ policy, rule: { ...duty, hs_prefix: '85444211' } }],
  } });
  expect(screen.getByText('85444211')).toBeTruthy();
  expect(screen.getByText('符合本系统的编码格式要求')).toBeTruthy();
  expect(screen.getByText('HS 编码位数不足')).toBeTruthy();
  expect(screen.queryByText('实际命中前缀')).toBeNull();
});

it('distinguishes invalid characters and a missing input from successful normalization', () => {
  show({ status: 'MANUAL_REVIEW', raw: '85?42', normalized: '85?42', reason: 'INVALID_HS_CODE_FORMAT' });
  expect(screen.getByText('含有不支持的字符或分隔符')).toBeTruthy();
  cleanup();
  show({ status: 'MANUAL_REVIEW', raw: '', normalized: null, reason: 'MISSING_HS_CODE' });
  expect(screen.getByText('缺少输入，无法检查格式')).toBeTruthy();
  expect(screen.getByText('匹配依据不足，无法判断')).toBeTruthy();
});

it.each([
  ['MANUAL_REVIEW', 'MISSING_HS_CODE', '缺少 HS 编码', '税费和利润暂缺', '核对商品规格'],
  ['NOT_COMPUTABLE', 'MISSING_TAXABLE_VALUE', '缺少计税价格', '无法判断金额门槛', '补全「计税价格」'],
  ['NOT_COMPUTABLE', 'MISSING_VAT_RECOVERABILITY', '进口 VAT 抵扣情况待确认', '利润暂缓计算', '选择可抵扣或不可抵扣'],
  ['MANUAL_REVIEW', 'CONFLICTING_RULES', '政策规则冲突', '无法采用其中任何一条', '核对冲突规则的版本'],
  ['MANUAL_REVIEW', 'NO_APPLICABLE_RULE', '未找到适用的政策规则', '无法为这次输入提供税费', '确认政策覆盖'],
  ['NOT_COMPUTABLE', null, '无法计算', '条件不足', '补齐缺失事实'],
])('shows the cause, impact, remedy and diagnostic for %s/%s', (status, reason, problem, impact, action) => {
  show({ status, reason });
  const notice = screen.getByRole('list', { name: '复核原因' });
  expect(within(notice).getByText(problem)).toBeTruthy();
  for (const text of [reason ?? 'NOT_COMPUTABLE', impact, action]) expect(notice.textContent).toContain(text);
});

it('keeps the computed contribution when the target price is unavailable', () => {
  render(<ProfitImpactDashboard sku="DEMO" result={{ assumptions: [], profit: {
    contribution_profit: { currency: 'USD', amount: '45.50' }, target_price: null,
    target_price_reason: 'unattainable_margin',
  } }} />);
  expect(screen.getByText('USD 45.50')).toBeTruthy();
  expect(screen.getByText('unattainable_margin')).toBeTruthy();
  expect(screen.getByText('当前目标无可行售价')).toBeTruthy();
  expect(screen.getByText(/已确认不存在/).textContent).toContain('核对平台、广告、退货费率');
});
