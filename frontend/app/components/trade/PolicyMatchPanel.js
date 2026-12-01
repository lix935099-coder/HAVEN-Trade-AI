import { CALCULATION_STATUS, FEE_LABELS, POLICY_STATUS, formatMoney, formatRuleRate } from '../../../types/trade';
import HsMatchExplanation from './HsMatchExplanation';
import ReviewReason from './ReviewReason';
import PolicyCoverage from './PolicyCoverage';

const TAX_STATUS = {
  COMPUTED: '已计算税费',
  MANUAL_REVIEW: '税费需人工复核',
  NOT_COMPUTABLE: '税费无法计算',
};

function sourceLink(value) {
  try {
    const url = new URL(value);
    return ['http:', 'https:'].includes(url.protocol) ? url.href : null;
  } catch {
    return null;
  }
}

export default function PolicyMatchPanel({ result, hsCode, product }) {
  const { matched_policies: policies, tax } = result;
  const reasons = [...new Set([...result.review_reasons, tax.reason].filter(Boolean))];
  if (!reasons.length && result.status === 'NOT_COMPUTABLE') reasons.push('NOT_COMPUTABLE');

  return (
    <section className="surface-card trade-card" aria-label="政策匹配和税费">
      <div className="trade-section-header">
        <div>
          <h2 className="section-title">政策匹配和税费</h2>
          <p className="trade-caption">政策基准日期 {result.as_of}</p>
        </div>
        <span className="trade-status" data-status={result.status}>
          {CALCULATION_STATUS[result.status] ?? result.status}
        </span>
      </div>

      <HsMatchExplanation result={result} hsCode={hsCode} product={product} />
      <PolicyCoverage coverage={tax.coverage} />
      <dl className="trade-facts">
        <div><dt>税费计算状态</dt><dd>{TAX_STATUS[tax.status] ?? tax.status}</dd></div>
      </dl>
      {reasons.length > 0 && (
        <ul className="trade-notice" aria-label="复核原因">
          {reasons.map((reason) => <li key={reason}><ReviewReason code={reason} /></li>)}
        </ul>
      )}

      {policies.length > 0 ? (
        <ul className="trade-policy-list" aria-label="接口返回的政策版本">
          {policies.map((policy) => {
            const href = sourceLink(policy.source_url);
            return (
              <li key={`${policy.policy_id}:${policy.version}`}>
                <div className="trade-section-header">
                  <span className="font-semibold">{policy.policy_id} · {policy.version}</span>
                  <span className="status-pill">{POLICY_STATUS[policy.status] ?? policy.status}</span>
                </div>
                <dl className="trade-facts">
                  <div>
                    <dt>政策发布机构</dt>
                    <dd>{href ? <a href={href} target="_blank" rel="noreferrer">{policy.source_authority}</a> : policy.source_authority}</dd>
                  </div>
                  <div><dt>生效日期</dt><dd>{policy.effective_from}</dd></div>
                  {policy.effective_to && <div><dt>结束日期</dt><dd>{policy.effective_to}</dd></div>}
                  {policy.freeze_date && <div><dt>证据冻结日期</dt><dd>{policy.freeze_date}</dd></div>}
                </dl>
              </li>
            );
          })}
        </ul>
      ) : <p className="trade-caption">本次测算未返回匹配的政策。</p>}

      {tax.tax_items.length > 0 && (
        <ul className="trade-policy-list" aria-label="税费明细">
          {tax.tax_items.map((item, index) => (
            <li key={`${item.policy_id}:${item.fee_type}:${index}`}>
              <div className="trade-section-header">
                <h3 className="font-semibold">{FEE_LABELS[item.fee_type] ?? item.fee_type}</h3>
                <strong className="numeric">{formatMoney(item.amount)}</strong>
              </div>
              <dl className="trade-facts">
                <div><dt>计入贡献成本</dt><dd>{formatMoney(item.contribution_cost)}</dd></div>
                {item.taxable_value && <div><dt>计税价格</dt><dd>{formatMoney(item.taxable_value)}</dd></div>}
                {item.rate != null && <div><dt>税率</dt><dd>{formatRuleRate(item.rate)}</dd></div>}
                <div><dt>政策版本</dt><dd>{item.policy_id} · {item.policy_version}</dd></div>
                <div><dt>计算依据</dt><dd>{item.formula}</dd></div>
              </dl>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
