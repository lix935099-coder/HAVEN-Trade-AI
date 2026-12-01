export function cents(value) {
  return Math.round(Number(value) * 100);
}

function feeCalculator(rate) {
  const [digits, exponent = '0'] = String(rate || 0).toLowerCase().split('e');
  const [whole, fraction = ''] = digits.split('.');
  const places = fraction.length - Number(exponent);
  const scale = 10n ** BigInt(Math.max(0, places));
  const numerator = BigInt(whole + fraction) * 10n ** BigInt(Math.max(0, -places));
  return price => Number((2n * BigInt(price) * numerator + scale) / (2n * scale));
}

export function costBasis(profit, product) {
  const feesByType = [product.platform_fee_rate, product.ad_fee_rate, product.return_loss_rate].map(feeCalculator);
  const price = cents(profit.revenue.amount);
  const fees = p => feesByType.reduce((sum, calc) => sum + calc(p), 0);
  const fixed = price - fees(price) - cents(profit.contribution_profit.amount);
  return p => p - fees(p) - fixed;
}

export function simulate(plan, opening, unitCosts, purchase) {
  let stock = opening;
  let total = 0;
  const periods = plan.map(({ price, demand, arrivals }, i) => {
    const available = stock + arrivals;
    const sold = Math.min(available, demand);
    stock = available - sold;
    const unit = unitCosts[i](price);
    const profit = sold * unit;
    total += profit;
    return { sold, lost: demand - sold, stock, capital: stock * purchase, unit, profit };
  });
  return { periods, total };
}

export function sweep(plan, period, field, lo, hi, calculate, target) {
  const candidate = plan.map(row => ({ ...row }));
  const points = [];
  const crossings = [];
  let best = -Infinity;
  let previous;
  for (let x = lo; x <= hi; x++) {
    candidate[period][field] = x;
    const y = calculate(candidate).total;
    best = Math.max(best, y);
    if ((previous === undefined && y === target) ||
        (previous < target && y >= target) || (previous > target && y <= target)) crossings.push({ x, y });
    previous = y;
    points.push({ x, y });
  }
  return { points, crossings, best };
}
