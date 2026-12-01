import { FEE_LABELS, formatMoney, formatRate } from '../../../types/trade';
import ReviewReason from './ReviewReason';

const COST_LABELS = {
  purchase_cost: '采购成本',
  packaging: '包装成本',
  first_mile: '头程物流',
  last_mile: '尾程配送',
  platform_fee: '平台佣金',
  advertising_fee: '广告成本',
  return_loss: '退货损失',
};

const ASSUMPTION_LABELS = {
  'Platform, advertising and return-loss rates apply to the unit sale price.': '平台佣金率、广告费率和退货损失率均按单件售价计算。',
  'Price projections hold supplied tax amounts constant and round percentage fees to cents.': '求解目标售价时，已提供的税费金额保持固定，按比例计算的费用四舍五入到分。',
};

function metric(label, value, reason) {
  return (
    <div>
      <dt>{label}</dt>
      <dd className="numeric">{value}</dd>
      {reason && <dd className="trade-caption"><ReviewReason code={reason} /></dd>}
    </div>
  );
}

export default function ProfitImpactDashboard({ result, sku }) {
  const { profit } = result;
  const assumptions = [...new Set([...result.assumptions, ...(profit?.assumptions ?? [])])];
  const costs = Object.entries(profit?.controllable_costs ?? {});
  return (
    <section className="surface-card trade-card" aria-label="贡献利润看板">
      <div>
        <h2 className="section-title">单件贡献利润看板</h2>
        <p className="trade-caption">SKU {sku} · 单件基准测算</p>
      </div>
      {profit?.contribution_profit != null ? (
        <>
          <dl className="trade-metrics">
            {metric('单件贡献利润', formatMoney(profit.contribution_profit))}
            {metric('贡献利润率', formatRate(profit.contribution_margin))}
            {metric('盈亏平衡售价', formatMoney(profit.break_even_price), profit.break_even_price_reason)}
            {metric('最低目标售价', formatMoney(profit.target_price), profit.target_price_reason)}
          </dl>
          {costs.length > 0 && (
            <details open className="trade-details">
              <summary>收入和成本明细</summary>
              <dl className="trade-facts">
                <div><dt>单件销售收入</dt><dd>{formatMoney(profit.revenue)}</dd></div>
                {costs.map(([name, amount]) => (
                  <div key={name}><dt>{COST_LABELS[name] ?? name}</dt><dd>{formatMoney(amount)}</dd></div>
                ))}
                {(result.tax?.tax_items ?? []).map((item, index) => (
                  <div key={`${item.fee_type}:${index}`}>
                    <dt>{FEE_LABELS[item.fee_type] ?? item.fee_type}</dt>
                    <dd>税款 {formatMoney(item.amount)} · 计入成本 {formatMoney(item.contribution_cost)}</dd>
                  </div>
                ))}
                <div><dt>单件总可变成本</dt><dd>{formatMoney(profit.total_variable_cost)}</dd></div>
                <div><dt>单件贡献利润（扣减后）</dt><dd>{formatMoney(profit.contribution_profit)}</dd></div>
              </dl>
            </details>
          )}
        </>
      ) : <p className="trade-caption">当前没有可用的贡献利润结果。请查看政策匹配区中的复核原因。</p>}
      <details className="workbench-details">
        <summary>利润公式与适用边界</summary>
          <p className="trade-caption">最低目标售价是在当前成本、税费金额和费率假设下，满足目标贡献利润率的最低售价；不代表需求预测或市场推荐价。</p>
          <p className="trade-caption">单件贡献利润 = 单件销售收入 − 采购 − 包装 − 头程 − 尾程 − 平台佣金 − 广告 − 退货损失 − 固定包裹费 − 关税 − 不可抵扣进口 VAT。利润率以该贡献利润除以销售收入；显示保留两位百分数，约束判断使用未按显示精度舍入的金额和费率。</p>
        <p className="trade-caption">当前模型未纳入：企业固定经营费用、所得税、融资与汇兑成本、VAT 回收期和部分抵扣、包裹分摊及销量变化。可抵扣 VAT 仍可能需要先行支付。</p>
      </details>
      {assumptions.length > 0 && (
        <div>
          <h3 className="font-semibold">计算假设</h3>
          <ul className="trade-assumptions">
            {assumptions.map((assumption) => <li key={assumption}>{ASSUMPTION_LABELS[assumption] ?? assumption}</li>)}
          </ul>
        </div>
      )}
    </section>
  );
}
