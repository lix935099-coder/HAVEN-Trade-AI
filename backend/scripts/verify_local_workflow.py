"""Exercise local persistent workflow with the fictional golden cases over HTTP."""

import json
from pathlib import Path
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[2]


def main():
    cases = json.loads((ROOT / 'backend/tests/fixtures/trade/gold_skus.json').read_text(encoding='utf-8'))['cases']
    records = []
    with httpx.Client(base_url='http://127.0.0.1:8000', timeout=30, trust_env=False) as client:
        health = client.get('/health'); health.raise_for_status()
        capabilities = client.get('/capabilities'); capabilities.raise_for_status()
        assert 'product_workspace' in capabilities.json()['supported_features']
        base = '/api/v3/trade/workspace'
        for case in cases[:2]:
            request = case['request']
            product = {**request['product'], 'sku': 'ACCEPTANCE-' + case['case'] + '-' + str(uuid4())[:8]}
            saved = client.post(base + '/products', json={'profile': product}); saved.raise_for_status()
            version = saved.json()
            response = client.post(f"{base}/products/{version['product_id']}/calculations", json={
                'product_version_id': version['product_version_id'], 'as_of': request['as_of']})
            response.raise_for_status()
            result = response.json()
            assert result['profit']['contribution_profit']['amount'] == case['expected']['contribution_profit']
            history = client.get(f"{base}/calculations/{result['snapshot_id']}"); history.raise_for_status()
            assert history.json()['result'] == result
            for kind in ('json', 'html', 'zip'):
                export = client.get(f"{base}/calculations/{result['snapshot_id']}/evidence?format={kind}")
                export.raise_for_status()
            records.append({'sku': product['sku'], 'snapshot_id': result['snapshot_id'],
                            'product_version_id': version['product_version_id'],
                            'profit': result['profit']['contribution_profit']})
        report = {'status': 'passed', 'dataset': 'simulated', 'persistent': True, 'records': records}
    directory = ROOT / 'optimization-records/phase-02b-implementation'
    directory.mkdir(exist_ok=True)
    (directory / 'live-workflow-verification.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
