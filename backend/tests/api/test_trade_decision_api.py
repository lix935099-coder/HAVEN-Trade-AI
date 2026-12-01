"""Contract tests for the registered v3 API using frozen policies."""

import json
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.routers.v3.trade_decision import get_policy_repository
from backend.services.policy_repository import InMemoryPolicyRepository, PolicyDatasetProvenance


AS_OF = "2026-11-16"
BASE = "/api/v3/trade"
BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture
def app(monkeypatch):
    monkeypatch.syspath_prepend(str(BACKEND))
    from main import app

    return app


@pytest.fixture
def policies():
    fixtures = BACKEND / "tests" / "fixtures" / "trade"
    rows = []
    for market in ("us", "eu"):
        rows.extend(json.loads((fixtures / f"policies_{market}.json").read_text()))
    return [
        {**row, "source_authority": "fixture", "freeze_date": "2026-11-16"}
        for row in rows
    ]


@pytest.fixture
def configure(app):
    def install(policies):
        repository = InMemoryPolicyRepository(
            policies, provenance=PolicyDatasetProvenance(source_kind='simulated'),
            coverage_assertions=json.loads((BACKEND / 'tests/fixtures/trade/coverage_test_assertions.json').read_text(encoding='utf-8')),
        )
        app.dependency_overrides[get_policy_repository] = lambda: repository
        return repository

    yield install
    app.dependency_overrides.clear()


@pytest.fixture
def client(app, configure, policies):
    configure(policies)
    return TestClient(app)


@pytest.fixture
def product():
    return {
        "sku": "BAG-1",
        "description": "Bag",
        "market": "US",
        "hs_code_candidate": "4202.92",
        "origin": "CN",
        "currency": "USD",
        "sale_price": "100.00",
        "taxable_value": {"amount": "50.00", "currency": "USD"},
        "purchase_cost": "20.00",
        "packaging": "2.00",
        "first_mile": "3.00",
        "last_mile": "4.00",
        "platform_fee_rate": "0.10",
        "ad_fee_rate": "0.05",
        "return_loss_rate": "0.02",
        "fulfillment_mode": "direct",
        "target_contribution_margin": "0.20",
    }


def calculate(client, product):
    return client.post(BASE + "/calculate", json={"product": product, "as_of": AS_OF})


def test_read_frozen_evidence_exports_without_recalculation(client, product, app):
    from io import BytesIO
    from zipfile import ZipFile
    result = calculate(client, product).json()
    snapshot_id = result['snapshot_id']
    repository = app.dependency_overrides[get_policy_repository]()
    count = len(repository.snapshots)
    repository.list_policy_candidates = lambda *_: (_ for _ in ()).throw(AssertionError('export recalculated'))
    endpoint = f'{BASE}/calculations/{snapshot_id}/evidence'
    exported = client.get(endpoint + '?format=json')
    assert exported.status_code == 200
    assert exported.json() == result['evidence_pack']
    assert exported.headers['cache-control'] == 'no-store'
    assert exported.headers['x-content-type-options'] == 'nosniff'
    html = client.get(endpoint + '?format=html')
    assert html.status_code == 200 and snapshot_id in html.text
    package = client.get(endpoint + '?format=zip')
    assert package.status_code == 200
    with ZipFile(BytesIO(package.content)) as archive:
        assert json.loads(archive.read('evidence_pack.json')) == result['evidence_pack']
        assert json.loads(archive.read('manifest.json'))['snapshot_id'] == snapshot_id
    assert len(repository.snapshots) == count
    assert client.get(endpoint + '?format=pdf').status_code == 422


def test_frozen_export_missing_and_untrusted_origin(client):
    endpoint = BASE + '/calculations/00000000-0000-0000-0000-000000000001/evidence'
    assert client.get(endpoint).status_code == 404
    assert client.get(endpoint, headers={'Origin': 'https://untrusted.example'}).status_code == 403


def test_frozen_export_rejects_remote_clients(app, configure, policies):
    configure(policies)
    with TestClient(app, client=('203.0.113.2', 1234)) as remote:
        assert remote.get(BASE + '/calculations/00000000-0000-0000-0000-000000000001/evidence').status_code == 403


