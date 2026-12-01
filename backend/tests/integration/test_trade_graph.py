"""Exercise the trade workflow with real engines and a stubbed evidence provider."""

import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.core import trade_graph
from backend.core.ark_client import ArkClientWrapper
from backend.core.trade_graph import TradeDecisionGraph
from backend.schemas.v3.trade import ScenarioRequest
from backend.services.policy_repository import InMemoryPolicyRepository


@pytest.fixture
def trade_request():
    return ScenarioRequest.model_validate({
        "product": {
            "sku": "BAG-1", "description": "Bag", "market": "US", "origin": "CN",
            "hs_code_candidate": "420292", "currency": "USD", "sale_price": "100",
            "taxable_value": {"amount": "50", "currency": "USD"}, "purchase_cost": "20",
            "packaging": "2", "first_mile": "3", "last_mile": "4",
            "platform_fee_rate": "0.10", "ad_fee_rate": "0.05", "return_loss_rate": "0.02",
            "fulfillment_mode": "direct", "target_contribution_margin": "0.20",
        },
        "baseline_as_of": "2026-11-16", "scenario_as_of": "2026-12-01",
        "include_announced": True, "constraints": {"max_price_increase": "0.10"},
    })


@pytest.fixture
def rows():
    path = Path(__file__).resolve().parents[1] / "fixtures" / "trade" / "policies_us.json"
    return [
        {**row, "source_authority": "fixture", "freeze_date": "2026-11-16"}
        for row in json.loads(path.read_text())
    ]


class EvidenceProvider:
    def __init__(self, output, sources=()):
        self.output = output
        self.sources = list(sources)

    def create_response_full(self, messages, *, use_websearch):
        assert use_websearch
        if isinstance(self.output, Exception):
            raise self.output
        return {"output": self.output, "sources": self.sources, "retrieved_sources": self.sources}


def test_validates_candidates_before_snapshot_without_overriding_curated_rules(
    trade_request, rows, monkeypatch,
):
    repository = InMemoryPolicyRepository(rows)
    source = "https://example.invalid/unverified"
    candidate = {
        **{k: v for k, v in rows[0].items() if k != "freeze_date"},
        "source_url": source,
        "rules": [{"fee_type": "AD_VALOREM_DUTY", "hs_prefix": "420292", "rate": "0.99"}],
    }
    invalid = {
        **candidate,
        "policy_id": "invalid",
        "rules": [{"fee_type": "FIXED_PARCEL_FEE"}],
    }
    output = json.dumps({
        "candidates": [candidate, invalid],
        "comparison": {"additional_tax_per_unit": "999999.00"},
        "explanation": "The contribution profit is 999999.00.",
    })
    calls = []
    simulate = trade_graph.simulate_scenarios

    def count(*args, **kwargs):
        calls.append(True)
        return simulate(*args, **kwargs)

    monkeypatch.setattr(trade_graph, "simulate_scenarios", count)
    result = TradeDecisionGraph(repository, ark_client=EvidenceProvider(output)).run(trade_request)

    assert len(calls) == 1
    assert result.comparison.baseline.profit.contribution_profit.amount == Decimal("45.50")
    assert result.comparison.additional_tax_per_unit.amount == Decimal("1.50")
    assert [candidate.policy_id for candidate in result.candidates] == ["us-test-effective"]
    assert {finding.code for finding in result.evidence_findings} >= {
        "INVALID_POLICY_CANDIDATE", "UNSUPPORTED_POLICY_SOURCE",
        "CANDIDATE_DIFFERS_FROM_CURATED_POLICY", "UNSUPPORTED_MODEL_FIELDS",
    }
    saved = repository.snapshots[str(result.snapshot_id)]
    assert saved["result"] == result.model_dump(mode="json")
    assert "999999" not in json.dumps(saved)
    assert [policy["source_url"] for policy in saved["policies"]] == [
        rows[0]["source_url"], rows[1]["source_url"],
    ]


