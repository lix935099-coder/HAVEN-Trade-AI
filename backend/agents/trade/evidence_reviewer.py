"""Review extracted evidence against curated policies and calculation findings."""

from collections.abc import Sequence

from ...domain.trade import PolicyStatus
from ...schemas.v3.trade import ScenarioRequest
from ...services.policy_repository import PolicyVersion
from .policy_intelligence import EvidenceFinding, PolicyExtraction

EVIDENCE_REVIEWER = "evidence_reviewer"


def _normalize_authority(authority: str) -> str:
    return " ".join(authority.casefold().split())


class EvidenceReviewerAgent:
    def review(
        self,
        request: ScenarioRequest,
        extraction: PolicyExtraction,
        curated_policies: Sequence[PolicyVersion],
        review_reasons: Sequence[str],
    ) -> list[EvidenceFinding]:
        findings = [*extraction.findings, *(EvidenceFinding(code=reason) for reason in review_reasons)]
        curated = {(policy.policy_id, policy.version): policy for policy in curated_policies}
        for index, candidate in enumerate(extraction.candidates):
            key = (candidate.policy_id, candidate.version)
            known = curated.get(key)
            candidate_data = candidate.model_dump(exclude={"source_url", "source_authority"})
            matches_curated = known is not None and candidate_data == known.model_dump(
                exclude={"source_url", "source_authority", "freeze_date"},
            ) and str(candidate.source_url) == known.source_url

            codes = []
            if candidate.source_url not in extraction.sources:
                codes.append("UNSUPPORTED_POLICY_SOURCE")
            if not matches_curated or (
                known is not None and candidate.source_authority is not None
                and _normalize_authority(candidate.source_authority)
                != _normalize_authority(known.source_authority)
            ):
                codes.append("UNVERIFIED_POLICY_AUTHORITY")
            if known is not None and not matches_curated:
                codes.append("CANDIDATE_DIFFERS_FROM_CURATED_POLICY")
            if candidate.market != request.product.market:
                codes.append("CANDIDATE_MARKET_MISMATCH")
            elif not any(
                candidate.effective_from <= as_of
                and (candidate.effective_to is None or as_of <= candidate.effective_to)
                and (
                    candidate.status == PolicyStatus.EFFECTIVE
                    or (include_announced and candidate.status == PolicyStatus.ANNOUNCED)
                )
                for as_of, include_announced in (
                    (request.baseline_as_of, False),
                    (request.scenario_as_of, request.include_announced),
                )
            ):
                codes.append("POLICY_OUTSIDE_ANALYSIS_WINDOW")
            findings.extend(
                EvidenceFinding(code=code, policy_id=key[0], version=key[1], candidate_index=index)
                for code in codes
            )
        return findings
