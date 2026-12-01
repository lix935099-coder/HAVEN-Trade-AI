"""Find public research sources without changing archived policies or calculation rules."""

from urllib.parse import urlsplit

import httpx

from .trade_ai_engine import AiFailure
from .trade_ai_provider import provider_status, settings


def extract_search_result(payload):
    output = payload.get("output") or []
    searched = any(
        item.get("type") == "web_search_call" and item.get("status") == "completed"
        for item in output
    )
    sources = {}
    if searched:
        for item in output:
            for content in item.get("content") or []:
                for annotation in content.get("annotations") or []:
                    if annotation.get("type") != "url_citation":
                        continue
                    url = annotation.get("url") or ""
                    try:
                        link = urlsplit(url)
                        host = link.hostname
                    except ValueError:
                        continue
                    if link.scheme not in {"http", "https"} or not host or link.username or link.password:
                        continue
                    sources.setdefault(url, {
                        "url": url,
                        "domain": host,
                        "title": (annotation.get("title") or host)[:300],
                    })
    return {"searched": searched, "sources": list(sources.values())[:12]}


def search_policy_sources(query):
    configured = settings()
    status = provider_status()
    if not status["configured"]:
        raise AiFailure("PROVIDER_NOT_CONFIGURED")
    try:
        response = httpx.post(
            configured.ark_base_url.rstrip("/") + "/responses",
            headers={"Authorization": f"Bearer {configured.ark_api_key}"},
            timeout=httpx.Timeout(40, connect=5),
            json={
                "model": status["model"],
                "instructions": (
                    "Find public primary sources for the trade question. Use web search. "
                    "Prioritize customs and government texts. Cite the exact source pages. "
                    "Do not determine legal applicability or infer rates from search results."
                ),
                "input": query,
                "tools": [{"type": "web_search", "sources": ["doubao"]}],
                "max_tool_calls": 1,
                "reasoning": {"effort": "minimal"},
                "max_output_tokens": 800,
            },
        )
        response.raise_for_status()
        return extract_search_result(response.json())
    except httpx.TimeoutException:
        raise AiFailure("PROVIDER_TIMEOUT") from None
    except httpx.HTTPStatusError as error:
        code = "SEARCH_ACCESS_DENIED" if error.response.status_code == 403 else "PROVIDER_REQUEST_FAILED"
        raise AiFailure(code) from None
    except (httpx.RequestError, ValueError, TypeError, AttributeError):
        raise AiFailure("PROVIDER_REQUEST_FAILED") from None
