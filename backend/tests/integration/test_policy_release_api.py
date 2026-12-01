"""Synthetic package lifecycle in the isolated test DB; no real rule approval."""

from uuid import UUID
import pytest
import psycopg2
from fastapi import HTTPException
from backend.tests.integration.test_official_policy_data import intake, candidate_for
from backend.tests.unit.test_policy_release import draft
from backend.tests.unit.test_product_store import profile
from backend.services.policy_release_model import RulePackage
from backend.services.policy_release_store import PolicyReleaseStore
from backend.routers.v3.policy_releases import ReleaseSnapshotWriter
from backend.routers.v3.trade_decision import calculate
from backend.schemas.v3.trade import CalculationRequest

BASE = '/api/v3/trade/workspace/policy-releases'


def prepared(intake, author='reviewer'):
    sources, document, raw, clients, users, store, app = intake
    candidate = candidate_for(sources, document['document_id'])
    sources.review(users['reviewer'], str(candidate['id']), 1, document['sha256'], 'SOURCE_CHECKED', 'Synthetic source check for isolated software tests.')
    payload = draft()
    for component in payload['components']: component['candidate_ids'] = [str(candidate['id'])]
    payload['components'][0]['rate'] = '0'
    response = clients[author].post(BASE, json=payload)
    assert response.status_code == 200, response.text
    assert response.json()['issues'] == []
    return response.json(), clients, users, store, payload, sources, document, candidate


def publish(clients, package):
    path = f"{BASE}/{package['id']}/events"
    assert clients['reviewer'].post(path, json={'expected_revision': 1, 'status': 'IN_REVIEW', 'note': 'Submit synthetic bounded test package.'}).status_code == 200
    response = clients['admin'].post(path, json={'expected_revision': 2, 'status': 'PUBLISHED', 'note': 'Independent synthetic test approval only.'})
    assert response.status_code == 200, response.text
    return response.json()


def test_independent_publication_scope_withdrawal_and_frozen_history(intake):
    package, clients, users, store, payload, *_ = prepared(intake)
    path = f"{BASE}/{package['id']}"
    assert clients['viewer'].post(path + '/events', json={'expected_revision': 1, 'status': 'IN_REVIEW', 'note': 'not permitted'}).status_code == 403
    release = publish(clients, package)
    saved = store.save_product({**profile('release-' + package['id']), 'hs_code_candidate': '8544429090'})
    body = {'product_id': saved['product_id'], 'product_version_id': saved['product_version_id'], 'as_of': '2026-11-16'}
    available = clients['viewer'].post('/api/v3/trade/workspace/policy-data/check', json={'product': saved['profile'], 'as_of': body['as_of']}).json()
    assert package['id'] in [item['id'] for item in available['eligible_releases']]
    assert 'RULESET_NOT_PUBLISHED' not in [item['code'] for item in available['blockers']]
    assert clients['reviewer'].post(path + '/calculations', json={**body, 'as_of': '2027-01-01'}).status_code == 422
    result = clients['reviewer'].post(path + '/calculations', json=body)
    assert result.status_code == 200, result.text
    result = result.json()
    assert result['status'] == 'COMPUTED' and result['tax']['coverage']['complete'] is True
    assert result['evidence_pack']['policy_release']['id'] == package['id']
    assert result['evidence_pack']['policy_release']['publication']['actor_id'] == users['admin']['id']
    assert result['calculation_actor']['id'] == users['reviewer']['id']
    assert result['evidence_pack']['policy_dataset']['source_kind'] == 'curated'
    withdrawn = clients['admin'].post(path + '/events', json={'expected_revision': 3, 'status': 'WITHDRAWN', 'note': 'Synthetic withdrawal regression.'})
    assert withdrawn.status_code == 200
    after = clients['viewer'].post('/api/v3/trade/workspace/policy-data/check', json={'product': saved['profile'], 'as_of': body['as_of']}).json()
    assert package['id'] not in [item['id'] for item in after['eligible_releases']]
    assert clients['reviewer'].post(path + '/calculations', json=body).status_code == 409
    assert store.get_snapshot(result['snapshot_id'])['result'] == result
    export = clients['viewer'].get(f"/api/v3/trade/workspace/calculations/{result['snapshot_id']}/evidence")
    assert export.json() == result['evidence_pack']
    html = clients['viewer'].get(f"/api/v3/trade/workspace/calculations/{result['snapshot_id']}/evidence?format=html")
    assert 'Reviewed rule package and publication' in html.text and package['id'] in html.text


