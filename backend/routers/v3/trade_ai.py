"""Authenticated, read-only-to-business-data AI research workflow."""

from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Depends, Request, HTTPException, Query
from pydantic import BaseModel, ConfigDict, StringConstraints
from .product_workspace import Store, store_call
from .authenticated_reviews import Actor, COOKIE, auth_call, prevent_cache
from ...services.review_auth import ReviewAuth
from ...services.trade_ai_store import TradeAiStore, AnalysisRequest
from ...services.trade_ai_provider import provider_status

from ...services.trade_ai_engine import AiFailure
from ...services.trade_policy_search import search_policy_sources
from ...services.personal_providers import ConfigStore, ConfigError, search as personal_search

router = APIRouter(prefix='/api/v3/trade/workspace/trade-ai', tags=['Trade AI Assistance'], dependencies=[Depends(prevent_cache)])


@router.get('/status')
def status(request: Request, store: Store):
    configured = provider_status()
    user = auth_call(ReviewAuth(store).session_user, request.cookies.get(COOKIE))
    try:
        personal = ConfigStore().get(user['id']) if user else None
    except ConfigError:
        raise HTTPException(503, '个人配置暂时不可用。') from None
    if personal and personal['ai']['provider'] != 'deployment':
        ai = personal['ai']
        configured = {**configured, 'provider': ai['provider'], 'configured': bool(ai['api_key']), 'model': ai['model'], 'configuration_issue': None}
    observation = store_call(TradeAiStore(store).last_model_observation, configured['model'], user['id'] if user else None,
                             personal['revision'] if personal else 'deployment')
    configured['last_model_observation'] = observation
    configured['live_verified'] = bool(configured['configured'] and observation and observation['status'] == 'COMPLETED')
    return {**configured, 'configuration_source': 'personal' if personal else 'deployment', 'user': user}


@router.get('/runs')
def runs(actor: Actor, store: Store, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    return {'runs': auth_call(TradeAiStore(store).list, actor, limit, offset)}


@router.get('/runs/{run_id}')
def run_detail(run_id: UUID, actor: Actor, store: Store):
    return auth_call(TradeAiStore(store).get, actor, str(run_id))


@router.post('/runs', status_code=202)
def analyze(body: AnalysisRequest, actor: Actor, store: Store):
    try: return auth_call(TradeAiStore(store).enqueue, actor, body)
    except ConfigError:
        raise HTTPException(503, '个人配置暂时不可用。') from None
    except HTTPException as error:
        if error.status_code == 409:
            raise HTTPException(409, '该分析请求 ID 已用于其他输入，请创建新请求。') from error
        raise


class PolicySearchRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


@router.post('/policy-search')
def policy_search(body: PolicySearchRequest, actor: Actor):
    if actor['role'] not in {'admin', 'reviewer'}:
        raise HTTPException(403, '仅管理员和审核员可发起联网搜索。')
    try:
        configuration = ConfigStore().get(actor['id'])
        return personal_search(configuration, body.query) if configuration else search_policy_sources(body.query)
    except ConfigError:
        raise HTTPException(503, '个人配置暂时不可用。') from None
    except AiFailure as error:
        status, detail = {
            'PROVIDER_NOT_CONFIGURED': (503, '尚未配置方舟模型。'),
            'SEARCH_ACCESS_DENIED': (503, '方舟拒绝搜索调用，请检查组件开通状态和权限。'),
            'PROVIDER_TIMEOUT': (504, '联网搜索超时，请稍后再试。'),
            'SEARCH_DISABLED': (409, '个人设置已关闭联网搜索。'),
        }.get(error.code, (502, '搜索服务暂时不可用，请检查个人配置。'))
        raise HTTPException(status, detail) from None
