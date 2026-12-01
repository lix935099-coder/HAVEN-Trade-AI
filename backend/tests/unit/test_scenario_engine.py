from datetime import date
from decimal import Decimal

import pytest

from backend.domain.trade import (
    CalculationStatus,
    PassThroughMode,
    ProductCostProfile,
    TariffPolicy,
    TariffRule,
)
from backend.services import scenario_engine

BASELINE_DATE = date(2026, 11, 16)
SCENARIO_DATE = date(2026, 12, 1)


def _product():
    return ProductCostProfile(
        sku="sample-1",
        description="Sample accessory",
        market="US",
        origin="CN",
        hs_code_candidate="851779",
        currency="USD",
        sale_price="20",
        purchase_cost="10",
        packaging="0",
        first_mile="0",
        last_mile="0",
        platform_fee_rate="0.20",
        ad_fee_rate="0",
        return_loss_rate="0",
        fulfillment_mode="direct",
        target_contribution_margin="0.25",
    )


def _policy(start, end, amount, *, policy_id="parcel", status="EFFECTIVE"):
    return TariffPolicy(
        policy_id=policy_id,
        market="US",
        status=status,
        version=str(start),
        source_url="https://example.invalid/parcel",
        effective_from=start,
        effective_to=end,
        rules=[{
            "fee_type": "FIXED_PARCEL_FEE",
            "fixed_amount": {"amount": amount, "currency": "USD"},
        }],
    )


def _baseline_policy():
    return _policy(BASELINE_DATE, date(2026, 11, 30), "2")


def _scenario_policy():
    return _policy(SCENARIO_DATE, None, "4")


def _simulate(*, product=None, policies=None, monthly_volume="100", include_announced=False,
              modes=tuple(PassThroughMode)):
    context = scenario_engine.ScenarioContext(
        market="US",
        baseline_as_of=BASELINE_DATE,
        scenario_as_of=SCENARIO_DATE,
        baseline_monthly_volume=monthly_volume,
        include_announced=include_announced,
    )
    return scenario_engine.simulate_scenarios(
        product or _product(),
        [_baseline_policy(), _scenario_policy()] if policies is None else policies,
        modes,
        context,
    )


def _profit_numbers(scenario):
    return (
        scenario.profit.revenue.amount,
        scenario.profit.contribution_profit.amount,
        scenario.profit.contribution_margin,
    )


def test_baseline_and_three_pass_through_scenarios_recalculate_price_dependent_fees():
    comparison = _simulate()

    assert _profit_numbers(comparison.baseline) == (
        Decimal("20"), Decimal("4"), Decimal("0.20")
    )
    assert comparison.additional_tax_per_unit.amount == Decimal("2")
    assert comparison.simple_full_pass_through_price.amount == Decimal("22")
    assert {result.mode: _profit_numbers(result) for result in comparison.scenarios} == {
        PassThroughMode.FULL: (Decimal("22"), Decimal("3.60"), Decimal("3.60") / Decimal("22")),
        PassThroughMode.PARTIAL: (Decimal("21"), Decimal("2.80"), Decimal("2.80") / Decimal("21")),
        PassThroughMode.ABSORB: (Decimal("20"), Decimal("2"), Decimal("0.10")),
    }
    assert [result.unrecovered_unit_contribution.amount for result in comparison.scenarios] == [
        Decimal("0.40"), Decimal("1.20"), Decimal("2"),
    ]
    full = comparison.scenarios[0]
    assert full.tax.tax_items[0].policy_version == str(SCENARIO_DATE)
    assert full.tax.tax_items[0].source_url == "https://example.invalid/parcel"


def test_target_price_returns_decline_threshold_against_baseline_monthly_contribution():
    comparison = _simulate()
    target = comparison.target_margin

    assert _profit_numbers(target) == (Decimal("25.46"), Decimal("6.37"), Decimal("6.37") / Decimal("25.46"))
    assert comparison.baseline.monthly_contribution_at_reference_volume.amount == Decimal("400")
    assert target.monthly_contribution_at_reference_volume.amount == Decimal("637")
    assert target.max_sales_volume_decline == Decimal("237") / Decimal("637")
    assert comparison.scenarios[0].max_sales_volume_decline is None


