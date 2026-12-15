"""Best-effort notification SMTP after the owning outer transaction commits.

There is no worker queue, retry, timer, email table or replay scan. Transaction
state contains only immutable prepared messages until that transaction finishes.
The bounded executor either starts a message now or reports unavailable capacity.
Only the existing business event/Notification identities provide durable
idempotency; a process crash or ambiguous SMTP response cannot guarantee delivery.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import hashlib
import os
import threading
import time
from typing import Callable
from weakref import WeakSet

from sqlalchemy import event

MAX_IN_FLIGHT = 2
MAX_TRANSACTION_MESSAGES = 128
MAX_TRANSACTION_BYTES = 4 * 1024 * 1024
RECENT_EVENT_LIMIT = 8192
RECENT_EVENT_SECONDS = 86400
_STATE_KEY = 'apex_immediate_notification_email_v1'


@dataclass(frozen=True)
class SenderSnapshot:
    enabled: bool
    provider: str
    sender_email: str
    display_name: str


@dataclass(frozen=True)
class PreparedEmail:
    workspace: str
    event_code: str
    source_type: str
    source_id: str | None
    recipient_id: str | None
    identity: str
    sender: SenderSnapshot = field(repr=False)
    settings: tuple = field(repr=False)
    to: tuple[str, ...] = field(repr=False)
    cc: tuple[str, ...] = field(repr=False)
    subject: str = field(repr=False)
    text_body: str = field(repr=False)
    html_body: str | None = field(repr=False)
    attachments: tuple = field(repr=False)
    transport: Callable = field(repr=False, compare=False)
    logger: object = field(repr=False, compare=False)

    @property
    def byte_count(self):
        return (len(self.subject.encode('utf-8')) + len(self.text_body.encode('utf-8'))
                + len((self.html_body or '').encode('utf-8'))
                + sum(len(file.content) for file in self.attachments))


def event_identity(*, workspace, event_code, event_key, source_type, source_id, recipients):
    """Stable business-cycle/recipient identity, with no message content retained."""
    import json
    value = [str(workspace), str(event_code), str(event_key), str(source_type),
             str(source_id or ''), sorted(set(str(x).casefold() for x in recipients))]
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()


def _log(email, level, result, *, error_code=None, exception_type=None, detail=None):
    # Logging must never invalidate a business commit. No provider response body,
    # address, message text, secret, live ORM object or credential is logged.
    try:
        getattr(email.logger, level)(
            'Notification email %s workspace=%s event=%s source_type=%s source_id=%s '
            'recipient_id=%s event_identity=%s error_code=%s exception_type=%s detail=%s',
            result, email.workspace, email.event_code, email.source_type, email.source_id,
            email.recipient_id, email.identity, error_code, exception_type, detail,
        )
    except Exception:
        pass


class ImmediateEmailExecutor:
    """At most two SMTP calls per process, with no waiting work collection."""
    def __init__(self, *, capacity=MAX_IN_FLIGHT):
        self._slots = threading.BoundedSemaphore(capacity)
        self._lock = threading.Lock()
        self._recent = OrderedDict()

    def submit(self, email):
        now = time.monotonic()
        with self._lock:
            while self._recent and (next(iter(self._recent.values())) < now - RECENT_EVENT_SECONDS
                                    or len(self._recent) >= RECENT_EVENT_LIMIT):
                self._recent.popitem(last=False)
            if email.identity in self._recent:
                return False
            # Record even a rejected immediate attempt, so another callback never
            # turns a capacity failure into an automatic retry.
            self._recent[email.identity] = now
        if not self._slots.acquire(blocking=False):
            _log(email, 'warning', 'not submitted', error_code='IMMEDIATE_CAPACITY_UNAVAILABLE',
                 detail='No waiting queue or automatic retry; the business transaction remains committed.')
            return False
        try:
            worker = threading.Thread(target=self._send, args=(email,), daemon=True,
                                      name='apex-notification-smtp')
            worker.start()
            return True
        except Exception as exc:
            self._slots.release()
            _log(email, 'error', 'not submitted', error_code='IMMEDIATE_EXECUTION_FAILED',
                 exception_type=type(exc).__name__)
            return False

    def _send(self, email):
        try:
            result = email.transport(
                sender=email.sender, settings=dict(email.settings), to=email.to, cc=email.cc,
                subject=email.subject, text_body=email.text_body, html_body=email.html_body,
                attachments=email.attachments, message_id=email.identity,
            )
            if result.success:
                _log(email, 'info', 'accepted by ERP provider',
                     detail='Provider acceptance is not proof of inbox delivery.')
            else:
                _log(email, 'warning', 'submission failed',
                     error_code=getattr(result, 'error_code', None) or ('GRAPH_SUBMISSION_FAILED' if email.sender.provider == 'MICROSOFT_APP' else 'SMTP_SUBMISSION_FAILED'),
                     exception_type=getattr(result, 'exception_type', None), detail=None)
        except Exception as exc:
            _log(email, 'error', 'submission failed', error_code='ERP_PROVIDER_EXECUTION_ERROR',
                 exception_type=type(exc).__name__)
        finally:
            self._slots.release()


_executor = None
_executor_lock = threading.Lock()
_installed = WeakSet()
_installation_lock = threading.Lock()


def _after_fork():
    global _executor, _executor_lock, _installation_lock
    # Gunicorn preload must never inherit a locked semaphore or active worker.
    _executor = None
    _executor_lock = threading.Lock()
    _installation_lock = threading.Lock()


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=_after_fork)


def executor():
    global _executor
    with _executor_lock:
        if _executor is None:
            _executor = ImmediateEmailExecutor()
        return _executor


def _after_commit(session):
    state = session.info.get(_STATE_KEY)
    if state is None:
        return
    transaction = session.get_nested_transaction() or session.get_transaction()
    if transaction is not None:
        # SQLAlchemy emits after_commit for released SAVEPOINTs too. Mark this
        # exact scope; only a marked root transaction may dispatch messages.
        state['committed'].add(transaction)


def _after_transaction_end(session, transaction):
    state = session.info.get(_STATE_KEY)
    if state is None:
        return
    committed = transaction in state['committed']
    state['committed'].discard(transaction)
    messages = state['scopes'].pop(transaction, {})
    if transaction.parent is None:
        session.info.pop(_STATE_KEY, None)
        if committed:
            for email in messages.values():
                try:
                    executor().submit(email)
                except Exception as exc:
                    _log(email, 'error', 'not submitted', error_code='COMMIT_HANDOFF_FAILED',
                         exception_type=type(exc).__name__)
        return
    if transaction.nested and committed:
        parent = transaction.parent
        while parent.parent is not None and not parent.nested:
            parent = parent.parent
        destination = state['scopes'].setdefault(parent, {})
        for identity, email in messages.items():
            destination.setdefault(identity, email)
    # Rolled-back SAVEPOINT payloads are discarded without touching outer work.


def install_session_hooks(session_class):
    with _installation_lock:
        if session_class in _installed:
            return
        event.listen(session_class, 'after_commit', _after_commit)
        event.listen(session_class, 'after_transaction_end', _after_transaction_end)
        _installed.add(session_class)


def stage_email(session, email):
    """Prepare once in the current transaction; return no SMTP success claim."""
    install_session_hooks(type(session))
    root = session.get_transaction()
    if root is None:
        _log(email, 'warning', 'not staged', error_code='NO_AUTHORITATIVE_TRANSACTION')
        return False
    scope = session.get_nested_transaction() or root
    state = session.info.setdefault(_STATE_KEY, {'scopes': {}, 'committed': set()})
    existing = [message for messages in state['scopes'].values() for message in messages.values()]
    if any(message.identity == email.identity for message in existing):
        return False
    if (len(existing) >= MAX_TRANSACTION_MESSAGES
            or sum(message.byte_count for message in existing) + email.byte_count > MAX_TRANSACTION_BYTES):
        _log(email, 'warning', 'not staged', error_code='TRANSACTION_PAYLOAD_CAPACITY_UNAVAILABLE',
             detail='No email queue or retry was created.')
        return False
    state['scopes'].setdefault(scope, {})[email.identity] = email
    return True


def sender_settings(sender, config, validate):
    """Snapshot only the chosen provider's secrets, never a personal account."""
    if sender is None:
        return (), 'ERP_SENDER_MISSING'
    if not sender.enabled:
        return (), 'ERP_SENDER_DISABLED'
    if sender.provider == 'MICROSOFT_APP':
        required = ('ERP_EMAIL_TENANT_ID', 'ERP_EMAIL_CLIENT_ID', 'ERP_EMAIL_CLIENT_SECRET')
        optional = ()
    elif sender.provider == 'SMTP':
        required = ('MAIL_SERVER', 'MAIL_USERNAME', 'MAIL_PASSWORD')
        optional = ('MAIL_PORT', 'MAIL_USE_TLS', 'ERP_MAIL_USE_SSL', 'MAIL_TIMEOUT')
    else:
        return (), 'ERP_PROVIDER_UNSUPPORTED'
    for key in required:
        if not str(config.get(key) or '').strip():
            return (), key + '_MISSING'
    settings = {k: config[k] for k in required + optional if k in config}
    if sender.provider == 'SMTP':
        if not (settings.get('ERP_MAIL_USE_SSL') or settings.get('MAIL_USE_TLS', True)):
            return (), 'SMTP_TLS_REQUIRED'
        try:
            if not 1 <= int(settings.get('MAIL_PORT', 587)) <= 65535:
                return (), 'SMTP_PORT_INVALID'
            if int(settings.get('MAIL_TIMEOUT', 20)) <= 0:
                return (), 'SMTP_TIMEOUT_INVALID'
        except (ValueError, TypeError, OverflowError):
            return (), 'SMTP_PORT_OR_TIMEOUT_INVALID'
    reason = validate(sender, settings)
    if reason:
        return (), ('ERP_TENANT_INVALID' if 'tenant' in reason.lower() else 'ERP_SENDER_IDENTITY_INVALID')
    return tuple(settings.items()), None
