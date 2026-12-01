"""Real PostgreSQL regression tests for product history through normal HTTP routes."""

import json
import os
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from backend.routers.v3.product_workspace import local_store
from backend.scripts.demo_haven import create_demo_app
from backend.services.product_store import ProductStore

BASE = '/api/v3/trade/workspace'
FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/trade'


@pytest.fixture
def client():
    dsn = os.getenv('HAVEN_TEST_DSN')
    if not dsn:
        pytest.skip('Dedicated PostgreSQL test database required')
    app = create_demo_app()
    app.dependency_overrides[local_store] = lambda: ProductStore(dsn)
    with TestClient(app) as http:
        yield http


def source(case=0):
    request = json.loads((FIXTURES / 'gold_skus.json').read_text(encoding='utf-8'))['cases'][case]['request']
    request['product']['sku'] = f'api-test-{uuid4()}'
    return request


@pytest.mark.parametrize(('case', 'profit'), [(0, '45.50'), (1, '47.00')])
def test_saved_versions_roundtrip_frozen_history_and_exports(client, case, profit):
    inputs = source(case)
    saved_response = client.post(BASE + '/products', json={'profile': inputs['product']})
    assert saved_response.status_code == 200, saved_response.text
    saved = saved_response.json()
    endpoint = f"{BASE}/products/{saved['product_id']}/calculations"
    decision = client.post(endpoint, json={'product_version_id': saved['product_version_id'], 'as_of': inputs['as_of']})
    assert decision.status_code == 200, decision.text
    result = decision.json()
    assert result['status'] == 'COMPUTED'
    assert result['profit']['contribution_profit']['amount'] == profit
    snapshot_id = result['snapshot_id']
    stored = client.get(f'{BASE}/calculations/{snapshot_id}').json()
    assert stored['result'] == result
    assert stored['product_id'] == saved['product_id']
    for kind in ('json', 'html', 'zip'):
        exported = client.get(f'{BASE}/calculations/{snapshot_id}/evidence?format={kind}')
        assert exported.status_code == 200
        if kind == 'json':
            assert exported.json() == result['evidence_pack']
        if kind == 'zip':
            with ZipFile(BytesIO(exported.content)) as archive:
                assert json.loads(archive.read('evidence_pack.json'))['snapshot_id'] == snapshot_id
    conflict = client.post(BASE + '/products', json={'profile': {**inputs['product'], 'purchase_cost': '21'}})
    assert conflict.status_code == 409
    new = client.patch(f"{BASE}/products/{saved['product_id']}/variants/{saved['destination_key']}", json={
        'profile': {**inputs['product'], 'purchase_cost': '21'},
        'expected_product_version_id': saved['product_version_id'],
    })
    assert new.status_code == 200, new.text
    assert new.json()['business_version_no'] == 2
    current = client.get(f"{BASE}/products/{saved['product_id']}/variants/{saved['destination_key']}")
    assert current.status_code == 200
    assert current.json()['product_version_id'] == new.json()['product_version_id']
    assert client.get(f'{BASE}/calculations/{snapshot_id}').json() == stored


def test_postgres_snapshot_read_uses_frozen_evidence(client):
    import psycopg2
    from backend.services.policy_repository import PostgresPolicyRepository
    from backend.routers.v3.trade_decision import get_policy_repository
    inputs = source()
    saved = client.post(BASE + '/products', json={'profile': inputs['product']}).json()
    result = client.post(f"{BASE}/products/{saved['product_id']}/calculations", json={
        'product_version_id': saved['product_version_id'], 'as_of': inputs['as_of'],
    }).json()

    class ReadOnly:
        def fetchone(self, sql, params):
            with psycopg2.connect(os.environ['HAVEN_TEST_DSN']) as connection:
                with connection.cursor() as cursor:
                    cursor.execute(sql, params)
                    return cursor.fetchone()

    client.app.dependency_overrides[get_policy_repository] = lambda: PostgresPolicyRepository(ReadOnly())
    exported = client.get(f"/api/v3/trade/calculations/{result['snapshot_id']}/evidence")
    assert exported.status_code == 404
    protected = client.get(f"{BASE}/calculations/{result['snapshot_id']}/evidence")
    assert protected.status_code == 200
    assert protected.json() == result['evidence_pack']


