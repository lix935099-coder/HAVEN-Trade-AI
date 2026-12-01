"""Hand-defined C01 dispositions through the real v3 HTTP/export entry points."""
import json
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.main import create_app
from backend.domain.trade.coverage import CoverageAssertion
from backend.routers.v3.trade_decision import get_policy_repository
from backend.services.policy_repository import InMemoryPolicyRepository, PolicyDatasetProvenance, PostgresPolicyRepository
from backend.services.policy_coverage import load_simulated_coverage_assertions
from backend.utils.report_export import build_trade_report_html

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / 'backend/tests/fixtures/trade'
BASE = '/api/v3/trade'


def setup_case(market='eu-de'):
    policies = json.loads((FIXTURES / 'gold_policies.json').read_text())['policies']
    request = next(c['request'] for c in json.loads((FIXTURES / 'gold_skus.json').read_text())['cases'] if c['case'] == market)
    return policies, request, load_simulated_coverage_assertions()


def vat_policy(policies):
    return next(p for p in policies if p['policy_id'] == 'demo-de-vat')


def omit(policies, fee, market='EU'):
    for policy in policies:
        if policy['market'] == market:
            policy['rules'] = [r for r in policy['rules'] if r['fee_type'] != fee]


def vat_assertion(status='NOT_APPLICABLE_CONFIRMED'):
    return {**load_simulated_coverage_assertions()[0],
            'assertion_id': 'test-de-vat-confirmation', 'market': 'EU', 'eu_member_state': 'DE',
            'status': status, 'basis': '人工定义的独立模拟例：该商品及日期进口VAT明确不适用。',
            'source_url': 'https://example.invalid/coverage/de-vat-confirmation'}


def client_for(policies, assertions=(), source_kind='simulated'):
    repository = InMemoryPolicyRepository(policies, coverage_assertions=assertions,
        provenance=PolicyDatasetProvenance(source_kind=source_kind, version='test.coverage.v1'))
    app = create_app()
    app.dependency_overrides[get_policy_repository] = lambda: repository
    return TestClient(app), repository


def entry(result, fee='IMPORT_VAT'):
    return next(e for e in result['tax']['coverage']['entries'] if e['fee_type'] == fee)


