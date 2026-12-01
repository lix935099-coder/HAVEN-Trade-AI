"""Reproducible, synthetic-only attribute evaluation; no model or database calls."""
import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import median
from time import perf_counter

from backend.services.trade_ai_engine import analyze

DATASET = Path(__file__).resolve().parents[1] / 'tests/fixtures/trade/attribute_evaluation.json'


def _metrics(tp, fp, fn, exact, count, latencies):
    ordered = sorted(latencies)
    return {'true_positive': tp, 'false_positive': fp, 'false_negative': fn,
            'precision': tp / (tp + fp) if tp + fp else None,
            'recall': tp / (tp + fn) if tp + fn else None,
            'exact_cases': exact, 'total_cases': count,
            'latency_ms': {'measurements': len(ordered), 'p50': median(ordered),
                           'p95': ordered[max(0, math.ceil(len(ordered) * .95) - 1)]}}


def evaluate():
    raw = DATASET.read_bytes()
    fixture = json.loads(raw)
    if fixture['dataset'] != 'synthetic':
        raise ValueError('This evaluator only accepts its versioned synthetic fixture.')
    cases, elapsed = [], []
    tp = fp = fn = exact = gold_total = baseline_exact = quote_count = quote_correct = 0
    for item in fixture['cases']:
        gold = {(name, value.casefold()) for name, value in item['expected']}
        texts = {'product_description': item['description'], 'additional_facts': item['facts']}
        for _ in range(5):
            start = perf_counter()
            result = analyze(texts, [], [], 'offline', None)
            elapsed.append(round((perf_counter() - start) * 1000, 4))
        observed = {(fact['name'], fact['value'].casefold()) for fact in result['attributes']}
        correct, extra, missing = gold & observed, observed - gold, gold - observed
        tp += len(correct); fp += len(extra); fn += len(missing)
        exact += observed == gold; gold_total += len(gold); baseline_exact += not gold
        for fact in result['attributes']:
            quote_count += 1
            quote_correct += fact['quote'] in texts[fact['source']]
        cases.append({'id': item['id'], 'true_positive': len(correct), 'false_positive': sorted(extra),
                      'false_negative': sorted(missing), 'exact': observed == gold,
                      'manual_review_required': result['manual_review_required']})
    return {'dataset': 'synthetic', 'dataset_version': fixture['version'],
            'dataset_sha256': hashlib.sha256(raw).hexdigest(), 'scope': fixture['scope'],
            'case_count': len(cases), 'gold_attribute_pairs': gold_total,
            'methods': {'empty_baseline': _metrics(0, 0, gold_total, baseline_exact, len(cases), [0]),
                        'local_rules': _metrics(tp, fp, fn, exact, len(cases), elapsed)},
            'quote_location': {'correct': quote_correct, 'total': quote_count,
                               'rate': quote_correct / quote_count if quote_count else None,
                               'scope': 'Literal substring only, not semantic correctness.'},
            'real_model': {'status': 'NOT_RUN', 'reason': 'Offline evaluator never calls the provider.'},
            'hs_classification': {'status': 'NOT_EVALUATED', 'accuracy': None, 'reason': 'No verified full-code gold labels.'},
            'policy_applicability': {'status': 'NOT_EVALUATED', 'accuracy': None, 'reason': 'No verified real-policy gold labels.'},
            'cases': cases,
            'limitations': ['Small synthetic text set; not an estimate of real merchant accuracy.',
                            'Includes a complex-negation regression case; broader semantic negation is not validated.',
                            'Empty baseline latency is a zero-work reference, not a model performance comparison.']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = evaluate()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'case_count': report['case_count'], 'methods': report['methods'], 'real_model': report['real_model']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
