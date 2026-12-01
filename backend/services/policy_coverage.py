"""Independent, fail-closed policy coverage gate for complete v3 decisions.

The numeric tariff/profit functions remain reusable component calculators. Public
decisions must use this gate, including both dates of a scenario comparison.
"""
from collections.abc import Sequence
from dataclasses import replace
import json
from pathlib import Path

from ..domain.trade import CalculationStatus, FeeType, PolicyStatus, VatBaseComponent
from ..domain.trade.coverage import CoverageAssertion, CoverageDecision, CoverageResult, CoverageStatus
from .tariff_engine import (
    MatchedTariffRule, TaxCalculationResult, calculate_tax_items, match_tariff_rules,
)


# These are review checklists, not a claim that all three charges apply everywhere.
# In US simulations VAT needs an explicit non-applicability assertion; DE normally
# has a member-state VAT rule. Neither market inherits the other's exemption.
CHECKLISTS = {
    ('US', None): ('us-direct-import.v1', (FeeType.FIXED_PARCEL_FEE, FeeType.AD_VALOREM_DUTY, FeeType.IMPORT_VAT)),
    ('EU', 'DE'): ('de-direct-import.v1', (FeeType.FIXED_PARCEL_FEE, FeeType.AD_VALOREM_DUTY, FeeType.IMPORT_VAT)),
}
_CONFIRMED = {CoverageStatus.APPLICABLE_CONFIRMED, CoverageStatus.NOT_APPLICABLE_CONFIRMED}
_PENDING_INPUTS = {'MISSING_HS_CODE', 'INVALID_HS_CODE_FORMAT', 'INSUFFICIENT_HS_DETAIL'}


def load_simulated_coverage_assertions():
    """Explicit opt-in for the fictional demo/replay, never a repository default."""
    return json.loads((Path(__file__).resolve().parents[1] / 'data/demo_coverage_assertions.json').read_text(encoding='utf-8'))['assertions']


def _excluded(policy, rule, product, as_of, include_announced):
    if policy.market != product.market:
        return 'MARKET_MISMATCH'
    if policy.effective_from > as_of:
        return 'NOT_YET_EFFECTIVE'
    if policy.effective_to is not None and policy.effective_to < as_of:
        return 'EXPIRED'
    if policy.status not in ({PolicyStatus.EFFECTIVE, PolicyStatus.ANNOUNCED} if include_announced else {PolicyStatus.EFFECTIVE}):
        return 'POLICY_STATUS_EXCLUDED'
    if rule.origin is not None and rule.origin != product.origin:
        return 'ORIGIN_MISMATCH'
    if rule.eu_member_state is not None and rule.eu_member_state != product.eu_member_state:
        return 'MEMBER_STATE_MISMATCH'
    return None