# Expected states are stated independently; no expected values calculated by the engine.
@pytest.mark.parametrize('case,status,coverage,reason', [
    ('vat-present', 'COMPUTED', 'APPLICABLE_CONFIRMED', None),
    ('vat-missing', 'NOT_COMPUTABLE', 'COVERAGE_UNKNOWN', 'POLICY_COVERAGE_UNKNOWN'),
    ('vat-not-applicable', 'COMPUTED', 'NOT_APPLICABLE_CONFIRMED', None),
    ('vat-rate-missing', 'NOT_COMPUTABLE', 'COVERAGE_UNKNOWN', 'MISSING_RATE'),
    ('vat-conflict', 'MANUAL_REVIEW', 'CONFLICTING', 'CONFLICTING_RULES'),
    ('hs-missing', 'MANUAL_REVIEW', 'PENDING_VERIFICATION', 'MISSING_HS_CODE'),
    ('vat-expired', 'NOT_COMPUTABLE', 'COVERAGE_UNKNOWN', 'POLICY_COVERAGE_UNKNOWN'),
    ('vat-future', 'NOT_COMPUTABLE', 'COVERAGE_UNKNOWN', 'POLICY_COVERAGE_UNKNOWN'),
    ('multiple-candidates', 'MANUAL_REVIEW', 'CONFLICTING', 'CONFLICTING_RULES'),
    ('recoverability-unknown', 'NOT_COMPUTABLE', 'APPLICABLE_CONFIRMED', 'MISSING_VAT_RECOVERABILITY'),
    ('tax-base-missing', 'NOT_COMPUTABLE', 'APPLICABLE_CONFIRMED', 'MISSING_TAXABLE_VALUE'),
    ('pending-verification', 'MANUAL_REVIEW', 'PENDING_VERIFICATION', 'POLICY_COVERAGE_PENDING'),
])
def test_hand_defined_de_dispositions(case, status, coverage, reason):
    policies, request, assertions = setup_case()
    vat = vat_policy(policies)
    if case in {'vat-missing', 'vat-not-applicable', 'pending-verification'}:
        omit(policies, 'IMPORT_VAT')
    if case == 'vat-not-applicable':
        assertions.append(vat_assertion())
        request['product']['import_vat_recoverable'] = None  # unnecessary for an exempt tax
    if case == 'pending-verification':
        assertions.append(vat_assertion('PENDING_VERIFICATION'))
    if case == 'vat-rate-missing':
        vat['rules'][0]['rate'] = None
    if case in {'vat-conflict', 'multiple-candidates'}:
        alternative = deepcopy(vat)
        alternative['policy_id'] = 'other-vat-version'
        alternative['rules'][0]['rate'] = '0.20'
        if case == 'multiple-candidates':
            alternative['rules'][0]['hs_prefix'] = '8544'
        policies.append(alternative)
    if case == 'hs-missing':
        del request['product']['hs_code_candidate']
    if case == 'vat-expired':
        vat['effective_to'] = '2026-11-15'
    if case == 'vat-future':
        vat['effective_from'] = '2026-11-17'
    if case == 'recoverability-unknown':
        request['product']['import_vat_recoverable'] = None
    if case == 'tax-base-missing':
        request['product']['taxable_value'] = None
    http, repository = client_for(policies, assertions)
    response = http.post(BASE + '/calculate', json=request)
    assert response.status_code == 200
    result = response.json()
    assert result['status'] == status
    assert result['tax']['reason'] == reason
    assert entry(result)['status'] == coverage
    if status == 'COMPUTED':
        assert result['profit']['contribution_profit']['amount'] == '47.00'
        taxes = {x['fee_type']: x for x in result['tax']['tax_items']}
        assert taxes['FIXED_PARCEL_FEE']['amount']['amount'] == '2.00'
        assert taxes['AD_VALOREM_DUTY']['amount']['amount'] == '5.00'
        if case == 'vat-present':
            assert taxes['IMPORT_VAT']['amount']['amount'] == '10.83'
            assert taxes['IMPORT_VAT']['contribution_cost']['amount'] == '0.00'
        else:
            assert 'IMPORT_VAT' not in taxes  # not an invented zero-rate rule
    else:
        assert result['profit'] is None
        assert result['tax']['tax_items'] == []
    pack = result['evidence_pack']
    assert pack['version'] == 'haven.evidence.v2'
    assert pack['coverage_checks'][0]['coverage'] == result['tax']['coverage']
    assert pack['coverage_checks'][0]['final_status'] == status
    assert repository.snapshots[result['snapshot_id']]['result']['evidence_pack'] == pack
    if case in {'vat-expired', 'vat-future'}:
        row = next(r for r in result['tax']['coverage']['rule_audit'] if r['policy_id'] == 'demo-de-vat')
        assert row['outcome'] == 'NOT_MATCHED'
        assert row['reason'] == ('EXPIRED' if case == 'vat-expired' else 'NOT_YET_EFFECTIVE')


@pytest.mark.parametrize('missing', [None, 'FIXED_PARCEL_FEE', 'AD_VALOREM_DUTY', 'IMPORT_VAT'])
def test_us_has_its_own_explicit_coverage_evidence(missing):
    policies, request, assertions = setup_case('us')
    if missing == 'IMPORT_VAT':
        assertions = []
    elif missing:
        omit(policies, missing, 'US')
    http, _ = client_for(policies, assertions)
    result = http.post(BASE + '/calculate', json=request).json()
    if missing:
        assert result['status'] == 'NOT_COMPUTABLE'
        assert entry(result, missing)['status'] == 'COVERAGE_UNKNOWN'
        assert result['profit'] is None and result['tax']['tax_items'] == []
    else:
        assert result['status'] == 'COMPUTED'
        assert entry(result)['status'] == 'NOT_APPLICABLE_CONFIRMED'
        assert result['profit']['contribution_profit']['amount'] == '45.50'
        assert [r['amount']['amount'] for r in result['tax']['tax_items']] == ['3.50', '5.00']


@pytest.mark.parametrize('value', ['omitted', None, ''])
@pytest.mark.parametrize('endpoint', ['calculate', 'scenarios'])
def test_missing_origin_is_rejected_before_any_calculation(value, endpoint):
    policies, request, assertions = setup_case()
    if value == 'omitted':
        del request['product']['origin']
    else:
        request['product']['origin'] = value
    if endpoint == 'scenarios':
        request = {'product': request['product'], 'baseline_as_of': request['as_of'],
                   'scenario_as_of': request['as_of'], 'constraints': {'max_price_increase': '1'}}
    http, repository = client_for(policies, assertions)
    result = http.post(BASE + '/' + endpoint, json=request)
    assert result.status_code == 422
    assert any(r['loc'][-1] == 'origin' for r in result.json()['detail'])
    assert not repository.snapshots  # no misleading calculation/evidence for invalid input


