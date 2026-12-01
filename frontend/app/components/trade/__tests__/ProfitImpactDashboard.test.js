import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import ProfitImpactDashboard from '../ProfitImpactDashboard';

afterEach(cleanup);

it('labels the advertising fee returned by the profit engine', () => {
  const amount = { amount: '1.25', currency: 'USD' };
  render(<ProfitImpactDashboard sku="SKU" result={{
    assumptions: [],
    profit: { contribution_profit: amount, controllable_costs: { advertising_fee: amount } },
  }} />);
  expect(screen.getByText('广告成本')).toBeTruthy();
  expect(screen.queryByText('advertising_fee')).toBeNull();
});
