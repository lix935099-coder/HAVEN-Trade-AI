"""Validated inputs for trade calculations and tariff policies."""

import re
from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, StringConstraints, model_validator

from .enums import FeeType, MarketCode, PolicyStatus, VatBaseComponent
from .iso_codes import COUNTRY_CODES
from .money import CurrencyCode, NonNegativeMoney, NonNegativeMoneyAmount


DIRECT_FULFILLMENT = "direct"
UNSUPPORTED_FULFILLMENT_MODE = "UNSUPPORTED_FULFILLMENT_MODE"


def require_assigned_country(code: str) -> str:
    if code not in COUNTRY_CODES:
        raise ValueError("must be an assigned ISO 3166-1 alpha-2 code")
    return code


CountryCode = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_upper=True),
    Field(pattern=r"^[A-Za-z]{2}$"),
    AfterValidator(require_assigned_country),
]
RequiredText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
NonNegativeDecimal = Annotated[Decimal, Field(ge=Decimal("0"))]
Fraction = Annotated[Decimal, Field(ge=Decimal("0"), le=Decimal("1"))]

EU_MEMBER_STATES = frozenset(
    "AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE".split()
)


def normalize_hs_code(code: str) -> str:
    if re.fullmatch(r"[0-9]+(?:[ .-][0-9]+)*", code):
        return re.sub(r"[ .-]", "", code)
    return code


HSCode = Annotated[str, AfterValidator(normalize_hs_code)]


class CustomsValue(NonNegativeMoney):
    pass


class CalculationContext(BaseModel):
    market: MarketCode
    eu_member_state: CountryCode | None = None
    import_vat_recoverable: bool | None = None

    @model_validator(mode="after")
    def require_eu_member_state(self):
        if self.market == MarketCode.EU and self.eu_member_state not in EU_MEMBER_STATES:
            raise ValueError("eu_member_state must be an EU member-state code for market EU")
        return self


def reject_sku_controls(sku: str) -> str:
    if re.search(r"[\x00-\x1f\x7f-\x9f]", sku):
        raise ValueError("SKU must not contain control characters")
    return sku


def require_direct_fulfillment(mode: str) -> str:
    if mode != DIRECT_FULFILLMENT:
        raise ValueError("fulfillment_mode must be 'direct'")
    return mode


class ProductCostProfile(CalculationContext):
    sku: Annotated[RequiredText, AfterValidator(reject_sku_controls)]
    description: str
    hs_code_candidate: HSCode | None = None
    origin: CountryCode
    currency: CurrencyCode
    sale_price: NonNegativeMoneyAmount | None = None
    taxable_value: CustomsValue | None = None
    purchase_cost: NonNegativeMoneyAmount
    packaging: NonNegativeMoneyAmount
    first_mile: NonNegativeMoneyAmount
    last_mile: NonNegativeMoneyAmount
    platform_fee_rate: Fraction
    ad_fee_rate: Fraction
    return_loss_rate: Fraction
    fulfillment_mode: Annotated[RequiredText, AfterValidator(require_direct_fulfillment)]
    target_contribution_margin: Fraction


class TariffRule(BaseModel):
    fee_type: FeeType
    origin: CountryCode | None = None
    hs_prefix: HSCode | None = None
    rate: NonNegativeDecimal | None = None
    fixed_amount: NonNegativeMoney | None = None
    min_value: NonNegativeDecimal | None = None
    max_value: NonNegativeDecimal | None = None
    value_currency: CurrencyCode | None = None
    eu_member_state: CountryCode | None = None
    vat_base: frozenset[VatBaseComponent] | None = None

    @model_validator(mode="after")
    def validate_rule(self):
        if self.fee_type == FeeType.FIXED_PARCEL_FEE and self.fixed_amount is None:
            raise ValueError("fixed_amount is required for a fixed parcel fee")
        if (
            self.min_value is not None
            and self.max_value is not None
            and self.max_value < self.min_value
        ):
            raise ValueError("max_value must be on or above min_value")
        return self


class TariffPolicy(BaseModel):
    policy_id: str
    market: MarketCode
    status: PolicyStatus
    effective_from: date
    effective_to: date | None = None
    version: str | None = None
    source_url: str | None = None
    rules: list[TariffRule]

    @model_validator(mode="after")
    def validate_effective_dates(self):
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("effective_to must be on or after effective_from")
        return self
