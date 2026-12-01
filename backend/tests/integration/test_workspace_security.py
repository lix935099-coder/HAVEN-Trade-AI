"""Security regressions using the existing isolated test database and accounts."""
import json
from uuid import uuid4

from fastapi.testclient import TestClient
from backend.tests.integration.test_review_workflow import setup, BASE, PASSWORD


def test_workspace_requires_login_and_viewer_cannot_write(setup):
    clients, users, saved, result, app, store = setup
    anonymous = TestClient(app)
    paths = ['/products', '/calculations', f"/calculations/{result['snapshot_id']}/evidence", '/policy-sources']
    for path in paths:
        assert anonymous.get(BASE + path).status_code == 401
        assert clients['viewer'].get(BASE + path).status_code == 200
    body = {'profile': saved['profile']} if 'profile' in saved else {'profile': {}}
    assert anonymous.post(BASE + '/products', json=body).status_code == 401
    assert clients['viewer'].post(BASE + '/products', json=body).status_code == 403
    assert clients['viewer'].post(f"{BASE}/products/{saved['product_id']}/calculations", json={
        'product_version_id': saved['product_version_id'], 'as_of': '2026-11-16'}).status_code == 403
    # The dedicated official-policy tests cover its valid read-only POST body.
    assert anonymous.post(BASE + '/policy-data/check', json={}).status_code == 401


def test_password_change_requires_current_password_and_revokes_every_session(setup):
    clients, users, saved, result, app, store = setup
    user = users['viewer']
    second = TestClient(app)
    assert second.post(BASE + '/auth/login', json={'username': user['username'], 'password': PASSWORD}).status_code == 200
    endpoint = BASE + '/auth/password'
    assert clients['viewer'].post(endpoint, json={'current_password': 'wrong', 'new_password': PASSWORD + '-new'}).status_code == 401
    assert second.get(BASE + '/calculations').status_code == 200
    changed = clients['viewer'].post(endpoint, json={'current_password': PASSWORD, 'new_password': PASSWORD + '-new'})
    assert changed.status_code == 200
    for client in (second, clients['viewer']):
        assert client.get(BASE + '/calculations').status_code == 401
    assert second.post(BASE + '/auth/login', json={'username': user['username'], 'password': PASSWORD}).status_code == 401
    assert second.post(BASE + '/auth/login', json={'username': user['username'], 'password': PASSWORD + '-new'}).status_code == 200


def test_admin_disable_reset_and_security_audit(setup):
    clients, users, saved, result, app, store = setup
    target = users['reviewer']
    endpoint = BASE + '/auth/users/' + target['id']
    assert clients['viewer'].patch(endpoint, json={'active': False}).status_code == 403
    assert clients['admin'].patch(endpoint, json={'active': False}).status_code == 200
    assert clients['reviewer'].get(BASE + '/calculations').status_code == 401
    assert clients['reviewer'].post(BASE + '/auth/login', json={'username': target['username'], 'password': PASSWORD}).status_code == 401
    assert clients['admin'].patch(endpoint, json={'active': True}).status_code == 200
    assert clients['reviewer'].get(BASE + '/calculations').status_code == 401
    reset = clients['admin'].post(endpoint + '/reset-password', json={'new_password': PASSWORD + '-reset'})
    assert reset.status_code == 200
    assert clients['reviewer'].post(BASE + '/auth/login', json={'username': target['username'], 'password': PASSWORD + '-reset'}).status_code == 200
    audit = clients['admin'].get(BASE + '/auth/security-events')
    assert audit.status_code == 200
    rows = [row for row in audit.json()['events'] if row['target_id'] == target['id']]
    assert {'ACCOUNT_DISABLED', 'ACCOUNT_ENABLED', 'PASSWORD_RESET'} <= {row['event_type'] for row in rows}
    assert PASSWORD not in json.dumps(rows) and 'password_hash' not in json.dumps(rows)
    assert clients['viewer'].get(BASE + '/auth/security-events').status_code == 403
    assert clients['admin'].patch(BASE + '/auth/users/' + str(uuid4()), json={'active': False}).status_code == 404


def test_cannot_disable_last_active_administrator(setup):
    clients, users, saved, result, app, store = setup
    # Serialize and roll back fixture-only changes so historical test accounts survive.
    from backend.services.review_auth import ReviewAuth, AuthError
    from backend.services.product_store import WORKSPACE_ID
    import pytest
    with store._transaction() as c:
        c.execute("SELECT id FROM public.trade_review_users WHERE workspace_id=%s AND role='admin' AND active AND id<>%s", (WORKSPACE_ID, users['admin']['id']))
        other_ids = [str(row['id']) for row in c.fetchall()]
    try:
        with store._transaction(write=True) as c:
            c.execute("UPDATE public.trade_review_users SET active=false WHERE workspace_id=%s AND role='admin' AND id<>%s", (WORKSPACE_ID, users['admin']['id']))
        with pytest.raises(AuthError) as error:
            ReviewAuth(store).set_active(users['admin'], users['admin']['id'], False)
        assert error.value.status == 409
    finally:
        with store._transaction(write=True) as c:
            c.execute('UPDATE public.trade_review_users SET active=true WHERE id=ANY(%s::uuid[])', (other_ids,))
