"""Capture official source documents for human curation, without enabling tax rules."""

import hashlib
import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.services.official_policy_intake import SOURCES as CATALOG

ROOT = Path(__file__).resolve().parents[2]
SOURCES = {key: (row['title'], row['url']) for key, row in CATALOG.items()}
HOSTS = {urlsplit(row['url']).hostname for row in CATALOG.values()}


def capture(client, url, max_bytes=5 * 1024 * 1024):
    deadline = time.monotonic() + 45
    for _ in range(5):
        if time.monotonic() > deadline:
            raise ValueError('Official source capture deadline exceeded.')
        parts = urlsplit(url)
        if parts.scheme != 'https' or parts.hostname not in HOSTS or parts.username or parts.password or parts.port not in {None,443}:
            raise ValueError('Only the listed official HTTPS hosts are allowed.')
        with client.stream('GET', url) as response:
            if response.is_redirect:
                url = str(response.url.join(response.headers['location']))
                continue
            response.raise_for_status()
            data = bytearray()
            for chunk in response.iter_bytes():
                if time.monotonic() > deadline:
                    raise ValueError('Official source capture deadline exceeded.')
                data.extend(chunk)
                if len(data) > max_bytes:
                    raise ValueError(f'Official source exceeds the {max_bytes // (1024 * 1024)} MB capture limit.')
            return bytes(data), str(response.url), response.headers.get('content-type', '')
    raise ValueError('Too many official-source redirects.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ingest', action='store_true')
    parser.add_argument('--source', action='append', choices=sorted(SOURCES), help='Limit refresh to selected official sources; other versions are retained.')
    arguments = parser.parse_args()
    directory = ROOT / '.local-data' / 'policy-sources'
    directory.mkdir(parents=True, exist_ok=True)
    def fetch_one(item):
        source_id, (title, url) = item
        max_bytes = CATALOG[source_id].get('max_bytes', 5 * 1024 * 1024)
        direct_source = CATALOG[source_id].get('direct_https', False)
        with httpx.Client(timeout=15, follow_redirects=False, trust_env=not direct_source) as client:
            row = {'source_id': source_id, 'title': title, 'requested_url': url,
                   'retrieved_at': datetime.now(timezone.utc).isoformat(),
                   'usable_for_calculation': False,
                   'review_status': 'AWAITING_RULE_CURATION'}
            try:
                try:
                    content, final_url, content_type = capture(client, url, max_bytes)
                    row['transport'] = 'direct_https' if direct_source else 'environment'
                except (httpx.ConnectTimeout, httpx.ConnectError) as error:
                    # Some configured proxies cannot negotiate TLS for the law host.
                    # Retry only connection failures, never access-denied responses.
                    row['initial_connection_error'] = type(error).__name__
                    with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as direct:
                        content, final_url, content_type = capture(direct, url, max_bytes)
                    row['transport'] = 'direct_https'
                fingerprint = hashlib.sha256(content).hexdigest()
                filename = f'{source_id}-{fingerprint}.bin'
                archive = directory / filename
                if archive.exists() and archive.read_bytes() != content:
                    raise ValueError('An existing frozen archive has been modified.')
                if not archive.exists():
                    archive.write_bytes(content)
                row.update(fetch_status='CAPTURED', final_url=final_url, content_type=content_type,
                           sha256=fingerprint, bytes=len(content), captured_file=filename)
            except (httpx.HTTPError, ValueError) as error:
                row.update(fetch_status='UNAVAILABLE', error=type(error).__name__)
            return row
    with ThreadPoolExecutor(max_workers=3) as pool:
        selected_sources = {key: value for key, value in SOURCES.items() if not arguments.source or key in arguments.source}
        records = list(pool.map(fetch_one, selected_sources.items()))
    # Preserve every attempt separately; refresh failures never replace old bytes.
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')
    (directory / f'attempts-{stamp}.json').write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding='utf-8')
    old_path = directory / 'manifest.json'
    previous = json.loads(old_path.read_text(encoding='utf-8')) if old_path.exists() else []
    previous_by_id = {row['source_id']: row for row in previous}
    for row in records:
        if row['fetch_status'] == 'UNAVAILABLE' and previous_by_id.get(row['source_id'], {}).get('fetch_status') == 'CAPTURED':
            row['last_success'] = previous_by_id[row['source_id']]
        elif row['fetch_status'] == 'UNAVAILABLE' and previous_by_id.get(row['source_id'], {}).get('last_success'):
            row['last_success'] = previous_by_id[row['source_id']]['last_success']
    new_by_id = {row['source_id']: row for row in records}
    merged = [new_by_id.get(key, previous_by_id.get(key)) for key in SOURCES if key in new_by_id or key in previous_by_id]
    (directory / 'manifest.json').write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding='utf-8')
    if arguments.ingest:
        from backend.services.product_store import ProductStore
        from backend.services.official_policy_store import OfficialPolicyStore
        from psycopg2.extensions import make_dsn
        config = json.loads((ROOT / '.local-data/database.json').read_text(encoding='utf-8'))
        store = OfficialPolicyStore(ProductStore(make_dsn(**config)))
        for earlier in previous:
            success = earlier if earlier.get('fetch_status') == 'CAPTURED' else earlier.get('last_success')
            if success and earlier['source_id'] in SOURCES:
                raw = (directory / f'{earlier["source_id"]}-{success["sha256"]}.bin').read_bytes()
                store.ingest(earlier['source_id'], raw, success)
                if earlier.get('fetch_status') == 'UNAVAILABLE':
                    store.failed_attempt(earlier['source_id'], earlier.get('error', 'Unavailable'), earlier['retrieved_at'])
        for row in records:
            if row['fetch_status'] == 'CAPTURED':
                raw = (directory / row['captured_file']).read_bytes()
                row['intake'] = store.ingest(row['source_id'], raw, row)
            else:
                store.failed_attempt(row['source_id'], row['error'], row['retrieved_at'])
    print(json.dumps([{key: row.get(key) for key in ('source_id','fetch_status','sha256','error','intake')} for row in records], ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