def test_us_calculation(client, product):
    response = calculate(client, product)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "COMPUTED"
    assert body["as_of"] == AS_OF
    assert body["snapshot_id"]
    assert [item["fee_type"] for item in body["tax"]["tax_items"]] == [
        "FIXED_PARCEL_FEE", "AD_VALOREM_DUTY",
    ]
    assert [item["amount"]["amount"] for item in body["tax"]["tax_items"]] == ["3.50", "5.00"]
    assert body["profit"]["contribution_profit"]["amount"] == "45.50"
    assert body["matched_policies"][0]["source_authority"] == "fixture"
    assert body["matched_policies"][0]["freeze_date"] == AS_OF
    assert body["assumptions"]
    assert body["review_reasons"] == []


def test_eu_calculation(client, product):
    product.update(
        market="EU", eu_member_state="DE", currency="EUR",
        taxable_value={"amount": "50.00", "currency": "EUR"},
        import_vat_recoverable=True,
    )
    response = calculate(client, product)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "COMPUTED"
    vat = body["tax"]["tax_items"][2]
    assert vat["fee_type"] == "IMPORT_VAT"
    assert vat["taxable_value"]["amount"] == "57.00"
    assert vat["amount"]["amount"] == "10.83"
    assert vat["contribution_cost"]["amount"] == "0.00"
    assert len(body["matched_policies"]) == 2
    assert body["profit"]["contribution_profit"]["amount"] == "47.00"


@pytest.mark.parametrize("patch", [
    {"market": "EU"},
    {"market": "EU", "eu_member_state": "US"},
    {"eu_member_state": "DE"},
    {"platform_fee_rate": "1.01"},
])
def test_rejects_invalid_market_parameters_and_rates(client, product, patch):
    assert calculate(client, {**product, **patch}).status_code == 422


@pytest.mark.parametrize(("field", "status", "reason"), [
    ("hs_code_candidate", "MANUAL_REVIEW", "MISSING_HS_CODE"),
    ("taxable_value", "NOT_COMPUTABLE", "MISSING_TAXABLE_VALUE"),
])
def test_missing_inputs_produce_explicit_decisions(client, product, field, status, reason):
    product.pop(field)
    response = calculate(client, product)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == status
    assert body["profit"] is None
    assert body["tax"]["reason"] == reason
    assert body["review_reasons"] == [reason]


def test_conflicting_policy_rules_require_review(app, configure, product, policies):
    duplicate = {
        **policies[0],
        "policy_id": "conflicting-us-policy",
        "version": "preview",
        "source_url": "https://example.invalid/conflict",
        "effective_from": "2026-11-12",
    }
    configure([*policies, duplicate])
    client = TestClient(app)
    calculation = calculate(client, product)
    scenario = client.post(BASE + "/scenarios", json={
        "product": product,
        "baseline_as_of": AS_OF,
        "scenario_as_of": AS_OF,
        "constraints": {"max_price_increase": "0.10"},
    })
    for response in (calculation, scenario):
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "MANUAL_REVIEW"
        assert body["review_reasons"] == ["CONFLICTING_RULES"]
        expected = [
            ("conflicting-us-policy", "preview", "https://example.invalid/conflict",
             "2026-11-12", "2026-11-30"),
            ("us-test-effective", "2026.11", "https://example.invalid/us-test-effective",
             "2026-11-01", "2026-11-30"),
        ]
        evidence_fields = ("policy_id", "version", "source_url", "effective_from", "effective_to")

        def evidence(policy):
            return tuple(policy[field] for field in evidence_fields)

        assert [evidence(policy) for policy in body["matched_policies"]] == expected
        tax = body["tax"] if response is calculation else body["comparison"]["baseline"]["tax"]
        assert tax["tax_items"] == []
        assert [evidence(item["policy"]) for item in tax["conflicting_rules"]] == expected
        assert all(item["rule"]["fee_type"] == "FIXED_PARCEL_FEE" for item in tax["conflicting_rules"])


