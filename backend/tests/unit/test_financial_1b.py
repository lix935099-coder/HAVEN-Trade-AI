"""Financial input contracts, exact constraints and cent-price boundary regressions."""

import json
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.domain.trade import FeeType, Money, ProductCostProfile, TariffRule
from backend.schemas.v3.trade import CalculationRequest
from backend.scripts.demo_haven import create_demo_app
from backend.services.profit_engine import TaxItem, calculate_contribution_profit, calculate_target_price
from backend.services.scenario_engine import ScenarioAdjustments


FIXTURES = Path(__file__).parents[1] / 'fixtures/trade'
CASES = json.loads((FIXTURES / 'gold_skus.json').read_text(encoding='utf-8'))['cases']
BASE = '/api/v3/trade'


def inputs(case='us', **updates):
    row = json.loads(json.dumps(next(c['request'] for c in CASES if c['case'] == case)))
    row['product'].update(updates)
    return row


def free_profile(**updates):
    row = inputs()['product']
    row.update({k: '0' for k in ('purchase_cost', 'packaging', 'first_mile', 'last_mile',
                               'platform_fee_rate', 'ad_fee_rate', 'return_loss_rate', 'target_contribution_margin')})
    row.update(updates)
    return ProductCostProfile.model_validate(row)


@pytest.mark.parametrize('field', ['sale_price', 'purchase_cost', 'packaging', 'first_mile', 'last_mile'])
@pytest.mark.parametrize('value,expected', [(0, '0.00'), ('2.345', '2.35'), (1, '1.00'), ('9999999999.99', '9999999999.99')])
def test_money_fields_preserve_zero_and_round_only_at_the_cent_boundary(field, value, expected):
    product = CalculationRequest.model_validate(inputs(**{field: value})).product
    assert getattr(product, field) == Decimal(expected)


@pytest.mark.parametrize('field', ['sale_price', 'purchase_cost', 'packaging', 'first_mile', 'last_mile'])
@pytest.mark.parametrize('value', ['', '-0.001', '-1', '10000000000', '9999999999.995'])
def test_invalid_money_never_silently_becomes_zero(field, value):
    with pytest.raises(ValidationError):
        CalculationRequest.model_validate(inputs(**{field: value}))


@pytest.mark.parametrize('field', ['purchase_cost', 'packaging', 'first_mile', 'last_mile',
                                  'platform_fee_rate', 'ad_fee_rate', 'return_loss_rate', 'target_contribution_margin'])
@pytest.mark.parametrize('value', [None, ''])
def test_required_financial_fields_reject_null_and_empty(field, value):
    with pytest.raises(ValidationError):
        CalculationRequest.model_validate(inputs(**{field: value}))


@pytest.mark.parametrize('field', ['platform_fee_rate', 'ad_fee_rate', 'return_loss_rate', 'target_contribution_margin'])
@pytest.mark.parametrize('value', ['0', '0.20', '0.455', '0.99', '1'])
def test_financial_fraction_range_is_not_display_rounded(field, value):
    assert getattr(CalculationRequest.model_validate(inputs(**{field: value})).product, field) == Decimal(value)


@pytest.mark.parametrize('field', ['platform_fee_rate', 'ad_fee_rate', 'return_loss_rate', 'target_contribution_margin'])
@pytest.mark.parametrize('value', ['-0.001', '1.0001'])
def test_financial_fraction_outside_zero_to_one_is_rejected(field, value):
    with pytest.raises(ValidationError):
        CalculationRequest.model_validate(inputs(**{field: value}))


@pytest.mark.parametrize('value,status', [(None, 'NOT_COMPUTABLE'), ('0', 'NOT_COMPUTABLE'), ('0.004', 'NOT_COMPUTABLE'), ('0.005', 'COMPUTED'), ('0.01', 'COMPUTED')])
def test_missing_or_zero_sale_price_is_explicitly_uncomputable(value, status):
    result = calculate_contribution_profit(free_profile(sale_price=value), [])
    assert result.status.value == status
    if status == 'NOT_COMPUTABLE':
        assert result.reason == 'sale_price'


@pytest.mark.parametrize('value,code,reason', [(None, 200, 'MISSING_TAXABLE_VALUE'), ('', 422, None),
    ('0', 200, 'NO_APPLICABLE_RULE'), ('2.345', 200, 'NO_APPLICABLE_RULE'), ('-0.001', 422, None), ('10000000000', 422, None)])
