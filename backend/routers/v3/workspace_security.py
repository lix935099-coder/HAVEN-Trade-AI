"""Shared boundary for the fixed local team workspace."""
import os
from fastapi import Request, Response, HTTPException
from .product_workspace import Store
from .authenticated_reviews import require_actor

PUBLIC_PATHS = {'/auth/status', '/auth/login', '/auth/logout', '/status', '/trade-ai/status'}
PREFIX = '/api/v3/trade/workspace'


def protect_workspace(request: Request, response: Response, store: Store):
    response.headers['Cache-Control'] = 'no-store'
    if os.getenv('HAVEN_REVIEW_ACCOUNTS') != '1':
        return
    path = request.url.path[len(PREFIX):].rstrip('/')
    if path in PUBLIC_PATHS:
        return
    actor = require_actor(request, store)
    read_only_check = request.method == 'POST' and path == '/policy-data/check'
    if request.method not in {'GET', 'HEAD', 'OPTIONS'} and actor['role'] == 'viewer' and path != '/auth/password' and not read_only_check:
        raise HTTPException(403, '查看者只能查阅工作区，不能修改业务数据。')
