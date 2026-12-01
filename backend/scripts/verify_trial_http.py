"""Local HTTP acceptance, including a synthetic viewer lifecycle; no secrets printed."""
import json
from pathlib import Path
import secrets
from uuid import uuid4
import httpx
from backend.services.workspace_database import runtime_configuration
import psycopg2

ROOT = Path(__file__).resolve().parents[2]
BASE = 'http://127.0.0.1:8000/api/v3/trade/workspace'


def main():
    report = {}
    with httpx.Client(timeout=20) as anonymous:
        report['anonymous_products_status'] = anonymous.get(BASE + '/products').status_code
        report['anonymous_history_status'] = anonymous.get(BASE + '/calculations').status_code
        assert report['anonymous_products_status'] == report['anonymous_history_status'] == 401
        assert anonymous.get(BASE + '/products', headers={'Origin': 'https://untrusted.invalid'}).status_code == 403
    credentials = json.loads((ROOT / '.local-data/review-admin.json').read_text(encoding='utf-8'))
    with httpx.Client(timeout=30) as admin, httpx.Client(timeout=30) as viewer:
        response = admin.post(BASE + '/auth/login', json={key: credentials[key] for key in ('username', 'password')})
        response.raise_for_status()
        target_id = None
        try:
            products = admin.get(BASE + '/products')
            products.raise_for_status()
            report['admin_product_count'] = len(products.json()['products'])
            report['business_data_cache_control'] = products.headers.get('cache-control')
            assert report['business_data_cache_control'] == 'no-store'
            snapshots = admin.get(BASE + '/calculations').json()['snapshots']
            if snapshots:
                exported = admin.get(BASE + '/calculations/' + snapshots[0]['snapshot_id'] + '/evidence?format=zip')
                exported.raise_for_status()
                report['authenticated_evidence_export'] = True
            username, password = 'trial' + uuid4().hex, secrets.token_urlsafe(24)
            response = admin.post(BASE + '/auth/users', json={'username': username, 'password': password,
                'display_name': '本机合成验收查看者（停用保留）', 'role': 'viewer'})
            response.raise_for_status()
            target_id = response.json()['id']
            response = viewer.post(BASE + '/auth/login', json={'username': username, 'password': password})
            response.raise_for_status()
            report['viewer_read_status'] = viewer.get(BASE + '/products').status_code
            report['viewer_write_status'] = viewer.post(BASE + '/products', json={'profile': {}}).status_code
            assert report['viewer_read_status'] == 200 and report['viewer_write_status'] == 403
            response = viewer.post(BASE + '/auth/password', json={'current_password': password, 'new_password': password + '-changed'})
            response.raise_for_status()
            assert viewer.get(BASE + '/products').status_code == 401
            report['password_revokes_session'] = True
            response = viewer.post(BASE + '/auth/login', json={'username': username, 'password': password + '-changed'})
            response.raise_for_status()
            response = admin.patch(BASE + '/auth/users/' + target_id, json={'active': False})
            response.raise_for_status()
            assert viewer.get(BASE + '/products').status_code == 401
            report['disable_revokes_session'] = True
            events = admin.get(BASE + '/auth/security-events').json()['events']
            report['security_events_verified'] = {'PASSWORD_CHANGED', 'ACCOUNT_DISABLED'} <= {row['event_type'] for row in events if row['target_id'] == target_id}
            assert report['security_events_verified']
            report['synthetic_viewer_disabled'] = True
        finally:
            if target_id:
                admin.patch(BASE + '/auth/users/' + target_id, json={'active': False})
            viewer.post(BASE + '/auth/logout')
            admin.post(BASE + '/auth/logout')
    with psycopg2.connect(**runtime_configuration()) as connection, connection.cursor() as c:
        c.execute('SELECT current_user')
        report['runtime_identity'] = c.fetchone()[0]
        assert report['runtime_identity'] == 'haven_workspace_local'
    output = ROOT / 'optimization-records/phase-05-06/http-verification.json'
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
