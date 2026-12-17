"""Reviewed migration boundary. Never compare revision numbers numerically."""
import os
from sqlalchemy import text

PRIOR = {'healthcare': '20261215_0330_sync', 'life': 'life_0048_qa_0334'}
TARGET = {'healthcare': '20261217_0337_adjust', 'life': 'life_0049_adjust'}


def stage():
    value = os.getenv('APEX_ROLLOUT_STAGE', 'release')
    if value not in ('bridge', 'release'):
        raise ValueError('Unknown APEX_ROLLOUT_STAGE.')
    return value


def compatible(workspace, revisions, pending, allow_prior=False):
    if revisions == [TARGET[workspace]] and not pending:
        return True
    return bool(allow_prior and revisions == [PRIOR[workspace]] and pending == [TARGET[workspace]])


def capabilities(workspace):
    """One statement snapshot, including the transactional DDL and version row."""
    version = 'alembic_version' if workspace == 'healthcare' else 'alembic_version_life'
    expected = [('notifications', 'apex_action_signal_0337'), ('users', 'apex_account_signal_0337'),
                ('stock_adjustment_lines', 'apx_adjustment_post_0337')]
    if workspace == 'healthcare':
        expected += [('customer_factory_delivery_request','apex_customer_signal_0337'),
                     ('delivery_action_refresh','apex_refresh_signal_0337'),
                     ('delivery_requests','apex_delivery_signal_0337'),
                     ('operations_bookings','apex_booking_signal_0337'),
                     ('operations_batch_allocations','apex_allocation_signal_0337')]
    else:
        expected += [('flow_delivery_request','apex_dispatch_signal_0337'),
                     ('flow_delivery_fulfillment','apex_fulfill_signal_0337')]
    # All identifiers and values in the statement are fixed application constants.
    signals = ','.join(f"('public.{table}','{trigger}')" for table,trigger in expected)
    return text(f"""
    SELECT current_database() AS dbname, workspace, instance_id::text AS identity,
      (SELECT array_agg(version_num) FROM public.{version}) AS heads,
      (SELECT instance_id::text FROM public.intercompany_peers WHERE workspace=:opposite) AS peer,
      (SELECT count(*) FROM public.intercompany_peers) AS peers,
      to_regprocedure('public.apx_ledger_0327(bigint[])') IS NOT NULL
        AND to_regclass('public.intercompany_outbox') IS NOT NULL
        AND to_regclass('public.intercompany_inbox') IS NOT NULL
        AND to_regclass('public.stock_position_balances') IS NOT NULL
        AND EXISTS(SELECT 1 FROM pg_attribute WHERE attrelid='public.notifications'::regclass
          AND attname='action_pending' AND NOT attisdropped) AS base_ok,
      to_regclass('public.stock_adjustment_requests') IS NOT NULL
        AND to_regclass('public.stock_adjustment_lines') IS NOT NULL
        AND (SELECT count(*) FROM pg_attribute WHERE attrelid=to_regclass('public.stock_adjustment_lines')
             AND attname IN ('adjustment_id','position_id','stock_activity_id','change_qty','after_qty')
             AND atttypid=CASE WHEN attname IN ('change_qty','after_qty') THEN '{'numeric' if workspace == 'life' else 'bigint'}'::regtype ELSE 'bigint'::regtype END AND NOT attisdropped)=5
        AND EXISTS(SELECT 1 FROM pg_proc WHERE oid=to_regprocedure('public.apx_ledger_0327(bigint[])')
                   AND prosrc LIKE '%STOCK_ADJUSTMENT%')
        AND NOT EXISTS (SELECT 1 FROM (VALUES {signals}) AS s(tbl,trg)
          WHERE NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid=to_regclass(s.tbl)
            AND tgname=s.trg AND tgenabled IN ('O','A'))) AS new_ok
    FROM public.apex_database_identity WHERE id=1
    """).bindparams(opposite='life' if workspace=='healthcare' else 'healthcare')
