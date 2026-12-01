from types import SimpleNamespace
from unittest.mock import Mock

import psycopg2
import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.routers import capabilities as api
from backend.routers.v3.trade_decision import get_policy_repository
from backend.scripts.demo_haven import create_demo_app
from backend.services.policy_repository import InMemoryPolicyRepository, PostgresPolicyRepository
from core import ark_client
from database.pg_client import PgDsn


@pytest.fixture(autouse=True)
def local_only(monkeypatch):
    monkeypatch.setattr(api, "pg_is_configured", lambda: False)
    monkeypatch.setattr(api.settings, "ark_api_key", None)
    monkeypatch.setattr(ark_client, "_last_provider_result", None)


def test_demo_reports_live_repository_separately_from_dependencies():
    client = TestClient(create_demo_app())
    assert client.get("/health").json()["status"] == "healthy"
    response = client.get("/capabilities")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "application_mode": "demo", "policy_dataset": "simulated",
        "policy_dataset_version": "haven-demo.v1", "policy_rules_available": True,
        "storage_type": "memory", "database_status": "not_configured",
        "ai_configured": False, "ai_available": False,
        "supported_features": ["product_import", "trade_calculation", "scenario_comparison", "evidence_export"],
        "unavailable_features": ["market_insight", "session_history"], "unverified_features": [],
    }


def test_empty_standard_repository_still_accepts_imports():
    app = create_app()
    app.dependency_overrides[get_policy_repository] = lambda: InMemoryPolicyRepository()
    caps = TestClient(app).get("/capabilities").json()
    assert caps["application_mode"] == "standard" and caps["policy_dataset"] == "unspecified"
    assert not caps["policy_rules_available"] and caps["supported_features"] == ["product_import"]


def test_ai_readiness_follows_actual_provider_events_and_expires(monkeypatch):
    key = "synthetic-test-credential"
    monkeypatch.setattr(api.settings, "ark_api_key", key)
    transport = Mock()
    monkeypatch.setattr(ark_client, "Ark", lambda **kw: transport)
    clock = [1000.]
    monkeypatch.setattr(ark_client, "monotonic", lambda: clock[0])
    client = TestClient(create_demo_app())

    def status():
        response = client.get("/capabilities")
        assert key not in response.text
        return response.json()

    initial = status()
    assert initial["ai_configured"] and initial["ai_available"] is None
    assert "market_insight" in initial["unverified_features"]
    transport.responses.create.assert_not_called()
    wrapper = ark_client.ArkClientWrapper()
    transport.responses.create.return_value = [SimpleNamespace(type="response.completed")]
    list(wrapper.create_response_stream_v2([]))
    assert status()["ai_available"] is True
    transport.responses.create.return_value = [SimpleNamespace(type="response.failed")]
    list(wrapper.create_response_stream_v2([]))
    assert status()["ai_available"] is False
    assert "market_insight" in status()["unavailable_features"]
    clock[0] += 301
    assert status()["ai_available"] is None
    assert transport.responses.create.call_count == 2


def test_disconnected_database_is_not_ready_or_disclosed(monkeypatch):
    app = create_app()
    app.dependency_overrides[get_policy_repository] = lambda: PostgresPolicyRepository(None)
    pg = Mock()
    pg.execute.side_effect = psycopg2.OperationalError("example-private-server and password")
    monkeypatch.setattr(api, "pg_is_configured", lambda: True)
    monkeypatch.setattr(api, "load_pg_dsn_from_env", lambda: PgDsn("u", "secret", "h", 5432, "db"))
    monkeypatch.setattr(api, "PgClient", lambda dsn: pg)
    client = TestClient(app)
    response = client.get("/capabilities")
    assert response.status_code == 200 and "private-server" not in response.text and "secret" not in response.text
    data = response.json()
    assert data["storage_type"] == "postgres" and data["database_status"] == "unavailable"
    assert not data["supported_features"] and client.get("/health").status_code == 200
    pg.close.assert_called_once()


def test_connected_database_does_not_imply_all_features(monkeypatch):
    app = create_app()
    app.dependency_overrides[get_policy_repository] = lambda: PostgresPolicyRepository(None)
    monkeypatch.setattr(api, "check_database", lambda **kw: api.DatabaseChecks(
        "connected", import_products=True, history=True,
    ))
    data = TestClient(app).get("/capabilities").json()
    assert data["supported_features"] == ["product_import", "session_history"]
    assert "trade_calculation" in data["unavailable_features"]