@pytest.mark.parametrize('patch', [
    {'origin': 'JP'}, {'hs_prefix': '420292'}, {'eu_member_state': 'FR'},
    {'effective_to': '2026-11-15'}, {'effective_from': '2026-11-17'},
    {'status': 'APPLICABLE_CONFIRMED'}, {'status': 'COVERAGE_UNKNOWN'},
])
def test_non_applicability_is_not_inferred_from_out_of_scope_or_insufficient_assertions(patch):
    policies, request, assertions = setup_case()
    omit(policies, 'IMPORT_VAT')
    assertions.append({**vat_assertion(), **patch})
    http, _ = client_for(policies, assertions)
    result = http.post(BASE + '/calculate', json=request).json()
    assert result['status'] == 'NOT_COMPUTABLE'
    assert entry(result)['status'] == 'COVERAGE_UNKNOWN'
    assert result['profit'] is None


def test_simulated_exemptions_are_never_silently_used_in_standard_repository():
    policies, request, assertions = setup_case('us')
    http, _ = client_for(policies, assertions, 'unspecified')
    result = http.post(BASE + '/calculate', json=request).json()
    assert result['status'] == 'NOT_COMPUTABLE'
    assert any(r['reason'] == 'SIMULATED_ASSERTION_OUTSIDE_DEMO' for r in result['tax']['coverage']['assertion_audit'])


@pytest.mark.parametrize('kind', ['contradicts-rule', 'contradicts-assertion'])
def test_applicability_conflicts_require_manual_review(kind):
    policies, request, assertions = setup_case()
    assertions.append(vat_assertion())
    if kind == 'contradicts-assertion':
        omit(policies, 'IMPORT_VAT')
        assertions.append({**vat_assertion('APPLICABLE_CONFIRMED'), 'assertion_id': 'contradiction'})
    http, _ = client_for(policies, assertions)
    result = http.post(BASE + '/calculate', json=request).json()
    assert result['status'] == 'MANUAL_REVIEW'
    assert entry(result)['status'] == 'CONFLICTING'


@pytest.mark.parametrize('missing', ['FIXED_PARCEL_FEE', 'AD_VALOREM_DUTY'])
def test_vat_base_components_cannot_disappear_without_explicit_evidence(missing):
    policies, request, assertions = setup_case()
    omit(policies, missing)
    http, _ = client_for(policies, assertions)
    result = http.post(BASE + '/calculate', json=request).json()
    assert result['status'] == 'NOT_COMPUTABLE'
    assert result['tax']['tax_items'] == []
    assert entry(result, missing)['status'] == 'COVERAGE_UNKNOWN'


@pytest.mark.parametrize('zero', ['rate', 'taxable_value'])
def test_confirmed_zero_is_a_valid_amount_not_a_coverage_gap(zero):
    policies, request, assertions = setup_case()
    if zero == 'rate':
        vat_policy(policies)['rules'][0]['rate'] = '0'
    else:
        request['product']['taxable_value']['amount'] = '0'
    http, _ = client_for(policies, assertions)
    result = http.post(BASE + '/calculate', json=request).json()
    assert result['status'] == 'COMPUTED'
    assert entry(result)['status'] == 'APPLICABLE_CONFIRMED'
    vat = result['tax']['tax_items'][2]
    assert vat['amount']['amount'] == ('0.00' if zero == 'rate' else '0.38')


def test_all_categories_explicitly_inapplicable_is_allowed_without_tax_rules():
    policies, request, _ = setup_case()
    assertions = [{**vat_assertion(), 'assertion_id': fee, 'fee_type': fee}
                  for fee in ('FIXED_PARCEL_FEE', 'AD_VALOREM_DUTY', 'IMPORT_VAT')]
    http, _ = client_for([], assertions)
    result = http.post(BASE + '/calculate', json=request).json()
    assert result['status'] == 'COMPUTED'
    assert result['tax']['tax_items'] == []
    assert result['profit']['contribution_profit']['amount'] == '54.00'


def test_identical_duplicate_rules_are_audited_without_inventing_a_conflict():
    policies, request, assertions = setup_case()
    vat_policy(policies)['rules'].append(deepcopy(vat_policy(policies)['rules'][0]))
    http, _ = client_for(policies, assertions)
    result = http.post(BASE + '/calculate', json=request).json()
    assert result['status'] == 'COMPUTED'
    assert len(result['tax']['tax_items']) == 3


