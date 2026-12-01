from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from backend.domain.trade import (
    CalculationContext,
    CalculationStatus,
    FeeType,
    Money,
    ProductCostProfile,
    TariffPolicy,
    TariffRule,
)
from backend.services import tariff_engine
from backend.services.profit_engine import calculate_contribution_profit

AS_OF = date(2026, 11, 16)
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "trade"


def _policies(market):
    return TypeAdapter(list[TariffPolicy]).validate_json(
        (FIXTURES / f"policies_{market}.json").read_bytes()
    )


def _product(**overrides):
    return ProductCostProfile.model_validate({
        "sku": "bag-1",
        "description": "Example bag",
        "market": "US",
        "origin": "CN",
        "hs_code_candidate": "4202921234",
        "currency": "USD",
        "sale_price": "150.00",
        "taxable_value": {"amount": "100.00", "currency": "USD"},
        "purchase_cost": "40.00",
        "packaging": "1.00",
        "first_mile": "2.00",
        "last_mile": "3.00",
        "platform_fee_rate": "0.10",
        "ad_fee_rate": "0.05",
        "return_loss_rate": "0.03",
        "fulfillment_mode": "direct",
        "target_contribution_margin": "0.25",
        **overrides,
    })


def _calculate(product, policies, **context_overrides):
    match = tariff_engine.match_tariff_rules(product, policies, AS_OF)
    context = CalculationContext(
        market=product.market,
        eu_member_state=product.eu_member_state,
        **context_overrides,
    )
    return tariff_engine.calculate_tax_items(product, match, context)


def _duty_policy(*rules):
    return TariffPolicy(
        policy_id="us-test-duty",
        market="US",
        status="EFFECTIVE",
        effective_from=AS_OF,
        version="1",
        source_url="https://example.invalid/us-test-duty",
        rules=[TariffRule(fee_type=FeeType.AD_VALOREM_DUTY, **rule) for rule in rules],
    )


@pytest.mark.parametrize("day", [1, 16, 30])
def test_baseline_matches_effective_rules_on_inclusive_dates(day):
    result = tariff_engine.match_tariff_rules(
        _product(), _policies("us") + _policies("eu"), date(2026, 11, day)
    )
    assert result.status == CalculationStatus.COMPUTED
    assert [(item.policy.policy_id, item.rule.fee_type) for item in result.rules] == [
        ("us-test-effective", FeeType.FIXED_PARCEL_FEE),
        ("us-test-effective", FeeType.AD_VALOREM_DUTY),
    ]


@pytest.mark.parametrize(("overrides", "expected"), [
    ({"origin": "VN"}, []),
    ({"hs_code_candidate": "8517121234"}, []),
    ({"taxable_value": {"amount": "150.01", "currency": "USD"}}, []),
    ({"taxable_value": {"amount": "9.99", "currency": "USD"}}, [FeeType.FIXED_PARCEL_FEE]),
    ({"taxable_value": {"amount": "10.00", "currency": "USD"}},
     [FeeType.FIXED_PARCEL_FEE, FeeType.AD_VALOREM_DUTY]),
    ({"taxable_value": {"amount": "150.00", "currency": "USD"}},
     [FeeType.FIXED_PARCEL_FEE, FeeType.AD_VALOREM_DUTY]),
])
def test_filters_by_origin_hs_and_inclusive_thresholds(overrides, expected):
    result = tariff_engine.match_tariff_rules(_product(**overrides), _policies("us"), AS_OF)
    assert [matched.rule.fee_type for matched in result.rules] == expected