def test_author_cannot_self_publish_and_revisions_conflict(intake):
    package, clients, users, store, payload, *_ = prepared(intake, author='admin')
    path = f"{BASE}/{package['id']}/events"
    assert clients['admin'].post(path, json={'expected_revision': 1, 'status': 'IN_REVIEW', 'note': 'Synthetic submit.'}).status_code == 200
    assert clients['admin'].post(path, json={'expected_revision': 2, 'status': 'PUBLISHED', 'note': 'Self approval denied.'}).status_code == 403
    assert clients['reviewer'].post(path, json={'expected_revision': 1, 'status': 'REJECTED', 'note': 'Stale revision.'}).status_code == 409


def test_incomplete_and_changed_source_packages_cannot_be_submitted(intake):
    package, clients, users, store, payload, sources, document, candidate = prepared(intake)
    payload['additional_measures_resolved'] = False
    payload['components'][0]['rate'] = '0.276'
    draft_response = clients['reviewer'].post(BASE, json=payload)
    codes = {item['code'] for item in draft_response.json()['issues']}
    assert {'ADDITIONAL_MEASURES_UNRESOLVED', 'RATE_SOURCE_MISSING'} <= codes
    assert clients['reviewer'].post(f"{BASE}/{draft_response.json()['id']}/events", json={'expected_revision': 1, 'status': 'IN_REVIEW', 'note': 'Blocked incomplete test.'}).status_code == 422
    sources.review(users['admin'], str(candidate['id']), 2, document['sha256'], 'REJECTED', 'Synthetic later rejection.')
    assert clients['reviewer'].post(f"{BASE}/{package['id']}/events", json={'expected_revision': 1, 'status': 'IN_REVIEW', 'note': 'Source changed.'}).status_code == 422


def test_withdrawal_before_commit_prevents_a_new_snapshot(intake):
    package, clients, users, store, *_ = prepared(intake)
    publish(clients, package)
    service = PolicyReleaseStore(store)
    release, repository = service.active(users['reviewer'], package['id'])
    saved = store.save_product({**profile('race-' + package['id']), 'hs_code_candidate': '8544429090'})
    request = CalculationRequest.model_validate({'product': saved['profile'], 'as_of': '2026-11-16'})
    result = calculate(request, repository, 'result')
    writer = ReleaseSnapshotWriter(repository, store, saved, release, users['reviewer'])
    service.transition(users['admin'], package['id'], 3, 'WITHDRAWN', 'Synthetic race withdrawal.')
    with pytest.raises(HTTPException) as error:
        writer.save_snapshot(result.snapshot_id, request.as_of, request.model_dump(mode='json'), repository.list_policy_candidates(request.product.market), result.model_dump(mode='json'))
    assert error.value.status_code == 409
    assert store.list_snapshots(product_id=saved['product_id']) == []


def test_package_content_and_audit_are_immutable(intake):
    package, clients, users, store, *_ = prepared(intake)
    for sql in ("UPDATE public.trade_policy_packages SET payload='{}' WHERE id=%s",
                'DELETE FROM public.trade_policy_packages WHERE id=%s',
                'DELETE FROM public.trade_policy_package_events WHERE package_id=%s'):
        with pytest.raises(psycopg2.Error):
            with store._transaction(write=True) as cursor: cursor.execute(sql, (package['id'],))
