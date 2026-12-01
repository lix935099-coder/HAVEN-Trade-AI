"""Verify frozen v3 decisions and their downloads through the registered API."""

import json
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.routers.v3.trade_decision import get_policy_repository
from backend.services.policy_repository import InMemoryPolicyRepository, PolicyDatasetProvenance


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "trade"
BASE = "/api/v3/trade"
AS_OF = "2026-11-16"
SKU = '<img src=x onerror="alert(1)">'


@pytest.fixture
def client():
    policies = InMemoryPolicyRepository([
        {**row, "source_authority": "Synthetic fixture", "freeze_date": AS_OF}
        for market in ("us", "eu")
        for row in json.loads((FIXTURES / f"policies_{market}.json").read_text(encoding="utf-8"))
    ], provenance=PolicyDatasetProvenance(source_kind='simulated'),
        coverage_assertions=json.loads((FIXTURES / 'coverage_test_assertions.json').read_text(encoding='utf-8')))
    app.dependency_overrides[get_policy_repository] = lambda: policies
    try:
        yield TestClient(app), policies
    finally:
        app.dependency_overrides.pop(get_policy_repository)


def product(market):
    currency = "USD" if market == "US" else "EUR"
    return {
        "sku": SKU, "description": "Synthetic sample", "market": market, "origin": "CN",
        "hs_code_candidate": "420292", "currency": currency, "sale_price": "100.00",
        "taxable_value": {"amount": "50", "currency": currency},
        "purchase_cost": "20", "packaging": "2", "first_mile": "3", "last_mile": "4",
        "platform_fee_rate": "0.10", "ad_fee_rate": "0.05", "return_loss_rate": "0.02",
        "fulfillment_mode": "direct", "target_contribution_margin": "0.20",
        **({"eu_member_state": "DE", "import_vat_recoverable": True} if market == "EU" else {}),
    }


@pytest.mark.parametrize(("market", "tax_amounts", "profit"), [
    ("US", ["3.50", "5.00"], "45.50"),
    ("EU", ["2.00", "5.00", "10.83"], "47.00"),
])
def test_golden_decisions_freeze_policy_and_scenario_evidence(client, market, tax_amounts, profit):
    http, repository = client
    calculation = http.post(BASE + "/calculate", json={"product": product(market), "as_of": AS_OF})
    assert calculation.status_code == 200
    result = calculation.json()
    assert result["status"] == "COMPUTED"
    assert [item["amount"]["amount"] for item in result["tax"]["tax_items"]] == tax_amounts
    assert result["profit"]["contribution_profit"]["amount"] == profit

    payload = {
        "product": product(market), "baseline_as_of": AS_OF, "scenario_as_of": AS_OF,
        "adjustments": {"duty_rate": "0.20"}, "baseline_monthly_volume": "25",
        "constraints": {"max_price_increase": "0.10"},
    }
    simulation = http.post(BASE + "/scenarios", json=payload)
    assert simulation.status_code == 200
    scenario = simulation.json()
    assert scenario["status"] == "COMPUTED"
    assert [
        (row["mode"], row["profit"]["revenue"]["amount"])
        for row in scenario["comparison"]["scenarios"]
    ] == [("FULL", "105.00"), ("PARTIAL", "102.50"), ("ABSORB", "100.00")]

    for body in (result, scenario):
        pack = body["evidence_pack"]
        assert pack["input_snapshot"]["product"]["sku"] == SKU
        assert pack["snapshot_id"] == body["snapshot_id"]
        assert pack["frozen_policies"] == body["matched_policies"]
        assert all(
            row["version"] and row["effective_from"] and row["freeze_date"] == AS_OF
            and row["source_url"].startswith("https://example.invalid/")
            for row in pack["frozen_policies"]
        )
        assert pack["review"]["reasons"] == []
        assert pack["formulas"]["contribution_profit"]
        assert "customs" in pack["disclaimer"].lower()
        assert repository.snapshots[body["snapshot_id"]]["result"]["evidence_pack"] == pack

    baseline = scenario["evidence_pack"]["outcomes"][0]
    assert baseline["profit"] == result["profit"]
    assert baseline["tax"]["tax_items"] == result["tax"]["tax_items"]
    assert len(baseline["tax"]["matched_rules"]) == len(tax_amounts)
    assert scenario["evidence_pack"]["scenario_assumptions"]
    assert scenario["evidence_pack"]["actions"] == scenario["actions"]

    report = http.post(BASE + "/scenarios?format=html", json=payload)
    assert report.status_code == 200
    assert report.headers["content-type"].startswith("text/html")
    assert report.headers["content-disposition"].startswith("attachment;")
    for content in ("HAVEN Trade AI", "contribution_profit", "effective_from", "matched_rules",
                    "scenario_assumptions", "https://example.invalid/"):
        assert content in report.text
    assert SKU not in report.text
    assert "&lt;img" in report.text
    assert "<script" not in report.text
    assert "<a " not in report.text

    roadshow = http.post(BASE + "/scenarios?format=zip", json=payload)
    assert roadshow.status_code == 200
    assert roadshow.headers["content-type"] == "application/zip"
    assert roadshow.headers["content-disposition"].startswith("attachment;")
    with ZipFile(BytesIO(roadshow.content)) as archive:
        assert set(archive.namelist()) == {"report.html", "evidence_pack.json", "manifest.json"}
        exported = json.loads(archive.read("evidence_pack.json"))
        assert exported == repository.snapshots[exported["snapshot_id"]]["result"]["evidence_pack"]
        assert json.loads(archive.read("manifest.json"))["snapshot_id"] == exported["snapshot_id"]
        html = archive.read("report.html").decode()
        assert exported["snapshot_id"] in html
        assert SKU not in html


