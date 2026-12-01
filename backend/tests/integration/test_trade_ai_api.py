"""AI workflow with explicit fake providers; never sends production model calls."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
from types import SimpleNamespace
import pytest
import psycopg2
from backend.tests.integration.test_official_policy_data import intake
from backend.services.trade_ai_store import TradeAiStore
from backend.services.trade_ai_engine import AiFailure

BASE = '/api/v3/trade/workspace/trade-ai'


def request_body(document_id, mode='offline'):
    calculation = json.loads((Path(__file__).resolve().parents[1] / 'fixtures/trade/gold_skus.json').read_text(encoding='utf-8'))['cases'][0]['request']
    return {'request_id': str(uuid4()), 'calculation': calculation, 'mode': mode,
            'additional_facts': 'USB-C to USB-A, 5V, data and charging', 'document_ids': [document_id]}


class FakeProvider:
    def __init__(self): self.calls = []
    def complete(self, messages):
        self.calls.append(messages)
        schema = json.loads(messages[1]['content'])['output_schema']
        result = {'attributes': [], 'missing_information': ['connector verification'], 'hs_candidate_ids': []} if 'attributes' in schema['properties'] else {'findings': []}
        return json.dumps(result), {'prompt_tokens': 10, 'completion_tokens': 10}


def test_offline_history_permissions_and_business_tables_unchanged(intake):
    service, document, raw, clients, users, store, app = intake
    body = request_body(document['document_id'])
    with store._transaction() as c:
        c.execute('SELECT (SELECT count(*) FROM public.trade_products) AS products,(SELECT count(*) FROM public.trade_policy_packages) AS packages,(SELECT count(*) FROM public.trade_policy_candidate_events) AS events')
        before = dict(c.fetchone())
    assert clients['viewer'].post(BASE + '/runs', json=body).status_code == 403
    response = clients['reviewer'].post(BASE + '/runs', json=body)
    assert response.status_code == 202, response.text
    queued = response.json()
    assert queued['status'] == 'QUEUED'
    assert TradeAiStore(store).process_next()
    run = clients['reviewer'].get(BASE + '/runs/' + queued['id']).json()
    assert run['status'] == 'COMPLETED' and run['result']['method'] == 'deterministic_rules'
    assert run['result']['usable_for_calculation'] is False
    assert clients['viewer'].get(BASE + '/runs/' + run['id']).status_code == 200
    assert run['id'] in [row['id'] for row in clients['reviewer'].get(BASE + '/runs').json()['runs']]
    with store._transaction() as c:
        c.execute('SELECT (SELECT count(*) FROM public.trade_products) AS products,(SELECT count(*) FROM public.trade_policy_packages) AS packages,(SELECT count(*) FROM public.trade_policy_candidate_events) AS events')
        assert dict(c.fetchone()) == before
    with pytest.raises(psycopg2.Error):
        with store._transaction(write=True) as c: c.execute("UPDATE public.trade_ai_runs SET error_code='changed' WHERE id=%s", (run['id'],))


def test_model_calls_are_idempotent_and_do_not_send_financial_fields(intake):
    service, document, raw, clients, users, store, app = intake
    provider = FakeProvider()
    body = request_body(document['document_id'], 'model')
    first = clients['reviewer'].post(BASE + '/runs', json=body).json()
    second = clients['reviewer'].post(BASE + '/runs', json=body).json()
    assert first['status'] == 'QUEUED' and first['id'] == second['id'] and not provider.calls
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(lambda _: TradeAiStore(store).process_next(provider), range(2)))
    assert sorted(claims) == [False, True]
    assert clients['reviewer'].get(BASE + '/runs/' + first['id']).json()['status'] == 'COMPLETED'
    assert not TradeAiStore(store).process_next(provider)
    assert len(provider.calls) == 2
    sent = json.dumps(provider.calls)
    assert 'purchase_cost' not in sent and 'sale_price' not in sent
    body['additional_facts'] += ' changed'
    assert clients['reviewer'].post(BASE + '/runs', json=body).status_code == 409
    assert len(provider.calls) == 2


def test_failed_model_is_recorded_and_never_silently_becomes_offline(intake):
    service, document, raw, clients, users, store, app = intake
    class Bad:
        def complete(self, messages): return '{"approved":true,"secret":"not-stored"}', {}
    response = clients['reviewer'].post(BASE + '/runs', json=request_body(document['document_id'], 'model'))
    assert TradeAiStore(store).process_next(Bad())
    detail = clients['reviewer'].get(BASE + '/runs/' + response.json()['id'])
    run = detail.json()
    assert run['status'] == 'FAILED' and run['error_code'] == 'INVALID_MODEL_OUTPUT'
    assert run['result']['method'] == 'ark_model' and run['result']['steps'][0]['status'] == 'FAILED'
    assert 'not-stored' not in detail.text


def test_missing_key_and_unreadable_archive_are_explicit(intake, monkeypatch):
    service, document, raw, clients, users, store, app = intake
    monkeypatch.setattr('backend.services.trade_ai_provider.settings', lambda: SimpleNamespace(ark_api_key=None, ark_base_url='https://ark.cn-beijing.volces.com/api/v3', default_model='test-model'))
    assert clients['admin'].get(BASE + '/status').json()['configured'] is False
    response = clients['admin'].post(BASE + '/runs', json=request_body(document['document_id'], 'model'))
    assert TradeAiStore(store).process_next()
    assert clients['admin'].get(BASE + '/runs/' + response.json()['id']).json()['error_code'] == 'PROVIDER_NOT_CONFIGURED'
    (service.directory / f"us-hts-usb-{document['sha256']}.bin").write_bytes(b'changed')
    queued = clients['admin'].post(BASE + '/runs', json=request_body(document['document_id'])).json()
    assert TradeAiStore(store).process_next()
    assert clients['admin'].get(BASE + '/runs/' + queued['id']).json()['error_code'] == 'SOURCE_CONTEXT_FAILED'


def test_other_reviewer_cannot_read_a_private_run(intake):
    service, document, raw, clients, users, store, app = intake
    run = clients['admin'].post(BASE + '/runs', json=request_body(document['document_id'])).json()
    assert clients['reviewer'].get(BASE + '/runs/' + run['id']).status_code == 404
    assert TradeAiStore(store).process_next()


def test_interrupted_run_expires_only_when_worker_checks(intake):
    service, document, raw, clients, users, store, app = intake
    run = clients['admin'].post(BASE + '/runs', json=request_body(document['document_id'])).json()
    path = BASE + '/runs/' + run['id']
    with store._transaction(write=True) as cursor:
        cursor.execute("""UPDATE public.trade_ai_runs SET status='RUNNING', phase='PREPARING',
            run_deadline=now()-interval '1 second' WHERE id=%s""", (run['id'],))
    assert clients['admin'].get(path).json()['status'] == 'RUNNING'
    TradeAiStore(store).expire_runs()
    detail = clients['admin'].get(path).json()
    assert detail['status'] == 'FAILED'
    assert detail['error_code'] == 'RUN_INTERRUPTED'
    assert detail['finished_at']