def test_customs_value_null_empty_zero_positive_and_invalid(value, code, reason):
    body = inputs(taxable_value=None if value is None else {'amount': value, 'currency': 'USD'})
    response = TestClient(create_demo_app()).post(BASE + '/calculate', json=body)
    assert response.status_code == code
    if code == 200:
        assert response.json()['tax']['reason'] == reason
        if value == '0':
            # 0 remains an explicit valid input. C01 now blocks the uncovered
            # duty range below the fixture's minimum value of 10, rather than
            # treating that absent rule as a zero duty.
            assert response.json()['evidence_pack']['input_snapshot']['product']['taxable_value']['amount'] == '0.00'
            assert response.json()['profit'] is None
            assert response.json()['status'] == 'MANUAL_REVIEW'


@pytest.mark.parametrize('currency', ['USD', 'EUR', 'CNY'])
def test_single_currency_costs_do_not_perform_implicit_conversion(currency):
    profile = free_profile(currency=currency, taxable_value={'amount': '50', 'currency': currency}, purchase_cost='20')
    result = calculate_contribution_profit(profile, [])
    assert result.contribution_profit == Money(amount='80', currency=currency)


@pytest.mark.parametrize('currency', ['EUR', 'CNY'])
def test_mixed_customs_currency_is_refused(currency):
    result = TestClient(create_demo_app()).post(BASE + '/calculate', json=inputs(
        taxable_value={'amount': '50', 'currency': currency})).json()
    assert result['status'] == 'NOT_COMPUTABLE'
    assert result['tax']['reason'] == 'CURRENCY_MISMATCH'


def test_rmb_is_not_a_valid_currency_code():
    with pytest.raises(ValidationError):
        free_profile(currency='RMB')


@pytest.mark.parametrize('vat,code,profit', [(True, 200, '47.00'), (False, 200, '36.17'),
    (0, 200, '36.17'), (None, 200, None), ('', 422, None), (-1, 422, None), (2, 422, None)])
def test_vat_treatment_separates_charge_and_contribution_cost(vat, code, profit):
    response = TestClient(create_demo_app()).post(BASE + '/calculate', json=inputs('eu-de', import_vat_recoverable=vat))
    assert response.status_code == code
    if code != 200:
        return
    result = response.json()
    if profit is None:
        assert result['tax']['reason'] == 'MISSING_VAT_RECOVERABILITY'
    else:
        assert result['profit']['contribution_profit']['amount'] == profit
        item = next(t for t in result['tax']['tax_items'] if t['fee_type'] == 'IMPORT_VAT')
        assert item['amount']['amount'] == '10.83'
        assert item['contribution_cost']['amount'] == ('0.00' if vat else '10.83')


@pytest.mark.parametrize('fixed,rates,target,expected', [
    ('0', ('0', '0', '0'), '0', '0.01'),
    ('0', ('0', '0', '0'), '1', '0.01'),
    ('0', ('0.5', '0.5', '0'), '0', '0.02'),
    ('0.01', ('0.49', '0.49', '0.02'), '0', '0.01'),
    ('0', ('0.1', '0', '0'), '1', '0.01'),
    ('20', ('0', '0', '0'), '0.20', '25.00'),
    ('20', ('0', '0', '0'), '0.455', '36.70'),
    ('20', ('0', '0', '0'), '0.99', '2000.00'),
    ('20', ('0', '0', '0'), '0.9999', '200000.00'),
])
def test_minimum_cent_price_across_zero_cost_and_high_target_boundaries(fixed, rates, target, expected):
    profile = free_profile(purchase_cost=fixed, platform_fee_rate=rates[0], ad_fee_rate=rates[1], return_loss_rate=rates[2])
    price = calculate_target_price(profile, [], Decimal(target))
    assert price.amount == Decimal(expected)
    profit = calculate_contribution_profit(profile.model_copy(update={'sale_price': price.amount}), [])
    assert profit.contribution_profit.amount >= price.amount * Decimal(target)


@pytest.mark.parametrize('updates,target,reason', [
    ({'purchase_cost': '1'}, '1', 'unattainable_margin'),
    ({'platform_fee_rate': '1', 'ad_fee_rate': '1'}, '0', 'unattainable_margin'),
    ({}, '1.01', 'invalid_margin'),
    ({'purchase_cost': '9999999999.99'}, '0.99', 'price_out_of_range'),
    ({'purchase_cost': '0.01', 'platform_fee_rate': '0.5', 'ad_fee_rate': '0.49999999'}, '0', 'price_search_budget_exceeded'),
])
def test_unsolved_prices_distinguish_proof_range_and_budget(updates, target, reason):
    with pytest.raises(ValueError, match=f'^{reason}$'):
        calculate_target_price(free_profile(**updates), [], Decimal(target))


