from copy import deepcopy
import pytest
from backend.services.policy_release_model import RulePackage, package_issues, package_repository


def draft():
    return {'title': 'Synthetic rule package for tests', 'market': 'US', 'origin': 'CN', 'currency': 'USD',
            'hs_code': '8544429090', 'product_description': 'Cable', 'effective_from': '2026-01-01', 'effective_to': '2026-12-31',
            'classification_basis': 'Synthetic product classification for isolated tests.',
            'validity_basis': 'Synthetic bounded test interval.', 'scope_conditions': 'Synthetic direct shipment test only.',
            'classification_confirmed': True, 'additional_measures_resolved': True,
            'valuation_confirmed': True, 'components': [
                {'fee_type': 'AD_VALOREM_DUTY', 'disposition': 'APPLICABLE', 'basis': 'Test single duty with no stacking.',
                 'candidate_ids': ['00000000-0000-0000-0000-000000000001'], 'rate': '0.026'},
                {'fee_type': 'FIXED_PARCEL_FEE', 'disposition': 'NOT_APPLICABLE', 'basis': 'Synthetic exemption assertion.',
                 'candidate_ids': ['00000000-0000-0000-0000-000000000001']},
                {'fee_type': 'IMPORT_VAT', 'disposition': 'NOT_APPLICABLE', 'basis': 'Synthetic US no VAT assertion.',
                 'candidate_ids': ['00000000-0000-0000-0000-000000000001']},
            ]}


def test_incomplete_packages_remain_drafts():
    payload = draft(); payload['classification_confirmed'] = False
    assert 'CLASSIFICATION_UNCONFIRMED' in [item['code'] for item in package_issues(RulePackage.model_validate(payload))]
    payload['components'][0]['disposition'] = 'UNKNOWN'
    payload['components'][0].pop('rate')
    assert 'COVERAGE_INCOMPLETE' in [item['code'] for item in package_issues(RulePackage.model_validate(payload))]


def test_exact_scope_dates_and_one_component_per_fee_are_required():
    for field, value in [('hs_code', '854442'), ('effective_to', '2025-01-01'), ('currency', 'EUR')]:
        payload = draft(); payload[field] = value
        with pytest.raises(ValueError): RulePackage.model_validate(payload)
    payload = draft(); payload['components'].append(deepcopy(payload['components'][0]))
    with pytest.raises(ValueError): RulePackage.model_validate(payload)


def test_supported_package_still_goes_through_coverage_gate():
    from backend.routers.v3.trade_decision import calculate
    from backend.schemas.v3.trade import CalculationRequest
    from backend.tests.unit.test_product_store import profile
    package = RulePackage.model_validate(draft())
    assert package_issues(package) == []
    repository = package_repository(package, 'test-release', [{'candidate_id': '00000000-0000-0000-0000-000000000001', 'source_url': 'https://example.invalid/synthetic-test-only'}])
    product = {**profile('test'), 'hs_code_candidate': '8544429090'}
    result = calculate(CalculationRequest.model_validate({'product': product, 'as_of': '2026-11-16'}), repository, 'result')
    assert result.status.value == 'COMPUTED'
    assert result.evidence_pack['policy_dataset']['source_kind'] == 'curated'
    assert result.tax.coverage.complete is True


def test_same_hs_code_does_not_authorize_a_different_product_description():
    from backend.services.policy_release_model import require_request_scope
    from backend.schemas.v3.trade import CalculationRequest
    from backend.tests.unit.test_product_store import profile
    request = CalculationRequest.model_validate({'product': {**profile(), 'description': 'Different cable facts',
        'hs_code_candidate': '8544429090'}, 'as_of': '2026-11-16'})
    with pytest.raises(ValueError): require_request_scope(RulePackage.model_validate(draft()), request)
