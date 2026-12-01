"""Canonical product identity and validation do not require a database."""
import pytest

from backend.services.product_store import StoreValidationError, normalize_profile


def profile(sku="SKU-1", **changes):
    return dict(sku=sku, description="Cable", market="US", origin="CN", currency="USD",
                sale_price="100", taxable_value={"amount": "50", "currency": "USD"},
                purchase_cost="20", packaging="2", first_mile="3", last_mile="4",
                platform_fee_rate="0.1", ad_fee_rate="0.05", return_loss_rate="0.02",
                fulfillment_mode="direct", target_contribution_margin="0.2", **changes)


def test_nfc_trim_case_and_decimal_canonicalization():
    first = profile("  Cafe\u0301  ")
    second = {**profile("Café"), "purchase_cost": "20.000"}
    assert normalize_profile(first) == normalize_profile(second)
    assert normalize_profile(profile("café"))["sku"] != normalize_profile(first)["sku"]


@pytest.mark.parametrize("changes", [
    {"purchase_cost": "-1"}, {"sku": "a\x00"}, {"unexpected": 1},
    {"market": "EU", "eu_member_state": None},
])
def test_invalid_profile_rejected(changes):
    with pytest.raises(StoreValidationError):
        normalize_profile({**profile(), **changes})