def test_filters_policies_and_retrieves_exact_version(app, configure, policies):
    repository = configure(policies)
    client = TestClient(app)

    def ids(as_of, include_announced=False):
        response = client.get(BASE + "/policies", params={
            "market": "US", "as_of": as_of, "include_announced": include_announced,
        })
        assert response.status_code == 200
        return [row["policy_id"] for row in response.json()["policies"]]

    assert ids("2026-11-30", True) == ["us-test-effective"]
    assert ids("2026-12-01") == []
    assert ids("2026-12-01", True) == ["us-test-announced"]
    exact = repository.get_policy_version("us-test-draft", "test")
    assert exact.status.value == "DRAFT"
    assert exact.freeze_date == date.fromisoformat(AS_OF)
    assert repository.get_policy_version("us-test-draft", "unknown") is None


def test_scenario_actions_return_evidence_and_save_inputs(app, configure, policies, product):
    repository = configure(policies)
    payload = {
        "product": product,
        "baseline_as_of": AS_OF,
        "scenario_as_of": "2026-12-01",
        "include_announced": True,
        "baseline_monthly_volume": "25",
        "constraints": {"max_price_increase": "0.01"},
    }
    response = TestClient(app).post(BASE + "/scenarios", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "COMPUTED"
    assert body["comparison"]["additional_tax_per_unit"]["amount"] == "1.50"
    assert body["comparison"]["baseline"]["profit"]["contribution_profit"]["amount"] == "45.50"
    assert body["comparison"]["scenarios"][0]["tax"]["tax_items"][0]["policy_status"] == "ANNOUNCED"
    assert [action["kind"] for action in body["actions"]] == [
        "full_pass_through", "partial_pass_through", "seller_absorb",
        "target_margin_price", "preserve_contribution", "market_migration",
    ]
    assert body["actions"][0]["reasons"] == ["MAX_PRICE_INCREASE_EXCEEDED"]
    assert body["actions"][0]["evidence_status"] == "announced_policy"
    assert body["actions"][-1]["feasibility"] == "requires_market_validation"
    assert body["assumptions"]
    assert body["review_reasons"] == []
    snapshot = repository.snapshots[body["snapshot_id"]]
    assert snapshot["inputs"]["product"]["sku"] == product["sku"]
    assert snapshot["inputs"]["scenario_as_of"] == "2026-12-01"
    assert {policy["policy_id"] for policy in snapshot["policies"]} == {
        p['policy_id'] for p in policies if p['market'] == 'US'
    }


def test_scenario_keeps_matched_evidence_when_vat_is_uncomputable(client, product):
    product.update(
        market="EU", eu_member_state="DE", currency="EUR",
        taxable_value={"amount": "50.00", "currency": "EUR"},
    )
    response = client.post(BASE + "/scenarios", json={
        "product": product, "baseline_as_of": AS_OF, "scenario_as_of": AS_OF,
        "constraints": {"max_price_increase": "0.10"},
    })
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "NOT_COMPUTABLE"
    assert body["review_reasons"] == ["MISSING_VAT_RECOVERABILITY"]
    assert {p["policy_id"] for p in body["matched_policies"]} == {
        "eu-test-common-duty", "eu-test-member-vat",
    }


def test_import_keeps_successful_rows_and_reports_each_error(app, configure, policies):
    repository = configure(policies)
    csv_data = (
        "sku,description,market,hs_code_candidate,origin,currency,sale_price,"
        "taxable_value_amount,taxable_value_currency,purchase_cost,packaging,first_mile,"
        "last_mile,platform_fee_rate,ad_fee_rate,return_loss_rate,fulfillment_mode,"
        "target_contribution_margin,eu_member_state\n"
        "GOOD,Bag,US,042092,CN,USD,100,50,USD,20,2,3,4,0.1,0.05,0.02,direct,0.2,\n"
        "BAD,Bag,US,420292,CN,USD,100,50,USD,20,2,3,4,1.1,0.05,0.02,direct,0.2,\n"
        "EU,Bag,EU,420292,CN,EUR,100,50,EUR,20,2,3,4,0.1,0.05,0.02,direct,0.2,\n"
    )
    client = TestClient(app)
    response = client.post(BASE + "/products/import", files={"file": ("products.csv", csv_data, "text/csv")})
    assert response.status_code == 200
    body = response.json()
    assert body["imported"] == 1
    assert [item["row"] for item in body["errors"]] == [3, 4]
    assert "platform_fee_rate" in body["errors"][0]["errors"][0]["field"]
    assert repository.products[0]["hs_code_candidate"] == "042092"


def _three_product_csv(middle_sku: str, middle_mode: str = "direct") -> str:
    header = (
        "sku,description,market,origin,currency,purchase_cost,packaging,first_mile,"
        "last_mile,platform_fee_rate,ad_fee_rate,return_loss_rate,fulfillment_mode,"
        "target_contribution_margin\n"
    )
    return header + "".join(
        f"{sku},Bag,US,CN,USD,20,2,3,4,0.1,0.05,0.02,{mode},0.2\n"
        for sku, mode in (("FIRST", "direct"), (middle_sku, middle_mode), ("THIRD", "direct"))
    )


@pytest.mark.parametrize("middle_sku", ["BAD\x00SKU", "WRITE-REJECTED"])
def test_import_continues_after_invalid_sku_or_row_save_error(
    app, configure, policies, monkeypatch, middle_sku,
):
    repository = configure(policies)
    store = repository.save_product
    attempted = []

    def save_product(product):
        attempted.append(product.sku)
        if product.sku == middle_sku:
            raise ValueError("row cannot be adapted")
        store(product)

    monkeypatch.setattr(repository, "save_product", save_product)
    response = TestClient(app, raise_server_exceptions=False).post(
        BASE + "/products/import",
        files={"file": ("products.csv", _three_product_csv(middle_sku), "text/csv")},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["imported"] == 2
    assert [item["row"] for item in body["errors"]] == [3]
    assert [row["sku"] for row in repository.products] == ["FIRST", "THIRD"]
    if "\x00" in middle_sku:
        assert attempted == ["FIRST", "THIRD"]
        assert body["errors"][0]["errors"][0]["field"].endswith(".sku")
    else:
        assert attempted == ["FIRST", middle_sku, "THIRD"]
        assert body["errors"][0]["errors"][0]["message"] == "The product could not be stored."


def test_import_does_not_treat_connection_failure_as_row_error(app, configure, policies, monkeypatch):
    from psycopg2 import OperationalError

    repository = configure(policies)

    def save_product(product):
        raise OperationalError("database connection failed")

    monkeypatch.setattr(repository, "save_product", save_product)
    with pytest.raises(OperationalError):
        TestClient(app).post(
            BASE + "/products/import",
            files={"file": ("products.csv", _three_product_csv("SECOND"), "text/csv")},
        )


def test_v2_health_still_available(client):
    response = client.get("/api/v2/market-insight/health")
    assert response.status_code == 200


def test_scenario_adjustments_are_saved_and_returned_without_rewriting_policy(app, configure, policies, product):
    repository = configure(policies)
    payload = {
        "product": product, "baseline_as_of": AS_OF, "scenario_as_of": AS_OF,
        "adjustments": {"duty_rate": "0.20", "first_mile": "0"},
        "constraints": {"max_price_increase": "0.10"},
    }

    response = TestClient(app).post(BASE + "/scenarios", json=payload)
    assert response.status_code == 200
    body = response.json()
    comparison = body["comparison"]
    assert comparison["baseline"]["profit"]["contribution_profit"]["amount"] == "45.50"
    assert comparison["additional_tax_per_unit"]["amount"] == "5.00"
    assert comparison["scenarios"][0]["profit"]["controllable_costs"]["first_mile"]["amount"] == "0.00"
    assert comparison["scenarios"][0]["tax"]["tax_items"][1]["rate_is_hypothetical"] is True
    assert body["matched_policies"][0]["rules"][1]["rate"] == "0.10"
    assert body["actions"][0]["evidence_status"] == "hypothetical_inputs"
    assert comparison["context"]["adjustments"]["duty_rate"] == "0.20"
    assert repository.snapshots[body["snapshot_id"]]["inputs"]["adjustments"]["duty_rate"] == "0.20"


@pytest.mark.parametrize(("field", "invalid"), [
    ("duty_rate", "-0.01"), ("duty_rate", "NaN"), ("duty_rate", "0.0000001"),
    ("first_mile", "-1"), ("last_mile", "Infinity"), ("last_mile", "1.001"),
    ("unsupported", "1"),
])
def test_scenario_rejects_invalid_adjustments(client, product, field, invalid):
    response = client.post(BASE + "/scenarios", json={
        "product": product, "baseline_as_of": AS_OF, "scenario_as_of": AS_OF,
        "constraints": {"max_price_increase": "0"},
        "adjustments": {field: invalid},
    })
    assert response.status_code == 422
    assert any(issue["loc"][-2:] == ["adjustments", field] for issue in response.json()["detail"])


def test_hypothetical_duty_updates_import_vat_base(client, product):
    product.update(
        market="EU", eu_member_state="DE", currency="EUR", import_vat_recoverable=False,
        taxable_value={"amount": "50.00", "currency": "EUR"},
    )
    response = client.post(BASE + "/scenarios", json={
        "product": product, "baseline_as_of": AS_OF, "scenario_as_of": AS_OF,
        "constraints": {"max_price_increase": "0"},
        "adjustments": {"duty_rate": "0.20"},
    })

    assert response.status_code == 200
    comparison = response.json()["comparison"]
    assert comparison["baseline"]["tax"]["tax_items"][2]["taxable_value"]["amount"] == "57.00"
    assert comparison["scenarios"][0]["tax"]["tax_items"][2]["taxable_value"]["amount"] == "62.00"
    assert comparison["scenarios"][0]["tax"]["tax_items"][2]["amount"]["amount"] == "11.78"


@pytest.mark.parametrize(("case", "effective", "announced_fee", "scenario_reason"), [
    ("announced-only", False, "AD_VALOREM_DUTY", "POLICY_COVERAGE_UNKNOWN"),
    ("mixed", True, "AD_VALOREM_DUTY", "POLICY_COVERAGE_UNKNOWN"),
    ("same-fee conflict", True, "FIXED_PARCEL_FEE", "CONFLICTING_RULES"),
])
def test_scenario_baseline_matches_effective_only_workbench(
    app, configure, policies, product, case, effective, announced_fee, scenario_reason,
):
    active = {
        **policies[0], "rules": [{"fee_type": "FIXED_PARCEL_FEE",
                                 "fixed_amount": {"amount": "4.00", "currency": "USD"}}],
    }
    announcement = {
        **policies[1], "effective_from": AS_OF,
        "rules": [{
            "fee_type": announced_fee,
            **({"rate": "0.04"} if announced_fee == "AD_VALOREM_DUTY"
               else {"fixed_amount": {"amount": "2.00", "currency": "USD"}}),
        }],
    }
    configure([active, announcement] if effective else [announcement])
    client = TestClient(app)

    workbench = calculate(client, product).json()
    lab = client.post(BASE + "/scenarios", json={
        "product": product, "baseline_as_of": AS_OF, "scenario_as_of": AS_OF,
        "include_announced": True, "constraints": {"max_price_increase": "0.10"},
    }).json()
    baseline = lab["comparison"]["baseline"]
    assert (workbench["tax"], workbench["profit"]) == (baseline["tax"], baseline["profit"])
    # These deliberately partial baselines omit at least one required category.
    assert workbench["status"] == "NOT_COMPUTABLE"
    assert all(item["policy_status"] == "EFFECTIVE" for item in baseline["tax"]["tax_items"])
    assert lab["comparison"]["scenarios"][0]["reason"] == scenario_reason
    if case == "mixed":
        assert lab["comparison"]["additional_tax_per_unit"] is None
        assert lab['comparison']['scenarios'][0]['tax']['coverage']['complete'] is True
        assert lab['comparison']['scenarios'][0]['profit'] is None


@pytest.mark.parametrize("mode", ["parcel", "platform_warehouse", "overseas_warehouse", "nonsense"])
def test_unsupported_modes_are_rejected_by_json_scenarios_and_csv(client, product, mode):
    product["fulfillment_mode"] = mode
    response = calculate(client, product)
    scenario = client.post(BASE + "/scenarios", json={
        "product": product, "baseline_as_of": AS_OF, "scenario_as_of": AS_OF,
        "constraints": {"max_price_increase": "0"},
    })
    for invalid in (response, scenario):
        assert invalid.status_code == 422
        assert any(
            issue["loc"][-1] == "fulfillment_mode" and "direct" in issue["msg"]
            for issue in invalid.json()["detail"]
        )
    csv_data = _three_product_csv("BAD-MODE", middle_mode=mode)
    imported = client.post(BASE + "/products/import", files={"file": ("products.csv", csv_data, "text/csv")})
    assert imported.status_code == 200
    assert imported.json()["imported"] == 2
    issue = imported.json()["errors"][0]["errors"][0]
    assert issue["field"].endswith("fulfillment_mode")
    assert "direct" in issue["message"]


@pytest.mark.parametrize("field", ["purchase_cost", "sale_price", "packaging", "first_mile", "last_mile", "taxable_value"])
@pytest.mark.parametrize(("amount", "status"), [("9.99999999999e9", 200), ("1e10", 422), ("1e26", 422)])
def test_public_product_money_bounds(client, product, field, amount, status):
    product[field] = {"amount": amount, "currency": "USD"} if field == "taxable_value" else amount
    response = calculate(client, product)
    assert response.status_code == status
    if status == 200 and field != "taxable_value":
        assert response.json()["status"] == "COMPUTED"


@pytest.mark.parametrize("field", ["first_mile", "last_mile", "implementation_cost"])
@pytest.mark.parametrize(("amount", "status"), [("9.99999999999e9", 200), ("1e10", 422), ("1e26", 422)])
def test_public_scenario_money_bounds(client, product, field, amount, status):
    payload = {
        "product": product, "baseline_as_of": AS_OF, "scenario_as_of": AS_OF,
        "constraints": {"max_price_increase": "0"},
    }
    if field == "implementation_cost":
        payload["constraints"]["estimates"] = {
            "seller_absorb": {"implementation_cost": {"amount": amount, "currency": "USD"}},
        }
    else:
        payload["adjustments"] = {field: amount}
    response = client.post(BASE + "/scenarios", json=payload)
    assert response.status_code == status
    if status == 200:
        assert response.json()["status"] == "COMPUTED"


@pytest.mark.parametrize("endpoint", ["calculate", "scenarios", "policies"])
def test_invalid_persisted_policy_is_refused_by_api(app, policies, product, endpoint):
    from backend.services.policy_repository import PostgresPolicyRepository

    invalid = policies[0]
    invalid["rules"][0]["fixed_amount"]["amount"] = "-100"

    class StoredPolicy:
        def fetchall(self, *args):
            return [(json.dumps(invalid),)]

    app.dependency_overrides[get_policy_repository] = lambda: PostgresPolicyRepository(StoredPolicy())
    try:
        client = TestClient(app, raise_server_exceptions=False)
        if endpoint == "policies":
            response = client.get(BASE + "/policies", params={"market": "US", "as_of": AS_OF})
        else:
            response = client.post(BASE + f"/{endpoint}?format=zip", json={
                "product": product,
                **({"as_of": AS_OF} if endpoint == "calculate" else {
                    "baseline_as_of": AS_OF, "scenario_as_of": AS_OF,
                    "constraints": {"max_price_increase": "0"},
                }),
            })
        assert response.status_code == 422
        assert "curated policy" in response.json()["detail"]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(("endpoint", "payload"), [
    ("calculate", {"as_of": AS_OF}),
    ("scenarios", {"baseline_as_of": AS_OF, "scenario_as_of": AS_OF,
                   "constraints": {"max_price_increase": "0"}}),
])
def test_extreme_policy_arithmetic_is_controlled_in_exports(app, configure, product, policies, endpoint, payload):
    policies[0]["rules"][1]["rate"] = "1e999999"
    configure(policies)
    response = TestClient(app, raise_server_exceptions=False).post(
        BASE + f"/{endpoint}?format=evidence", json={"product": product, **payload}
    )
    assert response.status_code == 200
    assert "DECIMAL_ARITHMETIC_LIMIT" in json.dumps(response.json())


def test_overflowing_json_number_returns_validation_response(app, configure, policies, product):
    configure(policies)
    product["sale_price"] = "REPLACE_NUMBER"
    payload = json.dumps({"product": product, "as_of": AS_OF}).replace('"REPLACE_NUMBER"', '1e400')
    response = TestClient(app, raise_server_exceptions=False).post(
        BASE + "/calculate", content=payload, headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][-1] == "sale_price"
