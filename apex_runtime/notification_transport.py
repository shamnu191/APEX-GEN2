"""Authenticated action wakes, shared by all tabs of a workspace.

A persistent LISTEN socket per active database/worker runs in autocommit and
never uses the pool. PostgreSQL publishes only upon outer COMMIT. Previously
authorized streams carry opaque hints only: after handshake every read,
including resolving a short-lived delivery token, is a fresh Flask request.
"""
import asyncio
from base64 import urlsafe_b64encode
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
import sys
import tempfile
import threading
from time import monotonic
import psycopg
from cryptography.fernet import Fernet, InvalidToken
from flask import Response, current_app, request

from .notification_state import count_payload

_hubs = {}
_lock = threading.Lock()
_stopping = threading.Event()
_HEARTBEAT = 15


def _cipher(app, workspace):
    key = app.secret_key
    if isinstance(key, str):
        key = key.encode()
    return Fernet(urlsafe_b64encode(sha256(key + b'/apex.delivery/0337/' + workspace.encode()).digest()))


class Subscription:
    """No Flask locals, Session, connection or business data retained."""
    def __init__(self, hub, user_id, lifetime):
        self.hub, self.user_id = hub, user_id
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.deadline = monotonic() + lifetime
        self.tokens = {}
        self.closed = False
        self.async_wake = None
        with hub.lock:
            hub.active[user_id].add(self)

    def put(self, key=None, token=None):
        with self.lock:
            if self.closed:
                return
            if key and len(self.tokens) < 64:
                self.tokens[key] = token
            self.wake.set()
            if self.async_wake:
                self.async_wake()

    def close(self):
        with self.hub.lock:
            if self.closed:
                return
            peers = self.hub.active[self.user_id]
            peers.discard(self)
            if not peers:
                del self.hub.active[self.user_id]
            self.closed = True
        with self.lock:
            self.async_wake = None

    def read(self):
        with self.lock:
            if not self.wake.is_set():
                return b': live\n\n'
            self.wake.clear()
            tokens, self.tokens = list(self.tokens.values()), {}
        return b'event: wake\ndata: ' + json.dumps(tokens).encode() + b'\n\n'

    def live(self):
        return not self.closed and not _stopping.is_set() and monotonic() < self.deadline

    def local(self, first):
        try:
            yield first
            while self.live():
                self.wake.wait(_HEARTBEAT)
                if self.live():
                    yield self.read()
        finally:
            self.close()

    async def stream(self, receive, send):
        event = asyncio.Event()
        loop = asyncio.get_running_loop()
        with self.lock:
            self.async_wake = lambda: loop.call_soon_threadsafe(event.set)
            if self.wake.is_set():
                event.set()
        async def watch():
            while (await receive())['type'] != 'http.disconnect':
                pass
            event.set()
        disconnected = asyncio.create_task(watch())
        try:
            while self.live() and not disconnected.done():
                try:
                    await asyncio.wait_for(event.wait(), timeout=_HEARTBEAT)
                except asyncio.TimeoutError:
                    pass
                event.clear()
                if not self.live() or disconnected.done():
                    break
                await send({'type':'http.response.body','body': self.read(), 'more_body':True})
            if not disconnected.done():
                await send({'type':'http.response.body','body':b''})
        finally:
            disconnected.cancel()
            self.close()


class Hub:
    def __init__(self, app, workspace):
        self.lock = threading.Lock()
        self.active = defaultdict(set)
        self.ready = threading.Event()
        self.app, self.workspace = app, workspace
        self.cipher = _cipher(app, workspace)
        with app.app_context():
            from .notification_state import module
            engine = module('extensions', workspace).db.engine
            self.args, self.params = engine.dialect.create_connect_args(engine.url)
        self.params.update(autocommit=True, application_name='apex_actions_' + workspace + ':expand1')
        self.params.setdefault('connect_timeout',5)
        self.thread = threading.Thread(target=self.run,daemon=True,name='apex-actions-' + workspace)
        self.thread.start()

    def send(self, payload):
        from .notification_changes import _wake, account_wake
        if payload == 'work':
            _wake.set()
            return
        if payload == 'accounts':
            account_wake[self.workspace].set()
            return
        uid = token = key = None
        if payload:
            parts = payload.split(':')
            if parts[0] not in ('a','d','l','c','s','m','t','q') or len(parts) not in (2,4) or not all(p.isdecimal() for p in parts[1:]):
                return
            uid = int(parts[1])
            if uid<=0:
                return
            if len(parts) == 4:
                key = ':'.join(parts[:3])
                token = self.cipher.encrypt(payload.encode()).decode()
        with self.lock:
            recipients = tuple(self.active.get(uid, ())) if uid else tuple(s for group in self.active.values() for s in group)
        for sub in recipients:
            sub.put(key, token)

    def run(self):
        delay = 1
        while not _stopping.is_set():
            try:
                with psycopg.connect(*self.args, **self.params) as conn:
                    conn.execute('LISTEN apex_actions_0337')
                    # Close the lost-wake window between snapshots and LISTEN.
                    self.send('accounts')
                    if self.workspace == 'healthcare':
                        self.send('work')
                    self.send(None)
                    self.ready.set()
                    delay = 1
                    while not _stopping.is_set():
                        for message in conn.notifies(timeout=1, stop_after=100):
                            self.send(message.payload)
            except Exception as exc:
                self.ready.clear()
                self.app.logger.warning('Action listener reconnecting (%s)',type(exc).__name__)
                # Reconnect browsers to another healthy worker if available.
                with self.lock:
                    subscribers = tuple(s for group in self.active.values() for s in group)
                for sub in subscribers:
                    sub.put()
                    sub.close()
                _stopping.wait(delay)
                delay = min(delay*2,30)


