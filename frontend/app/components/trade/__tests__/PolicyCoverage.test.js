import { afterEach, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import PolicyCoverage from '../PolicyCoverage';

afterEach(cleanup);

function coverage(status, reasons = []) {
  return { complete: ['APPLICABLE_CONFIRMED', 'NOT_APPLICABLE_CONFIRMED'].includes(status),
    entries: [{ fee_type: 'IMPORT_VAT', status, market: 'EU', eu_member_state: 'DE', origin: 'CN',
      hs_code: '854442', as_of: '2026-11-16', basis: '本次模拟依据', review_reasons: reasons,
      evidence: [{ policy_id: 'de-vat', policy_version: '2', source_kind: 'simulated',
        source_url: 'https://example.invalid/de-vat', source_authority: 'Synthetic fixture',
        effective_from: '2026-11-01', effective_to: '2026-11-30' }] }],
    rule_audit: [{ policy_id: 'old-vat', policy_version: '1', rule: { fee_type: 'IMPORT_VAT' },
      outcome: 'NOT_MATCHED', reason: 'EXPIRED' }], scope_notes: ['销售税不在当前进口税模型内。'] };
}

it.each([
  ['APPLICABLE_CONFIRMED', '确认适用'], ['NOT_APPLICABLE_CONFIRMED', '确认不适用'],
  ['COVERAGE_UNKNOWN', '尚未覆盖或无法确认'], ['CONFLICTING', '规则冲突'],
  ['PENDING_VERIFICATION', '待人工核验'],
])('distinguishes %s and shows its scope and evidence', (status, label) => {
  const data = coverage(status);
  render(<PolicyCoverage coverage={data} />);
  expect(screen.getByText(`进口 VAT · ${label}`)).toBeTruthy();
  expect(screen.getByText(/原产地 CN · HS 854442/)).toBeTruthy();
  expect(screen.getByText(/模拟来源 · de-vat · 版本 2/)).toBeTruthy();
  expect(screen.getByText(/old-vat · 1 · 进口 VAT：未命中；已过期/)).toBeTruthy();
  if (!data.complete) expect(screen.getByText(/覆盖检查未通过，阻止完整利润计算/)).toBeTruthy();
});

it('explains missing coverage without suggesting a zero rate or automatic exemption', () => {
  render(<PolicyCoverage coverage={coverage('COVERAGE_UNKNOWN', ['POLICY_COVERAGE_UNKNOWN'])} />);
  expect(screen.getByText(/缺失规则不能按零税率或不适用处理/)).toBeTruthy();
  expect(screen.getByText('POLICY_COVERAGE_UNKNOWN')).toBeTruthy();
});

it('does not reinterpret historical evidence as proof of complete coverage', () => {
  render(<PolicyCoverage />);
  expect(screen.getByText(/历史结果未包含政策覆盖检查/)).toBeTruthy();
});

it('keeps declared source text inert', () => {
  const data = coverage('NOT_APPLICABLE_CONFIRMED');
  data.entries[0].evidence[0].source_authority = '<img src=x onerror=alert(1)>';
  const { container } = render(<PolicyCoverage coverage={data} />);
  expect(screen.getByText(/<img src=x onerror=alert\(1\)>/)).toBeTruthy();
  expect(container.querySelector('img')).toBeNull();
});