@pytest.mark.parametrize('tax,expected', [('0', '0.01'), ('1000000', '1250000.00')])
def test_zero_and_large_tax_are_still_costs_in_target_price(tax, expected):
    items = [TaxItem(FeeType.FIXED_PARCEL_FEE, Money(amount=tax, currency='USD'))]
    assert calculate_target_price(free_profile(), items, Decimal('0.2')).amount == Decimal(expected)


def test_solver_matches_independent_exhaustive_cent_oracle():
    # Covers both sides of slope zero; cent fees can jump together, invalidating binary search.
    for rates in [('0.49','0.49','0.02'), ('0.5','0.5','0'), ('0.7','0.4','0'), ('0.1','0.05','0.02')]:
        for fixed in ['0', '0.01', '0.03']:
            for target in ['0', '0.2', '1']:
                profile = free_profile(purchase_cost=fixed, platform_fee_rate=rates[0], ad_fee_rate=rates[1], return_loss_rate=rates[2])
                candidates = [Decimal(n)/100 for n in range(1, 501)]
                expected = next((p for p in candidates if p - Decimal(fixed) - sum(
                    (p * Decimal(r)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP) for r in rates
                ) >= p * Decimal(target)), None)
                try:
                    actual = calculate_target_price(profile, [], Decimal(target)).amount
                except ValueError as error:
                    assert str(error) == 'unattainable_margin'
                    actual = None
                assert actual == expected


def scenario(http, case='us', **product_updates):
    row = inputs(case, **product_updates)
    return http.post(BASE + '/scenarios', json={
        'product': row['product'], 'baseline_as_of': row['as_of'], 'scenario_as_of': row['as_of'],
        'adjustments': {'duty_rate': '0.20'},
        'constraints': {'max_price_increase': '1', 'min_contribution_margin': '0.455'},
    }).json()


@pytest.mark.parametrize('case,original,preserved', [('us', '45.50', '106.02'), ('eu-de', '47.00', '106.02')])
def test_three_presets_and_preserved_contribution_keep_gold_amounts(case, original, preserved):
    result = scenario(TestClient(create_demo_app()), case)
    comparison = result['comparison']
    assert comparison['baseline']['profit']['contribution_profit']['amount'] == original
    assert [s['profit']['revenue']['amount'] for s in comparison['scenarios']] == ['105.00','102.50','100.00']
    full = comparison['scenarios'][0]['changes']
    assert full['original_price']['amount'] == '100.00'
    assert full['additional_tax']['amount'] == full['price_adjustment']['amount'] == '5.00'
    assert full['contribution_change']['amount'] == '-0.85'
    assert Decimal(full['contribution_change_rate']) == Decimal('-.85') / Decimal(original)
    keep = comparison['preserve_contribution']
    assert keep['profit']['revenue']['amount'] == preserved
    assert keep['profit']['contribution_profit']['amount'] == original
    assert keep['changes']['contribution_change']['amount'] == '0.00'
    assert result['evidence_pack']['outcomes'][-1]['changes'] == keep['changes']
    # Independent arithmetic verifies the adjacent lower cent fails the target.
    previous = Decimal(preserved) - Decimal('.01')
    fees = sum((previous * Decimal(r)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP) for r in ['.10','.05','.02'])
    scenario_fixed = Decimal('42.50') if case == 'us' else Decimal('41.00')
    assert previous - scenario_fixed - fees < Decimal(original)


@pytest.mark.parametrize('cost', ['65.5', '66.5'])
def test_zero_and_negative_baseline_do_not_produce_misleading_change_percent(cost):
    result = scenario(TestClient(create_demo_app()), purchase_cost=cost)
    changes = result['comparison']['scenarios'][0]['changes']
    assert changes['contribution_change_rate'] is None
    assert changes['contribution_change_reason'] == 'NONPOSITIVE_BASELINE_CONTRIBUTION'


