"""Orchestrate a trade decision with curated rules and separately reviewed evidence."""

from collections.abc import Callable
from time import perf_counter
from typing import Literal
from uuid import uuid4

from ..agents.trade import EvidenceReviewerAgent, PolicyIntelligenceAgent
from ..agents.trade.evidence_reviewer import EVIDENCE_REVIEWER
from ..agents.trade.policy_intelligence import (
    POLICY_INTELLIGENCE,
    EvidenceFinding,
    PolicyCandidate,
    PolicyEvidenceProvider,
    PolicyExtraction,
)
from ..domain.trade import CalculationStatus
from ..schemas.v2.events import SSEEvent, SSEEventType
from ..schemas.v3.trade import ScenarioRequest, ScenarioResponse
from ..services.policy_repository import PolicyRepository, ScenarioDates
from ..services.scenario_engine import ScenarioContext, build_pricing_actions, simulate_scenarios
from .evidence_pack import build_trade_evidence_pack


class TradeDecisionResult(ScenarioResponse):
    evidence_status: Literal["reviewed", "review_required", "degraded"]
    candidates: list[PolicyCandidate]
    sources: list[str]
    evidence_findings: list[EvidenceFinding]
    explanation: str


class TradeDecisionGraph:
    def __init__(
        self,
        repository: PolicyRepository,
        *,
        ark_client: PolicyEvidenceProvider | None = None,
        stream_writer: Callable[[dict], None] | None = None,
    ):
        self._repository = repository
        self._intelligence = PolicyIntelligenceAgent(ark_client)
        self._reviewer = EvidenceReviewerAgent()
        self._stream_writer = stream_writer

    def _emit(self, event: SSEEventType, **fields) -> None:
        if self._stream_writer is not None:
            self._stream_writer(
                SSEEvent(event=event, **fields).model_dump(mode="json", exclude_none=True, by_alias=True)
            )

    def run(self, request: ScenarioRequest) -> TradeDecisionResult:
        self._emit(SSEEventType.ORCHESTRATOR_START)
        started = perf_counter()
        self._emit(SSEEventType.AGENT_START, agent=POLICY_INTELLIGENCE)
        search = {
            "tool": "policy_web_search",
            "agent": POLICY_INTELLIGENCE,
            "invocation_id": str(uuid4()),
        }
        self._emit(SSEEventType.TOOL_START, **search)
        extraction = self._intelligence.extract(request)
        if extraction.failed:
            error = extraction.findings[0].code
            self._emit(SSEEventType.TOOL_ERROR, **search, error=error)
            self._emit(SSEEventType.AGENT_ERROR, agent=POLICY_INTELLIGENCE, error=error)
        else:
            self._emit(SSEEventType.TOOL_END, **search, status="completed")
        self._emit(
            SSEEventType.AGENT_END, agent=POLICY_INTELLIGENCE,
            status="degraded" if extraction.failed else "completed",
            duration_ms=int((perf_counter() - started) * 1000),
        )

        try:
            result = self._calculate(request, extraction)
        except Exception:
            self._emit(SSEEventType.ERROR, error="TRADE_DECISION_FAILED")
            raise
        self._emit(
            SSEEventType.ORCHESTRATOR_END, status=result.status.value,
            final_report=result.explanation,
            extra={"snapshot_id": str(result.snapshot_id), "evidence_status": result.evidence_status},
        )
        return result

    def _calculate(self, request: ScenarioRequest, extraction: PolicyExtraction) -> TradeDecisionResult:
        product = request.product
        context = ScenarioContext(
            market=product.market,
            eu_member_state=product.eu_member_state,
            import_vat_recoverable=product.import_vat_recoverable,
            baseline_as_of=request.baseline_as_of,
            scenario_as_of=request.scenario_as_of,
            include_announced=request.include_announced,
            baseline_monthly_volume=request.baseline_monthly_volume,
            adjustments=request.adjustments,
        )
        baseline = self._repository.list_effective_policies(product.market, context.baseline_as_of)
        scenario = self._repository.list_effective_policies(
            product.market, context.scenario_as_of, context.include_announced,
        )
        policies = list({
            (policy.policy_id, policy.version): policy for policy in (*baseline, *scenario)
        }.values())
        calculation = {"tool": "simulate_scenarios", "invocation_id": str(uuid4())}
        self._emit(SSEEventType.TOOL_START, **calculation)
        try:
            comparison = simulate_scenarios(product, policies, request.modes, context)
        except Exception:
            self._emit(SSEEventType.TOOL_ERROR, **calculation, error="TRADE_CALCULATION_FAILED")
            raise
        self._emit(SSEEventType.TOOL_END, **calculation, status="completed")
        outcomes = (comparison.baseline, *comparison.scenarios)
        results = (*outcomes, comparison.target_margin)
        reasons = list(dict.fromkeys(result.reason for result in results if result.reason is not None))
        status = next(
            (result.status for result in outcomes if result.status != CalculationStatus.COMPUTED),
            CalculationStatus.COMPUTED,
        )
        conflict = "CONFLICTING_RULES" in reasons
        if conflict:
            status = CalculationStatus.MANUAL_REVIEW
        actions = [] if conflict else build_pricing_actions(comparison, request.constraints)
        matched = set(comparison.baseline_policy_versions) | set(comparison.scenario_policy_versions)

        started = perf_counter()
        self._emit(SSEEventType.AGENT_START, agent=EVIDENCE_REVIEWER)
        findings = self._reviewer.review(request, extraction, policies, reasons)
        evidence_status = "degraded" if extraction.failed else (
            "review_required" if findings else "reviewed"
        )
        self._emit(
            SSEEventType.AGENT_END, agent=EVIDENCE_REVIEWER, status="completed",
            duration_ms=int((perf_counter() - started) * 1000),
        )
        if conflict:
            explanation = "Conflicting curated tariff rules require manual review before pricing."
        elif status == CalculationStatus.COMPUTED:
            explanation = "The pricing comparison uses the curated policy versions and supplied costs."
            if context.adjustments.assumptions():
                explanation += " Scenario results include seller-supplied hypothetical inputs."
        else:
            explanation = "Review the listed calculation findings before making a pricing decision."
        if extraction.failed:
            explanation += " Policy discovery evidence is degraded."

        result = TradeDecisionResult(
            snapshot_id=uuid4(), status=status, comparison=comparison, actions=actions,
            matched_policies=[p for p in policies if (p.policy_id, p.version) in matched],
            assumptions=comparison.assumptions(),
            review_reasons=reasons, evidence_status=evidence_status,
            candidates=extraction.candidates, sources=[str(source) for source in extraction.sources],
            evidence_findings=findings, explanation=explanation,
        )
        result.evidence_pack = build_trade_evidence_pack(
            request=request, decision=result, policies=policies, provenance=self._repository.provenance,
        )
        self._repository.save_snapshot(
            result.snapshot_id, context.scenario_as_of, request.model_dump(mode="json"),
            policies, result.model_dump(mode="json"),
            scenario=ScenarioDates(
                baseline_as_of=context.baseline_as_of, scenario_as_of=context.scenario_as_of,
                include_announced=context.include_announced,
            ),
        )
        return result
