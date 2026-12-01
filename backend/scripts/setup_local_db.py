"""Initialize an isolated password-protected PostgreSQL cluster for local testing."""

import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / '.local-runtime' / 'pgsql'
DATA = ROOT / '.local-data' / 'postgres'
CONFIG = ROOT / '.local-data' / 'database.json'


def configuration():
    if CONFIG.exists():
        return json.loads(CONFIG.read_text(encoding='utf-8'))
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    config = dict(host='127.0.0.1', port=55432, user='haven_local',
                  password=secrets.token_urlsafe(32), dbname='haven_local')
    CONFIG.write_text(json.dumps(config), encoding='utf-8')
    return config


def initialize():
    config = configuration()
    if (DATA / 'PG_VERSION').exists():
        print('Local cluster already initialized.')
        return
    password_file = CONFIG.parent / 'init-password.tmp'
    password_file.write_text(config['password'], encoding='utf-8')
    try:
        subprocess.run([str(RUNTIME / 'bin' / 'initdb.exe'), '-D', str(DATA),
                        '-U', config['user'], '-A', 'scram-sha-256',
                        '--pwfile', str(password_file), '--encoding=UTF8', '--locale=C'], check=True)
    finally:
        password_file.unlink(missing_ok=True)
    with (DATA / 'postgresql.conf').open('a', encoding='utf-8') as stream:
        stream.write("\nlisten_addresses = '127.0.0.1'\nport = 55432\n")
    print('Initialized local PostgreSQL on loopback port 55432.')


def migrate():
    import psycopg2
    from psycopg2 import sql

    config = configuration()
    if '--test' in sys.argv:
        config = {**config, 'dbname': 'haven_test'}
    connection = psycopg2.connect(**{**config, 'dbname': 'postgres'})
    try:
        connection.autocommit = True
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1 FROM pg_database WHERE datname = %s', (config['dbname'],))
            if cursor.fetchone() is None:
                cursor.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(config['dbname'])))
    finally:
        connection.close()
    with psycopg2.connect(**config) as connection:
        with connection.cursor() as cursor:
            cursor.execute('CREATE TABLE IF NOT EXISTS haven_local_migrations (name text PRIMARY KEY)')
            connection.commit()
            for migration in sorted((ROOT / 'backend/database/migrations').glob('*.sql')):
                if int(migration.name[:3]) < 6:
                    continue
                cursor.execute('SELECT 1 FROM haven_local_migrations WHERE name = %s', (migration.name,))
                if cursor.fetchone():
                    continue
                cursor.execute(migration.read_text(encoding='utf-8-sig'))
                cursor.execute('INSERT INTO haven_local_migrations(name) VALUES (%s)', (migration.name,))
                connection.commit()
                print('Applied', migration.name)


if __name__ == '__main__':
    if '--migrate' in sys.argv:
        migrate()
    else:
        initialize()