def check_policy_coverage(product, policies, match, assertions=(), *, source_kind='unspecified'):
    """Audit every supplied rule and trusted assertion, then classify each category."""
    checklist = CHECKLISTS.get((product.market.value, product.eu_member_state))
    checklist_id, required = checklist or ('unsupported-direct-scope', (
        FeeType.FIXED_PARCEL_FEE, FeeType.AD_VALOREM_DUTY, FeeType.IMPORT_VAT,
    ))
    matches, blockers = {}, {}
    rule_audit = []
    for policy in policies:
        for index, rule in enumerate(policy.rules):
            reference = {
                'policy_id': policy.policy_id, 'policy_version': policy.version,
                'rule_index': index, 'rule': rule.model_dump(mode='json'),
                'source_url': policy.source_url, 'source_authority': getattr(policy, 'source_authority', None),
                'source_kind': source_kind, 'effective_from': policy.effective_from.isoformat(),
                'effective_to': policy.effective_to.isoformat() if policy.effective_to else None,
                'policy_status': policy.status.value,
            }
            reason = _excluded(policy, rule, product, match.as_of, match.include_announced)
            outcome = 'NOT_MATCHED'
            if reason is None:
                single = match_tariff_rules(
                    product, [policy.model_copy(update={'rules': [rule]})], match.as_of,
                    include_announced=match.include_announced,
                )
                if single.status == CalculationStatus.COMPUTED:
                    outcome = 'MATCHED'
                    group = matches.setdefault(rule.fee_type, [])
                    candidate = MatchedTariffRule(policy, rule)
                    if not any(c.policy == policy and c.rule == rule for c, _ in group):
                        group.append((candidate, reference))
                elif single.reason != 'NO_APPLICABLE_RULE':
                    outcome, reason = 'BLOCKING', single.reason
                    blockers.setdefault(rule.fee_type, []).append((reason, reference))
                else:
                    reason = 'HS_OR_VALUE_SCOPE_NOT_MATCHED'
            rule_audit.append({**reference, 'outcome': outcome, 'reason': reason})

    assertion_audit, applicable_assertions = [], {}
    for raw in assertions:
        assertion = CoverageAssertion.model_validate(raw)
        # A simulated assertion cannot silently authorize a non-simulated dataset.
        reason = None
        if assertion.source_kind == 'simulated' and source_kind != 'simulated':
            reason = 'SIMULATED_ASSERTION_OUTSIDE_DEMO'
        elif (assertion.market != product.market or assertion.eu_member_state != product.eu_member_state
              or assertion.origin != product.origin or assertion.fulfillment_mode != product.fulfillment_mode):
            reason = 'ASSERTION_SCOPE_MISMATCH'
        elif not (product.hs_code_candidate or '').startswith(assertion.hs_prefix):
            reason = 'ASSERTION_HS_MISMATCH'
        elif assertion.effective_from > match.as_of:
            reason = 'NOT_YET_EFFECTIVE'
        elif assertion.effective_to is not None and match.as_of > assertion.effective_to:
            reason = 'EXPIRED'
        frozen = assertion.model_dump(mode='json')
        assertion_audit.append({**frozen, 'outcome': 'NOT_MATCHED' if reason else 'MATCHED', 'reason': reason})
        if reason is None:
            group = applicable_assertions.setdefault(assertion.fee_type, [])
            if frozen not in group:
                group.append(frozen)

    entries = []
    # Explicitly encountered unsupported categories also block; no silent dropping.
    fees = tuple(dict.fromkeys((*required, *matches, *blockers, *applicable_assertions)))
    for fee in fees:
        candidates = matches.get(fee, [])
        problems = blockers.get(fee, [])
        statements = applicable_assertions.get(fee, [])
        evidence = [ref for _, ref in candidates] + [ref for _, ref in problems] + statements
        status, reasons = CoverageStatus.COVERAGE_UNKNOWN, ['POLICY_COVERAGE_UNKNOWN']
        basis = '没有找到覆盖当前商品、市场和日期的有效规则或明确不适用声明；不能按零税费处理。'
        if not product.origin:
            reasons = ['MISSING_ORIGIN']
        elif match.reason in _PENDING_INPUTS:
            status, reasons = CoverageStatus.PENDING_VERIFICATION, [match.reason]
        elif checklist is None:
            reasons = ['COVERAGE_CHECKLIST_UNAVAILABLE']
        elif len(candidates) > 1 or (candidates and any(s['status'] == 'NOT_APPLICABLE_CONFIRMED' for s in statements)) or len({s['status'] for s in statements}) > 1:
            status, reasons = CoverageStatus.CONFLICTING, ['CONFLICTING_RULES']
            basis = '同一税费类别有多个有效候选，或适用规则与不适用声明相互矛盾；未自动择一。'
        elif problems:
            reasons = list(dict.fromkeys(reason for reason, _ in problems))
            status = CoverageStatus.COVERAGE_UNKNOWN if all(r in {'MISSING_TAXABLE_VALUE', 'CURRENCY_MISMATCH'} for r in reasons) else CoverageStatus.PENDING_VERIFICATION
            basis = '候选规则存在，但匹配所需事实或规则依据未确认。'
        elif any(s['status'] in {'PENDING_VERIFICATION', 'CONFLICTING', 'COVERAGE_UNKNOWN'} for s in statements):
            status = CoverageStatus.PENDING_VERIFICATION
            if any(s['status'] == 'CONFLICTING' for s in statements):
                status = CoverageStatus.CONFLICTING
            elif all(s['status'] == 'COVERAGE_UNKNOWN' for s in statements):
                status = CoverageStatus.COVERAGE_UNKNOWN
            reasons = ['POLICY_COVERAGE_PENDING' if status == CoverageStatus.PENDING_VERIFICATION else 'CONFLICTING_RULES' if status == CoverageStatus.CONFLICTING else 'POLICY_COVERAGE_UNKNOWN']
            basis = '覆盖声明仍需核验，不能作为完成计算的依据。'
        elif candidates:
            rule = candidates[0][0].rule
            missing = (
                'MISSING_FIXED_AMOUNT' if fee == FeeType.FIXED_PARCEL_FEE and rule.fixed_amount is None else
                'MISSING_RATE' if fee != FeeType.FIXED_PARCEL_FEE and rule.rate is None else
                'MISSING_VAT_BASE' if fee == FeeType.IMPORT_VAT and (not rule.vat_base or VatBaseComponent.CUSTOMS_VALUE not in rule.vat_base) else None
            )
            if missing:
                reasons, basis = [missing], '规则适用候选存在，但必要计算数据缺失。'
            else:
                status, reasons = CoverageStatus.APPLICABLE_CONFIRMED, []
                basis = '依据本次实际匹配的有效版本及商品范围确认适用；不代表真实政策原文已核验。'
        elif statements and all(s['status'] == 'NOT_APPLICABLE_CONFIRMED' for s in statements):
            status, reasons = CoverageStatus.NOT_APPLICABLE_CONFIRMED, []
            basis = '；'.join(dict.fromkeys(s['basis'] for s in statements))
        elif not statements and any(
            row['rule']['fee_type'] == fee.value and row['reason'] in {'ORIGIN_MISMATCH', 'HS_OR_VALUE_SCOPE_NOT_MATCHED'}
            for row in rule_audit
        ):
            status, reasons = CoverageStatus.PENDING_VERIFICATION, ['NO_APPLICABLE_RULE']
            basis = '现有该类规则的原产地、HS或金额范围不能覆盖本商品，需人工确认适用范围；不能据此豁免。'
            evidence = [row for row in rule_audit if row['rule']['fee_type'] == fee.value]
        entries.append(CoverageDecision(
            fee_type=fee, market=product.market, eu_member_state=product.eu_member_state,
            origin=product.origin, hs_code=product.hs_code_candidate, as_of=match.as_of,
            status=status, basis=basis, review_reasons=reasons, evidence=evidence,
        ))

    complete = all(entry.status in _CONFIRMED for entry in entries)
    status = CalculationStatus.COMPUTED if complete else (
        CalculationStatus.MANUAL_REVIEW if any(e.status in {CoverageStatus.CONFLICTING, CoverageStatus.PENDING_VERIFICATION} for e in entries)
        else CalculationStatus.NOT_COMPUTABLE
    )
    return CoverageResult(
        checklist_id=checklist_id, status=status, complete=complete, entries=entries,
        blocking_reasons=list(dict.fromkeys(r for e in entries for r in e.review_reasons)),
        rule_audit=rule_audit, assertion_audit=assertion_audit,
        scope_notes=[
            '仅检查当前单件直邮模型的进口固定费、从价关税及进口VAT；覆盖完成不等于真实交易税务合规认证。',
            'SALES_TAX、PLATFORM_COLLECTED_TAX只有枚举，尚未实现计算；售价须已剔除代收销售税。若候选规则要求这些税项，仍阻断并要求复核。',
            '美国与德国采用独立清单；不适用必须由有来源、版本和有效期的声明确认，不能从规则缺失推断。',
        ],
    )


