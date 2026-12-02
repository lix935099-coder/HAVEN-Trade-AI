"""Authenticated personal settings; credentials are never returned to the browser."""
from typing import Literal
from fastapi import APIRouter, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from .authenticated_reviews import Actor
from ...services.personal_providers import ConfigInput, ConfigStore, ConfigError, public_config, PersonalProvider, search
from ...services.trade_ai_engine import AiFailure


class PrivateValidationRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()
        async def handle(request):
            try:
                return await original(request)
            except RequestValidationError as error:
                return JSONResponse(status_code=422, content={'detail': [
                    {'loc': e['loc'], 'msg': '配置字段格式无效。', 'type': e['type']} for e in error.errors()]})
        return handle


router = APIRouter(prefix='/api/v3/trade/workspace/provider-config', tags=['Personal providers'], route_class=PrivateValidationRoute)


def call(function, *args):
    try:
        return function(*args)
    except ConfigError as error:
        raise HTTPException(422 if str(error) != 'CONFIG_UNAVAILABLE' else 503, str(error)) from None
    except (OSError, ValueError):
        raise HTTPException(503, '个人配置暂时不可用。') from None


def editor(actor):
    if actor['role'] not in {'admin', 'reviewer'}:
        raise HTTPException(403, '查看者不能修改或测试服务配置。')


@router.get('')
def read(actor: Actor):
    return {**public_config(call(ConfigStore().get, actor['id'])), 'editable': actor['role'] in {'admin', 'reviewer'}}


@router.put('')
def save(body: ConfigInput, actor: Actor):
    editor(actor)
    return {**call(ConfigStore().save, actor['id'], body), 'editable': True}


@router.delete('')
def reset(actor: Actor):
    editor(actor)
    return {**call(ConfigStore().reset, actor['id']), 'editable': True}


class TestInput(ConfigInput):
    channel: Literal['ai', 'search']


@router.post('/test')
def test(body: TestInput, actor: Actor):
    editor(actor)
    config = call(ConfigStore().prepare, actor['id'], body)
    try:
        if body.channel == 'ai':
            import json
            result, _ = PersonalProvider(config).complete([{'role': 'user', 'content': 'Return a JSON object with a single key ok set to true.'}])
            if not isinstance(json.loads(result), dict):
                raise ValueError()
        else:
            search(config, 'site:wto.org trade policy')
        return {'ok': True, 'channel': body.channel}
    except (AiFailure, ValueError):
        raise HTTPException(502, '连接测试未通过，请检查密钥、模型权限和服务额度。') from None
