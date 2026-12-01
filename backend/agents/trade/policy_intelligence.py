"""Extract unverified policy candidates through Ark's web search."""

import json
from decimal import Decimal, DecimalException
from typing import Annotated, Protocol

from pydantic import (
    BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter, ValidationError, field_validator,
    model_validator,
)

from ...domain.trade import FeeType, TariffPolicy, TariffRule
from ...domain.trade.models import RequiredText
from ...domain.trade.money import NonNegativeMoney
from ...schemas.v3.trade import ScenarioRequest

POLICY_INTELLIGENCE = "policy_intelligence"
_source_url = TypeAdapter(HttpUrl)


class PolicyEvidenceProvider(Protocol):
    def create_response_full(self, messages: list[dict[str, str]], *, use_websearch: bool) -> dict: ...


class CandidateMoney(NonNegativeMoney):
    model_config = ConfigDict(extra="forbid")


class CandidateRule(TariffRule):
    model_config = ConfigDict(extra="forbid")

    fixed_amount: CandidateMoney | None = None

    @model_validator(mode="after")
    def require_calculation_fields(self):
        if self.fee_type != FeeType.FIXED_PARCEL_FEE and self.rate is None:
            raise ValueError("rate is required for a percentage-based fee")
        if (self.min_value is not None or self.max_value is not None) and self.value_currency is None:
            raise ValueError("value_currency is required for a value threshold")
        if self.hs_prefix is not None and not (
            self.hs_prefix.isascii() and self.hs_prefix.isdecimal()
        ):
            raise ValueError("hs_prefix must contain only HS digits")
        return self


class PolicyCandidate(TariffPolicy):
    model_config = ConfigDict(extra="forbid")

    policy_id: RequiredText
    version: RequiredText
    source_url: HttpUrl
    source_authority: RequiredText | None = None
    rules: Annotated[list[CandidateRule], Field(min_length=1)]

    @field_validator("policy_id", "version", "source_authority")
    @classmethod
    def require_snapshot_text(cls, value: str | None) -> str | None:
        if value is not None and "\x00" in value:
            raise ValueError("policy text must not contain NUL")
        return value

    @model_validator(mode="after")
    def require_public_source(self):
        if self.source_url.username is not None or self.source_url.password is not None:
            raise ValueError("source URL must not contain credentials")
        return self


class EvidenceFinding(BaseModel):
    code: str
    policy_id: str | None = None
    version: str | None = None
    candidate_index: int | None = None


class PolicyExtraction(BaseModel):
    candidates: list[PolicyCandidate] = Field(default_factory=list)
    sources: list[HttpUrl] = Field(default_factory=list)
    findings: list[EvidenceFinding] = Field(default_factory=list)
    failed: bool = False


def _search_sources(raw: object) -> list[HttpUrl]:
    sources = {}
    if not isinstance(raw, list):
        return []
    for value in raw:
        try:
            url = _source_url.validate_python(value)
        except ValidationError:
            continue
        if url.username is None and url.password is None:
            sources[url] = None
    return list(sources)


class PolicyIntelligenceAgent:
    def __init__(self, ark_client: PolicyEvidenceProvider | None = None):
        self._ark_client = ark_client

    def extract(self, request: ScenarioRequest) -> PolicyExtraction:
        product = request.product
        scope = {
            "market": product.market.value,
            "eu_member_state": product.eu_member_state,
            "origin": product.origin,
            "hs_code_candidate": product.hs_code_candidate,
            "baseline_as_of": request.baseline_as_of.isoformat(),
            "scenario_as_of": request.scenario_as_of.isoformat(),
        }
        messages = [
            {
                "role": "system",
                "content": (
                    "Search for published tariff documents covering the requested scope. "
                    "Return only a JSON object with a candidates array conforming to the schema. "
                    "Return an empty array when no policy can be extracted. Use source URLs "
                    "from the search. Preserve legal dates and use decimal strings for rates "
                    "and fees. Do not calculate tax, profit, or pricing. Candidate schema: "
                    + json.dumps(PolicyCandidate.model_json_schema())
                ),
            },
            {"role": "user", "content": json.dumps(scope)},
        ]
        try:
            client = self._ark_client
            if client is None:
                from ...core.ark_client import get_ark_client

                client = get_ark_client()
            response = client.create_response_full(messages, use_websearch=True)
        except Exception:
            return PolicyExtraction(
                findings=[EvidenceFinding(code="POLICY_PROVIDER_UNAVAILABLE")], failed=True,
            )

        if not isinstance(response, dict):
            response = {}
        sources = _search_sources(response.get("retrieved_sources"))
        try:
            payload = json.loads(response.get("output", ""), parse_float=Decimal)
        except (TypeError, ValueError, DecimalException, RecursionError):
            payload = None
        if not isinstance(payload, dict) or not isinstance(payload.get("candidates"), list):
            return PolicyExtraction(
                sources=sources, findings=[EvidenceFinding(code="INVALID_POLICY_RESPONSE")],
                failed=True,
            )

        extraction = PolicyExtraction(sources=sources, failed=not sources)
        if not sources:
            extraction.findings.append(EvidenceFinding(code="POLICY_SEARCH_SOURCES_UNAVAILABLE"))
        if payload.keys() - {"candidates"}:
            extraction.findings.append(EvidenceFinding(code="UNSUPPORTED_MODEL_FIELDS"))
        for index, raw_candidate in enumerate(payload["candidates"]):
            try:
                candidate = PolicyCandidate.model_validate(raw_candidate)
            except (ValidationError, DecimalException):
                extraction.findings.append(EvidenceFinding(
                    code="INVALID_POLICY_CANDIDATE", candidate_index=index,
                ))
            else:
                extraction.candidates.append(candidate)
        return extraction
