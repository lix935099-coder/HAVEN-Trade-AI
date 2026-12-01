from decimal import Decimal

import pytest

from backend.domain.trade import CalculationStatus, FeeType, Money, ProductCostProfile
from backend.services.profit_engine import (
    TaxItem,
    calculate_break_even_price,
    calculate_contribution_profit,
    calculate_target_price,
)


@pytest.fixture
def profile():
    return ProductCostProfile(
        market="US",
        sku="H1",
        description="Storage box",
        origin="CN",
        currency="USD",
        sale_price="20",
        purchase_cost="5",
        packaging="0.50",
        first_mile="1",
        last_mile="1.50",
        platform_fee_rate="0.10",
        ad_fee_rate="0.05",
        return_loss_rate="0.02",
        fulfillment_mode="direct",
        target_contribution_margin="0.25",
    )


def usd(amount):
    return Money(amount=amount, currency="USD")


def test_itemizes_unit_contribution(profile):
    tax = TaxItem(FeeType.FIXED_PARCEL_FEE, usd("3"))

    result = calculate_contribution_profit(profile, [tax])

    assert result.status == CalculationStatus.COMPUTED
    assert result.revenue == usd("20")
    assert result.controllable_costs == {
        "purchase_cost": usd("5"),
        "packaging": usd("0.50"),
        "first_mile": usd("1"),
        "last_mile": usd("1.50"),
        "platform_fee": usd("2"),
        "advertising_fee": usd("1"),
        "return_loss": usd("0.40"),
    }
    assert result.tax_items == (tax,)
    assert result.total_variable_cost == usd("14.40")
    assert result.contribution_profit == usd("5.60")
    assert result.contribution_margin == Decimal("0.28")
    assert result.break_even_price == usd("13.24")
    assert result.target_price == usd("18.98")
    assert result.assumptions


def test_target_price_accounts_for_fees_on_tax_pass_through(profile):
    tax = TaxItem(FeeType.FIXED_PARCEL_FEE, usd("2.50"))

    base = calculate_target_price(profile, [], Decimal("0.25"))
    with_tax = calculate_target_price(profile, [tax], Decimal("0.25"))

    assert base == usd("13.80")
    assert with_tax == usd("18.11")
    assert with_tax.amount - base.amount > Decimal("2.50")
    assert calculate_break_even_price(profile, [tax]) == usd("12.64")


@pytest.mark.parametrize(
    ("sale_price", "tax_items", "reason"),
    [
        (None, [], "sale_price"),
        ("0", [], "sale_price"),
        ("20", [TaxItem(FeeType.FIXED_PARCEL_FEE, Money(amount="3", currency="EUR"))], "currency"),
        ("20", [TaxItem(FeeType.AD_VALOREM_DUTY, None)], "taxable_value"),
        ("20", [TaxItem(FeeType.AD_VALOREM_DUTY, usd("3"))], "taxable_value"),
    ],
)
def test_invalid_inputs_return_explicit_status(profile, sale_price, tax_items, reason):
    profile = profile.model_copy(update={"sale_price": None if sale_price is None else Decimal(sale_price)})
    result = calculate_contribution_profit(profile, tax_items)

    assert result.status == CalculationStatus.NOT_COMPUTABLE
    assert result.reason == reason
    assert result.contribution_profit is None
    assert result.target_price is None
    with pytest.raises(ValueError, match=reason):
        calculate_break_even_price(profile, tax_items)


def test_impossible_target_does_not_hide_current_contribution(profile):
    profile = profile.model_copy(update={"target_contribution_margin": Decimal("0.83")})
    result = calculate_contribution_profit(profile, [])

    assert result.status == CalculationStatus.COMPUTED
    assert result.contribution_profit == usd("8.60")
    assert result.target_price is None
    assert result.target_price_reason == "unattainable_margin"
    with pytest.raises(ValueError, match="unattainable_margin"):
        calculate_target_price(profile, [], Decimal("0.83"))



