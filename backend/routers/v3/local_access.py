"""Access boundary for the single local workspace and frozen exports."""

from fastapi import HTTPException, Request


def require_local_request(request: Request) -> None:
    if request.client is None or request.client.host not in {'127.0.0.1', '::1', 'testclient'}:
        raise HTTPException(403, 'Local workspace is available on loopback only.')
    origin = request.headers.get('origin')
    if origin and origin not in {'http://127.0.0.1:3000', 'http://localhost:3000',
                                 'http://127.0.0.1:8000', 'http://localhost:8000'}:
        raise HTTPException(403, 'Unrecognized workspace origin.')
