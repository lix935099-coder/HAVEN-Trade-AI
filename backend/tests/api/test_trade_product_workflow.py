"""CSV SKU rows stay independently addressable without changing v3 calculations."""

import csv
import json
from io import StringIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.routers.v3.trade_decision import get_policy_repository
from backend.services.policy_repository import InMemoryPolicyRepository
from backend.services.policy_repository import PolicyDatasetProvenance
from backend.services.policy_coverage import load_simulated_coverage_assertions


BASE = "/api/v3/trade/products/import"
COLUMNS = (
    "sku", "description", "market", "eu_member_state", "import_vat_recoverable",
    "hs_code_candidate", "origin", "currency", "sale_price", "taxable_value_amount",
    "taxable_value_currency", "purchase_cost", "packaging", "first_mile", "last_mile",
    "platform_fee_rate", "ad_fee_rate", "return_loss_rate", "fulfillment_mode",
    "target_contribution_margin",
)


@pytest.fixture
def client_and_repository(monkeypatch):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from main import app

    repository = InMemoryPolicyRepository()
    app.dependency_overrides[get_policy_repository] = lambda: repository
    yield TestClient(app), repository
    app.dependency_overrides.clear()


def row(sku="SKU-1", **changes):
    values = dict(
        sku=sku, description="Cable", market="US", eu_member_state="",
        import_vat_recoverable="", hs_code_candidate="854442", origin="CN",
        currency="USD", sale_price="100", taxable_value_amount="50",
        taxable_value_currency="USD", purchase_cost="20", packaging="2",
        first_mile="3", last_mile="4", platform_fee_rate="0.10",
        ad_fee_rate="0.05", return_loss_rate="0.02", fulfillment_mode="direct",
        target_contribution_margin="0.20",
    )
    return {**values, **changes}


def submit(client, rows, columns=COLUMNS):
    stream = StringIO()
    writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return client.post(BASE, files={"file": ("products.csv", stream.getvalue(), "text/csv")})


def test_mixed_market_import_returns_full_sku_rows(client_and_repository):
    client, repository = client_and_repository
    response = submit(client, [row(), row("SKU-DE", market="EU", eu_member_state="DE",
        import_vat_recoverable="true", currency="EUR", taxable_value_currency="EUR")])
    assert response.status_code == 200
    body = response.json()
    assert body["imported"] == 2
    assert body["errors"] == []
    assert [(item["row"], item["product"]["sku"], item["status"]) for item in body["products"]] == [
        (2, "SKU-1", "READY"), (3, "SKU-DE", "READY"),
    ]
    assert body["products"][1]["product"]["market"] == "EU"
    assert body["products"][1]["product"]["currency"] == "EUR"
    assert len(repository.products) == 2


def test_duplicate_sku_is_reported_without_losing_other_rows(client_and_repository):
    client, repository = client_and_repository
    body = submit(client, [row(), row("SKU-1"), row("SKU-2")]).json()
    assert body["imported"] == 2
    assert [item["product"]["sku"] for item in body["products"]] == ["SKU-1", "SKU-2"]
    assert body["errors"][0]["row"] == 3
    assert body["errors"][0]["errors"][0]["field"] == "sku"
    assert len(repository.products) == 2


@pytest.mark.parametrize("changes, field", [
    ({"purchase_cost": "-1"}, "purchase_cost"),
    ({"sale_price": "bad"}, "sale_price"),
    ({"currency": "RMB"}, "currency"),
    ({"origin": ""}, "origin"),
    ({"market": "EU", "eu_member_state": ""}, "eu_member_state"),
    ({"market": "EU", "eu_member_state": "DE", "import_vat_recoverable": "yes"}, "import_vat_recoverable"),
])
def test_invalid_row_reports_exact_location(client_and_repository, changes, field):
    client, _ = client_and_repository
    body = submit(client, [row("GOOD"), row("BAD", **changes)]).json()
    assert body["imported"] == 1
    assert body["errors"][0]["row"] == 3
    assert field in str(body["errors"][0]["errors"])


def test_missing_sale_price_keeps_legacy_import_but_requires_edit(client_and_repository):
    client, _ = client_and_repository
    body = submit(client, [row(sale_price="")]).json()
    assert body["imported"] == 1
    assert body["products"][0]["status"] == "NEEDS_INPUT"
    assert body["products"][0]["issues"][0]["field"] == "sale_price"
    assert body["products"][0]["product"]["sale_price"] is None


def test_empty_csv_line_is_reported_as_an_invalid_row(client_and_repository):
    client, _ = client_and_repository
    stream = StringIO()
    writer = csv.DictWriter(stream, fieldnames=COLUMNS)
    writer.writeheader()
    writer.writerow(row())
    response = client.post(BASE, files={"file": ("products.csv", stream.getvalue() + "\n", "text/csv")})
    assert response.status_code == 200
    assert response.json()["imported"] == 1
    assert response.json()["errors"][0]["row"] == 3


@pytest.mark.parametrize("columns, marker", [
    (tuple(key for key in COLUMNS if key != "origin"), "origin"),
    (COLUMNS + ("unexpected",), "unexpected"),
])
def test_bad_header_is_rejected_before_any_row_is_saved(client_and_repository, columns, marker):
    client, repository = client_and_repository
    response = submit(client, [row()], columns)
    assert response.status_code == 422
    assert marker in response.json()["detail"]
    assert repository.products == []


def test_independent_v3_requests_keep_us_profit_and_block_missing_german_vat():
    from backend.main import create_app

    fixtures = Path(__file__).resolve().parents[1] / "fixtures/trade"
    policies = json.loads((fixtures / "gold_policies.json").read_text(encoding="utf-8"))["policies"]
    for policy in policies:
        if policy["market"] == "EU":
            policy["rules"] = [rule for rule in policy["rules"] if rule["fee_type"] != "IMPORT_VAT"]
    repository = InMemoryPolicyRepository(
        policies, coverage_assertions=load_simulated_coverage_assertions(),
        provenance=PolicyDatasetProvenance(source_kind="simulated"),
    )
    app = create_app()
    app.dependency_overrides[get_policy_repository] = lambda: repository
    requests = {item["case"]: item["request"] for item in
        json.loads((fixtures / "gold_skus.json").read_text(encoding="utf-8"))["cases"]}
    client = TestClient(app)
    us = client.post("/api/v3/trade/calculate", json=requests["us"]).json()
    de = client.post("/api/v3/trade/calculate", json=requests["eu-de"]).json()
    assert us["status"] == "COMPUTED"
    assert us["profit"]["contribution_profit"] == {"amount": "45.50", "currency": "USD"}
    assert de["status"] == "NOT_COMPUTABLE"
    assert de["profit"] is None and de["tax"]["tax_items"] == []
    assert next(item for item in de["tax"]["coverage"]["entries"] if item["fee_type"] == "IMPORT_VAT")["status"] == "COVERAGE_UNKNOWN"
