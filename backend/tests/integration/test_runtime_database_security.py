"""Run raw SQL as a non-owner role; service WHERE clauses cannot mask RLS bugs."""
import os
import json
from pathlib import Path
from uuid import uuid4
import psycopg2
from psycopg2 import sql
from psycopg2.extensions import make_dsn, parse_dsn
import pytest
from backend.services.product_store import ProductStore, WORKSPACE_ID
from backend.services.review_auth import ReviewAuth
from backend.tests.unit.test_product_store import profile


@pytest.fixture
def restricted():
    dsn = os.getenv('HAVEN_TEST_DSN')
    if not dsn:
        pytest.skip('Dedicated PostgreSQL test database required')
    target = parse_dsn(dsn)
    runtime = json.loads((Path(__file__).resolve().parents[3] / '.local-data/runtime-database.json').read_text(encoding='utf-8'))
    assert target['dbname'] == 'haven_test' and target['host'] == runtime['host']
    return ProductStore(make_dsn(**{**runtime, 'dbname': target['dbname']}))


def test_restricted_role_normal_product_auth_and_audit_flow(restricted):
    with restricted._transaction() as c:
        c.execute('SELECT current_user AS identity')
        assert c.fetchone()['identity'] == 'haven_workspace_local'
    saved = restricted.save_product(profile('restricted-' + uuid4().hex))
    assert restricted.get_current_version(saved['product_id'], 'US')['product_version_id'] == saved['product_version_id']
    auth = ReviewAuth(restricted)
    user = auth.create_user({'role': 'admin'}, 'rt' + uuid4().hex, 'Restricted test', 'restricted-test-password-123', 'reviewer')
    actor, token = auth.login(user['username'], 'restricted-test-password-123')
    assert auth.session_user(token)['id'] == actor['id']
    auth.change_password(actor, 'restricted-test-password-123', 'restricted-test-password-456')
    assert auth.session_user(token) is None


def test_raw_sql_cannot_read_or_insert_other_workspace(restricted):
    owner_dsn = os.environ['HAVEN_TEST_DSN']
    foreign_id, foreign_workspace = str(uuid4()), str(uuid4())
    with psycopg2.connect(owner_dsn) as connection, connection.cursor() as c:
        c.execute('INSERT INTO public.trade_product_identities(id,workspace_id,shop_key,seller_sku,sku_key) VALUES (%s,%s,%s,%s,%s)',
                  (foreign_id, foreign_workspace, 'foreign', foreign_id, foreign_id))
    try:
        with restricted._transaction() as c:
            c.execute('SELECT id FROM public.trade_product_identities WHERE id=%s', (foreign_id,))
            assert c.fetchone() is None
            c.execute("SELECT set_config('haven.workspace_id',%s,true)", (foreign_workspace,))
            c.execute('SELECT id FROM public.trade_product_identities WHERE id=%s', (foreign_id,))
            assert c.fetchone() is None
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            with restricted._transaction(write=True) as c:
                marker = str(uuid4())
                c.execute('INSERT INTO public.trade_product_identities(id,workspace_id,shop_key,seller_sku,sku_key) VALUES (%s,%s,%s,%s,%s)',
                          (marker, foreign_workspace, 'foreign', marker, marker))
    finally:
        with psycopg2.connect(owner_dsn) as connection, connection.cursor() as c:
            c.execute('DELETE FROM public.trade_product_identities WHERE id=%s', (foreign_id,))


@pytest.mark.parametrize('statement', [
    'DELETE FROM public.trade_product_identities WHERE false',
    'CREATE TABLE public.runtime_ddl_should_fail(id int)',
    'ALTER TABLE public.trade_products DISABLE ROW LEVEL SECURITY',
    'TRUNCATE public.trade_security_events',
    'UPDATE public.trade_security_events SET event_type=event_type WHERE false',
    'SET ROLE haven_local',
])
def test_runtime_cannot_delete_change_schema_or_escalate(restricted, statement):
    connection = psycopg2.connect(restricted.dsn)
    code = None
    try:
        with connection.cursor() as c:
            try: c.execute(statement)
            except psycopg2.Error as error: code = error.pgcode
    finally:
        connection.rollback()
        connection.close()
    assert code == '42501', 'Restricted identity unexpectedly accepted privileged SQL'


def test_all_workspace_tables_have_rls_and_runtime_cannot_own_them(restricted):
    with restricted._transaction() as c:
        c.execute("SELECT r.rolsuper,r.rolcreatedb,r.rolcreaterole,r.rolbypassrls FROM pg_roles r WHERE rolname=current_user")
        assert not any(c.fetchone().values())
        c.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' AND (tablename LIKE 'trade_%' OR tablename='calculation_snapshots') AND NOT rowsecurity")
        assert c.fetchall() == []
        c.execute("SELECT relname FROM pg_class WHERE relnamespace='public'::regnamespace AND relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user)")
        assert c.fetchall() == []