def test_announced_rule_requires_forecast_and_applicable_date():
    product = _product()
    policies = _policies("us")
    baseline = tariff_engine.match_tariff_rules(product, policies, date(2026, 12, 1))
    before = tariff_engine.match_tariff_rules(product, policies, AS_OF, include_announced=True)
    forecast = tariff_engine.match_tariff_rules(
        product, policies, date(2026, 12, 1), include_announced=True
    )
    assert baseline.rules == ()
    assert baseline.reason == "NO_APPLICABLE_RULE"
    assert {item.policy.policy_id for item in before.rules} == {"us-test-effective"}
    assert [(item.policy.policy_id, item.rule.rate) for item in forecast.rules] == [
        ("us-test-announced", Decimal("0.20"))
    ]


def test_missing_hs_requires_review_even_with_wildcard_rule():
    result = _calculate(_product(hs_code_candidate=None), [_duty_policy({"rate": "0.10"})])
    assert (result.status, result.reason, result.tax_items) == (
        CalculationStatus.MANUAL_REVIEW, "MISSING_HS_CODE", ()
    )


@pytest.mark.parametrize("rules", [
    [{"hs_prefix": "4202921234", "rate": "0.25"}],
    [{"hs_prefix": "420292", "rate": "0.10"}, {"hs_prefix": "4202921234", "rate": "0.25"}],
])
def test_six_digit_hs_does_not_resolve_ten_digit_rate(rules):
    result = _calculate(_product(hs_code_candidate="420292"), [_duty_policy(*rules)])
    assert (result.status, result.reason) == (
        CalculationStatus.MANUAL_REVIEW, "INSUFFICIENT_HS_DETAIL"
    )


def test_excluded_threshold_does_not_create_hs_ambiguity():
    match = tariff_engine.match_tariff_rules(
        _product(hs_code_candidate="420292"),
        [_duty_policy(
            {"hs_prefix": "420292", "rate": "0.10"},
            {"hs_prefix": "4202921234", "min_value": "100.01", "value_currency": "USD", "rate": "0.25"},
        )],
        AS_OF,
    )
    assert match.status == CalculationStatus.COMPUTED
    assert match.rules[0].rule.rate == Decimal("0.10")


@pytest.mark.parametrize("reverse", [False, True])
def test_overlapping_different_rates_require_review(reverse):
    policies = [
        _duty_policy({"hs_prefix": "420292", "rate": "0.10"}),
        _duty_policy({"hs_prefix": "4202921234", "rate": "0.25"}),
    ]
    result = _calculate(_product(), policies[::-1] if reverse else policies)
    assert (result.status, result.reason, result.tax_items) == (
        CalculationStatus.MANUAL_REVIEW, "CONFLICTING_RULES", ()
    )


def test_duplicate_rule_identity_is_charged_once():
    policy = _duty_policy({"hs_prefix": "420292", "rate": "0.10"})
    result = _calculate(_product(), [policy, policy.model_copy(deep=True)])
    assert [item.amount.amount for item in result.tax_items] == [Decimal("10.00")]


@pytest.mark.parametrize("policies", ["threshold", "no-threshold"])
def test_missing_customs_value_does_not_fall_back_to_sale_price(policies):
    rules = _policies("us") if policies == "threshold" else [_duty_policy({"rate": "0.10"})]
    result = _calculate(_product(taxable_value=None), rules)
    assert (result.status, result.reason, result.tax_items) == (
        CalculationStatus.NOT_COMPUTABLE, "MISSING_TAXABLE_VALUE", ()
    )
    blocker, = result.blocking_rules
    if policies == "threshold":
        assert not result.matched_rules
        assert blocker.rule.max_value == Decimal("150.00")
    else:
        assert result.matched_rules == (blocker,)
        assert blocker.rule.rate == Decimal("0.10")


def test_threshold_currency_must_match_customs_value_currency():
    result = _calculate(
        _product(currency="EUR", taxable_value={"amount": "100.00", "currency": "EUR"}),
        _policies("us"),
    )
    assert (result.status, result.reason) == (
        CalculationStatus.NOT_COMPUTABLE, "CURRENCY_MISMATCH"
    )