def test_review_note_does_not_override_missing_hs_and_recalculation_preserves_source(client):
    inputs = source()
    inputs['product'].pop('hs_code_candidate')
    saved = client.post(BASE + '/products', json={'profile': inputs['product']}).json()
    endpoint = f"{BASE}/products/{saved['product_id']}/calculations"
    body = {'product_version_id': saved['product_version_id'], 'as_of': inputs['as_of']}
    result = client.post(endpoint, json=body).json()
    assert result['status'] == 'MANUAL_REVIEW'
    review_response = client.post(f"{BASE}/calculations/{result['snapshot_id']}/review")
    assert review_response.status_code == 200, review_response.text
    review = review_response.json()
    recorded = client.post(f"{BASE}/reviews/{review['id']}/events", json={
        'status': 'RECORDED', 'note': 'HS candidate still needs a qualified classification review.',
        'source_refs': ['operator-local-note'],
    })
    assert recorded.status_code == 200, recorded.text
    repeated = client.post(endpoint, json={**body, 'source_snapshot_id': result['snapshot_id']})
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()['status'] == 'MANUAL_REVIEW'
    assert repeated.json()['snapshot_id'] != result['snapshot_id']
    snapshot = client.get(f"{BASE}/calculations/{repeated.json()['snapshot_id']}").json()
    assert snapshot['source_snapshot_id'] == result['snapshot_id']
    assert client.get(f"{BASE}/calculations/{result['snapshot_id']}").json()['result'] == result


def test_no_product_or_snapshot_exists_exposure(client):
    response = client.get(f'{BASE}/calculations/{uuid4()}')
    assert response.status_code == 404
    response = client.post(BASE + '/products', json={'profile': {}})
    assert response.status_code == 422


def test_workspace_is_disabled_and_remote_requests_are_rejected(monkeypatch):
    monkeypatch.delenv('HAVEN_PRODUCT_WORKSPACE', raising=False)
    with TestClient(create_demo_app()) as http:
        assert http.get(BASE + '/products').status_code == 503
    monkeypatch.setenv('HAVEN_PRODUCT_WORKSPACE', '1')
    with TestClient(create_demo_app(), client=('203.0.113.2', 1)) as http:
        assert http.get(BASE + '/products').status_code == 403
    with TestClient(create_demo_app()) as http:
        assert http.get(BASE + '/products', headers={'origin': 'https://untrusted.example'}).status_code == 403


def test_bound_scenario_validation_and_market_specific_review_lineage(client):
    us = source()
    first = client.post(BASE + '/products', json={'profile': us['product']}).json()
    endpoint = f"{BASE}/products/{first['product_id']}"
    assert client.post(endpoint + '/calculations', json={
        'product_version_id': first['product_version_id'], 'as_of': 'invalid-date',
    }).status_code == 422
    assert client.post(endpoint + '/scenarios', json={
        'product_version_id': first['product_version_id'], 'parameters': {},
    }).status_code == 422
    scenario = client.post(endpoint + '/scenarios', json={
        'product_version_id': first['product_version_id'],
        'parameters': {'baseline_as_of': '2026-11-16', 'scenario_as_of': '2026-11-16',
                       'constraints': {'max_price_increase': '0.1'}, 'adjustments': {'duty_rate': '0.20'}},
    })
    assert scenario.status_code == 200, scenario.text
    assert scenario.json()['comparison']['baseline']['profit']['contribution_profit']['amount'] == '45.50'
    de = source(1)['product']
    de['sku'] = us['product']['sku']
    second = client.post(BASE + '/products', json={'profile': de}).json()
    assert second['product_id'] == first['product_id']
    cross_market = client.post(endpoint + '/calculations', json={
        'product_version_id': second['product_version_id'], 'as_of': '2026-11-16',
        'source_snapshot_id': scenario.json()['snapshot_id'],
    })
    assert cross_market.status_code == 422