@pytest.mark.parametrize("provider", [
    EvidenceProvider(RuntimeError("private credential diagnostic")),
    EvidenceProvider('{"candidates": []}'),
    EvidenceProvider("unparseable model output", ["https://example.invalid/retrieved"]),
])
def test_provider_failures_degrade_evidence_but_keep_curated_calculation(trade_request, rows, provider):
    events = []
    result = TradeDecisionGraph(
        InMemoryPolicyRepository(rows), ark_client=provider, stream_writer=events.append,
    ).run(trade_request)

    assert result.evidence_status == "degraded"
    assert result.status == "COMPUTED"
    assert result.comparison.additional_tax_per_unit.amount == Decimal("1.50")
    assert events[0]["event"] == "orchestrator_start"
    assert events[-1]["event"] == "orchestrator_end"
    kinds = {event["event"] for event in events}
    assert {"agent_start", "agent_error", "agent_end", "tool_start", "tool_error", "tool_end"} <= kinds
    assert "private credential diagnostic" not in json.dumps(events)


def test_curated_conflict_suppresses_numeric_recommendations(trade_request, rows):
    source = "https://example.invalid/retrieved"
    conflict = {
        **rows[1], "policy_id": "another-policy", "source_url": source,
        "rules": [{"fee_type": "AD_VALOREM_DUTY", "hs_prefix": "420292", "rate": "0.30"}],
    }
    repository = InMemoryPolicyRepository([*rows, conflict])
    events = []
    result = TradeDecisionGraph(
        repository, ark_client=EvidenceProvider('{"candidates": []}', [source]),
        stream_writer=events.append,
    ).run(trade_request)

    assert result.status == "MANUAL_REVIEW"
    assert result.evidence_status == "review_required"
    assert "CONFLICTING_RULES" in {finding.code for finding in result.evidence_findings}
    assert result.comparison.additional_tax_per_unit is None
    assert result.comparison.simple_full_pass_through_price is None
    assert result.comparison.target_margin.profit is None
    assert result.actions == []
    assert {policy.policy_id for policy in result.matched_policies} == {
        "us-test-effective", "us-test-announced", "another-policy",
    }
    assert events[-1]["status"] == "MANUAL_REVIEW"


def test_reviews_candidate_authority_and_effective_period(trade_request, rows):
    source = "https://example.invalid/retrieved"
    candidate = {
        **{k: v for k, v in rows[0].items() if k != "freeze_date"},
        "policy_id": "expired-lead",
        "source_url": source,
        "status": "EXPIRED",
        "effective_from": "2026-10-01",
        "effective_to": "2026-10-31",
    }
    payload = json.dumps({"candidates": [candidate]})
    result = TradeDecisionGraph(
        InMemoryPolicyRepository(rows), ark_client=EvidenceProvider(payload, [source]),
    ).run(trade_request)

    assert result.sources == [source]
    assert {finding.code for finding in result.evidence_findings} >= {
        "UNVERIFIED_POLICY_AUTHORITY", "POLICY_OUTSIDE_ANALYSIS_WINDOW",
    }
    assert result.status == "COMPUTED"


