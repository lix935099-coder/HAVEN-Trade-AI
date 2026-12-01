"""Verify authenticated persistence against a local synthetic product."""
import json
from pathlib import Path
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / '.local-data'


def verify():
    marker = DATA / 'verification-snapshot.json'
    credentials = json.loads((DATA / 'review-admin.json').read_text())
    with httpx.Client(base_url='http://127.0.0.1:8000/api/v3/trade/workspace/', trust_env=False, timeout=30) as client:
        login = client.post('auth/login', json=credentials)
        login.raise_for_status()
        if marker.exists():
            expected = json.loads(marker.read_text(encoding='utf-8'))
        else:
            fixture = ROOT / 'backend/tests/fixtures/trade/gold_skus.json'
            case = json.loads(fixture.read_text(encoding='utf-8'))['cases'][0]['request']
            product = dict(case['product'], sku='VERIFY-' + uuid4().hex[:8])
            response = client.post('products', json={'profile': product})
            response.raise_for_status()
            version = response.json()
            response = client.post(f"products/{version['product_id']}/calculations", json={
                'as_of': case['as_of'], 'product_version_id': version['product_version_id']})
            response.raise_for_status()
            expected = response.json()
        history = client.get('calculations/' + expected['snapshot_id'])
        history.raise_for_status()
        if history.json()['result'] != expected:
            raise RuntimeError('Stored calculation differs from original result.')
        marker.write_text(json.dumps(expected), encoding='utf-8')
        client.post('auth/logout').raise_for_status()
        print('Authenticated product and calculation history verified.')


if __name__ == '__main__':
    verify()
