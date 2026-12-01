import { FEE_LABELS } from '../../../types/trade';
import ReviewReason from './ReviewReason';

const STATUS = {
  APPLICABLE_CONFIRMED: '确认适用',
  NOT_APPLICABLE_CONFIRMED: '确认不适用',
  COVERAGE_UNKNOWN: '尚未覆盖或无法确认',
  CONFLICTING: '规则冲突',
  PENDING_VERIFICATION: '待人工核验',
};
const AUDIT = {
  MATCHED: '命中', NOT_MATCHED: '未命中', BLOCKING: '阻断',
  MARKET_MISMATCH: '市场不同', MEMBER_STATE_MISMATCH: '成员国不同', ORIGIN_MISMATCH: '原产地不同',
  NOT_YET_EFFECTIVE: '尚未生效', EXPIRED: '已过期', POLICY_STATUS_EXCLUDED: '政策发布状态不适用本次日期',
  HS_OR_VALUE_SCOPE_NOT_MATCHED: 'HS或金额范围不符',
};

export default function PolicyCoverage({ coverage, label = '政策覆盖完整性' }) {
  if (!coverage) return <p className="trade-caption">该历史结果未包含政策覆盖检查，不能据此确认税费类别完整。</p>;
  return (
    <details className="trade-notice" open>
      <summary className="font-semibold">{label}：{coverage.complete ? '必要类别已确认' : '覆盖检查未通过，阻止完整利润计算'}</summary>
      <p className="trade-caption">覆盖确认后仍须检查计税基础、VAT抵扣状态等必要输入。明确不适用与未找到规则不同。</p>
      <ul aria-label={label}>
        {coverage.entries.map((entry) => (
          <li key={entry.fee_type} className="my-3">
            <strong>{FEE_LABELS[entry.fee_type] ?? entry.fee_type} · {STATUS[entry.status] ?? entry.status}</strong>
            <p>{entry.basis}</p>
            <p className="trade-caption">{entry.market}{entry.eu_member_state ? ` / ${entry.eu_member_state}` : ''} · 原产地 {entry.origin || '未提供'} · HS {entry.hs_code || '未提供'} · 测算日期 {entry.as_of}</p>
            {entry.review_reasons.map((reason) => <ReviewReason key={reason} code={reason} />)}
            {entry.evidence.map((reference, index) => (
              <p className="trade-caption" key={index}>
                {reference.source_kind === 'simulated' ? '模拟来源' : '来源声明（未独立核验）'} · {reference.policy_id || reference.assertion_id} · 版本 {reference.policy_version || '未提供'} · {reference.effective_from} 至 {reference.effective_to || '未设结束日期'}
                <br />{reference.source_authority} · {reference.source_url}
              </p>
            ))}
          </li>
        ))}
      </ul>
      <details>
        <summary>查看本次规则筛选记录（含未命中）</summary>
        <ul>{coverage.rule_audit.map((row, index) => (
          <li key={index} className="trade-caption">{row.policy_id} · {row.policy_version} · {FEE_LABELS[row.rule.fee_type] ?? row.rule.fee_type}：{AUDIT[row.outcome] ?? row.outcome}{row.reason ? `；${AUDIT[row.reason] ?? row.reason}` : ''}</li>
        ))}</ul>
      </details>
      {coverage.scope_notes.map((note) => <p key={note} className="trade-caption">{note}</p>)}
    </details>
  );
}