@pytest.mark.parametrize(("market", "missing", "status", "reason"), [
    ("US", "hs_code_candidate", "MANUAL_REVIEW", "MISSING_HS_CODE"),
    ("EU", "import_vat_recoverable", "NOT_COMPUTABLE", "MISSING_VAT_RECOVERABILITY"),
])
def test_refusal_evidence_round_trips_without_manufacturing_numbers(client, market, missing, status, reason):
    http, _ = client
    inputs = product(market)
    del inputs[missing]
    calculation = http.post(BASE + "/calculate", json={"product": inputs, "as_of": AS_OF})
    assert calculation.status_code == 200
    body = calculation.json()
    assert body["status"] == status
    assert body["profit"] is None
    pack = body["evidence_pack"]
    assert pack["review"]["reasons"] == [reason]
    assert pack["outcomes"][0]["tax"]["tax_items"] == []
    assert pack["outcomes"][0]["profit"] is None
    if market == "EU":
        assert len(pack["outcomes"][0]["tax"]["matched_rules"]) == 3
    response = http.post(BASE + "/calculate?format=evidence", json={"product": inputs, "as_of": AS_OF})
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.json()["review"]["reasons"] == [reason]


def test_offline_benchmark_reports_simulation_metrics_and_intentional_extraction_error():
    from backend.scripts.benchmark_haven import run_benchmark

    benchmark = run_benchmark()
    assert benchmark["dataset"] == "simulated"
    assert benchmark["field_extraction_accuracy"]["correct"] == (
        benchmark["field_extraction_accuracy"]["total"] - 1
    )
    assert benchmark["sku_matching"]["precision"] == benchmark["sku_matching"]["recall"] == 1
    assert benchmark["calculation_error"]["by_currency"]["USD"]["max_absolute_error"] == "0.00"
    assert benchmark["calculation_error"]["by_currency"]["EUR"]["max_absolute_error"] == "0.00"
    assert benchmark["official_source_coverage"] == {"official": 0, "total": 6, "rate": 0}
    assert benchmark["elapsed_seconds"] > 0


def test_exported_rounding_replays_baseline_margin_odd_cent_pass_through_and_month(client):
    from decimal import Decimal, ROUND_HALF_UP

    http, _ = client
    payload = {
        "product": product("US"), "baseline_as_of": AS_OF, "scenario_as_of": AS_OF,
        "baseline_monthly_volume": "0.5", "adjustments": {"duty_rate": "0.1002"},
        "constraints": {"max_price_increase": "0.10"},
    }
    response = http.post(BASE + "/scenarios?format=zip", json=payload)
    with ZipFile(BytesIO(response.content)) as archive:
        pack = json.loads(archive.read("evidence_pack.json"))
        report = archive.read("report.html").decode()
    baseline, _, partial, *_ = pack["outcomes"]
    rounding = pack["rounding"]
    cent = Decimal(rounding["cent_quantum"])
    assert rounding["cent_mode"] == "ROUND_HALF_UP"
    assert rounding["price_search_bound_mode"] == "ROUND_CEILING"
    assert "ROUND_HALF_UP" in report
    assert "without display quantization" in pack["formulas"]["contribution_margin"]
    assert pack["version"] == "haven.evidence.v2"
    assert rounding["ratio_quantization"] is None
    assert "HALF_UP" in pack["formulas"]["pass_through_price"]
    assert "VAT" in pack["formulas"]["tax_items"]

    def rounded(value):
        return str(value.quantize(cent, rounding=ROUND_HALF_UP))

    contribution = Decimal(baseline["profit"]["contribution_profit"]["amount"])
    price = Decimal(baseline["profit"]["revenue"]["amount"])
    assert str(contribution / price) == baseline["profit"]["contribution_margin"] == "0.455"
    assert rounded(contribution / 2) == baseline["monthly_contribution_at_reference_volume"]["amount"]
    change = Decimal(pack["scenario_summary"]["additional_tax_per_unit"]["amount"])
    assert rounded(price + change / 2) == partial["profit"]["revenue"]["amount"] == "100.01"