@pytest.mark.parametrize('minimum', ['0.455', '0.454960000000000000000000000001'])
def test_display_rounding_cannot_satisfy_strict_margin_constraint(minimum):
    http = TestClient(create_demo_app())
    row = inputs(sale_price='1000', purchase_cost='357.54')
    payload = {'product': row['product'], 'baseline_as_of': row['as_of'], 'scenario_as_of': row['as_of'],
               'constraints': {'max_price_increase': '1', 'min_contribution_margin': minimum}}
    result = http.post(BASE + '/scenarios', json=payload).json()
    profit = result['comparison']['baseline']['profit']
    assert profit['contribution_profit']['amount'] == '454.96'
    assert profit['contribution_margin'] == '0.45496'
    assert all(a['feasibility'] == 'infeasible' for a in result['actions'][:3])
    assert all('MIN_CONTRIBUTION_MARGIN_NOT_MET' in a['reasons'] for a in result['actions'][:3])
    package = http.post(BASE + '/scenarios?format=zip', json=payload)
    with ZipFile(BytesIO(package.content)) as archive:
        pack = json.loads(archive.read('evidence_pack.json'))
        report = archive.read('report.html').decode()
        manifest = json.loads(archive.read('manifest.json'))
    assert pack['version'] == 'haven.evidence.v2'
    assert '45.50%' in report and '0.45496' in report
    assert pack['snapshot_id'] == manifest['snapshot_id']
    assert pack['snapshot_id'] in report
    assert pack['financial_basis']['metric'] == '单件贡献利润'
    assert '当前模型未纳入' in report and '维持原贡献利润' in report


@pytest.mark.parametrize('value,valid', [(None, False), ('', False), ('0', True), ('2.345', True), ('-0.001', False), ('10000000000', False)])
def test_policy_fixed_fee_input_contract(value, valid):
    fields = {'fee_type': 'FIXED_PARCEL_FEE', 'fixed_amount': {'amount': value, 'currency': 'USD'}}
    if valid:
        assert TariffRule.model_validate(fields).fixed_amount.amount >= 0
    else:
        with pytest.raises(ValidationError):
            TariffRule.model_validate(fields)


@pytest.mark.parametrize('fee', ['AD_VALOREM_DUTY', 'IMPORT_VAT'])
@pytest.mark.parametrize('value,valid', [(None, True), ('', False), ('0', True), ('0.19', True), ('2', True), ('-0.001', False)])
def test_policy_rates_can_exceed_one_but_cannot_be_negative(fee, value, valid):
    if valid:
        rule = TariffRule(fee_type=fee, rate=value)
        assert rule.rate == (None if value is None else Decimal(value))
    else:
        with pytest.raises(ValidationError):
            TariffRule(fee_type=fee, rate=value)


@pytest.mark.parametrize('field', ['first_mile', 'last_mile'])
@pytest.mark.parametrize('value,valid', [(None, True), ('', False), ('0', True), ('2.34', True), ('2.345', False), ('-1', False), ('9999999999.99', True), ('10000000000', False)])
def test_scenario_logistics_empty_zero_and_precision_contract(field, value, valid):
    if valid:
        assert getattr(ScenarioAdjustments(**{field: value}), field) == (None if value is None else Decimal(value))
    else:
        with pytest.raises(ValidationError):
            ScenarioAdjustments(**{field: value})


def test_preservation_uses_changed_logistics_without_repricing_the_three_tax_presets():
    http = TestClient(create_demo_app())
    row = inputs()
    result = http.post(BASE + '/scenarios', json={
        'product': row['product'], 'baseline_as_of': row['as_of'], 'scenario_as_of': row['as_of'],
        'adjustments': {'first_mile': '8'}, 'constraints': {'max_price_increase': '0.06'},
    }).json()
    comparison = result['comparison']
    assert [s['profit']['revenue']['amount'] for s in comparison['scenarios']] == ['100.00'] * 3
    assert comparison['preserve_contribution']['profit']['revenue']['amount'] == '106.02'
    assert comparison['preserve_contribution']['profit']['contribution_profit']['amount'] == '45.50'
    action = next(a for a in result['actions'] if a['kind'] == 'preserve_contribution')
    assert action['feasibility'] == 'infeasible'
    assert action['reasons'] == ['MAX_PRICE_INCREASE_EXCEEDED']


def test_preservation_cannot_bypass_unknown_vat_and_zero_sloped_loss_is_unattainable():
    http = TestClient(create_demo_app())
    result = scenario(http, 'eu-de', import_vat_recoverable=None)
    assert result['comparison']['preserve_contribution']['reason'] == 'MISSING_VAT_RECOVERABILITY'
    result = scenario(http, platform_fee_rate='0.5', ad_fee_rate='0.5', return_loss_rate='0')
    assert result['status'] == 'COMPUTED'
    assert result['comparison']['preserve_contribution']['reason'] == 'unattainable_margin'
    assert 'unattainable_margin' in result['review_reasons']


def test_long_fractional_rate_is_not_rounded_before_cent_fee_calculation():
    profile = free_profile(sale_price='1', platform_fee_rate='0.004999999999999999999999999999999999')
    profit = calculate_contribution_profit(profile, [])
    assert profit.controllable_costs['platform_fee'].amount == Decimal('0')
    assert profit.contribution_profit.amount == Decimal('1')
