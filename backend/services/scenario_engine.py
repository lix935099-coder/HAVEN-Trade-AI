"""Compare dated tariff scenarios and check pricing actions against seller constraints."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from itertools import chain
from fractions import Fraction
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..domain.trade import (
    CalculationContext,
    CalculationStatus,
    Money,
    PassThroughMode,
    PolicyStatus,
    ProductCostProfile,
    TariffPolicy,
)
from ..domain.trade.money import MAX_INPUT_MONEY, NonNegativeMoney, round_to_cents
from .profit_engine import (
    ProfitResult, calculate_contribution_profit, calculate_target_price,
    calculate_preserved_contribution_price,
)
from .tariff_engine import (
    HypotheticalDutyRate, TaxCalculationResult, calculate_tax_items, match_tariff_rules,
)


_PASS_THROUGH = {
    PassThroughMode.FULL: Decimal("1"),
    PassThroughMode.PARTIAL: Decimal("0.5"),
    PassThroughMode.ABSORB: Decimal("0"),
}
ScenarioLogisticsAmount = Annotated[Decimal, Field(ge=0, le=MAX_INPUT_MONEY, decimal_places=2)]


class ScenarioAdjustments(BaseModel):
    """Seller-supplied replacements for the scenario only."""

    model_config = ConfigDict(extra="forbid")

    duty_rate: HypotheticalDutyRate | None = None
    first_mile: ScenarioLogisticsAmount | None = None
    last_mile: ScenarioLogisticsAmount | None = None

    def assumptions(self) -> tuple[str, ...]:
        return tuple(
            description
            for field, description in (
                ("duty_rate", "Scenario ad valorem duty uses a hypothetical rate."),
                ("first_mile", "Scenario first-mile cost uses a hypothetical amount."),
                ("last_mile", "Scenario last-mile cost uses a hypothetical amount."),
            )
            if getattr(self, field) is not None
        )


class ScenarioContext(CalculationContext):
    baseline_as_of: date
    scenario_as_of: date
    include_announced: bool = False
    baseline_monthly_volume: Annotated[Decimal, Field(gt=0)] | None = None
    adjustments: ScenarioAdjustments = Field(default_factory=ScenarioAdjustments)


@dataclass(frozen=True)
class ScenarioChanges:
    original_price: Money
    additional_tax: Money
    price_adjustment: Money
    adjusted_price: Money
    original_contribution: Money
    adjusted_contribution: Money
    contribution_change: Money
    contribution_change_rate: Decimal | None
    contribution_change_reason: str | None = None


@dataclass(frozen=True)
class ScenarioResult:
    mode: PassThroughMode | None
    status: CalculationStatus
    tax: TaxCalculationResult
    profit: ProfitResult | None = None
    reason: str | None = None
    monthly_contribution_at_reference_volume: Money | None = None
    max_sales_volume_decline: Decimal | None = None
    unrecovered_unit_contribution: Money | None = None
    sales_volume_decline_reason: str | None = None
    changes: ScenarioChanges | None = None


@dataclass(frozen=True)
class ScenarioComparison:
    product: ProductCostProfile
    context: ScenarioContext
    baseline: ScenarioResult
    scenarios: tuple[ScenarioResult, ...]
    target_margin: ScenarioResult
    additional_tax_per_unit: Money | None = None
    simple_full_pass_through_price: Money | None = None
    baseline_policy_versions: tuple[tuple[str, str | None], ...] = ()
    scenario_policy_versions: tuple[tuple[str, str | None], ...] = ()
    preserve_contribution: ScenarioResult | None = None

    def assumptions(self) -> list[str]:
        outcomes = (self.baseline, *self.scenarios, self.target_margin, self.preserve_contribution)
        profit_assumptions = (
            assumption for outcome in outcomes if outcome is not None and outcome.profit is not None
            for assumption in outcome.profit.assumptions
        )
        return list(dict.fromkeys(chain(self.context.adjustments.assumptions(), profit_assumptions)))


ActionKind = Literal[
    "full_pass_through", "partial_pass_through", "seller_absorb",
    "target_margin_price", "preserve_contribution", "market_migration",
]
ActionFeasibility = Literal[
    "feasible", "infeasible", "manual_review", "not_computable", "requires_market_validation",
]
ActionEvidence = Literal[
    "effective_policy", "announced_policy", "hypothetical_inputs", "manual_review", "not_computable",
    "requires_market_validation",
]


class ActionEstimate(BaseModel):
    implementation_cost: NonNegativeMoney | None = None
    response_days: Annotated[int, Field(ge=0)] | None = None


class PricingConstraints(BaseModel):
    max_price_increase: Annotated[Decimal, Field(ge=0)]
    min_contribution_margin: Annotated[Decimal, Field(ge=0, le=1)] | None = None
    estimates: dict[ActionKind, ActionEstimate] = Field(default_factory=dict)


@dataclass(frozen=True)
class DecisionAction:
    kind: ActionKind
    result: ScenarioResult | None
    product: ProductCostProfile
    context: ScenarioContext
    baseline: ScenarioResult
    constraints: PricingConstraints
    feasibility: ActionFeasibility
    evidence_status: ActionEvidence
    risk_notes: tuple[str, ...]
    reasons: tuple[str, ...] = ()
    price_increase: Decimal | None = None
    implementation_cost: Money | None = None
    response_days: int | None = None


def _max_volume_decline(
    baseline: Decimal, proposed: Decimal
) -> tuple[Decimal | None, str | None]:
    """Return the upper bound for an acceptable decline starting at zero."""
    if proposed < baseline:
        if baseline <= 0:
            # Sales must first decline enough to bring the larger loss down.
            return None, "MINIMUM_VOLUME_DECLINE_REQUIRED"
        return None, None
    if baseline <= 0:
        return Decimal(1), None
    return (proposed - baseline) / proposed, None


def _evaluate(
    product: ProductCostProfile,
    tax: TaxCalculationResult,
    volume: Decimal | None,
    *,
    mode: PassThroughMode | None = None,
    baseline: Money | None = None,
) -> ScenarioResult:
    if tax.status != CalculationStatus.COMPUTED:
        return ScenarioResult(mode, tax.status, tax, reason=tax.reason)
    profit = calculate_contribution_profit(product, tax.contribution_tax_items)
    contribution = profit.contribution_profit
    if contribution is None:
        return ScenarioResult(mode, profit.status, tax, reason=profit.reason)

    amount, currency = contribution.amount, contribution.currency
    volume_decline, volume_decline_reason = (
        _max_volume_decline(baseline.amount, amount) if baseline is not None else (None, None)
    )
    return ScenarioResult(
        mode,
        profit.status,
        tax,
        profit=profit,
        monthly_contribution_at_reference_volume=(
            Money(amount=amount * volume, currency=currency) if volume is not None else None
        ),
        max_sales_volume_decline=volume_decline,
        unrecovered_unit_contribution=(
            Money(amount=max(Decimal(0), baseline.amount - amount), currency=currency)
            if baseline is not None else None
        ),
        sales_volume_decline_reason=volume_decline_reason,
    )


def simulate_scenarios(
    product: ProductCostProfile,
    policies: Sequence[TariffPolicy],
    scenarios: Sequence[PassThroughMode],
    context: ScenarioContext,
    *, tax_calculator=calculate_tax_items,
) -> ScenarioComparison:
    """Use effective baseline rules and compare selected pass-through modes.

    Full and partial pass-through add 100% and 50% of additional contribution
    tax to the original price. Tax decreases leave that price unchanged.
    The target-margin price is calculated separately. Customs value stays fixed.
    Optional sensitivity inputs affect only the scenario calculations.
    """
    product = product.model_copy(deep=True)
    context = context.model_copy(deep=True)
    volume = context.baseline_monthly_volume
    baseline_match = match_tariff_rules(product, policies, context.baseline_as_of)
    baseline_tax = tax_calculator(product, baseline_match, context)
    baseline = _evaluate(product, baseline_tax, volume)

    scenario_match = match_tariff_rules(
        product, policies, context.scenario_as_of, include_announced=context.include_announced
    )
    adjustments = context.adjustments
    scenario_product = product.model_copy(update={
        field: round_to_cents(amount)
        for field in ("first_mile", "last_mile")
        if (amount := getattr(adjustments, field)) is not None
    })
    scenario_tax = tax_calculator(
        scenario_product, scenario_match, context, hypothetical_duty_rate=adjustments.duty_rate
    )
    if baseline.status != CalculationStatus.COMPUTED or scenario_tax.status != CalculationStatus.COMPUTED:
        blocked = scenario_tax if scenario_tax.status != CalculationStatus.COMPUTED else baseline
        return ScenarioComparison(
            product, context, baseline,
            tuple(ScenarioResult(mode, blocked.status, scenario_tax, reason=blocked.reason)
                  for mode in scenarios),
            ScenarioResult(None, blocked.status, scenario_tax, reason=blocked.reason),
            baseline_policy_versions=baseline_match.policy_versions,
            scenario_policy_versions=scenario_match.policy_versions,
            preserve_contribution=ScenarioResult(None, blocked.status, scenario_tax, reason=blocked.reason),
        )

    assert baseline.profit is not None and baseline.profit.contribution_profit is not None
    assert product.sale_price is not None
    baseline_contribution = baseline.profit.contribution_profit
    tax_change = (
        sum((item.contribution_cost.amount for item in scenario_tax.tax_items), Decimal(0))
        - sum((item.contribution_cost.amount for item in baseline_tax.tax_items), Decimal(0))
    )
    taxable_increase = max(Decimal(0), tax_change)
    full_price = Money(amount=product.sale_price + taxable_increase, currency=product.currency)

    def price_result(price: Decimal, mode: PassThroughMode | None = None) -> ScenarioResult:
        if price > MAX_INPUT_MONEY:
            return ScenarioResult(mode, CalculationStatus.NOT_COMPUTABLE, scenario_tax, reason="price_out_of_range")
        profile = scenario_product.model_copy(update={"sale_price": round_to_cents(price)})
        outcome = _evaluate(profile, scenario_tax, volume, mode=mode, baseline=baseline_contribution)
        if outcome.profit is None or outcome.profit.contribution_profit is None:
            return outcome
        profit = outcome.profit
        change = profit.contribution_profit.amount - baseline_contribution.amount
        return replace(outcome, changes=ScenarioChanges(
            original_price=Money(amount=product.sale_price, currency=product.currency),
            additional_tax=Money(amount=tax_change, currency=product.currency),
            price_adjustment=Money(amount=profit.revenue.amount - product.sale_price, currency=product.currency),
            adjusted_price=profit.revenue,
            original_contribution=baseline_contribution,
            adjusted_contribution=profit.contribution_profit,
            contribution_change=Money(amount=change, currency=product.currency),
            contribution_change_rate=change / baseline_contribution.amount if baseline_contribution.amount > 0 else None,
            contribution_change_reason="NONPOSITIVE_BASELINE_CONTRIBUTION" if baseline_contribution.amount <= 0 else None,
        ))

    outcomes = tuple(
        price_result(product.sale_price + taxable_increase * _PASS_THROUGH[mode], mode)
        for mode in scenarios
    )
    try:
        target_price = calculate_target_price(
            scenario_product, scenario_tax.contribution_tax_items, product.target_contribution_margin
        )
    except ValueError as error:
        target = ScenarioResult(
            None, CalculationStatus.NOT_COMPUTABLE, scenario_tax, reason=str(error)
        )
    else:
        target = price_result(target_price.amount)
    try:
        preserved_price = calculate_preserved_contribution_price(
            scenario_product, scenario_tax.contribution_tax_items, baseline_contribution,
        )
    except ValueError as error:
        preserved = ScenarioResult(None, CalculationStatus.NOT_COMPUTABLE, scenario_tax, reason=str(error))
    else:
        preserved = price_result(preserved_price.amount)
    return ScenarioComparison(
        product, context, baseline, outcomes, target,
        additional_tax_per_unit=Money(amount=tax_change, currency=product.currency),
        simple_full_pass_through_price=full_price,
        baseline_policy_versions=baseline_match.policy_versions,
        scenario_policy_versions=scenario_match.policy_versions,
        preserve_contribution=preserved,
    )


_ACTION_FOR_MODE: dict[PassThroughMode, ActionKind] = {
    PassThroughMode.FULL: "full_pass_through",
    PassThroughMode.PARTIAL: "partial_pass_through",
    PassThroughMode.ABSORB: "seller_absorb",
}

_PRICING_RISKS: dict[ActionKind, tuple[str, ...]] = {
    "full_pass_through": ("Buyer demand may fall after a price increase.",),
    "partial_pass_through": ("Demand may fall and the seller may retain part of the cost.",),
    "seller_absorb": ("Higher tax costs can reduce the contribution from each sale.",),
    "target_margin_price": ("Demand may change at the price required to meet the target margin.",),
    "preserve_contribution": ("该价格仅表示在当前模型假设下维持原单件贡献利润所需的售价。",),
    "market_migration": (
        "Destination demand, tax treatment, and fulfillment costs need validation.",
    ),
}


def _build_pricing_action(
    kind: ActionKind,
    result: ScenarioResult,
    comparison: ScenarioComparison,
    constraints: PricingConstraints,
) -> DecisionAction:
    estimate = constraints.estimates.get(kind, ActionEstimate())
    risk_notes = _PRICING_RISKS[kind]
    if result.status != CalculationStatus.COMPUTED:
        status = "manual_review" if result.status == CalculationStatus.MANUAL_REVIEW else "not_computable"
        return DecisionAction(
            kind, result, comparison.product, comparison.context, comparison.baseline,
            constraints, status, status, risk_notes,
            reasons=(result.reason,) if result.reason is not None else (),
            implementation_cost=estimate.implementation_cost, response_days=estimate.response_days,
        )

    profit = result.profit
    baseline_price = comparison.product.sale_price
    assert profit is not None and profit.revenue is not None and profit.contribution_profit is not None
    assert baseline_price is not None
    proposed_price = profit.revenue.amount
    price_delta = proposed_price - baseline_price
    min_margin = constraints.min_contribution_margin
    reasons = []
    if Fraction(price_delta) > Fraction(baseline_price) * Fraction(constraints.max_price_increase):
        reasons.append("MAX_PRICE_INCREASE_EXCEEDED")
    if min_margin is not None and Fraction(profit.contribution_profit.amount) < Fraction(proposed_price) * Fraction(min_margin):
        reasons.append("MIN_CONTRIBUTION_MARGIN_NOT_MET")

    evidence = "effective_policy"
    if any(item.policy_status == PolicyStatus.ANNOUNCED for item in result.tax.tax_items):
        evidence = "announced_policy"
        risk_notes += ("Announced policy may change before implementation.",)
    if comparison.context.adjustments.assumptions():
        evidence = "hypothetical_inputs"
        risk_notes += ("Validate hypothetical scenario inputs before implementation.",)
    return DecisionAction(
        kind, result, comparison.product, comparison.context, comparison.baseline, constraints,
        "infeasible" if reasons else "feasible", evidence, risk_notes,
        reasons=tuple(reasons), price_increase=price_delta / baseline_price,
        implementation_cost=estimate.implementation_cost, response_days=estimate.response_days,
    )


def build_pricing_actions(
    comparison: ScenarioComparison, constraints: PricingConstraints
) -> list[DecisionAction]:
    """Check pricing constraints and attach caller-provided implementation estimates."""
    constraints = constraints.model_copy(deep=True)
    actions = [
        _build_pricing_action(_ACTION_FOR_MODE[result.mode], result, comparison, constraints)
        for result in comparison.scenarios if result.mode is not None
    ]
    actions.append(_build_pricing_action(
        "target_margin_price", comparison.target_margin, comparison, constraints
    ))
    if comparison.preserve_contribution is not None:
        actions.append(_build_pricing_action(
            "preserve_contribution", comparison.preserve_contribution, comparison, constraints
        ))
    estimate = constraints.estimates.get("market_migration", ActionEstimate())
    actions.append(DecisionAction(
        "market_migration", None, comparison.product, comparison.context, comparison.baseline,
        constraints,
        "requires_market_validation", "requires_market_validation",
        _PRICING_RISKS["market_migration"],
        implementation_cost=estimate.implementation_cost, response_days=estimate.response_days,
    ))
    return actions