@pytest.mark.parametrize(("value", "reason"), [
    (None, "MISSING_TAXABLE_VALUE"),
    ({"amount": "50", "currency": "EUR"}, "CURRENCY_MISMATCH"),
])
@pytest.mark.parametrize("endpoint", ("calculate", "scenarios"))
def test_threshold_refusal_freezes_blocking_rules_without_counting_them_as_matches(
    client, value, reason, endpoint,
):
    http, repository = client
    inputs = {**product("US"), "taxable_value": value}
    dates = {"as_of": AS_OF} if endpoint == "calculate" else {
        "baseline_as_of": AS_OF, "scenario_as_of": AS_OF,
        "constraints": {"max_price_increase": "0.10"},
    }
    response = http.post(f"{BASE}/{endpoint}", json={"product": inputs, **dates})
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "NOT_COMPUTABLE"
    assert result["matched_policies"] == []
    pack = result["evidence_pack"]
    assert pack["review"]["reasons"] == [reason]
    assert len(pack["frozen_policies"]) == 1
    policy = pack["frozen_policies"][0]
    assert policy["policy_id"] == "us-test-effective"
    assert policy["version"] == "2026.11"
    assert policy["source_url"] == "https://example.invalid/us-test-effective"
    assert policy["freeze_date"] == AS_OF
    for outcome in pack["outcomes"]:
        assert outcome["profit"] is None
        tax = outcome["tax"]
        assert tax["tax_items"] == tax["matched_rules"] == []
        blocker, = tax["blocking_rules"]
        assert blocker["rule"]["max_value"] == "150.00"
        assert blocker["policy"]["policy_id"] == policy["policy_id"]
    assert repository.snapshots[result["snapshot_id"]]["result"]["evidence_pack"] == pack


@pytest.mark.parametrize(("market", "omit", "status"), [
    ("US", None, "COMPUTED"),
    ("US", "hs_code_candidate", "MANUAL_REVIEW"),
    ("EU", "import_vat_recoverable", "NOT_COMPUTABLE"),
])
def test_demo_exports_preserve_policy_only_provenance_for_every_status(market, omit, status):
    from backend.scripts.demo_haven import create_demo_app

    http = TestClient(create_demo_app())
    inputs = {**product(market), "hs_code_candidate": "854442"}
    if omit is not None:
        del inputs[omit]
    payload = {"product": inputs, "as_of": AS_OF}

    evidence = http.post(BASE + "/calculate?format=evidence", json=payload)
    assert evidence.status_code == 200
    pack = evidence.json()
    assert pack["status"] == status
    provenance = pack["policy_dataset"]
    assert provenance["source_kind"] == "simulated"
    assert provenance["label"] == "HAVEN synthetic demo policy dataset"
    assert provenance["version"]
    assert pack["input_provenance"] == "caller_provided"
    assert pack["input_snapshot"]["product"]["sku"] == SKU

    html = http.post(BASE + "/calculate?format=html", json=payload)
    assert provenance["label"] in html.text
    assert provenance["version"] in html.text
    assert "caller_provided" in html.text

    bundle = http.post(BASE + "/calculate?format=zip", json=payload)
    with ZipFile(BytesIO(bundle.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["policy_dataset"] == provenance
        assert manifest["input_provenance"] == "caller_provided"
        assert json.loads(archive.read("evidence_pack.json"))["policy_dataset"] == provenance
        assert provenance["label"] in archive.read("report.html").decode()

    regular = TestClient(app).post(BASE + "/calculate", json=payload).json()
    assert regular["evidence_pack"]["policy_dataset"]["source_kind"] != "simulated"