def test_factory_can_create_trade_agents_without_a_configured_provider(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from agents import factory
    from backend.agents.trade import EvidenceReviewerAgent, PolicyIntelligenceAgent

    def no_default_provider():
        pytest.fail("trade agent construction must not initialize the external provider")

    monkeypatch.setattr(factory, "get_ark_client", no_default_provider)
    assert isinstance(factory.create_agent("policy_intelligence"), PolicyIntelligenceAgent)
    assert isinstance(factory.create_agent("evidence_reviewer"), EvidenceReviewerAgent)
    assert "policy_intelligence" not in factory.get_worker_agents()


@pytest.mark.parametrize("patch", [
    {"policy_id": "bad\0id"},
    {"rules": [{
        "fee_type": "FIXED_PARCEL_FEE",
        "fixed_amount": {"amount": "1e1000000", "currency": "USD"},
    }]},
    {"rules": [{
        "fee_type": "FIXED_PARCEL_FEE",
        "fixed_amount": {"amount": "3.50", "currency": "USD", "unexpected": "field"},
    }]},
])
def test_rejects_candidates_that_cannot_be_safely_saved(trade_request, rows, patch):
    candidate = {**{k: v for k, v in rows[0].items() if k != "freeze_date"}, **patch}
    output = json.dumps({"candidates": [candidate]})
    repository = InMemoryPolicyRepository(rows)
    result = TradeDecisionGraph(
        repository, ark_client=EvidenceProvider(output, [rows[0]["source_url"]]),
    ).run(trade_request)

    assert result.status == "COMPUTED"
    assert result.candidates == []
    assert "INVALID_POLICY_CANDIDATE" in {finding.code for finding in result.evidence_findings}
    assert repository.snapshots[str(result.snapshot_id)]["result"]["candidates"] == []


def _ark_with_stream(*chunks):
    client = object.__new__(ArkClientWrapper)
    client._client = SimpleNamespace(
        responses=SimpleNamespace(create=lambda **kwargs: iter(chunks)),
    )
    return client


@pytest.mark.parametrize("source_event", ["text_only", "search", "citation", "output_item"])
def test_only_structured_provider_metadata_counts_as_retrieved(
    trade_request, rows, source_event,
):
    candidate = {key: value for key, value in rows[0].items() if key != "freeze_date"}
    url = candidate["source_url"]
    output = json.dumps({"candidates": [candidate]})
    chunks = [
        SimpleNamespace(type="response.output_text.delta", delta=output),
        SimpleNamespace(type="response.output_text.done", text=output),
    ]
    if source_event == "search":
        chunks.append(SimpleNamespace(
            type="response.web_search_call.completed", results=[SimpleNamespace(url=url)],
        ))
    if source_event == "citation":
        chunks.append(SimpleNamespace(
            type="response.output_text.annotation.added",
            annotation={"type": "url_citation", "url": url},
        ))
    if source_event == "output_item":
        chunks.append(SimpleNamespace(
            type="response.output_item.done",
            item={"type": "message", "content": [{
                "type": "output_text",
                "text": output,
                "annotations": [{"type": "url_citation", "url": url}],
            }]},
        ))
    client = _ark_with_stream(*chunks)
    assert client.create_response_full([], use_websearch=True)["sources"] == [url]
    result = TradeDecisionGraph(InMemoryPolicyRepository(rows), ark_client=client).run(trade_request)

    assert result.status == "COMPUTED"
    if source_event == "text_only":
        assert result.evidence_status == "degraded"
        assert result.sources == []
        assert "POLICY_SEARCH_SOURCES_UNAVAILABLE" in {
            finding.code for finding in result.evidence_findings
        }
    else:
        assert result.evidence_status == "reviewed"
        assert result.sources == [url]
        assert result.evidence_findings == []


def test_fabricated_authority_is_flagged_even_when_curated_rule_and_url_match(trade_request, rows):
    candidate = {key: value for key, value in rows[0].items() if key != "freeze_date"}
    candidate["source_authority"] = "Fabricated agency"
    url = candidate["source_url"]
    output = json.dumps({"candidates": [candidate]})
    client = _ark_with_stream(
        SimpleNamespace(type="response.output_text.delta", delta=output),
        SimpleNamespace(type="response.web_search_call.completed", results=[SimpleNamespace(url=url)]),
    )
    repository = InMemoryPolicyRepository(rows)
    result = TradeDecisionGraph(repository, ark_client=client).run(trade_request)

    assert result.evidence_status == "review_required"
    assert result.matched_policies[0].source_authority == "fixture"
    saved = repository.snapshots[str(result.snapshot_id)]["result"]
    assert any(
        finding["code"] == "UNVERIFIED_POLICY_AUTHORITY"
        and finding["candidate_index"] == 0
        and finding["policy_id"] == candidate["policy_id"]
        for finding in saved["evidence_findings"]
    )


def test_trade_workflow_preserves_scenario_assumptions(trade_request, rows):
    request = ScenarioRequest.model_validate({
        **trade_request.model_dump(),
        "adjustments": {"duty_rate": "0.30", "last_mile": "0"},
    })
    result = TradeDecisionGraph(InMemoryPolicyRepository(rows)).run(request)

    assert result.comparison.baseline.profit.contribution_profit.amount == Decimal("45.50")
    assert result.comparison.scenarios[0].tax.tax_items[0].rate == Decimal("0.30")
    assert result.comparison.scenarios[0].profit.controllable_costs["last_mile"].amount == Decimal("0")
    assert result.actions[0].evidence_status == "hypothetical_inputs"
    assert "Scenario ad valorem duty uses a hypothetical rate." in result.assumptions
