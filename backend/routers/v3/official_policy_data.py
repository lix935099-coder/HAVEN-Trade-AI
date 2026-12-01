"""Local official source intake and authenticated source checks, no publication."""

from uuid import UUID
from fastapi import APIRouter, Request, Response
from pydantic import Field
from .product_workspace import Store, store_call
from .authenticated_reviews import Actor, Body, auth_call, COOKIE, prevent_cache
from ...services.review_auth import ReviewAuth
from ...services.official_policy_store import OfficialPolicyStore
from ...services.official_policy_intake import official_scope_check
from ...schemas.v3.trade import CalculationRequest
from fastapi import Depends

router = APIRouter(prefix='/api/v3/trade/workspace/policy-data', tags=['Official Policy Intake'],
                   dependencies=[Depends(prevent_cache)])


@router.get('')
def sources(request: Request, store: Store):
    actor = auth_call(ReviewAuth(store).session_user, request.cookies.get(COOKIE))
    return {'sources': store_call(OfficialPolicyStore(store).list), 'user': actor,
            'usable_for_calculation': False, 'calculation_dataset': 'unchanged'}


@router.get('/documents/{document_id}/raw')
def raw_document(document_id: UUID, store: Store):
    service = OfficialPolicyStore(store)
    document = store_call(service.get_document, str(document_id))
    raw = store_call(service.read_raw, document)
    return Response(raw, media_type='application/octet-stream', headers={
        'Content-Disposition': f'attachment; filename="official-{document_id}.bin"',
        'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
        'X-Document-SHA256': document['sha256'],
    })


class SourceReview(Body):
    expected_revision: int = Field(ge=1, strict=True)
    document_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    status: str = Field(pattern=r'^(SOURCE_CHECKED|REJECTED)$')
    note: str = Field(min_length=1, max_length=4000)


@router.post('/candidates/{candidate_id}/review')
def review(candidate_id: UUID, body: SourceReview, actor: Actor, store: Store):
    return auth_call(OfficialPolicyStore(store).review, actor, str(candidate_id), body.expected_revision,
                     body.document_sha256, body.status, body.note)


@router.post('/check')
def check(body: CalculationRequest, store: Store):
    from ...services.policy_release_store import PolicyReleaseStore
    result = official_scope_check(body.model_dump(mode='json'), store_call(OfficialPolicyStore(store).list))
    eligible = store_call(PolicyReleaseStore(store).eligible, body)
    result['eligible_releases'] = eligible
    if eligible:
        result['status'] = 'RELEASE_AVAILABLE'
        result['blockers'] = [item for item in result['blockers'] if item['code'] != 'RULESET_NOT_PUBLISHED']
    return result