def test_fixed_and_ad_valorem_items_keep_their_formulas_and_provenance():
    result = _calculate(_product(), _policies("us"))
    assert result.status == CalculationStatus.COMPUTED
    fixed_fee, duty = result.tax_items
    assert [(item.fee_type, item.amount.amount, item.amount.currency) for item in result.tax_items] == [
        (FeeType.FIXED_PARCEL_FEE, Decimal("3.50"), "USD"),
        (FeeType.AD_VALOREM_DUTY, Decimal("10.00"), "USD"),
    ]
    assert fixed_fee.taxable_value is None
    assert "fixed_amount" in fixed_fee.formula
    assert duty.taxable_value.amount == Decimal("100.00")
    assert "taxable_value * rate" in duty.formula
    assert duty.rate == Decimal("0.10")
    for item in result.tax_items:
        assert item.policy_id == "us-test-effective"
        assert item.policy_version == "2026.11"
        assert item.source_url == "https://example.invalid/us-test-effective"
        assert item.effective_from == date(2026, 11, 1)
        assert item.effective_to == date(2026, 11, 30)


@pytest.mark.parametrize(("state", "recoverable", "vat_base", "vat", "profit"), [
    ("DE", True, "112.00", "21.28", "65.00"),
    ("DE", False, "112.00", "21.28", "43.72"),
    ("FR", False, "110.00", "22.00", "43.00"),
])
def test_eu_vat_base_rate_and_contribution_cost(state, recoverable, vat_base, vat, profit):
    product = _product(
        market="EU", eu_member_state=state, currency="EUR",
        taxable_value={"amount": "100.00", "currency": "EUR"},
    )
    result = _calculate(product, _policies("eu"), import_vat_recoverable=recoverable)
    assert result.status == CalculationStatus.COMPUTED
    fixed_fee, duty, import_vat = result.tax_items
    assert [item.fee_type for item in result.tax_items] == [
        FeeType.FIXED_PARCEL_FEE, FeeType.AD_VALOREM_DUTY, FeeType.IMPORT_VAT
    ]
    assert fixed_fee.amount.amount == Decimal("2.00")
    assert duty.amount.amount == Decimal("10.00")
    assert import_vat.taxable_value.amount == Decimal(vat_base)
    assert import_vat.amount.amount == Decimal(vat)
    assert import_vat.policy_version == "2"
    assert import_vat.amount.currency == "EUR"
    assert import_vat.source_url == "https://example.invalid/eu-test-member-vat"
    assert result.contribution_tax_items[-1].amount.amount == Decimal("0.00" if recoverable else vat)
    profit_result = calculate_contribution_profit(product, result.contribution_tax_items)
    assert profit_result.contribution_profit.amount == Decimal(profit)


def test_vat_recoverability_must_be_configured():
    product = _product(
        market="EU", eu_member_state="DE", currency="EUR",
        taxable_value={"amount": "100.00", "currency": "EUR"},
    )
    result = _calculate(product, _policies("eu"))
    assert (result.status, result.reason, result.tax_items) == (
        CalculationStatus.NOT_COMPUTABLE, "MISSING_VAT_RECOVERABILITY", ()
    )


def test_generic_eu_vat_requires_member_state_even_with_a_rate():
    product = _product(
        market="EU", eu_member_state="DE", currency="EUR",
        taxable_value={"amount": "100.00", "currency": "EUR"},
    )
    policies = _policies("eu")
    policies[1].rules = [TariffRule(
        fee_type=FeeType.IMPORT_VAT, vat_base=["CUSTOMS_VALUE"], rate="0.20"
    )]
    result = _calculate(product, policies, import_vat_recoverable=False)
    assert (result.status, result.reason, result.tax_items) == (
        CalculationStatus.MANUAL_REVIEW, "MISSING_VAT_MEMBER_STATE", ()
    )


