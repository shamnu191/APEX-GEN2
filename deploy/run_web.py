#!/usr/bin/env python3
"""Start the existing web service only; imports advance through HTTP requests.

--check-config reports commands/pool bounds without initializing Flask or a DB.
No child import process, supervisor, heartbeat, broker or new service is needed.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[1]


def bounded_int(name, default, low, high, env):
    try:
        value = int(env.get(name, str(default)))
    except (TypeError, ValueError):
        raise ValueError(f'{name} must be an integer.') from None
    if not low <= value <= high:
        raise ValueError(f'{name} must be between {low} and {high}.')
    return value


def web_spec(env=None):
    env = dict(os.environ if env is None else env)
    port = bounded_int('PORT', 8080, 1, 65535, env)
    threads = bounded_int('APEX_WEB_THREADS', 2, 1, 4, env)
    pool = bounded_int('APEX_WEB_DB_POOL_SIZE', 3, 2, 8, env)
    command = [sys.executable, '-m', 'gunicorn', 'run:app', '--bind', f'0.0.0.0:{port}',
        '--worker-tmp-dir', '/dev/shm', '--workers', '1', '--worker-class', 'gthread', '--threads', str(threads),
        '--timeout', '30', '--graceful-timeout', '30', '--access-logfile', '-',
        '--error-logfile', '-', '--capture-output']
    child_env = {**env, 'PYTHONUNBUFFERED': '1', 'DB_POOL_SIZE': str(pool),
                 'DB_MAX_OVERFLOW': '0', 'DB_POOL_TIMEOUT': '5'}
    return command, child_env


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-config', action='store_true')
    args = parser.parse_args(argv)
    try:
        command, env = web_spec()
    except ValueError as exc:
        parser.error(str(exc))
    if args.check_config:
        print(json.dumps({'name': 'web', 'command': command,
            'db_pool_size': env['DB_POOL_SIZE'], 'db_max_overflow': env['DB_MAX_OVERFLOW'],
            'db_pool_timeout': env['DB_POOL_TIMEOUT'], 'import_execution': 'request-driven'}, indent=2))
        return 0
    if os.name != 'posix':
        parser.error('Use the existing Windows web command on Windows; no import process is required.')
    os.chdir(ROOT)
    os.execvpe(command[0], command, env)  # replace this process; Gunicorn receives platform signals
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