def test_sensitivity_ratio_does_not_require_volume_or_invent_monthly_contribution():
    comparison = _simulate(monthly_volume=None)

    assert comparison.target_margin.max_sales_volume_decline == Decimal("237") / Decimal("637")
    assert comparison.target_margin.monthly_contribution_at_reference_volume is None


@pytest.mark.parametrize(("baseline_fee", "scenario_fee", "expected", "reason"), [
    ("8", "10", None, "MINIMUM_VOLUME_DECLINE_REQUIRED"),
    ("8", "8", Decimal("1"), None),
    ("8", "7", Decimal("1"), None),
    ("6", "8", None, "MINIMUM_VOLUME_DECLINE_REQUIRED"),
    ("2", "2", Decimal("0"), None),
])
def test_volume_decline_limit_requires_continuous_feasibility_from_zero(
    baseline_fee, scenario_fee, expected, reason,
):
    policies = [
        _policy(BASELINE_DATE, date(2026, 11, 30), baseline_fee),
        _policy(SCENARIO_DATE, None, scenario_fee),
    ]
    comparison = _simulate(policies=policies, modes=[PassThroughMode.ABSORB])

    result = comparison.scenarios[0]
    assert result.status == CalculationStatus.COMPUTED
    assert result.max_sales_volume_decline == expected
    assert result.sales_volume_decline_reason == reason


def test_tax_decrease_leaves_pass_through_prices_unchanged():
    comparison = _simulate(policies=[_baseline_policy(), _policy(SCENARIO_DATE, None, "1")])

    assert comparison.additional_tax_per_unit.amount == Decimal("-1")
    assert comparison.simple_full_pass_through_price.amount == Decimal("20")
    assert [result.profit.revenue.amount for result in comparison.scenarios] == [Decimal("20")] * 3
    assert comparison.scenarios[0].max_sales_volume_decline == Decimal("0.20")


def test_future_announced_policy_needs_explicit_opt_in_and_is_visible_in_evidence():
    policies = [_baseline_policy(), _policy(SCENARIO_DATE, None, "4", status="ANNOUNCED")]

    assert _simulate(policies=policies).scenarios[0].reason == "NO_APPLICABLE_RULE"
    comparison = _simulate(policies=policies, include_announced=True)
    assert comparison.scenarios[0].profit.contribution_profit.amount == Decimal("3.60")
    actions = scenario_engine.build_pricing_actions(
        comparison, scenario_engine.PricingConstraints(max_price_increase="0.10")
    )
    assert actions[0].evidence_status == "announced_policy"


def test_scenarios_use_requested_modes_and_always_return_baseline():
    comparison = _simulate(modes=[PassThroughMode.ABSORB])

    assert comparison.baseline.profit.revenue.amount == Decimal("20")
    assert [result.mode for result in comparison.scenarios] == [PassThroughMode.ABSORB]


@pytest.mark.parametrize("conflict_on", ["baseline", "scenario"])
def test_conflicting_rules_block_dependent_profit_and_actions(conflict_on):
    conflict_at = BASELINE_DATE if conflict_on == "baseline" else SCENARIO_DATE
    conflict = _policy(conflict_at, None, "6", policy_id="conflict")
    comparison = _simulate(policies=[_baseline_policy(), _scenario_policy(), conflict])

    assert comparison.additional_tax_per_unit is None
    for result in (*comparison.scenarios, comparison.target_margin):
        assert result.status == CalculationStatus.MANUAL_REVIEW
        assert result.reason == "CONFLICTING_RULES"
        assert result.profit is None
        assert result.max_sales_volume_decline is None
    actions = scenario_engine.build_pricing_actions(
        comparison, scenario_engine.PricingConstraints(max_price_increase="0.10")
    )
    assert actions[0].feasibility == "manual_review"
    assert actions[0].evidence_status == "manual_review"


