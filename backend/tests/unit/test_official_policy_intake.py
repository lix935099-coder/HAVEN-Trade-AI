import json
from decimal import Decimal
import pytest

from backend.services.official_policy_intake import extract_candidates, official_scope_check


def hts(rate='Free'):
    return json.dumps([
        {'htsno': '8544', 'indent': '0', 'description': 'Insulated wire and cable'},
        {'htsno': '8544.42', 'indent': '1', 'description': 'Fitted with connectors', 'general': ''},
        {'htsno': '8544.42.90', 'indent': '2', 'description': 'Other', 'general': rate,
         'special': 'Free (A,AU)', 'other': '35%', 'footnotes': [{'text': 'See chapter 99'}]},
    ]).encode()


@pytest.mark.parametrize(('rate', 'expected'), [('Free', '0'), ('2.6%', '0.026'), ('3.5% + 1.2 cents/kg', None)])
def test_hts_preserves_actual_scope_and_does_not_invent_complex_rates(rate, expected):
    rows = extract_candidates('us-hts-usb', hts(rate), 'application/json')
    candidate = next(row for row in rows if row['hs_code'] == '85444290')
    assert candidate['rate_fraction'] == expected
    assert candidate['raw_rate'] == rate
    assert 'Fitted with connectors' in ' / '.join(candidate['classification_context'])
    assert candidate['additional_duties_resolved'] is False
    assert candidate['usable_for_calculation'] is False
    assert candidate['footnotes'] == [{'text': 'See chapter 99'}]


def test_hts_error_pages_and_non_matching_data_are_not_rates():
    for body in (b'<html>Access denied</html>', b'{"error":"not available"}', b'[{"htsno":"4202","general":"Free"}]'):
        with pytest.raises(ValueError):
            extract_candidates('us-hts-usb', body, 'application/json')


def test_hts_search_indentation_does_not_make_a_sibling_an_ancestor():
    rows = [{'htsno': '8544.42', 'indent': '2', 'description': 'Fitted with connectors'},
            {'htsno': '8544.42.10.00', 'indent': '3', 'description': 'Telephone connectors', 'general': 'Free'},
            {'htsno': '8544.42.20.00', 'indent': '4', 'description': 'Telecommunications', 'general': 'Free'}]
    candidates = extract_candidates('us-hts-usb', json.dumps(rows).encode(), 'application/json')
    assert candidates[-1]['classification_context'] == ['Fitted with connectors', 'Telecommunications']


def test_german_standard_rate_is_a_conditional_source_candidate():
    raw = '<h1>Umsatzsteuergesetz (UStG) § 12 Steuersätze</h1><p>(1) Die Steuer beträgt für jeden steuerpflichtigen Umsatz 19 Prozent der Bemessungsgrundlage.</p><p>(2) Sie ermäßigt sich auf sieben Prozent.</p>'.encode()
    candidate = extract_candidates('de-vat-rate', raw, 'text/html')[0]
    assert Decimal(candidate['rate_fraction']) == Decimal('0.19')
    assert candidate['requires_product_classification'] is True
    assert candidate['usable_for_calculation'] is False
    with pytest.raises(ValueError):
        extract_candidates('de-vat-rate', b'<html>19 Prozent - Access denied</html>', 'text/html')


def test_readiness_never_treats_document_review_as_published_rules():
    inputs = {'product': {'market': 'US', 'origin': 'CN', 'hs_code_candidate': '854442'}, 'as_of': '2026-11-16'}
    result = official_scope_check(inputs, [])
    assert result['status'] == 'NOT_COMPUTABLE'
    assert result['usable_for_calculation'] is False
    codes = [item['code'] for item in result['blockers']]
    assert 'EXACT_CLASSIFICATION_REQUIRED' in codes
    assert 'RULESET_NOT_PUBLISHED' in codes
    assert 'profit' not in result
