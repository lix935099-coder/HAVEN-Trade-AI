"""Additive coverage contract; no persistence schema or financial formula changes."""
from datetime import date
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .enums import CalculationStatus, FeeType, MarketCode
from .models import CountryCode, RequiredText, HSCode


class CoverageStatus(str, Enum):
    APPLICABLE_CONFIRMED = 'APPLICABLE_CONFIRMED'
    NOT_APPLICABLE_CONFIRMED = 'NOT_APPLICABLE_CONFIRMED'
    COVERAGE_UNKNOWN = 'COVERAGE_UNKNOWN'
    CONFLICTING = 'CONFLICTING'
    PENDING_VERIFICATION = 'PENDING_VERIFICATION'


class CoverageAssertion(BaseModel):
    """Trusted server-side assertion, never accepted in a product API request."""
    model_config = ConfigDict(extra='forbid', frozen=True)

    assertion_id: RequiredText
    fee_type: FeeType
    market: MarketCode
    eu_member_state: CountryCode | None = None
    origin: CountryCode
    hs_prefix: HSCode
    fulfillment_mode: Literal['direct'] = 'direct'
    status: CoverageStatus
    policy_version: RequiredText
    basis: RequiredText
    source_url: RequiredText
    source_authority: RequiredText
    source_kind: Literal['simulated', 'curated', 'unspecified']
    effective_from: date
    effective_to: date | None = None

    @model_validator(mode='after')
    def validate_scope(self):
        if not self.hs_prefix.isascii() or not self.hs_prefix.isdigit() or len(self.hs_prefix) < 6:
            raise ValueError('coverage assertions require an explicit HS prefix of at least six digits')
        if self.market == MarketCode.EU and self.eu_member_state is None:
            raise ValueError('EU coverage assertions require a member state')
        if self.market == MarketCode.US and self.eu_member_state is not None:
            raise ValueError('US coverage assertions cannot name an EU member state')
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError('coverage assertion has an invalid effective interval')
        if not self.source_url.startswith(('https://', 'http://')):
            raise ValueError('coverage assertions require an HTTP(S) evidence URL')
        return self


class CoverageDecision(BaseModel):
    fee_type: FeeType
    market: MarketCode
    eu_member_state: str | None
    origin: str | None
    hs_code: str | None
    as_of: date
    status: CoverageStatus
    basis: str
    review_reasons: list[str] = Field(default_factory=list)
    # Each reference freezes its policy version, source and effective interval.
    evidence: list[dict[str, Any]] = Field(default_factory=list)


class CoverageResult(BaseModel):
    version: str = 'haven.coverage.v1'
    checklist_id: str
    status: CalculationStatus
    complete: bool
    entries: list[CoverageDecision]
    blocking_reasons: list[str]
    rule_audit: list[dict[str, Any]]
    assertion_audit: list[dict[str, Any]]
    scope_notes: list[str]
