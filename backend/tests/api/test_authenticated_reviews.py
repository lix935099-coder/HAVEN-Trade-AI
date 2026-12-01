from fastapi.testclient import TestClient
from backend.main import create_app


def test_review_auth_status_disabled_without_flag(monkeypatch):
    monkeypatch.delenv('HAVEN_REVIEW_ACCOUNTS', raising=False)
    response = TestClient(create_app()).get('/api/v3/trade/workspace/auth/status')
    assert response.status_code == 200
    assert response.json() == {'enabled': False, 'bootstrap_required': False, 'user': None}