def test_required_taxable_value_propagates_not_computable():
    scenario_policy = _scenario_policy().model_copy(update={
        "rules": [TariffRule(fee_type="AD_VALOREM_DUTY", rate="0.1")],
    })
    comparison = _simulate(policies=[_baseline_policy(), scenario_policy])

    assert comparison.baseline.status == CalculationStatus.COMPUTED
    assert comparison.scenarios[0].status == CalculationStatus.NOT_COMPUTABLE
    assert comparison.scenarios[0].reason == "MISSING_TAXABLE_VALUE"
    assert comparison.scenarios[0].profit is None
    assert comparison.target_margin.status == CalculationStatus.NOT_COMPUTABLE


def test_missing_sale_price_propagates_profit_engine_reason():
    product = _product().model_copy(update={"sale_price": None})
    comparison = _simulate(product=product)

    assert comparison.baseline.status == CalculationStatus.NOT_COMPUTABLE
    assert comparison.baseline.reason == "sale_price"
    assert comparison.scenarios[0].reason == "sale_price"
    assert comparison.simple_full_pass_through_price is None


def test_price_increase_cap_and_market_migration_status():
    comparison = _simulate()
    constraints = scenario_engine.PricingConstraints(
        max_price_increase="0.09",
        estimates={"full_pass_through": {
            "implementation_cost": {"amount": "5", "currency": "USD"},
            "response_days": 2,
        }},
    )
    actions = {action.kind: action for action in scenario_engine.build_pricing_actions(
        comparison, constraints
    )}

    full = actions["full_pass_through"]
    assert full.result.profit.revenue.amount == Decimal("22")
    assert full.price_increase == Decimal("0.10")
    assert full.feasibility == "infeasible"
    assert full.reasons == ("MAX_PRICE_INCREASE_EXCEEDED",)
    assert full.product.sku == "sample-1"
    assert full.context.baseline_as_of == BASELINE_DATE
    assert full.context.scenario_as_of == SCENARIO_DATE
    assert full.constraints.max_price_increase == Decimal("0.09")
    assert full.implementation_cost.amount == Decimal("5")
    assert full.response_days == 2
    assert full.risk_notes
    assert full.evidence_status == "effective_policy"
    assert actions["partial_pass_through"].feasibility == "feasible"
    assert actions["target_margin_price"].feasibility == "infeasible"
    migration = actions["market_migration"]
    assert migration.feasibility == "requires_market_validation"
    assert migration.evidence_status == "requires_market_validation"
    assert migration.result is None
    assert migration.implementation_cost is None
    assert migration.response_days is None
    assert migration.risk_notes


@pytest.mark.parametrize(("minimum_margin", "expected"), [
    ("0.1635", "feasible"),
    ("0.164", "infeasible"),
])
def test_cap_accepts_equality_and_minimum_margin_uses_unrounded_values(minimum_margin, expected):
    constraints = scenario_engine.PricingConstraints(
        max_price_increase="0.10", min_contribution_margin=minimum_margin
    )

    full = scenario_engine.build_pricing_actions(
        _simulate(modes=[PassThroughMode.FULL]), constraints
    )[0]

    assert full.feasibility == expected


