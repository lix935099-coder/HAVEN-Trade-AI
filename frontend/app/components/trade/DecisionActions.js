import { formatMoney, formatRate } from '../../../types/trade';
import ReviewReason from './ReviewReason';

const ACTION_NAMES = {
  full_pass_through: '新增税费全额加价',
  partial_pass_through: '新增税费部分加价（50%）',
  seller_absorb: '卖家自行承担新增税费',
  preserve_contribution: '维持原贡献利润',
  target_margin_price: '达到目标利润率',
  market_migration: '转向其他市场',
};

const FEASIBILITY = {
  feasible: '符合定价约束',
  infeasible: '超出定价约束',
  manual_review: '需要人工复核',
  not_computable: '无法测算',
  requires_market_validation: '需要市场验证',
};

const EVIDENCE = {
  ...FEASIBILITY,
  effective_policy: '基于已生效政策',
  announced_policy: '含已公布待生效政策',
  hypothetical_inputs: '含假设输入',
};

const REASONS = {
  MAX_PRICE_INCREASE_EXCEEDED: '超过最高允许涨价',
  MIN_CONTRIBUTION_MARGIN_NOT_MET: '低于最低贡献利润率',
};

const RISKS = {
  'Buyer demand may fall after a price increase.': '提价后买家需求可能下降。',
  'Demand may fall and the seller may retain part of the cost.': '买家需求可能下降，卖家仍需承担部分新增成本。',
  'Higher tax costs can reduce the contribution from each sale.': '税费上涨可能压低单件贡献利润。',
  'Demand may change at the price required to meet the target margin.': '达到目标利润率所需的价格可能影响买家需求。',
  'Destination demand, tax treatment, and fulfillment costs need validation.': '需要验证目标市场的需求、适用税费和履约成本。',
  'Announced policy may change before implementation.': '已公布政策在实施前仍可能发生变化。',
  'Validate hypothetical scenario inputs before implementation.': '实施前需核实情景中使用的假设参数。',
};

function Action({ action }) {
  const profit = action.result?.profit;
  const name = ACTION_NAMES[action.kind] ?? action.kind;

  return (
    <article aria-label={name} className="grid content-start gap-3 rounded-xl border border-border bg-background p-4">
      <h4 className="font-semibold">{name}</h4>
      <dl className="trade-facts mt-0">
        <div>
          <dt>可行性</dt>
          <dd>{FEASIBILITY[action.feasibility] ?? action.feasibility}</dd>
        </div>
        <div>
          <dt>证据状态</dt>
          <dd>{EVIDENCE[action.evidence_status] ?? action.evidence_status}</dd>
        </div>
        <div>
          <dt>实施成本（当前模型未纳入利润）</dt>
          <dd>{action.implementation_cost == null ? '待估算' : formatMoney(action.implementation_cost)}</dd>
        </div>
        <div>
          <dt>响应时间</dt>
          <dd>{action.response_days == null ? '待估算' : `${action.response_days} 天`}</dd>
        </div>
      </dl>
      {action.reasons.length > 0 && (
        <ul className="trade-notice">
          {action.reasons.map((reason) => <li key={reason}>{REASONS[reason] ?? <ReviewReason code={reason} />}</li>)}
        </ul>
      )}
      {profit ? (
        <dl className="trade-facts border-t border-border pt-3">
          <div><dt>测算后单件售价</dt><dd>{formatMoney(profit.revenue)}</dd></div>
          <div><dt>测算涨价幅度</dt><dd>{formatRate(action.price_increase)}</dd></div>
          <div><dt>测算后单件贡献利润</dt><dd>{formatMoney(profit.contribution_profit)}</dd></div>
          <div><dt>测算后贡献利润率</dt><dd>{formatRate(profit.contribution_margin)}</dd></div>
        </dl>
      ) : (
        <p className="trade-caption">{action.kind === 'market_migration' ? '预期效果待验证' : '效果暂无法测算'}</p>
      )}
      {action.risk_notes.length > 0 && (
        <div className="text-sm">
          <p className="font-medium">主要风险</p>
          <ul className="trade-assumptions">
            {action.risk_notes.map((risk) => <li key={risk}>{RISKS[risk] ?? risk}</li>)}
          </ul>
        </div>
      )}
    </article>
  );
}

export default function DecisionActions({ actions }) {
  return (
    <section className="trade-stack">
      <h3 className="text-lg font-semibold">经营行动比较</h3>
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {actions.map((action) => <Action key={action.kind} action={action} />)}
      </div>
    </section>
  );
}
