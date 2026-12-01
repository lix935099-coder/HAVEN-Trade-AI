"""Make a local backup, restore into a NEW database and compare frozen records."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
from zipfile import ZipFile, ZIP_DEFLATED
from datetime import datetime, timezone

import psycopg2
from psycopg2 import sql

ROOT = Path(__file__).resolve().parents[2]
TABLES = ('trade_product_identities', 'trade_products', 'trade_import_batches',
          'calculation_snapshots', 'trade_local_reviews', 'trade_local_review_events',
          'trade_review_users', 'trade_review_sessions', 'trade_review_tasks', 'trade_review_events',
          'trade_policy_documents', 'trade_policy_candidates', 'trade_policy_source_attempts',
          'trade_policy_candidate_events', 'trade_policy_packages', 'trade_policy_package_events', 'trade_ai_runs',
          'trade_import_batch_keys', 'trade_review_login_limits', 'trade_security_events',
          'tariff_policies', 'tariff_rules', 'decision_scenarios', 'haven_local_migrations')


def digest(config):
    results = {}
    with psycopg2.connect(**config) as connection, connection.cursor() as cursor:
        for table in TABLES:
            cursor.execute(sql.SQL('SELECT to_jsonb(t)::text FROM public.{} t ORDER BY to_jsonb(t)::text').format(sql.Identifier(table)))
            rows = [row[0] for row in cursor.fetchall()]
            results[table] = {'count': len(rows), 'sha256': hashlib.sha256('\n'.join(rows).encode()).hexdigest()}
    return results


def security_digest(config):
    with psycopg2.connect(**config) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT tablename,policyname,permissive,roles,cmd,qual,with_check FROM pg_policies WHERE schemaname='public' ORDER BY tablename,policyname")
        policies = cursor.fetchall()
        cursor.execute("SELECT table_name,privilege_type FROM information_schema.role_table_grants WHERE table_schema='public' AND grantee='haven_workspace_runtime' ORDER BY table_name,privilege_type")
        grants = cursor.fetchall()
        cursor.execute("SELECT table_name,column_name,privilege_type FROM information_schema.role_column_grants WHERE table_schema='public' AND grantee='haven_workspace_runtime' ORDER BY table_name,column_name,privilege_type")
        columns = cursor.fetchall()
        cursor.execute("SELECT tablename,rowsecurity FROM pg_tables WHERE schemaname='public' ORDER BY tablename")
        tables = cursor.fetchall()
    raw = json.dumps([policies, grants, columns, tables], ensure_ascii=True, sort_keys=True)
    return {'sha256': hashlib.sha256(raw.encode()).hexdigest(), 'policies': len(policies),
            'runtime_table_grants': len(grants), 'rls_tables': sum(row[1] for row in tables)}


def backup_sources(config, directory, stamp):
    """Include the frozen bytes referenced by database documents, not credentials."""
    with psycopg2.connect(**config) as connection, connection.cursor() as cursor:
        cursor.execute('SELECT filename,sha256 FROM public.trade_policy_documents ORDER BY filename')
        documents = cursor.fetchall()
    bundle = directory / f'haven_sources_{stamp}.zip'
    expected = {}
    with ZipFile(bundle, 'w', ZIP_DEFLATED) as archive:
        for filename, digest_value in documents:
            if Path(filename).name != filename:
                raise RuntimeError('Invalid source archive filename.')
            source = (ROOT / '.local-data/policy-sources' / filename).resolve()
            if source.parent != (ROOT / '.local-data/policy-sources').resolve():
                raise RuntimeError('Source archive escapes directory.')
            raw = source.read_bytes()
            if hashlib.sha256(raw).hexdigest() != digest_value:
                raise RuntimeError('Frozen source archive checksum mismatch before backup.')
            expected[filename] = digest_value
            archive.writestr(filename, raw)
    restored = directory / f'restored_sources_{stamp}'
    restored.mkdir()
    with ZipFile(bundle) as archive:
        for filename in expected:
            raw = archive.read(filename)
            if hashlib.sha256(raw).hexdigest() != expected[filename]:
                raise RuntimeError('Restored source archive checksum mismatch.')
            (restored / filename).write_bytes(raw)
    actual = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in restored.iterdir()}
    if actual != expected:
        raise RuntimeError('Restored official source files differ.')
    return {'archive': bundle.name, 'sha256': hashlib.sha256(bundle.read_bytes()).hexdigest(),
            'files': len(expected), 'matches': actual == expected}


def main():
    config = json.loads((ROOT / '.local-data/database.json').read_text(encoding='utf-8'))
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')
    directory = ROOT / '.local-data/backups'
    directory.mkdir(exist_ok=True)
    backup = directory / f'haven_{stamp}.dump'
    env = dict(os.environ, **{f'PG{key.upper()}': str(value) for key, value in config.items() if key != 'dbname'})
    subprocess.run([str(ROOT / '.local-runtime/pgsql/bin/pg_dump.exe'), '-d', config['dbname'],
                    '-Fc', '-f', str(backup)], env=env, check=True)
    restore_name = f'haven_restore_{stamp}'
    admin = psycopg2.connect(**{**config, 'dbname': 'postgres'})
    try:
        admin.autocommit = True
        with admin.cursor() as cursor:
            cursor.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(restore_name)))
    finally:
        admin.close()
    subprocess.run([str(ROOT / '.local-runtime/pgsql/bin/pg_restore.exe'), '-d', restore_name,
                    '--exit-on-error', str(backup)], env=env, check=True)
    before = digest(config)
    after = digest({**config, 'dbname': restore_name})
    security_before = security_digest(config)
    security_after = security_digest({**config, 'dbname': restore_name})
    source_files = backup_sources(config, directory, stamp)
    report = {'backup': backup.name, 'backup_sha256': hashlib.sha256(backup.read_bytes()).hexdigest(),
              'restore_database': restore_name, 'matches': before == after, 'tables': before,
              'database_security': {'before': security_before, 'after': security_after, 'matches': security_before == security_after},
              'official_source_files': source_files}
    (directory / f'verification_{stamp}.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))
    if before != after or security_before != security_after:
        raise RuntimeError('Restored data differs from source.')


if __name__ == '__main__':
    main()
