from contextlib import contextmanager
import json
from pathlib import Path
from uuid import uuid4

from backend.services.personal_providers import ConfigStore, PersonalProvider
from backend.services.trade_ai_store import TradeAiStore
from backend.tests.unit.test_personal_providers import config


class Cursor:
    rowcount = 1
    def __init__(self, row): self.row, self.finished = row, None
    def execute(self, sql, args):
        if 'SET status=%s,result=' in sql: self.finished = args
    def fetchone(self): return self.row


class Products:
    def __init__(self, row): self.cursor = Cursor(row)
    @contextmanager
    def _transaction(self, **kwargs): yield self.cursor


def test_worker_resolves_owner_configuration_and_rejects_changed_revision(tmp_path, monkeypatch):
    monkeypatch.setenv('HAVEN_PROVIDER_CONFIG_DIR', str(tmp_path))
    owner = str(uuid4()); store = ConfigStore()
    revision = store.save(owner, config())['revision']
    request = json.loads((Path(__file__).resolve().parents[1] / 'fixtures/trade/gold_skus.json').read_text())['cases'][0]['request']
    row = {'id': str(uuid4()), 'actor_id': owner, 'provider_model': 'deepseek-chat', 'inputs': {
        'request_id': str(uuid4()), 'calculation': request, 'mode': 'model', '_provider_revision': revision}}
    captured = []
    monkeypatch.setattr('backend.services.trade_ai_store.prepare_context', lambda *a: {'documents': [], 'pool': [], 'readiness': {}})
    monkeypatch.setattr('backend.services.trade_ai_store.PolicyReleaseStore.eligible', lambda *a: [])
    def analyze(*args):
        provider = args[4]
        assert isinstance(provider, PersonalProvider)
        captured.append(provider.value['ai']['api_key'])
        return {}
    monkeypatch.setattr('backend.services.trade_ai_store.analyze', analyze)
    products = Products(row)
    assert TradeAiStore(products).process_next()
    assert captured == ['synthetic-personal-key']
    assert products.cursor.finished[0] == 'COMPLETED'
    store.reset(owner)
    assert TradeAiStore(products).process_next()
    assert products.cursor.finished[0] == 'FAILED'
    assert products.cursor.finished[2] == 'CONFIG_CHANGED'
    assert len(captured) == 1