def test_fixed_fee_can_be_calculated_without_customs_value_if_unconditional():
    policy = _policies("us")[0]
    policy.rules = [TariffRule(
        fee_type=FeeType.FIXED_PARCEL_FEE,
        fixed_amount={"amount": "2.50", "currency": "USD"},
    )]
    result = _calculate(_product(taxable_value=None), [policy])
    assert result.tax_items[0].amount.amount == Decimal("2.50")


def test_taxable_value_rejects_negative_amount():
    with pytest.raises(ValidationError, match="taxable_value"):
        _product(taxable_value={"amount": "-0.001", "currency": "USD"})

def test_eu_member_without_configured_rate_requires_review():
    product = _product(
        market="EU", eu_member_state="IT", currency="EUR",
        taxable_value={"amount": "100.00", "currency": "EUR"},
    )
    result = _calculate(product, _policies("eu"), import_vat_recoverable=True)
    assert (result.status, result.reason, result.tax_items) == (
        CalculationStatus.MANUAL_REVIEW, "MISSING_MEMBER_VAT_RULE", ()
    )


def test_import_vat_requires_an_explicit_tax_base():
    product = _product(
        market="EU", eu_member_state="DE", currency="EUR",
        taxable_value={"amount": "100.00", "currency": "EUR"},
    )
    policy = _policies("eu")[1]
    policy.rules = [TariffRule(fee_type=FeeType.IMPORT_VAT, eu_member_state="DE", rate="0.19")]
    result = _calculate(product, [policy], import_vat_recoverable=False)
    assert (result.status, result.reason) == (
        CalculationStatus.MANUAL_REVIEW, "MISSING_VAT_BASE"
    )


def test_missing_rate_cannot_be_read_as_zero():
    result = _calculate(_product(), [_duty_policy({})])
    assert (result.status, result.reason) == (
        CalculationStatus.MANUAL_REVIEW, "MISSING_RATE"
    )


def test_different_destination_cannot_reuse_vat_match():
    product = _product(
        market="EU", eu_member_state="DE", currency="EUR",
        taxable_value={"amount": "100.00", "currency": "EUR"},
    )
    match = tariff_engine.match_tariff_rules(product, _policies("eu"), AS_OF)
    context = CalculationContext(market="EU", eu_member_state="FR", import_vat_recoverable=False)
    result = tariff_engine.calculate_tax_items(product, match, context)
    assert (result.status, result.reason) == (
        CalculationStatus.NOT_COMPUTABLE, "DESTINATION_MISMATCH"
    )


def test_match_cannot_be_reused_after_customs_value_changes():
    match = tariff_engine.match_tariff_rules(_product(), _policies("us"), AS_OF)
    updated = _product(taxable_value={"amount": "151.00", "currency": "USD"})
    result = tariff_engine.calculate_tax_items(updated, match, CalculationContext(market="US"))
    assert (result.status, result.reason) == (
        CalculationStatus.NOT_COMPUTABLE, "MATCH_INPUT_MISMATCH"
    )


def test_tax_amount_must_share_the_product_currency():
    result = _calculate(_product(currency="EUR"), [_duty_policy({"rate": "0.10"})])
    assert (result.status, result.reason) == (
        CalculationStatus.NOT_COMPUTABLE, "CURRENCY_MISMATCH"
    )


def test_customs_value_accepts_existing_money_object():
    product = _product(taxable_value=Money(amount=Decimal("100"), currency="USD"))
    result = _calculate(product, [_duty_policy({"rate": "0.10"})])
    assert result.tax_items[0].amount.amount == Decimal("10.00")


def test_missing_threshold_currency_requires_review():
    product = _product(currency="EUR", taxable_value={"amount": "100.00", "currency": "EUR"})
    result = _calculate(product, [_duty_policy({"max_value": "150.00", "rate": "0.10"})])
    assert (result.status, result.reason, result.tax_items) == (
        CalculationStatus.MANUAL_REVIEW, "MISSING_THRESHOLD_CURRENCY", ()
    )


