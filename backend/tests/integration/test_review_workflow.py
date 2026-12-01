"""Role, session and revision boundaries against the dedicated PostgreSQL database."""

import json
import os
from pathlib import Path
from uuid import uuid4

import psycopg2
import pytest
from fastapi.testclient import TestClient
from psycopg2.extras import Json

from backend.routers.v3.product_workspace import local_store
from backend.scripts.demo_haven import create_demo_app
from backend.services.product_store import ProductStore, WORKSPACE_ID
from backend.services.review_auth import ReviewAuth

BASE = '/api/v3/trade/workspace'
PASSWORD = 'test-password-for-local-review-123'


@pytest.fixture
def setup(monkeypatch):
    dsn = os.getenv('HAVEN_TEST_DSN')
    if not dsn:
        pytest.skip('Dedicated PostgreSQL database required')
    monkeypatch.setenv('HAVEN_REVIEW_ACCOUNTS', '1')
    store = ProductStore(dsn)
    auth = ReviewAuth(store)
    users = {role: auth.create_user({'role': 'admin'}, 't' + uuid4().hex, role, PASSWORD, role)
             for role in ('admin', 'reviewer', 'viewer')}
    other = auth.create_user({'role': 'admin'}, 't' + uuid4().hex, 'other', PASSWORD, 'reviewer')
    app = create_demo_app()
    app.dependency_overrides[local_store] = lambda: store
    clients = {role: TestClient(app) for role in users}
    clients['other'] = TestClient(app)
    for role, user in {**users, 'other': other}.items():
        response = clients[role].post(BASE + '/auth/login', json={'username': user['username'], 'password': PASSWORD})
        assert response.status_code == 200, response.text
    original = json.loads((Path(__file__).resolve().parents[1] / 'fixtures/trade/gold_skus.json').read_text(encoding='utf-8'))['cases'][0]['request']
    original['product']['sku'] = 'review-' + uuid4().hex
    original['product'].pop('hs_code_candidate')
    saved = clients['admin'].post(BASE + '/products', json={'profile': original['product']}).json()
    decision = clients['admin'].post(f"{BASE}/products/{saved['product_id']}/calculations", json={
        'product_version_id': saved['product_version_id'], 'as_of': '2026-11-16',
    })
    assert decision.status_code == 200, decision.text
    yield clients, users, saved, decision.json(), app, store
    for client in clients.values(): client.close()


def create_task(setup):
    clients, users, saved, result, app, store = setup
    response = clients['admin'].post(BASE + '/review-tasks', json={'snapshot_id': result['snapshot_id'], 'question': 'Check HS classification'})
    assert response.status_code == 200, response.text
    return response.json()


