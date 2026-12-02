import json
from uuid import uuid4

import httpx
import pytest

from backend.services.personal_providers import ConfigStore, ConfigInput, ConfigError, PersonalProvider, search, resolve_revision


def config(**kwargs):
    value = {'ai': {'provider': 'deepseek', 'base_url': 'https://api.deepseek.com', 'model': 'deepseek-chat', 'api_key': 'synthetic-personal-key'},
             'search': {'provider': 'firecrawl', 'base_url': 'https://api.firecrawl.dev/v2', 'api_key': 'synthetic-search-key'}}
    value.update(kwargs)
    return ConfigInput.model_validate(value)


def test_encrypted_credentials_are_private_persistent_and_isolated(tmp_path):
    store = ConfigStore(tmp_path)
    owner, other = str(uuid4()), str(uuid4())
    public = store.save(owner, config())
    assert public['ai']['key_configured'] and public['search']['key_configured']
    assert 'synthetic-personal-key' not in json.dumps(public)
    assert store.get(other) is None
    assert ConfigStore(tmp_path).get(owner)['ai']['api_key'] == 'synthetic-personal-key'
    assert b'synthetic-personal-key' not in (tmp_path / 'settings.sqlite3').read_bytes()
    assert b'synthetic-search-key' not in (tmp_path / 'settings.sqlite3').read_bytes()
    blank = config(); blank.ai.api_key = None; blank.search.api_key = None
    assert store.save(owner, blank)['ai']['key_configured']
    store.reset(other)
    assert store.get(owner)
    store.reset(owner)
    assert store.get(owner) is None


@pytest.mark.parametrize('url', ['http://api.deepseek.com', 'https://127.0.0.1', 'https://api.deepseek.com.evil.test', 'https://api.deepseek.com:444', 'https://key@api.deepseek.com', 'https://api.deepseek.com/?token=secret'])
def test_rejects_unadapted_endpoints_without_echoing_input(tmp_path, url):
    body = config(); body.ai.base_url = url
    with pytest.raises(ConfigError) as caught:
        ConfigStore(tmp_path).save(str(uuid4()), body)
    assert url not in str(caught.value)


def test_queued_revision_cannot_silently_switch_credentials(tmp_path):
    store = ConfigStore(tmp_path); owner = str(uuid4())
    revision = store.save(owner, config())['revision']
    assert resolve_revision(store, owner, revision)['ai']['model'] == 'deepseek-chat'
    store.save(owner, config())
    with pytest.raises(ConfigError, match='CONFIG_CHANGED'):
        resolve_revision(store, owner, revision)


def test_deployment_revision_is_invalidated_by_first_personal_save(tmp_path):
    store = ConfigStore(tmp_path); owner = str(uuid4())
    assert resolve_revision(store, owner, 'deployment') is None
    store.save(owner, config())
    with pytest.raises(ConfigError, match='CONFIG_CHANGED'):
        resolve_revision(store, owner, 'deployment')


def test_deployment_adapter_retains_the_queued_model(monkeypatch):
    chosen = []
    class Fake:
        def __init__(self, model=None): chosen.append(model)
        def complete(self, messages): return '{}', {}
    monkeypatch.setattr('backend.services.trade_ai_provider.ArkTradeProvider', Fake)
    PersonalProvider({'ai': {'provider': 'deployment'}}, model='queued-model').complete([])
    assert chosen == ['queued-model']


def test_model_and_search_use_account_credentials_and_drop_unsafe_urls(monkeypatch):
    calls = []
    def post(url, **kwargs):
        calls.append((url, kwargs))
        if url.endswith('/chat/completions'):
            data = {'choices': [{'message': {'content': '{"findings": []}'}}], 'usage': {'prompt_tokens': 4}}
        else:
            data = {'success': True, 'data': {'web': [{'url': 'https://www.gov.test/policy', 'title': 'Policy'}, {'url': 'javascript:bad', 'title': 'Bad'}]}}
        return httpx.Response(200, json=data, request=httpx.Request('POST', url))
    monkeypatch.setattr('backend.services.personal_providers.httpx.post', post)
    body = config(); values = body.model_dump(); values['ai']['api_key'] = 'personal'; values['search']['api_key'] = 'search'
    assert PersonalProvider(values).complete([{'role': 'user', 'content': 'Return JSON'}])[0] == '{"findings": []}'
    result = search(values, 'official policy')
    assert result['searched'] and len(result['sources']) == 1
    assert calls[0][1]['headers']['Authorization'] == 'Bearer personal'
    assert calls[1][1]['headers']['Authorization'] == 'Bearer search'
    assert calls[1][0] == 'https://api.firecrawl.dev/v2/search'
    assert calls[1][1]['json']['limit'] == 5


def test_provider_error_never_exposes_body_or_key(monkeypatch):
    def fail(url, **kwargs):
        return httpx.Response(401, text='synthetic-personal-key', request=httpx.Request('POST', url))
    monkeypatch.setattr('backend.services.personal_providers.httpx.post', fail)
    values = {'ai': {'provider': 'deepseek', 'base_url': 'https://api.deepseek.com', 'model': 'm', 'api_key': 'synthetic-personal-key'}}
    with pytest.raises(Exception) as caught:
        PersonalProvider(values).complete([])
    assert 'synthetic-personal-key' not in str(caught.value)
