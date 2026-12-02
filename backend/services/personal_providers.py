"""Account-scoped encrypted credentials and explicitly adapted provider transports."""
import json
import os
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4, UUID

import httpx
from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from typing import Literal
from .trade_ai_engine import AiFailure


class ConfigError(Exception):
    pass


class AiConfig(BaseModel):
    model_config = ConfigDict(extra='forbid')
    provider: Literal['deployment', 'ark', 'deepseek'] = 'deployment'
    base_url: str = Field(default='', max_length=300)
    model: str = Field(default='', max_length=120)
    api_key: SecretStr | None = None


class SearchConfig(BaseModel):
    model_config = ConfigDict(extra='forbid')
    provider: Literal['deployment', 'disabled', 'ark', 'firecrawl'] = 'deployment'
    base_url: str = Field(default='https://api.firecrawl.dev/v2', max_length=300)
    api_key: SecretStr | None = None


class ConfigInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    ai: AiConfig = Field(default_factory=AiConfig)
    search: SearchConfig = Field(default_factory=SearchConfig)


def endpoint(provider, value):
    try:
        p = urlsplit(value)
        valid = p.scheme == 'https' and not p.username and not p.password and not p.query and not p.fragment and p.port in (None, 443)
        paths = {'deepseek': ('api.deepseek.com', {'', '/', '/v1', '/v1/'}),
                 'firecrawl': ('api.firecrawl.dev', {'/v2', '/v2/'})}
        if provider == 'ark':
            valid = valid and bool(p.hostname) and p.hostname.endswith('.volces.com') and p.path.rstrip('/') == '/api/v3'
        else:
            host, allowed = paths[provider]
            valid = valid and p.hostname == host and p.path in allowed
        if not valid:
            raise ValueError()
        return value.rstrip('/')
    except (ValueError, KeyError):
        raise ConfigError('不支持该接口地址，请使用所选服务商的官方 HTTPS 地址。') from None


def public_config(value):
    if value is None:
        return {'personal': False, 'revision': None, 'ai': {'provider': 'deployment', 'base_url': '', 'model': '', 'key_configured': False},
                'search': {'provider': 'deployment', 'base_url': 'https://api.firecrawl.dev/v2', 'key_configured': False}}
    return {'personal': True, 'revision': value['revision'], **{
        name: {**{k: v for k, v in value[name].items() if k != 'api_key'}, 'key_configured': bool(value[name].get('api_key'))}
        for name in ('ai', 'search')}}


