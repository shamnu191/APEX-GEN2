"""One combined process; read-only startup gate, never worker-start migrations."""
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


def _number(names, default, minimum, maximum):
    name = next((name for name in names if os.getenv(name) is not None), names[0])
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        raise RuntimeError(f"{name} must be an integer.") from None
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}.")
    return value


bind = f"0.0.0.0:{_number(('PORT',), 8080, 1, 65535)}"
workers = _number(('GUNICORN_WORKERS', 'WEB_CONCURRENCY'), 1, 1, 8)
worker_class = 'gthread'
threads = _number(('GUNICORN_THREADS', 'WEB_THREADS'), 4, 1, 32)
timeout = _number(('GUNICORN_TIMEOUT',), 600, 30, 1800)
graceful_timeout = _number(('GUNICORN_GRACEFUL_TIMEOUT',), 30, 10, 300)
preload_app = False
accesslog = '-'
# Omit query strings, cookies, signed handoffs and business object paths.
access_log_format = '%(t)s %(m)s %(s)s %(D)sus request=%({x-apex-request-id}o)s'
errorlog = '-'
capture_output = True
# App Platform controls process lifecycle; no local management socket is needed.
control_socket_disable = True
worker_tmp_dir = '/dev/shm' if Path('/dev/shm').is_dir() else None
# ProxyFix trusts exactly the configured App Platform hop; avoid a second
# independent Gunicorn proxy trust decision.
forwarded_allow_ips = ''


def on_starting(server):
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env', override=False)
    if os.getenv('APEX_ENV', '').strip().lower() != 'production':
        return
    server.log.info('Checking both workspace databases before starting web workers (read-only).')
    result = subprocess.run([sys.executable, '-m', 'deploy.predeploy_gate', '--check'], cwd=ROOT)
    if result.returncode:
        raise RuntimeError('Both database schemas must pass the read-only deployment check before web startup.')
