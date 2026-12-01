from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.domain.trade import (
    CalculationContext,
    CalculationStatus,
    Money,
    PassThroughMode,
    ProductCostProfile,
    TariffPolicy,
    TariffRule,
)


@pytest.fixture
def profile_data():
    return {
        "sku": "SKU-1",
        "description": "Cotton tote",
        "hs_code_candidate": "4202.92-31",
        "origin": "CN",
        "market": "US",
        "currency": " usd ",
        "sale_price": Decimal("10.005"),
        "purchase_cost": Decimal("2.00"),
        "packaging": Decimal("0.10"),
        "first_mile": Decimal("0.25"),
        "last_mile": Decimal("1.00"),
        "platform_fee_rate": Decimal("0.10"),
        "ad_fee_rate": Decimal("0.05"),
        "return_loss_rate": Decimal("0.02"),
        "fulfillment_mode": "direct",
        "target_contribution_margin": Decimal("0.20"),
    }


def test_money_rounds_half_up_to_cents():
    money = Money(amount=Decimal("1.005"), currency="USD")
    assert money.amount == Decimal("1.01")
    assert money.amount.as_tuple().exponent == -2


def test_money_normalizes_currency_code():
    assert Money(amount=Decimal("1"), currency=" usd ").currency == "USD"


@pytest.mark.parametrize("currency", ["US", "US1"])
def test_money_rejects_malformed_currency_code(currency):
    with pytest.raises(ValidationError, match="currency"):
        Money(amount=Decimal("1"), currency=currency)


@pytest.mark.parametrize("field", ["purchase_cost", "packaging", "first_mile", "last_mile"])
def test_profile_rejects_negative_cost_before_rounding(profile_data, field):
    profile_data[field] = Decimal("-0.001")
    with pytest.raises(ValidationError, match=field):
        ProductCostProfile(**profile_data)


def test_profile_normalizes_hs_code(profile_data):
    assert ProductCostProfile(**profile_data).hs_code_candidate == "42029231"


def test_profile_preserves_malformed_hs_code_for_tariff_review(profile_data):
    profile_data["hs_code_candidate"] = "n/a"
    assert ProductCostProfile(**profile_data).hs_code_candidate == "n/a"


def test_profile_normalizes_currency_and_keeps_monetary_fields_decimal(profile_data):
    profile = ProductCostProfile(**profile_data)
    assert profile.currency == "USD"
    assert isinstance(profile.sale_price, Decimal)
    assert profile.sale_price == Decimal("10.01")
    assert isinstance(profile.platform_fee_rate, Decimal)


@pytest.mark.parametrize("member_state", [None, "", "US"])
def test_eu_context_requires_member_state_code(member_state):
    with pytest.raises(ValidationError, match="eu_member_state"):
        CalculationContext(market="EU", eu_member_state=member_state)


def test_eu_context_normalizes_member_state_code():
    assert CalculationContext(market="EU", eu_member_state=" de ").eu_member_state == "DE"


def test_us_context_allows_missing_member_state_code():
    assert CalculationContext(market="US").eu_member_state is None


def test_eu_profile_requires_member_state_code(profile_data):
    profile_data["market"] = "EU"
    with pytest.raises(ValidationError, match="eu_member_state"):
        ProductCostProfile(**profile_data)


def test_policy_preserves_decimal_rule_rate():
    policy = TariffPolicy(
        policy_id="test-policy",
        market="US",
        status="EFFECTIVE",
        effective_from=date(2026, 11, 16),
        rules=[TariffRule(fee_type="AD_VALOREM_DUTY", rate=Decimal("0.12345"))],
    )
    assert policy.rules[0].rate == Decimal("0.12345")
    assert isinstance(policy.rules[0].rate, Decimal)


def test_public_status_and_pass_through_codes():
    assert CalculationStatus("MANUAL_REVIEW") is CalculationStatus.MANUAL_REVIEW
    assert PassThroughMode("PARTIAL") is PassThroughMode.PARTIAL

@pytest.mark.parametrize("field", ["sku", "fulfillment_mode"])
def test_profile_rejects_blank_required_identifier(profile_data, field):
    profile_data[field] = "   "
    with pytest.raises(ValidationError, match=field):
        ProductCostProfile(**profile_data)


def test_profile_trims_required_identifiers(profile_data):
    profile_data.update(sku=" SKU-1 ", fulfillment_mode=" direct ")
    profile = ProductCostProfile(**profile_data)
    assert profile.sku == "SKU-1"
    assert profile.fulfillment_mode == "direct"


def test_money_rejects_unassigned_currency_code():
    with pytest.raises(ValidationError, match="currency"):
        Money(amount=Decimal("1"), currency="ZZZ")


def test_profile_rejects_unassigned_origin_code(profile_data):
    profile_data["origin"] = "ZZ"
    with pytest.raises(ValidationError, match="origin"):
        ProductCostProfile(**profile_data)


def test_fixed_parcel_fee_requires_amount():
    with pytest.raises(ValidationError, match="fixed_amount"):
        TariffRule(fee_type="FIXED_PARCEL_FEE")


def test_fixed_parcel_fee_accepts_zero_amount():
    rule = TariffRule(
        fee_type="FIXED_PARCEL_FEE",
        fixed_amount=Money(amount=Decimal("0"), currency="EUR"),
    )
    assert rule.fixed_amount.amount == Decimal("0")


@pytest.mark.parametrize("maximum", [Decimal("5"), Decimal("9.999")])
def test_tariff_rule_rejects_reversed_value_interval(maximum):
    with pytest.raises(ValidationError, match="max_value"):
        TariffRule(
            fee_type="AD_VALOREM_DUTY",
            min_value=Decimal("10"),
            max_value=maximum,
        )


def test_tariff_policy_rejects_reversed_effective_dates():
    with pytest.raises(ValidationError, match="effective_to"):
        TariffPolicy(
            policy_id="test-policy",
            market="US",
            status="EFFECTIVE",
            effective_from=date(2026, 11, 16),
            effective_to=date(2026, 11, 15),
            rules=[],
        )


@pytest.mark.parametrize("mode", ["platform_warehouse", "overseas_warehouse", "nonsense"])
def test_profile_rejects_unsupported_fulfillment(profile_data, mode):
    with pytest.raises(ValidationError, match="direct"):
        ProductCostProfile(**{**profile_data, "fulfillment_mode": mode})


@pytest.mark.parametrize("amount", ["-100", "-0.001", "1e26"])
def test_fixed_fee_rejects_negative_or_out_of_range_amount(amount):
    with pytest.raises(ValidationError, match="fixed_amount"):
        TariffRule(fee_type="FIXED_PARCEL_FEE", fixed_amount={"amount": amount, "currency": "USD"})


def test_zero_fixed_fee_is_valid():
    rule = TariffRule(fee_type="FIXED_PARCEL_FEE", fixed_amount={"amount": "0", "currency": "USD"})
    assert rule.fixed_amount.amount == Decimal("0.00")


def test_profile_rejects_rounding_across_money_limit(profile_data):
    with pytest.raises(ValidationError, match="purchase_cost"):
        ProductCostProfile(**{**profile_data, "purchase_cost": "9999999999.995"})
