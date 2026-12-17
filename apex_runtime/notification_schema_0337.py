"""Online, additive notification signalling. Both 0336 and 0337 writers work.

NOTIFY is queued by PostgreSQL until the outer COMMIT, including SAVEPOINTs.
Identical channel/payload pairs coalesce per transaction. The channel carries
only local integer identities; no content, personal data, URLs or credentials.
"""
def install(bind, workspace):
    if workspace not in ('healthcare', 'life'):
        raise ValueError('Unknown action database')
    bind.exec_driver_sql("""
    CREATE FUNCTION apex_action_signal_0337() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_TABLE_NAME = 'delivery_action_refresh' THEN
        PERFORM pg_notify('apex_actions_0337','work');
      ELSIF TG_TABLE_NAME = 'users' THEN
        IF TG_OP = 'INSERT' OR NEW.notification_actions_reconciled_at IS DISTINCT FROM OLD.notification_actions_reconciled_at
            OR NEW.notification_actions_cursor IS NULL AND OLD.notification_actions_cursor IS NOT NULL THEN
          IF NEW.notification_actions_reconciled_at IS NULL THEN
            PERFORM pg_notify('apex_actions_0337','accounts');
          END IF;
          PERFORM pg_notify('apex_actions_0337','a:' || NEW.id);
        END IF;
      ELSIF TG_OP = 'DELETE' THEN
        IF OLD.action_pending THEN
          PERFORM pg_notify('apex_actions_0337','a:' || OLD.recipient_user_id);
        END IF;
      ELSE
        IF NEW.action_provider='flow.dispatch_request' AND current_setting('apex.dispatch_transition',true)='on' THEN
          PERFORM pg_notify('apex_actions_0337','l:' || NEW.recipient_user_id || ':' || NEW.action_parent_id || ':' || txid_current());
        END IF;
        IF TG_OP = 'UPDATE' AND OLD.action_pending AND
             (NOT NEW.action_pending OR NEW.recipient_user_id <> OLD.recipient_user_id) THEN
          PERFORM pg_notify('apex_actions_0337','a:' || OLD.recipient_user_id);
        END IF;
        IF NEW.action_pending THEN
          PERFORM pg_notify('apex_actions_0337','a:' || NEW.recipient_user_id);
          IF starts_with(NEW.action_provider,'delivery_requests.')
              AND current_setting('apex.delivery_transition',true) = 'on'
              AND (TG_OP = 'INSERT' OR NOT OLD.action_pending) THEN
            PERFORM pg_notify('apex_actions_0337','d:' || NEW.recipient_user_id || ':' || NEW.action_parent_id || ':' || txid_current());
          END IF;
        END IF;
      END IF;
      RETURN NULL;
    END $$;
    CREATE TRIGGER apex_action_signal_0337 AFTER INSERT OR DELETE OR UPDATE OF
      action_pending, action_provider, recipient_user_id, action_updated_at
      ON notifications FOR EACH ROW EXECUTE FUNCTION apex_action_signal_0337();
    CREATE TRIGGER apex_account_signal_0337 AFTER INSERT OR UPDATE OF
      notification_actions_reconciled_at, notification_actions_cursor
      ON users FOR EACH ROW EXECUTE FUNCTION apex_action_signal_0337();
    """)
    if workspace == 'healthcare':
        bind.exec_driver_sql("""
        CREATE TRIGGER apex_refresh_signal_0337 AFTER INSERT ON delivery_action_refresh
          FOR EACH STATEMENT EXECUTE FUNCTION apex_action_signal_0337();
        CREATE FUNCTION apex_delivery_signal_0337() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE request_key bigint; owner_key bigint; sender_key bigint;
        BEGIN
          IF TG_OP='UPDATE' AND NEW.status IS NOT DISTINCT FROM OLD.status THEN
            RETURN NULL;
          END IF;
          IF TG_TABLE_NAME='delivery_requests' THEN
            request_key := NEW.id;
          ELSIF TG_TABLE_NAME='operations_bookings' THEN
            SELECT source_delivery_request_id INTO request_key FROM operations_booking_headers
              WHERE id=NEW.booking_header_id;
          ELSE
            SELECT h.source_delivery_request_id INTO request_key FROM operations_bookings b
              JOIN operations_booking_headers h ON h.id=b.booking_header_id
              WHERE b.id=NEW.operations_booking_id;
          END IF;
          IF request_key IS NULL THEN RETURN NULL; END IF;
          PERFORM set_config('apex.delivery_transition','on',true);
          SELECT r.requested_by_user_id, (SELECT o.created_by_user_id FROM delivery_request_offers o
              WHERE o.delivery_request_id=r.id AND o.workflow_cycle=r.workflow_cycle ORDER BY o.id DESC LIMIT 1)
            INTO owner_key,sender_key FROM delivery_requests r WHERE r.id=request_key;
          IF owner_key IS NOT NULL THEN
            PERFORM pg_notify('apex_actions_0337','d:' || owner_key || ':' || request_key || ':' || txid_current());
          END IF;
          IF sender_key IS NOT NULL AND sender_key IS DISTINCT FROM owner_key THEN
            PERFORM pg_notify('apex_actions_0337','d:' || sender_key || ':' || request_key || ':' || txid_current());
          END IF;
          RETURN NULL;
        END $$;
        CREATE TRIGGER apex_delivery_signal_0337 AFTER INSERT OR UPDATE OF status ON delivery_requests
            FOR EACH ROW EXECUTE FUNCTION apex_delivery_signal_0337();
        CREATE TRIGGER apex_booking_signal_0337 AFTER INSERT OR UPDATE OF status ON operations_bookings
            FOR EACH ROW EXECUTE FUNCTION apex_delivery_signal_0337();
        CREATE TRIGGER apex_allocation_signal_0337 AFTER INSERT OR UPDATE OF status ON operations_batch_allocations
            FOR EACH ROW EXECUTE FUNCTION apex_delivery_signal_0337();
        """)


        bind.exec_driver_sql("""
        CREATE FUNCTION apex_customer_signal_0337() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.state IS DISTINCT FROM OLD.state OR NEW.fulfilled_qty IS DISTINCT FROM OLD.fulfilled_qty THEN
            PERFORM pg_notify('apex_actions_0337','c:' || NEW.actor_id || ':' || NEW.id || ':' || txid_current());
          END IF;
          RETURN NULL;
        END $$;
        CREATE TRIGGER apex_customer_signal_0337 AFTER UPDATE OF state, fulfilled_qty ON customer_factory_delivery_request
            FOR EACH ROW EXECUTE FUNCTION apex_customer_signal_0337();
        """)
    else:
        bind.exec_driver_sql("""
        CREATE FUNCTION apex_dispatch_signal_0337() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE request_key bigint; participant bigint;
        BEGIN
          IF TG_TABLE_NAME='flow_delivery_request' THEN
            IF TG_OP='UPDATE' AND NEW.state IS NOT DISTINCT FROM OLD.state THEN RETURN NULL; END IF;
            request_key := NEW.id;
          ELSE
            IF TG_OP='UPDATE' AND NEW.reversed_at IS NOT DISTINCT FROM OLD.reversed_at THEN RETURN NULL; END IF;
            request_key := NEW.request_id;
          END IF;
          PERFORM set_config('apex.dispatch_transition','on',true);
          FOR participant IN SELECT recipient_user_id FROM notifications
               WHERE action_provider='flow.dispatch_request' AND action_parent_id=request_key AND action_pending
          LOOP
            PERFORM pg_notify('apex_actions_0337','l:' || participant || ':' || request_key || ':' || txid_current());
          END LOOP;
          RETURN NULL;
        END $$;
        CREATE TRIGGER apex_dispatch_signal_0337 AFTER INSERT OR UPDATE OF state ON flow_delivery_request
            FOR EACH ROW EXECUTE FUNCTION apex_dispatch_signal_0337();
        CREATE TRIGGER apex_fulfill_signal_0337 AFTER INSERT OR UPDATE OF reversed_at ON flow_delivery_fulfillment
            FOR EACH ROW EXECUTE FUNCTION apex_dispatch_signal_0337();
        """)
