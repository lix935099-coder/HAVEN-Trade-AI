"""Replay fixed simulated provider output and HAVEN SKU decisions offline."""

import argparse
import json
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from time import perf_counter

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.agents.trade.policy_intelligence import PolicyIntelligenceAgent
from backend.routers.v3.trade_decision import calculate
from backend.schemas.v3.trade import CalculationRequest, ScenarioRequest
from backend.services.policy_repository import InMemoryPolicyRepository, PolicyDatasetProvenance
from backend.services.policy_coverage import load_simulated_coverage_assertions


FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "trade"


def load_fixture(name):
    fixture = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    if fixture["dataset"] != "simulated":
        raise ValueError("This replay accepts only simulated fixtures.")
    return fixture


class RecordedProvider:
    def __init__(self, replay):
        self.replay = replay

    def create_response_full(self, messages, *, use_websearch):
        return {
            "output": json.dumps({"candidates": self.replay["candidates"]}),
            "retrieved_sources": self.replay["retrieved_sources"],
        }


def field_at(policy, path):
    value = policy
    for part in path.split("."):
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return None
    return value


def extraction_metrics(gold, sample):
    request = ScenarioRequest(
        product=sample.product, baseline_as_of=sample.as_of, scenario_as_of=sample.as_of,
        constraints={"max_price_increase": "0.10"},
    )
    extraction = PolicyIntelligenceAgent(RecordedProvider(gold["provider_replay"])).extract(request)
    extracted = {
        (candidate.policy_id, candidate.version): candidate.model_dump(mode="json")
        for candidate in extraction.candidates
    }

    fields = correct = 0
    errors = []
    for row in gold["field_gold"]:
        key = (row["policy_id"], row["version"])
        for field, expected in row["expected"].items():
            fields += 1
            actual = field_at(extracted.get(key), field)
            if field.endswith(".vat_base") and isinstance(actual, list) and isinstance(expected, list):
                actual, expected = sorted(actual), sorted(expected)
            if key in extracted and actual == expected:
                correct += 1
            else:
                errors.append({
                    "policy_id": key[0], "version": key[1], "field": field,
                    "expected": expected, "actual": actual,
                })
    retrieved = {str(url) for url in extraction.sources}
    official_urls = retrieved & set(gold["official_source_urls"])
    official_count = sum(row["source_url"] in official_urls for row in extracted.values())
    return (
        {"correct": correct, "total": fields, "rate": correct / fields, "errors": errors},
        {"official": official_count, "total": len(extracted),
         "rate": official_count / len(extracted) if extracted else None},
    )


def sku_metrics(policies, cases):
    repository = InMemoryPolicyRepository(
        policies, provenance=PolicyDatasetProvenance(source_kind='simulated', version='haven-demo.v1'),
        coverage_assertions=load_simulated_coverage_assertions(),
    )
    expected_pairs = set()
    actual_pairs = set()
    errors_by_currency = defaultdict(list)
    issues = []
    for case in cases:
        name = case["case"]
        expected = case["expected"]
        request = CalculationRequest.model_validate(case["request"])
        result = calculate(request, repository).model_dump(mode="json")
        expected_pairs.update((name, policy, version) for policy, version in expected["matched_policy_versions"])
        actual_pairs.update(
            (name, policy["policy_id"], policy["version"]) for policy in result["matched_policies"]
        )
        if result["status"] != expected["status"] or result["tax"]["reason"] != expected.get("reason"):
            issues.append({"case": name, "check": "calculation disposition"})
        if "tax_amounts" not in expected:
            if result["tax"]["tax_items"] or result["profit"] is not None:
                issues.append({"case": name, "check": "refused result contains amounts"})
            continue
        tax_amounts = {item["fee_type"]: item["amount"] for item in result["tax"]["tax_items"]}
        if set(tax_amounts) != set(expected["tax_amounts"]):
            issues.append({"case": name, "check": "tax item coverage"})
        actual = {**tax_amounts, "contribution_profit": (result["profit"] or {}).get("contribution_profit")}
        references = {**expected["tax_amounts"], "contribution_profit": expected["contribution_profit"]}
        for field, reference in references.items():
            money = actual.get(field)
            if money is None or money["currency"] != request.product.currency:
                issues.append({"case": name, "check": field, "issue": "missing amount or wrong currency"})
                continue
            errors_by_currency[money["currency"]].append(abs(Decimal(money["amount"]) - Decimal(reference)))

    tp = len(expected_pairs & actual_pairs)
    fp = len(actual_pairs - expected_pairs)
    fn = len(expected_pairs - actual_pairs)
    return (
        {"unit": "case × policy ID × version", "true_positive": tp, "false_positive": fp,
         "false_negative": fn, "precision": tp / (tp + fp) if tp + fp else None,
         "recall": tp / (tp + fn) if tp + fn else None},
        {"by_currency": {
            currency: {
                "amounts_compared": len(errors),
                "mean_absolute_error": str(sum(errors) / len(errors)),
                "max_absolute_error": str(max(errors)),
            }
            for currency, errors in sorted(errors_by_currency.items())
        }, "issues": issues},
    )


def run_benchmark():
    started = perf_counter()
    policy_data = load_fixture("gold_policies.json")
    cases = load_fixture("gold_skus.json")["cases"]
    sample = CalculationRequest.model_validate(cases[0]["request"])
    extraction, source_coverage = extraction_metrics(policy_data, sample)
    matching, calculation = sku_metrics(policy_data["policies"], cases)
    return {
        "dataset": "simulated",
        "scope": (
            "Offline replay of synthetic provider output with one intentionally incorrect field, "
            "against hand-specified fixture expectations. No live extraction, real SKU data, "
            "or verification of current tariffs."
        ),
        "policy_count": len(policy_data["policies"]),
        "sku_case_count": len(cases),
        "field_extraction_accuracy": extraction,
        "sku_matching": matching,
        "calculation_error": calculation,
        "official_source_coverage": source_coverage,
        "elapsed_seconds": perf_counter() - started,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Also save benchmark metrics as UTF-8 JSON.")
    args = parser.parse_args()
    metrics = run_benchmark()
    document = json.dumps(metrics, ensure_ascii=True, indent=2)
    print(document)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(document + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
