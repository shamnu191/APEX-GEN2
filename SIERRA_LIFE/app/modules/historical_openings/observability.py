"""Numeric import metrics only. Never logs SQL, bind parameters, or business data."""
from contextlib import contextmanager
from contextvars import ContextVar
import time
from sqlalchemy import event

_CURRENT = ContextVar('apex_order_import_trace',default=None)


@contextmanager
def measured(stage, **metrics):
    trace=_CURRENT.get()
    if trace is None:
        yield
    else:
        with trace.stage(stage,**metrics):yield


@contextmanager
def bind_trace(trace):
    token=_CURRENT.set(trace)
    try:yield
    finally:_CURRENT.reset(token)


def install_query_metrics(engine):
    if getattr(engine,'_apex_order_import_metrics',False):return
    engine._apex_order_import_metrics=True
    @event.listens_for(engine,'before_cursor_execute')
    def before(conn,cursor,statement,parameters,context,executemany):
        context._apex_import_query_start=time.monotonic() if _CURRENT.get() else None
    @event.listens_for(engine,'after_cursor_execute')
    def after(conn,cursor,statement,parameters,context,executemany):
        trace=_CURRENT.get(); started=getattr(context,'_apex_import_query_start',None)
        if trace and started is not None:
            trace.query_count+=1
            trace.query_seconds+=time.monotonic()-started