class ConfigStore:
    def __init__(self, directory=None):
        self.directory = Path(directory or os.getenv('HAVEN_PROVIDER_CONFIG_DIR') or Path(__file__).resolve().parents[2] / '.local-data/provider-config')
        self.database = self.directory / 'settings.sqlite3'
        self.keyfile = self.directory / 'encryption.key'

    def _cipher(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        if not self.keyfile.exists():
            if self.database.exists():
                raise ConfigError('CONFIG_UNAVAILABLE')
            try:
                fd = os.open(self.keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, 'wb') as f:
                    f.write(Fernet.generate_key())
            except FileExistsError:
                pass
        try:
            return Fernet(self.keyfile.read_bytes())
        except (OSError, ValueError):
            raise ConfigError('CONFIG_UNAVAILABLE') from None

    def _connection(self):
        con = sqlite3.connect(self.database, timeout=5)
        con.execute('CREATE TABLE IF NOT EXISTS settings (actor TEXT PRIMARY KEY, payload BLOB NOT NULL)')
        os.chmod(self.database, 0o600)
        return con

    def get(self, actor):
        actor = str(UUID(str(actor)))
        if not self.database.exists():
            return None
        try:
            cipher = self._cipher()
            with self._connection() as con:
                row = con.execute('SELECT payload FROM settings WHERE actor=?', (actor,)).fetchone()
            return json.loads(cipher.decrypt(row[0])) if row else None
        except (InvalidToken, sqlite3.Error, OSError, ValueError):
            raise ConfigError('CONFIG_UNAVAILABLE') from None

    def prepare(self, actor, body):
        previous = self.get(actor) or {}
        value = {'revision': uuid4().hex}
        for name in ('ai', 'search'):
            channel = getattr(body, name)
            entry = channel.model_dump(exclude={'api_key'})
            entry['api_key'] = ''
            provider = channel.provider
            if provider not in {'deployment', 'disabled'}:
                if name == 'ai' or provider == 'firecrawl':
                    entry['base_url'] = endpoint(provider, channel.base_url)
                    old = previous.get(name, {})
                    key = channel.api_key.get_secret_value() if channel.api_key else ''
                    if not key and old.get('provider') == provider and old.get('base_url') == entry['base_url']:
                        key = old.get('api_key', '')
                    if not key or len(key) > 1024 or any(c.isspace() for c in key):
                        raise ConfigError('请填写有效的 API Key；切换服务商或接口地址时需重新填写。')
                    entry['api_key'] = key
                if name == 'ai' and (not channel.model.strip() or any(c in channel.model for c in '\r\n')):
                    raise ConfigError('请填写有效的模型名称或推理接入点。')
            value[name] = entry
        if value['search']['provider'] == 'ark' and value['ai']['provider'] != 'ark':
            raise ConfigError('方舟搜索需要选择并配置方舟 AI 模型。')
        return value

    def save(self, actor, body):
        value = self.prepare(actor, body)
        cipher = self._cipher()
        try:
            with self._connection() as con:
                con.execute('INSERT OR REPLACE INTO settings VALUES (?, ?)', (str(UUID(str(actor))), cipher.encrypt(json.dumps(value).encode())))
        except (sqlite3.Error, OSError):
            raise ConfigError('CONFIG_UNAVAILABLE') from None
        return public_config(value)

    def reset(self, actor):
        if self.database.exists():
            with self._connection() as con:
                con.execute('DELETE FROM settings WHERE actor=?', (str(UUID(str(actor))),))
        return public_config(None)


def resolve_revision(store, actor, revision):
    value = store.get(actor)
    if revision == 'deployment' and value is None:
        return None
    if not value or value['revision'] != revision:
        raise ConfigError('CONFIG_CHANGED')
    return value


def post_json(url, key, body):
    try:
        response = httpx.post(url, headers={'Authorization': 'Bearer ' + key}, json=body,
                              timeout=httpx.Timeout(35, connect=5), follow_redirects=False)
        response.raise_for_status()
        return response.json()
    except httpx.TimeoutException:
        raise AiFailure('PROVIDER_TIMEOUT') from None
    except (httpx.HTTPError, ValueError):
        raise AiFailure('PROVIDER_REQUEST_FAILED') from None


class PersonalProvider:
    def __init__(self, value, model=None):
        self.value = value
        self.model = model

    def complete(self, messages):
        ai = self.value['ai']
        if ai['provider'] == 'deployment':
            from .trade_ai_provider import ArkTradeProvider
            return ArkTradeProvider(self.model).complete(messages)
        body = {'model': ai['model'], 'messages': messages, 'response_format': {'type': 'json_object'}, 'max_tokens': 1800, 'stream': False}
        if ai['provider'] == 'ark':
            body['thinking'] = {'type': 'disabled'}
        data = post_json(endpoint(ai['provider'], ai['base_url']) + '/chat/completions', ai['api_key'], body)
        try:
            content = data['choices'][0]['message']['content']
            if not isinstance(content, str):
                raise ValueError()
            return content, {k: int(v) for k, v in (data.get('usage') or {}).items() if k in {'prompt_tokens', 'completion_tokens'} and isinstance(v, int)}
        except (KeyError, IndexError, TypeError, ValueError):
            raise AiFailure('INVALID_MODEL_OUTPUT') from None


def search(value, query):
    channel = value['search']
    if channel['provider'] == 'deployment':
        from .trade_policy_search import search_policy_sources
        return search_policy_sources(query)
    if channel['provider'] == 'disabled':
        raise AiFailure('SEARCH_DISABLED')
    from .trade_policy_search import extract_search_result
    if channel['provider'] == 'ark':
        ai = value['ai']
        if ai['provider'] != 'ark':
            raise AiFailure('PROVIDER_NOT_CONFIGURED')
        return extract_search_result(post_json(endpoint('ark', ai['base_url']) + '/responses', ai['api_key'], {
            'model': ai['model'], 'input': query, 'tools': [{'type': 'web_search', 'sources': ['doubao']}],
            'max_tool_calls': 1, 'max_output_tokens': 800}))
    data = post_json(endpoint('firecrawl', channel['base_url']) + '/search', channel['api_key'],
                     {'query': query, 'limit': 5, 'sources': [{'type': 'web'}], 'timeout': 30000})
    try:
        if data.get('success') is not True or not isinstance(data['data']['web'], list):
            raise ValueError()
        sources = {}
        for row in data['data']['web']:
            url = row.get('url', '')
            try:
                p = urlsplit(url)
                if p.scheme not in {'http', 'https'} or not p.hostname or p.username or p.password:
                    continue
            except ValueError:
                continue
            sources.setdefault(url, {'url': url, 'domain': p.hostname, 'title': str(row.get('title') or p.hostname)[:300]})
        return {'searched': True, 'sources': list(sources.values())[:12]}
    except (KeyError, TypeError, ValueError, AttributeError):
        raise AiFailure('PROVIDER_REQUEST_FAILED') from None