def assign(setup, task):
    clients, users, *_ = setup
    response = clients['admin'].post(f"{BASE}/review-tasks/{task['id']}/assign", json={
        'assignee_id': users['reviewer']['id'], 'expected_revision': task['revision'], 'note': 'Assigned to reviewer',
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_session_cookie_and_logout_expiry(setup):
    clients, users, saved, result, app, store = setup
    anonymous = TestClient(app)
    assert anonymous.get(BASE + '/review-tasks').status_code == 401
    login = anonymous.post(BASE + '/auth/login', json={'username': users['viewer']['username'], 'password': PASSWORD})
    cookie = login.headers['set-cookie'].lower()
    assert 'httponly' in cookie and 'samesite=strict' in cookie
    assert 'password' not in login.json()['user']
    assert anonymous.post(BASE + '/auth/logout').status_code == 200
    assert anonymous.get(BASE + '/review-tasks').status_code == 401
    with psycopg2.connect(store.dsn) as connection, connection.cursor() as cursor:
        cursor.execute('UPDATE public.trade_review_sessions SET expires_at=now()-interval \'1 second\' WHERE user_id=%s', (users['viewer']['id'],))
    assert clients['viewer'].get(BASE + '/review-tasks').status_code == 401


def test_roles_assignment_revision_and_no_calculation_override(setup):
    clients, users, saved, result, *_ = setup
    task = create_task(setup)
    assert 'MISSING_HS_CODE' in task['problem_codes']
    assert clients['viewer'].post(BASE + '/review-tasks', json={'snapshot_id': result['snapshot_id'], 'question': 'x'}).status_code == 403
    assert clients['reviewer'].get(f"{BASE}/review-tasks/{task['id']}").status_code == 404
    task = assign(setup, task)
    assert clients['other'].get(f"{BASE}/review-tasks/{task['id']}").status_code == 404
    assert clients['viewer'].get(f"{BASE}/review-tasks/{task['id']}").status_code == 200
    endpoint = f"{BASE}/review-tasks/{task['id']}/events"
    payload = {'expected_revision': task['revision'], 'status': 'IN_REVIEW', 'note': 'Checking evidence', 'materials': []}
    assert clients['viewer'].post(endpoint, json=payload).status_code == 403
    started = clients['reviewer'].post(endpoint, json=payload)
    assert started.status_code == 200, started.text
    assert clients['reviewer'].post(endpoint, json=payload).status_code == 409
    task = started.json()
    resolved = clients['reviewer'].post(endpoint, json={**payload, 'expected_revision': task['revision'], 'status': 'RESOLVED', 'note': 'Recorded only. HS still requires correction.'})
    assert resolved.status_code == 200, resolved.text
    frozen = clients['admin'].get(f"{BASE}/calculations/{result['snapshot_id']}").json()
    assert frozen['result']['status'] == 'MANUAL_REVIEW'
    assert frozen['result']['profit'] is None
    recalc = f"{BASE}/products/{saved['product_id']}/calculations"
    request = {'product_version_id': saved['product_version_id'], 'as_of': '2026-11-16', 'source_snapshot_id': result['snapshot_id']}
    assert clients['viewer'].post(recalc, json=request).status_code == 403
    assert clients['other'].post(recalc, json=request).status_code == 403
    repeated = clients['reviewer'].post(recalc, json=request)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()['status'] == 'MANUAL_REVIEW'
    assert repeated.json()['review_actor']['id'] == users['reviewer']['id']
    assert repeated.json()['snapshot_id'] != result['snapshot_id']


def test_state_material_and_legacy_write_guards(setup):
    clients, users, saved, result, *_ = setup
    task = assign(setup, create_task(setup))
    endpoint = f"{BASE}/review-tasks/{task['id']}/events"
    payload = {'expected_revision': task['revision'], 'status': 'RESOLVED', 'note': 'skip state', 'materials': []}
    assert clients['reviewer'].post(endpoint, json=payload).status_code == 422
    bad = {**payload, 'status': 'IN_REVIEW', 'materials': [{'kind': 'url', 'url': 'javascript:alert(1)'}]}
    assert clients['reviewer'].post(endpoint, json=bad).status_code == 422
    assert clients['admin'].post(f"{BASE}/calculations/{result['snapshot_id']}/review").status_code == 403
    assert clients['admin'].post(f"{BASE}/reviews/{uuid4()}/events", json={'status': 'RECORDED', 'note': 'x'}).status_code == 403
    assert clients['viewer'].get(BASE + '/auth/users').status_code == 403


def test_login_limit_and_session_tokens_are_not_stored_in_plaintext(setup):
    clients, users, saved, result, app, store = setup
    import hashlib
    token = clients['admin'].cookies.get('haven_review_session')
    with psycopg2.connect(store.dsn) as connection, connection.cursor() as cursor:
        cursor.execute('SELECT token_hash FROM public.trade_review_sessions WHERE token_hash=%s', (hashlib.sha256(token.encode()).hexdigest(),))
        assert cursor.fetchone()[0] != token
        cursor.execute("UPDATE public.trade_review_login_limits SET failures=9,window_start=now() WHERE workspace_id=%s AND bucket='login'", (WORKSPACE_ID,))
    try:
        attempt = {'username': users['admin']['username'], 'password': 'incorrect-password'}
        assert clients['admin'].post(BASE + '/auth/login', json=attempt).status_code == 401
        assert clients['admin'].post(BASE + '/auth/login', json=attempt).status_code == 429
    finally:
        with psycopg2.connect(store.dsn) as connection, connection.cursor() as cursor:
            cursor.execute("UPDATE public.trade_review_login_limits SET failures=0,window_start=now() WHERE workspace_id=%s AND bucket='login'", (WORKSPACE_ID,))
