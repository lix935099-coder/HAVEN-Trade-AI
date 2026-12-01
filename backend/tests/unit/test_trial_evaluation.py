from backend.scripts.evaluate_trade_ai import evaluate


def test_evaluation_reports_denominators_errors_and_unmeasured_real_ai():
    report = evaluate()
    assert report['dataset'] == 'synthetic'
    assert report['case_count'] == 12
    assert report['methods']['empty_baseline']['recall'] == 0
    assert report['methods']['local_rules']['true_positive'] > 0
    assert report['methods']['local_rules']['false_positive'] == sum(len(case['false_positive']) for case in report['cases'])
    assert any(case['id'] == 'negation-scope-limit' for case in report['cases'])
    assert report['real_model']['status'] == 'NOT_RUN'
    assert report['policy_applicability']['accuracy'] is None
    assert report['methods']['local_rules']['latency_ms']['p95'] >= 0
