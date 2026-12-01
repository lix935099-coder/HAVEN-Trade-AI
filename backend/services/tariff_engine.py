"""Match curated tariff policy versions and calculate separate import charges."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, DecimalException
from typing import Annotated

from pydantic import Field, TypeAdapter, ValidationError

from ..domain.trade import (
    CalculationContext,
    CalculationStatus,
    FeeType,
    MarketCode,
    Money,
    PolicyStatus,
    ProductCostProfile,
    TariffPolicy,
    TariffRule,
    VatBaseComponent,
)
from ..domain.trade.models import DIRECT_FULFILLMENT, UNSUPPORTED_FULFILLMENT_MODE
from ..domain.trade.coverage import CoverageResult
from ..domain.trade.money import DECIMAL_ARITHMETIC_LIMIT, MAX_INPUT_MONEY
from .profit_engine import TaxItem


_FEE_ORDER = (FeeType.FIXED_PARCEL_FEE, FeeType.AD_VALOREM_DUTY, FeeType.IMPORT_VAT)
HypotheticalDutyRate = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=6)]
_HYPOTHETICAL_DUTY_RATE = TypeAdapter(HypotheticalDutyRate)


@dataclass(frozen=True)
class MatchedTariffRule:
    policy: TariffPolicy
    rule: TariffRule


@dataclass(frozen=True)
class _MatchInput:
    market: MarketCode
    eu_member_state: str | None
    origin: str
    hs_code: str | None
    currency: str
    taxable_amount: Decimal | None
    taxable_currency: str | None

    @classmethod
    def from_product(cls, product: ProductCostProfile) -> "_MatchInput":
        value = product.taxable_value
        return cls(
            market=product.market,
            eu_member_state=product.eu_member_state,
            origin=product.origin,
            hs_code=product.hs_code_candidate,
            currency=product.currency,
            taxable_amount=value.amount if value is not None else None,
            taxable_currency=value.currency if value is not None else None,
        )


@dataclass(frozen=True)
class TariffMatchResult:
    status: CalculationStatus
    as_of: date
    product_input: _MatchInput
    rules: tuple[MatchedTariffRule, ...] = ()
    reason: str | None = None
    conflicting_rules: tuple[MatchedTariffRule, ...] = ()
    blocking_rules: tuple[MatchedTariffRule, ...] = ()
    include_announced: bool = False

    @property
    def policy_versions(self) -> tuple[tuple[str, str | None], ...]:
        return tuple(dict.fromkeys(
            (item.policy.policy_id, item.policy.version)
            for item in (*self.rules, *self.conflicting_rules)
        ))


@dataclass(frozen=True)
class CalculatedTaxItem:
    fee_type: FeeType
    amount: Money
    contribution_cost: Money
    taxable_value: Money | None
    rate: Decimal | None
    formula: str
    policy_id: str
    policy_status: PolicyStatus
    policy_version: str | None
    source_url: str | None
    effective_from: date
    effective_to: date | None
    rate_is_hypothetical: bool = False


@dataclass(frozen=True)
class TaxCalculationResult:
    status: CalculationStatus
    tax_items: tuple[CalculatedTaxItem, ...] = ()
    reason: str | None = None
    conflicting_rules: tuple[MatchedTariffRule, ...] = ()
    matched_rules: tuple[MatchedTariffRule, ...] = ()
    blocking_rules: tuple[MatchedTariffRule, ...] = ()
    coverage: CoverageResult | None = None

    @property
    def contribution_tax_items(self) -> tuple[TaxItem, ...]:
        """Return the tax amounts used by the contribution profit engine."""
        return tuple(
            TaxItem(item.fee_type, item.contribution_cost, item.taxable_value)
            for item in self.tax_items
        )


def _policy_identity(policy: TariffPolicy) -> tuple:
    return (
        policy.policy_id, policy.version or "", policy.effective_from,
        policy.effective_to or date.max, policy.source_url or "", policy.status.value,
    )


def _has_hs_digits(value: str) -> bool:
    return value.isascii() and value.isdigit()


def match_tariff_rules(
    product: ProductCostProfile,
    policies: Sequence[TariffPolicy],
    as_of: date,
    *,
    include_announced: bool = False,
) -> TariffMatchResult:
    """Match published policy versions on the requested date, including both endpoints.

    Value thresholds carry their own currency. With forecast enabled, announced
    versions must still cover the requested forecast date.
    """
    product_input = _MatchInput.from_product(product)
    if product.fulfillment_mode != DIRECT_FULFILLMENT:
        return TariffMatchResult(
            CalculationStatus.NOT_COMPUTABLE, as_of, product_input,
            reason=UNSUPPORTED_FULFILLMENT_MODE,
            include_announced=include_announced,
        )

    def review(
        reason: str, *, conflicting_rules: tuple[MatchedTariffRule, ...] = (),
        blocking_rules: tuple[MatchedTariffRule, ...] = (),
    ) -> TariffMatchResult:
        return TariffMatchResult(
            CalculationStatus.MANUAL_REVIEW, as_of, product_input, reason=reason,
            conflicting_rules=conflicting_rules, blocking_rules=blocking_rules,
            include_announced=include_announced,
        )

    def cannot_compute(reason: str, blocking_rule: MatchedTariffRule) -> TariffMatchResult:
        return TariffMatchResult(
            CalculationStatus.NOT_COMPUTABLE, as_of, product_input, reason=reason,
            blocking_rules=(blocking_rule,),
            include_announced=include_announced,
        )

    hs_code = product.hs_code_candidate
    if hs_code is None:
        return review("MISSING_HS_CODE")
    if not _has_hs_digits(hs_code):
        return review("INVALID_HS_CODE_FORMAT")
    if len(hs_code) < 6:
        return review("INSUFFICIENT_HS_DETAIL")

    included_statuses = {PolicyStatus.EFFECTIVE}
    if include_announced:
        included_statuses.add(PolicyStatus.ANNOUNCED)
    active_policies = sorted(
        (
            policy for policy in policies
            if policy.market == product.market
            and policy.status in included_statuses
            and policy.effective_from <= as_of
            and (policy.effective_to is None or as_of <= policy.effective_to)
        ),
        key=_policy_identity,
    )
    matched: dict[FeeType, MatchedTariffRule] = {}
    relevant_eu_vat: list[MatchedTariffRule] = []
    has_destination_vat = False
    for active_policy in active_policies:
        policy = active_policy.model_copy(deep=True)
        for rule in policy.rules:
            if rule.origin is not None and rule.origin != product.origin:
                continue
            destination_matches = rule.eu_member_state is None or (
                product.market == MarketCode.EU and rule.eu_member_state == product.eu_member_state
            )
            candidate = MatchedTariffRule(policy, rule)
            if rule.hs_prefix is not None and not _has_hs_digits(rule.hs_prefix):
                if destination_matches:
                    return review("INVALID_RULE_HS_PREFIX_FORMAT", blocking_rules=(candidate,))
                continue
            prefix = rule.hs_prefix or ""
            hs_matches = hs_code.startswith(prefix)
            if not hs_matches and not prefix.startswith(hs_code):
                continue

            eu_vat = product.market == MarketCode.EU and rule.fee_type == FeeType.IMPORT_VAT
            if eu_vat:
                relevant_eu_vat.append(candidate)
                if rule.eu_member_state == product.eu_member_state:
                    has_destination_vat = True
            if not destination_matches:
                continue

            if rule.min_value is not None or rule.max_value is not None:
                if rule.value_currency is None:
                    return review("MISSING_THRESHOLD_CURRENCY", blocking_rules=(candidate,))
                value = product.taxable_value
                if value is None:
                    return cannot_compute("MISSING_TAXABLE_VALUE", candidate)
                if value.currency != rule.value_currency:
                    return cannot_compute("CURRENCY_MISMATCH", candidate)
                if rule.min_value is not None and value.amount < rule.min_value:
                    continue
                if rule.max_value is not None and value.amount > rule.max_value:
                    continue

            if not hs_matches:
                return review("INSUFFICIENT_HS_DETAIL", blocking_rules=(candidate,))
            if eu_vat and rule.eu_member_state is None:
                return review("MISSING_VAT_MEMBER_STATE", blocking_rules=(candidate,))
            if rule.fee_type not in _FEE_ORDER:
                return review("UNSUPPORTED_FEE_TYPE", blocking_rules=(candidate,))
            if not (policy.source_url or "").strip() or not (policy.version or "").strip():
                return review("MISSING_RULE_EVIDENCE", blocking_rules=(candidate,))

            existing = matched.get(rule.fee_type)
            if existing is None:
                matched[rule.fee_type] = candidate
            elif _policy_identity(existing.policy) != _policy_identity(policy) or existing.rule != rule:
                return review(
                    "CONFLICTING_RULES",
                    conflicting_rules=(existing, candidate),
                )

    if relevant_eu_vat and not has_destination_vat:
        return review("MISSING_MEMBER_VAT_RULE", blocking_rules=tuple(relevant_eu_vat))
    if not matched:
        return review("NO_APPLICABLE_RULE")
    return TariffMatchResult(
        CalculationStatus.COMPUTED, as_of, product_input,
        tuple(matched[fee_type] for fee_type in _FEE_ORDER if fee_type in matched),
        include_announced=include_announced,
    )


def _create_item(
    matched: MatchedTariffRule,
    amount: Money,
    base: Money | None,
    formula: str,
    *,
    recoverable: bool = False,
    hypothetical_rate: Decimal | None = None,
) -> CalculatedTaxItem:
    policy = matched.policy
    return CalculatedTaxItem(
        fee_type=matched.rule.fee_type,
        amount=amount,
        contribution_cost=Money(amount=Decimal(0), currency=amount.currency)
        if recoverable else amount,
        taxable_value=base,
        rate=hypothetical_rate if hypothetical_rate is not None else (
            matched.rule.rate if base is not None else None
        ),
        rate_is_hypothetical=hypothetical_rate is not None,
        formula=formula,
        policy_id=policy.policy_id,
        policy_status=policy.status,
        policy_version=policy.version,
        source_url=policy.source_url,
        effective_from=policy.effective_from,
        effective_to=policy.effective_to,
    )


def calculate_tax_items(
    product: ProductCostProfile, match: TariffMatchResult, context: CalculationContext,
    *, hypothetical_duty_rate: Decimal | None = None,
) -> TaxCalculationResult:
    """Calculate per-parcel fees and duties before applying the configured VAT base."""
    if product.fulfillment_mode != DIRECT_FULFILLMENT:
        return TaxCalculationResult(
            CalculationStatus.NOT_COMPUTABLE, reason=UNSUPPORTED_FULFILLMENT_MODE,
        )
    try:
        return _calculate_tax_items(product, match, context, hypothetical_duty_rate)
    except DecimalException:
        return TaxCalculationResult(
            CalculationStatus.NOT_COMPUTABLE, reason=DECIMAL_ARITHMETIC_LIMIT,
            matched_rules=match.rules,
        )


def _calculate_tax_items(
    product: ProductCostProfile, match: TariffMatchResult, context: CalculationContext,
    hypothetical_duty_rate: Decimal | None,
) -> TaxCalculationResult:
    if hypothetical_duty_rate is not None:
        try:
            _HYPOTHETICAL_DUTY_RATE.validate_python(hypothetical_duty_rate, strict=True)
        except ValidationError:
            return TaxCalculationResult(
                CalculationStatus.NOT_COMPUTABLE, reason="INVALID_HYPOTHETICAL_DUTY_RATE",
            )
    if match.status != CalculationStatus.COMPUTED:
        return TaxCalculationResult(
            match.status, reason=match.reason, conflicting_rules=match.conflicting_rules,
            blocking_rules=match.blocking_rules,
        )
    if context.market != product.market or (
        product.market == MarketCode.EU and context.eu_member_state != product.eu_member_state
    ):
        return TaxCalculationResult(CalculationStatus.NOT_COMPUTABLE, reason="DESTINATION_MISMATCH")
    if match.product_input != _MatchInput.from_product(product):
        return TaxCalculationResult(CalculationStatus.NOT_COMPUTABLE, reason="MATCH_INPUT_MISMATCH")

    def unavailable(
        status: CalculationStatus, reason: str, *, blocker: MatchedTariffRule | None = None,
    ) -> TaxCalculationResult:
        return TaxCalculationResult(
            status, reason=reason, matched_rules=match.rules,
            blocking_rules=(blocker,) if blocker is not None else (),
        )

    if hypothetical_duty_rate is not None and not any(
        matched.rule.fee_type == FeeType.AD_VALOREM_DUTY for matched in match.rules
    ):
        return unavailable(CalculationStatus.MANUAL_REVIEW, "NO_MATCHED_DUTY_FOR_OVERRIDE")

    currency = product.currency
    items: dict[FeeType, CalculatedTaxItem] = {}
    for matched in match.rules:
        rule = matched.rule
        fee_type = rule.fee_type
        if fee_type == FeeType.FIXED_PARCEL_FEE:
            amount = rule.fixed_amount
            if amount is None:
                return unavailable(CalculationStatus.MANUAL_REVIEW, "MISSING_FIXED_AMOUNT", blocker=matched)
            if not amount.amount.is_finite() or not 0 <= amount.amount <= MAX_INPUT_MONEY:
                return unavailable(CalculationStatus.MANUAL_REVIEW, "INVALID_FIXED_AMOUNT", blocker=matched)
            if amount.currency != currency:
                return unavailable(CalculationStatus.NOT_COMPUTABLE, "CURRENCY_MISMATCH", blocker=matched)
            items[fee_type] = _create_item(matched, amount, None, "fixed_amount")
            continue

        value = product.taxable_value
        if value is None:
            return unavailable(CalculationStatus.NOT_COMPUTABLE, "MISSING_TAXABLE_VALUE", blocker=matched)
        if value.currency != currency:
            return unavailable(CalculationStatus.NOT_COMPUTABLE, "CURRENCY_MISMATCH", blocker=matched)
        if rule.rate is None:
            return unavailable(CalculationStatus.MANUAL_REVIEW, "MISSING_RATE", blocker=matched)

        if fee_type == FeeType.AD_VALOREM_DUTY:
            rate = rule.rate if hypothetical_duty_rate is None else hypothetical_duty_rate
            amount = Money(amount=value.amount * rate, currency=currency)
            rate_name = "rate" if hypothetical_duty_rate is None else "hypothetical_duty_rate"
            items[fee_type] = _create_item(
                matched, amount, value, f"taxable_value * {rate_name}",
                hypothetical_rate=hypothetical_duty_rate,
            )
            continue

        if rule.vat_base is None or VatBaseComponent.CUSTOMS_VALUE not in rule.vat_base:
            return unavailable(CalculationStatus.MANUAL_REVIEW, "MISSING_VAT_BASE", blocker=matched)
        if context.import_vat_recoverable is None:
            return unavailable(CalculationStatus.NOT_COMPUTABLE, "MISSING_VAT_RECOVERABILITY", blocker=matched)
        base_amount = value.amount
        formula_terms = ["taxable_value"]
        for component, label in (
            (FeeType.AD_VALOREM_DUTY, "ad_valorem_duty"),
            (FeeType.FIXED_PARCEL_FEE, "fixed_parcel_fee"),
        ):
            if VatBaseComponent(component.value) in rule.vat_base:
                if component in items:
                    base_amount += items[component].amount.amount
                formula_terms.append(label)
        base = Money(amount=base_amount, currency=currency)
        amount = Money(amount=base.amount * rule.rate, currency=currency)
        formula = f"({' + '.join(formula_terms)}) * rate"
        items[fee_type] = _create_item(
            matched, amount, base, formula, recoverable=context.import_vat_recoverable
        )

    return TaxCalculationResult(
        CalculationStatus.COMPUTED, tuple(items.values()), matched_rules=match.rules,
    )
