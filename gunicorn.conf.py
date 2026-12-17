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
worker_class = 'apex_runtime.gunicorn_worker.DrainingWorker'
asgi_lifespan = 'on'
web_capacity = _number(('GUNICORN_THREADS', 'WEB_THREADS'), 4, 1, 32)
timeout = _number(('GUNICORN_TIMEOUT',), 600, 30, 1800)
graceful_timeout = _number(('GUNICORN_GRACEFUL_TIMEOUT',), 135, 120, 150)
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
    result = subprocess.run([sys.executable, '-m', 'deploy.predeploy_gate', '--check', '--require-pairing'], cwd=ROOT)
    if result.returncode:
        raise RuntimeError('Both database schemas must pass the read-only deployment check before web startup.')

# 0329: low-volume worker saturation diagnostics. These are measured once a
# request reaches the worker, not a claim to observe Cloudflare's accept queue.
from threading import Lock
from time import monotonic
import resource

_inflight_lock = Lock()
_inflight = {}
_last_busy = 0.0


def post_worker_init(worker):
    worker.log.info('apex_worker_ready pid=%d threads=%d workers=%d rss_kib=%d',
                    os.getpid(), web_capacity, workers, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


def pre_request(worker, req):
    global _last_busy
    now = monotonic()
    with _inflight_lock:
        _inflight[id(req)] = now
        count = len(_inflight)
        busy = count == web_capacity and now-_last_busy >= 5
        if busy:
            _last_busy = now
    if busy:
        worker.log.info('apex_worker_busy pid=%d active=%d capacity=%d', os.getpid(), count, web_capacity)


def post_request(worker, req, environ, resp):
    with _inflight_lock:
        started = _inflight.pop(id(req), None)
        count = len(_inflight)
    if started is not None and monotonic()-started >= 2:
        info = (environ or {}).get('apex.http') or {}
        worker.log.info('apex_worker_request pid=%d request=%s elapsed_ms=%d active_after=%d rss_kib=%d',
                        os.getpid(), info.get('id','-'), round((monotonic()-started)*1000),
                        count, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


def worker_abort(worker):
    worker.log.warning('apex_worker_abort pid=%d active=%d', os.getpid(), len(_inflight))
