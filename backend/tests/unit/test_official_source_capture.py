import httpx
import pytest
from backend.scripts.capture_official_sources import capture


def test_capture_rejects_nonofficial_ports_schemes_and_redirects():
    calls = []
    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={'location': 'http://127.0.0.1/private'})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        for url in ('http://hts.usitc.gov/', 'https://hts.usitc.gov:8443/', 'https://user:pass@hts.usitc.gov/', 'https://hts.usitc.gov/'):
            with pytest.raises(ValueError):
                capture(client, url)
    assert calls == ['https://hts.usitc.gov/']


def test_capture_enforces_size_limit():
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b'a' * (5 * 1024 * 1024 + 1)))) as client:
        with pytest.raises(ValueError, match='5 MB'):
            capture(client, 'https://hts.usitc.gov/')


def test_capture_retains_raw_bytes_and_response_metadata():
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b'[]', headers={'content-type': 'application/json'}))) as client:
        content, url, content_type = capture(client, 'https://hts.usitc.gov/')
        assert content == b'[]' and url == 'https://hts.usitc.gov/' and content_type == 'application/json'
