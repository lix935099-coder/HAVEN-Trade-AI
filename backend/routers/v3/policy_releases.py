"""Explicit local rule-package publication, withdrawal and bound calculation."""

from datetime import date
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field
from .product_workspace import Store, store_call, SnapshotWriter
from .authenticated_reviews import Actor, Body, auth_call, prevent_cache
from .trade_decision import calculate
from ...services.policy_release_model import RulePackage, require_request_scope
from ...services.policy_release_store import PolicyReleaseStore
from ...services.product_store import StoreConflict, StoreValidationError
from ...schemas.v3.trade import CalculationRequest

router = APIRouter(prefix='/api/v3/trade/workspace/policy-releases', tags=['Local Policy Releases'],
                   dependencies=[Depends(prevent_cache)])


def release_call(fn, *args, **kwargs):
    try: return auth_call(fn, *args, **kwargs)
    except HTTPException as error:
        if error.status_code == 409:
            raise HTTPException(409, '规则包已撤回、修订或引用发生变化，请刷新后核查。') from error
        raise


@router.get('')
def packages(store: Store, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    return {'packages': store_call(PolicyReleaseStore(store).list, limit, offset)}


@router.post('')
def create(body: RulePackage, actor: Actor, store: Store):
    return release_call(PolicyReleaseStore(store).create, actor, body)


@router.get('/{package_id}')
def detail(package_id: UUID, store: Store):
    return store_call(PolicyReleaseStore(store).get, str(package_id))


class Transition(Body):
    expected_revision: int = Field(ge=1, strict=True)
    status: str = Field(pattern=r'^(IN_REVIEW|PUBLISHED|REJECTED|WITHDRAWN)$')
    note: str = Field(min_length=1, max_length=4000)


@router.post('/{package_id}/events')
def transition(package_id: UUID, body: Transition, actor: Actor, store: Store):
    return release_call(PolicyReleaseStore(store).transition, actor, str(package_id), body.expected_revision, body.status, body.note)


class ReleasedCalculation(Body):
    product_id: UUID
    product_version_id: int = Field(ge=1, strict=True)
    as_of: date


class ReleaseSnapshotWriter(SnapshotWriter):
    def __init__(self, repository, store, record, release, actor):
        super().__init__(repository, store, record['product_id'], record['product_version_id'])
        self.release, self.actor = release, actor

    def save_snapshot(self, snapshot_id, as_of, inputs, policies, result, *, scenario=None):
        reference = {'product_id': self.product_id, 'product_version_id': self.version_id}
        frozen = {key: self.release[key] for key in ('id', 'revision', 'content_sha256', 'source_bindings', 'author_id', 'author_name', 'payload', 'publication')}
        frozen['status_at_calculation'] = 'PUBLISHED'
        actor = {key: self.actor[key] for key in ('id', 'display_name', 'role')}
        for target in (result, result['evidence_pack']):
            target.update(product_reference=reference, policy_release=frozen, calculation_actor=actor)
        service = PolicyReleaseStore(self.store)
        release_call(self.store.save_snapshot, str(snapshot_id), self.product_id, self.version_id, result, inputs,
                     [p.model_dump(mode='json') for p in policies], as_of.isoformat(),
                     snapshot_guard=lambda cursor: service.guard(cursor, self.release['id'], self.release['revision']))


@router.post('/{package_id}/calculations')
def released_calculation(package_id: UUID, body: ReleasedCalculation, actor: Actor, store: Store):
    release, repository = release_call(PolicyReleaseStore(store).active, actor, str(package_id))
    record = store_call(store.get_product_version, str(body.product_id), body.product_version_id)
    request = CalculationRequest.model_validate({'product': record['profile'], 'as_of': body.as_of})
    from ...services.policy_release_model import RulePackage
    try: require_request_scope(RulePackage.model_validate(release['payload']), request)
    except ValueError as error: raise HTTPException(422, str(error)) from error
    writer = ReleaseSnapshotWriter(repository, store, record, release, actor)
    result = calculate(request, writer, 'result')
    return store_call(store.get_snapshot, str(result.snapshot_id))['result']