@pytest.mark.parametrize("identity_change", [
    {"policy_id": "other-policy"},
    {"source_url": "https://example.invalid/other-source"},
    {"version": "2"},
])
def test_equal_rates_from_distinct_policy_records_require_review(identity_change):
    policy = _duty_policy({"hs_prefix": "420292", "rate": "0.10"})
    other_policy = policy.model_copy(update=identity_change)
    result = _calculate(_product(), [policy, other_policy])
    assert (result.status, result.reason, result.tax_items) == (
        CalculationStatus.MANUAL_REVIEW, "CONFLICTING_RULES", ()
    )


def test_equal_rates_from_distinct_scopes_in_one_policy_require_review():
    policy = _duty_policy(
        {"hs_prefix": "420292", "rate": "0.10"},
        {"hs_prefix": "4202921234", "rate": "0.10"},
    )
    result = _calculate(_product(), [policy])
    assert (result.status, result.reason, result.tax_items) == (
        CalculationStatus.MANUAL_REVIEW, "CONFLICTING_RULES", ()
    )


@pytest.mark.parametrize("hs_code", [
    "invalid 4202921234 suffix", "420292/1234", "n/a",
    "-4202921234", "4202921234---", "4..20292.12.34",
])
def test_invalid_hs_candidate_is_preserved_and_requires_review(hs_code):
    product = _product(hs_code_candidate=hs_code)
    assert product.hs_code_candidate == hs_code
    result = _calculate(product, [_duty_policy({"hs_prefix": "420292", "rate": "0.10"})])
    assert (result.status, result.reason, result.tax_items) == (
        CalculationStatus.MANUAL_REVIEW, "INVALID_HS_CODE_FORMAT", ()
    )


def test_common_hs_separators_are_supported_on_both_sides():
    policy = _duty_policy({"hs_prefix": "4202-92.12 34", "rate": "0.10"})
    result = _calculate(_product(hs_code_candidate="4202.92-12 34"), [policy])
    assert result.tax_items[0].amount.amount == Decimal("10.00")


@pytest.mark.parametrize("hs_prefix", [
    "invalid 4202921234", "-4202921234", "4202921234---", "4..20292.12.34",
])
def test_invalid_rule_hs_prefix_does_not_enter_computation(hs_prefix):
    policy = _duty_policy({"hs_prefix": hs_prefix, "rate": "0.10"})
    result = _calculate(_product(), [policy])
    assert (result.status, result.reason, result.tax_items) == (
        CalculationStatus.MANUAL_REVIEW, "INVALID_RULE_HS_PREFIX_FORMAT", ()
    )


@pytest.mark.parametrize("missing_metadata", [
    {"source_url": None},
    {"version": None},
    {"source_url": " "},
    {"version": " "},
])
def test_applicable_rule_requires_source_and_version(missing_metadata):
    policy = _duty_policy({"hs_prefix": "420292", "rate": "0.10"})
    result = _calculate(_product(), [policy.model_copy(update=missing_metadata)])
    assert (result.status, result.reason, result.tax_items) == (
        CalculationStatus.MANUAL_REVIEW, "MISSING_RULE_EVIDENCE", ()
    )


def test_vat_outside_value_threshold_leaves_other_tax_items_computable():
    product = _product(
        market="EU", eu_member_state="DE", currency="EUR",
        taxable_value={"amount": "100.00", "currency": "EUR"},
    )
    policies = _policies("eu")
    rules = policies[1].rules
    rules[0] = rules[0].model_copy(update={"min_value": Decimal("100.01"), "value_currency": "EUR"})
    result = _calculate(product, policies, import_vat_recoverable=False)
    assert result.status == CalculationStatus.COMPUTED
    assert [(item.fee_type, item.amount.amount) for item in result.tax_items] == [
        (FeeType.FIXED_PARCEL_FEE, Decimal("2.00")),
        (FeeType.AD_VALOREM_DUTY, Decimal("10.00")),
    ]