def listen(app, workspace):
    with _lock:
        key = (id(app),workspace)
        if key not in _hubs:
            _hubs[key] = Hub(app,workspace)
        return _hubs[key]


def shutdown():
    from .notification_changes import _wake, account_wake
    _stopping.set()
    _wake.set()
    for event in account_wake.values():
        event.set()
    for hub in tuple(_hubs.values()):
        hub.send(None)


def snapshot(user,workspace):
    payload = count_payload(user,workspace)
    if request.headers.get('X-APEX-Workspace')==workspace and not request.headers.get('X-APEX-Action-Version'):
        # The old tab validates the grouped response contract. Map its badge
        # to pending work only without loading any historical or read counts.
        from flask import url_for
        from time import time_ns
        n=payload['pending_count']
        groups=[dict(id='actions',module='Notifications',module_id='notifications',
            label='Action Required',count=n,unit='records',revision=payload['revision'],
            url=url_for('notifications.list_notifications',view='actions'),
            records_url=url_for('notifications.feed_api',view='actions'))] if n else []
        payload.update(ready=True,groups=groups,interval_minutes=None,preference_version=0,
            unread_count=n,unread_version=time_ns()//1000)
    hints = request.headers.get('X-APEX-Delivery-Events')
    if hints and len(hints) <= 6144:
        cipher = _cipher(current_app,workspace)
        alerts = {}
        delivery_ids = set()
        adjustments = set()
        samples = set()
        tasks = set()
        for hint in hints.split(',')[:32]:
            try:
                data = cipher.decrypt(hint.encode(),ttl=45).decode()
                kind, uid, key, change = data.split(':')
                if int(uid) != int(user.id):
                    continue
                if kind == 'q' and workspace == 'healthcare':
                    payload['asn_queue_changed'] = True
                    payload.setdefault('asn_changes', []).append(key)
                    continue
                if kind=='t':
                    tasks.add(key)
                    continue
                if kind=='m':
                    samples.add(int(key))
                    continue
                if kind=='s':
                    adjustments.add(int(key))
                    continue
                if kind=='d' and workspace=='healthcare':
                    delivery_ids.add(int(key))
                from .notification_alerts import delivery_alert
                alert = delivery_alert(user,workspace,kind,int(key))
                if alert:
                    # A deferred projection may wake the new assignee in
                    # a later transaction for the same approved transition.
                    # Use the business version, independent of wake txid.
                    version = alert.pop('_version',change)
                    identity = (kind,uid,key,version,alert.get('status'))
                    alerts[(kind,key)] = dict(alert,id=sha256(repr(identity).encode()).hexdigest()[:32])
            except (InvalidToken, ValueError, PermissionError):
                continue
        payload['alerts'] = list(alerts.values())
        # Resolved warehouse actions may have left the pending set. Send only
        # their scoped identities, separately from participant-only alerts.
        if delivery_ids:
            from sqlalchemy import select, or_
            from .action_registry import Context
            ctx = Context(user, workspace)
            allowed = []
            D = ctx.module('modules.delivery_requests.models').DeliveryRequest
            approval = ctx.module('modules.delivery_requests.approval_services')
            if ctx.endpoint_allowed('delivery_requests.operations_requests') and ctx.permitted('operations_delivery_request', 'view'):
                allowed.append(D.requested_by_user_id == user.id)
            if ctx.endpoint_allowed('delivery_requests.list_requests') and ctx.permitted('warehouse_delivery_requests', 'view'):
                allowed.append(approval.warehouse_approved_predicate())
            if allowed:
                scope = approval.full_request_scope_predicate(user)
                for key, state in ctx.db.session.execute(select(D.id, D.status).where(
                        D.id.in_(delivery_ids), D.status.in_(('CANCELLED','DELIVERED')), scope, or_(*allowed))):
                    bucket = 'delivered_requests' if state=='DELIVERED' else 'cancelled_requests'
                    payload.setdefault(bucket, []).append(str(key))
        if tasks:
            payload['changed_tasks'] = sorted(tasks)
        if samples and workspace=='healthcare' and os.getenv('APEX_ROLLOUT_STAGE','').lower()!='bridge':
            from sqlalchemy import select
            from .action_registry import Context
            ctx=Context(user,workspace)
            if ctx.endpoint_allowed('damage_samples.index'):
                service=ctx.module('modules.damage_samples.services')
                R=service.Record
                payload['samples']=[str(value) for value in ctx.db.session.scalars(
                    select(R.id).where(R.id.in_(samples),service.scope(user)))]
        if adjustments and os.getenv('APEX_ROLLOUT_STAGE','').lower()!='bridge':
            from sqlalchemy import select
            from .action_registry import Context
            ctx=Context(user,workspace)
            if ctx.endpoint_allowed('stock_adjustment.index'):
                A=ctx.module('modules.stock_adjustment.models').Adjustment
                scope=ctx.module('modules.stock_adjustment.services').request_scope(user)
                payload['adjustments']=[str(value) for value in ctx.db.session.scalars(
                    select(A.id).where(A.id.in_(adjustments),scope))]
    return payload


def subscribe(user,workspace):
    app = current_app._get_current_object()
    hub = listen(app,workspace)
    sub = Subscription(hub,int(user.id),min(86400,app.permanent_session_lifetime.total_seconds()))
    try:
        payload = count_payload(user,workspace)
        first = b'retry: 3000\nevent: count\ndata: ' + json.dumps(payload).encode() + b'\n\n'
        register = request.environ.get('apex.subscribe')
        if register:
            register(sub)
            response = Response(first,mimetype='text/event-stream')
        else:
            release = request.environ.get('apex.http',{}).pop('admission_release',None)
            if release:
                release()
            response = Response(sub.local(first),mimetype='text/event-stream')
            response.call_on_close(sub.close)
        response.headers.update({'Cache-Control':'private, no-store, no-transform','X-Accel-Buffering':'no'})
        return response
    except Exception:
        sub.close()
        raise


def _environ(scope, file):
    host,port = scope.get('server') or ('localhost',80)
    mount = scope.get('root_path','')
    path = scope['path']
    if mount and path.startswith(mount+'/'):
        path = path[len(mount):]
    env = {
        'REQUEST_METHOD':scope['method'], 'SCRIPT_NAME':mount.encode().decode('latin1'),
        'PATH_INFO':path.encode().decode('latin1'),
        'QUERY_STRING':scope.get('query_string',b'').decode('latin1'),
        'SERVER_NAME':host,'SERVER_PORT':str(port),'SERVER_PROTOCOL':'HTTP/'+scope['http_version'],
        'REMOTE_ADDR':(scope.get('client') or ('',0))[0],
        'wsgi.version': (1,0), 'wsgi.url_scheme':scope.get('scheme','http'),
        'wsgi.input':file,'wsgi.input_terminated':True,'wsgi.errors':sys.stderr,
        'wsgi.multithread': True, 'wsgi.multiprocess':True,'wsgi.run_once':False}
    for name,raw in scope.get('headers',()):
        if b'_' in name:  # preserve Werkzeug/Gunicorn header collision protection
            continue
        name = name.decode('latin1').upper().replace('-','_')
        if name not in ('CONTENT_TYPE','CONTENT_LENGTH'):
            name = 'HTTP_' + name
        value = raw.decode('latin1')
        if name in env:
            value = env[name] + ('; ' if name=='HTTP_COOKIE' else ',') + value
        env[name] = value
    return env


class ASGI:
    """Bounded Flask executor, independent readiness capacity and async SSE.

    Request uploads spool to temporary storage. WSGI response chunks observe
    network backpressure. After the authenticated first event the Flask iterable
    is closed, releasing the connection, request admission slot and web thread.
    """
    def __init__(self, application):
        self.app = application
        workers = max(1,min(32,int(os.getenv('GUNICORN_THREADS') or os.getenv('WEB_THREADS') or '4')))
        self.web = ThreadPoolExecutor(workers,thread_name_prefix='apex-web')
        self.documents = ThreadPoolExecutor(2,thread_name_prefix='apex-documents')
        self.capacity = threading.BoundedSemaphore(2)
        self.probes = ThreadPoolExecutor(2,thread_name_prefix='apex-probe')

    async def __call__(self,scope,receive,send):
        if scope['type']=='lifespan':
            while True:
                message = await receive()
                if message['type']=='lifespan.startup':
                    await send({'type':'lifespan.startup.complete'})
                elif message['type']=='lifespan.shutdown':
                    shutdown()
                    self.web.shutdown(wait=False)
                    self.probes.shutdown(wait=False)
                    self.documents.shutdown(wait=False)
                    await send({'type':'lifespan.shutdown.complete'})
                    return
        if scope['type']!='http':
            if scope['type']=='websocket':
                await send({'type':'websocket.close','code':1000})
            return
        document = scope['path'].startswith(('/documents/','/life/documents/')) and '/documents/static/' not in scope['path']
        async def reject(status, message):
            await send({'type':'http.response.start','status':status,'headers':[
                (b'content-type',b'application/json'),(b'cache-control',b'no-store')]})
            await send({'type':'http.response.body','body':message})
        if document and not self.capacity.acquire(blocking=False):
            return await reject(429,b'{"error":"Document transfers busy. Retry shortly."}')
        probe = scope['path'] in ('/readyz','/healthz')
        loop = asyncio.get_running_loop()
        aborted = threading.Event()
        subscriptions = []
        body = tempfile.SpooledTemporaryFile(max_size=2**20,mode='w+b')
        queued = False
        monitor = None
        try:
            while True:
                if document:
                    try:
                        message = await asyncio.wait_for(receive(),timeout=30)
                    except asyncio.TimeoutError:
                        return await reject(408,b'{"error":"Request expired. Reopen Attachments."}')
                else:
                    message = await receive()
                if message['type']=='http.disconnect':
                    return
                chunk = message.get('body',b'')
                if document and body.tell()+len(chunk) > (32*2**20 if '/upload/' in scope['path'] else 2**20):
                    return await reject(413,b'{"error":"Document request too large."}')
                if body.tell()+len(chunk)>2**20:
                    await loop.run_in_executor(None,body.write,chunk)
                else:
                    body.write(chunk)
                if not message.get('more_body'):
                    break
            body.seek(0)
            env = _environ(scope,body)
            env['apex.subscribe'] = subscriptions.append
            if document:
                env['apex.document_executor'] = True
                if '/upload/' in scope['path']:
                    disconnected = threading.Event()
                    env['apex.document_cancel'] = disconnected
                    async def watch_abort():
                        while True:
                            msg = await receive()
                            if msg['type']=='http.disconnect':
                                disconnected.set()
                                return
                    monitor = asyncio.create_task(watch_abort())
            def transmit(message):
                from concurrent.futures import TimeoutError
                if aborted.is_set():
                    raise BrokenPipeError
                future = asyncio.run_coroutine_threadsafe(send(message),loop)
                while not aborted.is_set():
                    try:
                        return future.result(timeout=1)
                    except TimeoutError:
                        if future.done():
                            return future.result()
                future.cancel()
                raise BrokenPipeError
            # With a Content-Length the peer may reuse the connection as soon
            # as its last byte arrives. Yield that byte only during the final
            # ASGI send, after all WSGI cleanup and thread handoff is complete.
            remaining=None
            final=b''
            def write(chunk):
                nonlocal remaining,final
                if remaining is not None:
                    remaining-=len(chunk)
                    if remaining==0:
                        final=bytes(chunk)
                        return
                if chunk:
                    transmit({'type':'http.response.body','body':bytes(chunk),'more_body':True})
            def start(status, headers, exc_info=None):
                nonlocal remaining
                if exc_info:
                    raise exc_info[1].with_traceback(exc_info[2])
                if subscriptions and not (status.startswith('200 ') and any(
                    k.lower()=='content-type' and v.startswith('text/event-stream') for k,v in headers)):
                    subscriptions.pop().close()
                raw = [(k.lower().encode('latin1'),v.encode('latin1')) for k,v in headers
                       if not (subscriptions and k.lower()=='content-length')]
                remaining=next((int(v) for k,v in raw if k==b'content-length'),None)
                transmit({'type':'http.response.start','status':int(status.split()[0]),'headers':raw})
                return write
            def serve():
                try:
                    result = self.app(env,start)
                    try:
                        for chunk in result:
                            write(chunk)
                    finally:
                        if hasattr(result,'close'):
                            result.close()
                finally:
                    body.close()
                    if aborted.is_set():
                        for sub in subscriptions:
                            sub.close()
                    if document:
                        self.capacity.release()
            pool = self.documents if document else self.probes if probe else self.web
            future = loop.run_in_executor(pool,serve)
            queued = True
            await asyncio.shield(future)
            if subscriptions:
                await subscriptions[0].stream(receive,send)
            else:
                await send({'type':'http.response.body','body':final})
        finally:
            aborted.set()
            if monitor:
                monitor.cancel()
            if not queued:
                if document:
                    self.capacity.release()
                body.close()
            for sub in subscriptions:
                sub.close()

