"""Local product versions and frozen history, reusing the public v3 decision path."""

import json
import os
from datetime import date
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

import psycopg2
from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .trade_decision import Repository, calculate, scenarios, import_products
from ...schemas.v3.trade import CalculationRequest, ScenarioRequest, TradeProduct
from ...services.policy_repository import InMemoryPolicyRepository
from ...utils.trade_evidence_export import evidence_response
from .local_access import require_local_request

router = APIRouter(prefix='/api/v3/trade/workspace', tags=['Local Product Workspace'])


def local_store(request: Request):
    if request.url.path == '/api/v3/trade/workspace/auth/status' and os.getenv('HAVEN_REVIEW_ACCOUNTS') != '1':
        return None
    # The current deployment is explicitly a single-user loopback workspace.
    if os.getenv('HAVEN_PRODUCT_WORKSPACE') != '1':
        raise HTTPException(503, 'Local product workspace is not enabled.')
    require_local_request(request)
    from ...services.product_store import ProductStore
    from ...services.workspace_database import runtime_configuration
    from psycopg2.extensions import make_dsn
    try:
        return ProductStore(make_dsn(**runtime_configuration()))
    except (OSError, ValueError):
        raise HTTPException(503, '本机受限数据库账号尚未配置，请先完成本机试用初始化。') from None


Store = Annotated[object, Depends(local_store)]


def store_call(function, *args, **kwargs):
    from ...services.product_store import StoreConflict, StoreNotFound, StoreValidationError
    try:
        return function(*args, **kwargs)
    except StoreConflict as error:
        raise HTTPException(409, '商品版本已变化或内容冲突，请刷新后确认新版本。') from error
    except StoreNotFound as error:
        raise HTTPException(404, '商品、版本或快照不存在。') from error
    except StoreValidationError as error:
        raise HTTPException(422, str(error)) from error
    except psycopg2.Error as error:
        raise HTTPException(503, '本机商品数据库暂时不可用。') from error


class SaveProduct(BaseModel):
    model_config = ConfigDict(extra='forbid')
    profile: TradeProduct
    expected_product_version_id: int | None = None


class BoundCalculation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    product_version_id: int
    as_of: date
    include_announced: bool = False
    source_snapshot_id: UUID | None = None


@router.get('/status')
def status(store: Store):
    store_call(store.list_products, limit=1)
    return {'storage_type': 'postgres', 'scope': 'local-single-user', 'persistent': True}


@router.get('/policy-sources')
def policy_sources(store: Store):
    path = Path(__file__).resolve().parents[3] / '.local-data/policy-sources/manifest.json'
    if not path.exists():
        return {'sources': [], 'calculation_dataset': 'unchanged'}
    rows = json.loads(path.read_text(encoding='utf-8'))
    return {'sources': rows, 'calculation_dataset': 'unchanged'}


