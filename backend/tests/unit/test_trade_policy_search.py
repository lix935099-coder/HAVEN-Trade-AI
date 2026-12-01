from backend.services.trade_policy_search import extract_search_result


def test_only_returns_clickable_deduplicated_search_citations():
    citations = [
        {"type": "url_citation", "url": url, "title": "Source"}
        for url in ("https://example.org/policy", "https://example.org/policy", "javascript:alert(1)")
    ]
    payload = {"output": [
        {"type": "web_search_call", "status": "completed"},
        {"type": "message", "content": [{"annotations": citations}]},
    ]}
    result = extract_search_result(payload)
    assert result == {"searched": True, "sources": [{"url": "https://example.org/policy", "title": "Source", "domain": "example.org"}]}
    assert extract_search_result({"output": payload["output"][1:]}) == {"searched": False, "sources": []}
