"""Official intake/auth/checksum regression against the dedicated local test DB."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
import psycopg2
import pytest
from fastapi.testclient import TestClient

from backend.routers.v3.product_workspace import local_store
from backend.scripts.demo_haven import create_demo_app
from backend.services.official_policy_store import OfficialPolicyStore
from backend.services.product_store import ProductStore, StoreConflict, StoreValidationError
from backend.services.review_auth import ReviewAuth, AuthError

BASE = '/api/v3/trade/workspace/policy-data'
PASSWORD = 'local-intake-test-password-123'


@pytest.fixture
def intake(tmp_path, monkeypatch):
    dsn = os.getenv('HAVEN_TEST_DSN')
    if not dsn:
        pytest.skip('Dedicated local test DB required')
    monkeypatch.setenv('HAVEN_REVIEW_ACCOUNTS', '1')
    monkeypatch.setattr('backend.services.official_policy_store.SOURCE_DIRECTORY', tmp_path)
    store = ProductStore(dsn)
    service = OfficialPolicyStore(store)
    auth = ReviewAuth(store)
    users = {role: auth.create_user({'role': 'admin'}, 'src' + uuid4().hex, role, PASSWORD, role)
             for role in ('admin', 'reviewer', 'viewer')}
    raw = json.dumps([{'htsno': '8544.42.90', 'indent': '0', 'description': 'test-' + uuid4().hex,
                       'general': 'Free'}]).encode()
    result = service.ingest('us-hts-usb', raw, {'final_url': 'https://hts.usitc.gov/reststop/search?keyword=8544.42',
        'content_type': 'application/json', 'retrieved_at': datetime.now(timezone.utc).isoformat()})
    app = create_demo_app()
    app.dependency_overrides[local_store] = lambda: store
    clients = {role: TestClient(app) for role in users}
    for role, client in clients.items():
        assert client.post('/api/v3/trade/workspace/auth/login', json={'username': users[role]['username'], 'password': PASSWORD}).status_code == 200
    yield service, result, raw, clients, users, store, app
    for client in clients.values(): client.close()


def candidate_for(service, document_id):
    with service.products._transaction() as cursor:
        cursor.execute('SELECT * FROM public.trade_policy_candidates WHERE document_id=%s', (document_id,))
        return cursor.fetchone()


def test_intake_idempotency_failure_preserves_raw_and_immutable_history(intake):
    service, result, raw, clients, users, store, app = intake
    repeated = service.ingest('us-hts-usb', raw, {'final_url': 'https://hts.usitc.gov/', 'content_type': 'application/json',
        'retrieved_at': datetime.now(timezone.utc).isoformat()})
    assert repeated['document_id'] == result['document_id']
    with store._transaction() as cursor:
        cursor.execute('SELECT count(*) AS count FROM public.trade_policy_candidates WHERE document_id=%s', (result['document_id'],))
        assert cursor.fetchone()['count'] == 1
    service.failed_attempt('us-hts-usb', 'TimeoutException', '2026-11-20T08:00:00+00:00')
    current = next(row for row in service.list() if row['source_id'] == 'us-hts-usb')
    assert current['latest_attempt']['status'] == 'UNAVAILABLE'
    assert datetime.fromisoformat(current['latest_attempt']['retrieved_at']).astimezone(timezone.utc) == datetime(2026, 11, 20, 8, tzinfo=timezone.utc)
    assert current['document']['id'] == result['document_id']
    assert service.read_raw(current['document']) == raw
    with pytest.raises(psycopg2.Error):
        with store._transaction(write=True) as cursor:
            cursor.execute('DELETE FROM public.trade_policy_documents WHERE id=%s', (result['document_id'],))


def test_review_requires_identity_role_revision_and_real_archive(intake):
    service, result, raw, clients, users, store, app = intake
    candidate = candidate_for(service, result['document_id'])
    path = f"{BASE}/candidates/{candidate['id']}/review"
    body = {'expected_revision': 1, 'document_sha256': result['sha256'], 'status': 'SOURCE_CHECKED', 'note': 'Checked raw source only, classification remains unresolved.'}
    assert TestClient(app).post(path, json=body).status_code == 401
    assert clients['viewer'].post(path, json=body).status_code == 403
    checked = clients['reviewer'].post(path, json=body)
    assert checked.status_code == 200, checked.text
    assert checked.json()['usable_for_calculation'] is False
    assert clients['admin'].post(path, json=body).status_code == 409
    listing = clients['viewer'].get(BASE).json()
    row = next(row for row in listing['sources'] if row['source_id'] == 'us-hts-usb')
    assert row['candidates'][0]['events'][0]['actor_name'] == 'reviewer'
    archive = clients['viewer'].get(f"{BASE}/documents/{result['document_id']}/raw")
    assert archive.status_code == 200 and archive.content == raw
    assert archive.headers['x-document-sha256'] == result['sha256']
    (service.directory / f"us-hts-usb-{result['sha256']}.bin").write_bytes(b'changed')
    assert clients['admin'].post(path, json={**body, 'expected_revision': 2}).status_code == 422
    assert clients['viewer'].get(f"{BASE}/documents/{result['document_id']}/raw").status_code == 422


def test_source_check_never_calculates_with_unpublished_or_demo_rules(intake):
    service, result, raw, clients, users, store, app = intake
    inputs = json.loads((Path(__file__).resolve().parents[1] / 'fixtures/trade/gold_skus.json').read_text(encoding='utf-8'))['cases'][0]['request']
    response = clients['viewer'].post(BASE + '/check', json=inputs)
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'NOT_COMPUTABLE'
    assert response.json()['calculation_dataset'] == 'unchanged'
    assert 'profit' not in response.json()
    assert 'EXACT_CLASSIFICATION_REQUIRED' in [row['code'] for row in response.json()['blockers']]


def test_archive_and_metadata_cannot_escape_the_official_source_scope(intake):
    service, result, raw, clients, users, store, app = intake
    document = service.get_document(result['document_id'])
    with pytest.raises(StoreValidationError):
        service.read_raw({**document, 'source_id': '../outside'})
    with pytest.raises(StoreValidationError):
        service.ingest('us-hts-usb', raw, {'final_url': 'https://untrusted.example/file', 'retrieved_at': '2026-11-21'})
    with pytest.raises(StoreValidationError):
        service.ingest('us-hts-usb', raw, {'final_url': 'https://hts.usitc.gov/', 'sha256': '0' * 64, 'retrieved_at': '2026-11-21'})
