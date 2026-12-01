import json
import pytest
from backend.services.trade_ai_engine import analyze, validate_product_output, validate_policy_output, AiFailure

TEXTS = {'product_description': 'USB-C to USB-A cable, 5V, data and charging.', 'additional_facts': ''}
DOC = {'document_id': 'doc-1', 'sha256': 'a' * 64, 'excerpt': 'Conventional rate of duty: 3,3%.', 'title': 'Synthetic source'}
POOL = [{'candidate_id': 'candidate-1', 'hs_code': '85444290', 'description': 'Other', 'document_id': 'doc-1'}]


def test_attributes_must_quote_supplied_text_and_only_use_known_candidates():
    valid = {'attributes': [{'name': 'connector', 'value': 'USB-C', 'quote': 'USB-C', 'source': 'product_description'}],
             'missing_information': ['rated current'], 'hs_candidate_ids': ['candidate-1']}
    assert validate_product_output(valid, TEXTS, POOL)['attributes'][0]['value'] == 'USB-C'
    with pytest.raises(AiFailure): validate_product_output({**valid, 'hs_candidate_ids': ['invented']}, TEXTS, POOL)
    valid['attributes'][0]['quote'] = 'copper conductor'
    with pytest.raises(AiFailure): validate_product_output(valid, TEXTS, POOL)


def test_policy_findings_bind_exact_document_hash_and_literal_excerpt():
    valid = {'findings': [{'document_id': 'doc-1', 'sha256': 'a' * 64, 'quote': '3,3%',
                          'summary': 'A conventional rate is listed; applicability needs review.', 'missing_facts': ['classification']} ]}
    assert validate_policy_output(valid, [DOC])['findings'][0]['quote'] == '3,3%'
    valid['findings'][0]['sha256'] = 'b' * 64
    with pytest.raises(AiFailure): validate_policy_output(valid, [DOC])


def test_model_cannot_return_financial_or_publication_fields():
    with pytest.raises(AiFailure):
        validate_product_output({'attributes': [], 'missing_information': [], 'hs_candidate_ids': [], 'approved': True}, TEXTS, POOL)


def test_offline_is_explicit_and_does_not_guess_missing_specs():
    result = analyze({'product_description': 'USB charging cable', 'additional_facts': ''}, [], [], 'offline', None)
    assert result['method'] == 'deterministic_rules'
    assert result['manual_review_required'] is True and result['usable_for_calculation'] is False
    assert 'connector' in result['missing_attributes'] and 'voltage' in result['missing_attributes']
    assert len(result['steps']) == 5


def test_offline_does_not_turn_explicit_lack_of_support_into_a_positive_fact():
    result = analyze({'product_description': 'USB-C cable does not support data transfer; 不支持充电。', 'additional_facts': ''}, [], [], 'offline', None)
    assert not any(item['name'] == 'function' for item in result['attributes'])
    positive = analyze({'product_description': 'USB-C cable does support data transfer.', 'additional_facts': ''}, [], [], 'offline', None)
    assert any(item['value'] == 'data' for item in positive['attributes'])


def test_model_prompts_do_not_include_financial_fields_and_no_silent_fallback():
    class Fake:
        def __init__(self): self.messages = []
        def complete(self, messages):
            self.messages.append(messages)
            if len(self.messages) == 1:
                return json.dumps({'attributes': [], 'missing_information': [], 'hs_candidate_ids': []}), {}
            return json.dumps({'findings': []}), {}
    provider = Fake()
    result = analyze(TEXTS, [DOC], POOL, 'model', provider)
    assert result['method'] == 'ark_model' and len(provider.messages) == 2
    assert 'purchase_cost' not in json.dumps(provider.messages)
    class Invalid:
        def complete(self, messages): return '{"approved": true}', {}
    with pytest.raises(AiFailure): analyze(TEXTS, [DOC], POOL, 'model', Invalid())


def test_trade_model_can_be_selected_from_the_local_env_file(tmp_path, monkeypatch):
    from backend.core.config import Settings
    from backend.services import trade_ai_provider
    monkeypatch.delenv('HAVEN_TRADE_AI_MODEL', raising=False)
    env = tmp_path / 'trade.env'
    env.write_text('ARK_API_KEY=synthetic-test-key\nHAVEN_TRADE_AI_MODEL=ep-test-configured\n', encoding='utf-8')
    config = Settings(_env_file=env)
    monkeypatch.setattr(trade_ai_provider, 'settings', lambda: config)
    status = trade_ai_provider.provider_status()
    assert status['model'] == 'ep-test-configured'
    assert 'synthetic-test-key' not in json.dumps(status)
