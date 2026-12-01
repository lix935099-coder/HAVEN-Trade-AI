"""Codes shared by trade inputs and calculation results."""

from enum import Enum


class MarketCode(str, Enum):
    US = "US"
    EU = "EU"


class PolicyStatus(str, Enum):
    EFFECTIVE = "EFFECTIVE"
    ANNOUNCED = "ANNOUNCED"
    DRAFT = "DRAFT"
    RISK_SIGNAL = "RISK_SIGNAL"
    EXPIRED = "EXPIRED"


class FeeType(str, Enum):
    AD_VALOREM_DUTY = "AD_VALOREM_DUTY"
    FIXED_PARCEL_FEE = "FIXED_PARCEL_FEE"
    IMPORT_VAT = "IMPORT_VAT"
    SALES_TAX = "SALES_TAX"
    PLATFORM_COLLECTED_TAX = "PLATFORM_COLLECTED_TAX"


class VatBaseComponent(str, Enum):
    CUSTOMS_VALUE = "CUSTOMS_VALUE"
    AD_VALOREM_DUTY = "AD_VALOREM_DUTY"
    FIXED_PARCEL_FEE = "FIXED_PARCEL_FEE"


class CalculationStatus(str, Enum):
    COMPUTED = "COMPUTED"
    MANUAL_REVIEW = "MANUAL_REVIEW"
    NOT_COMPUTABLE = "NOT_COMPUTABLE"


class PassThroughMode(str, Enum):
    FULL = "FULL"
    PARTIAL = "PARTIAL"
    ABSORB = "ABSORB"
