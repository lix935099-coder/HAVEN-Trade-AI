"""Run the local stage 5/6 engineering checks and save reproducible evidence."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import perf_counter
import xml.etree.ElementTree as ET
import psycopg2
from psycopg2.extensions import make_dsn

ROOT = Path(__file__).resolve().parents[2]


def preflight():
    config = json.loads((ROOT / '.local-data/database.json').read_text(encoding='utf-8'))
    runtime = json.loads((ROOT / '.local-data/runtime-database.json').read_text(encoding='utf-8'))
    if config['host'] != '127.0.0.1' or config['dbname'] != 'haven_local' or runtime['user'] != 'haven_workspace_local':
        raise RuntimeError('Expected isolated project local databases and restricted runtime identity.')
    target = {**config, 'dbname': 'haven_test'}
    with psycopg2.connect(**target) as connection, connection.cursor() as c:
        c.execute("SELECT name FROM haven_local_migrations WHERE name='015_trade_ai_queue.sql'")
        if not c.fetchone():
            raise RuntimeError('Apply all migrations to haven_test first.')
    with psycopg2.connect(**runtime) as connection, connection.cursor() as c:
        c.execute('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=current_user')
        if any(c.fetchone()):
            raise RuntimeError('Unsafe runtime privileges.')
        c.execute("SELECT EXISTS(SELECT 1 FROM pg_class WHERE relnamespace='public'::regnamespace AND pg_has_role(relowner,'USAGE'))")
        if c.fetchone()[0]:
            raise RuntimeError('Runtime identity inherits table ownership.')
    return make_dsn(**target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'optimization-records/phase-05-06/verification')
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    report = {'started_at': datetime.now(timezone.utc).isoformat(),
              'scope': 'local engineering and synthetic-only evaluation', 'steps': [],
              'passed': False, 'all_steps_completed': False, 'status': 'PREFLIGHT'}
    summary_path = output / 'summary.json'
    summary_path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    env = dict(os.environ)
    try:
        env['HAVEN_TEST_DSN'] = preflight()
    except Exception as error:
        report.update(status='PREFLIGHT_FAILED', error_type=type(error).__name__)
        summary_path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        print('Preflight failed. Check the project database, migrations and runtime identity; no checks were marked passed.', flush=True)
        raise SystemExit(1) from None
    env.pop('HAVEN_REVIEW_ACCOUNTS', None)
    env.pop('HAVEN_PRODUCT_WORKSPACE', None)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env['NEXT_TELEMETRY_DISABLED'] = '1'
    node = shutil.which('node')
    if not node:
        raise RuntimeError('Node runtime is not installed.')
    frontend = ROOT / 'frontend'
    steps = [
        ('backend', [sys.executable, '-B', '-m', 'pytest', 'backend/tests', '-q', '--tb=short', f'--junitxml={output / "backend.xml"}'], ROOT),
        ('frontend', [node, 'node_modules/vitest/vitest.mjs', 'run', '--reporter=json', f'--outputFile={output / "frontend.json"}'], frontend),
        ('lint', [node, 'node_modules/eslint/bin/eslint.js', '.'], frontend),
        ('build', [node, 'node_modules/next/dist/bin/next', 'build'], frontend),
        ('trade-benchmark', [sys.executable, '-B', '-m', 'backend.scripts.benchmark_haven', '--output', str(output / 'trade-benchmark.json')], ROOT),
        ('attribute-evaluation', [sys.executable, '-B', '-m', 'backend.scripts.evaluate_trade_ai', '--output', str(output / 'attribute-evaluation.json')], ROOT),
    ]
    report['status'] = 'RUNNING'
    for name, command, directory in steps:
        start = perf_counter()
        with (output / f'{name}.log').open('w', encoding='utf-8') as stream:
            step_env = {**env, 'HAVEN_VERIFY_BUILD': '1'} if name == 'build' else env
            process = subprocess.run(command, cwd=directory, env=step_env, stdout=stream, stderr=subprocess.STDOUT)
        record = {'name': name, 'command': [Path(command[0]).name, *command[1:]],
                  'exit_code': process.returncode, 'elapsed_seconds': round(perf_counter() - start, 2), 'log': f'{name}.log'}
        if name == 'backend' and process.returncode == 0:
            xml = ET.parse(output / 'backend.xml').getroot()
            record['tests'] = len(xml.findall('.//testcase'))
            record['skipped'] = len(xml.findall('.//skipped'))
            if record['skipped']:
                record['exit_code'] = 1
        if name == 'frontend' and process.returncode == 0:
            results = json.loads((output / 'frontend.json').read_text(encoding='utf-8'))
            record['tests'] = results['numPassedTests']
        report['steps'].append(record)
        report['all_steps_completed'] = len(report['steps']) == len(steps)
        report['passed'] = report['all_steps_completed'] and all(step['exit_code'] == 0 for step in report['steps'])
        report['status'] = 'FAILED' if record['exit_code'] else ('COMPLETED' if report['all_steps_completed'] else 'RUNNING')
        (output / 'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(f'{name}: exit {record["exit_code"]}; {record["elapsed_seconds"]}s', flush=True)
        if record['exit_code'] != 0:
            raise SystemExit(record['exit_code'])
    report['completed_at'] = datetime.now(timezone.utc).isoformat()
    report['all_steps_completed'] = len(report['steps']) == len(steps)
    (output / 'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