def test_projected_break_even_covers_rounded_fees(profile):
    profile = profile.model_copy(
        update={
            "packaging": Decimal(0),
            "first_mile": Decimal(0),
            "last_mile": Decimal(0),
            "ad_fee_rate": Decimal("0.10"),
            "return_loss_rate": Decimal("0.10"),
        }
    )

    price = calculate_break_even_price(profile, [])
    result = calculate_contribution_profit(
        profile.model_copy(update={"sale_price": price.amount}), []
    )

    assert result.contribution_profit.amount >= 0


def test_projected_target_achieves_unrounded_margin(profile):
    tax_items = [TaxItem(FeeType.FIXED_PARCEL_FEE, usd("3"))]
    target = Decimal("0.25")
    price = calculate_target_price(profile, tax_items, target)
    result = calculate_contribution_profit(
        profile.model_copy(update={"sale_price": price.amount}), tax_items
    )

    assert result.contribution_profit.amount >= price.amount * target



@pytest.mark.parametrize(
    ("fixed_cost", "rates", "target", "expected"),
    [
        ("5.00", ("0.10", "0.10", "0.10"), "0", "7.13"),
        ("0.01", ("0.0005", "0", "0"), "0.9985", "6.67"),
    ],
)
def test_projected_price_is_smallest_feasible_cent(profile, fixed_cost, rates, target, expected):
    profile = profile.model_copy(
        update={
            "purchase_cost": Decimal(fixed_cost),
            "packaging": Decimal(0),
            "first_mile": Decimal(0),
            "last_mile": Decimal(0),
            "platform_fee_rate": Decimal(rates[0]),
            "ad_fee_rate": Decimal(rates[1]),
            "return_loss_rate": Decimal(rates[2]),
        }
    )
    target = Decimal(target)
    price = calculate_target_price(profile, [], target)

    assert price == usd(expected)
    for candidate, feasible in [(price.amount, True), (price.amount - Decimal("0.01"), False)]:
        result = calculate_contribution_profit(
            profile.model_copy(update={"sale_price": candidate}), []
        )
        assert (result.contribution_profit.amount >= candidate * target) is feasible



def test_oversized_rounding_interval_keeps_profit_without_a_price(profile):
    profile = profile.model_copy(
        update={
            "purchase_cost": Decimal("0.01"),
            "packaging": Decimal(0),
            "first_mile": Decimal(0),
            "last_mile": Decimal(0),
            "platform_fee_rate": Decimal("0.5"),
            "ad_fee_rate": Decimal("0.49999999"),
            "return_loss_rate": Decimal(0),
            "target_contribution_margin": Decimal(0),
        }
    )

    with pytest.raises(ValueError, match="^price_search_budget_exceeded$"):
        calculate_break_even_price(profile, [])

    result = calculate_contribution_profit(profile, [])
    assert result.status == CalculationStatus.COMPUTED
    assert result.contribution_profit == usd("-0.01")
    assert result.break_even_price is None
    assert result.target_price is None
    assert result.break_even_price_reason == "price_search_budget_exceeded"
    assert result.target_price_reason == "price_search_budget_exceeded"


@pytest.mark.parametrize(("patch", "reason"), [
    ({"fulfillment_mode": "overseas_warehouse"}, "UNSUPPORTED_FULFILLMENT_MODE"),
    ({"purchase_cost": Decimal("1e26")}, "DECIMAL_ARITHMETIC_LIMIT"),
])
def test_invalid_legacy_profile_cannot_produce_profit(profile, patch, reason):
    result = calculate_contribution_profit(profile.model_copy(update=patch), [])
    assert result.status == CalculationStatus.NOT_COMPUTABLE
    assert result.reason == reason
    assert result.contribution_profit is None


def test_zero_fixed_cost_has_positive_minimum_price(profile):
    free = profile.model_copy(update={
        field: Decimal("0") for field in ("purchase_cost", "packaging", "first_mile", "last_mile")
    })
    assert calculate_break_even_price(free, []) == usd("0.01")
