from uuid import uuid4
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.routers.v3.personal_providers import router
from backend.routers.v3.authenticated_reviews import require_actor
from backend.services.personal_providers import ConfigStore


def test_configuration_routes_isolate_users_and_never_echo_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv('HAVEN_PROVIDER_CONFIG_DIR', str(tmp_path))
    app = FastAPI(); app.include_router(router)
    actor = {'id': str(uuid4()), 'role': 'reviewer'}
    app.dependency_overrides[require_actor] = lambda: actor
    client = TestClient(app); base = '/api/v3/trade/workspace/provider-config'
    body = {'ai': {'provider': 'deepseek', 'base_url': 'https://api.deepseek.com', 'model': 'deepseek-chat', 'api_key': 'private-test-value'}}
    saved = client.put(base, json=body)
    assert saved.status_code == 200 and 'private-test-value' not in saved.text
    assert client.get(base).json()['personal']
    body['ai']['provider'] = 'not-a-provider'
    invalid = client.put(base, json=body)
    assert invalid.status_code == 422 and 'private-test-value' not in invalid.text
    owner = actor['id']; actor['id'] = str(uuid4())
    assert not client.get(base).json()['personal']
    assert client.delete(base).status_code == 200
    assert ConfigStore(tmp_path).get(owner) is not None
    actor['role'] = 'viewer'
    assert client.put(base, json={}).status_code == 403
    def signed_out(): raise HTTPException(401, 'Sign in')
    app.dependency_overrides[require_actor] = signed_out
    assert client.get(base).status_code == 401
