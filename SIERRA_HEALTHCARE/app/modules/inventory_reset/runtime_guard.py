"""Prevent an operational HTTP request from reading across reset cutover.

Table/source guards cover database writes. This session gate also takes the
shared maintenance lock *before reads*, so a stock/import request cannot read
an old plan, wait for reset, then write from that old plan in a new transaction.
It neither changes stock nor schedules/runs maintenance.
"""
from flask import current_app, g, has_request_context, request
from sqlalchemy import event, text
from sqlalchemy.orm import Session
from werkzeug.exceptions import Conflict

from .constants import RESET_LOCK_KEY

OPERATIONAL_ENDPOINTS = frozenset(("inventory", "operations", "delivery_requests", "transfer_out",
    "warehouse_stock_holdings", "operations_stock_holdings", "expired_stock", "asn_booking", "item_commitments", "auto_allocation", "auto_allocation_exclusions",
    "historical_openings", "shipments", "factory", "shortage_reports", "damage_reports",
    "warehouse_receipts", "local_factory_receiving"))
_installed = False


def _operational_session_started(session, transaction, connection):
    if (not has_request_context() or current_app.config.get("APPLICATION_WORKSPACE") != "healthcare"
            or str(request.endpoint or "").split(".", 1)[0] not in OPERATIONAL_ENDPOINTS
            or connection.dialect.name != "postgresql"):
        return
    acquired = connection.scalar(text("SELECT pg_try_advisory_xact_lock_shared(:key)"), {"key": RESET_LOCK_KEY})
    if not acquired:
        raise Conflict("Healthcare operational maintenance is in progress. No new operation was saved; refresh after maintenance completes.")
    exists = connection.scalar(text("SELECT to_regclass('public.inventory_reset_runs') IS NOT NULL"))
    generation = int(connection.scalar(text("SELECT coalesce(max(id),0) FROM public.inventory_reset_runs WHERE workspace='healthcare' AND status='COMPLETED'")) or 0) if exists else 0
    previous = getattr(g, "_healthcare_operational_reset_generation", None)
    if previous is not None and previous != generation:
        raise Conflict("Healthcare inventory or operations changed during this request. Refresh and review the current data before retrying.")
    g._healthcare_operational_reset_generation = generation


def register_runtime_guards():
    global _installed
    if not _installed:
        event.listen(Session, "after_begin", _operational_session_started)
        _installed = True