def test_recoverable_vat_increase_keeps_contribution_cost_unchanged():
    context = scenario_engine.ScenarioContext(
        market="EU", eu_member_state="DE", import_vat_recoverable=True,
        baseline_as_of=BASELINE_DATE, scenario_as_of=SCENARIO_DATE,
    )
    product = ProductCostProfile.model_validate({
        **_product().model_dump(),
        "market": "EU", "eu_member_state": "DE", "currency": "EUR",
        "taxable_value": {"amount": "10", "currency": "EUR"},
    })
    policies = [
        TariffPolicy.model_validate({
            **policy.model_dump(),
            "market": "EU",
            "rules": [{
                "fee_type": "IMPORT_VAT", "rate": rate,
                "eu_member_state": "DE", "vat_base": ["CUSTOMS_VALUE"],
            }],
        })
        for policy, rate in [(_baseline_policy(), "0.10"), (_scenario_policy(), "0.20")]
    ]

    comparison = scenario_engine.simulate_scenarios(
        product, policies, [PassThroughMode.FULL], context
    )

    full = comparison.scenarios[0]
    assert full.tax.tax_items[0].amount.amount == Decimal("2")
    assert full.tax.tax_items[0].contribution_cost.amount == Decimal("0")
    assert comparison.additional_tax_per_unit.amount == Decimal("0")
    assert _profit_numbers(full) == (Decimal("20"), Decimal("6"), Decimal("0.30"))


def test_unattainable_target_margin_does_not_block_standard_pass_through():
    product = _product().model_copy(update={"target_contribution_margin": Decimal("0.80")})
    comparison = _simulate(product=product)

    assert comparison.scenarios[0].status == CalculationStatus.COMPUTED
    assert comparison.target_margin.status == CalculationStatus.NOT_COMPUTABLE
    assert comparison.target_margin.reason == "unattainable_margin"
    assert comparison.target_margin.profit is None


def _simulate_adjustments(product, policies, **adjustments):
    context = scenario_engine.ScenarioContext(
        market=product.market,
        baseline_as_of=BASELINE_DATE,
        scenario_as_of=SCENARIO_DATE,
        adjustments=adjustments,
    )
    return scenario_engine.simulate_scenarios(
        product, policies, [PassThroughMode.FULL], context
    )


def test_adjustments_apply_only_to_scenarios_and_keep_curated_rules_unchanged():
    product = _product().model_copy(update={
        "first_mile": Decimal("2"), "last_mile": Decimal("1"),
        "taxable_value": scenario_engine.Money(amount="10", currency="USD"),
    })
    duty_policy = _baseline_policy().model_copy(update={
        "effective_to": None,
        "rules": [TariffRule(fee_type="AD_VALOREM_DUTY", rate="0.10")],
    })
    comparison = _simulate_adjustments(
        product, [duty_policy], duty_rate="0.30", first_mile="0", last_mile="2.50",
    )

    assert _profit_numbers(comparison.baseline) == (Decimal("20"), Decimal("2"), Decimal("0.10"))
    assert _profit_numbers(comparison.scenarios[0]) == (Decimal("22"), Decimal("2.10"), Decimal("2.10") / Decimal("22"))
    assert comparison.target_margin.profit.controllable_costs["last_mile"].amount == Decimal("2.50")
    scenario_item = comparison.scenarios[0].tax.tax_items[0]
    assert scenario_item.rate == Decimal("0.30")
    assert scenario_item.rate_is_hypothetical is True
    assert comparison.baseline.tax.tax_items[0].rate_is_hypothetical is False
    assert duty_policy.rules[0].rate == Decimal("0.10")
    assert product.first_mile == comparison.product.first_mile == Decimal("2")

    actions = scenario_engine.build_pricing_actions(
        comparison, scenario_engine.PricingConstraints(max_price_increase="0.10")
    )
    assert [action.evidence_status for action in actions[:2]] == ["hypothetical_inputs"] * 2


def test_hypothetical_duty_requires_an_applicable_duty_rule():
    comparison = _simulate_adjustments(
        _product(), [_baseline_policy(), _scenario_policy()], duty_rate="0",
    )

    assert comparison.baseline.status == CalculationStatus.COMPUTED
    assert comparison.scenarios[0].status == CalculationStatus.MANUAL_REVIEW
    assert comparison.scenarios[0].reason == "NO_MATCHED_DUTY_FOR_OVERRIDE"
    assert comparison.scenarios[0].profit is None
