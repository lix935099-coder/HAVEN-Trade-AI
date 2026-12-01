"""Bounded Ark Chat Completions adapter, separate from legacy market streaming."""

import os
from urllib.parse import urlsplit
import httpx
from .trade_ai_engine import AiFailure


def settings():
    from ..core.config import settings as configured
    return configured


def provider_status():
    configured = settings()
    try:
        host = urlsplit(configured.ark_base_url)
        valid = host.scheme == 'https' and bool(host.hostname) and host.hostname.endswith('.volces.com') and not host.username and not host.password and host.port in {None, 443}
    except ValueError:
        valid = False
    return {'provider': 'ark', 'configured': bool(configured.ark_api_key) and valid,
            'model': os.getenv('HAVEN_TRADE_AI_MODEL') or getattr(configured, 'trade_ai_model', None) or configured.default_model,
            'live_verified': False, 'offline_available': True,
            'configuration_issue': None if valid else 'INVALID_ARK_BASE_URL'}


class ArkTradeProvider:
    def __init__(self, model=None):
        self.model = model

    def complete(self, messages):
        configured = settings()
        if not provider_status()['configured']: raise AiFailure('PROVIDER_NOT_CONFIGURED')
        from volcenginesdkarkruntime import Ark
        client = None
        try:
            client = Ark(api_key=configured.ark_api_key, base_url=configured.ark_base_url,
                         timeout=httpx.Timeout(20, connect=5), max_retries=0)
            response = client.chat.completions.create(model=self.model or provider_status()['model'], messages=messages,
                stream=False, thinking={'type': 'disabled'}, response_format={'type': 'json_object'}, max_tokens=1800)
            content = response.choices[0].message.content
            usage = getattr(response, 'usage', None)
            counts = {key: int(getattr(usage, key)) for key in ('prompt_tokens', 'completion_tokens')
                      if usage is not None and isinstance(getattr(usage, key, None), int)}
            return content, counts
        except Exception as error:
            # Do not propagate provider error bodies, URLs or credentials into API/logs.
            name = type(error).__name__.lower()
            raise AiFailure('PROVIDER_TIMEOUT' if 'timeout' in name else 'PROVIDER_REQUEST_FAILED') from None
        finally:
            if client is not None:
                try: client.close()
                except Exception: pass