def calculate_covered_tax_items(product, match, context, *, policies, assertions=(), source_kind='unspecified', hypothetical_duty_rate=None):
    coverage = check_policy_coverage(product, policies, match, assertions, source_kind=source_kind)
    if not coverage.complete:
        reason = next((r for r in coverage.blocking_reasons if r in _PENDING_INPUTS or r == 'CONFLICTING_RULES'), coverage.blocking_reasons[0])
        return TaxCalculationResult(
            coverage.status, reason=reason, matched_rules=match.rules,
            conflicting_rules=match.conflicting_rules, blocking_rules=match.blocking_rules,
            coverage=coverage,
        )
    # All categories may explicitly be inapplicable. An empty numeric rule set is
    # allowed only after the independent coverage proof, never merely after no hit.
    by_version = {(p.policy_id, p.version): p for p in policies}
    selected = []
    for row in coverage.rule_audit:
        if row['outcome'] == 'MATCHED':
            policy = by_version[(row['policy_id'], row['policy_version'])]
            candidate = MatchedTariffRule(policy, policy.rules[row['rule_index']])
            if candidate not in selected:
                selected.append(candidate)
    order = {fee: index for index, fee in enumerate((FeeType.FIXED_PARCEL_FEE, FeeType.AD_VALOREM_DUTY, FeeType.IMPORT_VAT))}
    selected.sort(key=lambda candidate: order[candidate.rule.fee_type])
    checked_match = replace(match, status=CalculationStatus.COMPUTED, reason=None, rules=tuple(selected))
    tax = calculate_tax_items(product, checked_match, context, hypothetical_duty_rate=hypothetical_duty_rate)
    return replace(tax, coverage=coverage)