@pytest.mark.parametrize("unrelated_scope", [
    {"origin": "VN"},
    {"hs_prefix": "850440"},
    {"origin": "VN", "hs_prefix": "850440"},
])
def test_unrelated_foreign_member_vat_does_not_require_vat_configuration(unrelated_scope):
    product = _product(
        market="EU", eu_member_state="DE", currency="EUR",
        taxable_value={"amount": "100.00", "currency": "EUR"},
    )
    policies = _policies("eu")
    french_vat = policies[1].rules[1]
    policies[1].rules = [french_vat.model_copy(update=unrelated_scope)]
    result = _calculate(product, policies, import_vat_recoverable=False)
    assert result.status == CalculationStatus.COMPUTED
    assert [(item.fee_type, item.amount.amount) for item in result.tax_items] == [
        (FeeType.FIXED_PARCEL_FEE, Decimal("2.00")),
        (FeeType.AD_VALOREM_DUTY, Decimal("10.00")),
    ]


def test_unrelated_destination_vat_does_not_fill_a_gap_in_relevant_vat_configuration():
    product = _product(
        market="EU", eu_member_state="DE", currency="EUR",
        taxable_value={"amount": "100.00", "currency": "EUR"},
    )
    policies = _policies("eu")
    german_vat, french_vat = policies[1].rules
    policies[1].rules = [german_vat.model_copy(update={"origin": "VN"}), french_vat]
    result = _calculate(product, policies, import_vat_recoverable=False)
    assert (result.status, result.reason, result.tax_items) == (
        CalculationStatus.MANUAL_REVIEW, "MISSING_MEMBER_VAT_RULE", ()
    )


@pytest.mark.parametrize("rate", [
    Decimal("-0.01"), Decimal("NaN"), Decimal("Infinity"), Decimal("0.1234567"),
    Decimal("1000000"),
])
def test_tariff_calculation_validates_hypothetical_rate_at_engine_boundary(rate):
    product = _product()
    match = tariff_engine.match_tariff_rules(product, [_duty_policy({"rate": "0.10"})], AS_OF)

    result = tariff_engine.calculate_tax_items(product, match, product, hypothetical_duty_rate=rate)

    assert result.status == CalculationStatus.NOT_COMPUTABLE
    assert result.reason == "INVALID_HYPOTHETICAL_DUTY_RATE"
    assert result.tax_items == ()


def test_longer_hs_rule_that_blocks_determination_is_retained_separately():
    policy = _duty_policy({"hs_prefix": "4202921234", "rate": "0.25"})
    product = _product(hs_code_candidate="420292")
    result = _calculate(product, [policy])

    assert result.reason == "INSUFFICIENT_HS_DETAIL"
    assert result.tax_items == result.matched_rules == result.conflicting_rules == ()
    blocker, = result.blocking_rules
    assert blocker.rule.hs_prefix == "4202921234"
    assert blocker.policy.version == "1"


@pytest.mark.parametrize("mode", ["platform_warehouse", "overseas_warehouse", "nonsense"])
def test_legacy_fulfillment_cannot_produce_taxes(mode):
    product = _product().model_copy(update={"fulfillment_mode": mode})
    result = _calculate(product, _policies("us"))
    assert result.status == CalculationStatus.NOT_COMPUTABLE
    assert result.reason == "UNSUPPORTED_FULFILLMENT_MODE"
    assert not result.tax_items


def test_negative_legacy_fixed_fee_requires_review():
    policy = _policies("us")[0]
    policy.rules[0] = policy.rules[0].model_copy(update={"fixed_amount": Money(amount="-100", currency="USD")})
    result = _calculate(_product(), [policy])
    assert result.status == CalculationStatus.MANUAL_REVIEW
    assert result.reason == "INVALID_FIXED_AMOUNT"
    assert not result.tax_items
    assert result.blocking_rules[0].rule == policy.rules[0]
