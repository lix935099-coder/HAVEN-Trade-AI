import { reviewGuidance } from '../lib/tradeReview';

/** @typedef {'US' | 'EU'} Market */
/** @typedef {'COMPUTED' | 'MANUAL_REVIEW' | 'NOT_COMPUTABLE'} CalculationStatus */
/** @typedef {{amount: string, currency: string}} Money */
/**
 * @typedef {object} ProductCostProfile
 * @property {string} sku
 * @property {string} description
 * @property {Market} market
 * @property {string} origin
 * @property {string} currency
 * @property {string} sale_price
 * @property {string} purchase_cost
 * @property {string} packaging
 * @property {string} first_mile
 * @property {string} last_mile
 * @property {string} platform_fee_rate
 * @property {string} ad_fee_rate
 * @property {string} return_loss_rate
 * @property {string} fulfillment_mode
 * @property {string} target_contribution_margin
 * @property {string} [hs_code_candidate]
 * @property {Money} [taxable_value]
 * @property {string} [eu_member_state]
 * @property {boolean} [import_vat_recoverable]
 */
/** @typedef {{product: ProductCostProfile, as_of: string, include_announced: boolean}} CalculationRequest */
/**
 * @typedef {object} PolicyVersion
 * @property {string} policy_id
 * @property {string} version
 * @property {string} source_authority
 * @property {string} source_url
 * @property {string} status
 * @property {string} effective_from
 * @property {string | null} effective_to
 * @property {string} freeze_date
 */
/**
 * @typedef {object} TaxItem
 * @property {string} fee_type
 * @property {Money} amount
 * @property {Money} contribution_cost
 * @property {Money | null} taxable_value
 * @property {string | null} rate
 * @property {string} formula
 * @property {string} policy_id
 * @property {string | null} policy_version
 */
/**
 * @typedef {object} ProfitResult
 * @property {CalculationStatus} status
 * @property {Money | null} revenue
 * @property {Record<string, Money>} controllable_costs
 * @property {Money | null} total_variable_cost
 * @property {Money | null} contribution_profit
 * @property {string | null} contribution_margin
 * @property {Money | null} break_even_price
 * @property {Money | null} target_price
 * @property {string | null} break_even_price_reason
 * @property {string | null} target_price_reason
 * @property {string[]} assumptions
 */
/**
 * @typedef {object} CalculationResponse
 * @property {string} snapshot_id
 * @property {string} as_of
 * @property {CalculationStatus} status
 * @property {PolicyVersion[]} matched_policies
 * @property {{status: CalculationStatus, tax_items: TaxItem[], reason: string | null, matched_rules: Array, conflicting_rules: Array, blocking_rules: Array}} tax
 * @property {ProfitResult | null} profit
 * @property {string[]} assumptions
 * @property {string[]} review_reasons
 */
/** @typedef {'FULL' | 'PARTIAL' | 'ABSORB'} PassThroughMode */
/**
 * @typedef {object} ScenarioRequest
 * @property {ProductCostProfile} product
 * @property {string} baseline_as_of
 * @property {string} scenario_as_of
 * @property {boolean} include_announced
 * @property {string | null} baseline_monthly_volume
 * @property {PassThroughMode[]} modes
 * @property {{max_price_increase: string, min_contribution_margin: string | null}} constraints
 * @property {{duty_rate: string | null, first_mile: string | null, last_mile: string | null}} adjustments
 */
/**
 * @typedef {object} ScenarioOutcome
 * @property {PassThroughMode | null} mode
 * @property {CalculationStatus} status
 * @property {ProfitResult | null} profit
 * @property {Money | null} monthly_contribution_at_reference_volume
 * @property {Money | null} unrecovered_unit_contribution
 * @property {string | null} max_sales_volume_decline
 * @property {string | null} sales_volume_decline_reason
 * @property {{original_price: Money, additional_tax: Money, price_adjustment: Money, adjusted_price: Money, original_contribution: Money, adjusted_contribution: Money, contribution_change: Money, contribution_change_rate: string | null, contribution_change_reason: string | null} | null} changes
 */
