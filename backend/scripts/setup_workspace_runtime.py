"""Provision the fixed local workspace runtime identity; never print credentials."""
import json
from pathlib import Path
import secrets
import psycopg2
from psycopg2 import sql

ROOT = Path(__file__).resolve().parents[2]
ROLE = 'haven_workspace_local'
GROUP = 'haven_workspace_runtime'


def provision():
    owner = json.loads((ROOT / '.local-data/database.json').read_text(encoding='utf-8'))
    if owner['host'] != '127.0.0.1':
        raise RuntimeError('Only the project loopback database may be configured.')
    target = ROOT / '.local-data/runtime-database.json'
    runtime = json.loads(target.read_text(encoding='utf-8')) if target.exists() else {
        **owner, 'user': ROLE, 'password': secrets.token_urlsafe(32)}
    if any(runtime.get(key) != owner[key] for key in ('host', 'port', 'dbname')) or runtime.get('user') != ROLE:
        raise RuntimeError('Runtime configuration scope mismatch.')
    with psycopg2.connect(**owner) as connection, connection.cursor() as c:
        c.execute('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=%s', (GROUP,))
        group = c.fetchone()
        if group is None or any(group):
            raise RuntimeError('Apply migration 013 before provisioning the runtime identity.')
        c.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (ROLE,))
        if c.fetchone() is None:
            c.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %s').format(sql.Identifier(ROLE)), (runtime['password'],))
        elif not target.exists():
            raise RuntimeError('Existing runtime identity has no local credential record; refusing to replace it.')
        c.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier(GROUP), sql.Identifier(ROLE)))
        c.execute('REVOKE CREATE ON SCHEMA public FROM PUBLIC')
        c.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO {}').format(sql.Identifier(owner['dbname']), sql.Identifier(ROLE)))
    with psycopg2.connect(**runtime) as connection, connection.cursor() as c:
        c.execute('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=current_user')
        if any(c.fetchone()):
            raise RuntimeError('Runtime identity has unsafe elevated privileges.')
        c.execute("SELECT EXISTS(SELECT 1 FROM pg_class WHERE relnamespace='public'::regnamespace AND pg_has_role(relowner,'USAGE'))")
        if c.fetchone()[0]:
            raise RuntimeError('Runtime identity must not own application tables.')
        c.execute("SELECT rolname FROM pg_roles WHERE pg_has_role(oid,'MEMBER') AND rolname NOT IN (%s,%s)", (ROLE, GROUP))
        if c.fetchall():
            raise RuntimeError('Runtime identity has unexpected inherited role memberships.')
        c.execute('SELECT count(*) FROM public.trade_product_identities')
    temporary = target.with_suffix('.tmp')
    temporary.write_text(json.dumps(runtime), encoding='utf-8')
    temporary.replace(target)
    print('Restricted local workspace identity is ready. Credentials remain in the local runtime configuration.')


if __name__ == '__main__':
    provision()