@pytest.mark.parametrize('format', ['result', 'evidence', 'html', 'zip'])
def test_scenarios_and_all_exports_cannot_bypass_coverage_gate(format):
    policies, request, assertions = setup_case()
    omit(policies, 'IMPORT_VAT')
    http, _ = client_for(policies, assertions)
    payload = {'product': request['product'], 'baseline_as_of': request['as_of'], 'scenario_as_of': request['as_of'],
               'adjustments': {'duty_rate': '0.20'}, 'constraints': {'max_price_increase': '1'}}
    response = http.post(BASE + '/scenarios?format=' + format, json=payload)
    assert response.status_code == 200
    if format == 'html':
        assert '覆盖未通过' in response.text and 'COVERAGE_UNKNOWN' in response.text
        return
    if format == 'zip':
        with ZipFile(BytesIO(response.content)) as archive:
            pack = json.loads(archive.read('evidence_pack.json'))
            assert pack['snapshot_id'] == json.loads(archive.read('manifest.json'))['snapshot_id']
            assert '覆盖未通过' in archive.read('report.html').decode()
    elif format == 'result':
        result = response.json()
        pack = result['evidence_pack']
        assert result['comparison']['preserve_contribution']['profit'] is None
        assert all(a['feasibility'] != 'feasible' for a in result['actions'])
    else:
        pack = response.json()
    assert pack['status'] == 'NOT_COMPUTABLE'
    assert all(o['profit'] is None and o['tax']['tax_items'] == [] for o in pack['outcomes'])
    assert all(not c['coverage']['complete'] for c in pack['coverage_checks'])


def test_expired_scenario_does_not_erase_valid_baseline_or_supply_final_strategy():
    policies, request, assertions = setup_case()
    vat_policy(policies)['effective_to'] = request['as_of']
    http, _ = client_for(policies, assertions)
    result = http.post(BASE + '/scenarios', json={
        'product': request['product'], 'baseline_as_of': request['as_of'], 'scenario_as_of': '2026-11-17',
        'constraints': {'max_price_increase': '1'},
    }).json()
    assert result['status'] == 'NOT_COMPUTABLE'
    assert result['comparison']['baseline']['profit']['contribution_profit']['amount'] == '47.00'
    assert result['comparison']['preserve_contribution']['profit'] is None
    assert not result['comparison']['scenarios'][0]['tax']['coverage']['complete']


@pytest.mark.parametrize('fee', ['SALES_TAX', 'PLATFORM_COLLECTED_TAX'])
def test_encountered_unimplemented_tax_categories_block_complete_results(fee):
    policies, request, assertions = setup_case()
    vat_policy(policies)['rules'].append({'fee_type': fee, 'rate': '0.1'})
    http, _ = client_for(policies, assertions)
    result = http.post(BASE + '/calculate', json=request).json()
    assert result['status'] == 'MANUAL_REVIEW'
    assert 'UNSUPPORTED_FEE_TYPE' in result['review_reasons']
    assert result['profit'] is None


@pytest.mark.parametrize('field', ['basis', 'policy_version', 'source_url', 'source_authority'])
def test_non_applicability_requires_nonblank_evidence_fields(field):
    with pytest.raises(ValidationError):
        CoverageAssertion.model_validate({**vat_assertion(), field: ''})


def test_historical_v2_evidence_can_still_be_rendered_without_coverage_extension():
    old = json.loads((FIXTURES / 'legacy_us_scenario_evidence.json').read_text(encoding='utf-8'))
    snapshot = deepcopy(old)
    html = build_trade_report_html(old)
    assert '未包含覆盖检查' in html
    assert old == snapshot and old['version'] == 'haven.evidence.v2'
    assert '106.02' in html


def test_database_adapter_reads_candidate_versions_without_migration_or_implicit_exemptions():
    policies, _, _ = setup_case()
    class Database:
        def fetchall(self, query, args):
            assert args == ('EU',)
            assert 'effective_from <=' not in query
            return [(json.dumps(p),) for p in policies if p['market'] == 'EU']
    repo = PostgresPolicyRepository(Database())
    from backend.domain.trade import MarketCode
    assert len(repo.list_policy_candidates(MarketCode.EU)) == 2
    assert repo.coverage_assertions() == ()
