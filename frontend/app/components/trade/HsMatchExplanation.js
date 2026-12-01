import { FEE_LABELS, formatMoney, formatRuleRate } from '../../../types/trade';

function marketName(market, member) {
  if (market === 'US') return '美国（US）';
  if (market === 'EU') return member ? `欧盟 · ${member}` : '欧盟';
  return market ?? '未记录';
}

function valueCondition(rule) {
  if (rule.min_value == null && rule.max_value == null) return '无金额门槛';
  const bounds = [
    rule.min_value != null && `≥ ${rule.min_value}`,
    rule.max_value != null && `≤ ${rule.max_value}`,
  ].filter(Boolean).join(' 且 ');
  return `${bounds}（${rule.value_currency ?? '门槛币种缺失'}，含边界）`;
}

function RuleEvidence({ entries, label, matched = false }) {
  if (!entries?.length) return null;
  return (
    <div>
      <h3 className="font-semibold">{label}</h3>
      <ul className="trade-policy-list" aria-label={label}>
        {entries.map(({ policy, rule }, index) => (
          <li key={`${policy.policy_id}:${policy.version}:${index}`}>
            <p className="font-medium">{FEE_LABELS[rule.fee_type] ?? rule.fee_type} · {policy.policy_id} · {policy.version}</p>
            <dl className="trade-facts">
              <div><dt>{matched ? '实际命中前缀' : '待复核规则前缀'}</dt><dd>{rule.hs_prefix ?? '通用规则，无 HS 前缀限制'}</dd></div>
              <div><dt>适用市场</dt><dd>{marketName(policy.market, rule.eu_member_state)}</dd></div>
              <div><dt>原产地条件</dt><dd>{rule.origin ?? '不限原产地'}</dd></div>
              <div><dt>计税价格条件</dt><dd>{valueCondition(rule)}</dd></div>
              <div><dt>政策有效期</dt><dd>{policy.effective_from} 至 {policy.effective_to ?? '未设截止日'}</dd></div>
              {rule.rate != null && <div><dt>规则税率</dt><dd>{formatRuleRate(rule.rate)}</dd></div>}
              {rule.fixed_amount && <div><dt>规则固定费</dt><dd>{formatMoney(rule.fixed_amount)}</dd></div>}
            </dl>
          </li>
        ))}
      </ul>
    </div>
  );
}

function formatStatus(normalized, recorded) {
  if (!recorded) return '本次结果缺少规范化输入记录';
  if (normalized == null) return '缺少输入，无法检查格式';
  if (!/^[0-9]+$/.test(normalized)) return '含有不支持的字符或分隔符';
  return normalized.length < 6 ? '仅含数字，未达到六位最低要求' : '符合本系统的编码格式要求';
}

export default function HsMatchExplanation({ result, hsCode, product }) {
  const { tax } = result;
  const frozen = result.evidence_pack?.input_snapshot?.product;
  const input = frozen ?? product;
  const normalized = frozen?.hs_code_candidate;
  const matched = tax.matched_rules ?? [];
  const conflicts = tax.conflicting_rules ?? [];
  const blocked = tax.blocking_rules ?? [];
  const hasConflict = conflicts.length > 0 || tax.reason === 'CONFLICTING_RULES';
  let matchSummary = '本次响应缺少可确认的规则明细';
  if (hasConflict) matchSummary = '多条规则冲突，尚未选定适用规则';
  else if (matched.length) matchSummary = `已匹配 ${matched.length} 条规则`;
  else if (tax.reason === 'NO_APPLICABLE_RULE') matchSummary = '该商品在所选日期未找到适用规则';
  else if (tax.reason) matchSummary = '匹配未完成，请查看下方复核原因';
  let conflictSummary = '匹配依据不足，无法判断';
  if (hasConflict) conflictSummary = '存在冲突';
  else if (matched.length || tax.reason === 'NO_APPLICABLE_RULE') conflictSummary = '本次匹配未发现冲突';
  const reviewSummary = {
    MANUAL_REVIEW: '需要人工复核后重算',
    NOT_COMPUTABLE: '需核实缺失或异常条件后重算',
    COMPUTED: '本次测算未触发人工复核',
  };

  return (
    <>
      <dl className="trade-facts">
        <div><dt>提交的 HS 编码候选</dt><dd className="whitespace-pre-wrap break-all">{hsCode?.trim() ? hsCode : '未填写'}</dd></div>
        <div><dt>规范化后的 HS 编码</dt><dd>{normalized ?? (frozen ? '无输入' : '未记录')}</dd></div>
        <div><dt>编码格式</dt><dd>{formatStatus(normalized, Boolean(frozen))}</dd></div>
        <div><dt>规则匹配</dt><dd>{matchSummary}</dd></div>
        <div><dt>本次商品条件</dt><dd>{marketName(input?.market, input?.eu_member_state)} · 原产地 {input?.origin ?? '未记录'} · 计税价格 {input?.taxable_value ? formatMoney(input.taxable_value) : '未提供'}</dd></div>
        <div><dt>规则冲突</dt><dd>{conflictSummary}</dd></div>
        <div><dt>测算复核</dt><dd>{reviewSummary[result.status] ?? '当前状态未知，请核对本次证据。'}</dd></div>
        <div><dt>专业归类核验</dt><dd>未提供专业核验记录。正式归类需由关务人员结合商品规格和用途确认。</dd></div>
      </dl>
      <RuleEvidence entries={matched} label="命中规则依据" matched />
      <RuleEvidence entries={conflicts} label="冲突规则依据" />
      <RuleEvidence entries={blocked} label="阻断计算的规则依据" />
    </>
  );
}