@router.get('/products')
def products(store: Store, limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
    return {'products': store_call(store.list_products, limit=limit, offset=offset)}


@router.post('/products')
def save_product(body: SaveProduct, store: Store):
    return store_call(store.save_product, body.profile.model_dump(mode='json'),
                      expected_product_version_id=body.expected_product_version_id)


@router.patch('/products/{product_id}/variants/{destination_key}')
def update_product(product_id: UUID, destination_key: str, body: SaveProduct, store: Store):
    if body.expected_product_version_id is None:
        raise HTTPException(422, '修改商品必须提供预期版本。')
    return store_call(store.update_product, str(product_id), destination_key,
                      body.profile.model_dump(mode='json'), body.expected_product_version_id)


@router.get('/products/{product_id}/versions/{version_id}')
def version(product_id: UUID, version_id: int, store: Store):
    return store_call(store.get_product_version, str(product_id), version_id)


@router.get('/products/{product_id}/variants/{destination_key}')
def current_version(product_id: UUID, destination_key: str, store: Store):
    return store_call(store.get_current_version, str(product_id), destination_key)


@router.post('/import-batches')
def import_batch(store: Store, file: Annotated[UploadFile, File()],
                 idempotency_key: Annotated[str | None, Header()] = None):
    content = file.file.read(5 * 1024 * 1024 + 1)
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(413, 'CSV 文件不能超过 5 MB。')
    from io import BytesIO
    parsed = import_products(InMemoryPolicyRepository(), UploadFile(file=BytesIO(content)), variant_keys=True)
    rows = [{'row': item.row, 'profile': item.product.model_dump(mode='json')} for item in parsed.products]
    batch = store_call(store.import_batch, content, rows, idempotency_key=idempotency_key)
    return {**batch, 'errors': [row.model_dump() for row in parsed.errors]}


class SnapshotWriter:
    """Store the result atomically with its exact product version."""

    def __init__(self, policies, store, product_id, version_id, source_snapshot_id=None, review_actor=None):
        self.policies = policies
        self.store = store
        self.product_id = product_id
        self.version_id = version_id
        self.source_snapshot_id = source_snapshot_id
        self.review_actor = review_actor

    def __getattr__(self, name):
        return getattr(self.policies, name)

    def save_snapshot(self, snapshot_id, as_of, inputs, policies, result, *, scenario=None):
        reference = {'product_id': self.product_id, 'product_version_id': self.version_id}
        result['product_reference'] = reference
        result['evidence_pack']['product_reference'] = reference
        if self.review_actor:
            result['review_actor'] = self.review_actor
            result['evidence_pack']['review_actor'] = self.review_actor
        store_call(self.store.save_snapshot, str(snapshot_id), self.product_id, self.version_id,
                   result, inputs, [policy.model_dump(mode='json') for policy in policies], as_of.isoformat(),
                   source_snapshot_id=self.source_snapshot_id,
                   source_relation='review_recalculation' if self.source_snapshot_id else None)


@router.post('/products/{product_id}/calculations')
def bound_calculation(product_id: UUID, body: BoundCalculation, store: Store, repository: Repository, http_request: Request):
    review_actor = None
    record = store_call(store.get_product_version, str(product_id), body.product_version_id)
    request = CalculationRequest.model_validate({'product': record['profile'],
                 'as_of': body.as_of, 'include_announced': body.include_announced})
    if body.source_snapshot_id:
        if os.getenv('HAVEN_REVIEW_ACCOUNTS') == '1':
            from .authenticated_reviews import require_actor, auth_call
            from ...services.review_tasks import ReviewTasks
            actor = require_actor(http_request, store)
            auth_call(ReviewTasks(store).authorize_recalculation, actor, str(body.source_snapshot_id))
            review_actor = {'id': actor['id'], 'display_name': actor['display_name'], 'role': actor['role']}
        source = store_call(store.get_snapshot, str(body.source_snapshot_id))
        if source['product_id'] != str(product_id):
            raise HTTPException(422, '重新测算必须关联同一商品。')
        source_version = store_call(store.get_product_version, str(product_id), source['product_version_id'])
        if source_version['destination_key'] != record['destination_key']:
            raise HTTPException(422, '复核后重新测算必须使用同一目的地。')
    writer = SnapshotWriter(repository, store, str(product_id), body.product_version_id,
                            str(body.source_snapshot_id) if body.source_snapshot_id else None, review_actor)
    result = calculate(request, writer, 'result')
    return store_call(store.get_snapshot, str(result.snapshot_id))['result']


class BoundScenario(BaseModel):
    model_config = ConfigDict(extra='forbid')
    product_version_id: int
    parameters: dict


@router.post('/products/{product_id}/scenarios')
def bound_scenarios(product_id: UUID, body: BoundScenario, store: Store, repository: Repository):
    record = store_call(store.get_product_version, str(product_id), body.product_version_id)
    if 'product' in body.parameters:
        raise HTTPException(422, '情景必须使用已保存的商品版本。')
    try:
        request = ScenarioRequest.model_validate({**body.parameters, 'product': record['profile']})
    except ValidationError as error:
        raise RequestValidationError(error.errors(include_context=False)) from error
    writer = SnapshotWriter(repository, store, str(product_id), body.product_version_id)
    result = scenarios(request, writer, 'result')
    return store_call(store.get_snapshot, str(result.snapshot_id))['result']


@router.get('/calculations')
def history(store: Store, product_id: UUID | None = None,
            limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
    return {'snapshots': store_call(store.list_snapshots, product_id=str(product_id) if product_id else None,
                                   limit=limit, offset=offset)}


@router.get('/calculations/{snapshot_id}')
def snapshot(snapshot_id: UUID, store: Store):
    return store_call(store.get_snapshot, str(snapshot_id))


@router.get('/calculations/{snapshot_id}/evidence')
def evidence(snapshot_id: UUID, store: Store, format: Literal['json', 'html', 'zip'] = 'json'):
    pack = store_call(store.get_snapshot, str(snapshot_id))['result']['evidence_pack']
    return evidence_response(pack, format)


class ReviewNote(BaseModel):
    model_config = ConfigDict(extra='forbid')
    status: Literal['OPEN', 'NEEDS_MORE_INFO', 'RECORDED', 'REOPENED']
    note: str = Field(min_length=1, max_length=4000)
    source_refs: list[str] = Field(default_factory=list, max_length=20)


@router.post('/calculations/{snapshot_id}/review')
def create_review(snapshot_id: UUID, store: Store):
    if os.getenv('HAVEN_REVIEW_ACCOUNTS') == '1':
        raise HTTPException(403, '请使用已登录的复核任务入口。旧匿名记录仅保留为历史。')
    from ...services.local_review_store import LocalReviewStore
    return store_call(LocalReviewStore(store).create, str(snapshot_id))


@router.post('/reviews/{review_id}/events')
def add_review_note(review_id: UUID, body: ReviewNote, store: Store):
    if os.getenv('HAVEN_REVIEW_ACCOUNTS') == '1':
        raise HTTPException(403, '认证复核已启用，旧匿名记录禁止继续写入。')
    if not body.note.strip() or any(len(ref) > 2000 for ref in body.source_refs):
        raise HTTPException(422, '复核说明不能为空，来源引用长度不能超过 2000。')
    from ...services.local_review_store import LocalReviewStore
    return store_call(LocalReviewStore(store).append, str(review_id), body.status, body.note.strip(), body.source_refs)