/**
 * @typedef {object} DecisionAction
 * @property {string} kind
 * @property {ScenarioOutcome | null} result
 * @property {string} feasibility
 * @property {string} evidence_status
 * @property {string[]} reasons
 * @property {string[]} risk_notes
 * @property {string | null} price_increase
 * @property {Money | null} implementation_cost
 * @property {number | null} response_days
 */
/**
 * @typedef {object} ScenarioResponse
 * @property {{baseline: ScenarioOutcome, scenarios: ScenarioOutcome[], target_margin: ScenarioOutcome, preserve_contribution: ScenarioOutcome | null, additional_tax_per_unit: Money | null}} comparison
 * @property {DecisionAction[]} actions
 * @property {string[]} review_reasons
 */
/** @typedef {{field: string | null, message: string}} ImportFieldError */
/** @typedef {{row: number, sku: string | null, errors: ImportFieldError[]}} ImportRowError */
/** @typedef {{row: number, product: ProductCostProfile, status: 'READY' | 'NEEDS_INPUT', issues: ImportFieldError[]}} ImportedProduct */
/** @typedef {{imported: number, errors: ImportRowError[], products: ImportedProduct[]}} ImportResponse */

export const CALCULATION_STATUS = {
  COMPUTED: '已完成',
  MANUAL_REVIEW: '人工复核',
  NOT_COMPUTABLE: '无法测算',
};

export const POLICY_STATUS = {
  EFFECTIVE: '正式生效',
  ANNOUNCED: '已公布待生效',
  DRAFT: '草案',
  RISK_SIGNAL: '风险信号',
  EXPIRED: '已失效',
};

export const FEE_LABELS = {
  AD_VALOREM_DUTY: '从价关税',
  FIXED_PARCEL_FEE: '固定包裹费',
  IMPORT_VAT: '进口 VAT',
  SALES_TAX: '销售税',
  PLATFORM_COLLECTED_TAX: '平台代收税费',
};

export function reviewLabel(reason) {
  return reviewGuidance(reason)?.problem ?? reason;
}

export function formatMoney(money) {
  return money == null ? '—' : `${money.currency} ${money.amount}`;
}

// Format decimal strings without a binary-float rounding step. Display only;
// feasibility and all financial arithmetic remain on the backend.
function roundedUnits(value, places) {
  const match = String(value).match(/^([+-]?)(\d*)(?:\.(\d*))?(?:e([+-]?\d+))?$/i);
  if (!match || !(match[2] || match[3])) return null;
  const digits = BigInt((match[2] || '0') + (match[3] || ''));
  const power = Number(match[4] || 0) - (match[3] || '').length + places;
  if (Math.abs(power) > 1000) return null;
  const divisor = 10n ** BigInt(Math.abs(power));
  const rounded = power >= 0 ? digits * divisor : (digits + divisor / 2n) / divisor;
  return match[1] === '-' ? -rounded : rounded;
}

export function formatRate(rate, decimalPlaces = 2) {
  const units = rate == null ? null : roundedUnits(rate, decimalPlaces + 2);
  if (units == null) return '—';
  const absolute = units < 0n ? -units : units;
  const scale = 10n ** BigInt(decimalPlaces);
  return `${units < 0n ? '-' : ''}${absolute / scale}.${String(absolute % scale).padStart(decimalPlaces, '0')}%`;
}

export function formatRuleRate(rate) {
  // Preserve the existing four-place policy-rate display; two-place profit
  // percentages must not hide a small nonzero tariff.
  return formatRate(rate, 4).replace(/(\.\d*?)0+%$/, '$1%').replace('.%', '%');
}

export function moneyInputIssue(value, positive = false) {
  const cents = roundedUnits(value, 2);
  if (cents == null || cents < 0n) return '请输入大于或等于 0 的金额';
  if (cents > 999999999999n) return '金额按分舍入后不得超过 9,999,999,999.99';
  if (positive && cents === 0n) return '单件售价按分舍入后必须至少为 0.01';
  return null;
}


export function fractionFromPercent(value) {
  const [whole, fraction = ''] = value.trim().split('.');
  const digits = whole.padStart(3, '0');
  const integerPart = digits.slice(0, -2).replace(/^0+(?=\d)/, '');
  const fractionalPart = (digits.slice(-2) + fraction).replace(/0+$/, '');
  return fractionalPart ? `${integerPart}.${fractionalPart}` : integerPart;
}
