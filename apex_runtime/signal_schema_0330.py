"""Forward-only local database signals. Durable queues remain authoritative."""
from alembic import op


def upgrade(workspace):
    if workspace not in ('healthcare', 'life'):
        raise ValueError('Unknown workspace')
    op.execute("SET LOCAL lock_timeout='8s'")
    op.execute("""ALTER TABLE public.user_quick_module_preferences
        ADD COLUMN IF NOT EXISTS launcher_pins JSONB""")
    op.execute("""CREATE INDEX ix_intercompany_due_0330
        ON public.intercompany_outbox (retry_after NULLS FIRST,id)
        WHERE acknowledged_at IS NULL AND NOT review_required""")
    # Notification payload contains no application data. PostgreSQL coalesces
    # identical signals and emits one only on successful outermost commit.
    op.execute("""CREATE FUNCTION public.apex_sync_signal_0330()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          PERFORM pg_catalog.pg_notify('apex_sync_0330', '');
          RETURN NULL;
        END $$""")

    def watch(table, on_insert, columns='', changed=''):
        for operation, guard in [('INSERT',on_insert),('UPDATE OF '+columns,changed)]:
            if not guard:
                continue
            name = operation.split()[0].lower()
            op.execute(f"""CREATE TRIGGER sync_{name}_0330 AFTER {operation}
                ON public.{table} FOR EACH ROW WHEN ({guard})
                EXECUTE FUNCTION public.apex_sync_signal_0330()""")

    watch('intercompany_outbox', 'NEW.acknowledged_at IS NULL AND NOT NEW.review_required',
          'review_required, acknowledged_at, retry_after',
          """OLD.acknowledged_at IS NULL AND (
              NEW.acknowledged_at IS NOT NULL OR NEW.review_required <> OLD.review_required
              OR (NEW.retry_after IS NULL AND OLD.retry_after IS NOT NULL AND NEW.attempts = OLD.attempts))""")
    if workspace == 'life':
        watch('flow_schedule_reconciliation', "NEW.state = 'QUEUED'", 'state',
              "NEW.state = 'QUEUED' AND OLD.state IS DISTINCT FROM NEW.state")
        watch('flow_work', 'NEW.reference_pending', 'reference_pending',
              'NEW.reference_pending AND NOT OLD.reference_pending')
        watch('flow_delivery_request', 'NEW.projection_pending OR NOT NEW.recovery_checked',
              'recovery_checked,projection_pending',
              '(NEW.projection_pending AND NOT OLD.projection_pending) OR (OLD.recovery_checked AND NOT NEW.recovery_checked)')
        watch('flow_catalog_state', 'NEW.retry_at IS NOT NULL', 'retry_at',
              'NEW.retry_at IS NOT NULL AND OLD.retry_at IS DISTINCT FROM NEW.retry_at')
    else:
        watch('factory_catalog_changes', 'NEW.pending OR NEW.signed_refresh', 'pending,signed_refresh',
              '(NEW.pending OR NEW.signed_refresh) AND NOT (OLD.pending OR OLD.signed_refresh)')
        watch('raw_catalog_changes', 'true')
        watch('customer_factory_delivery_request', 'NOT NEW.recovery_checked', 'recovery_checked',
              'OLD.recovery_checked AND NOT NEW.recovery_checked')
