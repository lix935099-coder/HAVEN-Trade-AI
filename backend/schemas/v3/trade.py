"""Requests and responses for the v3 trade decision endpoints."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...domain.trade import CalculationStatus, MarketCode, PassThroughMode, ProductCostProfile
from ...domain.trade.models import CountryCode
from ...services.policy_repository import PolicyVersion, ScenarioDates
from ...services.profit_engine import ProfitResult
from ...services.scenario_engine import (
    DecisionAction, PricingConstraints, ScenarioAdjustments, ScenarioComparison,
)
from ...services.tariff_engine import TaxCalculationResult


class USProduct(ProductCostProfile):
    model_config = ConfigDict(extra="forbid")

    market: Literal[MarketCode.US]
    eu_member_state: None = None
    import_vat_recoverable: None = None


class EUProduct(ProductCostProfile):
    model_config = ConfigDict(extra="forbid")

    market: Literal[MarketCode.EU]
    eu_member_state: CountryCode


TradeProduct = Annotated[USProduct | EUProduct, Field(discriminator="market")]


class CalculationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product: TradeProduct
    as_of: date
    include_announced: bool = False


class ScenarioRequest(ScenarioDates):
    model_config = ConfigDict(extra="forbid")

    product: TradeProduct
    baseline_monthly_volume: Annotated[Decimal, Field(gt=0)] | None = None
    modes: Annotated[tuple[PassThroughMode, ...], Field(min_length=1)] = tuple(PassThroughMode)
    constraints: PricingConstraints
    adjustments: ScenarioAdjustments = Field(default_factory=ScenarioAdjustments)

    @model_validator(mode="after")
    def require_distinct_modes(self):
        if len(self.modes) != len(set(self.modes)):
            raise ValueError("modes must be distinct")
        return self


class DecisionResponse(BaseModel):
    snapshot_id: UUID
    status: CalculationStatus
    matched_policies: list[PolicyVersion]
    assumptions: list[str]
    review_reasons: list[str]
    evidence_pack: dict[str, Any] = Field(default_factory=dict)


class CalculationResponse(DecisionResponse):
    as_of: date
    tax: TaxCalculationResult
    profit: ProfitResult | None


class ScenarioResponse(DecisionResponse):
    comparison: ScenarioComparison
    actions: list[DecisionAction]


class PoliciesResponse(BaseModel):
    market: MarketCode
    as_of: date
    include_announced: bool
    policies: list[PolicyVersion]


class ImportFieldError(BaseModel):
    field: str | None = None
    message: str


class ImportRowError(BaseModel):
    row: int
    sku: str | None = None
    errors: list[ImportFieldError]


class ImportedProduct(BaseModel):
    row: int
    product: TradeProduct
    status: Literal["READY", "NEEDS_INPUT"]
    issues: list[ImportFieldError] = Field(default_factory=list)


class ImportResponse(BaseModel):
    imported: int
    errors: list[ImportRowError]
    products: list[ImportedProduct] = Field(default_factory=list)
