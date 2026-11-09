--
-- PostgreSQL database dump
--



SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: apex_0120_route_po_line(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.apex_0120_route_po_line() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE supplier_name text;
BEGIN
    SELECT supplier.name INTO supplier_name
      FROM purchase_orders po JOIN suppliers supplier ON supplier.id=po.supplier_id
      WHERE po.id=NEW.purchase_order_id FOR SHARE OF supplier;
    NEW.procurement_route := CASE WHEN supplier_name ILIKE '%sierra%'
        THEN 'LOCAL_FACTORY' ELSE 'INTERNATIONAL' END;
    RETURN NEW;
END;
$$;


--
-- Name: apex_0120_route_po_supplier(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.apex_0120_route_po_supplier() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF NEW.supplier_id IS DISTINCT FROM OLD.supplier_id THEN
        UPDATE purchase_order_lines line SET procurement_route=
            CASE WHEN supplier.name ILIKE '%sierra%' THEN 'LOCAL_FACTORY' ELSE 'INTERNATIONAL' END
        FROM suppliers supplier WHERE line.purchase_order_id=NEW.id AND supplier.id=NEW.supplier_id;
    END IF;
    RETURN NEW;
END;
$$;


--
-- Name: apex_0120_route_supplier_orders(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.apex_0120_route_supplier_orders() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF NEW.name IS DISTINCT FROM OLD.name THEN
        UPDATE purchase_order_lines line SET procurement_route=
            CASE WHEN NEW.name ILIKE '%sierra%' THEN 'LOCAL_FACTORY' ELSE 'INTERNATIONAL' END
        FROM purchase_orders po WHERE line.purchase_order_id=po.id AND po.supplier_id=NEW.id
          AND line.procurement_route IS DISTINCT FROM
            CASE WHEN NEW.name ILIKE '%sierra%' THEN 'LOCAL_FACTORY' ELSE 'INTERNATIONAL' END;
    END IF;
    RETURN NEW;
END;
$$;


--
-- Name: apex_sync_sales_area(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.apex_sync_sales_area() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        BEGIN
            IF NEW.area IS NULL OR length(btrim(NEW.area)) = 0 THEN
                NEW.area_id := NULL;
            ELSE
                SELECT id INTO NEW.area_id FROM sales_areas WHERE lower(name) = lower(btrim(NEW.area));
                IF NOT FOUND THEN
                    INSERT INTO sales_areas (name) VALUES (btrim(NEW.area))
                    ON CONFLICT (lower(name)) DO UPDATE SET name = sales_areas.name
                    RETURNING id INTO NEW.area_id;
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$;


--
-- Name: apex_task_guard_projection(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.apex_task_guard_projection() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        DECLARE first_user bigint;
        BEGIN
            SELECT min(user_id) INTO first_user FROM task_assignments
            WHERE task_id = NEW.id AND removed_at IS NULL;
            IF NEW.assigned_to_user_id IS DISTINCT FROM first_user THEN
                RAISE EXCEPTION 'Change Task assignments through the assignment workflow.' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;


--
-- Name: apex_task_project_assignee(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.apex_task_project_assignee() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        DECLARE affected_task bigint; first_user bigint;
        BEGIN
            IF TG_OP = 'UPDATE' AND (NEW.task_id IS DISTINCT FROM OLD.task_id OR NEW.user_id IS DISTINCT FROM OLD.user_id) THEN
                RAISE EXCEPTION 'Task assignment identities are immutable; use assignment add/remove.' USING ERRCODE = '23514';
            END IF;
            affected_task := CASE WHEN TG_OP = 'DELETE' THEN OLD.task_id ELSE NEW.task_id END;
            -- Serialize every normalized writer, even if the projection UPDATE
            -- below would otherwise be skipped. Read the active set only after
            -- acquiring the canonical parent lock.
            PERFORM 1 FROM tasks WHERE id = affected_task FOR UPDATE;
            SELECT min(user_id) INTO first_user FROM task_assignments
            WHERE task_id = affected_task AND removed_at IS NULL;
            IF first_user IS NOT NULL THEN
                UPDATE tasks SET assigned_to_user_id = first_user
                WHERE id = affected_task AND assigned_to_user_id IS DISTINCT FROM first_user;
            END IF;
            RETURN NULL;
        END $$;


--
-- Name: apex_task_require_assignment(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.apex_task_require_assignment() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        DECLARE affected_task bigint;
        BEGIN
            affected_task := CASE WHEN TG_OP = 'DELETE' THEN OLD.task_id ELSE NEW.task_id END;
            IF EXISTS (SELECT 1 FROM tasks WHERE id = affected_task)
               AND NOT EXISTS (SELECT 1 FROM task_assignments WHERE task_id = affected_task AND removed_at IS NULL) THEN
                RAISE EXCEPTION 'A Task must retain at least one active assignment.' USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END $$;


--
-- Name: apex_task_seed_assignment(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.apex_task_seed_assignment() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        BEGIN
            INSERT INTO task_assignments (task_id, user_id, assigned_by_user_id, assigned_at)
            VALUES (NEW.id, NEW.assigned_to_user_id, NEW.created_by_user_id, NEW.created_at);
            RETURN NEW;
        END $$;


--
-- Name: dispatch_batch_lineage_0129(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.dispatch_batch_lineage_0129() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE actual_line bigint; allocation_line bigint; movement_mode text; active_movement boolean;
BEGIN
 IF TG_OP IN ('UPDATE','DELETE') THEN
  IF TG_TABLE_NAME = 'factory_dispatch_line_batches' THEN
   actual_line := OLD.dispatch_line_id;
  ELSE
   SELECT dispatch_line_id INTO actual_line FROM shipment_lines WHERE id=OLD.shipment_line_id;
  END IF;
  SELECT d.is_active INTO active_movement FROM purchase_order_dispatch_lines l
   JOIN purchase_order_dispatches d ON d.id=l.dispatch_id WHERE l.id=actual_line;
  IF active_movement IS FALSE THEN
   RAISE EXCEPTION 'Cancelled Dispatch Batch history is immutable' USING ERRCODE='23514';
  END IF;
  IF TG_OP = 'DELETE' THEN
   IF OLD.ready_dispatch_allocation_id IS NOT NULL THEN
    RAISE EXCEPTION 'Reviewed Ready Batch history cannot be deleted' USING ERRCODE='23514';
   END IF;
   RETURN OLD;
  END IF;
  IF NEW.ready_dispatch_allocation_id IS DISTINCT FROM OLD.ready_dispatch_allocation_id THEN
   RAISE EXCEPTION 'Batch Ready source identity cannot be reassigned' USING ERRCODE='23514';
  END IF;
  IF TG_TABLE_NAME = 'factory_dispatch_line_batches' THEN
   IF NEW.dispatch_line_id IS DISTINCT FROM OLD.dispatch_line_id THEN
    RAISE EXCEPTION 'Batch Dispatch Line identity cannot be reassigned' USING ERRCODE='23514';
   END IF;
  ELSE
   IF NEW.shipment_line_id IS DISTINCT FROM OLD.shipment_line_id THEN
    RAISE EXCEPTION 'Batch Shipment Line identity cannot be reassigned' USING ERRCODE='23514';
   END IF;
  END IF;
 END IF;
 IF TG_TABLE_NAME = 'factory_dispatch_line_batches' THEN
  actual_line := NEW.dispatch_line_id;
  SELECT d.transport_mode INTO movement_mode FROM purchase_order_dispatch_lines l
   JOIN purchase_order_dispatches d ON d.id=l.dispatch_id WHERE l.id=actual_line;
  IF movement_mode IS DISTINCT FROM 'LOCAL' THEN
   RAISE EXCEPTION 'Local Batch requires a LOCAL canonical Dispatch Line' USING ERRCODE='23514';
  END IF;
 ELSE
  SELECT dispatch_line_id INTO actual_line FROM shipment_lines WHERE id=NEW.shipment_line_id;
 END IF;
 IF NEW.ready_dispatch_allocation_id IS NOT NULL THEN
  SELECT dispatch_line_id INTO allocation_line FROM ready_dispatch_allocations
   WHERE id=NEW.ready_dispatch_allocation_id;
  IF allocation_line IS NULL OR actual_line IS DISTINCT FROM allocation_line THEN
   RAISE EXCEPTION 'Batch and Ready allocation must identify the same Dispatch Line' USING ERRCODE='23514';
  END IF;
 END IF;
 RETURN NEW;
END
$$;


--
-- Name: dispatch_batch_totals_0129(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.dispatch_batch_totals_0129() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE source_id bigint; line_id bigint; expected numeric; actual numeric;
BEGIN
 IF TG_OP = 'DELETE' THEN
  source_id := OLD.ready_dispatch_allocation_id;
 ELSE
  source_id := NEW.ready_dispatch_allocation_id;
 END IF;
 IF TG_TABLE_NAME = 'factory_dispatch_line_batches' THEN
  IF TG_OP = 'DELETE' THEN line_id := OLD.dispatch_line_id;
  ELSE line_id := NEW.dispatch_line_id; END IF;
  SELECT dispatched_qty INTO expected FROM purchase_order_dispatch_lines WHERE id=line_id FOR UPDATE;
  SELECT COALESCE(SUM(qty),0) INTO actual FROM factory_dispatch_line_batches WHERE dispatch_line_id=line_id;
  IF expected IS NOT NULL AND expected IS DISTINCT FROM actual THEN
   RAISE EXCEPTION 'Local Batch total must equal canonical Dispatch Line Qty' USING ERRCODE='23514';
  END IF;
 END IF;
 IF source_id IS NOT NULL THEN
  SELECT quantity INTO expected FROM ready_dispatch_allocations WHERE id=source_id FOR UPDATE;
  IF TG_TABLE_NAME = 'factory_dispatch_line_batches' THEN
   SELECT COALESCE(SUM(qty),0) INTO actual FROM factory_dispatch_line_batches WHERE ready_dispatch_allocation_id=source_id;
  ELSE
   SELECT COALESCE(SUM(qty),0) INTO actual FROM shipment_line_batches WHERE ready_dispatch_allocation_id=source_id;
  END IF;
  IF expected IS NOT NULL AND expected IS DISTINCT FROM actual THEN
   RAISE EXCEPTION 'Batch total must equal its exact Ready allocation Qty' USING ERRCODE='23514';
  END IF;
 END IF;
 RETURN NULL;
END
$$;


--
-- Name: ops_import_protocol_guard_0101(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.ops_import_protocol_guard_0101() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
    BEGIN
      IF TG_OP = 'UPDATE' AND NEW.source_kind IS DISTINCT FROM OLD.source_kind THEN
        RAISE EXCEPTION 'Import source protocol is immutable' USING ERRCODE = '23514';
      END IF;
      IF NEW.source_kind = 'XLSX' THEN
        IF NEW.state IN ('QUEUED','VALIDATING','REVALIDATING','COMMIT_QUEUED','COMMITTING') THEN
          RAISE EXCEPTION 'Legacy import execution is retired; use the current upload screen'
            USING ERRCODE = '23514';
        END IF;
        IF NEW.state = 'COMMITTED' THEN
          IF TG_OP = 'INSERT' THEN
            RAISE EXCEPTION 'Legacy import execution is retired' USING ERRCODE = '23514';
          ELSIF OLD.state IS DISTINCT FROM 'COMMITTED' THEN
            RAISE EXCEPTION 'Legacy import execution is retired' USING ERRCODE = '23514';
          END IF;
        END IF;
      END IF;
      RETURN NEW;
    END $$;


--
-- Name: ready_date_required_0127(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.ready_date_required_0127() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
 IF NEW.ready_date IS NULL THEN
  RAISE EXCEPTION 'Ready Date is required for new staging; historical staging dates must not be invented' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END
$$;


--
-- Name: ready_immutable_0126(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.ready_immutable_0126() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
 RAISE EXCEPTION 'Ready staging and allocation history is append-only; release undispatched staging through the reviewed workflow' USING ERRCODE='23514';
END
$$;


--
-- Name: ready_lineage_0126(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.ready_lineage_0126() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE source RECORD; used NUMERIC; actual RECORD; batch RECORD;
BEGIN
 IF TG_TABLE_NAME='ready_to_ship' THEN
  IF NOT EXISTS(SELECT 1 FROM purchase_orders p WHERE p.id=NEW.purchase_order_id AND p.supplier_id=NEW.supplier_id)
    OR (NEW.legacy_purchase_order_id IS NOT NULL AND NEW.legacy_purchase_order_id<>NEW.purchase_order_id) THEN
   RAISE EXCEPTION 'Ready header must retain its canonical PO and Supplier' USING ERRCODE='23514'; END IF;
 ELSIF TG_TABLE_NAME='ready_to_ship_lines' THEN
  IF NOT EXISTS(SELECT 1 FROM ready_to_ship h JOIN purchase_order_lines l ON l.purchase_order_id=h.purchase_order_id
      WHERE h.id=NEW.ready_id AND l.id=NEW.purchase_order_line_id AND l.item_id=NEW.item_id)
    OR (NEW.legacy_ready_event_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM purchase_order_ready_events e WHERE e.id=NEW.legacy_ready_event_id AND e.purchase_order_line_id=NEW.purchase_order_line_id)) THEN
   RAISE EXCEPTION 'Ready line must retain canonical PO line, Item and legacy source' USING ERRCODE='23514'; END IF;
 ELSIF TG_TABLE_NAME IN ('ready_to_ship_releases','ready_dispatch_allocations') THEN
  SELECT l.*,h.purchase_order_id,h.supplier_id INTO source FROM ready_to_ship_lines l JOIN ready_to_ship h ON h.id=l.ready_id WHERE l.id=NEW.ready_line_id FOR UPDATE OF l;
  IF NOT FOUND THEN RAISE EXCEPTION 'Ready source line is missing' USING ERRCODE='23514'; END IF;
  SELECT COALESCE((SELECT SUM(r.released_qty) FROM ready_to_ship_releases r WHERE r.ready_line_id=source.id),0)
    +COALESCE((SELECT SUM(a.quantity) FROM ready_dispatch_allocations a JOIN purchase_order_dispatch_lines dl ON dl.id=a.dispatch_line_id JOIN purchase_order_dispatches d ON d.id=dl.dispatch_id WHERE a.ready_line_id=source.id AND d.is_active),0) INTO used;
  IF TG_TABLE_NAME='ready_to_ship_releases' THEN
   IF NEW.released_qty>source.staged_qty-used THEN RAISE EXCEPTION 'Cannot release dispatched or already released staging' USING ERRCODE='23514'; END IF;
  ELSE
   SELECT dl.*,d.is_active,d.transport_mode,p.supplier_id INTO actual FROM purchase_order_dispatch_lines dl JOIN purchase_order_dispatches d ON d.id=dl.dispatch_id JOIN purchase_orders p ON p.id=dl.purchase_order_id WHERE dl.id=NEW.dispatch_line_id FOR UPDATE OF dl;
   SELECT * INTO batch FROM ready_dispatch_batches WHERE id=NEW.batch_id;
   IF actual.id IS NULL OR NOT actual.is_active OR batch.id IS NULL OR actual.purchase_order_id<>source.purchase_order_id OR actual.purchase_order_line_id<>source.purchase_order_line_id OR actual.item_id<>source.item_id OR actual.supplier_id<>source.supplier_id OR batch.supplier_id<>source.supplier_id OR (batch.workflow='LOCAL')<>(actual.transport_mode='LOCAL') THEN
    RAISE EXCEPTION 'Ready Dispatch allocation has incompatible canonical lineage' USING ERRCODE='23514'; END IF;
   IF NEW.quantity>source.staged_qty-used OR NEW.quantity+COALESCE((SELECT SUM(a.quantity) FROM ready_dispatch_allocations a WHERE a.dispatch_line_id=NEW.dispatch_line_id),0)>actual.dispatched_qty THEN
    RAISE EXCEPTION 'Ready Dispatch allocation exceeds the source or canonical Dispatch quantity' USING ERRCODE='23514'; END IF;
  END IF;
 END IF;
 RETURN NEW;
END
$$;


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: admin_action_reversals; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.admin_action_reversals (
    id bigint NOT NULL,
    original_event_id bigint NOT NULL,
    reversal_event_id bigint NOT NULL,
    compensation_event_id bigint NOT NULL,
    actor_id bigint NOT NULL,
    po_type_id bigint,
    purchase_order_id bigint,
    holding_id bigint,
    handler_key character varying(40) NOT NULL,
    handler_version integer NOT NULL,
    request_key character varying(36) NOT NULL,
    request_hash character varying(64) NOT NULL,
    reason text NOT NULL,
    before_values jsonb NOT NULL,
    after_values jsonb NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_admin_reversal_distinct_events CHECK (((original_event_id <> reversal_event_id) AND (original_event_id <> compensation_event_id) AND (reversal_event_id <> compensation_event_id))),
    CONSTRAINT ck_admin_reversal_reason CHECK (((length(btrim(reason)) >= 1) AND (length(btrim(reason)) <= 1000))),
    CONSTRAINT ck_admin_reversal_target CHECK (((((handler_key)::text = 'PO_TYPE_EDIT'::text) AND (po_type_id IS NOT NULL) AND (purchase_order_id IS NULL) AND (holding_id IS NULL)) OR (((handler_key)::text = 'ORDER_ETD_EDIT'::text) AND (purchase_order_id IS NOT NULL) AND (po_type_id IS NULL) AND (holding_id IS NULL)) OR (((handler_key)::text = 'UNUSED_HOLDING_CREATE'::text) AND (holding_id IS NOT NULL) AND (po_type_id IS NULL) AND (purchase_order_id IS NULL)))),
    CONSTRAINT ck_admin_reversal_version CHECK ((handler_version = 1))
);


--
-- Name: admin_action_reversals_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.admin_action_reversals ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.admin_action_reversals_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: appearance_profiles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.appearance_profiles (
    id bigint NOT NULL,
    page_key character varying(190) NOT NULL,
    theme character varying(5) NOT NULL,
    version integer NOT NULL,
    configured_by_user_id bigint,
    title_size integer NOT NULL,
    heading_size integer NOT NULL,
    text_size integer NOT NULL,
    label_size integer NOT NULL,
    table_size integer NOT NULL,
    kpi_label_size integer NOT NULL,
    kpi_value_size integer NOT NULL,
    font_weight integer NOT NULL,
    text_color character varying(7) NOT NULL,
    label_color character varying(7) NOT NULL,
    surface_color character varying(7) NOT NULL,
    border_color character varying(7) NOT NULL,
    button_background character varying(7) NOT NULL,
    button_color character varying(7) NOT NULL,
    input_background character varying(7) NOT NULL,
    card_min_width integer NOT NULL,
    card_min_height integer NOT NULL,
    card_padding integer NOT NULL,
    spacing integer NOT NULL,
    radius integer NOT NULL,
    shadow integer NOT NULL,
    button_height integer NOT NULL,
    button_text_size integer NOT NULL,
    input_height integer NOT NULL,
    dropdown_width integer NOT NULL,
    checkbox_size integer NOT NULL,
    badge_size integer NOT NULL,
    section_spacing integer NOT NULL,
    grid_columns integer NOT NULL,
    header_spacing integer NOT NULL,
    container_width integer NOT NULL,
    density character varying(12) NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_appearance_profile_cards CHECK ((((card_min_width >= 120) AND (card_min_width <= 400)) AND ((card_min_height >= 0) AND (card_min_height <= 240)) AND ((card_padding >= 8) AND (card_padding <= 28)) AND ((spacing >= 8) AND (spacing <= 24)) AND ((radius >= 0) AND (radius <= 24)) AND ((shadow >= 0) AND (shadow <= 4)))),
    CONSTRAINT ck_appearance_profile_controls CHECK ((((button_height >= 28) AND (button_height <= 44)) AND ((button_text_size >= 12) AND (button_text_size <= 17)) AND ((input_height >= 32) AND (input_height <= 48)) AND ((dropdown_width >= 120) AND (dropdown_width <= 360)) AND ((checkbox_size >= 14) AND (checkbox_size <= 20)) AND ((badge_size >= 12) AND (badge_size <= 16)))),
    CONSTRAINT ck_appearance_profile_density CHECK (((density)::text = ANY ((ARRAY['COMPACT'::character varying, 'COMFORTABLE'::character varying])::text[]))),
    CONSTRAINT ck_appearance_profile_font_sizes CHECK ((((title_size >= 18) AND (title_size <= 36)) AND ((heading_size >= 14) AND (heading_size <= 24)) AND ((text_size >= 12) AND (text_size <= 18)) AND ((label_size >= 12) AND (label_size <= 16)) AND ((table_size >= 12) AND (table_size <= 17)) AND ((kpi_label_size >= 12) AND (kpi_label_size <= 16)) AND ((kpi_value_size >= 18) AND (kpi_value_size <= 32)))),
    CONSTRAINT ck_appearance_profile_layout CHECK ((((section_spacing >= 8) AND (section_spacing <= 32)) AND ((grid_columns >= 1) AND (grid_columns <= 6)) AND ((header_spacing >= 8) AND (header_spacing <= 24)) AND ((container_width >= 900) AND (container_width <= 2400)))),
    CONSTRAINT ck_appearance_profile_theme CHECK (((theme)::text = ANY ((ARRAY['LIGHT'::character varying, 'DARK'::character varying])::text[]))),
    CONSTRAINT ck_appearance_profile_version CHECK ((version >= 1)),
    CONSTRAINT ck_appearance_profile_weight CHECK ((font_weight = ANY (ARRAY[400, 500, 600, 700])))
);


--
-- Name: appearance_profiles_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.appearance_profiles ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.appearance_profiles_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: attention_preference_categories; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.attention_preference_categories (
    id bigint NOT NULL,
    preference_id bigint NOT NULL,
    category_key character varying(80) NOT NULL,
    enabled boolean NOT NULL,
    "position" integer NOT NULL,
    CONSTRAINT ck_attention_category_position CHECK ((("position" >= 0) AND ("position" < 100)))
);


--
-- Name: attention_preference_categories_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.attention_preference_categories ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.attention_preference_categories_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: attention_preferences; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.attention_preferences (
    id bigint NOT NULL,
    user_id bigint NOT NULL,
    display_count integer NOT NULL,
    version integer NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_attention_display_count CHECK (((display_count >= 3) AND (display_count <= 20))),
    CONSTRAINT ck_attention_version CHECK ((version >= 1))
);


--
-- Name: attention_preferences_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.attention_preferences ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.attention_preferences_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: audit_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.audit_events (
    id bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    actor_id bigint,
    module character varying(64) NOT NULL,
    entity_type character varying(64),
    entity_id bigint,
    reference character varying(64),
    action character varying(64) NOT NULL,
    summary text NOT NULL,
    metadata jsonb,
    request_id character varying(64),
    remote_addr character varying(64),
    user_agent character varying(256)
);


--
-- Name: audit_events_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.audit_events ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.audit_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_offer_revision_allocations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_offer_revision_allocations (
    id bigint NOT NULL,
    revision_line_id bigint NOT NULL,
    item_id bigint NOT NULL,
    inventory_receipt_id bigint NOT NULL,
    inventory_allocation_id bigint NOT NULL,
    location_id bigint NOT NULL,
    quantity bigint NOT NULL,
    CONSTRAINT ck_delivery_revision_allocation_qty CHECK ((quantity > 0))
);


--
-- Name: delivery_offer_revision_allocations_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_offer_revision_allocations ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_offer_revision_allocations_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_offer_revision_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_offer_revision_lines (
    id bigint NOT NULL,
    revision_id bigint NOT NULL,
    request_line_id bigint NOT NULL,
    disposition character varying(24) NOT NULL,
    original_qty bigint NOT NULL,
    physical_qty bigint NOT NULL,
    unable_remark text,
    replacement_group_id bigint,
    fulfillment_owner_request_line_id bigint
);


--
-- Name: delivery_offer_revision_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_offer_revision_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_offer_revision_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_offer_revisions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_offer_revisions (
    id bigint NOT NULL,
    offer_id bigint NOT NULL,
    version integer NOT NULL,
    event character varying(32) NOT NULL,
    status character varying(32) NOT NULL,
    actor_id bigint NOT NULL,
    remarks text,
    warehouse_remarks text,
    created_at timestamp with time zone NOT NULL
);


--
-- Name: delivery_offer_revisions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_offer_revisions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_offer_revisions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_offer_suggestions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_offer_suggestions (
    id bigint NOT NULL,
    offer_id bigint NOT NULL,
    revision_id bigint NOT NULL,
    request_line_id bigint NOT NULL,
    original_item_id bigint NOT NULL,
    replacement_item_id bigint NOT NULL,
    suggested_qty bigint NOT NULL,
    uncovered_qty_snapshot bigint NOT NULL,
    remarks text,
    status character varying(24) DEFAULT 'PROPOSED'::character varying NOT NULL,
    created_by_user_id bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_dr_suggestion_different_item CHECK ((original_item_id <> replacement_item_id)),
    CONSTRAINT ck_dr_suggestion_positive CHECK (((suggested_qty > 0) AND (uncovered_qty_snapshot > 0))),
    CONSTRAINT ck_dr_suggestion_status CHECK (((status)::text = 'PROPOSED'::text))
);


--
-- Name: delivery_offer_suggestions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_offer_suggestions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_offer_suggestions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_replacement_allocation_links; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_replacement_allocation_links (
    id bigint NOT NULL,
    mapping_id bigint NOT NULL,
    offer_allocation_id bigint NOT NULL
);


--
-- Name: delivery_replacement_allocation_links_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_replacement_allocation_links ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_replacement_allocation_links_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_replacement_groups; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_replacement_groups (
    id bigint NOT NULL,
    offer_id bigint NOT NULL,
    version integer NOT NULL,
    "position" integer NOT NULL,
    operations_order_id bigint NOT NULL,
    confirmed_by_user_id bigint NOT NULL,
    equivalence_remarks text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    mapping_mode character varying(16) DEFAULT 'EXPLICIT'::character varying NOT NULL,
    allocation_owner_request_line_id bigint,
    CONSTRAINT ck_delivery_group_mapping_mode CHECK ((((mapping_mode)::text = ANY ((ARRAY['EXPLICIT'::character varying, 'COLLECTIVE'::character varying])::text[])) AND (((mapping_mode)::text = 'EXPLICIT'::text) OR (allocation_owner_request_line_id IS NOT NULL))))
);


--
-- Name: legacy_0102_delivery_replacement_groups; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.legacy_0102_delivery_replacement_groups (
    id bigint NOT NULL,
    delivery_request_id bigint NOT NULL,
    offer_id bigint NOT NULL,
    mode character varying(16) NOT NULL,
    remarks text,
    CONSTRAINT ck_replacement_group_mode CHECK (((mode)::text = ANY ((ARRAY['INDIVIDUAL'::character varying, 'GROUP'::character varying])::text[])))
);


--
-- Name: delivery_replacement_groups_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.legacy_0102_delivery_replacement_groups ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_replacement_groups_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_replacement_groups_id_seq1; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_replacement_groups ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_replacement_groups_id_seq1
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_replacement_items; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_replacement_items (
    id bigint NOT NULL,
    group_id bigint NOT NULL,
    item_id bigint NOT NULL,
    quantity bigint NOT NULL,
    CONSTRAINT ck_delivery_group_item_qty CHECK ((quantity > 0))
);


--
-- Name: delivery_replacement_items_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_replacement_items ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_replacement_items_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_replacement_mappings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_replacement_mappings (
    id bigint NOT NULL,
    original_id bigint NOT NULL,
    replacement_id bigint NOT NULL,
    physical_qty bigint NOT NULL,
    satisfied_qty bigint NOT NULL,
    CONSTRAINT ck_delivery_group_mapping_qty CHECK (((physical_qty > 0) AND (satisfied_qty > 0)))
);


--
-- Name: legacy_0102_delivery_replacement_mappings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.legacy_0102_delivery_replacement_mappings (
    id bigint NOT NULL,
    replacement_row_id bigint NOT NULL,
    delivery_request_line_id bigint NOT NULL,
    operations_entry_id bigint NOT NULL,
    offer_line_id bigint NOT NULL,
    physical_qty bigint NOT NULL,
    satisfied_qty bigint NOT NULL,
    mapping_basis text NOT NULL,
    CONSTRAINT ck_replacement_mapping_quantities CHECK (((physical_qty > 0) AND (satisfied_qty > 0) AND (length(btrim(mapping_basis)) > 0)))
);


--
-- Name: delivery_replacement_mappings_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.legacy_0102_delivery_replacement_mappings ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_replacement_mappings_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_replacement_mappings_id_seq1; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_replacement_mappings ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_replacement_mappings_id_seq1
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_replacement_originals; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_replacement_originals (
    id bigint NOT NULL,
    group_id bigint NOT NULL,
    request_line_id bigint NOT NULL,
    qty_to_satisfy bigint NOT NULL,
    CONSTRAINT ck_delivery_group_original_qty CHECK ((qty_to_satisfy > 0))
);


--
-- Name: delivery_replacement_originals_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_replacement_originals ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_replacement_originals_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_replacement_rows; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_replacement_rows (
    id bigint NOT NULL,
    group_id bigint NOT NULL,
    item_id bigint NOT NULL,
    physical_qty bigint NOT NULL,
    CONSTRAINT ck_replacement_row_qty CHECK ((physical_qty > 0))
);


--
-- Name: delivery_replacement_rows_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_replacement_rows ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_replacement_rows_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_request_approval_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_request_approval_events (
    id bigint NOT NULL,
    approval_id bigint NOT NULL,
    version bigint NOT NULL,
    action character varying(16) NOT NULL,
    from_status character varying(16),
    to_status character varying(16) NOT NULL,
    actor_id bigint NOT NULL,
    audit_event_id bigint NOT NULL,
    remarks text,
    summary text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_drq_approval_event_action CHECK (((action)::text = ANY ((ARRAY['SUBMITTED'::character varying, 'APPROVED'::character varying, 'REJECTED'::character varying, 'RETURNED'::character varying, 'EDITED'::character varying, 'RESUBMITTED'::character varying])::text[]))),
    CONSTRAINT ck_drq_approval_event_from CHECK (((from_status IS NULL) OR ((from_status)::text = ANY ((ARRAY['PENDING'::character varying, 'APPROVED'::character varying, 'REJECTED'::character varying, 'RETURNED'::character varying])::text[])))),
    CONSTRAINT ck_drq_approval_event_to CHECK (((to_status)::text = ANY ((ARRAY['PENDING'::character varying, 'APPROVED'::character varying, 'REJECTED'::character varying, 'RETURNED'::character varying])::text[]))),
    CONSTRAINT ck_drq_approval_event_version CHECK ((version >= 1))
);


--
-- Name: delivery_request_approval_events_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_request_approval_events ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_request_approval_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_request_approvals; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_request_approvals (
    id bigint NOT NULL,
    delivery_request_id bigint NOT NULL,
    status character varying(16) NOT NULL,
    version bigint NOT NULL,
    request_fingerprint character varying(64) NOT NULL,
    submitted_by_user_id bigint NOT NULL,
    submitted_at timestamp with time zone NOT NULL,
    reviewed_by_user_id bigint,
    reviewed_at timestamp with time zone,
    remarks text,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_drq_approval_decision CHECK (((((status)::text = 'PENDING'::text) AND (reviewed_by_user_id IS NULL) AND (reviewed_at IS NULL)) OR (((status)::text <> 'PENDING'::text) AND (reviewed_by_user_id IS NOT NULL) AND (reviewed_at IS NOT NULL)))),
    CONSTRAINT ck_drq_approval_fingerprint CHECK ((length((request_fingerprint)::text) = 64)),
    CONSTRAINT ck_drq_approval_reason CHECK ((((status)::text <> ALL ((ARRAY['REJECTED'::character varying, 'RETURNED'::character varying])::text[])) OR ((remarks IS NOT NULL) AND (length(btrim(remarks)) > 0)))),
    CONSTRAINT ck_drq_approval_status CHECK (((status)::text = ANY ((ARRAY['PENDING'::character varying, 'APPROVED'::character varying, 'REJECTED'::character varying, 'RETURNED'::character varying])::text[]))),
    CONSTRAINT ck_drq_approval_version CHECK ((version >= 1))
);


--
-- Name: delivery_request_approvals_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_request_approvals ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_request_approvals_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_request_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_request_lines (
    id bigint NOT NULL,
    delivery_request_id bigint NOT NULL,
    source_order_line_id bigint,
    item_id bigint NOT NULL,
    requested_qty bigint NOT NULL,
    status character varying(32) DEFAULT 'PENDING'::character varying NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    operations_entry_id bigint,
    CONSTRAINT ck_delivery_request_lines_qty_positive CHECK ((requested_qty > 0))
);


--
-- Name: delivery_request_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_request_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_request_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_request_offer_allocation_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_request_offer_allocation_lines (
    id bigint NOT NULL,
    offer_line_id bigint NOT NULL,
    inventory_receipt_id bigint NOT NULL,
    inventory_allocation_id bigint NOT NULL,
    location_id bigint NOT NULL,
    allocated_qty bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_dr_offer_alloc_lines_qty_positive CHECK ((allocated_qty > 0))
);


--
-- Name: delivery_request_offer_allocation_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_request_offer_allocation_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_request_offer_allocation_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_request_offer_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_request_offer_lines (
    id bigint NOT NULL,
    offer_id bigint NOT NULL,
    delivery_request_line_id bigint NOT NULL,
    actual_item_id bigint,
    proposed_qty bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    disposition character varying(24) DEFAULT 'STOCK_PROPOSED'::character varying NOT NULL,
    original_qty_consumed bigint DEFAULT '0'::bigint NOT NULL,
    actual_fulfillment_qty bigint DEFAULT '0'::bigint NOT NULL,
    unable_remark text,
    replacement_group_id bigint,
    fulfillment_owner_line_id bigint,
    CONSTRAINT ck_dr_offer_lines_actual_qty_nonnegative CHECK ((actual_fulfillment_qty >= 0)),
    CONSTRAINT ck_dr_offer_lines_disposition CHECK (((disposition)::text = ANY ((ARRAY['STOCK_PROPOSED'::character varying, 'UNABLE_TO_SUPPLY'::character varying, 'SUGGESTED'::character varying])::text[]))),
    CONSTRAINT ck_dr_offer_lines_disposition_values CHECK (((((disposition)::text = 'STOCK_PROPOSED'::text) AND (original_qty_consumed > 0) AND (((fulfillment_owner_line_id IS NULL) AND (actual_fulfillment_qty > 0)) OR ((fulfillment_owner_line_id IS NOT NULL) AND (actual_fulfillment_qty = 0) AND (actual_item_id IS NULL))) AND (unable_remark IS NULL)) OR (((disposition)::text = 'UNABLE_TO_SUPPLY'::text) AND (fulfillment_owner_line_id IS NULL) AND (actual_item_id IS NULL) AND (proposed_qty = 0) AND (original_qty_consumed = 0) AND (actual_fulfillment_qty = 0) AND (unable_remark IS NOT NULL) AND (length(TRIM(BOTH FROM unable_remark)) > 0)) OR (((disposition)::text = 'SUGGESTED'::text) AND (fulfillment_owner_line_id IS NULL) AND (replacement_group_id IS NULL) AND (actual_item_id IS NULL) AND (proposed_qty = 0) AND (original_qty_consumed = 0) AND (actual_fulfillment_qty = 0) AND (unable_remark IS NULL)))),
    CONSTRAINT ck_dr_offer_lines_original_qty_nonnegative CHECK ((original_qty_consumed >= 0)),
    CONSTRAINT ck_dr_offer_lines_qty_identity CHECK ((proposed_qty = original_qty_consumed)),
    CONSTRAINT ck_dr_offer_lines_qty_nonnegative CHECK ((proposed_qty >= 0)),
    CONSTRAINT ck_dr_offer_owner_not_self CHECK (((fulfillment_owner_line_id IS NULL) OR (fulfillment_owner_line_id <> id)))
);


--
-- Name: delivery_request_offer_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_request_offer_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_request_offer_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_request_offers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_request_offers (
    id bigint NOT NULL,
    offer_ref character varying(32) NOT NULL,
    delivery_request_id bigint NOT NULL,
    status character varying(32) DEFAULT 'AWAITING_RESPONSE'::character varying NOT NULL,
    created_by_user_id bigint,
    response_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone,
    responded_by_user_id bigint,
    responded_at timestamp with time zone,
    rejection_reason text,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    warehouse_reply_remarks text,
    is_current boolean DEFAULT true NOT NULL,
    revision_number integer DEFAULT 1 NOT NULL,
    supersedes_offer_id bigint,
    submission_token character varying(36),
    payload_digest character varying(64),
    decision_remarks text,
    version integer DEFAULT 1 NOT NULL,
    change_request_remarks text,
    CONSTRAINT ck_delivery_offer_revision CHECK (((revision_number >= 1) AND ((supersedes_offer_id IS NULL) OR (supersedes_offer_id <> id)))),
    CONSTRAINT ck_delivery_request_offers_status CHECK (((status)::text = ANY ((ARRAY['AWAITING_RESPONSE'::character varying, 'ACCEPTED'::character varying, 'REJECTED'::character varying, 'EXPIRED'::character varying, 'CANCELLED'::character varying, 'CONVERTED_TO_BOOKING'::character varying, 'UNABLE_TO_SUPPLY'::character varying, 'CHANGES_REQUESTED'::character varying])::text[])))
);


--
-- Name: delivery_request_offers_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_request_offers ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_request_offers_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: delivery_requests; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.delivery_requests (
    id bigint NOT NULL,
    request_ref character varying(32) NOT NULL,
    source_order_id bigint,
    requested_by_user_id bigint NOT NULL,
    status character varying(32) DEFAULT 'PENDING'::character varying NOT NULL,
    remarks text,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    operations_order_id bigint,
    request_mode character varying(32),
    cancelled_by_user_id bigint,
    cancelled_at timestamp with time zone,
    cancellation_reason text,
    request_type character varying(24) DEFAULT 'PO_DELIVERY'::character varying NOT NULL,
    assigned_warehouse_user_id bigint,
    celiac_area_id bigint,
    hospital_name character varying(300),
    number_of_meals bigint,
    replacement_allowed boolean,
    celiac_submission_key character varying(36),
    approval_required boolean DEFAULT true NOT NULL,
    CONSTRAINT ck_delivery_requests_celiac_fields CHECK ((((request_type)::text <> 'CELIAC'::text) OR ((celiac_area_id IS NOT NULL) AND (hospital_name IS NOT NULL) AND (length(btrim((hospital_name)::text)) > 0) AND (number_of_meals IS NOT NULL) AND (number_of_meals > 0) AND (replacement_allowed IS NOT NULL) AND (celiac_submission_key IS NOT NULL) AND ((replacement_allowed AND ((request_mode)::text = 'REPLACEMENT_ALLOWED'::text)) OR ((NOT replacement_allowed) AND ((request_mode)::text = 'ORIGINAL_ONLY'::text)))))),
    CONSTRAINT ck_delivery_requests_private_no_order_root CHECK ((((request_type)::text <> 'PRIVATE'::text) OR ((source_order_id IS NULL) AND (operations_order_id IS NULL)))),
    CONSTRAINT ck_delivery_requests_request_mode CHECK (((((request_type)::text = 'PRIVATE'::text) AND (request_mode IS NULL)) OR (((request_type)::text <> 'PRIVATE'::text) AND ((request_mode)::text = ANY ((ARRAY['ORIGINAL_ONLY'::character varying, 'REPLACEMENT_ALLOWED'::character varying])::text[]))))),
    CONSTRAINT ck_delivery_requests_request_type CHECK (((request_type)::text = ANY ((ARRAY['PO_DELIVERY'::character varying, 'PRIVATE'::character varying, 'CELIAC'::character varying])::text[])))
);


--
-- Name: delivery_requests_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.delivery_requests ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.delivery_requests_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: erp_email_attachments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.erp_email_attachments (
    id bigint NOT NULL,
    message_id bigint NOT NULL,
    filename character varying(255) NOT NULL,
    mimetype character varying(120) NOT NULL,
    byte_count bigint NOT NULL,
    sha256 character varying(64) NOT NULL,
    content bytea NOT NULL,
    CONSTRAINT ck_erp_email_attachment_size CHECK (((byte_count > 0) AND (byte_count <= 10485760)))
);


--
-- Name: erp_email_attachments_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.erp_email_attachments ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.erp_email_attachments_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: erp_email_messages; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.erp_email_messages (
    id bigint NOT NULL,
    idempotency_key character varying(180) NOT NULL,
    payload_hash character varying(64) NOT NULL,
    purpose character varying(24) NOT NULL,
    initiated_by_user_id bigint,
    purchase_order_id bigint,
    notification_delivery_id bigint,
    source_state_token character varying(128),
    subject character varying(255) NOT NULL,
    text_body text NOT NULL,
    html_body text,
    status character varying(24) DEFAULT 'PENDING'::character varying NOT NULL,
    attempt_count integer DEFAULT 0 NOT NULL,
    last_error character varying(1000),
    created_at timestamp with time zone NOT NULL,
    last_attempt_at timestamp with time zone,
    submitted_at timestamp with time zone,
    sender_config_id bigint,
    sender_email character varying(320),
    sender_name character varying(120),
    CONSTRAINT ck_erp_email_message_purpose CHECK (((purpose)::text = ANY ((ARRAY['PURCHASE_ORDER'::character varying, 'NOTIFICATION'::character varying, 'SYSTEM'::character varying])::text[]))),
    CONSTRAINT ck_erp_email_message_source CHECK (((((purpose)::text = 'PURCHASE_ORDER'::text) AND (purchase_order_id IS NOT NULL) AND (notification_delivery_id IS NULL)) OR (((purpose)::text = 'NOTIFICATION'::text) AND (notification_delivery_id IS NOT NULL) AND (purchase_order_id IS NULL)) OR (((purpose)::text = 'SYSTEM'::text) AND (purchase_order_id IS NULL) AND (notification_delivery_id IS NULL)))),
    CONSTRAINT ck_erp_email_message_status CHECK (((status)::text = ANY ((ARRAY['PENDING'::character varying, 'SENDING'::character varying, 'SUBMITTED'::character varying, 'FAILED'::character varying, 'UNKNOWN'::character varying])::text[])))
);


--
-- Name: erp_email_messages_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.erp_email_messages ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.erp_email_messages_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: erp_email_recipients; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.erp_email_recipients (
    id bigint NOT NULL,
    message_id bigint NOT NULL,
    recipient_type character varying(2) NOT NULL,
    email character varying(320) NOT NULL,
    CONSTRAINT ck_erp_email_recipient_type CHECK (((recipient_type)::text = ANY ((ARRAY['TO'::character varying, 'CC'::character varying])::text[])))
);


--
-- Name: erp_email_recipients_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.erp_email_recipients ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.erp_email_recipients_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: erp_email_sender; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.erp_email_sender (
    id bigint NOT NULL,
    enabled boolean DEFAULT false NOT NULL,
    provider character varying(24) NOT NULL,
    sender_email character varying(320) NOT NULL,
    display_name character varying(120) NOT NULL,
    updated_by_user_id bigint NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    verified_at timestamp with time zone,
    verification_note character varying(500),
    CONSTRAINT ck_erp_email_sender_provider CHECK (((provider)::text = ANY ((ARRAY['MICROSOFT_APP'::character varying, 'SMTP'::character varying])::text[]))),
    CONSTRAINT ck_erp_email_sender_singleton CHECK ((id = 1))
);


--
-- Name: erp_email_sender_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.erp_email_sender ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.erp_email_sender_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: erp_email_submissions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.erp_email_submissions (
    id bigint NOT NULL,
    message_id bigint NOT NULL,
    attempt_number integer NOT NULL,
    sender_config_id bigint,
    sender_email character varying(320),
    sender_name character varying(120),
    provider character varying(24),
    status character varying(24) NOT NULL,
    error_summary character varying(1000),
    started_at timestamp with time zone NOT NULL,
    completed_at timestamp with time zone,
    CONSTRAINT ck_erp_email_submission_status CHECK (((status)::text = ANY ((ARRAY['SENDING'::character varying, 'SUBMITTED'::character varying, 'FAILED'::character varying, 'UNKNOWN'::character varying])::text[])))
);


--
-- Name: erp_email_submissions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.erp_email_submissions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.erp_email_submissions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: factory_dispatch_line_batches; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.factory_dispatch_line_batches (
    id bigint NOT NULL,
    dispatch_line_id bigint NOT NULL,
    ready_dispatch_allocation_id bigint,
    batch_number character varying(128) NOT NULL,
    mfg_date date NOT NULL,
    exp_date date NOT NULL,
    qty bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_factory_dispatch_batches_dates CHECK ((exp_date > mfg_date)),
    CONSTRAINT ck_factory_dispatch_batches_number CHECK ((length(btrim((batch_number)::text)) > 0)),
    CONSTRAINT ck_factory_dispatch_batches_qty_positive CHECK ((qty > 0))
);


--
-- Name: factory_dispatch_line_batches_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.factory_dispatch_line_batches ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.factory_dispatch_line_batches_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: factory_dispatch_submissions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.factory_dispatch_submissions (
    id bigint NOT NULL,
    purchase_order_id bigint NOT NULL,
    dispatch_id bigint NOT NULL,
    actor_id bigint NOT NULL,
    request_key character varying(80) NOT NULL,
    payload_sha256 character varying(64) NOT NULL,
    remarks text,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_factory_dispatch_request_key CHECK (((length((request_key)::text) >= 16) AND (length((request_key)::text) <= 80)))
);


--
-- Name: factory_dispatch_submissions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.factory_dispatch_submissions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.factory_dispatch_submissions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: factory_internal_sends; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.factory_internal_sends (
    id bigint NOT NULL,
    purchase_order_id bigint NOT NULL,
    document_id bigint NOT NULL,
    actor_id bigint NOT NULL,
    request_key character varying(80) NOT NULL,
    payload_sha256 character varying(64) NOT NULL,
    created_at timestamp with time zone NOT NULL
);


--
-- Name: factory_internal_sends_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.factory_internal_sends ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.factory_internal_sends_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: factory_order_actions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.factory_order_actions (
    id bigint NOT NULL,
    factory_order_request_id bigint NOT NULL,
    document_version bigint NOT NULL,
    action character varying(24) NOT NULL,
    previous_status character varying(24) NOT NULL,
    current_status character varying(24) NOT NULL,
    remarks text,
    actor_id bigint,
    request_key character varying(80) NOT NULL,
    payload_sha256 character varying(64) NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_factory_order_action_kind CHECK (((action)::text = ANY ((ARRAY['ACCEPT'::character varying, 'REJECT'::character varying, 'SEND_FOR_EDIT'::character varying, 'INTERNAL_ISSUE'::character varying])::text[]))),
    CONSTRAINT ck_factory_order_action_reason CHECK ((((action)::text <> ALL ((ARRAY['REJECT'::character varying, 'SEND_FOR_EDIT'::character varying])::text[])) OR (length(btrim(COALESCE(remarks, ''::text))) > 0))),
    CONSTRAINT ck_factory_order_action_version CHECK ((document_version >= 1))
);


--
-- Name: factory_order_actions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.factory_order_actions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.factory_order_actions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: factory_order_requests; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.factory_order_requests (
    id bigint NOT NULL,
    purchase_order_id bigint NOT NULL,
    document_version bigint NOT NULL,
    review_status character varying(24) DEFAULT 'NEW'::character varying NOT NULL,
    requires_dispatch boolean DEFAULT true NOT NULL,
    updated_by bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_factory_order_request_review CHECK (((review_status)::text = ANY ((ARRAY['NEW'::character varying, 'ACCEPTED'::character varying, 'REJECTED'::character varying, 'EDIT_REQUESTED'::character varying, 'RECONFIRMATION'::character varying])::text[]))),
    CONSTRAINT ck_factory_order_request_version CHECK ((document_version >= 1))
);


--
-- Name: factory_order_requests_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.factory_order_requests ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.factory_order_requests_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: factory_purchase_order_documents; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.factory_purchase_order_documents (
    id bigint NOT NULL,
    purchase_order_id bigint NOT NULL,
    request_id bigint NOT NULL,
    document_version bigint NOT NULL,
    source_sha256 character varying(64) NOT NULL,
    pdf_sha256 character varying(64) NOT NULL,
    filename character varying(255) NOT NULL,
    pdf_content bytea NOT NULL,
    generation_reason character varying(40) NOT NULL,
    generated_by bigint,
    generated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_factory_document_content_present CHECK ((octet_length(pdf_content) > 0)),
    CONSTRAINT ck_factory_document_version_positive CHECK ((document_version >= 1))
);


--
-- Name: factory_purchase_order_documents_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.factory_purchase_order_documents ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.factory_purchase_order_documents_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: factory_quantity_decisions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.factory_quantity_decisions (
    id bigint NOT NULL,
    proposal_id bigint NOT NULL,
    actor_id bigint NOT NULL,
    decision character varying(24) NOT NULL,
    remarks text,
    confirmation_event_id bigint,
    request_key character varying(80) NOT NULL,
    payload_sha256 character varying(64) NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_factory_quantity_decision_event CHECK (((((decision)::text = 'APPROVE'::text) AND (confirmation_event_id IS NOT NULL)) OR (((decision)::text <> 'APPROVE'::text) AND (confirmation_event_id IS NULL)))),
    CONSTRAINT ck_factory_quantity_decision_kind CHECK (((decision)::text = ANY ((ARRAY['APPROVE'::character varying, 'REJECT'::character varying, 'REQUEST_CHANGES'::character varying])::text[]))),
    CONSTRAINT ck_factory_quantity_decision_reason CHECK ((((decision)::text = 'APPROVE'::text) OR (length(btrim(COALESCE(remarks, ''::text))) > 0)))
);


--
-- Name: factory_quantity_decisions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.factory_quantity_decisions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.factory_quantity_decisions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: factory_quantity_proposal_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.factory_quantity_proposal_lines (
    id bigint NOT NULL,
    proposal_id bigint NOT NULL,
    purchase_order_id bigint NOT NULL,
    purchase_order_line_id bigint NOT NULL,
    active_ordered_qty bigint NOT NULL,
    proposed_qty bigint NOT NULL,
    proposed_eta date,
    proposed_remarks text,
    previous_confirmed_qty bigint NOT NULL,
    previous_response_recorded boolean NOT NULL,
    previous_response_updated_at timestamp with time zone,
    is_current boolean DEFAULT true NOT NULL,
    CONSTRAINT ck_factory_quantity_proposal_line_deviation CHECK ((proposed_qty <> active_ordered_qty)),
    CONSTRAINT ck_factory_quantity_proposal_line_eta CHECK (((proposed_qty = 0) OR (proposed_eta IS NOT NULL))),
    CONSTRAINT ck_factory_quantity_proposal_line_qty CHECK (((active_ordered_qty > 0) AND (proposed_qty >= 0) AND (previous_confirmed_qty >= 0)))
);


--
-- Name: factory_quantity_proposal_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.factory_quantity_proposal_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.factory_quantity_proposal_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: factory_quantity_proposals; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.factory_quantity_proposals (
    id bigint NOT NULL,
    purchase_order_id bigint NOT NULL,
    factory_order_request_id bigint NOT NULL,
    document_version bigint NOT NULL,
    status character varying(24) DEFAULT 'PENDING'::character varying NOT NULL,
    submitted_by bigint NOT NULL,
    request_key character varying(80) NOT NULL,
    payload_sha256 character varying(64) NOT NULL,
    remarks text,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_factory_quantity_proposal_status CHECK (((status)::text = ANY ((ARRAY['PENDING'::character varying, 'APPROVED'::character varying, 'REJECTED'::character varying, 'CHANGES_REQUESTED'::character varying, 'SUPERSEDED'::character varying])::text[]))),
    CONSTRAINT ck_factory_quantity_proposal_version CHECK ((document_version >= 1))
);


--
-- Name: factory_quantity_proposals_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.factory_quantity_proposals ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.factory_quantity_proposals_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: factory_response_draft_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.factory_response_draft_lines (
    id bigint NOT NULL,
    user_id bigint NOT NULL,
    purchase_order_line_id bigint NOT NULL,
    draft_qty bigint,
    eta date,
    remarks text,
    expected_ordered_qty bigint NOT NULL,
    expected_confirmed_qty bigint NOT NULL,
    expected_response_recorded boolean NOT NULL,
    expected_response_updated_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_factory_draft_expected_nonnegative CHECK (((expected_ordered_qty >= 0) AND (expected_confirmed_qty >= 0))),
    CONSTRAINT ck_factory_draft_qty_nonnegative CHECK (((draft_qty IS NULL) OR (draft_qty >= 0)))
);


--
-- Name: factory_response_draft_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.factory_response_draft_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.factory_response_draft_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: factory_supplier_access; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.factory_supplier_access (
    id bigint NOT NULL,
    user_id bigint NOT NULL,
    supplier_id bigint NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_by bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL
);


--
-- Name: factory_supplier_access_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.factory_supplier_access ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.factory_supplier_access_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: hospital_item_codes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.hospital_item_codes (
    id bigint NOT NULL,
    hospital_id bigint NOT NULL,
    item_id bigint NOT NULL,
    hospital_code character varying(255) NOT NULL,
    created_by_user_id bigint,
    updated_by_user_id bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL
);


--
-- Name: hospital_item_codes_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.hospital_item_codes ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.hospital_item_codes_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: hospitals; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.hospitals (
    id bigint NOT NULL,
    name character varying(300) NOT NULL,
    name_key character varying(300) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_by_user_id bigint,
    updated_by_user_id bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL
);


--
-- Name: hospitals_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.hospitals ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.hospitals_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: inbound_receipt_batches; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.inbound_receipt_batches (
    id bigint NOT NULL,
    inbound_receipt_line_id bigint NOT NULL,
    batch character varying(128) NOT NULL,
    quantity bigint NOT NULL,
    mfg_date date NOT NULL,
    exp_date date NOT NULL,
    warehouse_receipt_id bigint,
    inventory_receipt_id bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_inbound_receipt_batches_dates CHECK ((exp_date > mfg_date)),
    CONSTRAINT ck_inbound_receipt_batches_qty_positive CHECK ((quantity > 0))
);


--
-- Name: inbound_receipt_batches_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.inbound_receipt_batches ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.inbound_receipt_batches_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: inbound_receipt_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.inbound_receipt_lines (
    id bigint NOT NULL,
    inbound_receipt_id bigint NOT NULL,
    item_id bigint NOT NULL,
    shipment_line_id bigint,
    received_qty bigint NOT NULL,
    good_qty bigint NOT NULL,
    damage_qty bigint DEFAULT '0'::bigint NOT NULL,
    damage_remarks text,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    warehouse_receipt_id bigint,
    missing_qty bigint DEFAULT 0 NOT NULL,
    purchase_order_line_id bigint,
    CONSTRAINT ck_inbound_receipt_lines_accounting CHECK ((received_qty = ((good_qty + damage_qty) + missing_qty))),
    CONSTRAINT ck_inbound_receipt_lines_damage_nonnegative CHECK ((damage_qty >= 0)),
    CONSTRAINT ck_inbound_receipt_lines_good_nonnegative CHECK ((good_qty >= 0)),
    CONSTRAINT ck_inbound_receipt_lines_missing_nonnegative CHECK ((missing_qty >= 0)),
    CONSTRAINT ck_inbound_receipt_lines_received_positive CHECK ((received_qty > 0))
);


--
-- Name: inbound_receipt_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.inbound_receipt_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.inbound_receipt_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: inbound_receipts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.inbound_receipts (
    id bigint NOT NULL,
    receipt_ref character varying(32) NOT NULL,
    source_type character varying(20) NOT NULL,
    purchase_order_id bigint,
    shipment_id bigint,
    dispatch_id bigint,
    status character varying(30) DEFAULT 'AWAITING_ALLOCATION'::character varying NOT NULL,
    created_by bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_inbound_receipts_source_type CHECK (((source_type)::text = ANY ((ARRAY['PURCHASE'::character varying, 'DIRECT'::character varying])::text[]))),
    CONSTRAINT ck_inbound_receipts_status CHECK (((status)::text = ANY ((ARRAY['AWAITING_ALLOCATION'::character varying, 'PARTIALLY_ALLOCATED'::character varying, 'ALLOCATED'::character varying])::text[])))
);


--
-- Name: inbound_receipts_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.inbound_receipts ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.inbound_receipts_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: inventory_receipt_locations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.inventory_receipt_locations (
    id bigint NOT NULL,
    receipt_id bigint NOT NULL,
    location_id bigint NOT NULL,
    quantity bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_inventory_receipt_locations_qty_nonnegative CHECK ((quantity >= 0))
);


--
-- Name: inventory_receipt_locations_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.inventory_receipt_locations ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.inventory_receipt_locations_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: inventory_receipts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.inventory_receipts (
    id bigint NOT NULL,
    inventory_ref character varying(32) NOT NULL,
    item_id bigint NOT NULL,
    batch character varying(128) NOT NULL,
    received_qty bigint NOT NULL,
    mfg_date date NOT NULL,
    exp_date date NOT NULL,
    created_by bigint,
    updated_by bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    purchase_order_id bigint,
    shipment_id bigint,
    dispatch_id bigint,
    warehouse_receipt_id bigint,
    sfda_status character varying(16) NOT NULL,
    stock_issue_status character varying(16) DEFAULT 'CLEAR'::character varying NOT NULL,
    stock_issue_reason text,
    purchase_order_line_id bigint,
    CONSTRAINT ck_inventory_receipts_dates CHECK ((exp_date > mfg_date)),
    CONSTRAINT ck_inventory_receipts_qty_positive CHECK (((received_qty)::numeric > (0)::numeric)),
    CONSTRAINT ck_inventory_receipts_sfda_status CHECK (((sfda_status)::text = ANY ((ARRAY['CLEARED'::character varying, 'PENDING'::character varying])::text[]))),
    CONSTRAINT ck_inventory_receipts_stock_issue_status CHECK (((stock_issue_status)::text = ANY ((ARRAY['CLEAR'::character varying, 'ACTIVE'::character varying, 'RESOLVED'::character varying])::text[])))
);


--
-- Name: inventory_receipts_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.inventory_receipts ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.inventory_receipts_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: inventory_stock_removals; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.inventory_stock_removals (
    id bigint NOT NULL,
    removal_ref character varying(32) NOT NULL,
    inventory_receipt_id bigint NOT NULL,
    quantity_removed bigint NOT NULL,
    reason text NOT NULL,
    removed_by bigint,
    removed_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_inventory_stock_removals_qty_positive CHECK ((quantity_removed > 0)),
    CONSTRAINT ck_inventory_stock_removals_reason_not_blank CHECK ((btrim(reason) <> ''::text))
);


--
-- Name: inventory_stock_removals_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.inventory_stock_removals ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.inventory_stock_removals_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: invoice_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.invoice_lines (
    id bigint NOT NULL,
    invoice_id bigint NOT NULL,
    operations_order_id bigint NOT NULL,
    operations_order_line_id bigint NOT NULL,
    item_id bigint NOT NULL,
    purchase_order_id bigint,
    purchase_order_line_id bigint,
    invoice_qty bigint NOT NULL,
    unit_price numeric(18,3) NOT NULL,
    line_value numeric(22,3) NOT NULL,
    tender_snapshot character varying(180),
    hospital_store_snapshot character varying(300),
    sales_rep_user_id bigint,
    sales_rep_name_snapshot character varying(200),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT ck_invoice_lines_qty_positive CHECK ((invoice_qty > 0)),
    CONSTRAINT ck_invoice_lines_unit_price_nonnegative CHECK ((unit_price >= (0)::numeric)),
    CONSTRAINT ck_invoice_lines_value_nonnegative CHECK ((line_value >= (0)::numeric))
);


--
-- Name: invoice_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.invoice_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.invoice_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: invoices; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.invoices (
    id bigint NOT NULL,
    invoice_number character varying(160) NOT NULL,
    invoice_number_norm character varying(160) NOT NULL,
    receipt boolean DEFAULT false NOT NULL,
    asn_number character varying(160),
    gr_number character varying(160),
    sus_number character varying(160),
    paid boolean DEFAULT false NOT NULL,
    remarks text,
    status character varying(16) DEFAULT 'ACTIVE'::character varying NOT NULL,
    created_by_user_id bigint,
    updated_by_user_id bigint,
    cancelled_by_user_id bigint,
    cancel_reason text,
    cancelled_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    payment_date date,
    CONSTRAINT ck_invoices_number_norm CHECK (((invoice_number_norm)::text = upper(btrim((invoice_number)::text)))),
    CONSTRAINT ck_invoices_status CHECK (((status)::text = ANY ((ARRAY['ACTIVE'::character varying, 'CANCELLED'::character varying])::text[])))
);


--
-- Name: invoices_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.invoices ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.invoices_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: item_types; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.item_types (
    id bigint NOT NULL,
    code character varying(32) NOT NULL,
    name character varying(120) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_by bigint,
    updated_by bigint,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: item_types_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.item_types ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.item_types_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: items; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.items (
    id bigint NOT NULL,
    item_ref character varying(32) NOT NULL,
    item_code character varying(100) NOT NULL,
    nupco_code character varying(64) NOT NULL,
    item_name character varying(300) NOT NULL,
    manufacturer character varying(300) NOT NULL,
    email character varying(255),
    is_active boolean DEFAULT true NOT NULL,
    created_by bigint,
    updated_by bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    item_type character varying(32) NOT NULL,
    product_image_path character varying(500),
    supplier_id bigint NOT NULL,
    item_type_id bigint NOT NULL,
    CONSTRAINT ck_items_nupco_digits CHECK (((nupco_code)::text ~ '^[0-9]+$'::text))
);


--
-- Name: items_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.items ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.items_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: local_factory_receipt_submissions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.local_factory_receipt_submissions (
    id bigint NOT NULL,
    purchase_order_id bigint NOT NULL,
    inbound_receipt_id bigint NOT NULL,
    actor_id bigint NOT NULL,
    request_key character varying(80) NOT NULL,
    payload_sha256 character varying(64) NOT NULL,
    created_at timestamp with time zone NOT NULL
);


--
-- Name: local_factory_receipt_submissions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.local_factory_receipt_submissions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.local_factory_receipt_submissions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: locations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.locations (
    id bigint NOT NULL,
    location_ref character varying(32) NOT NULL,
    main_location character varying(200) NOT NULL,
    rack character varying(120),
    is_active boolean DEFAULT true NOT NULL,
    created_by bigint,
    updated_by bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    level character varying(80),
    warehouse_id bigint,
    location_kind character varying(20) DEFAULT 'PHYSICAL'::character varying NOT NULL,
    is_system boolean DEFAULT false NOT NULL,
    aisle_name character varying(200),
    aisle_key character varying(180),
    aisle_purpose character varying(48),
    allocation_eligible boolean DEFAULT false NOT NULL,
    CONSTRAINT ck_locations_aisle_eligibility CHECK ((((location_kind)::text <> 'AISLE'::text) OR ((NOT allocation_eligible) OR is_active))),
    CONSTRAINT ck_locations_aisle_shape CHECK ((((location_kind)::text <> 'AISLE'::text) OR ((warehouse_id IS NOT NULL) AND (rack IS NULL) AND (level IS NULL) AND (aisle_name IS NOT NULL) AND (aisle_key IS NOT NULL) AND (is_system IS TRUE)))),
    CONSTRAINT ck_locations_holding_shape CHECK ((((location_kind)::text <> 'WAREHOUSE_HOLDING'::text) OR ((warehouse_id IS NOT NULL) AND (rack IS NULL) AND (level IS NULL) AND (aisle_name IS NULL) AND (aisle_key IS NULL) AND (is_system IS TRUE) AND (allocation_eligible IS FALSE)))),
    CONSTRAINT ck_locations_level_not_blank CHECK (((level IS NULL) OR (btrim((level)::text) <> ''::text))),
    CONSTRAINT ck_locations_location_kind CHECK (((location_kind)::text = ANY ((ARRAY['PHYSICAL'::character varying, 'UNALLOCATED'::character varying, 'AISLE'::character varying, 'WAREHOUSE_HOLDING'::character varying])::text[]))),
    CONSTRAINT ck_locations_main_location_not_blank CHECK ((btrim((main_location)::text) <> ''::text)),
    CONSTRAINT ck_locations_rack_not_blank CHECK ((btrim((rack)::text) <> ''::text)),
    CONSTRAINT ck_locations_unallocated_shape CHECK ((((location_kind)::text <> 'UNALLOCATED'::text) OR ((rack IS NULL) AND (level IS NULL) AND (is_system IS TRUE))))
);


--
-- Name: locations_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.locations ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.locations_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: minimum_stock_import_rows; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.minimum_stock_import_rows (
    id bigint NOT NULL,
    import_id bigint NOT NULL,
    row_number bigint NOT NULL,
    item_id bigint,
    item_code character varying(160) NOT NULL,
    nupco_code character varying(160) NOT NULL,
    item_name character varying(300) NOT NULL,
    old_quantity bigint,
    new_quantity bigint,
    expected_version bigint NOT NULL,
    result character varying(16) NOT NULL,
    remarks text NOT NULL,
    CONSTRAINT ck_minimum_stock_import_result CHECK (((result)::text = ANY ((ARRAY['Changed'::character varying, 'Unchanged'::character varying, 'Invalid'::character varying, 'Conflict'::character varying])::text[])))
);


--
-- Name: minimum_stock_import_rows_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.minimum_stock_import_rows ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.minimum_stock_import_rows_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: minimum_stock_imports; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.minimum_stock_imports (
    id bigint NOT NULL,
    actor_id bigint NOT NULL,
    status character varying(16) NOT NULL,
    counts jsonb NOT NULL,
    created_at timestamp with time zone NOT NULL,
    applied_at timestamp with time zone,
    CONSTRAINT ck_minimum_stock_import_status CHECK (((status)::text = ANY ((ARRAY['PREVIEW'::character varying, 'APPLIED'::character varying])::text[])))
);


--
-- Name: minimum_stock_imports_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.minimum_stock_imports ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.minimum_stock_imports_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: minimum_stock_levels; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.minimum_stock_levels (
    item_id bigint NOT NULL,
    quantity bigint,
    version bigint NOT NULL,
    updated_by bigint NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_minimum_stock_quantity CHECK (((quantity IS NULL) OR (quantity >= 0))),
    CONSTRAINT ck_minimum_stock_version CHECK ((version >= 1))
);


--
-- Name: navigation_main_module_overrides; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.navigation_main_module_overrides (
    id bigint NOT NULL,
    module_key character varying(100) NOT NULL,
    display_name_override character varying(90),
    updated_by_user_id bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    sort_order_override integer
);


--
-- Name: navigation_main_module_overrides_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.navigation_main_module_overrides ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.navigation_main_module_overrides_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: navigation_submodule_overrides; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.navigation_submodule_overrides (
    id bigint NOT NULL,
    submodule_key character varying(180) NOT NULL,
    display_name_override character varying(90),
    parent_module_key_override character varying(100),
    updated_by_user_id bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    sort_order_override integer
);


--
-- Name: navigation_submodule_overrides_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.navigation_submodule_overrides ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.navigation_submodule_overrides_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: notification_email_deliveries; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.notification_email_deliveries (
    id bigint NOT NULL,
    notification_id bigint,
    recipient_user_id bigint NOT NULL,
    actor_user_id bigint,
    sender_connection_id bigint,
    event_code character varying(64) NOT NULL,
    status character varying(24) DEFAULT 'PENDING'::character varying NOT NULL,
    attempt_count integer DEFAULT 0 NOT NULL,
    next_attempt_at timestamp with time zone,
    last_attempt_at timestamp with time zone,
    sent_at timestamp with time zone,
    subject character varying(255) NOT NULL,
    text_body text NOT NULL,
    html_body text NOT NULL,
    deep_link_url character varying(1000),
    last_error_code character varying(80),
    last_error_summary character varying(1000),
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    event_key character varying(180) NOT NULL,
    delivery_offer_id bigint,
    sales_order_request_id bigint,
    delivery_request_id bigint,
    CONSTRAINT ck_notification_email_deliveries_status CHECK (((status)::text = ANY ((ARRAY['PENDING'::character varying, 'SENDING'::character varying, 'SENT'::character varying, 'FAILED_RETRYABLE'::character varying, 'FAILED_PERMANENT'::character varying, 'NO_EMAIL'::character varying])::text[])))
);


--
-- Name: notification_email_deliveries_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.notification_email_deliveries ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.notification_email_deliveries_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: notifications; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.notifications (
    id bigint NOT NULL,
    recipient_user_id bigint NOT NULL,
    notification_type character varying(40) NOT NULL,
    title character varying(160) NOT NULL,
    message text NOT NULL,
    source_type character varying(40) NOT NULL,
    source_id bigint,
    target_action character varying(64) NOT NULL,
    task_id bigint,
    task_message_id bigint,
    event_key character varying(180) NOT NULL,
    is_read boolean DEFAULT false NOT NULL,
    read_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    category character varying(40) DEFAULT 'SYSTEM'::character varying NOT NULL,
    presentation_type character varying(24) DEFAULT 'ACTIVITY'::character varying NOT NULL,
    reference character varying(64),
    delivery_offer_id bigint,
    sales_order_request_id bigint,
    CONSTRAINT ck_notifications_category CHECK (((category)::text = ANY ((ARRAY['TASK'::character varying, 'PROCUREMENT'::character varying, 'SHIPMENT'::character varying, 'WAREHOUSE'::character varying, 'INVENTORY'::character varying, 'DELIVERY_REQUEST'::character varying, 'OPERATIONS'::character varying, 'BOOKING'::character varying, 'TRANSFER'::character varying, 'SYSTEM'::character varying])::text[]))),
    CONSTRAINT ck_notifications_presentation_type CHECK (((presentation_type)::text = ANY ((ARRAY['ACTIVITY'::character varying, 'ACTION_REQUIRED'::character varying, 'WARNING'::character varying, 'COMPLETED'::character varying])::text[]))),
    CONSTRAINT ck_notifications_source_type CHECK (((source_type)::text = ANY ((ARRAY['FACTORY_QUANTITY_PROPOSAL'::character varying, 'TASK'::character varying, 'DELIVERY_REQUEST'::character varying, 'SHIPMENT'::character varying, 'PURCHASE_ORDER'::character varying, 'OPERATIONS'::character varying, 'SYSTEM'::character varying, 'INVENTORY'::character varying, 'BOOKING'::character varying, 'TRANSFER'::character varying, 'WAREHOUSE_RECEIPT'::character varying, 'SALES_ORDER_REQUEST'::character varying])::text[]))),
    CONSTRAINT ck_notifications_type CHECK (((notification_type)::text = ANY ((ARRAY['TASK_ASSIGNMENT'::character varying, 'TASK_REPLY'::character varying, 'TASK_STATUS'::character varying, 'DELIVERY_REQUEST'::character varying, 'WAREHOUSE_RECEIVING'::character varying, 'PROCUREMENT_ACTION'::character varying, 'OPERATIONS_ACTION'::character varying, 'SYSTEM'::character varying])::text[])))
);


--
-- Name: notifications_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.notifications ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.notifications_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: operations_batch_allocation_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations_batch_allocation_lines (
    id bigint NOT NULL,
    allocation_id bigint NOT NULL,
    inventory_receipt_id bigint NOT NULL,
    inventory_allocation_id bigint NOT NULL,
    location_id bigint NOT NULL,
    allocated_qty bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_operations_batch_allocation_lines_qty_positive CHECK ((allocated_qty > 0))
);


--
-- Name: operations_batch_allocation_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.operations_batch_allocation_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.operations_batch_allocation_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: operations_batch_allocations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations_batch_allocations (
    id bigint NOT NULL,
    allocation_ref character varying(32) NOT NULL,
    operations_booking_id bigint NOT NULL,
    operations_entry_id bigint NOT NULL,
    item_id bigint NOT NULL,
    allocated_qty bigint NOT NULL,
    status character varying(16) DEFAULT 'ACTIVE'::character varying NOT NULL,
    created_by bigint,
    created_at timestamp with time zone NOT NULL,
    released_by bigint,
    released_at timestamp with time zone,
    release_reason text,
    consumed_transfer_out_id bigint,
    CONSTRAINT ck_operations_batch_allocations_qty_positive CHECK ((allocated_qty > 0)),
    CONSTRAINT ck_operations_batch_allocations_status CHECK (((status)::text = ANY ((ARRAY['ACTIVE'::character varying, 'RELEASED'::character varying, 'CONSUMED'::character varying])::text[])))
);


--
-- Name: operations_batch_allocations_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.operations_batch_allocations ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.operations_batch_allocations_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: operations_booking_headers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations_booking_headers (
    id bigint NOT NULL,
    booking_ref character varying(32) NOT NULL,
    operations_order_id bigint NOT NULL,
    remarks text NOT NULL,
    created_by bigint,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    source_delivery_request_id bigint
);


--
-- Name: operations_booking_headers_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.operations_booking_headers ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.operations_booking_headers_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: operations_bookings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations_bookings (
    id bigint NOT NULL,
    booking_ref character varying(32) NOT NULL,
    operations_entry_id bigint NOT NULL,
    item_id bigint NOT NULL,
    booked_qty bigint NOT NULL,
    remarks text NOT NULL,
    status character varying(32) DEFAULT 'AWAITING_DELIVERY'::character varying NOT NULL,
    transfer_out_id bigint,
    created_by bigint,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    cancelled_by bigint,
    cancelled_at timestamp with time zone,
    cancellation_reason text,
    delivered_by bigint,
    delivered_at timestamp with time zone,
    delivery_date date,
    booking_header_id bigint NOT NULL,
    fulfillment_mode character varying(16) DEFAULT 'NORMAL'::character varying NOT NULL,
    replacement_item_id bigint,
    source_delivery_request_line_id bigint,
    actual_fulfillment_qty bigint NOT NULL,
    replacement_group_id bigint,
    fulfillment_owner_booking_id bigint,
    CONSTRAINT ck_operations_booking_owner_not_self CHECK (((fulfillment_owner_booking_id IS NULL) OR (fulfillment_owner_booking_id <> id))),
    CONSTRAINT ck_operations_bookings_actual_fulfillment_qty_positive CHECK ((((fulfillment_owner_booking_id IS NULL) AND (actual_fulfillment_qty > 0)) OR ((fulfillment_owner_booking_id IS NOT NULL) AND (actual_fulfillment_qty = 0) AND ((fulfillment_mode)::text = 'REPLACEMENT'::text) AND (transfer_out_id IS NULL)))),
    CONSTRAINT ck_operations_bookings_fulfillment_mode CHECK (((fulfillment_mode)::text = ANY ((ARRAY['NORMAL'::character varying, 'REPLACEMENT'::character varying])::text[]))),
    CONSTRAINT ck_operations_bookings_qty_positive CHECK ((booked_qty > 0)),
    CONSTRAINT ck_operations_bookings_replacement_identity CHECK (((((fulfillment_mode)::text = 'NORMAL'::text) AND (replacement_item_id IS NULL)) OR ((fulfillment_mode)::text = 'REPLACEMENT'::text))),
    CONSTRAINT ck_operations_bookings_status CHECK (((status)::text = ANY ((ARRAY['AWAITING_DELIVERY'::character varying, 'DELIVERED'::character varying, 'CANCELLED'::character varying])::text[])))
);


--
-- Name: operations_bookings_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.operations_bookings ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.operations_bookings_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: operations_historical_openings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations_historical_openings (
    id bigint NOT NULL,
    operations_line_id bigint NOT NULL,
    original_po_qty bigint NOT NULL,
    imported_remaining_qty bigint NOT NULL,
    historical_invoiced_qty bigint NOT NULL,
    import_batch_id bigint NOT NULL,
    import_row_id bigint NOT NULL,
    created_by bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_by bigint,
    updated_at timestamp with time zone,
    version integer NOT NULL,
    CONSTRAINT ck_ops_opening_derived CHECK ((historical_invoiced_qty = (original_po_qty - imported_remaining_qty))),
    CONSTRAINT ck_ops_opening_po_qty CHECK (((original_po_qty >= 0) AND (original_po_qty <= 2147483647))),
    CONSTRAINT ck_ops_opening_remaining CHECK (((imported_remaining_qty >= '-2147483647'::integer) AND (imported_remaining_qty <= original_po_qty))),
    CONSTRAINT ck_ops_opening_version CHECK ((version > 0))
);


--
-- Name: operations_historical_openings_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.operations_historical_openings ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.operations_historical_openings_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: operations_import_file_chunks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations_import_file_chunks (
    id bigint NOT NULL,
    batch_id bigint NOT NULL,
    ordinal integer NOT NULL,
    content bytea NOT NULL,
    CONSTRAINT ck_ops_import_file_chunk_size CHECK (((ordinal >= 0) AND ((octet_length(content) >= 1) AND (octet_length(content) <= 262144))))
);


--
-- Name: operations_import_file_chunks_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.operations_import_file_chunks ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.operations_import_file_chunks_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: operations_import_workers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations_import_workers (
    id bigint NOT NULL,
    instance character varying(64) NOT NULL,
    started_at timestamp with time zone NOT NULL,
    last_seen_at timestamp with time zone NOT NULL,
    current_batch_id bigint,
    lease_token character varying(64),
    phase character varying(48),
    processed_rows integer NOT NULL,
    total_rows integer,
    code_revision character varying(32) NOT NULL
);


--
-- Name: operations_import_workers_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.operations_import_workers ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.operations_import_workers_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: operations_opening_corrections; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations_opening_corrections (
    id bigint NOT NULL,
    opening_id bigint NOT NULL,
    version integer NOT NULL,
    old_remaining_qty bigint NOT NULL,
    new_remaining_qty bigint NOT NULL,
    old_historical_qty bigint NOT NULL,
    new_historical_qty bigint NOT NULL,
    reason text NOT NULL,
    created_by bigint NOT NULL,
    created_at timestamp with time zone NOT NULL
);


--
-- Name: operations_opening_corrections_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.operations_opening_corrections ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.operations_opening_corrections_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: operations_opening_import_batches; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations_opening_import_batches (
    id bigint NOT NULL,
    reference character varying(40) NOT NULL,
    file_name character varying(240) NOT NULL,
    file_sha256 character varying(64) NOT NULL,
    state character varying(16) NOT NULL,
    existing_invoice_mode character varying(24) NOT NULL,
    acknowledge_commitments boolean NOT NULL,
    reconciliation_reason text,
    created_by bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    committed_by bigint,
    committed_at timestamp with time zone,
    summary jsonb NOT NULL,
    version integer NOT NULL,
    request_key character varying(64),
    source_kind character varying(16) DEFAULT 'XLSX'::character varying NOT NULL,
    input_bytes bigint DEFAULT '0'::bigint NOT NULL,
    job_operation character varying(16),
    job_actor_id bigint,
    queued_at timestamp with time zone,
    started_at timestamp with time zone,
    completed_at timestamp with time zone,
    updated_at timestamp with time zone,
    lease_until timestamp with time zone,
    lease_token character varying(64),
    attempt integer DEFAULT 0 NOT NULL,
    processed_rows integer DEFAULT 0 NOT NULL,
    total_rows integer,
    error_code character varying(48),
    error_summary text,
    timings jsonb DEFAULT '{}'::jsonb NOT NULL,
    single_attempt boolean DEFAULT false NOT NULL,
    dismissed_at timestamp with time zone,
    dismissed_by bigint,
    expires_at timestamp with time zone,
    cleaned_at timestamp with time zone,
    validation_cursor integer DEFAULT 0 NOT NULL,
    source_digest character varying(64),
    validated_digest character varying(64),
    comparison_version integer DEFAULT 0 NOT NULL,
    compared_at timestamp with time zone,
    CONSTRAINT ck_ops_import_comparison_version CHECK ((comparison_version = ANY (ARRAY[0, 1]))),
    CONSTRAINT ck_ops_import_operation CHECK (((job_operation IS NULL) OR ((job_operation)::text = ANY ((ARRAY['VALIDATE'::character varying, 'REVALIDATE'::character varying, 'COMMIT'::character varying])::text[])))),
    CONSTRAINT ck_ops_opening_import_mode CHECK (((existing_invoice_mode)::text = ANY ((ARRAY['UNCLASSIFIED'::character varying, 'ALL_INCLUDED'::character varying, 'ALL_ADDITIONAL'::character varying])::text[]))),
    CONSTRAINT ck_ops_opening_import_state CHECK (((state)::text = ANY ((ARRAY['DRAFT'::character varying, 'QUEUED'::character varying, 'VALIDATING'::character varying, 'REVALIDATING'::character varying, 'VALID'::character varying, 'INVALID'::character varying, 'COMMIT_QUEUED'::character varying, 'COMMITTING'::character varying, 'COMMITTED'::character varying, 'FAILED'::character varying])::text[]))),
    CONSTRAINT ck_ops_request_cursor CHECK ((validation_cursor >= 0)),
    CONSTRAINT ck_ops_request_no_executor CHECK ((((source_kind)::text <> 'REQUEST_XLSX'::text) OR ((NOT single_attempt) AND (job_operation IS NULL) AND (lease_token IS NULL) AND (lease_until IS NULL))))
);


--
-- Name: operations_opening_import_batches_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.operations_opening_import_batches ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.operations_opening_import_batches_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: operations_opening_import_invoice_selections; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations_opening_import_invoice_selections (
    id bigint NOT NULL,
    stage_row_id bigint NOT NULL,
    invoice_line_id bigint NOT NULL,
    matched_qty bigint NOT NULL,
    created_by bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    reason text NOT NULL,
    CONSTRAINT ck_ops_opening_stage_match_qty CHECK ((matched_qty > 0))
);


--
-- Name: operations_opening_import_invoice_selections_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.operations_opening_import_invoice_selections ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.operations_opening_import_invoice_selections_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: operations_opening_import_rows; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations_opening_import_rows (
    id bigint NOT NULL,
    batch_id bigint NOT NULL,
    excel_row integer NOT NULL,
    po_number character varying(120),
    line_number character varying(80),
    nupco_code character varying(160),
    item_name character varying(500),
    item_id bigint,
    po_type_id bigint,
    supervisor_user_id bigint,
    salesman_user_id bigint,
    operations_line_id bigint,
    po_qty bigint,
    imported_remaining_qty bigint,
    historical_invoiced_qty bigint,
    existing_effective_qty bigint,
    projected_effective_qty bigint,
    current_remaining_qty bigint,
    projected_remaining_qty bigint,
    booked_qty bigint,
    on_hold_qty bigint,
    existing_invoice_mode character varying(24),
    acknowledge_commitments boolean,
    reconciliation_reason text,
    status character varying(24) NOT NULL,
    action character varying(24) NOT NULL,
    fingerprint character varying(64) NOT NULL,
    payload jsonb NOT NULL,
    errors jsonb NOT NULL,
    input_snapshot jsonb,
    operations_order_id bigint,
    expected_record_hash character varying(64),
    proposal_hash character varying(64)
);


--
-- Name: operations_opening_import_rows_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.operations_opening_import_rows ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.operations_opening_import_rows_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: operations_opening_invoice_matches; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations_opening_invoice_matches (
    id bigint NOT NULL,
    opening_id bigint NOT NULL,
    invoice_line_id bigint NOT NULL,
    matched_qty bigint NOT NULL,
    created_by bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    reason text NOT NULL,
    import_batch_id bigint,
    CONSTRAINT ck_ops_opening_match_qty CHECK ((matched_qty > 0))
);


--
-- Name: operations_opening_invoice_matches_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.operations_opening_invoice_matches ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.operations_opening_invoice_matches_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: operations_order_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations_order_lines (
    id bigint NOT NULL,
    operations_order_id bigint NOT NULL,
    line_number character varying(80) NOT NULL,
    item_code character varying(160),
    product_description character varying(500),
    item_type character varying(120),
    area character varying(180),
    type character varying(180),
    hospital character varying(300),
    schedule_date date,
    price_wo_vat numeric(18,3),
    price_w_vat numeric(18,3),
    quantity bigint,
    on_hold bigint,
    booked bigint,
    delivered bigint,
    remaining bigint,
    moh_code character varying(160),
    hospital_code character varying(160),
    hospital_internal_po character varying(180),
    tender character varying(180),
    update_date date,
    remarks text,
    supervisor character varying(200),
    med_rep character varying(200),
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    item_id bigint,
    vat_rate smallint,
    is_active boolean DEFAULT true NOT NULL,
    removed_at timestamp with time zone,
    removed_by bigint,
    removal_reason text,
    supervisor_user_id bigint,
    salesman_user_id bigint,
    po_type_id bigint,
    line_type character varying(16) DEFAULT 'NORMAL'::character varying NOT NULL,
    adjustment_value numeric(18,3),
    adjustment_description character varying(500),
    area_id bigint,
    delivery_location character varying(300),
    is_cancelled boolean DEFAULT false NOT NULL,
    CONSTRAINT ck_operations_lines_booked_nonnegative CHECK (((booked IS NULL) OR (booked >= 0))),
    CONSTRAINT ck_operations_lines_delivered_nonnegative CHECK (((delivered IS NULL) OR (delivered >= 0))),
    CONSTRAINT ck_operations_lines_line_type CHECK (((line_type)::text = ANY ((ARRAY['NORMAL'::character varying, 'PENALTY'::character varying])::text[]))),
    CONSTRAINT ck_operations_lines_on_hold_nonnegative CHECK (((on_hold IS NULL) OR (on_hold >= 0))),
    CONSTRAINT ck_operations_lines_penalty CHECK (((((line_type)::text = 'NORMAL'::text) AND (adjustment_value IS NULL) AND (adjustment_description IS NULL)) OR (((line_type)::text = 'PENALTY'::text) AND (quantity IS NOT NULL) AND (quantity = 0) AND (on_hold IS NOT NULL) AND (on_hold = 0) AND (booked IS NOT NULL) AND (booked = 0) AND (delivered IS NOT NULL) AND (delivered = 0) AND (remaining IS NOT NULL) AND (remaining = 0) AND (vat_rate IS NOT NULL) AND (vat_rate = 0) AND (price_wo_vat IS NOT NULL) AND (price_wo_vat = (0)::numeric) AND (price_w_vat IS NOT NULL) AND (price_w_vat = (0)::numeric) AND (adjustment_value IS NOT NULL) AND (adjustment_value < (0)::numeric) AND (adjustment_description IS NOT NULL) AND (length(btrim((adjustment_description)::text)) > 0)))),
    CONSTRAINT ck_operations_lines_price_w_finite CHECK (((price_w_vat IS NULL) OR ((price_w_vat >= '-999999999999999.999'::numeric) AND (price_w_vat <= 999999999999999.999)))),
    CONSTRAINT ck_operations_lines_price_wo_finite CHECK (((price_wo_vat IS NULL) OR ((price_wo_vat >= '-999999999999999.999'::numeric) AND (price_wo_vat <= 999999999999999.999)))),
    CONSTRAINT ck_operations_lines_quantity_nonnegative CHECK (((quantity IS NULL) OR (quantity >= 0))),
    CONSTRAINT ck_operations_lines_vat_rate CHECK (((vat_rate IS NULL) OR (vat_rate = ANY (ARRAY[0, 15]))))
);


--
-- Name: operations_order_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.operations_order_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.operations_order_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: operations_orders; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations_orders (
    id bigint NOT NULL,
    operations_ref character varying(32) NOT NULL,
    external_po_number character varying(120) NOT NULL,
    created_by bigint,
    updated_by bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    po_date date,
    is_closed boolean DEFAULT false NOT NULL,
    closed_version bigint DEFAULT '1'::bigint NOT NULL,
    CONSTRAINT ck_operations_order_closed_version CHECK ((closed_version > 0))
);


--
-- Name: operations_orders_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.operations_orders ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.operations_orders_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: operations_po_import_changes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations_po_import_changes (
    id bigint NOT NULL,
    batch_id bigint NOT NULL,
    stage_row_id bigint NOT NULL,
    operations_order_id bigint NOT NULL,
    operations_line_id bigint NOT NULL,
    field_name character varying(64) NOT NULL,
    column_label character varying(120) NOT NULL,
    value_type character varying(16) NOT NULL,
    change_type character varying(24) NOT NULL,
    old_value text,
    new_value text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    applied_by bigint,
    applied_at timestamp with time zone,
    CONSTRAINT ck_ops_po_import_change_value_type CHECK (((value_type)::text = ANY ((ARRAY['text'::character varying, 'integer'::character varying, 'decimal'::character varying, 'date'::character varying, 'reference'::character varying])::text[])))
);


--
-- Name: operations_po_import_changes_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.operations_po_import_changes ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.operations_po_import_changes_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: operations_sales_transfers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operations_sales_transfers (
    id bigint NOT NULL,
    operations_entry_id bigint NOT NULL,
    from_salesman_user_id bigint,
    to_salesman_user_id bigint NOT NULL,
    requested_by_user_id bigint,
    reason text,
    created_at timestamp with time zone NOT NULL
);


--
-- Name: operations_sales_transfers_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.operations_sales_transfers ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.operations_sales_transfers_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: password_reset_requests; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.password_reset_requests (
    id bigint NOT NULL,
    user_id bigint NOT NULL,
    status character varying(16) DEFAULT 'PENDING'::character varying NOT NULL,
    requested_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    completed_at timestamp with time zone,
    completed_by_user_id bigint,
    CONSTRAINT ck_password_reset_requests_status CHECK (((status)::text = ANY ((ARRAY['PENDING'::character varying, 'COMPLETED'::character varying, 'CANCELLED'::character varying, 'EXPIRED'::character varying])::text[])))
);


--
-- Name: password_reset_requests_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.password_reset_requests ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.password_reset_requests_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: po_types; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.po_types (
    id bigint NOT NULL,
    name character varying(120) NOT NULL,
    background_color character varying(7) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_by_user_id bigint,
    updated_by_user_id bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_po_types_hex_color CHECK (((background_color)::text ~ '^#[0-9A-F]{6}$'::text)),
    CONSTRAINT ck_po_types_name_trimmed CHECK ((((name)::text = btrim((name)::text)) AND (length((name)::text) > 0)))
);


--
-- Name: po_types_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.po_types ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.po_types_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_order_amendment_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_order_amendment_lines (
    id bigint NOT NULL,
    amendment_id bigint NOT NULL,
    purchase_order_line_id bigint NOT NULL,
    item_id bigint NOT NULL,
    ordered_qty bigint NOT NULL,
    CONSTRAINT ck_po_amendment_line_qty CHECK ((ordered_qty > 0))
);


--
-- Name: purchase_order_amendment_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.purchase_order_amendment_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.purchase_order_amendment_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_order_amendments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_order_amendments (
    id bigint NOT NULL,
    amendment_ref character varying(32) NOT NULL,
    purchase_order_id bigint NOT NULL,
    document_version bigint NOT NULL,
    request_key character varying(80) NOT NULL,
    payload_sha256 character varying(64) NOT NULL,
    reason text NOT NULL,
    status character varying(20) DEFAULT 'PREPARED'::character varying NOT NULL,
    created_by bigint,
    created_at timestamp with time zone NOT NULL,
    issued_by bigint,
    issued_at timestamp with time zone,
    CONSTRAINT ck_po_amendment_status CHECK (((status)::text = ANY ((ARRAY['PREPARED'::character varying, 'ISSUED'::character varying])::text[]))),
    CONSTRAINT ck_po_amendment_version CHECK ((document_version >= 2))
);


--
-- Name: purchase_order_amendments_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.purchase_order_amendments ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.purchase_order_amendments_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_order_cancellation_actions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_order_cancellation_actions (
    id bigint NOT NULL,
    action_ref character varying(32) NOT NULL,
    cancellation_request_id bigint,
    purchase_order_id bigint NOT NULL,
    action_type character varying(30) NOT NULL,
    approved_cancel_qty bigint DEFAULT '0'::bigint NOT NULL,
    remarks text NOT NULL,
    performed_by bigint,
    created_at timestamp with time zone NOT NULL,
    purchase_order_line_id bigint,
    CONSTRAINT ck_po_cancellation_actions_qty_nonnegative CHECK ((approved_cancel_qty >= 0)),
    CONSTRAINT ck_po_cancellation_actions_remarks_not_blank CHECK ((btrim(remarks) <> ''::text)),
    CONSTRAINT ck_po_cancellation_actions_type CHECK (((action_type)::text = ANY ((ARRAY['APPROVE_FULL'::character varying, 'APPROVE_PARTIAL'::character varying, 'CANNOT_CANCEL'::character varying, 'DIRECT_FULL'::character varying, 'DIRECT_PARTIAL'::character varying])::text[])))
);


--
-- Name: purchase_order_cancellation_actions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.purchase_order_cancellation_actions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.purchase_order_cancellation_actions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_order_cancellation_request_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_order_cancellation_request_lines (
    id bigint NOT NULL,
    cancellation_request_id bigint NOT NULL,
    purchase_order_line_id bigint NOT NULL,
    item_id bigint NOT NULL,
    requested_qty bigint NOT NULL,
    remarks text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_po_cancel_request_lines_qty_positive CHECK ((requested_qty > 0)),
    CONSTRAINT ck_po_cancel_request_lines_remarks_not_blank CHECK ((btrim(remarks) <> ''::text))
);


--
-- Name: purchase_order_cancellation_request_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.purchase_order_cancellation_request_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.purchase_order_cancellation_request_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_order_cancellation_requests; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_order_cancellation_requests (
    id bigint NOT NULL,
    request_ref character varying(32) NOT NULL,
    purchase_order_id bigint NOT NULL,
    requested_by bigint,
    cancellation_type character varying(20) NOT NULL,
    requested_qty bigint NOT NULL,
    remarks text NOT NULL,
    status character varying(30) DEFAULT 'PENDING'::character varying NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    purchase_order_line_id bigint,
    request_key character varying(80),
    payload_sha256 character varying(64),
    CONSTRAINT ck_po_cancellation_requests_qty_positive CHECK ((requested_qty > 0)),
    CONSTRAINT ck_po_cancellation_requests_remarks_not_blank CHECK ((btrim(remarks) <> ''::text)),
    CONSTRAINT ck_po_cancellation_requests_retry_pair CHECK ((((request_key IS NULL) AND (payload_sha256 IS NULL)) OR ((request_key IS NOT NULL) AND (payload_sha256 IS NOT NULL)))),
    CONSTRAINT ck_po_cancellation_requests_status CHECK (((status)::text = ANY ((ARRAY['PENDING'::character varying, 'APPROVED'::character varying, 'PARTIALLY_APPROVED'::character varying, 'CANNOT_CANCEL'::character varying])::text[]))),
    CONSTRAINT ck_po_cancellation_requests_type CHECK (((cancellation_type)::text = ANY ((ARRAY['FULL'::character varying, 'PARTIAL'::character varying])::text[])))
);


--
-- Name: purchase_order_cancellation_requests_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.purchase_order_cancellation_requests ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.purchase_order_cancellation_requests_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_order_correction_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_order_correction_lines (
    id bigint NOT NULL,
    purchase_order_id bigint NOT NULL,
    correction_id bigint NOT NULL,
    purchase_order_line_id bigint NOT NULL,
    item_id bigint NOT NULL,
    action character varying(12) NOT NULL,
    previous_active_qty bigint NOT NULL,
    active_qty bigint NOT NULL,
    cancellation_action_id bigint,
    CONSTRAINT ck_po_correction_line_action CHECK (((action)::text = ANY ((ARRAY['ADD'::character varying, 'UPDATE'::character varying, 'REMOVE'::character varying])::text[]))),
    CONSTRAINT ck_po_correction_line_change CHECK (((((action)::text = 'ADD'::text) AND (previous_active_qty = 0) AND (active_qty > 0) AND (cancellation_action_id IS NULL)) OR (((action)::text = 'UPDATE'::text) AND (previous_active_qty > 0) AND (active_qty > 0) AND (cancellation_action_id IS NULL)) OR (((action)::text = 'REMOVE'::text) AND (previous_active_qty > 0) AND (active_qty = 0) AND (cancellation_action_id IS NOT NULL)))),
    CONSTRAINT ck_po_correction_line_qty CHECK (((previous_active_qty >= 0) AND (active_qty >= 0)))
);


--
-- Name: purchase_order_correction_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.purchase_order_correction_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.purchase_order_correction_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_order_corrections; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_order_corrections (
    id bigint NOT NULL,
    purchase_order_id bigint NOT NULL,
    factory_order_request_id bigint NOT NULL,
    actor_id bigint NOT NULL,
    request_key character varying(80) NOT NULL,
    payload_sha256 character varying(64) NOT NULL,
    action character varying(12) NOT NULL,
    previous_document_version bigint NOT NULL,
    document_version bigint NOT NULL,
    previous_planned_etd date,
    planned_etd date,
    previous_remarks text,
    remarks text,
    correction_reason text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_po_correction_action CHECK (((action)::text = ANY ((ARRAY['DRAFT'::character varying, 'RESUBMIT'::character varying])::text[]))),
    CONSTRAINT ck_po_correction_reason CHECK ((btrim(correction_reason) <> ''::text)),
    CONSTRAINT ck_po_correction_version CHECK (((previous_document_version >= 1) AND (document_version >= previous_document_version)))
);


--
-- Name: purchase_order_corrections_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.purchase_order_corrections ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.purchase_order_corrections_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_order_dispatch_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_order_dispatch_lines (
    id bigint NOT NULL,
    dispatch_id bigint NOT NULL,
    purchase_order_line_id bigint NOT NULL,
    item_id bigint NOT NULL,
    dispatched_qty bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    purchase_order_id bigint NOT NULL,
    CONSTRAINT ck_po_dispatch_lines_qty_positive CHECK ((dispatched_qty > 0))
);


--
-- Name: purchase_order_dispatch_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.purchase_order_dispatch_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.purchase_order_dispatch_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_order_dispatches; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_order_dispatches (
    id bigint NOT NULL,
    dispatch_ref character varying(32) NOT NULL,
    purchase_order_id bigint,
    purchase_order_line_id bigint,
    dispatched_qty bigint NOT NULL,
    transport_mode character varying(10) NOT NULL,
    dispatch_date date NOT NULL,
    expected_arrival_date date,
    created_by bigint,
    updated_by bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    void_reason text,
    voided_by bigint,
    voided_at timestamp with time zone,
    CONSTRAINT ck_purchase_order_dispatches_dates CHECK (((((transport_mode)::text = 'LOCAL'::text) AND (expected_arrival_date IS NULL)) OR ((expected_arrival_date IS NOT NULL) AND (expected_arrival_date >= dispatch_date)))),
    CONSTRAINT ck_purchase_order_dispatches_mode CHECK (((transport_mode)::text = ANY ((ARRAY['AIR'::character varying, 'SEA'::character varying, 'LOCAL'::character varying])::text[]))),
    CONSTRAINT ck_purchase_order_dispatches_qty_positive CHECK ((dispatched_qty > 0))
);


--
-- Name: purchase_order_dispatches_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.purchase_order_dispatches ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.purchase_order_dispatches_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_order_email_attempts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_order_email_attempts (
    id bigint NOT NULL,
    email_ref character varying(32) NOT NULL,
    purchase_order_id bigint NOT NULL,
    recipient_email character varying(255) NOT NULL,
    subject character varying(255) NOT NULL,
    status character varying(20) NOT NULL,
    error_summary text,
    attempted_by bigint,
    created_at timestamp with time zone NOT NULL,
    delivery_mode character varying(20) DEFAULT 'SIMULATED'::character varying NOT NULL,
    erp_email_message_id bigint,
    request_key character varying(80),
    source_state_token character varying(64),
    payload_sha256 character varying(64),
    body_text text,
    cc_text text,
    document_version bigint,
    prepared_at timestamp with time zone,
    confirmed_at timestamp with time zone,
    confirmed_by bigint,
    pdf_sha256 character varying(64),
    pdf_content bytea,
    pdf_filename character varying(255),
    CONSTRAINT ck_purchase_order_email_attempts_delivery_mode CHECK (((delivery_mode)::text = ANY ((ARRAY['SIMULATED'::character varying, 'SMTP'::character varying, 'USER_OAUTH'::character varying, 'ERP_SERVICE'::character varying, 'EXTERNAL'::character varying])::text[]))),
    CONSTRAINT ck_purchase_order_email_attempts_status CHECK (((status)::text = ANY ((ARRAY['PENDING'::character varying, 'SENT'::character varying, 'FAILED'::character varying, 'PREPARED'::character varying, 'EXTERNAL_SENT'::character varying])::text[])))
);


--
-- Name: purchase_order_email_attempts_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.purchase_order_email_attempts ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.purchase_order_email_attempts_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_order_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_order_lines (
    id bigint NOT NULL,
    purchase_order_id bigint NOT NULL,
    item_id bigint NOT NULL,
    ordered_qty bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    line_number character varying(32) NOT NULL,
    added_version bigint DEFAULT '1'::bigint NOT NULL,
    procurement_route character varying(20) DEFAULT 'INTERNATIONAL'::character varying NOT NULL,
    CONSTRAINT ck_purchase_order_lines_qty_positive CHECK ((ordered_qty > 0)),
    CONSTRAINT ck_purchase_order_lines_route_version CHECK (((added_version >= 1) AND ((procurement_route)::text = ANY ((ARRAY['INTERNATIONAL'::character varying, 'LOCAL_FACTORY'::character varying])::text[]))))
);


--
-- Name: purchase_order_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.purchase_order_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.purchase_order_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_order_ready_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_order_ready_events (
    id bigint NOT NULL,
    purchase_order_line_id bigint NOT NULL,
    ready_qty_delta bigint NOT NULL,
    request_key character varying(64) NOT NULL,
    legacy_dispatched_baseline bigint,
    remarks text NOT NULL,
    created_by_user_id bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_po_ready_baseline_nonnegative CHECK ((legacy_dispatched_baseline >= 0)),
    CONSTRAINT ck_po_ready_delta_nonzero CHECK ((ready_qty_delta <> 0))
);


--
-- Name: purchase_order_ready_events_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.purchase_order_ready_events ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.purchase_order_ready_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_order_shortfalls; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_order_shortfalls (
    id bigint NOT NULL,
    shortfall_ref character varying(32) NOT NULL,
    purchase_order_id bigint NOT NULL,
    purchase_order_line_id bigint NOT NULL,
    supplier_response_line_id bigint,
    supplier_name_snapshot character varying(255) NOT NULL,
    supplier_email_snapshot character varying(255) NOT NULL,
    item_id bigint NOT NULL,
    ordered_qty bigint NOT NULL,
    confirmed_qty bigint NOT NULL,
    shortfall_qty bigint NOT NULL,
    status character varying(20) DEFAULT 'OPEN'::character varying NOT NULL,
    reordered_po_id bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_po_shortfalls_confirmed_nonnegative CHECK ((confirmed_qty >= 0)),
    CONSTRAINT ck_po_shortfalls_ordered_positive CHECK ((ordered_qty > 0)),
    CONSTRAINT ck_po_shortfalls_qty_nonnegative CHECK ((shortfall_qty >= 0)),
    CONSTRAINT ck_po_shortfalls_status CHECK (((status)::text = ANY ((ARRAY['OPEN'::character varying, 'REORDERED'::character varying, 'CLOSED'::character varying])::text[])))
);


--
-- Name: purchase_order_shortfalls_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.purchase_order_shortfalls ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.purchase_order_shortfalls_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_order_updates; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_order_updates (
    id bigint NOT NULL,
    purchase_order_id bigint NOT NULL,
    actor_id bigint NOT NULL,
    request_key character varying(80) NOT NULL,
    payload_sha256 character varying(64) NOT NULL,
    payload jsonb NOT NULL,
    status character varying(20) NOT NULL,
    cancellation_request_id bigint,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_po_update_status CHECK (((status)::text = ANY ((ARRAY['DRAFT'::character varying, 'APPLIED'::character varying, 'PENDING_REVIEW'::character varying])::text[])))
);


--
-- Name: purchase_order_updates_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.purchase_order_updates ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.purchase_order_updates_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: purchase_orders; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_orders (
    id bigint NOT NULL,
    po_ref character varying(32) NOT NULL,
    requester_id bigint,
    supplier_email_snapshot character varying(255) NOT NULL,
    status character varying(40) DEFAULT 'DRAFT'::character varying NOT NULL,
    email_status character varying(20) DEFAULT 'NOT_SENT'::character varying NOT NULL,
    created_by bigint,
    updated_by bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    supplier_name_snapshot character varying(255) NOT NULL,
    supplier_id bigint NOT NULL,
    planned_etd date,
    document_version bigint DEFAULT '1'::bigint NOT NULL,
    issued_version bigint DEFAULT '0'::bigint NOT NULL,
    placed_at timestamp with time zone,
    line_sequence bigint DEFAULT '0'::bigint NOT NULL,
    remarks text,
    CONSTRAINT ck_purchase_orders_document_version CHECK (((document_version >= 1) AND (issued_version >= 0) AND (issued_version <= document_version) AND (line_sequence >= 0))),
    CONSTRAINT ck_purchase_orders_email_status CHECK (((email_status)::text = ANY ((ARRAY['NOT_SENT'::character varying, 'SENT'::character varying, 'FAILED'::character varying])::text[]))),
    CONSTRAINT ck_purchase_orders_status CHECK (((status)::text = ANY ((ARRAY['DRAFT'::character varying, 'EMAIL_FAILED'::character varying, 'OPEN'::character varying, 'WAITING_SUPPLIER_REVIEW'::character varying, 'SUPPLIER_CONFIRMED'::character varying, 'SUPPLIER_PARTIALLY_CONFIRMED'::character varying, 'SUPPLIER_NOT_CONFIRMED'::character varying, 'SUPPLIER_SHORTFALL'::character varying, 'CANCELLATION_REQUESTED'::character varying, 'PARTIALLY_CANCELLED'::character varying, 'CANCELLED'::character varying, 'PARTIALLY_DISPATCHED'::character varying, 'FULLY_DISPATCHED'::character varying, 'IN_TRANSIT'::character varying, 'PARTIALLY_ARRIVED'::character varying, 'ARRIVED_AT_PORT'::character varying, 'CLEARED_FROM_PORT'::character varying, 'ARRIVED_AT_WAREHOUSE'::character varying, 'RECEIVED_IN_WAREHOUSE'::character varying])::text[])))
);


--
-- Name: purchase_orders_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.purchase_orders ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.purchase_orders_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: ready_dispatch_allocations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ready_dispatch_allocations (
    id bigint NOT NULL,
    batch_id bigint NOT NULL,
    ready_line_id bigint NOT NULL,
    dispatch_line_id bigint NOT NULL,
    quantity bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_ready_dispatch_allocation_positive CHECK ((quantity > 0))
);


--
-- Name: ready_dispatch_allocations_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.ready_dispatch_allocations ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.ready_dispatch_allocations_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: ready_dispatch_batches; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ready_dispatch_batches (
    id bigint NOT NULL,
    batch_ref character varying(64) NOT NULL,
    actor_id bigint NOT NULL,
    supplier_id bigint NOT NULL,
    workflow character varying(16) NOT NULL,
    request_key character varying(80) NOT NULL,
    payload_sha256 character varying(64) NOT NULL,
    remarks text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_ready_dispatch_workflow CHECK (((workflow)::text = ANY ((ARRAY['LOCAL'::character varying, 'INTERNATIONAL'::character varying])::text[])))
);


--
-- Name: ready_dispatch_batches_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.ready_dispatch_batches ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.ready_dispatch_batches_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: ready_to_ship; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ready_to_ship (
    id bigint NOT NULL,
    ready_ref character varying(64) NOT NULL,
    purchase_order_id bigint NOT NULL,
    supplier_id bigint NOT NULL,
    created_by_user_id bigint NOT NULL,
    request_key character varying(80) NOT NULL,
    payload_sha256 character varying(64) NOT NULL,
    remarks text,
    legacy_purchase_order_id bigint,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: ready_to_ship_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.ready_to_ship ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.ready_to_ship_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: ready_to_ship_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ready_to_ship_lines (
    id bigint NOT NULL,
    ready_id bigint NOT NULL,
    purchase_order_line_id bigint NOT NULL,
    item_id bigint NOT NULL,
    staged_qty bigint NOT NULL,
    legacy_ready_event_id bigint,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    ready_date date,
    CONSTRAINT ck_ready_lines_date_business_range CHECK (((ready_date IS NULL) OR ((ready_date >= '0001-01-01'::date) AND (ready_date <= '9999-12-31'::date)))),
    CONSTRAINT ck_ready_lines_staged_positive CHECK ((staged_qty > 0))
);


--
-- Name: ready_to_ship_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.ready_to_ship_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.ready_to_ship_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: ready_to_ship_releases; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ready_to_ship_releases (
    id bigint NOT NULL,
    ready_line_id bigint NOT NULL,
    released_qty bigint NOT NULL,
    actor_id bigint NOT NULL,
    request_key character varying(80) NOT NULL,
    payload_sha256 character varying(64) NOT NULL,
    remarks text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_ready_release_positive CHECK ((released_qty > 0))
);


--
-- Name: ready_to_ship_releases_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.ready_to_ship_releases ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.ready_to_ship_releases_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: reference_counters; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.reference_counters (
    id bigint NOT NULL,
    prefix character varying(16) NOT NULL,
    business_date date NOT NULL,
    last_value integer DEFAULT 0 NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_reference_counter_nonnegative CHECK ((last_value >= 0))
);


--
-- Name: reference_counters_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.reference_counters ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.reference_counters_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: sales_areas; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sales_areas (
    id bigint NOT NULL,
    name character varying(180) NOT NULL,
    CONSTRAINT ck_sales_areas_name CHECK ((((name)::text = btrim((name)::text)) AND (length((name)::text) > 0)))
);


--
-- Name: sales_areas_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.sales_areas ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.sales_areas_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: sales_order_approval_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sales_order_approval_lines (
    id bigint NOT NULL,
    approval_id bigint NOT NULL,
    "position" integer NOT NULL,
    item_id bigint NOT NULL,
    quantity bigint NOT NULL,
    schedule_date date,
    price_wo_vat numeric(18,3),
    vat_rate integer,
    operations_order_line_id bigint,
    requested_line_number character varying(80),
    CONSTRAINT ck_sales_approval_line_qty CHECK ((quantity > 0))
);


--
-- Name: sales_order_approval_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.sales_order_approval_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.sales_order_approval_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: sales_order_approvals; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sales_order_approvals (
    id bigint NOT NULL,
    request_ref character varying(32) NOT NULL,
    requester_id bigint NOT NULL,
    submission_token character varying(64) NOT NULL,
    payload_digest character varying(64) NOT NULL,
    po_number character varying(120) NOT NULL,
    status character varying(16) NOT NULL,
    version integer NOT NULL,
    operations_order_id bigint,
    po_type_id bigint,
    supervisor_user_id bigint,
    salesman_user_id bigint NOT NULL,
    area character varying(180),
    hospital character varying(300),
    hospital_internal_po character varying(180),
    tender character varying(180),
    moh_code character varying(160),
    hospital_code character varying(160),
    remarks text,
    reviewed_by_user_id bigint,
    reviewed_at timestamp with time zone,
    review_remarks text,
    created_at timestamp with time zone NOT NULL,
    po_date date,
    delivery_location character varying(300),
    CONSTRAINT ck_sales_approval_status CHECK (((status)::text = ANY ((ARRAY['PENDING'::character varying, 'APPROVED'::character varying, 'REJECTED'::character varying])::text[])))
);


--
-- Name: sales_order_approvals_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.sales_order_approvals ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.sales_order_approvals_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: sales_order_line_changes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sales_order_line_changes (
    id bigint NOT NULL,
    operations_order_line_id bigint NOT NULL,
    requester_id bigint NOT NULL,
    submission_token character varying(64) NOT NULL,
    payload_digest character varying(64) NOT NULL,
    source_version character varying(64) NOT NULL,
    changes jsonb NOT NULL,
    reason text NOT NULL,
    status character varying(16) NOT NULL,
    version integer NOT NULL,
    reviewed_by_user_id bigint,
    reviewed_at timestamp with time zone,
    review_remarks text,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_sales_line_change_status CHECK (((status)::text = ANY ((ARRAY['PENDING'::character varying, 'APPROVED'::character varying, 'REJECTED'::character varying, 'RETURNED'::character varying])::text[]))),
    CONSTRAINT ck_sales_line_change_version CHECK ((version > 0))
);


--
-- Name: sales_order_line_changes_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.sales_order_line_changes ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.sales_order_line_changes_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: sales_order_request_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sales_order_request_lines (
    id bigint NOT NULL,
    request_id bigint NOT NULL,
    po_number character varying(120) NOT NULL,
    line_number character varying(80) NOT NULL,
    pending_claim boolean DEFAULT true NOT NULL,
    item_id bigint NOT NULL,
    quantity bigint NOT NULL,
    unit_price numeric(18,3),
    vat_rate smallint NOT NULL,
    po_type_id bigint,
    supervisor_user_id bigint,
    salesman_user_id bigint NOT NULL,
    schedule_date date,
    area character varying(180),
    hospital character varying(300),
    tender character varying(180),
    moh_code character varying(160),
    hospital_code character varying(160),
    hospital_internal_po character varying(180),
    remarks text,
    approved_line_id bigint,
    CONSTRAINT ck_sales_request_line_price CHECK (((unit_price IS NULL) OR ((unit_price >= '-999999999999999.999'::numeric) AND (unit_price <= 999999999999999.999)))),
    CONSTRAINT ck_sales_request_line_quantity CHECK ((quantity >= 0)),
    CONSTRAINT ck_sales_request_line_vat CHECK ((vat_rate = ANY (ARRAY[0, 15])))
);


--
-- Name: sales_order_request_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.sales_order_request_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.sales_order_request_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: sales_order_requests; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sales_order_requests (
    id bigint NOT NULL,
    request_ref character varying(32) NOT NULL,
    submission_token character varying(36) NOT NULL,
    payload_digest character varying(64) NOT NULL,
    po_number character varying(120) NOT NULL,
    requested_by_user_id bigint NOT NULL,
    status character varying(16) DEFAULT 'PENDING'::character varying NOT NULL,
    version integer DEFAULT 1 NOT NULL,
    remarks text,
    decided_by_user_id bigint,
    decided_at timestamp with time zone,
    decision_remarks text,
    approved_order_id bigint,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_sales_request_decision CHECK (((((status)::text = 'PENDING'::text) AND (decided_at IS NULL) AND (approved_order_id IS NULL)) OR (((status)::text = 'APPROVED'::text) AND (decided_at IS NOT NULL) AND (decided_by_user_id IS NOT NULL) AND (approved_order_id IS NOT NULL)) OR (((status)::text = 'REJECTED'::text) AND (decided_at IS NOT NULL) AND (decided_by_user_id IS NOT NULL) AND (approved_order_id IS NULL) AND (length(btrim(decision_remarks)) > 0)))),
    CONSTRAINT ck_sales_request_status CHECK (((status)::text = ANY ((ARRAY['PENDING'::character varying, 'APPROVED'::character varying, 'REJECTED'::character varying])::text[]))),
    CONSTRAINT ck_sales_request_version CHECK ((version >= 1))
);


--
-- Name: sales_order_requests_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.sales_order_requests ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.sales_order_requests_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: sales_profiles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sales_profiles (
    id bigint NOT NULL,
    user_id bigint NOT NULL,
    display_name character varying(200) NOT NULL,
    sales_role character varying(16) NOT NULL,
    supervisor_user_id bigint,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    CONSTRAINT ck_sales_profiles_role CHECK (((sales_role)::text = ANY ((ARRAY['SUPERVISOR'::character varying, 'SALESMAN'::character varying])::text[]))),
    CONSTRAINT ck_sales_profiles_salesman_supervisor CHECK ((((sales_role)::text = 'SUPERVISOR'::text) OR (supervisor_user_id IS NOT NULL)))
);


--
-- Name: sales_profiles_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.sales_profiles ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.sales_profiles_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: shipment_activities; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.shipment_activities (
    id bigint NOT NULL,
    activity_ref character varying(32) NOT NULL,
    shipment_id bigint NOT NULL,
    purchase_order_id bigint,
    activity_type character varying(40) NOT NULL,
    old_status character varying(40),
    new_status character varying(40),
    reason text,
    performed_by bigint,
    created_at timestamp with time zone NOT NULL,
    metadata jsonb
);


--
-- Name: shipment_activities_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.shipment_activities ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.shipment_activities_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: shipment_comments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.shipment_comments (
    id bigint NOT NULL,
    shipment_id bigint NOT NULL,
    comment_text text NOT NULL,
    created_by_user_id bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_by_user_id bigint,
    updated_at timestamp with time zone,
    is_deleted boolean DEFAULT false NOT NULL,
    deleted_by_user_id bigint,
    deleted_at timestamp with time zone,
    delete_reason text,
    CONSTRAINT ck_shipment_comments_nonempty CHECK ((length(btrim(comment_text)) > 0))
);


--
-- Name: shipment_comments_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.shipment_comments ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.shipment_comments_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: shipment_line_batches; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.shipment_line_batches (
    id bigint NOT NULL,
    shipment_line_id bigint NOT NULL,
    batch_number character varying(128) NOT NULL,
    mfg_date date NOT NULL,
    exp_date date NOT NULL,
    qty bigint NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    ready_dispatch_allocation_id bigint,
    CONSTRAINT ck_shipment_line_batches_dates CHECK ((exp_date > mfg_date)),
    CONSTRAINT ck_shipment_line_batches_qty_positive CHECK ((qty > 0))
);


--
-- Name: shipment_line_batches_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.shipment_line_batches ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.shipment_line_batches_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: shipment_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.shipment_lines (
    id bigint NOT NULL,
    shipment_id bigint NOT NULL,
    dispatch_line_id bigint NOT NULL,
    purchase_order_line_id bigint NOT NULL,
    item_id bigint NOT NULL,
    shipped_qty bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    purchase_order_id bigint NOT NULL,
    CONSTRAINT ck_shipment_lines_qty_positive CHECK ((shipped_qty > 0))
);


--
-- Name: shipment_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.shipment_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.shipment_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: shipments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.shipments (
    id bigint NOT NULL,
    shipment_ref character varying(32) NOT NULL,
    purchase_order_id bigint,
    dispatch_id bigint NOT NULL,
    item_id bigint,
    shipped_qty bigint NOT NULL,
    transport_mode character varying(10) NOT NULL,
    dispatch_date date NOT NULL,
    expected_arrival_date date NOT NULL,
    status character varying(40) DEFAULT 'DISPATCHED'::character varying NOT NULL,
    actual_port_arrival_date date,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    actual_warehouse_arrival_date date,
    cleared_from_port_date date,
    is_active boolean DEFAULT true NOT NULL,
    void_reason text,
    voided_by bigint,
    voided_at timestamp with time zone,
    bl_number character varying(100),
    container_number character varying(80),
    sfda_status character varying(16),
    CONSTRAINT ck_shipments_mode CHECK (((transport_mode)::text = ANY ((ARRAY['AIR'::character varying, 'SEA'::character varying])::text[]))),
    CONSTRAINT ck_shipments_qty_positive CHECK ((shipped_qty > 0)),
    CONSTRAINT ck_shipments_sfda_status CHECK (((sfda_status IS NULL) OR ((sfda_status)::text = ANY ((ARRAY['CLEARED'::character varying, 'PENDING'::character varying])::text[])))),
    CONSTRAINT ck_shipments_status CHECK (((status)::text = ANY ((ARRAY['DISPATCHED'::character varying, 'IN_TRANSIT'::character varying, 'ARRIVED_AT_PORT'::character varying, 'CLEARED_FROM_PORT'::character varying, 'ARRIVED_AT_WAREHOUSE'::character varying, 'RECEIVED_IN_WAREHOUSE'::character varying])::text[])))
);


--
-- Name: shipments_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.shipments ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.shipments_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: stock_activities; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.stock_activities (
    id bigint NOT NULL,
    activity_ref character varying(32) NOT NULL,
    inventory_receipt_id bigint NOT NULL,
    activity_type character varying(32) NOT NULL,
    old_quantity bigint,
    new_quantity bigint,
    reason text NOT NULL,
    performed_by bigint,
    created_at timestamp with time zone NOT NULL,
    metadata jsonb,
    purchase_order_id bigint,
    shipment_id bigint,
    dispatch_id bigint,
    warehouse_receipt_id bigint,
    item_id bigint NOT NULL,
    source_reference character varying(64),
    from_location_id bigint,
    to_location_id bigint,
    quantity_in bigint,
    quantity_out bigint,
    transfer_out_id bigint,
    transfer_return_id bigint,
    from_inventory_allocation_id bigint,
    to_inventory_allocation_id bigint,
    internal_quantity bigint,
    CONSTRAINT ck_stock_activities_one_direction CHECK ((NOT ((quantity_in IS NOT NULL) AND (quantity_out IS NOT NULL)))),
    CONSTRAINT ck_stock_activities_qty_in_positive CHECK (((quantity_in IS NULL) OR (quantity_in > 0))),
    CONSTRAINT ck_stock_activities_qty_out_positive CHECK (((quantity_out IS NULL) OR (quantity_out > 0))),
    CONSTRAINT ck_stock_activities_reason_not_blank CHECK ((btrim(reason) <> ''::text)),
    CONSTRAINT ck_stock_internal_movement_shape CHECK ((((internal_quantity IS NULL) AND (from_inventory_allocation_id IS NULL) AND (to_inventory_allocation_id IS NULL)) OR ((internal_quantity IS NOT NULL) AND (internal_quantity > 0) AND (from_inventory_allocation_id IS NOT NULL) AND (to_inventory_allocation_id IS NOT NULL) AND (from_inventory_allocation_id <> to_inventory_allocation_id) AND (from_location_id IS NOT NULL) AND (to_location_id IS NOT NULL) AND (quantity_in IS NULL) AND (quantity_out IS NULL))))
);


--
-- Name: stock_activities_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.stock_activities ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.stock_activities_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: supplier_confirmation_event_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.supplier_confirmation_event_lines (
    id bigint NOT NULL,
    event_id bigint NOT NULL,
    purchase_order_line_id bigint NOT NULL,
    ordered_qty bigint NOT NULL,
    previous_qty bigint NOT NULL,
    added_qty bigint NOT NULL,
    current_qty bigint NOT NULL,
    waiting_qty bigint NOT NULL,
    shortfall_qty bigint DEFAULT '0'::bigint NOT NULL,
    previous_eta date,
    current_eta date,
    previous_remarks text,
    current_remarks text,
    CONSTRAINT ck_supplier_confirmation_increment CHECK (((previous_qty >= 0) AND (current_qty >= 0) AND (current_qty = (previous_qty + added_qty)))),
    CONSTRAINT ck_supplier_confirmation_waiting CHECK (((ordered_qty >= 0) AND (waiting_qty >= 0) AND (shortfall_qty >= 0) AND ((waiting_qty + shortfall_qty) = GREATEST((ordered_qty - current_qty), (0)::bigint))))
);


--
-- Name: supplier_confirmation_event_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.supplier_confirmation_event_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.supplier_confirmation_event_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: supplier_confirmation_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.supplier_confirmation_events (
    id bigint NOT NULL,
    purchase_order_id bigint NOT NULL,
    supplier_response_id bigint NOT NULL,
    actor_id bigint NOT NULL,
    request_key character varying(80) NOT NULL,
    payload_sha256 character varying(64) NOT NULL,
    supplier_reference character varying(255) NOT NULL,
    etd date,
    remarks text,
    status character varying(24) NOT NULL,
    created_at timestamp with time zone NOT NULL,
    response_mode character varying(24) DEFAULT 'LINE_RESPONSE'::character varying NOT NULL,
    CONSTRAINT ck_supplier_confirmation_response_mode CHECK (((response_mode)::text = ANY ((ARRAY['INCREMENTAL_LEGACY'::character varying, 'LINE_RESPONSE'::character varying, 'FACTORY_RESPONSE'::character varying, 'FACTORY_REVISION'::character varying])::text[]))),
    CONSTRAINT ck_supplier_confirmation_status CHECK (((status)::text = ANY ((ARRAY['CONFIRMED'::character varying, 'PARTIALLY_CONFIRMED'::character varying, 'SHORTFALL'::character varying])::text[])))
);


--
-- Name: supplier_confirmation_events_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.supplier_confirmation_events ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.supplier_confirmation_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: supplier_response_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.supplier_response_lines (
    id bigint NOT NULL,
    supplier_response_id bigint NOT NULL,
    purchase_order_line_id bigint NOT NULL,
    ordered_qty bigint NOT NULL,
    approved_qty bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    response_recorded boolean DEFAULT true NOT NULL,
    eta date,
    remarks text,
    CONSTRAINT ck_supplier_response_lines_approved_nonnegative CHECK ((approved_qty >= 0)),
    CONSTRAINT ck_supplier_response_lines_ordered_positive CHECK ((ordered_qty > 0))
);


--
-- Name: supplier_response_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.supplier_response_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.supplier_response_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: supplier_responses; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.supplier_responses (
    id bigint NOT NULL,
    response_ref character varying(32) NOT NULL,
    purchase_order_id bigint NOT NULL,
    ordered_qty bigint NOT NULL,
    approved_qty bigint NOT NULL,
    supplier_reference character varying(255) NOT NULL,
    etd date,
    remarks text,
    status character varying(30) NOT NULL,
    recorded_by bigint,
    recorded_at timestamp with time zone NOT NULL,
    updated_by bigint,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_supplier_responses_approved_qty_nonnegative CHECK ((approved_qty >= 0)),
    CONSTRAINT ck_supplier_responses_ordered_qty_positive CHECK ((ordered_qty > 0)),
    CONSTRAINT ck_supplier_responses_reference_not_blank CHECK ((btrim((supplier_reference)::text) <> ''::text)),
    CONSTRAINT ck_supplier_responses_status CHECK (((status)::text = ANY ((ARRAY['CONFIRMED'::character varying, 'PARTIALLY_CONFIRMED'::character varying, 'NOT_CONFIRMED'::character varying, 'SHORTFALL'::character varying])::text[])))
);


--
-- Name: supplier_responses_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.supplier_responses ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.supplier_responses_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: suppliers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.suppliers (
    id bigint NOT NULL,
    identity_key character varying(300) NOT NULL,
    name character varying(300) NOT NULL,
    email character varying(255) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_by bigint,
    updated_by bigint,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    supplier_ref character varying(32) NOT NULL,
    rep_name character varying(255),
    contact_number character varying(100),
    address text,
    is_sierra_factory boolean DEFAULT false NOT NULL
);


--
-- Name: suppliers_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.suppliers ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.suppliers_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: table_layout_columns; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.table_layout_columns (
    id bigint NOT NULL,
    table_layout_id bigint NOT NULL,
    column_key character varying(120) NOT NULL,
    width integer,
    body_alignment character varying(6),
    header_alignment character varying(6),
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_table_layout_columns_body CHECK (((body_alignment IS NULL) OR ((body_alignment)::text = ANY ((ARRAY['left'::character varying, 'center'::character varying, 'right'::character varying])::text[])))),
    CONSTRAINT ck_table_layout_columns_header CHECK (((header_alignment IS NULL) OR ((header_alignment)::text = ANY ((ARRAY['left'::character varying, 'center'::character varying, 'right'::character varying])::text[])))),
    CONSTRAINT ck_table_layout_columns_width CHECK (((width IS NULL) OR ((width >= 48) AND (width <= 900))))
);


--
-- Name: table_layout_columns_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.table_layout_columns ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.table_layout_columns_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: table_layouts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.table_layouts (
    id bigint NOT NULL,
    table_key character varying(190) NOT NULL,
    configured_by_user_id bigint,
    version integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_table_layouts_version CHECK ((version >= 1))
);


--
-- Name: table_layouts_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.table_layouts ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.table_layouts_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: task_assignments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.task_assignments (
    id bigint NOT NULL,
    task_id bigint NOT NULL,
    user_id bigint NOT NULL,
    assigned_by_user_id bigint NOT NULL,
    assigned_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    removed_by_user_id bigint,
    removed_at timestamp with time zone,
    CONSTRAINT ck_task_assignments_removal CHECK (((removed_at IS NULL) = (removed_by_user_id IS NULL)))
);


--
-- Name: task_assignments_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.task_assignments ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.task_assignments_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: task_messages; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.task_messages (
    id bigint NOT NULL,
    task_id bigint NOT NULL,
    sender_user_id bigint NOT NULL,
    client_token character varying(64) NOT NULL,
    message_text text NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: task_messages_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.task_messages ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.task_messages_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: tasks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.tasks (
    id bigint NOT NULL,
    task_ref character varying(32) NOT NULL,
    creation_token character varying(64) NOT NULL,
    title character varying(255) NOT NULL,
    description text NOT NULL,
    priority character varying(16) DEFAULT 'NORMAL'::character varying NOT NULL,
    status character varying(20) DEFAULT 'OPEN'::character varying NOT NULL,
    created_by_user_id bigint NOT NULL,
    assigned_to_user_id bigint NOT NULL,
    due_date date,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    resolved_at timestamp with time zone,
    closed_at timestamp with time zone,
    cancelled_at timestamp with time zone,
    assignment_version bigint DEFAULT '1'::bigint NOT NULL,
    CONSTRAINT ck_tasks_assignment_version CHECK ((assignment_version > 0)),
    CONSTRAINT ck_tasks_priority CHECK (((priority)::text = ANY ((ARRAY['LOW'::character varying, 'NORMAL'::character varying, 'HIGH'::character varying, 'URGENT'::character varying])::text[]))),
    CONSTRAINT ck_tasks_status CHECK (((status)::text = ANY ((ARRAY['OPEN'::character varying, 'IN_PROGRESS'::character varying, 'RESOLVED'::character varying, 'CLOSED'::character varying, 'CANCELLED'::character varying])::text[])))
);


--
-- Name: tasks_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.tasks ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.tasks_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: transfer_out_batch_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.transfer_out_batch_lines (
    id bigint NOT NULL,
    transfer_out_id bigint NOT NULL,
    inventory_receipt_id bigint NOT NULL,
    item_id bigint NOT NULL,
    batch character varying(128) NOT NULL,
    mfg_date date NOT NULL,
    exp_date date NOT NULL,
    created_at timestamp with time zone NOT NULL
);


--
-- Name: transfer_out_batch_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.transfer_out_batch_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.transfer_out_batch_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: transfer_out_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.transfer_out_lines (
    id bigint NOT NULL,
    transfer_out_id bigint NOT NULL,
    inventory_receipt_id bigint NOT NULL,
    inventory_receipt_location_id bigint NOT NULL,
    item_id bigint NOT NULL,
    location_id bigint NOT NULL,
    quantity bigint NOT NULL,
    batch character varying(128) NOT NULL,
    mfg_date date NOT NULL,
    exp_date date NOT NULL,
    created_at timestamp with time zone NOT NULL,
    batch_line_id bigint NOT NULL,
    replacement_pair_id bigint,
    CONSTRAINT ck_transfer_out_lines_qty_positive CHECK ((quantity > 0))
);


--
-- Name: transfer_out_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.transfer_out_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.transfer_out_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: transfer_out_replacement_original_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.transfer_out_replacement_original_lines (
    id bigint NOT NULL,
    transfer_out_id bigint NOT NULL,
    purchase_order_id bigint,
    purchase_order_line_id bigint,
    item_id bigint NOT NULL,
    reference_qty bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    replacement_item_id bigint,
    replacement_qty bigint,
    operations_order_line_id bigint,
    operations_booking_id bigint,
    CONSTRAINT ck_tro_replacement_original_qty_positive CHECK ((reference_qty > 0)),
    CONSTRAINT ck_tro_replacement_pair_fields CHECK ((((replacement_item_id IS NULL) AND (replacement_qty IS NULL)) OR ((replacement_item_id IS NOT NULL) AND (replacement_qty IS NOT NULL) AND (replacement_qty > 0))))
);


--
-- Name: transfer_out_replacement_original_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.transfer_out_replacement_original_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.transfer_out_replacement_original_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: transfer_out_return_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.transfer_out_return_lines (
    id bigint NOT NULL,
    return_id bigint NOT NULL,
    transfer_out_line_id bigint NOT NULL,
    inventory_receipt_id bigint NOT NULL,
    item_id bigint NOT NULL,
    return_qty bigint NOT NULL,
    batch character varying(128) NOT NULL,
    mfg_date date NOT NULL,
    exp_date date NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_transfer_out_return_lines_qty_positive CHECK ((return_qty > 0))
);


--
-- Name: transfer_out_return_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.transfer_out_return_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.transfer_out_return_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: transfer_out_return_locations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.transfer_out_return_locations (
    id bigint NOT NULL,
    return_line_id bigint NOT NULL,
    inventory_receipt_location_id bigint NOT NULL,
    location_id bigint NOT NULL,
    quantity bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_transfer_out_return_locations_qty_positive CHECK ((quantity > 0))
);


--
-- Name: transfer_out_return_locations_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.transfer_out_return_locations ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.transfer_out_return_locations_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: transfer_out_returns; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.transfer_out_returns (
    id bigint NOT NULL,
    return_ref character varying(32) NOT NULL,
    transfer_out_id bigint NOT NULL,
    reason text NOT NULL,
    status character varying(24) DEFAULT 'Confirmed'::character varying NOT NULL,
    created_by bigint,
    created_at timestamp with time zone NOT NULL,
    confirmed_by bigint,
    confirmed_at timestamp with time zone NOT NULL,
    idempotency_key character varying(36),
    request_hash character varying(64),
    CONSTRAINT ck_transfer_out_returns_reason_not_blank CHECK ((btrim(reason) <> ''::text)),
    CONSTRAINT ck_transfer_out_returns_status CHECK (((status)::text = 'Confirmed'::text))
);


--
-- Name: transfer_out_returns_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.transfer_out_returns ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.transfer_out_returns_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: transfer_outs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.transfer_outs (
    id bigint NOT NULL,
    transfer_ref character varying(32) NOT NULL,
    source_type character varying(32) DEFAULT 'Manual'::character varying NOT NULL,
    source_record_id bigint,
    destination_type character varying(32) NOT NULL,
    destination_name character varying(255),
    external_reference character varying(255),
    transfer_date date NOT NULL,
    remarks text,
    status character varying(24) DEFAULT 'Confirmed'::character varying NOT NULL,
    created_by bigint,
    created_at timestamp with time zone NOT NULL,
    confirmed_by bigint,
    confirmed_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    replacement_mode boolean DEFAULT false NOT NULL,
    CONSTRAINT ck_transfer_outs_destination_name_not_blank CHECK ((((destination_type)::text = 'Expired or Damaged'::text) OR ((destination_name IS NOT NULL) AND (btrim((destination_name)::text) <> ''::text)))),
    CONSTRAINT ck_transfer_outs_destination_type CHECK (((destination_type)::text = ANY ((ARRAY['Customer'::character varying, 'Hospital'::character varying, 'Branch'::character varying, 'Other Warehouse'::character varying, 'Other'::character varying, 'Expired or Damaged'::character varying])::text[]))),
    CONSTRAINT ck_transfer_outs_source_type CHECK (((source_type)::text = ANY ((ARRAY['Manual'::character varying, 'Invoice'::character varying, 'Internal Transfer'::character varying, 'Return'::character varying, 'Other'::character varying])::text[]))),
    CONSTRAINT ck_transfer_outs_status CHECK (((status)::text = 'Confirmed'::text))
);


--
-- Name: transfer_outs_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.transfer_outs ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.transfer_outs_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: user_dashboard_layouts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_dashboard_layouts (
    id bigint NOT NULL,
    user_id bigint NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    ui_preferences jsonb
);


--
-- Name: user_dashboard_layouts_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.user_dashboard_layouts ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.user_dashboard_layouts_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: user_dashboard_widgets; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_dashboard_widgets (
    id bigint NOT NULL,
    layout_id bigint NOT NULL,
    widget_key character varying(80) NOT NULL,
    "position" integer NOT NULL,
    size_key character varying(12) DEFAULT 'MEDIUM'::character varying NOT NULL,
    chart_type character varying(24),
    date_range_key character varying(32),
    top_n integer,
    warehouse_id bigint,
    supplier_id bigint,
    item_type_id bigint,
    item_id bigint,
    sales_rep_user_id bigint,
    status_key character varying(64),
    config jsonb,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    width_span smallint DEFAULT '4'::smallint NOT NULL,
    height_span smallint DEFAULT '8'::smallint NOT NULL,
    CONSTRAINT ck_user_dashboard_widgets_height_span CHECK (((height_span >= 2) AND (height_span <= 24))),
    CONSTRAINT ck_user_dashboard_widgets_position CHECK ((("position" >= 1) AND ("position" <= 13))),
    CONSTRAINT ck_user_dashboard_widgets_size CHECK (((size_key)::text = ANY ((ARRAY['SMALL'::character varying, 'MEDIUM'::character varying, 'LARGE'::character varying, 'FULL'::character varying])::text[]))),
    CONSTRAINT ck_user_dashboard_widgets_top_n CHECK (((top_n IS NULL) OR (top_n = ANY (ARRAY[5, 10, 15, 20])))),
    CONSTRAINT ck_user_dashboard_widgets_width_span CHECK (((width_span >= 1) AND (width_span <= 12)))
);


--
-- Name: user_dashboard_widgets_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.user_dashboard_widgets ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.user_dashboard_widgets_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: user_email_connections; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_email_connections (
    id bigint NOT NULL,
    user_id bigint NOT NULL,
    provider character varying(24) NOT NULL,
    provider_account_id character varying(255) NOT NULL,
    connected_email character varying(255) NOT NULL,
    encrypted_refresh_token text,
    connection_status character varying(24) DEFAULT 'CONNECTED'::character varying NOT NULL,
    connected_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    revoked_at timestamp with time zone,
    is_notification_sender boolean DEFAULT false NOT NULL,
    CONSTRAINT ck_user_email_connections_provider CHECK (((provider)::text = ANY ((ARRAY['GOOGLE'::character varying, 'MICROSOFT'::character varying])::text[]))),
    CONSTRAINT ck_user_email_connections_status CHECK (((connection_status)::text = ANY ((ARRAY['CONNECTED'::character varying, 'NEEDS_RECONNECT'::character varying])::text[])))
);


--
-- Name: user_email_connections_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.user_email_connections ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.user_email_connections_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: user_module_permissions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_module_permissions (
    id bigint NOT NULL,
    user_id bigint NOT NULL,
    permission_key character varying(96) NOT NULL,
    can_view boolean DEFAULT false NOT NULL,
    can_edit boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_user_module_permissions_edit_implies_view CHECK (((NOT can_edit) OR can_view))
);


--
-- Name: user_module_permissions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.user_module_permissions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.user_module_permissions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: user_notification_preferences; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_notification_preferences (
    id bigint NOT NULL,
    user_id bigint NOT NULL,
    module_key character varying(40) NOT NULL,
    system_enabled boolean DEFAULT true NOT NULL,
    email_enabled boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
);


--
-- Name: user_notification_preferences_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.user_notification_preferences ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.user_notification_preferences_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: user_quick_modules; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_quick_modules (
    id bigint NOT NULL,
    user_id bigint NOT NULL,
    module_key character varying(64) NOT NULL,
    "position" smallint NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT ck_user_quick_modules_position CHECK ((("position" >= 1) AND ("position" <= 500)))
);


--
-- Name: user_quick_modules_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.user_quick_modules ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.user_quick_modules_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: user_table_columns; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_table_columns (
    id bigint NOT NULL,
    configuration_id bigint NOT NULL,
    column_key character varying(120) NOT NULL,
    visible boolean NOT NULL,
    "position" integer NOT NULL,
    CONSTRAINT ck_user_table_column_position CHECK ((("position" >= 0) AND ("position" < 500)))
);


--
-- Name: user_table_columns_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.user_table_columns ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.user_table_columns_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: user_table_configurations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_table_configurations (
    id bigint NOT NULL,
    user_id bigint NOT NULL,
    table_key character varying(190) NOT NULL,
    version integer NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_user_table_config_version CHECK ((version >= 1))
);


--
-- Name: user_table_configurations_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.user_table_configurations ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.user_table_configurations_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: user_table_layout_columns; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_table_layout_columns (
    id bigint NOT NULL,
    user_table_layout_id bigint NOT NULL,
    column_key character varying(120) NOT NULL,
    width integer,
    body_alignment character varying(6),
    header_alignment character varying(6),
    visible boolean,
    "position" integer,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    formatting jsonb,
    CONSTRAINT ck_user_table_layout_columns_body CHECK (((body_alignment IS NULL) OR ((body_alignment)::text = ANY ((ARRAY['left'::character varying, 'center'::character varying, 'right'::character varying])::text[])))),
    CONSTRAINT ck_user_table_layout_columns_formatting CHECK (((formatting IS NULL) OR (jsonb_typeof(formatting) = 'object'::text))),
    CONSTRAINT ck_user_table_layout_columns_header CHECK (((header_alignment IS NULL) OR ((header_alignment)::text = ANY ((ARRAY['left'::character varying, 'center'::character varying, 'right'::character varying])::text[])))),
    CONSTRAINT ck_user_table_layout_columns_position CHECK ((("position" IS NULL) OR (("position" >= 0) AND ("position" <= 199)))),
    CONSTRAINT ck_user_table_layout_columns_width CHECK (((width IS NULL) OR ((width >= 48) AND (width <= 900))))
);


--
-- Name: user_table_layout_columns_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.user_table_layout_columns ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.user_table_layout_columns_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: user_table_layouts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.user_table_layouts (
    id bigint NOT NULL,
    user_id bigint NOT NULL,
    table_key character varying(190) NOT NULL,
    version integer NOT NULL,
    borders character varying(12),
    density character varying(7),
    wrap_text boolean,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    formatting jsonb,
    CONSTRAINT ck_user_table_layouts_borders CHECK (((borders IS NULL) OR ((borders)::text = ANY ((ARRAY['none'::character varying, 'horizontal'::character varying, 'grid'::character varying])::text[])))),
    CONSTRAINT ck_user_table_layouts_density CHECK (((density IS NULL) OR ((density)::text = ANY ((ARRAY['compact'::character varying, 'normal'::character varying])::text[])))),
    CONSTRAINT ck_user_table_layouts_formatting CHECK (((formatting IS NULL) OR (jsonb_typeof(formatting) = 'object'::text))),
    CONSTRAINT ck_user_table_layouts_version CHECK ((version >= 1))
);


--
-- Name: user_table_layouts_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.user_table_layouts ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.user_table_layouts_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: users; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.users (
    id bigint NOT NULL,
    username character varying(80) NOT NULL,
    email character varying(255),
    password_hash character varying(512) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    is_admin boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    last_login_at timestamp with time zone,
    must_change_password boolean DEFAULT false NOT NULL,
    auth_version integer DEFAULT 1 NOT NULL,
    access_status character varying(16) DEFAULT 'ACTIVE'::character varying NOT NULL,
    blocked_at timestamp with time zone,
    blocked_by bigint,
    block_reason text,
    removed_at timestamp with time zone,
    removed_by bigint,
    remove_reason text,
    navigation_mode character varying(24) DEFAULT 'SIDEBAR'::character varying NOT NULL,
    appearance_theme character varying(12) DEFAULT 'LIGHT'::character varying NOT NULL,
    quick_module_limit smallint DEFAULT '5'::smallint NOT NULL,
    sidebar_structure_mode character varying(16) DEFAULT 'MAIN_ONLY'::character varying NOT NULL,
    staff_access boolean DEFAULT true NOT NULL,
    sidebar_collapsed boolean DEFAULT false NOT NULL,
    sidebar_preference_version bigint DEFAULT '0'::bigint NOT NULL,
    is_factory_account boolean DEFAULT false NOT NULL,
    CONSTRAINT ck_users_appearance_theme CHECK (((appearance_theme)::text = ANY ((ARRAY['LIGHT'::character varying, 'DARK'::character varying])::text[]))),
    CONSTRAINT ck_users_navigation_mode CHECK (((navigation_mode)::text = ANY ((ARRAY['SIDEBAR'::character varying, 'MODULE_LAUNCHER'::character varying])::text[]))),
    CONSTRAINT ck_users_quick_module_limit CHECK (((quick_module_limit >= 1) AND (quick_module_limit <= 500))),
    CONSTRAINT ck_users_sidebar_structure_mode CHECK (((sidebar_structure_mode)::text = ANY ((ARRAY['MAIN_ONLY'::character varying, 'EXPANDABLE'::character varying])::text[])))
);


--
-- Name: users_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.users ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.users_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: warehouse_damage_reports; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.warehouse_damage_reports (
    id bigint NOT NULL,
    damage_ref character varying(32) NOT NULL,
    purchase_order_id bigint,
    dispatch_id bigint,
    shipment_id bigint,
    warehouse_receipt_id bigint,
    item_id bigint NOT NULL,
    damage_qty bigint NOT NULL,
    remarks text NOT NULL,
    reported_by bigint,
    reported_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone NOT NULL,
    inbound_receipt_line_id bigint,
    CONSTRAINT ck_warehouse_damage_reports_qty_positive CHECK ((damage_qty > 0)),
    CONSTRAINT ck_warehouse_damage_reports_remarks_not_blank CHECK ((btrim(remarks) <> ''::text)),
    CONSTRAINT ck_warehouse_damage_reports_source_link CHECK (((warehouse_receipt_id IS NOT NULL) OR (inbound_receipt_line_id IS NOT NULL)))
);


--
-- Name: warehouse_damage_reports_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.warehouse_damage_reports ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.warehouse_damage_reports_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: warehouse_holding_action_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.warehouse_holding_action_lines (
    id bigint NOT NULL,
    action_id bigint NOT NULL,
    holding_line_id bigint NOT NULL,
    holding_position_id bigint NOT NULL,
    inventory_receipt_id bigint NOT NULL,
    inventory_allocation_id bigint NOT NULL,
    location_id bigint NOT NULL,
    quantity bigint NOT NULL,
    held_before_qty bigint NOT NULL,
    held_after_qty bigint NOT NULL,
    movement_activity_id bigint,
    destination_allocation_id bigint,
    destination_location_id bigint,
    CONSTRAINT ck_whhal_balance CHECK (((quantity > 0) AND (held_before_qty >= quantity) AND (held_after_qty = (held_before_qty - quantity))))
);


--
-- Name: warehouse_holding_action_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.warehouse_holding_action_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.warehouse_holding_action_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: warehouse_holding_actions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.warehouse_holding_actions (
    id bigint NOT NULL,
    holding_id bigint NOT NULL,
    actor_id bigint NOT NULL,
    kind character varying(12) NOT NULL,
    idempotency_key character varying(36) NOT NULL,
    request_hash character varying(64) NOT NULL,
    reason text NOT NULL,
    transfer_out_id bigint,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_whha_kind CHECK (((kind)::text = ANY ((ARRAY['CREATE'::character varying, 'RELEASE'::character varying, 'CANCEL'::character varying, 'TRANSFER'::character varying])::text[]))),
    CONSTRAINT ck_whha_reason CHECK ((btrim(reason) <> ''::text))
);


--
-- Name: warehouse_holding_actions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.warehouse_holding_actions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.warehouse_holding_actions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: warehouse_layout_objects; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.warehouse_layout_objects (
    id bigint NOT NULL,
    layout_id bigint NOT NULL,
    object_type character varying(24) NOT NULL,
    object_key character varying(180) NOT NULL,
    x_position double precision DEFAULT '0'::double precision NOT NULL,
    y_position double precision DEFAULT '0'::double precision NOT NULL,
    z_position double precision DEFAULT '0'::double precision NOT NULL,
    rotation_y double precision DEFAULT '0'::double precision NOT NULL,
    width double precision DEFAULT '1'::double precision NOT NULL,
    depth double precision DEFAULT '1'::double precision NOT NULL,
    height double precision DEFAULT '1'::double precision NOT NULL,
    label character varying(255),
    settings jsonb DEFAULT '{}'::jsonb NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    display_order integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    location_id bigint,
    CONSTRAINT ck_warehouse_layout_objects_size CHECK (((width > (0)::double precision) AND (depth > (0)::double precision) AND (height > (0)::double precision))),
    CONSTRAINT ck_warehouse_layout_objects_type CHECK (((object_type)::text = ANY ((ARRAY['RACK'::character varying, 'WALL'::character varying, 'DOOR'::character varying, 'LOADING_DOOR'::character varying, 'COLUMN'::character varying, 'OFFICE'::character varying, 'ZONE'::character varying, 'LABEL'::character varying])::text[])))
);


--
-- Name: warehouse_layout_objects_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.warehouse_layout_objects ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.warehouse_layout_objects_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: warehouse_layouts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.warehouse_layouts (
    id bigint NOT NULL,
    main_location character varying(200) NOT NULL,
    status character varying(16) NOT NULL,
    version_no integer DEFAULT 1 NOT NULL,
    source_layout_id bigint,
    floor_width double precision DEFAULT '40'::double precision NOT NULL,
    floor_depth double precision DEFAULT '70'::double precision NOT NULL,
    created_by bigint,
    updated_by bigint,
    published_by bigint,
    published_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    warehouse_id bigint,
    CONSTRAINT ck_warehouse_layouts_floor_size CHECK (((floor_width > (0)::double precision) AND (floor_depth > (0)::double precision))),
    CONSTRAINT ck_warehouse_layouts_status CHECK (((status)::text = ANY ((ARRAY['DRAFT'::character varying, 'PUBLISHED'::character varying, 'ARCHIVED'::character varying])::text[])))
);


--
-- Name: warehouse_layouts_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.warehouse_layouts ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.warehouse_layouts_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: warehouse_receipts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.warehouse_receipts (
    id bigint NOT NULL,
    receipt_ref character varying(32) NOT NULL,
    purchase_order_id bigint NOT NULL,
    shipment_id bigint,
    dispatch_id bigint,
    inventory_receipt_id bigint,
    received_qty bigint NOT NULL,
    created_by bigint,
    created_at timestamp with time zone NOT NULL,
    accepted_qty bigint NOT NULL,
    batch character varying(128),
    mfg_date date,
    exp_date date,
    shipment_line_id bigint,
    missing_qty bigint DEFAULT 0 NOT NULL,
    sfda_status character varying(16) NOT NULL,
    shipment_line_batch_id bigint,
    purchase_order_line_id bigint,
    dispatch_line_id bigint,
    CONSTRAINT ck_warehouse_receipts_accepted_nonnegative CHECK ((accepted_qty >= 0)),
    CONSTRAINT ck_warehouse_receipts_accepted_within_accounted CHECK ((accepted_qty <= received_qty)),
    CONSTRAINT ck_warehouse_receipts_canonical_source CHECK ((((shipment_id IS NOT NULL) AND (dispatch_id IS NOT NULL) AND (dispatch_line_id IS NULL)) OR ((shipment_id IS NULL) AND (dispatch_id IS NULL) AND (dispatch_line_id IS NULL) AND (shipment_line_id IS NULL) AND (shipment_line_batch_id IS NULL) AND (purchase_order_line_id IS NOT NULL)) OR ((shipment_id IS NULL) AND (shipment_line_id IS NULL) AND (shipment_line_batch_id IS NULL) AND (dispatch_id IS NOT NULL) AND (dispatch_line_id IS NOT NULL) AND (purchase_order_line_id IS NOT NULL)))),
    CONSTRAINT ck_warehouse_receipts_good_missing_within_accounted CHECK (((accepted_qty + missing_qty) <= received_qty)),
    CONSTRAINT ck_warehouse_receipts_lot_dates CHECK ((((batch IS NULL) AND (mfg_date IS NULL) AND (exp_date IS NULL)) OR ((batch IS NOT NULL) AND (mfg_date IS NOT NULL) AND (exp_date IS NOT NULL) AND (exp_date > mfg_date)))),
    CONSTRAINT ck_warehouse_receipts_missing_nonnegative CHECK ((missing_qty >= 0)),
    CONSTRAINT ck_warehouse_receipts_qty_positive CHECK ((received_qty > 0)),
    CONSTRAINT ck_warehouse_receipts_sfda_status CHECK (((sfda_status)::text = ANY ((ARRAY['CLEARED'::character varying, 'PENDING'::character varying])::text[])))
);


--
-- Name: warehouse_receipts_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.warehouse_receipts ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.warehouse_receipts_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: warehouse_shortage_reports; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.warehouse_shortage_reports (
    id bigint NOT NULL,
    shortage_ref character varying(32) NOT NULL,
    source_type character varying(20) NOT NULL,
    purchase_order_id bigint,
    purchase_order_line_id bigint,
    dispatch_id bigint,
    shipment_id bigint,
    shipment_line_id bigint,
    warehouse_receipt_id bigint,
    inbound_receipt_id bigint NOT NULL,
    inbound_receipt_line_id bigint NOT NULL,
    item_id bigint NOT NULL,
    expected_qty bigint NOT NULL,
    good_qty bigint NOT NULL,
    damage_qty bigint DEFAULT 0 NOT NULL,
    missing_qty bigint NOT NULL,
    recorded_by bigint,
    recorded_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_warehouse_shortage_reports_accounting CHECK ((((good_qty + damage_qty) + missing_qty) <= expected_qty)),
    CONSTRAINT ck_warehouse_shortage_reports_damage_nonnegative CHECK ((damage_qty >= 0)),
    CONSTRAINT ck_warehouse_shortage_reports_expected_positive CHECK ((expected_qty > 0)),
    CONSTRAINT ck_warehouse_shortage_reports_good_nonnegative CHECK ((good_qty >= 0)),
    CONSTRAINT ck_warehouse_shortage_reports_missing_positive CHECK ((missing_qty > 0)),
    CONSTRAINT ck_warehouse_shortage_reports_source_roots CHECK (((((source_type)::text = 'PURCHASE'::text) AND (warehouse_receipt_id IS NOT NULL) AND (shipment_id IS NOT NULL) AND (shipment_line_id IS NOT NULL) AND (dispatch_id IS NOT NULL) AND (purchase_order_id IS NOT NULL) AND (purchase_order_line_id IS NOT NULL)) OR (((source_type)::text = 'DIRECT'::text) AND (warehouse_receipt_id IS NULL) AND (shipment_id IS NULL) AND (shipment_line_id IS NULL) AND (dispatch_id IS NULL) AND (purchase_order_id IS NULL) AND (purchase_order_line_id IS NULL)))),
    CONSTRAINT ck_warehouse_shortage_reports_source_type CHECK (((source_type)::text = ANY ((ARRAY['PURCHASE'::character varying, 'DIRECT'::character varying])::text[])))
);


--
-- Name: warehouse_shortage_reports_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.warehouse_shortage_reports ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.warehouse_shortage_reports_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: warehouse_stock_holding_lines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.warehouse_stock_holding_lines (
    id bigint NOT NULL,
    holding_id bigint NOT NULL,
    item_id bigint NOT NULL,
    inventory_receipt_id bigint NOT NULL,
    original_allocation_id bigint NOT NULL,
    original_location_id bigint NOT NULL,
    held_qty bigint NOT NULL,
    transferred_qty bigint DEFAULT '0'::bigint NOT NULL,
    CONSTRAINT ck_whhl_quantities CHECK (((held_qty > 0) AND (transferred_qty >= 0) AND (transferred_qty <= held_qty)))
);


--
-- Name: warehouse_stock_holding_lines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.warehouse_stock_holding_lines ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.warehouse_stock_holding_lines_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: warehouse_stock_holding_positions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.warehouse_stock_holding_positions (
    id bigint NOT NULL,
    holding_line_id bigint NOT NULL,
    inventory_receipt_id bigint NOT NULL,
    inventory_allocation_id bigint NOT NULL,
    location_id bigint NOT NULL,
    allocated_qty bigint NOT NULL,
    physical_moved_at timestamp with time zone,
    movement_activity_id bigint,
    return_location_id bigint,
    CONSTRAINT ck_whhp_qty CHECK ((allocated_qty >= 0))
);


--
-- Name: warehouse_stock_holding_positions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.warehouse_stock_holding_positions ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.warehouse_stock_holding_positions_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: warehouse_stock_holding_transfers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.warehouse_stock_holding_transfers (
    id bigint NOT NULL,
    holding_line_id bigint NOT NULL,
    transfer_out_id bigint NOT NULL,
    transfer_out_line_id bigint NOT NULL,
    inventory_allocation_id bigint NOT NULL,
    quantity bigint NOT NULL,
    created_at timestamp with time zone NOT NULL,
    CONSTRAINT ck_whht_qty CHECK ((quantity > 0))
);


--
-- Name: warehouse_stock_holding_transfers_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.warehouse_stock_holding_transfers ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.warehouse_stock_holding_transfers_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: warehouse_stock_holdings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.warehouse_stock_holdings (
    id bigint NOT NULL,
    holding_ref character varying(32) NOT NULL,
    warehouse_id bigint NOT NULL,
    hospital_id bigint,
    held_for character varying(255) NOT NULL,
    remarks text NOT NULL,
    status character varying(24) DEFAULT 'ACTIVE'::character varying NOT NULL,
    created_by bigint,
    created_at timestamp with time zone NOT NULL,
    cancelled_by bigint,
    cancelled_at timestamp with time zone,
    cancel_reason text,
    CONSTRAINT ck_whh_cancel_reason CHECK ((((status)::text <> 'CANCELLED'::text) OR ((cancel_reason IS NOT NULL) AND (btrim(cancel_reason) <> ''::text)))),
    CONSTRAINT ck_whh_required_text CHECK (((btrim((held_for)::text) <> ''::text) AND (btrim(remarks) <> ''::text))),
    CONSTRAINT ck_whh_status CHECK (((status)::text = ANY ((ARRAY['ACTIVE'::character varying, 'PARTIALLY TRANSFERRED'::character varying, 'TRANSFERRED OUT'::character varying, 'CANCELLED'::character varying])::text[])))
);


--
-- Name: warehouse_stock_holdings_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.warehouse_stock_holdings ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.warehouse_stock_holdings_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: warehouses; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.warehouses (
    id bigint NOT NULL,
    warehouse_code character varying(32) NOT NULL,
    warehouse_name character varying(160) NOT NULL,
    is_rack_based boolean DEFAULT true NOT NULL,
    is_3d_enabled boolean DEFAULT false NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    description text,
    address text,
    created_by bigint,
    updated_by bigint,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    CONSTRAINT ck_warehouses_code_normalized CHECK ((((warehouse_code)::text = upper(btrim((warehouse_code)::text))) AND ((warehouse_code)::text <> ''::text))),
    CONSTRAINT ck_warehouses_name_not_blank CHECK ((btrim((warehouse_name)::text) <> ''::text))
);


--
-- Name: warehouses_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.warehouses ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.warehouses_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: workflow_task_links; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.workflow_task_links (
    id bigint NOT NULL,
    task_id bigint NOT NULL,
    sales_order_request_id bigint,
    delivery_request_id bigint,
    delivery_offer_id bigint,
    stage character varying(40) NOT NULL,
    CONSTRAINT ck_workflow_task_subject CHECK ((((sales_order_request_id IS NOT NULL) AND (delivery_request_id IS NULL)) OR ((sales_order_request_id IS NULL) AND (delivery_request_id IS NOT NULL))))
);


--
-- Name: workflow_task_links_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

ALTER TABLE public.workflow_task_links ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME public.workflow_task_links_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: admin_action_reversals admin_action_reversals_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admin_action_reversals
    ADD CONSTRAINT admin_action_reversals_pkey PRIMARY KEY (id);


--
-- Name: appearance_profiles appearance_profiles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.appearance_profiles
    ADD CONSTRAINT appearance_profiles_pkey PRIMARY KEY (id);


--
-- Name: attention_preference_categories attention_preference_categories_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attention_preference_categories
    ADD CONSTRAINT attention_preference_categories_pkey PRIMARY KEY (id);


--
-- Name: attention_preferences attention_preferences_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attention_preferences
    ADD CONSTRAINT attention_preferences_pkey PRIMARY KEY (id);


--
-- Name: attention_preferences attention_preferences_user_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attention_preferences
    ADD CONSTRAINT attention_preferences_user_id_key UNIQUE (user_id);


--
-- Name: audit_events audit_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_pkey PRIMARY KEY (id);


--
-- Name: delivery_offer_revision_allocations delivery_offer_revision_allocations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_revision_allocations
    ADD CONSTRAINT delivery_offer_revision_allocations_pkey PRIMARY KEY (id);


--
-- Name: delivery_offer_revision_lines delivery_offer_revision_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_revision_lines
    ADD CONSTRAINT delivery_offer_revision_lines_pkey PRIMARY KEY (id);


--
-- Name: delivery_offer_revisions delivery_offer_revisions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_revisions
    ADD CONSTRAINT delivery_offer_revisions_pkey PRIMARY KEY (id);


--
-- Name: delivery_offer_suggestions delivery_offer_suggestions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_suggestions
    ADD CONSTRAINT delivery_offer_suggestions_pkey PRIMARY KEY (id);


--
-- Name: delivery_replacement_allocation_links delivery_replacement_allocation_links_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_allocation_links
    ADD CONSTRAINT delivery_replacement_allocation_links_pkey PRIMARY KEY (id);


--
-- Name: delivery_replacement_groups delivery_replacement_groups_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_groups
    ADD CONSTRAINT delivery_replacement_groups_pkey PRIMARY KEY (id);


--
-- Name: delivery_replacement_items delivery_replacement_items_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_items
    ADD CONSTRAINT delivery_replacement_items_pkey PRIMARY KEY (id);


--
-- Name: delivery_replacement_mappings delivery_replacement_mappings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_mappings
    ADD CONSTRAINT delivery_replacement_mappings_pkey PRIMARY KEY (id);


--
-- Name: delivery_replacement_originals delivery_replacement_originals_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_originals
    ADD CONSTRAINT delivery_replacement_originals_pkey PRIMARY KEY (id);


--
-- Name: delivery_replacement_rows delivery_replacement_rows_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_rows
    ADD CONSTRAINT delivery_replacement_rows_pkey PRIMARY KEY (id);


--
-- Name: delivery_request_approval_events delivery_request_approval_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_approval_events
    ADD CONSTRAINT delivery_request_approval_events_pkey PRIMARY KEY (id);


--
-- Name: delivery_request_approvals delivery_request_approvals_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_approvals
    ADD CONSTRAINT delivery_request_approvals_pkey PRIMARY KEY (id);


--
-- Name: delivery_request_lines delivery_request_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_lines
    ADD CONSTRAINT delivery_request_lines_pkey PRIMARY KEY (id);


--
-- Name: delivery_request_offer_allocation_lines delivery_request_offer_allocation_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offer_allocation_lines
    ADD CONSTRAINT delivery_request_offer_allocation_lines_pkey PRIMARY KEY (id);


--
-- Name: delivery_request_offer_lines delivery_request_offer_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offer_lines
    ADD CONSTRAINT delivery_request_offer_lines_pkey PRIMARY KEY (id);


--
-- Name: delivery_request_offers delivery_request_offers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offers
    ADD CONSTRAINT delivery_request_offers_pkey PRIMARY KEY (id);


--
-- Name: delivery_requests delivery_requests_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_requests
    ADD CONSTRAINT delivery_requests_pkey PRIMARY KEY (id);


--
-- Name: erp_email_attachments erp_email_attachments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_attachments
    ADD CONSTRAINT erp_email_attachments_pkey PRIMARY KEY (id);


--
-- Name: erp_email_messages erp_email_messages_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_messages
    ADD CONSTRAINT erp_email_messages_pkey PRIMARY KEY (id);


--
-- Name: erp_email_recipients erp_email_recipients_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_recipients
    ADD CONSTRAINT erp_email_recipients_pkey PRIMARY KEY (id);


--
-- Name: erp_email_sender erp_email_sender_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_sender
    ADD CONSTRAINT erp_email_sender_pkey PRIMARY KEY (id);


--
-- Name: erp_email_submissions erp_email_submissions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_submissions
    ADD CONSTRAINT erp_email_submissions_pkey PRIMARY KEY (id);


--
-- Name: factory_dispatch_line_batches factory_dispatch_line_batches_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_dispatch_line_batches
    ADD CONSTRAINT factory_dispatch_line_batches_pkey PRIMARY KEY (id);


--
-- Name: factory_dispatch_submissions factory_dispatch_submissions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_dispatch_submissions
    ADD CONSTRAINT factory_dispatch_submissions_pkey PRIMARY KEY (id);


--
-- Name: factory_internal_sends factory_internal_sends_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_internal_sends
    ADD CONSTRAINT factory_internal_sends_pkey PRIMARY KEY (id);


--
-- Name: factory_order_actions factory_order_actions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_order_actions
    ADD CONSTRAINT factory_order_actions_pkey PRIMARY KEY (id);


--
-- Name: factory_order_requests factory_order_requests_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_order_requests
    ADD CONSTRAINT factory_order_requests_pkey PRIMARY KEY (id);


--
-- Name: factory_purchase_order_documents factory_purchase_order_documents_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_purchase_order_documents
    ADD CONSTRAINT factory_purchase_order_documents_pkey PRIMARY KEY (id);


--
-- Name: factory_quantity_decisions factory_quantity_decisions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_quantity_decisions
    ADD CONSTRAINT factory_quantity_decisions_pkey PRIMARY KEY (id);


--
-- Name: factory_quantity_proposal_lines factory_quantity_proposal_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_quantity_proposal_lines
    ADD CONSTRAINT factory_quantity_proposal_lines_pkey PRIMARY KEY (id);


--
-- Name: factory_quantity_proposals factory_quantity_proposals_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_quantity_proposals
    ADD CONSTRAINT factory_quantity_proposals_pkey PRIMARY KEY (id);


--
-- Name: factory_response_draft_lines factory_response_draft_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_response_draft_lines
    ADD CONSTRAINT factory_response_draft_lines_pkey PRIMARY KEY (id);


--
-- Name: factory_supplier_access factory_supplier_access_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_supplier_access
    ADD CONSTRAINT factory_supplier_access_pkey PRIMARY KEY (id);


--
-- Name: hospital_item_codes hospital_item_codes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.hospital_item_codes
    ADD CONSTRAINT hospital_item_codes_pkey PRIMARY KEY (id);


--
-- Name: hospitals hospitals_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.hospitals
    ADD CONSTRAINT hospitals_pkey PRIMARY KEY (id);


--
-- Name: inbound_receipt_batches inbound_receipt_batches_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipt_batches
    ADD CONSTRAINT inbound_receipt_batches_pkey PRIMARY KEY (id);


--
-- Name: inbound_receipt_lines inbound_receipt_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipt_lines
    ADD CONSTRAINT inbound_receipt_lines_pkey PRIMARY KEY (id);


--
-- Name: inbound_receipts inbound_receipts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipts
    ADD CONSTRAINT inbound_receipts_pkey PRIMARY KEY (id);


--
-- Name: inventory_receipt_locations inventory_receipt_locations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_receipt_locations
    ADD CONSTRAINT inventory_receipt_locations_pkey PRIMARY KEY (id);


--
-- Name: inventory_receipts inventory_receipts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_receipts
    ADD CONSTRAINT inventory_receipts_pkey PRIMARY KEY (id);


--
-- Name: inventory_stock_removals inventory_stock_removals_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_stock_removals
    ADD CONSTRAINT inventory_stock_removals_pkey PRIMARY KEY (id);


--
-- Name: invoice_lines invoice_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invoice_lines
    ADD CONSTRAINT invoice_lines_pkey PRIMARY KEY (id);


--
-- Name: invoices invoices_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invoices
    ADD CONSTRAINT invoices_pkey PRIMARY KEY (id);


--
-- Name: item_types item_types_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.item_types
    ADD CONSTRAINT item_types_pkey PRIMARY KEY (id);


--
-- Name: items items_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.items
    ADD CONSTRAINT items_pkey PRIMARY KEY (id);


--
-- Name: legacy_0102_delivery_replacement_groups legacy_0102_delivery_replacement_groups_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.legacy_0102_delivery_replacement_groups
    ADD CONSTRAINT legacy_0102_delivery_replacement_groups_pkey PRIMARY KEY (id);


--
-- Name: legacy_0102_delivery_replacement_mappings legacy_0102_delivery_replacement_mappings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.legacy_0102_delivery_replacement_mappings
    ADD CONSTRAINT legacy_0102_delivery_replacement_mappings_pkey PRIMARY KEY (id);


--
-- Name: legacy_0102_delivery_replacement_mappings legacy_0102_uq_replacement_mapping_original; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.legacy_0102_delivery_replacement_mappings
    ADD CONSTRAINT legacy_0102_uq_replacement_mapping_original UNIQUE (replacement_row_id, delivery_request_line_id);


--
-- Name: local_factory_receipt_submissions local_factory_receipt_submissions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.local_factory_receipt_submissions
    ADD CONSTRAINT local_factory_receipt_submissions_pkey PRIMARY KEY (id);


--
-- Name: locations locations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locations
    ADD CONSTRAINT locations_pkey PRIMARY KEY (id);


--
-- Name: minimum_stock_import_rows minimum_stock_import_rows_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_import_rows
    ADD CONSTRAINT minimum_stock_import_rows_pkey PRIMARY KEY (id);


--
-- Name: minimum_stock_imports minimum_stock_imports_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_imports
    ADD CONSTRAINT minimum_stock_imports_pkey PRIMARY KEY (id);


--
-- Name: minimum_stock_levels minimum_stock_levels_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_levels
    ADD CONSTRAINT minimum_stock_levels_pkey PRIMARY KEY (item_id);


--
-- Name: navigation_main_module_overrides navigation_main_module_overrides_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.navigation_main_module_overrides
    ADD CONSTRAINT navigation_main_module_overrides_pkey PRIMARY KEY (id);


--
-- Name: navigation_submodule_overrides navigation_submodule_overrides_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.navigation_submodule_overrides
    ADD CONSTRAINT navigation_submodule_overrides_pkey PRIMARY KEY (id);


--
-- Name: notification_email_deliveries notification_email_deliveries_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_email_deliveries
    ADD CONSTRAINT notification_email_deliveries_pkey PRIMARY KEY (id);


--
-- Name: notifications notifications_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_pkey PRIMARY KEY (id);


--
-- Name: operations_batch_allocation_lines operations_batch_allocation_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_batch_allocation_lines
    ADD CONSTRAINT operations_batch_allocation_lines_pkey PRIMARY KEY (id);


--
-- Name: operations_batch_allocations operations_batch_allocations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_batch_allocations
    ADD CONSTRAINT operations_batch_allocations_pkey PRIMARY KEY (id);


--
-- Name: operations_booking_headers operations_booking_headers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_booking_headers
    ADD CONSTRAINT operations_booking_headers_pkey PRIMARY KEY (id);


--
-- Name: operations_bookings operations_bookings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_bookings
    ADD CONSTRAINT operations_bookings_pkey PRIMARY KEY (id);


--
-- Name: operations_historical_openings operations_historical_openings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_historical_openings
    ADD CONSTRAINT operations_historical_openings_pkey PRIMARY KEY (id);


--
-- Name: operations_import_file_chunks operations_import_file_chunks_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_import_file_chunks
    ADD CONSTRAINT operations_import_file_chunks_pkey PRIMARY KEY (id);


--
-- Name: operations_import_workers operations_import_workers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_import_workers
    ADD CONSTRAINT operations_import_workers_pkey PRIMARY KEY (id);


--
-- Name: operations_opening_corrections operations_opening_corrections_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_corrections
    ADD CONSTRAINT operations_opening_corrections_pkey PRIMARY KEY (id);


--
-- Name: operations_opening_import_batches operations_opening_import_batches_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_batches
    ADD CONSTRAINT operations_opening_import_batches_pkey PRIMARY KEY (id);


--
-- Name: operations_opening_import_invoice_selections operations_opening_import_invoice_selections_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_invoice_selections
    ADD CONSTRAINT operations_opening_import_invoice_selections_pkey PRIMARY KEY (id);


--
-- Name: operations_opening_import_rows operations_opening_import_rows_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_rows
    ADD CONSTRAINT operations_opening_import_rows_pkey PRIMARY KEY (id);


--
-- Name: operations_opening_invoice_matches operations_opening_invoice_matches_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_invoice_matches
    ADD CONSTRAINT operations_opening_invoice_matches_pkey PRIMARY KEY (id);


--
-- Name: operations_order_lines operations_order_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_order_lines
    ADD CONSTRAINT operations_order_lines_pkey PRIMARY KEY (id);


--
-- Name: operations_orders operations_orders_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_orders
    ADD CONSTRAINT operations_orders_pkey PRIMARY KEY (id);


--
-- Name: operations_po_import_changes operations_po_import_changes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_po_import_changes
    ADD CONSTRAINT operations_po_import_changes_pkey PRIMARY KEY (id);


--
-- Name: operations_sales_transfers operations_sales_transfers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_sales_transfers
    ADD CONSTRAINT operations_sales_transfers_pkey PRIMARY KEY (id);


--
-- Name: password_reset_requests password_reset_requests_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.password_reset_requests
    ADD CONSTRAINT password_reset_requests_pkey PRIMARY KEY (id);


--
-- Name: po_types po_types_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.po_types
    ADD CONSTRAINT po_types_pkey PRIMARY KEY (id);


--
-- Name: purchase_order_amendment_lines purchase_order_amendment_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_amendment_lines
    ADD CONSTRAINT purchase_order_amendment_lines_pkey PRIMARY KEY (id);


--
-- Name: purchase_order_amendments purchase_order_amendments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_amendments
    ADD CONSTRAINT purchase_order_amendments_pkey PRIMARY KEY (id);


--
-- Name: purchase_order_cancellation_actions purchase_order_cancellation_actions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_actions
    ADD CONSTRAINT purchase_order_cancellation_actions_pkey PRIMARY KEY (id);


--
-- Name: purchase_order_cancellation_request_lines purchase_order_cancellation_request_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_request_lines
    ADD CONSTRAINT purchase_order_cancellation_request_lines_pkey PRIMARY KEY (id);


--
-- Name: purchase_order_cancellation_requests purchase_order_cancellation_requests_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_requests
    ADD CONSTRAINT purchase_order_cancellation_requests_pkey PRIMARY KEY (id);


--
-- Name: purchase_order_correction_lines purchase_order_correction_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_correction_lines
    ADD CONSTRAINT purchase_order_correction_lines_pkey PRIMARY KEY (id);


--
-- Name: purchase_order_corrections purchase_order_corrections_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_corrections
    ADD CONSTRAINT purchase_order_corrections_pkey PRIMARY KEY (id);


--
-- Name: purchase_order_dispatch_lines purchase_order_dispatch_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_dispatch_lines
    ADD CONSTRAINT purchase_order_dispatch_lines_pkey PRIMARY KEY (id);


--
-- Name: purchase_order_dispatches purchase_order_dispatches_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_dispatches
    ADD CONSTRAINT purchase_order_dispatches_pkey PRIMARY KEY (id);


--
-- Name: purchase_order_email_attempts purchase_order_email_attempts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_email_attempts
    ADD CONSTRAINT purchase_order_email_attempts_pkey PRIMARY KEY (id);


--
-- Name: purchase_order_lines purchase_order_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_lines
    ADD CONSTRAINT purchase_order_lines_pkey PRIMARY KEY (id);


--
-- Name: purchase_order_ready_events purchase_order_ready_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_ready_events
    ADD CONSTRAINT purchase_order_ready_events_pkey PRIMARY KEY (id);


--
-- Name: purchase_order_shortfalls purchase_order_shortfalls_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_shortfalls
    ADD CONSTRAINT purchase_order_shortfalls_pkey PRIMARY KEY (id);


--
-- Name: purchase_order_updates purchase_order_updates_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_updates
    ADD CONSTRAINT purchase_order_updates_pkey PRIMARY KEY (id);


--
-- Name: purchase_orders purchase_orders_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_orders
    ADD CONSTRAINT purchase_orders_pkey PRIMARY KEY (id);


--
-- Name: ready_dispatch_allocations ready_dispatch_allocations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_dispatch_allocations
    ADD CONSTRAINT ready_dispatch_allocations_pkey PRIMARY KEY (id);


--
-- Name: ready_dispatch_batches ready_dispatch_batches_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_dispatch_batches
    ADD CONSTRAINT ready_dispatch_batches_pkey PRIMARY KEY (id);


--
-- Name: ready_to_ship_lines ready_to_ship_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship_lines
    ADD CONSTRAINT ready_to_ship_lines_pkey PRIMARY KEY (id);


--
-- Name: ready_to_ship ready_to_ship_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship
    ADD CONSTRAINT ready_to_ship_pkey PRIMARY KEY (id);


--
-- Name: ready_to_ship_releases ready_to_ship_releases_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship_releases
    ADD CONSTRAINT ready_to_ship_releases_pkey PRIMARY KEY (id);


--
-- Name: reference_counters reference_counters_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.reference_counters
    ADD CONSTRAINT reference_counters_pkey PRIMARY KEY (id);


--
-- Name: sales_areas sales_areas_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_areas
    ADD CONSTRAINT sales_areas_pkey PRIMARY KEY (id);


--
-- Name: sales_order_approval_lines sales_order_approval_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_approval_lines
    ADD CONSTRAINT sales_order_approval_lines_pkey PRIMARY KEY (id);


--
-- Name: sales_order_approvals sales_order_approvals_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_approvals
    ADD CONSTRAINT sales_order_approvals_pkey PRIMARY KEY (id);


--
-- Name: sales_order_line_changes sales_order_line_changes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_line_changes
    ADD CONSTRAINT sales_order_line_changes_pkey PRIMARY KEY (id);


--
-- Name: sales_order_request_lines sales_order_request_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_request_lines
    ADD CONSTRAINT sales_order_request_lines_pkey PRIMARY KEY (id);


--
-- Name: sales_order_requests sales_order_requests_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_requests
    ADD CONSTRAINT sales_order_requests_pkey PRIMARY KEY (id);


--
-- Name: sales_profiles sales_profiles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_profiles
    ADD CONSTRAINT sales_profiles_pkey PRIMARY KEY (id);


--
-- Name: shipment_activities shipment_activities_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_activities
    ADD CONSTRAINT shipment_activities_pkey PRIMARY KEY (id);


--
-- Name: shipment_comments shipment_comments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_comments
    ADD CONSTRAINT shipment_comments_pkey PRIMARY KEY (id);


--
-- Name: shipment_line_batches shipment_line_batches_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_line_batches
    ADD CONSTRAINT shipment_line_batches_pkey PRIMARY KEY (id);


--
-- Name: shipment_lines shipment_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_lines
    ADD CONSTRAINT shipment_lines_pkey PRIMARY KEY (id);


--
-- Name: shipments shipments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipments
    ADD CONSTRAINT shipments_pkey PRIMARY KEY (id);


--
-- Name: stock_activities stock_activities_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_activities
    ADD CONSTRAINT stock_activities_pkey PRIMARY KEY (id);


--
-- Name: supplier_confirmation_event_lines supplier_confirmation_event_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_confirmation_event_lines
    ADD CONSTRAINT supplier_confirmation_event_lines_pkey PRIMARY KEY (id);


--
-- Name: supplier_confirmation_events supplier_confirmation_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_confirmation_events
    ADD CONSTRAINT supplier_confirmation_events_pkey PRIMARY KEY (id);


--
-- Name: supplier_response_lines supplier_response_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_response_lines
    ADD CONSTRAINT supplier_response_lines_pkey PRIMARY KEY (id);


--
-- Name: supplier_responses supplier_responses_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_responses
    ADD CONSTRAINT supplier_responses_pkey PRIMARY KEY (id);


--
-- Name: suppliers suppliers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.suppliers
    ADD CONSTRAINT suppliers_pkey PRIMARY KEY (id);


--
-- Name: table_layout_columns table_layout_columns_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.table_layout_columns
    ADD CONSTRAINT table_layout_columns_pkey PRIMARY KEY (id);


--
-- Name: table_layouts table_layouts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.table_layouts
    ADD CONSTRAINT table_layouts_pkey PRIMARY KEY (id);


--
-- Name: task_assignments task_assignments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.task_assignments
    ADD CONSTRAINT task_assignments_pkey PRIMARY KEY (id);


--
-- Name: task_messages task_messages_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.task_messages
    ADD CONSTRAINT task_messages_pkey PRIMARY KEY (id);


--
-- Name: tasks tasks_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tasks
    ADD CONSTRAINT tasks_pkey PRIMARY KEY (id);


--
-- Name: transfer_out_batch_lines transfer_out_batch_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_batch_lines
    ADD CONSTRAINT transfer_out_batch_lines_pkey PRIMARY KEY (id);


--
-- Name: transfer_out_lines transfer_out_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_lines
    ADD CONSTRAINT transfer_out_lines_pkey PRIMARY KEY (id);


--
-- Name: transfer_out_replacement_original_lines transfer_out_replacement_original_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_replacement_original_lines
    ADD CONSTRAINT transfer_out_replacement_original_lines_pkey PRIMARY KEY (id);


--
-- Name: transfer_out_return_lines transfer_out_return_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_return_lines
    ADD CONSTRAINT transfer_out_return_lines_pkey PRIMARY KEY (id);


--
-- Name: transfer_out_return_locations transfer_out_return_locations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_return_locations
    ADD CONSTRAINT transfer_out_return_locations_pkey PRIMARY KEY (id);


--
-- Name: transfer_out_returns transfer_out_returns_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_returns
    ADD CONSTRAINT transfer_out_returns_pkey PRIMARY KEY (id);


--
-- Name: transfer_outs transfer_outs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_outs
    ADD CONSTRAINT transfer_outs_pkey PRIMARY KEY (id);


--
-- Name: admin_action_reversals uq_admin_reversal_compensation; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admin_action_reversals
    ADD CONSTRAINT uq_admin_reversal_compensation UNIQUE (compensation_event_id);


--
-- Name: admin_action_reversals uq_admin_reversal_event; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admin_action_reversals
    ADD CONSTRAINT uq_admin_reversal_event UNIQUE (reversal_event_id);


--
-- Name: admin_action_reversals uq_admin_reversal_original; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admin_action_reversals
    ADD CONSTRAINT uq_admin_reversal_original UNIQUE (original_event_id);


--
-- Name: admin_action_reversals uq_admin_reversal_request; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admin_action_reversals
    ADD CONSTRAINT uq_admin_reversal_request UNIQUE (actor_id, request_key);


--
-- Name: appearance_profiles uq_appearance_profile_page_theme; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.appearance_profiles
    ADD CONSTRAINT uq_appearance_profile_page_theme UNIQUE (page_key, theme);


--
-- Name: attention_preference_categories uq_attention_preference_category; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attention_preference_categories
    ADD CONSTRAINT uq_attention_preference_category UNIQUE (preference_id, category_key);


--
-- Name: delivery_replacement_items uq_delivery_group_item; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_items
    ADD CONSTRAINT uq_delivery_group_item UNIQUE (group_id, item_id);


--
-- Name: delivery_replacement_mappings uq_delivery_group_mapping; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_mappings
    ADD CONSTRAINT uq_delivery_group_mapping UNIQUE (original_id, replacement_id);


--
-- Name: delivery_replacement_originals uq_delivery_group_original; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_originals
    ADD CONSTRAINT uq_delivery_group_original UNIQUE (group_id, request_line_id);


--
-- Name: delivery_request_offers uq_delivery_offer_revision; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offers
    ADD CONSTRAINT uq_delivery_offer_revision UNIQUE (delivery_request_id, revision_number);


--
-- Name: delivery_request_offers uq_delivery_offer_submission; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offers
    ADD CONSTRAINT uq_delivery_offer_submission UNIQUE (delivery_request_id, submission_token);


--
-- Name: delivery_replacement_groups uq_delivery_replacement_group_position; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_groups
    ADD CONSTRAINT uq_delivery_replacement_group_position UNIQUE (offer_id, version, "position");


--
-- Name: delivery_request_approvals uq_delivery_request_approvals_request; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_approvals
    ADD CONSTRAINT uq_delivery_request_approvals_request UNIQUE (delivery_request_id);


--
-- Name: delivery_request_lines uq_delivery_request_lines_request_operations_entry; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_lines
    ADD CONSTRAINT uq_delivery_request_lines_request_operations_entry UNIQUE (delivery_request_id, operations_entry_id);


--
-- Name: delivery_request_lines uq_delivery_request_lines_request_source_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_lines
    ADD CONSTRAINT uq_delivery_request_lines_request_source_line UNIQUE (delivery_request_id, source_order_line_id);


--
-- Name: delivery_request_offers uq_delivery_request_offers_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offers
    ADD CONSTRAINT uq_delivery_request_offers_ref UNIQUE (offer_ref);


--
-- Name: delivery_request_offers uq_delivery_request_offers_request; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offers
    ADD CONSTRAINT uq_delivery_request_offers_request UNIQUE (delivery_request_id);


--
-- Name: delivery_requests uq_delivery_requests_celiac_submission; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_requests
    ADD CONSTRAINT uq_delivery_requests_celiac_submission UNIQUE (requested_by_user_id, celiac_submission_key);


--
-- Name: delivery_requests uq_delivery_requests_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_requests
    ADD CONSTRAINT uq_delivery_requests_ref UNIQUE (request_ref);


--
-- Name: delivery_offer_revision_lines uq_delivery_revision_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_revision_lines
    ADD CONSTRAINT uq_delivery_revision_line UNIQUE (revision_id, request_line_id);


--
-- Name: delivery_offer_revisions uq_delivery_revision_version; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_revisions
    ADD CONSTRAINT uq_delivery_revision_version UNIQUE (offer_id, version);


--
-- Name: delivery_request_offer_allocation_lines uq_dr_offer_alloc_line_source; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offer_allocation_lines
    ADD CONSTRAINT uq_dr_offer_alloc_line_source UNIQUE (offer_line_id, inventory_allocation_id);


--
-- Name: delivery_request_offer_lines uq_dr_offer_lines_offer_request_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offer_lines
    ADD CONSTRAINT uq_dr_offer_lines_offer_request_line UNIQUE (offer_id, delivery_request_line_id);


--
-- Name: delivery_offer_suggestions uq_dr_suggestion_revision_line_item; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_suggestions
    ADD CONSTRAINT uq_dr_suggestion_revision_line_item UNIQUE (revision_id, request_line_id, replacement_item_id);


--
-- Name: delivery_request_approval_events uq_drq_approval_event_audit; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_approval_events
    ADD CONSTRAINT uq_drq_approval_event_audit UNIQUE (audit_event_id);


--
-- Name: delivery_request_approval_events uq_drq_approval_event_version; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_approval_events
    ADD CONSTRAINT uq_drq_approval_event_version UNIQUE (approval_id, version);


--
-- Name: erp_email_messages uq_erp_email_message_idempotency; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_messages
    ADD CONSTRAINT uq_erp_email_message_idempotency UNIQUE (idempotency_key);


--
-- Name: erp_email_messages uq_erp_email_notification_delivery; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_messages
    ADD CONSTRAINT uq_erp_email_notification_delivery UNIQUE (notification_delivery_id);


--
-- Name: erp_email_recipients uq_erp_email_recipient; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_recipients
    ADD CONSTRAINT uq_erp_email_recipient UNIQUE (message_id, email);


--
-- Name: erp_email_submissions uq_erp_email_submission_number; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_submissions
    ADD CONSTRAINT uq_erp_email_submission_number UNIQUE (message_id, attempt_number);


--
-- Name: factory_dispatch_submissions uq_factory_dispatch_canonical_dispatch; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_dispatch_submissions
    ADD CONSTRAINT uq_factory_dispatch_canonical_dispatch UNIQUE (dispatch_id);


--
-- Name: factory_dispatch_submissions uq_factory_dispatch_po_request; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_dispatch_submissions
    ADD CONSTRAINT uq_factory_dispatch_po_request UNIQUE (purchase_order_id, request_key);


--
-- Name: factory_purchase_order_documents uq_factory_document_id_po; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_purchase_order_documents
    ADD CONSTRAINT uq_factory_document_id_po UNIQUE (id, purchase_order_id);


--
-- Name: factory_response_draft_lines uq_factory_draft_user_po_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_response_draft_lines
    ADD CONSTRAINT uq_factory_draft_user_po_line UNIQUE (user_id, purchase_order_line_id);


--
-- Name: factory_internal_sends uq_factory_internal_send_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_internal_sends
    ADD CONSTRAINT uq_factory_internal_send_key UNIQUE (purchase_order_id, request_key);


--
-- Name: factory_order_actions uq_factory_order_action_request_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_order_actions
    ADD CONSTRAINT uq_factory_order_action_request_key UNIQUE (factory_order_request_id, request_key);


--
-- Name: factory_order_requests uq_factory_order_request_po; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_order_requests
    ADD CONSTRAINT uq_factory_order_request_po UNIQUE (purchase_order_id);


--
-- Name: factory_purchase_order_documents uq_factory_po_document_version; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_purchase_order_documents
    ADD CONSTRAINT uq_factory_po_document_version UNIQUE (purchase_order_id, document_version);


--
-- Name: factory_quantity_decisions uq_factory_quantity_decision_proposal; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_quantity_decisions
    ADD CONSTRAINT uq_factory_quantity_decision_proposal UNIQUE (proposal_id);


--
-- Name: factory_quantity_proposals uq_factory_quantity_proposal_id_po; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_quantity_proposals
    ADD CONSTRAINT uq_factory_quantity_proposal_id_po UNIQUE (id, purchase_order_id);


--
-- Name: factory_quantity_proposal_lines uq_factory_quantity_proposal_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_quantity_proposal_lines
    ADD CONSTRAINT uq_factory_quantity_proposal_line UNIQUE (proposal_id, purchase_order_line_id);


--
-- Name: factory_quantity_proposals uq_factory_quantity_proposal_po_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_quantity_proposals
    ADD CONSTRAINT uq_factory_quantity_proposal_po_key UNIQUE (purchase_order_id, request_key);


--
-- Name: factory_order_requests uq_factory_request_id_po; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_order_requests
    ADD CONSTRAINT uq_factory_request_id_po UNIQUE (id, purchase_order_id);


--
-- Name: factory_supplier_access uq_factory_supplier_access_user_supplier; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_supplier_access
    ADD CONSTRAINT uq_factory_supplier_access_user_supplier UNIQUE (user_id, supplier_id);


--
-- Name: hospital_item_codes uq_hospital_item_code_pair; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.hospital_item_codes
    ADD CONSTRAINT uq_hospital_item_code_pair UNIQUE (hospital_id, item_id);


--
-- Name: hospitals uq_hospitals_name_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.hospitals
    ADD CONSTRAINT uq_hospitals_name_key UNIQUE (name_key);


--
-- Name: inbound_receipt_batches uq_inbound_receipt_batches_inventory_receipt; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipt_batches
    ADD CONSTRAINT uq_inbound_receipt_batches_inventory_receipt UNIQUE (inventory_receipt_id);


--
-- Name: inbound_receipt_batches uq_inbound_receipt_batches_warehouse_receipt; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipt_batches
    ADD CONSTRAINT uq_inbound_receipt_batches_warehouse_receipt UNIQUE (warehouse_receipt_id);


--
-- Name: inbound_receipts uq_inbound_receipts_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipts
    ADD CONSTRAINT uq_inbound_receipts_ref UNIQUE (receipt_ref);


--
-- Name: inventory_receipt_locations uq_inventory_receipt_location_once; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_receipt_locations
    ADD CONSTRAINT uq_inventory_receipt_location_once UNIQUE (receipt_id, location_id);


--
-- Name: inventory_receipts uq_inventory_receipts_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_receipts
    ADD CONSTRAINT uq_inventory_receipts_ref UNIQUE (inventory_ref);


--
-- Name: inventory_stock_removals uq_inventory_stock_removals_receipt; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_stock_removals
    ADD CONSTRAINT uq_inventory_stock_removals_receipt UNIQUE (inventory_receipt_id);


--
-- Name: inventory_stock_removals uq_inventory_stock_removals_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_stock_removals
    ADD CONSTRAINT uq_inventory_stock_removals_ref UNIQUE (removal_ref);


--
-- Name: invoices uq_invoices_number_norm; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invoices
    ADD CONSTRAINT uq_invoices_number_norm UNIQUE (invoice_number_norm);


--
-- Name: item_types uq_item_types_code; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.item_types
    ADD CONSTRAINT uq_item_types_code UNIQUE (code);


--
-- Name: items uq_items_item_code; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.items
    ADD CONSTRAINT uq_items_item_code UNIQUE (item_code);


--
-- Name: items uq_items_item_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.items
    ADD CONSTRAINT uq_items_item_ref UNIQUE (item_ref);


--
-- Name: items uq_items_nupco_code; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.items
    ADD CONSTRAINT uq_items_nupco_code UNIQUE (nupco_code);


--
-- Name: local_factory_receipt_submissions uq_local_receipt_inbound; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.local_factory_receipt_submissions
    ADD CONSTRAINT uq_local_receipt_inbound UNIQUE (inbound_receipt_id);


--
-- Name: local_factory_receipt_submissions uq_local_receipt_po_request; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.local_factory_receipt_submissions
    ADD CONSTRAINT uq_local_receipt_po_request UNIQUE (purchase_order_id, request_key);


--
-- Name: locations uq_locations_location_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locations
    ADD CONSTRAINT uq_locations_location_ref UNIQUE (location_ref);


--
-- Name: minimum_stock_import_rows uq_minimum_stock_import_row; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_import_rows
    ADD CONSTRAINT uq_minimum_stock_import_row UNIQUE (import_id, row_number);


--
-- Name: navigation_main_module_overrides uq_navigation_main_override_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.navigation_main_module_overrides
    ADD CONSTRAINT uq_navigation_main_override_key UNIQUE (module_key);


--
-- Name: navigation_submodule_overrides uq_navigation_sub_override_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.navigation_submodule_overrides
    ADD CONSTRAINT uq_navigation_sub_override_key UNIQUE (submodule_key);


--
-- Name: notification_email_deliveries uq_notification_email_deliveries_notification; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_email_deliveries
    ADD CONSTRAINT uq_notification_email_deliveries_notification UNIQUE (notification_id);


--
-- Name: notification_email_deliveries uq_notification_email_deliveries_recipient_event; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_email_deliveries
    ADD CONSTRAINT uq_notification_email_deliveries_recipient_event UNIQUE (recipient_user_id, event_key);


--
-- Name: notifications uq_notifications_recipient_event; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT uq_notifications_recipient_event UNIQUE (recipient_user_id, event_key);


--
-- Name: operations_batch_allocation_lines uq_operations_batch_allocation_line_source; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_batch_allocation_lines
    ADD CONSTRAINT uq_operations_batch_allocation_line_source UNIQUE (allocation_id, inventory_allocation_id);


--
-- Name: operations_batch_allocations uq_operations_batch_allocations_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_batch_allocations
    ADD CONSTRAINT uq_operations_batch_allocations_ref UNIQUE (allocation_ref);


--
-- Name: operations_booking_headers uq_operations_booking_headers_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_booking_headers
    ADD CONSTRAINT uq_operations_booking_headers_ref UNIQUE (booking_ref);


--
-- Name: operations_booking_headers uq_operations_booking_headers_source_delivery_request; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_booking_headers
    ADD CONSTRAINT uq_operations_booking_headers_source_delivery_request UNIQUE (source_delivery_request_id);


--
-- Name: operations_bookings uq_operations_bookings_source_delivery_request_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_bookings
    ADD CONSTRAINT uq_operations_bookings_source_delivery_request_line UNIQUE (source_delivery_request_line_id);


--
-- Name: operations_bookings uq_operations_bookings_transfer_out; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_bookings
    ADD CONSTRAINT uq_operations_bookings_transfer_out UNIQUE (transfer_out_id);


--
-- Name: operations_order_lines uq_operations_order_lines_order_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_order_lines
    ADD CONSTRAINT uq_operations_order_lines_order_line UNIQUE (operations_order_id, line_number);


--
-- Name: operations_orders uq_operations_orders_external_po; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_orders
    ADD CONSTRAINT uq_operations_orders_external_po UNIQUE (external_po_number);


--
-- Name: operations_orders uq_operations_orders_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_orders
    ADD CONSTRAINT uq_operations_orders_ref UNIQUE (operations_ref);


--
-- Name: operations_historical_openings uq_ops_historical_opening_import_row; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_historical_openings
    ADD CONSTRAINT uq_ops_historical_opening_import_row UNIQUE (import_row_id);


--
-- Name: operations_historical_openings uq_ops_historical_opening_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_historical_openings
    ADD CONSTRAINT uq_ops_historical_opening_line UNIQUE (operations_line_id);


--
-- Name: operations_import_file_chunks uq_ops_import_file_chunk; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_import_file_chunks
    ADD CONSTRAINT uq_ops_import_file_chunk UNIQUE (batch_id, ordinal);


--
-- Name: operations_opening_import_batches uq_ops_import_request_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_batches
    ADD CONSTRAINT uq_ops_import_request_key UNIQUE (created_by, request_key);


--
-- Name: operations_import_workers uq_ops_import_worker_instance; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_import_workers
    ADD CONSTRAINT uq_ops_import_worker_instance UNIQUE (instance);


--
-- Name: operations_opening_corrections uq_ops_opening_correction_version; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_corrections
    ADD CONSTRAINT uq_ops_opening_correction_version UNIQUE (opening_id, version);


--
-- Name: operations_opening_import_batches uq_ops_opening_import_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_batches
    ADD CONSTRAINT uq_ops_opening_import_ref UNIQUE (reference);


--
-- Name: operations_opening_invoice_matches uq_ops_opening_match_invoice_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_invoice_matches
    ADD CONSTRAINT uq_ops_opening_match_invoice_line UNIQUE (invoice_line_id);


--
-- Name: operations_opening_import_invoice_selections uq_ops_opening_stage_invoice; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_invoice_selections
    ADD CONSTRAINT uq_ops_opening_stage_invoice UNIQUE (stage_row_id, invoice_line_id);


--
-- Name: operations_opening_import_rows uq_ops_opening_stage_row; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_rows
    ADD CONSTRAINT uq_ops_opening_stage_row UNIQUE (batch_id, excel_row);


--
-- Name: operations_po_import_changes uq_ops_po_import_change_field; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_po_import_changes
    ADD CONSTRAINT uq_ops_po_import_change_field UNIQUE (stage_row_id, field_name);


--
-- Name: purchase_order_amendment_lines uq_po_amendment_added_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_amendment_lines
    ADD CONSTRAINT uq_po_amendment_added_line UNIQUE (purchase_order_line_id);


--
-- Name: purchase_order_amendments uq_po_amendment_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_amendments
    ADD CONSTRAINT uq_po_amendment_ref UNIQUE (amendment_ref);


--
-- Name: purchase_order_amendments uq_po_amendment_request; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_amendments
    ADD CONSTRAINT uq_po_amendment_request UNIQUE (purchase_order_id, request_key);


--
-- Name: purchase_order_amendments uq_po_amendment_version; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_amendments
    ADD CONSTRAINT uq_po_amendment_version UNIQUE (purchase_order_id, document_version);


--
-- Name: purchase_order_cancellation_request_lines uq_po_cancel_request_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_request_lines
    ADD CONSTRAINT uq_po_cancel_request_line UNIQUE (cancellation_request_id, purchase_order_line_id);


--
-- Name: purchase_order_cancellation_actions uq_po_cancellation_actions_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_actions
    ADD CONSTRAINT uq_po_cancellation_actions_ref UNIQUE (action_ref);


--
-- Name: purchase_order_cancellation_requests uq_po_cancellation_requests_po_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_requests
    ADD CONSTRAINT uq_po_cancellation_requests_po_key UNIQUE (purchase_order_id, request_key);


--
-- Name: purchase_order_cancellation_requests uq_po_cancellation_requests_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_requests
    ADD CONSTRAINT uq_po_cancellation_requests_ref UNIQUE (request_ref);


--
-- Name: purchase_order_corrections uq_po_correction_id_po; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_corrections
    ADD CONSTRAINT uq_po_correction_id_po UNIQUE (id, purchase_order_id);


--
-- Name: purchase_order_corrections uq_po_correction_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_corrections
    ADD CONSTRAINT uq_po_correction_key UNIQUE (purchase_order_id, request_key);


--
-- Name: purchase_order_correction_lines uq_po_correction_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_correction_lines
    ADD CONSTRAINT uq_po_correction_line UNIQUE (correction_id, purchase_order_line_id);


--
-- Name: purchase_order_dispatch_lines uq_po_dispatch_lines_dispatch_po_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_dispatch_lines
    ADD CONSTRAINT uq_po_dispatch_lines_dispatch_po_line UNIQUE (dispatch_id, purchase_order_line_id);


--
-- Name: purchase_order_email_attempts uq_po_email_attempt_request; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_email_attempts
    ADD CONSTRAINT uq_po_email_attempt_request UNIQUE (purchase_order_id, request_key);


--
-- Name: purchase_order_ready_events uq_po_ready_request_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_ready_events
    ADD CONSTRAINT uq_po_ready_request_key UNIQUE (request_key);


--
-- Name: purchase_order_shortfalls uq_po_shortfalls_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_shortfalls
    ADD CONSTRAINT uq_po_shortfalls_ref UNIQUE (shortfall_ref);


--
-- Name: purchase_order_shortfalls uq_po_shortfalls_response_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_shortfalls
    ADD CONSTRAINT uq_po_shortfalls_response_line UNIQUE (supplier_response_line_id);


--
-- Name: purchase_order_updates uq_po_update_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_updates
    ADD CONSTRAINT uq_po_update_key UNIQUE (purchase_order_id, request_key);


--
-- Name: purchase_order_dispatches uq_purchase_order_dispatches_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_dispatches
    ADD CONSTRAINT uq_purchase_order_dispatches_ref UNIQUE (dispatch_ref);


--
-- Name: purchase_order_email_attempts uq_purchase_order_email_attempts_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_email_attempts
    ADD CONSTRAINT uq_purchase_order_email_attempts_ref UNIQUE (email_ref);


--
-- Name: purchase_order_lines uq_purchase_order_lines_id_po; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_lines
    ADD CONSTRAINT uq_purchase_order_lines_id_po UNIQUE (id, purchase_order_id);


--
-- Name: purchase_order_lines uq_purchase_order_lines_po_number; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_lines
    ADD CONSTRAINT uq_purchase_order_lines_po_number UNIQUE (purchase_order_id, line_number);


--
-- Name: purchase_orders uq_purchase_orders_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_orders
    ADD CONSTRAINT uq_purchase_orders_ref UNIQUE (po_ref);


--
-- Name: ready_dispatch_batches uq_ready_dispatch_batch_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_dispatch_batches
    ADD CONSTRAINT uq_ready_dispatch_batch_ref UNIQUE (batch_ref);


--
-- Name: ready_dispatch_batches uq_ready_dispatch_batch_request; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_dispatch_batches
    ADD CONSTRAINT uq_ready_dispatch_batch_request UNIQUE (request_key);


--
-- Name: ready_dispatch_allocations uq_ready_dispatch_batch_source; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_dispatch_allocations
    ADD CONSTRAINT uq_ready_dispatch_batch_source UNIQUE (batch_id, ready_line_id);


--
-- Name: ready_to_ship_lines uq_ready_lines_legacy_event; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship_lines
    ADD CONSTRAINT uq_ready_lines_legacy_event UNIQUE (legacy_ready_event_id);


--
-- Name: ready_to_ship_lines uq_ready_lines_parent_po_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship_lines
    ADD CONSTRAINT uq_ready_lines_parent_po_line UNIQUE (ready_id, purchase_order_line_id);


--
-- Name: ready_to_ship_releases uq_ready_release_request_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship_releases
    ADD CONSTRAINT uq_ready_release_request_line UNIQUE (request_key, ready_line_id);


--
-- Name: ready_to_ship uq_ready_to_ship_legacy_po; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship
    ADD CONSTRAINT uq_ready_to_ship_legacy_po UNIQUE (legacy_purchase_order_id);


--
-- Name: ready_to_ship uq_ready_to_ship_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship
    ADD CONSTRAINT uq_ready_to_ship_ref UNIQUE (ready_ref);


--
-- Name: ready_to_ship uq_ready_to_ship_request; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship
    ADD CONSTRAINT uq_ready_to_ship_request UNIQUE (request_key);


--
-- Name: reference_counters uq_reference_counter_prefix_date; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.reference_counters
    ADD CONSTRAINT uq_reference_counter_prefix_date UNIQUE (prefix, business_date);


--
-- Name: delivery_replacement_allocation_links uq_replacement_allocation_once; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_allocation_links
    ADD CONSTRAINT uq_replacement_allocation_once UNIQUE (offer_allocation_id);


--
-- Name: delivery_replacement_rows uq_replacement_group_item; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_rows
    ADD CONSTRAINT uq_replacement_group_item UNIQUE (group_id, item_id);


--
-- Name: sales_order_approval_lines uq_sales_approval_line_position; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_approval_lines
    ADD CONSTRAINT uq_sales_approval_line_position UNIQUE (approval_id, "position");


--
-- Name: sales_order_approvals uq_sales_approval_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_approvals
    ADD CONSTRAINT uq_sales_approval_ref UNIQUE (request_ref);


--
-- Name: sales_order_approvals uq_sales_approval_submit; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_approvals
    ADD CONSTRAINT uq_sales_approval_submit UNIQUE (requester_id, submission_token);


--
-- Name: sales_order_line_changes uq_sales_line_change_submit; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_line_changes
    ADD CONSTRAINT uq_sales_line_change_submit UNIQUE (requester_id, submission_token);


--
-- Name: sales_profiles uq_sales_profiles_user; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_profiles
    ADD CONSTRAINT uq_sales_profiles_user UNIQUE (user_id);


--
-- Name: sales_order_request_lines uq_sales_request_approved_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_request_lines
    ADD CONSTRAINT uq_sales_request_approved_line UNIQUE (approved_line_id);


--
-- Name: sales_order_request_lines uq_sales_request_line_number; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_request_lines
    ADD CONSTRAINT uq_sales_request_line_number UNIQUE (request_id, line_number);


--
-- Name: sales_order_requests uq_sales_request_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_requests
    ADD CONSTRAINT uq_sales_request_ref UNIQUE (request_ref);


--
-- Name: sales_order_requests uq_sales_request_submission; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_requests
    ADD CONSTRAINT uq_sales_request_submission UNIQUE (requested_by_user_id, submission_token);


--
-- Name: shipment_activities uq_shipment_activities_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_activities
    ADD CONSTRAINT uq_shipment_activities_ref UNIQUE (activity_ref);


--
-- Name: shipment_lines uq_shipment_lines_dispatch_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_lines
    ADD CONSTRAINT uq_shipment_lines_dispatch_line UNIQUE (dispatch_line_id);


--
-- Name: shipment_lines uq_shipment_lines_shipment_po_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_lines
    ADD CONSTRAINT uq_shipment_lines_shipment_po_line UNIQUE (shipment_id, purchase_order_line_id);


--
-- Name: shipments uq_shipments_dispatch_id; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipments
    ADD CONSTRAINT uq_shipments_dispatch_id UNIQUE (dispatch_id);


--
-- Name: shipments uq_shipments_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipments
    ADD CONSTRAINT uq_shipments_ref UNIQUE (shipment_ref);


--
-- Name: stock_activities uq_stock_activities_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_activities
    ADD CONSTRAINT uq_stock_activities_ref UNIQUE (activity_ref);


--
-- Name: supplier_confirmation_event_lines uq_supplier_confirmation_event_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_confirmation_event_lines
    ADD CONSTRAINT uq_supplier_confirmation_event_line UNIQUE (event_id, purchase_order_line_id);


--
-- Name: supplier_confirmation_events uq_supplier_confirmation_po_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_confirmation_events
    ADD CONSTRAINT uq_supplier_confirmation_po_key UNIQUE (purchase_order_id, request_key);


--
-- Name: supplier_response_lines uq_supplier_response_lines_response_po_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_response_lines
    ADD CONSTRAINT uq_supplier_response_lines_response_po_line UNIQUE (supplier_response_id, purchase_order_line_id);


--
-- Name: supplier_responses uq_supplier_responses_purchase_order_id; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_responses
    ADD CONSTRAINT uq_supplier_responses_purchase_order_id UNIQUE (purchase_order_id);


--
-- Name: supplier_responses uq_supplier_responses_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_responses
    ADD CONSTRAINT uq_supplier_responses_ref UNIQUE (response_ref);


--
-- Name: suppliers uq_suppliers_identity_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.suppliers
    ADD CONSTRAINT uq_suppliers_identity_key UNIQUE (identity_key);


--
-- Name: suppliers uq_suppliers_supplier_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.suppliers
    ADD CONSTRAINT uq_suppliers_supplier_ref UNIQUE (supplier_ref);


--
-- Name: table_layout_columns uq_table_layout_columns_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.table_layout_columns
    ADD CONSTRAINT uq_table_layout_columns_key UNIQUE (table_layout_id, column_key);


--
-- Name: table_layouts uq_table_layouts_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.table_layouts
    ADD CONSTRAINT uq_table_layouts_key UNIQUE (table_key);


--
-- Name: task_assignments uq_task_assignments_task_user; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.task_assignments
    ADD CONSTRAINT uq_task_assignments_task_user UNIQUE (task_id, user_id);


--
-- Name: task_messages uq_task_messages_client_token; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.task_messages
    ADD CONSTRAINT uq_task_messages_client_token UNIQUE (client_token);


--
-- Name: tasks uq_tasks_creation_token; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tasks
    ADD CONSTRAINT uq_tasks_creation_token UNIQUE (creation_token);


--
-- Name: tasks uq_tasks_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tasks
    ADD CONSTRAINT uq_tasks_ref UNIQUE (task_ref);


--
-- Name: transfer_out_batch_lines uq_transfer_out_batch_lines_transfer_inventory; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_batch_lines
    ADD CONSTRAINT uq_transfer_out_batch_lines_transfer_inventory UNIQUE (transfer_out_id, inventory_receipt_id);


--
-- Name: transfer_out_lines uq_transfer_out_lines_source_once; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_lines
    ADD CONSTRAINT uq_transfer_out_lines_source_once UNIQUE (transfer_out_id, inventory_receipt_location_id);


--
-- Name: transfer_out_return_lines uq_transfer_out_return_lines_source_once; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_return_lines
    ADD CONSTRAINT uq_transfer_out_return_lines_source_once UNIQUE (return_id, transfer_out_line_id);


--
-- Name: transfer_out_return_locations uq_transfer_out_return_locations_once; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_return_locations
    ADD CONSTRAINT uq_transfer_out_return_locations_once UNIQUE (return_line_id, inventory_receipt_location_id);


--
-- Name: transfer_out_returns uq_transfer_out_returns_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_returns
    ADD CONSTRAINT uq_transfer_out_returns_ref UNIQUE (return_ref);


--
-- Name: transfer_outs uq_transfer_outs_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_outs
    ADD CONSTRAINT uq_transfer_outs_ref UNIQUE (transfer_ref);


--
-- Name: transfer_out_replacement_original_lines uq_tro_collective_booking_coverage; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_replacement_original_lines
    ADD CONSTRAINT uq_tro_collective_booking_coverage UNIQUE (transfer_out_id, operations_booking_id);


--
-- Name: transfer_out_returns uq_trr_actor_request; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_returns
    ADD CONSTRAINT uq_trr_actor_request UNIQUE (created_by, idempotency_key);


--
-- Name: user_dashboard_layouts uq_user_dashboard_layouts_user; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_dashboard_layouts
    ADD CONSTRAINT uq_user_dashboard_layouts_user UNIQUE (user_id);


--
-- Name: user_dashboard_widgets uq_user_dashboard_widgets_layout_position; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_dashboard_widgets
    ADD CONSTRAINT uq_user_dashboard_widgets_layout_position UNIQUE (layout_id, "position");


--
-- Name: user_email_connections uq_user_email_connections_provider_account; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_email_connections
    ADD CONSTRAINT uq_user_email_connections_provider_account UNIQUE (provider, provider_account_id);


--
-- Name: user_email_connections uq_user_email_connections_user; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_email_connections
    ADD CONSTRAINT uq_user_email_connections_user UNIQUE (user_id);


--
-- Name: user_module_permissions uq_user_module_permissions_user_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_module_permissions
    ADD CONSTRAINT uq_user_module_permissions_user_key UNIQUE (user_id, permission_key);


--
-- Name: user_notification_preferences uq_user_notification_preferences_user_module; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_notification_preferences
    ADD CONSTRAINT uq_user_notification_preferences_user_module UNIQUE (user_id, module_key);


--
-- Name: user_quick_modules uq_user_quick_modules_user_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_quick_modules
    ADD CONSTRAINT uq_user_quick_modules_user_key UNIQUE (user_id, module_key);


--
-- Name: user_quick_modules uq_user_quick_modules_user_position; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_quick_modules
    ADD CONSTRAINT uq_user_quick_modules_user_position UNIQUE (user_id, "position");


--
-- Name: user_table_columns uq_user_table_column_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_table_columns
    ADD CONSTRAINT uq_user_table_column_key UNIQUE (configuration_id, column_key);


--
-- Name: user_table_configurations uq_user_table_config_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_table_configurations
    ADD CONSTRAINT uq_user_table_config_key UNIQUE (user_id, table_key);


--
-- Name: user_table_layout_columns uq_user_table_layout_columns_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_table_layout_columns
    ADD CONSTRAINT uq_user_table_layout_columns_key UNIQUE (user_table_layout_id, column_key);


--
-- Name: user_table_layouts uq_user_table_layouts_user_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_table_layouts
    ADD CONSTRAINT uq_user_table_layouts_user_key UNIQUE (user_id, table_key);


--
-- Name: warehouse_damage_reports uq_warehouse_damage_reports_inbound_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_damage_reports
    ADD CONSTRAINT uq_warehouse_damage_reports_inbound_line UNIQUE (inbound_receipt_line_id);


--
-- Name: warehouse_damage_reports uq_warehouse_damage_reports_receipt; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_damage_reports
    ADD CONSTRAINT uq_warehouse_damage_reports_receipt UNIQUE (warehouse_receipt_id);


--
-- Name: warehouse_damage_reports uq_warehouse_damage_reports_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_damage_reports
    ADD CONSTRAINT uq_warehouse_damage_reports_ref UNIQUE (damage_ref);


--
-- Name: warehouse_layout_objects uq_warehouse_layout_objects_layout_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_layout_objects
    ADD CONSTRAINT uq_warehouse_layout_objects_layout_key UNIQUE (layout_id, object_key);


--
-- Name: warehouse_receipts uq_warehouse_receipts_inventory_receipt; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_receipts
    ADD CONSTRAINT uq_warehouse_receipts_inventory_receipt UNIQUE (inventory_receipt_id);


--
-- Name: warehouse_receipts uq_warehouse_receipts_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_receipts
    ADD CONSTRAINT uq_warehouse_receipts_ref UNIQUE (receipt_ref);


--
-- Name: warehouse_shortage_reports uq_warehouse_shortage_reports_inbound_line; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_shortage_reports
    ADD CONSTRAINT uq_warehouse_shortage_reports_inbound_line UNIQUE (inbound_receipt_line_id);


--
-- Name: warehouse_shortage_reports uq_warehouse_shortage_reports_receipt; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_shortage_reports
    ADD CONSTRAINT uq_warehouse_shortage_reports_receipt UNIQUE (warehouse_receipt_id);


--
-- Name: warehouse_shortage_reports uq_warehouse_shortage_reports_ref; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_shortage_reports
    ADD CONSTRAINT uq_warehouse_shortage_reports_ref UNIQUE (shortage_ref);


--
-- Name: warehouses uq_warehouses_warehouse_code; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouses
    ADD CONSTRAINT uq_warehouses_warehouse_code UNIQUE (warehouse_code);


--
-- Name: warehouse_holding_actions uq_whha_actor_request; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_holding_actions
    ADD CONSTRAINT uq_whha_actor_request UNIQUE (actor_id, idempotency_key);


--
-- Name: warehouse_holding_action_lines uq_whhal_action_position; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_holding_action_lines
    ADD CONSTRAINT uq_whhal_action_position UNIQUE (action_id, holding_position_id);


--
-- Name: warehouse_stock_holding_lines uq_whhl_original_position; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_lines
    ADD CONSTRAINT uq_whhl_original_position UNIQUE (holding_id, original_allocation_id);


--
-- Name: warehouse_stock_holding_transfers uq_whht_line_transfer; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_transfers
    ADD CONSTRAINT uq_whht_line_transfer UNIQUE (holding_line_id, transfer_out_line_id);


--
-- Name: workflow_task_links uq_workflow_task; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workflow_task_links
    ADD CONSTRAINT uq_workflow_task UNIQUE (task_id);


--
-- Name: user_dashboard_layouts user_dashboard_layouts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_dashboard_layouts
    ADD CONSTRAINT user_dashboard_layouts_pkey PRIMARY KEY (id);


--
-- Name: user_dashboard_widgets user_dashboard_widgets_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_dashboard_widgets
    ADD CONSTRAINT user_dashboard_widgets_pkey PRIMARY KEY (id);


--
-- Name: user_email_connections user_email_connections_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_email_connections
    ADD CONSTRAINT user_email_connections_pkey PRIMARY KEY (id);


--
-- Name: user_module_permissions user_module_permissions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_module_permissions
    ADD CONSTRAINT user_module_permissions_pkey PRIMARY KEY (id);


--
-- Name: user_notification_preferences user_notification_preferences_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_notification_preferences
    ADD CONSTRAINT user_notification_preferences_pkey PRIMARY KEY (id);


--
-- Name: user_quick_modules user_quick_modules_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_quick_modules
    ADD CONSTRAINT user_quick_modules_pkey PRIMARY KEY (id);


--
-- Name: user_table_columns user_table_columns_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_table_columns
    ADD CONSTRAINT user_table_columns_pkey PRIMARY KEY (id);


--
-- Name: user_table_configurations user_table_configurations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_table_configurations
    ADD CONSTRAINT user_table_configurations_pkey PRIMARY KEY (id);


--
-- Name: user_table_layout_columns user_table_layout_columns_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_table_layout_columns
    ADD CONSTRAINT user_table_layout_columns_pkey PRIMARY KEY (id);


--
-- Name: user_table_layouts user_table_layouts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_table_layouts
    ADD CONSTRAINT user_table_layouts_pkey PRIMARY KEY (id);


--
-- Name: users users_email_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_email_key UNIQUE (email);


--
-- Name: users users_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);


--
-- Name: users users_username_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_username_key UNIQUE (username);


--
-- Name: warehouse_damage_reports warehouse_damage_reports_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_damage_reports
    ADD CONSTRAINT warehouse_damage_reports_pkey PRIMARY KEY (id);


--
-- Name: warehouse_holding_action_lines warehouse_holding_action_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_holding_action_lines
    ADD CONSTRAINT warehouse_holding_action_lines_pkey PRIMARY KEY (id);


--
-- Name: warehouse_holding_actions warehouse_holding_actions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_holding_actions
    ADD CONSTRAINT warehouse_holding_actions_pkey PRIMARY KEY (id);


--
-- Name: warehouse_layout_objects warehouse_layout_objects_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_layout_objects
    ADD CONSTRAINT warehouse_layout_objects_pkey PRIMARY KEY (id);


--
-- Name: warehouse_layouts warehouse_layouts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_layouts
    ADD CONSTRAINT warehouse_layouts_pkey PRIMARY KEY (id);


--
-- Name: warehouse_receipts warehouse_receipts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_receipts
    ADD CONSTRAINT warehouse_receipts_pkey PRIMARY KEY (id);


--
-- Name: warehouse_shortage_reports warehouse_shortage_reports_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_shortage_reports
    ADD CONSTRAINT warehouse_shortage_reports_pkey PRIMARY KEY (id);


--
-- Name: warehouse_stock_holding_lines warehouse_stock_holding_lines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_lines
    ADD CONSTRAINT warehouse_stock_holding_lines_pkey PRIMARY KEY (id);


--
-- Name: warehouse_stock_holding_positions warehouse_stock_holding_positions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_positions
    ADD CONSTRAINT warehouse_stock_holding_positions_pkey PRIMARY KEY (id);


--
-- Name: warehouse_stock_holding_transfers warehouse_stock_holding_transfers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_transfers
    ADD CONSTRAINT warehouse_stock_holding_transfers_pkey PRIMARY KEY (id);


--
-- Name: warehouse_stock_holdings warehouse_stock_holdings_holding_ref_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holdings
    ADD CONSTRAINT warehouse_stock_holdings_holding_ref_key UNIQUE (holding_ref);


--
-- Name: warehouse_stock_holdings warehouse_stock_holdings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holdings
    ADD CONSTRAINT warehouse_stock_holdings_pkey PRIMARY KEY (id);


--
-- Name: warehouses warehouses_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouses
    ADD CONSTRAINT warehouses_pkey PRIMARY KEY (id);


--
-- Name: workflow_task_links workflow_task_links_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workflow_task_links
    ADD CONSTRAINT workflow_task_links_pkey PRIMARY KEY (id);


--
-- Name: ix_admin_reversal_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_admin_reversal_created ON public.admin_action_reversals USING btree (created_at, id);


--
-- Name: ix_appearance_profiles_configured_by_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_appearance_profiles_configured_by_user_id ON public.appearance_profiles USING btree (configured_by_user_id);


--
-- Name: ix_attention_preference_categories_preference_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_attention_preference_categories_preference_id ON public.attention_preference_categories USING btree (preference_id);


--
-- Name: ix_audit_events_action_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_events_action_created ON public.audit_events USING btree (action, created_at);


--
-- Name: ix_audit_events_actor_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_events_actor_created ON public.audit_events USING btree (actor_id, created_at);


--
-- Name: ix_audit_events_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_events_created_id ON public.audit_events USING btree (created_at, id);


--
-- Name: ix_audit_events_entity_order; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_events_entity_order ON public.audit_events USING btree (entity_type, entity_id, id);


--
-- Name: ix_audit_events_module_entity; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_events_module_entity ON public.audit_events USING btree (module, entity_type);


--
-- Name: ix_audit_events_reference; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_events_reference ON public.audit_events USING btree (reference);


--
-- Name: ix_delivery_offer_revision_allocations_inventory_allocation_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_revision_allocations_inventory_allocation_id ON public.delivery_offer_revision_allocations USING btree (inventory_allocation_id);


--
-- Name: ix_delivery_offer_revision_allocations_inventory_receipt_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_revision_allocations_inventory_receipt_id ON public.delivery_offer_revision_allocations USING btree (inventory_receipt_id);


--
-- Name: ix_delivery_offer_revision_allocations_item_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_revision_allocations_item_id ON public.delivery_offer_revision_allocations USING btree (item_id);


--
-- Name: ix_delivery_offer_revision_allocations_location_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_revision_allocations_location_id ON public.delivery_offer_revision_allocations USING btree (location_id);


--
-- Name: ix_delivery_offer_revision_allocations_revision_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_revision_allocations_revision_line_id ON public.delivery_offer_revision_allocations USING btree (revision_line_id);


--
-- Name: ix_delivery_offer_revision_lines_fulfillment_owner_requ_b98b; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_revision_lines_fulfillment_owner_requ_b98b ON public.delivery_offer_revision_lines USING btree (fulfillment_owner_request_line_id);


--
-- Name: ix_delivery_offer_revision_lines_replacement_group_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_revision_lines_replacement_group_id ON public.delivery_offer_revision_lines USING btree (replacement_group_id);


--
-- Name: ix_delivery_offer_revision_lines_request_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_revision_lines_request_line_id ON public.delivery_offer_revision_lines USING btree (request_line_id);


--
-- Name: ix_delivery_offer_revision_lines_revision_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_revision_lines_revision_id ON public.delivery_offer_revision_lines USING btree (revision_id);


--
-- Name: ix_delivery_offer_revisions_actor_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_revisions_actor_id ON public.delivery_offer_revisions USING btree (actor_id);


--
-- Name: ix_delivery_offer_revisions_offer_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_revisions_offer_id ON public.delivery_offer_revisions USING btree (offer_id);


--
-- Name: ix_delivery_offer_suggestions_created_by_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_suggestions_created_by_user_id ON public.delivery_offer_suggestions USING btree (created_by_user_id);


--
-- Name: ix_delivery_offer_suggestions_offer_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_suggestions_offer_id ON public.delivery_offer_suggestions USING btree (offer_id);


--
-- Name: ix_delivery_offer_suggestions_original_item_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_suggestions_original_item_id ON public.delivery_offer_suggestions USING btree (original_item_id);


--
-- Name: ix_delivery_offer_suggestions_replacement_item_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_suggestions_replacement_item_id ON public.delivery_offer_suggestions USING btree (replacement_item_id);


--
-- Name: ix_delivery_offer_suggestions_request_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_suggestions_request_line_id ON public.delivery_offer_suggestions USING btree (request_line_id);


--
-- Name: ix_delivery_offer_suggestions_revision_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_suggestions_revision_id ON public.delivery_offer_suggestions USING btree (revision_id);


--
-- Name: ix_delivery_offer_supersedes; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_offer_supersedes ON public.delivery_request_offers USING btree (supersedes_offer_id);


--
-- Name: ix_delivery_replacement_groups_allocation_owner_request_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_replacement_groups_allocation_owner_request_line_id ON public.delivery_replacement_groups USING btree (allocation_owner_request_line_id);


--
-- Name: ix_delivery_replacement_groups_confirmed_by_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_replacement_groups_confirmed_by_user_id ON public.delivery_replacement_groups USING btree (confirmed_by_user_id);


--
-- Name: ix_delivery_replacement_groups_offer_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_replacement_groups_offer_id ON public.delivery_replacement_groups USING btree (offer_id);


--
-- Name: ix_delivery_replacement_groups_operations_order_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_replacement_groups_operations_order_id ON public.delivery_replacement_groups USING btree (operations_order_id);


--
-- Name: ix_delivery_replacement_items_group_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_replacement_items_group_id ON public.delivery_replacement_items USING btree (group_id);


--
-- Name: ix_delivery_replacement_items_item_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_replacement_items_item_id ON public.delivery_replacement_items USING btree (item_id);


--
-- Name: ix_delivery_replacement_mappings_original_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_replacement_mappings_original_id ON public.delivery_replacement_mappings USING btree (original_id);


--
-- Name: ix_delivery_replacement_mappings_replacement_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_replacement_mappings_replacement_id ON public.delivery_replacement_mappings USING btree (replacement_id);


--
-- Name: ix_delivery_replacement_originals_group_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_replacement_originals_group_id ON public.delivery_replacement_originals USING btree (group_id);


--
-- Name: ix_delivery_replacement_originals_request_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_replacement_originals_request_line_id ON public.delivery_replacement_originals USING btree (request_line_id);


--
-- Name: ix_delivery_request_lines_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_request_lines_item ON public.delivery_request_lines USING btree (item_id, id);


--
-- Name: ix_delivery_request_lines_operations_entry; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_request_lines_operations_entry ON public.delivery_request_lines USING btree (operations_entry_id, id);


--
-- Name: ix_delivery_request_lines_operations_entry_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_request_lines_operations_entry_status ON public.delivery_request_lines USING btree (operations_entry_id, status, id);


--
-- Name: ix_delivery_request_lines_request; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_request_lines_request ON public.delivery_request_lines USING btree (delivery_request_id, id);


--
-- Name: ix_delivery_request_lines_source_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_request_lines_source_line ON public.delivery_request_lines USING btree (source_order_line_id, id);


--
-- Name: ix_delivery_request_lines_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_request_lines_status ON public.delivery_request_lines USING btree (status, id);


--
-- Name: ix_delivery_request_offer_lines_fulfillment_owner_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_request_offer_lines_fulfillment_owner_line_id ON public.delivery_request_offer_lines USING btree (fulfillment_owner_line_id);


--
-- Name: ix_delivery_request_offer_lines_replacement_group_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_request_offer_lines_replacement_group_id ON public.delivery_request_offer_lines USING btree (replacement_group_id);


--
-- Name: ix_delivery_request_offers_request; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_request_offers_request ON public.delivery_request_offers USING btree (delivery_request_id, id);


--
-- Name: ix_delivery_request_offers_status_expiry; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_request_offers_status_expiry ON public.delivery_request_offers USING btree (status, expires_at, id);


--
-- Name: ix_delivery_requests_assigned_warehouse_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_requests_assigned_warehouse_user_id ON public.delivery_requests USING btree (assigned_warehouse_user_id);


--
-- Name: ix_delivery_requests_celiac_area_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_requests_celiac_area_created ON public.delivery_requests USING btree (celiac_area_id, created_at, id);


--
-- Name: ix_delivery_requests_operations_order_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_requests_operations_order_created ON public.delivery_requests USING btree (operations_order_id, created_at, id);


--
-- Name: ix_delivery_requests_requester_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_requests_requester_created ON public.delivery_requests USING btree (requested_by_user_id, created_at, id);


--
-- Name: ix_delivery_requests_source_order_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_requests_source_order_created ON public.delivery_requests USING btree (source_order_id, created_at, id);


--
-- Name: ix_delivery_requests_status_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_requests_status_created ON public.delivery_requests USING btree (status, created_at, id);


--
-- Name: ix_delivery_requests_type_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_delivery_requests_type_created ON public.delivery_requests USING btree (request_type, created_at, id);


--
-- Name: ix_dr_offer_alloc_lines_inventory_allocation; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dr_offer_alloc_lines_inventory_allocation ON public.delivery_request_offer_allocation_lines USING btree (inventory_allocation_id, id);


--
-- Name: ix_dr_offer_alloc_lines_inventory_receipt; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dr_offer_alloc_lines_inventory_receipt ON public.delivery_request_offer_allocation_lines USING btree (inventory_receipt_id, id);


--
-- Name: ix_dr_offer_alloc_lines_location; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dr_offer_alloc_lines_location ON public.delivery_request_offer_allocation_lines USING btree (location_id, id);


--
-- Name: ix_dr_offer_alloc_lines_offer_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dr_offer_alloc_lines_offer_line ON public.delivery_request_offer_allocation_lines USING btree (offer_line_id, id);


--
-- Name: ix_dr_offer_lines_actual_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dr_offer_lines_actual_item ON public.delivery_request_offer_lines USING btree (actual_item_id, id);


--
-- Name: ix_dr_offer_lines_disposition; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dr_offer_lines_disposition ON public.delivery_request_offer_lines USING btree (disposition, id);


--
-- Name: ix_dr_offer_lines_request_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dr_offer_lines_request_line ON public.delivery_request_offer_lines USING btree (delivery_request_line_id, id);


--
-- Name: ix_dr_suggestion_offer_revision; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_dr_suggestion_offer_revision ON public.delivery_offer_suggestions USING btree (offer_id, revision_id);


--
-- Name: ix_drq_approval_event_actor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_drq_approval_event_actor ON public.delivery_request_approval_events USING btree (actor_id, created_at, id);


--
-- Name: ix_drq_approval_reviewer; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_drq_approval_reviewer ON public.delivery_request_approvals USING btree (reviewed_by_user_id, id);


--
-- Name: ix_drq_approval_status_submitted; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_drq_approval_status_submitted ON public.delivery_request_approvals USING btree (status, submitted_at, id);


--
-- Name: ix_drq_approval_submitter; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_drq_approval_submitter ON public.delivery_request_approvals USING btree (submitted_by_user_id, id);


--
-- Name: ix_erp_email_attachments_message_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_erp_email_attachments_message_id ON public.erp_email_attachments USING btree (message_id);


--
-- Name: ix_erp_email_message_status_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_erp_email_message_status_created ON public.erp_email_messages USING btree (status, created_at, id);


--
-- Name: ix_erp_email_messages_initiated_by_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_erp_email_messages_initiated_by_user_id ON public.erp_email_messages USING btree (initiated_by_user_id);


--
-- Name: ix_erp_email_messages_notification_delivery_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_erp_email_messages_notification_delivery_id ON public.erp_email_messages USING btree (notification_delivery_id);


--
-- Name: ix_erp_email_messages_purchase_order_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_erp_email_messages_purchase_order_id ON public.erp_email_messages USING btree (purchase_order_id);


--
-- Name: ix_erp_email_messages_sender_config_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_erp_email_messages_sender_config_id ON public.erp_email_messages USING btree (sender_config_id);


--
-- Name: ix_erp_email_recipients_message_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_erp_email_recipients_message_id ON public.erp_email_recipients USING btree (message_id);


--
-- Name: ix_erp_email_sender_updated_by_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_erp_email_sender_updated_by_user_id ON public.erp_email_sender USING btree (updated_by_user_id);


--
-- Name: ix_erp_email_submissions_message_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_erp_email_submissions_message_id ON public.erp_email_submissions USING btree (message_id);


--
-- Name: ix_erp_email_submissions_sender_config_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_erp_email_submissions_sender_config_id ON public.erp_email_submissions USING btree (sender_config_id);


--
-- Name: ix_factory_dispatch_actor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_dispatch_actor ON public.factory_dispatch_submissions USING btree (actor_id);


--
-- Name: ix_factory_dispatch_batches_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_dispatch_batches_line ON public.factory_dispatch_line_batches USING btree (dispatch_line_id, id);


--
-- Name: ix_factory_dispatch_batches_ready; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_dispatch_batches_ready ON public.factory_dispatch_line_batches USING btree (ready_dispatch_allocation_id, id);


--
-- Name: ix_factory_dispatch_po_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_dispatch_po_created ON public.factory_dispatch_submissions USING btree (purchase_order_id, created_at, id);


--
-- Name: ix_factory_draft_line_user; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_draft_line_user ON public.factory_response_draft_lines USING btree (purchase_order_line_id, user_id);


--
-- Name: ix_factory_internal_send_po_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_internal_send_po_created ON public.factory_internal_sends USING btree (purchase_order_id, created_at);


--
-- Name: ix_factory_order_action_request_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_order_action_request_created ON public.factory_order_actions USING btree (factory_order_request_id, created_at, id);


--
-- Name: ix_factory_order_actions_actor_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_order_actions_actor_id ON public.factory_order_actions USING btree (actor_id);


--
-- Name: ix_factory_order_request_review_updated; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_order_request_review_updated ON public.factory_order_requests USING btree (review_status, updated_at, id);


--
-- Name: ix_factory_po_documents_request_version; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_po_documents_request_version ON public.factory_purchase_order_documents USING btree (request_id, document_version);


--
-- Name: ix_factory_quantity_decision_actor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_quantity_decision_actor ON public.factory_quantity_decisions USING btree (actor_id);


--
-- Name: ix_factory_quantity_decision_event; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_quantity_decision_event ON public.factory_quantity_decisions USING btree (confirmation_event_id);


--
-- Name: ix_factory_quantity_proposal_actor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_quantity_proposal_actor ON public.factory_quantity_proposals USING btree (submitted_by);


--
-- Name: ix_factory_quantity_proposal_line_po_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_quantity_proposal_line_po_line ON public.factory_quantity_proposal_lines USING btree (purchase_order_line_id, id);


--
-- Name: ix_factory_quantity_proposal_line_proposal; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_quantity_proposal_line_proposal ON public.factory_quantity_proposal_lines USING btree (proposal_id);


--
-- Name: ix_factory_quantity_proposal_po_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_quantity_proposal_po_status ON public.factory_quantity_proposals USING btree (purchase_order_id, status, id);


--
-- Name: ix_factory_quantity_proposal_request; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_quantity_proposal_request ON public.factory_quantity_proposals USING btree (factory_order_request_id);


--
-- Name: ix_factory_response_draft_lines_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_response_draft_lines_user_id ON public.factory_response_draft_lines USING btree (user_id);


--
-- Name: ix_factory_supplier_access_supplier_active; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_supplier_access_supplier_active ON public.factory_supplier_access USING btree (supplier_id, is_active, user_id);


--
-- Name: ix_factory_supplier_access_supplier_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_supplier_access_supplier_id ON public.factory_supplier_access USING btree (supplier_id);


--
-- Name: ix_factory_supplier_access_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_factory_supplier_access_user_id ON public.factory_supplier_access USING btree (user_id);


--
-- Name: ix_hospital_item_codes_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_hospital_item_codes_code ON public.hospital_item_codes USING btree (hospital_code);


--
-- Name: ix_hospital_item_codes_hospital_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_hospital_item_codes_hospital_id ON public.hospital_item_codes USING btree (hospital_id);


--
-- Name: ix_hospital_item_codes_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_hospital_item_codes_item ON public.hospital_item_codes USING btree (item_id);


--
-- Name: ix_hospitals_active_name; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_hospitals_active_name ON public.hospitals USING btree (is_active, name);


--
-- Name: ix_inbound_receipt_batches_inventory; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inbound_receipt_batches_inventory ON public.inbound_receipt_batches USING btree (inventory_receipt_id);


--
-- Name: ix_inbound_receipt_batches_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inbound_receipt_batches_line ON public.inbound_receipt_batches USING btree (inbound_receipt_line_id);


--
-- Name: ix_inbound_receipt_batches_warehouse; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inbound_receipt_batches_warehouse ON public.inbound_receipt_batches USING btree (warehouse_receipt_id);


--
-- Name: ix_inbound_receipt_lines_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inbound_receipt_lines_item ON public.inbound_receipt_lines USING btree (item_id);


--
-- Name: ix_inbound_receipt_lines_purchase_order_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inbound_receipt_lines_purchase_order_line_id ON public.inbound_receipt_lines USING btree (purchase_order_line_id);


--
-- Name: ix_inbound_receipt_lines_receipt; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inbound_receipt_lines_receipt ON public.inbound_receipt_lines USING btree (inbound_receipt_id);


--
-- Name: ix_inbound_receipt_lines_shipment_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inbound_receipt_lines_shipment_line ON public.inbound_receipt_lines USING btree (shipment_line_id);


--
-- Name: ix_inbound_receipt_lines_warehouse_receipt; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inbound_receipt_lines_warehouse_receipt ON public.inbound_receipt_lines USING btree (warehouse_receipt_id);


--
-- Name: ix_inbound_receipts_shipment; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inbound_receipts_shipment ON public.inbound_receipts USING btree (shipment_id);


--
-- Name: ix_inbound_receipts_source_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inbound_receipts_source_created ON public.inbound_receipts USING btree (source_type, created_at);


--
-- Name: ix_inbound_receipts_status_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inbound_receipts_status_created ON public.inbound_receipts USING btree (status, created_at);


--
-- Name: ix_inventory_receipt_locations_location_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inventory_receipt_locations_location_id ON public.inventory_receipt_locations USING btree (location_id);


--
-- Name: ix_inventory_receipt_locations_receipt_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inventory_receipt_locations_receipt_id ON public.inventory_receipt_locations USING btree (receipt_id);


--
-- Name: ix_inventory_receipts_batch; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inventory_receipts_batch ON public.inventory_receipts USING btree (batch);


--
-- Name: ix_inventory_receipts_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inventory_receipts_created_id ON public.inventory_receipts USING btree (created_at, id);


--
-- Name: ix_inventory_receipts_dispatch_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inventory_receipts_dispatch_id ON public.inventory_receipts USING btree (dispatch_id);


--
-- Name: ix_inventory_receipts_item_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inventory_receipts_item_created ON public.inventory_receipts USING btree (item_id, created_at);


--
-- Name: ix_inventory_receipts_item_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inventory_receipts_item_id ON public.inventory_receipts USING btree (item_id);


--
-- Name: ix_inventory_receipts_purchase_order_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inventory_receipts_purchase_order_id ON public.inventory_receipts USING btree (purchase_order_id);


--
-- Name: ix_inventory_receipts_purchase_order_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inventory_receipts_purchase_order_line_id ON public.inventory_receipts USING btree (purchase_order_line_id);


--
-- Name: ix_inventory_receipts_sfda_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inventory_receipts_sfda_status ON public.inventory_receipts USING btree (sfda_status);


--
-- Name: ix_inventory_receipts_shipment_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inventory_receipts_shipment_id ON public.inventory_receipts USING btree (shipment_id);


--
-- Name: ix_inventory_receipts_stock_issue_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inventory_receipts_stock_issue_status ON public.inventory_receipts USING btree (stock_issue_status);


--
-- Name: ix_inventory_receipts_warehouse_receipt_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inventory_receipts_warehouse_receipt_id ON public.inventory_receipts USING btree (warehouse_receipt_id);


--
-- Name: ix_inventory_stock_removals_removed_at_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inventory_stock_removals_removed_at_id ON public.inventory_stock_removals USING btree (removed_at, id);


--
-- Name: ix_inventory_stock_removals_removed_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_inventory_stock_removals_removed_by ON public.inventory_stock_removals USING btree (removed_by);


--
-- Name: ix_invoice_lines_invoice; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_invoice_lines_invoice ON public.invoice_lines USING btree (invoice_id, id);


--
-- Name: ix_invoice_lines_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_invoice_lines_item ON public.invoice_lines USING btree (item_id, id);


--
-- Name: ix_invoice_lines_operations_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_invoice_lines_operations_line ON public.invoice_lines USING btree (operations_order_line_id, id);


--
-- Name: ix_invoice_lines_operations_order; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_invoice_lines_operations_order ON public.invoice_lines USING btree (operations_order_id, id);


--
-- Name: ix_invoice_lines_procurement_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_invoice_lines_procurement_line ON public.invoice_lines USING btree (purchase_order_line_id, id);


--
-- Name: ix_invoice_lines_procurement_po; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_invoice_lines_procurement_po ON public.invoice_lines USING btree (purchase_order_id, id);


--
-- Name: ix_invoice_lines_sales_rep; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_invoice_lines_sales_rep ON public.invoice_lines USING btree (sales_rep_user_id, id);


--
-- Name: ix_invoices_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_invoices_created_id ON public.invoices USING btree (created_at, id);


--
-- Name: ix_invoices_paid_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_invoices_paid_created ON public.invoices USING btree (paid, created_at, id);


--
-- Name: ix_invoices_payment_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_invoices_payment_date ON public.invoices USING btree (payment_date, id);


--
-- Name: ix_invoices_receipt_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_invoices_receipt_created ON public.invoices USING btree (receipt, created_at, id);


--
-- Name: ix_invoices_status_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_invoices_status_created ON public.invoices USING btree (status, created_at, id);


--
-- Name: ix_item_types_active_name; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_item_types_active_name ON public.item_types USING btree (is_active, name);


--
-- Name: ix_items_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_items_created_id ON public.items USING btree (created_at, id);


--
-- Name: ix_items_item_type_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_items_item_type_id ON public.items USING btree (item_type_id);


--
-- Name: ix_items_supplier_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_items_supplier_id ON public.items USING btree (supplier_id);


--
-- Name: ix_local_factory_receipt_submissions_actor_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_local_factory_receipt_submissions_actor_id ON public.local_factory_receipt_submissions USING btree (actor_id);


--
-- Name: ix_local_receipt_po_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_local_receipt_po_created ON public.local_factory_receipt_submissions USING btree (purchase_order_id, created_at);


--
-- Name: ix_locations_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_locations_created_id ON public.locations USING btree (created_at, id);


--
-- Name: ix_locations_kind_warehouse; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_locations_kind_warehouse ON public.locations USING btree (location_kind, warehouse_id, id);


--
-- Name: ix_locations_main_location; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_locations_main_location ON public.locations USING btree (main_location);


--
-- Name: ix_locations_warehouse_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_locations_warehouse_id ON public.locations USING btree (warehouse_id);


--
-- Name: ix_minimum_stock_import_rows_import_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_minimum_stock_import_rows_import_id ON public.minimum_stock_import_rows USING btree (import_id);


--
-- Name: ix_minimum_stock_import_rows_item_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_minimum_stock_import_rows_item_id ON public.minimum_stock_import_rows USING btree (item_id);


--
-- Name: ix_minimum_stock_imports_actor_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_minimum_stock_imports_actor_id ON public.minimum_stock_imports USING btree (actor_id);


--
-- Name: ix_notification_email_deliveries_delivery_offer_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notification_email_deliveries_delivery_offer_id ON public.notification_email_deliveries USING btree (delivery_offer_id);


--
-- Name: ix_notification_email_deliveries_delivery_request_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notification_email_deliveries_delivery_request_id ON public.notification_email_deliveries USING btree (delivery_request_id);


--
-- Name: ix_notification_email_deliveries_event_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notification_email_deliveries_event_created ON public.notification_email_deliveries USING btree (event_code, created_at, id);


--
-- Name: ix_notification_email_deliveries_recipient_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notification_email_deliveries_recipient_created ON public.notification_email_deliveries USING btree (recipient_user_id, created_at, id);


--
-- Name: ix_notification_email_deliveries_sales_order_request_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notification_email_deliveries_sales_order_request_id ON public.notification_email_deliveries USING btree (sales_order_request_id);


--
-- Name: ix_notification_email_deliveries_status_due; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notification_email_deliveries_status_due ON public.notification_email_deliveries USING btree (status, next_attempt_at, id);


--
-- Name: ix_notifications_delivery_offer_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notifications_delivery_offer_id ON public.notifications USING btree (delivery_offer_id);


--
-- Name: ix_notifications_recipient_category_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notifications_recipient_category_created ON public.notifications USING btree (recipient_user_id, category, created_at, id);


--
-- Name: ix_notifications_recipient_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notifications_recipient_created ON public.notifications USING btree (recipient_user_id, created_at, id);


--
-- Name: ix_notifications_recipient_presentation_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notifications_recipient_presentation_created ON public.notifications USING btree (recipient_user_id, presentation_type, created_at, id);


--
-- Name: ix_notifications_recipient_read_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notifications_recipient_read_created ON public.notifications USING btree (recipient_user_id, is_read, created_at, id);


--
-- Name: ix_notifications_sales_order_request_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notifications_sales_order_request_id ON public.notifications USING btree (sales_order_request_id);


--
-- Name: ix_notifications_source; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_notifications_source ON public.notifications USING btree (source_type, source_id, created_at, id);


--
-- Name: ix_operations_batch_allocation_lines_allocation; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_batch_allocation_lines_allocation ON public.operations_batch_allocation_lines USING btree (allocation_id);


--
-- Name: ix_operations_batch_allocation_lines_inventory_allocation; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_batch_allocation_lines_inventory_allocation ON public.operations_batch_allocation_lines USING btree (inventory_allocation_id);


--
-- Name: ix_operations_batch_allocation_lines_inventory_receipt; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_batch_allocation_lines_inventory_receipt ON public.operations_batch_allocation_lines USING btree (inventory_receipt_id);


--
-- Name: ix_operations_batch_allocation_lines_location; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_batch_allocation_lines_location ON public.operations_batch_allocation_lines USING btree (location_id);


--
-- Name: ix_operations_batch_allocations_booking_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_batch_allocations_booking_status ON public.operations_batch_allocations USING btree (operations_booking_id, status);


--
-- Name: ix_operations_batch_allocations_entry; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_batch_allocations_entry ON public.operations_batch_allocations USING btree (operations_entry_id);


--
-- Name: ix_operations_batch_allocations_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_batch_allocations_item ON public.operations_batch_allocations USING btree (item_id);


--
-- Name: ix_operations_batch_allocations_status_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_batch_allocations_status_created ON public.operations_batch_allocations USING btree (status, created_at, id);


--
-- Name: ix_operations_booking_headers_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_booking_headers_created_id ON public.operations_booking_headers USING btree (created_at, id);


--
-- Name: ix_operations_booking_headers_order_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_booking_headers_order_created ON public.operations_booking_headers USING btree (operations_order_id, created_at, id);


--
-- Name: ix_operations_booking_headers_source_delivery_request; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_booking_headers_source_delivery_request ON public.operations_booking_headers USING btree (source_delivery_request_id, id);


--
-- Name: ix_operations_bookings_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_bookings_created_id ON public.operations_bookings USING btree (created_at, id);


--
-- Name: ix_operations_bookings_entry_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_bookings_entry_status ON public.operations_bookings USING btree (operations_entry_id, status);


--
-- Name: ix_operations_bookings_fulfillment_owner_booking_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_bookings_fulfillment_owner_booking_id ON public.operations_bookings USING btree (fulfillment_owner_booking_id);


--
-- Name: ix_operations_bookings_header; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_bookings_header ON public.operations_bookings USING btree (booking_header_id);


--
-- Name: ix_operations_bookings_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_bookings_item ON public.operations_bookings USING btree (item_id);


--
-- Name: ix_operations_bookings_ref; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_bookings_ref ON public.operations_bookings USING btree (booking_ref);


--
-- Name: ix_operations_bookings_replacement_group_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_bookings_replacement_group_id ON public.operations_bookings USING btree (replacement_group_id);


--
-- Name: ix_operations_bookings_replacement_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_bookings_replacement_item ON public.operations_bookings USING btree (replacement_item_id);


--
-- Name: ix_operations_bookings_source_delivery_request_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_bookings_source_delivery_request_line ON public.operations_bookings USING btree (source_delivery_request_line_id, id);


--
-- Name: ix_operations_bookings_status_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_bookings_status_created ON public.operations_bookings USING btree (status, created_at, id);


--
-- Name: ix_operations_lines_active; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_active ON public.operations_order_lines USING btree (is_active, id);


--
-- Name: ix_operations_lines_area; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_area ON public.operations_order_lines USING btree (area);


--
-- Name: ix_operations_lines_area_type_order; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_area_type_order ON public.operations_order_lines USING btree (area_id, po_type_id, is_active, operations_order_id, id);


--
-- Name: ix_operations_lines_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_created_id ON public.operations_order_lines USING btree (created_at, id);


--
-- Name: ix_operations_lines_delivery_location; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_delivery_location ON public.operations_order_lines USING btree (delivery_location);


--
-- Name: ix_operations_lines_hospital; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_hospital ON public.operations_order_lines USING btree (hospital);


--
-- Name: ix_operations_lines_hospital_internal_po; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_hospital_internal_po ON public.operations_order_lines USING btree (hospital_internal_po);


--
-- Name: ix_operations_lines_item_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_item_code ON public.operations_order_lines USING btree (item_code);


--
-- Name: ix_operations_lines_item_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_item_id ON public.operations_order_lines USING btree (item_id);


--
-- Name: ix_operations_lines_item_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_item_type ON public.operations_order_lines USING btree (item_type);


--
-- Name: ix_operations_lines_med_rep; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_med_rep ON public.operations_order_lines USING btree (med_rep);


--
-- Name: ix_operations_lines_order; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_order ON public.operations_order_lines USING btree (operations_order_id);


--
-- Name: ix_operations_lines_po_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_po_type ON public.operations_order_lines USING btree (po_type_id, id);


--
-- Name: ix_operations_lines_salesman_user; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_salesman_user ON public.operations_order_lines USING btree (salesman_user_id, id);


--
-- Name: ix_operations_lines_schedule_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_schedule_date ON public.operations_order_lines USING btree (schedule_date);


--
-- Name: ix_operations_lines_supervisor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_supervisor ON public.operations_order_lines USING btree (supervisor);


--
-- Name: ix_operations_lines_supervisor_user; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_supervisor_user ON public.operations_order_lines USING btree (supervisor_user_id, id);


--
-- Name: ix_operations_lines_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_type ON public.operations_order_lines USING btree (type);


--
-- Name: ix_operations_lines_update_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_lines_update_date ON public.operations_order_lines USING btree (update_date);


--
-- Name: ix_operations_orders_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_operations_orders_created_id ON public.operations_orders USING btree (created_at, id);


--
-- Name: ix_ops_import_current_attempt; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_import_current_attempt ON public.operations_opening_import_batches USING btree (created_by, id) WHERE ((dismissed_at IS NULL) AND ((source_kind)::text = 'XLSX'::text) AND ((state)::text = ANY ((ARRAY['QUEUED'::character varying, 'VALIDATING'::character varying, 'REVALIDATING'::character varying, 'VALID'::character varying, 'COMMIT_QUEUED'::character varying, 'COMMITTING'::character varying])::text[])));


--
-- Name: ix_ops_import_queue; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_import_queue ON public.operations_opening_import_batches USING btree (state, lease_until, id);


--
-- Name: ix_ops_import_stage_order; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_import_stage_order ON public.operations_opening_import_rows USING btree (operations_order_id);


--
-- Name: ix_ops_import_worker_seen; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_import_worker_seen ON public.operations_import_workers USING btree (last_seen_at);


--
-- Name: ix_ops_opening_batch; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_opening_batch ON public.operations_historical_openings USING btree (import_batch_id);


--
-- Name: ix_ops_opening_correction_actor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_opening_correction_actor ON public.operations_opening_corrections USING btree (created_by, created_at);


--
-- Name: ix_ops_opening_import_actor_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_opening_import_actor_created ON public.operations_opening_import_batches USING btree (created_by, created_at, id);


--
-- Name: ix_ops_opening_import_hash; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_opening_import_hash ON public.operations_opening_import_batches USING btree (file_sha256);


--
-- Name: ix_ops_opening_match_opening; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_opening_match_opening ON public.operations_opening_invoice_matches USING btree (opening_id, invoice_line_id);


--
-- Name: ix_ops_opening_stage_identity; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_opening_stage_identity ON public.operations_opening_import_rows USING btree (batch_id, po_number, line_number);


--
-- Name: ix_ops_opening_stage_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_opening_stage_item ON public.operations_opening_import_rows USING btree (item_id);


--
-- Name: ix_ops_opening_stage_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_opening_stage_line ON public.operations_opening_import_rows USING btree (operations_line_id);


--
-- Name: ix_ops_opening_stage_match_invoice; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_opening_stage_match_invoice ON public.operations_opening_import_invoice_selections USING btree (invoice_line_id);


--
-- Name: ix_ops_opening_stage_page; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_opening_stage_page ON public.operations_opening_import_rows USING btree (batch_id, excel_row);


--
-- Name: ix_ops_opening_stage_source; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_opening_stage_source ON public.operations_opening_import_rows USING btree (po_number, line_number);


--
-- Name: ix_ops_opening_stage_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_opening_stage_status ON public.operations_opening_import_rows USING btree (batch_id, status, excel_row);


--
-- Name: ix_ops_po_import_change_actor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_po_import_change_actor ON public.operations_po_import_changes USING btree (applied_by, applied_at, id);


--
-- Name: ix_ops_po_import_change_batch; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_po_import_change_batch ON public.operations_po_import_changes USING btree (batch_id, id);


--
-- Name: ix_ops_po_import_change_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_po_import_change_line ON public.operations_po_import_changes USING btree (operations_line_id, applied_at, id);


--
-- Name: ix_ops_po_import_change_stage; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_po_import_change_stage ON public.operations_po_import_changes USING btree (stage_row_id);


--
-- Name: ix_ops_request_expiry; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_request_expiry ON public.operations_opening_import_batches USING btree (expires_at, id) WHERE ((cleaned_at IS NULL) AND (expires_at IS NOT NULL));


--
-- Name: ix_ops_request_owner; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_request_owner ON public.operations_opening_import_batches USING btree (created_by, id) WHERE ((source_kind)::text = 'REQUEST_XLSX'::text);


--
-- Name: ix_ops_sales_transfers_entry_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_sales_transfers_entry_created ON public.operations_sales_transfers USING btree (operations_entry_id, created_at, id);


--
-- Name: ix_ops_sales_transfers_to_salesman; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ops_sales_transfers_to_salesman ON public.operations_sales_transfers USING btree (to_salesman_user_id, created_at, id);


--
-- Name: ix_password_reset_requests_status_requested; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_password_reset_requests_status_requested ON public.password_reset_requests USING btree (status, requested_at);


--
-- Name: ix_password_reset_requests_user_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_password_reset_requests_user_status ON public.password_reset_requests USING btree (user_id, status, requested_at);


--
-- Name: ix_po_amendment_line_amendment; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_amendment_line_amendment ON public.purchase_order_amendment_lines USING btree (amendment_id);


--
-- Name: ix_po_amendment_po_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_amendment_po_created ON public.purchase_order_amendments USING btree (purchase_order_id, created_at, id);


--
-- Name: ix_po_cancel_request_lines_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_cancel_request_lines_item ON public.purchase_order_cancellation_request_lines USING btree (item_id);


--
-- Name: ix_po_cancel_request_lines_po_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_cancel_request_lines_po_line ON public.purchase_order_cancellation_request_lines USING btree (purchase_order_line_id);


--
-- Name: ix_po_cancel_request_lines_request; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_cancel_request_lines_request ON public.purchase_order_cancellation_request_lines USING btree (cancellation_request_id);


--
-- Name: ix_po_cancellation_actions_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_cancellation_actions_created_id ON public.purchase_order_cancellation_actions USING btree (created_at, id);


--
-- Name: ix_po_cancellation_actions_line_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_cancellation_actions_line_created ON public.purchase_order_cancellation_actions USING btree (purchase_order_line_id, created_at);


--
-- Name: ix_po_cancellation_actions_po_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_cancellation_actions_po_created ON public.purchase_order_cancellation_actions USING btree (purchase_order_id, created_at);


--
-- Name: ix_po_cancellation_actions_request_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_cancellation_actions_request_created ON public.purchase_order_cancellation_actions USING btree (cancellation_request_id, created_at);


--
-- Name: ix_po_cancellation_requests_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_cancellation_requests_created_id ON public.purchase_order_cancellation_requests USING btree (created_at, id);


--
-- Name: ix_po_cancellation_requests_line_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_cancellation_requests_line_created ON public.purchase_order_cancellation_requests USING btree (purchase_order_line_id, created_at);


--
-- Name: ix_po_cancellation_requests_po_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_cancellation_requests_po_created ON public.purchase_order_cancellation_requests USING btree (purchase_order_id, created_at);


--
-- Name: ix_po_cancellation_requests_status_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_cancellation_requests_status_created ON public.purchase_order_cancellation_requests USING btree (status, created_at);


--
-- Name: ix_po_correction_lines_cancellation; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_correction_lines_cancellation ON public.purchase_order_correction_lines USING btree (cancellation_action_id);


--
-- Name: ix_po_correction_lines_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_correction_lines_item ON public.purchase_order_correction_lines USING btree (item_id);


--
-- Name: ix_po_correction_lines_line_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_correction_lines_line_created ON public.purchase_order_correction_lines USING btree (purchase_order_line_id, correction_id);


--
-- Name: ix_po_correction_lines_po; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_correction_lines_po ON public.purchase_order_correction_lines USING btree (purchase_order_id);


--
-- Name: ix_po_corrections_actor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_corrections_actor ON public.purchase_order_corrections USING btree (actor_id);


--
-- Name: ix_po_corrections_po_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_corrections_po_created ON public.purchase_order_corrections USING btree (purchase_order_id, created_at);


--
-- Name: ix_po_corrections_request_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_corrections_request_created ON public.purchase_order_corrections USING btree (factory_order_request_id, created_at);


--
-- Name: ix_po_dispatch_lines_dispatch_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_dispatch_lines_dispatch_id ON public.purchase_order_dispatch_lines USING btree (dispatch_id);


--
-- Name: ix_po_dispatch_lines_item_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_dispatch_lines_item_id ON public.purchase_order_dispatch_lines USING btree (item_id);


--
-- Name: ix_po_dispatch_lines_po_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_dispatch_lines_po_id ON public.purchase_order_dispatch_lines USING btree (purchase_order_id);


--
-- Name: ix_po_dispatch_lines_po_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_dispatch_lines_po_line_id ON public.purchase_order_dispatch_lines USING btree (purchase_order_line_id);


--
-- Name: ix_po_ready_line_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_ready_line_created ON public.purchase_order_ready_events USING btree (purchase_order_line_id, created_at, id);


--
-- Name: ix_po_shortfalls_po_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_shortfalls_po_line ON public.purchase_order_shortfalls USING btree (purchase_order_id, purchase_order_line_id);


--
-- Name: ix_po_shortfalls_status_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_shortfalls_status_created ON public.purchase_order_shortfalls USING btree (status, created_at);


--
-- Name: ix_po_shortfalls_supplier_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_shortfalls_supplier_status ON public.purchase_order_shortfalls USING btree (supplier_name_snapshot, status);


--
-- Name: ix_po_types_active_name; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_po_types_active_name ON public.po_types USING btree (is_active, name);


--
-- Name: ix_purchase_order_amendment_lines_item_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_order_amendment_lines_item_id ON public.purchase_order_amendment_lines USING btree (item_id);


--
-- Name: ix_purchase_order_dispatches_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_order_dispatches_created_id ON public.purchase_order_dispatches USING btree (created_at, id);


--
-- Name: ix_purchase_order_dispatches_dispatch_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_order_dispatches_dispatch_date ON public.purchase_order_dispatches USING btree (dispatch_date);


--
-- Name: ix_purchase_order_dispatches_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_order_dispatches_line_id ON public.purchase_order_dispatches USING btree (purchase_order_line_id);


--
-- Name: ix_purchase_order_dispatches_po_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_order_dispatches_po_id ON public.purchase_order_dispatches USING btree (purchase_order_id);


--
-- Name: ix_purchase_order_email_attempts_erp_email_message_id; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_purchase_order_email_attempts_erp_email_message_id ON public.purchase_order_email_attempts USING btree (erp_email_message_id);


--
-- Name: ix_purchase_order_email_attempts_po_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_order_email_attempts_po_created ON public.purchase_order_email_attempts USING btree (purchase_order_id, created_at);


--
-- Name: ix_purchase_order_email_attempts_status_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_order_email_attempts_status_created ON public.purchase_order_email_attempts USING btree (status, created_at);


--
-- Name: ix_purchase_order_lines_item_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_order_lines_item_id ON public.purchase_order_lines USING btree (item_id);


--
-- Name: ix_purchase_order_lines_po_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_order_lines_po_id ON public.purchase_order_lines USING btree (purchase_order_id);


--
-- Name: ix_purchase_order_lines_route_issued; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_order_lines_route_issued ON public.purchase_order_lines USING btree (procurement_route, purchase_order_id, added_version);


--
-- Name: ix_purchase_order_updates_actor_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_order_updates_actor_id ON public.purchase_order_updates USING btree (actor_id);


--
-- Name: ix_purchase_order_updates_cancellation_request_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_order_updates_cancellation_request_id ON public.purchase_order_updates USING btree (cancellation_request_id);


--
-- Name: ix_purchase_order_updates_purchase_order_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_order_updates_purchase_order_id ON public.purchase_order_updates USING btree (purchase_order_id);


--
-- Name: ix_purchase_orders_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_orders_created_id ON public.purchase_orders USING btree (created_at, id);


--
-- Name: ix_purchase_orders_requester_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_orders_requester_created ON public.purchase_orders USING btree (requester_id, created_at);


--
-- Name: ix_purchase_orders_status_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_orders_status_created ON public.purchase_orders USING btree (status, created_at);


--
-- Name: ix_purchase_orders_supplier_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_orders_supplier_id ON public.purchase_orders USING btree (supplier_id);


--
-- Name: ix_ready_dispatch_batch_actor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ready_dispatch_batch_actor ON public.ready_dispatch_batches USING btree (actor_id, created_at, id);


--
-- Name: ix_ready_dispatch_batch_supplier; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ready_dispatch_batch_supplier ON public.ready_dispatch_batches USING btree (supplier_id, created_at, id);


--
-- Name: ix_ready_dispatch_canonical_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ready_dispatch_canonical_line ON public.ready_dispatch_allocations USING btree (dispatch_line_id, id);


--
-- Name: ix_ready_dispatch_source; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ready_dispatch_source ON public.ready_dispatch_allocations USING btree (ready_line_id, id);


--
-- Name: ix_ready_lines_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ready_lines_item ON public.ready_to_ship_lines USING btree (item_id, id);


--
-- Name: ix_ready_lines_po_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ready_lines_po_date ON public.ready_to_ship_lines USING btree (purchase_order_line_id, ready_date, id);


--
-- Name: ix_ready_lines_po_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ready_lines_po_line ON public.ready_to_ship_lines USING btree (purchase_order_line_id, id);


--
-- Name: ix_ready_release_actor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ready_release_actor ON public.ready_to_ship_releases USING btree (actor_id);


--
-- Name: ix_ready_release_line_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ready_release_line_created ON public.ready_to_ship_releases USING btree (ready_line_id, created_at, id);


--
-- Name: ix_ready_to_ship_actor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ready_to_ship_actor ON public.ready_to_ship USING btree (created_by_user_id);


--
-- Name: ix_ready_to_ship_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ready_to_ship_created ON public.ready_to_ship USING btree (created_at, id);


--
-- Name: ix_ready_to_ship_po_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ready_to_ship_po_created ON public.ready_to_ship USING btree (purchase_order_id, created_at, id);


--
-- Name: ix_ready_to_ship_supplier_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ready_to_ship_supplier_created ON public.ready_to_ship USING btree (supplier_id, created_at, id);


--
-- Name: ix_replacement_allocation_mapping; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_replacement_allocation_mapping ON public.delivery_replacement_allocation_links USING btree (mapping_id);


--
-- Name: ix_replacement_row_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_replacement_row_item ON public.delivery_replacement_rows USING btree (item_id);


--
-- Name: ix_sales_order_approval_lines_approval_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_order_approval_lines_approval_id ON public.sales_order_approval_lines USING btree (approval_id);


--
-- Name: ix_sales_order_approval_lines_item_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_order_approval_lines_item_id ON public.sales_order_approval_lines USING btree (item_id);


--
-- Name: ix_sales_order_approval_lines_operations_order_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_sales_order_approval_lines_operations_order_line_id ON public.sales_order_approval_lines USING btree (operations_order_line_id);


--
-- Name: ix_sales_order_approvals_operations_order_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_order_approvals_operations_order_id ON public.sales_order_approvals USING btree (operations_order_id);


--
-- Name: ix_sales_order_approvals_po_number; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_order_approvals_po_number ON public.sales_order_approvals USING btree (po_number);


--
-- Name: ix_sales_order_approvals_po_type_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_order_approvals_po_type_id ON public.sales_order_approvals USING btree (po_type_id);


--
-- Name: ix_sales_order_approvals_requester_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_order_approvals_requester_id ON public.sales_order_approvals USING btree (requester_id);


--
-- Name: ix_sales_order_approvals_reviewed_by_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_order_approvals_reviewed_by_user_id ON public.sales_order_approvals USING btree (reviewed_by_user_id);


--
-- Name: ix_sales_order_approvals_salesman_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_order_approvals_salesman_user_id ON public.sales_order_approvals USING btree (salesman_user_id);


--
-- Name: ix_sales_order_approvals_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_order_approvals_status ON public.sales_order_approvals USING btree (status);


--
-- Name: ix_sales_order_approvals_supervisor_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_order_approvals_supervisor_user_id ON public.sales_order_approvals USING btree (supervisor_user_id);


--
-- Name: ix_sales_order_line_changes_operations_order_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_order_line_changes_operations_order_line_id ON public.sales_order_line_changes USING btree (operations_order_line_id);


--
-- Name: ix_sales_order_line_changes_requester_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_order_line_changes_requester_id ON public.sales_order_line_changes USING btree (requester_id);


--
-- Name: ix_sales_order_line_changes_reviewed_by_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_order_line_changes_reviewed_by_user_id ON public.sales_order_line_changes USING btree (reviewed_by_user_id);


--
-- Name: ix_sales_order_line_changes_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_order_line_changes_status ON public.sales_order_line_changes USING btree (status);


--
-- Name: ix_sales_profiles_role_active; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_profiles_role_active ON public.sales_profiles USING btree (sales_role, active, user_id);


--
-- Name: ix_sales_profiles_supervisor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_profiles_supervisor ON public.sales_profiles USING btree (supervisor_user_id, active, user_id);


--
-- Name: ix_sales_request_approved_order; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_request_approved_order ON public.sales_order_requests USING btree (approved_order_id);


--
-- Name: ix_sales_request_decider; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_request_decider ON public.sales_order_requests USING btree (decided_by_user_id);


--
-- Name: ix_sales_request_line_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_request_line_item ON public.sales_order_request_lines USING btree (item_id);


--
-- Name: ix_sales_request_line_po_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_request_line_po_type ON public.sales_order_request_lines USING btree (po_type_id);


--
-- Name: ix_sales_request_line_request; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_request_line_request ON public.sales_order_request_lines USING btree (request_id, id);


--
-- Name: ix_sales_request_line_salesman; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_request_line_salesman ON public.sales_order_request_lines USING btree (salesman_user_id);


--
-- Name: ix_sales_request_line_supervisor; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_request_line_supervisor ON public.sales_order_request_lines USING btree (supervisor_user_id);


--
-- Name: ix_sales_request_po; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_request_po ON public.sales_order_requests USING btree (po_number, id);


--
-- Name: ix_sales_request_requester_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_request_requester_created ON public.sales_order_requests USING btree (requested_by_user_id, created_at, id);


--
-- Name: ix_sales_request_status_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_request_status_created ON public.sales_order_requests USING btree (status, created_at, id);


--
-- Name: ix_shipment_activities_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_shipment_activities_created_id ON public.shipment_activities USING btree (created_at, id);


--
-- Name: ix_shipment_activities_po_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_shipment_activities_po_created ON public.shipment_activities USING btree (purchase_order_id, created_at);


--
-- Name: ix_shipment_activities_shipment_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_shipment_activities_shipment_created ON public.shipment_activities USING btree (shipment_id, created_at);


--
-- Name: ix_shipment_comments_shipment_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_shipment_comments_shipment_created ON public.shipment_comments USING btree (shipment_id, created_at, id);


--
-- Name: ix_shipment_line_batches_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_shipment_line_batches_line_id ON public.shipment_line_batches USING btree (shipment_line_id, id);


--
-- Name: ix_shipment_line_batches_ready; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_shipment_line_batches_ready ON public.shipment_line_batches USING btree (ready_dispatch_allocation_id, id);


--
-- Name: ix_shipment_lines_item_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_shipment_lines_item_id ON public.shipment_lines USING btree (item_id);


--
-- Name: ix_shipment_lines_po_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_shipment_lines_po_id ON public.shipment_lines USING btree (purchase_order_id);


--
-- Name: ix_shipment_lines_po_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_shipment_lines_po_line_id ON public.shipment_lines USING btree (purchase_order_line_id);


--
-- Name: ix_shipment_lines_shipment_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_shipment_lines_shipment_id ON public.shipment_lines USING btree (shipment_id);


--
-- Name: ix_shipments_bl_number_lower_pattern; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_shipments_bl_number_lower_pattern ON public.shipments USING btree (lower((bl_number)::text) text_pattern_ops);


--
-- Name: ix_shipments_container_number_lower_pattern; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_shipments_container_number_lower_pattern ON public.shipments USING btree (lower((container_number)::text) text_pattern_ops);


--
-- Name: ix_shipments_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_shipments_created_id ON public.shipments USING btree (created_at, id);


--
-- Name: ix_shipments_po_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_shipments_po_id ON public.shipments USING btree (purchase_order_id);


--
-- Name: ix_shipments_status_eta; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_shipments_status_eta ON public.shipments USING btree (status, expected_arrival_date);


--
-- Name: ix_stock_activities_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_activities_created_id ON public.stock_activities USING btree (created_at, id);


--
-- Name: ix_stock_activities_dispatch_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_activities_dispatch_id ON public.stock_activities USING btree (dispatch_id);


--
-- Name: ix_stock_activities_from_location; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_activities_from_location ON public.stock_activities USING btree (from_location_id);


--
-- Name: ix_stock_activities_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_activities_item ON public.stock_activities USING btree (item_id);


--
-- Name: ix_stock_activities_performed_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_activities_performed_by ON public.stock_activities USING btree (performed_by);


--
-- Name: ix_stock_activities_purchase_order_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_activities_purchase_order_id ON public.stock_activities USING btree (purchase_order_id);


--
-- Name: ix_stock_activities_receipt_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_activities_receipt_id ON public.stock_activities USING btree (inventory_receipt_id);


--
-- Name: ix_stock_activities_shipment_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_activities_shipment_id ON public.stock_activities USING btree (shipment_id);


--
-- Name: ix_stock_activities_source_reference; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_activities_source_reference ON public.stock_activities USING btree (source_reference);


--
-- Name: ix_stock_activities_to_location; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_activities_to_location ON public.stock_activities USING btree (to_location_id);


--
-- Name: ix_stock_activities_transfer_out; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_activities_transfer_out ON public.stock_activities USING btree (transfer_out_id);


--
-- Name: ix_stock_activities_transfer_return; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_activities_transfer_return ON public.stock_activities USING btree (transfer_return_id);


--
-- Name: ix_stock_activities_type_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_activities_type_created ON public.stock_activities USING btree (activity_type, created_at);


--
-- Name: ix_stock_activities_warehouse_receipt_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_activities_warehouse_receipt_id ON public.stock_activities USING btree (warehouse_receipt_id);


--
-- Name: ix_stock_internal_from; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_internal_from ON public.stock_activities USING btree (from_inventory_allocation_id);


--
-- Name: ix_stock_internal_to; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_internal_to ON public.stock_activities USING btree (to_inventory_allocation_id);


--
-- Name: ix_supplier_confirmation_event_lines_event_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_supplier_confirmation_event_lines_event_id ON public.supplier_confirmation_event_lines USING btree (event_id);


--
-- Name: ix_supplier_confirmation_events_actor_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_supplier_confirmation_events_actor_id ON public.supplier_confirmation_events USING btree (actor_id);


--
-- Name: ix_supplier_confirmation_events_supplier_response_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_supplier_confirmation_events_supplier_response_id ON public.supplier_confirmation_events USING btree (supplier_response_id);


--
-- Name: ix_supplier_confirmation_line_event; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_supplier_confirmation_line_event ON public.supplier_confirmation_event_lines USING btree (purchase_order_line_id, event_id);


--
-- Name: ix_supplier_confirmation_po_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_supplier_confirmation_po_created ON public.supplier_confirmation_events USING btree (purchase_order_id, created_at, id);


--
-- Name: ix_supplier_response_lines_po_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_supplier_response_lines_po_line_id ON public.supplier_response_lines USING btree (purchase_order_line_id);


--
-- Name: ix_supplier_response_lines_response_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_supplier_response_lines_response_id ON public.supplier_response_lines USING btree (supplier_response_id);


--
-- Name: ix_supplier_responses_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_supplier_responses_created_at ON public.supplier_responses USING btree (recorded_at);


--
-- Name: ix_supplier_responses_po_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_supplier_responses_po_id ON public.supplier_responses USING btree (purchase_order_id);


--
-- Name: ix_suppliers_active_name; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_suppliers_active_name ON public.suppliers USING btree (is_active, name);


--
-- Name: ix_suppliers_email; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_suppliers_email ON public.suppliers USING btree (email);


--
-- Name: ix_suppliers_supplier_ref; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_suppliers_supplier_ref ON public.suppliers USING btree (supplier_ref);


--
-- Name: ix_task_assignments_assigned_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_task_assignments_assigned_by ON public.task_assignments USING btree (assigned_by_user_id);


--
-- Name: ix_task_assignments_removed_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_task_assignments_removed_by ON public.task_assignments USING btree (removed_by_user_id) WHERE (removed_by_user_id IS NOT NULL);


--
-- Name: ix_task_assignments_user_active_task; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_task_assignments_user_active_task ON public.task_assignments USING btree (user_id, task_id) WHERE (removed_at IS NULL);


--
-- Name: ix_task_assignments_user_history; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_task_assignments_user_history ON public.task_assignments USING btree (user_id, id);


--
-- Name: ix_task_messages_sender_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_task_messages_sender_created ON public.task_messages USING btree (sender_user_id, created_at, id);


--
-- Name: ix_task_messages_task_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_task_messages_task_created_id ON public.task_messages USING btree (task_id, created_at, id);


--
-- Name: ix_tasks_assignee_status_activity; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tasks_assignee_status_activity ON public.tasks USING btree (assigned_to_user_id, status, updated_at, id);


--
-- Name: ix_tasks_creator_status_activity; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tasks_creator_status_activity ON public.tasks USING btree (created_by_user_id, status, updated_at, id);


--
-- Name: ix_tasks_priority_activity; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tasks_priority_activity ON public.tasks USING btree (priority, updated_at, id);


--
-- Name: ix_tasks_status_activity; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tasks_status_activity ON public.tasks USING btree (status, updated_at, id);


--
-- Name: ix_transfer_out_batch_lines_inventory_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_batch_lines_inventory_id ON public.transfer_out_batch_lines USING btree (inventory_receipt_id);


--
-- Name: ix_transfer_out_batch_lines_item_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_batch_lines_item_id ON public.transfer_out_batch_lines USING btree (item_id);


--
-- Name: ix_transfer_out_batch_lines_transfer_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_batch_lines_transfer_id ON public.transfer_out_batch_lines USING btree (transfer_out_id);


--
-- Name: ix_transfer_out_lines_allocation_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_lines_allocation_id ON public.transfer_out_lines USING btree (inventory_receipt_location_id);


--
-- Name: ix_transfer_out_lines_batch_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_lines_batch_line_id ON public.transfer_out_lines USING btree (batch_line_id);


--
-- Name: ix_transfer_out_lines_inventory_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_lines_inventory_id ON public.transfer_out_lines USING btree (inventory_receipt_id);


--
-- Name: ix_transfer_out_lines_item_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_lines_item_id ON public.transfer_out_lines USING btree (item_id);


--
-- Name: ix_transfer_out_lines_location_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_lines_location_id ON public.transfer_out_lines USING btree (location_id);


--
-- Name: ix_transfer_out_lines_replacement_pair_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_lines_replacement_pair_id ON public.transfer_out_lines USING btree (replacement_pair_id);


--
-- Name: ix_transfer_out_lines_transfer_out_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_lines_transfer_out_id ON public.transfer_out_lines USING btree (transfer_out_id);


--
-- Name: ix_transfer_out_replacement_original_lines_operations_b_7d4b; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_replacement_original_lines_operations_b_7d4b ON public.transfer_out_replacement_original_lines USING btree (operations_booking_id);


--
-- Name: ix_transfer_out_replacement_original_lines_operations_o_3bfd; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_replacement_original_lines_operations_o_3bfd ON public.transfer_out_replacement_original_lines USING btree (operations_order_line_id);


--
-- Name: ix_transfer_out_return_lines_inventory_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_return_lines_inventory_id ON public.transfer_out_return_lines USING btree (inventory_receipt_id);


--
-- Name: ix_transfer_out_return_lines_item_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_return_lines_item_id ON public.transfer_out_return_lines USING btree (item_id);


--
-- Name: ix_transfer_out_return_lines_return_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_return_lines_return_id ON public.transfer_out_return_lines USING btree (return_id);


--
-- Name: ix_transfer_out_return_lines_transfer_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_return_lines_transfer_line_id ON public.transfer_out_return_lines USING btree (transfer_out_line_id);


--
-- Name: ix_transfer_out_return_locations_allocation_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_return_locations_allocation_id ON public.transfer_out_return_locations USING btree (inventory_receipt_location_id);


--
-- Name: ix_transfer_out_return_locations_location_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_return_locations_location_id ON public.transfer_out_return_locations USING btree (location_id);


--
-- Name: ix_transfer_out_return_locations_return_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_return_locations_return_line_id ON public.transfer_out_return_locations USING btree (return_line_id);


--
-- Name: ix_transfer_out_returns_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_returns_created_id ON public.transfer_out_returns USING btree (created_at, id);


--
-- Name: ix_transfer_out_returns_transfer_out_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_out_returns_transfer_out_id ON public.transfer_out_returns USING btree (transfer_out_id);


--
-- Name: ix_transfer_outs_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_outs_created_id ON public.transfer_outs USING btree (created_at, id);


--
-- Name: ix_transfer_outs_destination_name; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_outs_destination_name ON public.transfer_outs USING btree (destination_name);


--
-- Name: ix_transfer_outs_replacement_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_outs_replacement_created ON public.transfer_outs USING btree (replacement_mode, created_at, id);


--
-- Name: ix_transfer_outs_source; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_outs_source ON public.transfer_outs USING btree (source_type, source_record_id);


--
-- Name: ix_transfer_outs_transfer_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transfer_outs_transfer_date ON public.transfer_outs USING btree (transfer_date);


--
-- Name: ix_tro_replacement_original_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tro_replacement_original_item ON public.transfer_out_replacement_original_lines USING btree (item_id);


--
-- Name: ix_tro_replacement_original_po; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tro_replacement_original_po ON public.transfer_out_replacement_original_lines USING btree (purchase_order_id);


--
-- Name: ix_tro_replacement_original_po_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tro_replacement_original_po_line ON public.transfer_out_replacement_original_lines USING btree (purchase_order_line_id);


--
-- Name: ix_tro_replacement_original_replacement_item; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tro_replacement_original_replacement_item ON public.transfer_out_replacement_original_lines USING btree (replacement_item_id);


--
-- Name: ix_tro_replacement_original_transfer; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_tro_replacement_original_transfer ON public.transfer_out_replacement_original_lines USING btree (transfer_out_id, id);


--
-- Name: ix_user_dashboard_layouts_user; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_dashboard_layouts_user ON public.user_dashboard_layouts USING btree (user_id);


--
-- Name: ix_user_dashboard_widgets_layout_position; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_dashboard_widgets_layout_position ON public.user_dashboard_widgets USING btree (layout_id, "position");


--
-- Name: ix_user_dashboard_widgets_widget_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_dashboard_widgets_widget_key ON public.user_dashboard_widgets USING btree (widget_key);


--
-- Name: ix_user_email_connections_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_email_connections_status ON public.user_email_connections USING btree (connection_status, updated_at);


--
-- Name: ix_user_module_permissions_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_module_permissions_key ON public.user_module_permissions USING btree (permission_key);


--
-- Name: ix_user_module_permissions_user; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_module_permissions_user ON public.user_module_permissions USING btree (user_id);


--
-- Name: ix_user_quick_modules_user_position; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_quick_modules_user_position ON public.user_quick_modules USING btree (user_id, "position");


--
-- Name: ix_user_table_columns_configuration_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_table_columns_configuration_id ON public.user_table_columns USING btree (configuration_id);


--
-- Name: ix_user_table_configurations_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_table_configurations_user_id ON public.user_table_configurations USING btree (user_id);


--
-- Name: ix_user_table_layouts_table_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_user_table_layouts_table_key ON public.user_table_layouts USING btree (table_key);


--
-- Name: ix_users_email_normalized; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_users_email_normalized ON public.users USING btree (lower(btrim((email)::text))) WHERE (email IS NOT NULL);


--
-- Name: ix_users_factory_active; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_users_factory_active ON public.users USING btree (is_factory_account, is_active, access_status, id);


--
-- Name: ix_users_username_normalized; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_users_username_normalized ON public.users USING btree (lower(btrim((username)::text)));


--
-- Name: ix_warehouse_damage_reports_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_damage_reports_created_id ON public.warehouse_damage_reports USING btree (created_at, id);


--
-- Name: ix_warehouse_damage_reports_dispatch_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_damage_reports_dispatch_id ON public.warehouse_damage_reports USING btree (dispatch_id);


--
-- Name: ix_warehouse_damage_reports_inbound_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_damage_reports_inbound_line ON public.warehouse_damage_reports USING btree (inbound_receipt_line_id);


--
-- Name: ix_warehouse_damage_reports_item_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_damage_reports_item_id ON public.warehouse_damage_reports USING btree (item_id);


--
-- Name: ix_warehouse_damage_reports_po_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_damage_reports_po_created ON public.warehouse_damage_reports USING btree (purchase_order_id, created_at);


--
-- Name: ix_warehouse_damage_reports_receipt_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_damage_reports_receipt_id ON public.warehouse_damage_reports USING btree (warehouse_receipt_id);


--
-- Name: ix_warehouse_damage_reports_shipment_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_damage_reports_shipment_id ON public.warehouse_damage_reports USING btree (shipment_id);


--
-- Name: ix_warehouse_layout_objects_layout_type; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_layout_objects_layout_type ON public.warehouse_layout_objects USING btree (layout_id, object_type);


--
-- Name: ix_warehouse_layout_objects_location_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_layout_objects_location_id ON public.warehouse_layout_objects USING btree (location_id);


--
-- Name: ix_warehouse_layouts_main_status_updated; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_layouts_main_status_updated ON public.warehouse_layouts USING btree (main_location, status, updated_at);


--
-- Name: ix_warehouse_layouts_warehouse_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_layouts_warehouse_id ON public.warehouse_layouts USING btree (warehouse_id);


--
-- Name: ix_warehouse_layouts_warehouse_status_updated; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_layouts_warehouse_status_updated ON public.warehouse_layouts USING btree (warehouse_id, status, updated_at);


--
-- Name: ix_warehouse_receipts_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_receipts_created_id ON public.warehouse_receipts USING btree (created_at, id);


--
-- Name: ix_warehouse_receipts_dispatch_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_receipts_dispatch_id ON public.warehouse_receipts USING btree (dispatch_id);


--
-- Name: ix_warehouse_receipts_dispatch_line_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_receipts_dispatch_line_created ON public.warehouse_receipts USING btree (dispatch_line_id, created_at);


--
-- Name: ix_warehouse_receipts_po_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_receipts_po_created ON public.warehouse_receipts USING btree (purchase_order_id, created_at);


--
-- Name: ix_warehouse_receipts_purchase_order_line_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_receipts_purchase_order_line_id ON public.warehouse_receipts USING btree (purchase_order_line_id);


--
-- Name: ix_warehouse_receipts_shipment_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_receipts_shipment_created ON public.warehouse_receipts USING btree (shipment_id, created_at);


--
-- Name: ix_warehouse_receipts_shipment_line_batch; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX ix_warehouse_receipts_shipment_line_batch ON public.warehouse_receipts USING btree (shipment_line_batch_id);


--
-- Name: ix_warehouse_receipts_shipment_line_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_receipts_shipment_line_created ON public.warehouse_receipts USING btree (shipment_line_id, created_at);


--
-- Name: ix_warehouse_shortage_reports_created_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_shortage_reports_created_id ON public.warehouse_shortage_reports USING btree (created_at, id);


--
-- Name: ix_warehouse_shortage_reports_inbound_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_shortage_reports_inbound_line ON public.warehouse_shortage_reports USING btree (inbound_receipt_line_id);


--
-- Name: ix_warehouse_shortage_reports_item_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_shortage_reports_item_created ON public.warehouse_shortage_reports USING btree (item_id, created_at);


--
-- Name: ix_warehouse_shortage_reports_po_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_shortage_reports_po_created ON public.warehouse_shortage_reports USING btree (purchase_order_id, created_at);


--
-- Name: ix_warehouse_shortage_reports_shipment_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_shortage_reports_shipment_line ON public.warehouse_shortage_reports USING btree (shipment_line_id);


--
-- Name: ix_warehouse_shortage_reports_source_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouse_shortage_reports_source_created ON public.warehouse_shortage_reports USING btree (source_type, created_at, id);


--
-- Name: ix_warehouses_active_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_warehouses_active_code ON public.warehouses USING btree (is_active, warehouse_code);


--
-- Name: ix_whh_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_whh_created ON public.warehouse_stock_holdings USING btree (created_at, id);


--
-- Name: ix_whh_warehouse_status_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_whh_warehouse_status_date ON public.warehouse_stock_holdings USING btree (warehouse_id, status, created_at, id);


--
-- Name: ix_whha_holding_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_whha_holding_date ON public.warehouse_holding_actions USING btree (holding_id, created_at, id);


--
-- Name: ix_whhal_line_action; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_whhal_line_action ON public.warehouse_holding_action_lines USING btree (holding_line_id, action_id);


--
-- Name: ix_whhl_holding; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_whhl_holding ON public.warehouse_stock_holding_lines USING btree (holding_id);


--
-- Name: ix_whhp_allocation; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_whhp_allocation ON public.warehouse_stock_holding_positions USING btree (inventory_allocation_id, holding_line_id);


--
-- Name: ix_whhp_physical_pending; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_whhp_physical_pending ON public.warehouse_stock_holding_positions USING btree (holding_line_id, id) WHERE ((physical_moved_at IS NULL) AND (allocated_qty > 0));


--
-- Name: ix_whht_transfer; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_whht_transfer ON public.warehouse_stock_holding_transfers USING btree (transfer_out_id);


--
-- Name: ix_workflow_task_delivery; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_workflow_task_delivery ON public.workflow_task_links USING btree (delivery_request_id, delivery_offer_id, stage);


--
-- Name: ix_workflow_task_offer; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_workflow_task_offer ON public.workflow_task_links USING btree (delivery_offer_id);


--
-- Name: ix_workflow_task_sales; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_workflow_task_sales ON public.workflow_task_links USING btree (sales_order_request_id, stage);


--
-- Name: legacy_0102_ix_replacement_group_offer; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX legacy_0102_ix_replacement_group_offer ON public.legacy_0102_delivery_replacement_groups USING btree (offer_id, id);


--
-- Name: legacy_0102_ix_replacement_group_request; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX legacy_0102_ix_replacement_group_request ON public.legacy_0102_delivery_replacement_groups USING btree (delivery_request_id, id);


--
-- Name: legacy_0102_ix_replacement_mapping_offer_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX legacy_0102_ix_replacement_mapping_offer_line ON public.legacy_0102_delivery_replacement_mappings USING btree (offer_line_id);


--
-- Name: legacy_0102_ix_replacement_mapping_operations; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX legacy_0102_ix_replacement_mapping_operations ON public.legacy_0102_delivery_replacement_mappings USING btree (operations_entry_id);


--
-- Name: legacy_0102_ix_replacement_mapping_request_line; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX legacy_0102_ix_replacement_mapping_request_line ON public.legacy_0102_delivery_replacement_mappings USING btree (delivery_request_line_id);


--
-- Name: uq_delivery_offer_current; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_delivery_offer_current ON public.delivery_request_offers USING btree (delivery_request_id) WHERE is_current;


--
-- Name: uq_erp_email_active_po; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_erp_email_active_po ON public.erp_email_messages USING btree (purchase_order_id) WHERE ((purchase_order_id IS NOT NULL) AND ((status)::text = ANY ((ARRAY['PENDING'::character varying, 'SENDING'::character varying, 'UNKNOWN'::character varying])::text[])));


--
-- Name: uq_factory_quantity_proposal_current_line; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_factory_quantity_proposal_current_line ON public.factory_quantity_proposal_lines USING btree (purchase_order_line_id) WHERE is_current;


--
-- Name: uq_locations_aisle_key_per_warehouse; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_locations_aisle_key_per_warehouse ON public.locations USING btree (warehouse_id, aisle_key) WHERE ((location_kind)::text = 'AISLE'::text);


--
-- Name: uq_locations_aisle_name_per_warehouse; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_locations_aisle_name_per_warehouse ON public.locations USING btree (warehouse_id, lower(btrim((aisle_name)::text))) WHERE ((location_kind)::text = 'AISLE'::text);


--
-- Name: uq_locations_holding_per_warehouse; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_locations_holding_per_warehouse ON public.locations USING btree (warehouse_id) WHERE ((location_kind)::text = 'WAREHOUSE_HOLDING'::text);


--
-- Name: uq_locations_rackless_warehouse_root; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_locations_rackless_warehouse_root ON public.locations USING btree (warehouse_id) WHERE ((warehouse_id IS NOT NULL) AND (rack IS NULL) AND (level IS NULL) AND ((location_kind)::text = 'PHYSICAL'::text));


--
-- Name: uq_locations_unallocated_per_warehouse; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_locations_unallocated_per_warehouse ON public.locations USING btree (warehouse_id) WHERE ((warehouse_id IS NOT NULL) AND ((location_kind)::text = 'UNALLOCATED'::text));


--
-- Name: uq_locations_warehouse_rack_level; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_locations_warehouse_rack_level ON public.locations USING btree (warehouse_id, upper(btrim((rack)::text)), upper(btrim((level)::text))) WHERE ((warehouse_id IS NOT NULL) AND (rack IS NOT NULL) AND (level IS NOT NULL));


--
-- Name: uq_ops_import_single_attempt; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_ops_import_single_attempt ON public.operations_opening_import_batches USING btree (created_by) WHERE (single_attempt AND (dismissed_at IS NULL) AND ((source_kind)::text = 'XLSX'::text) AND ((state)::text = ANY ((ARRAY['QUEUED'::character varying, 'VALIDATING'::character varying, 'REVALIDATING'::character varying, 'VALID'::character varying, 'COMMIT_QUEUED'::character varying, 'COMMITTING'::character varying])::text[])));


--
-- Name: uq_password_reset_requests_pending_user; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_password_reset_requests_pending_user ON public.password_reset_requests USING btree (user_id) WHERE ((status)::text = 'PENDING'::text);


--
-- Name: uq_po_types_name_ci; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_po_types_name_ci ON public.po_types USING btree (lower((name)::text));


--
-- Name: uq_sales_areas_name_ci; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_sales_areas_name_ci ON public.sales_areas USING btree (lower((name)::text));


--
-- Name: uq_sales_request_pending_identity; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_sales_request_pending_identity ON public.sales_order_request_lines USING btree (po_number, line_number) WHERE pending_claim;


--
-- Name: uq_user_email_connections_notification_sender; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_user_email_connections_notification_sender ON public.user_email_connections USING btree (is_notification_sender) WHERE (is_notification_sender = true);


--
-- Name: uq_users_username_normalized; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_users_username_normalized ON public.users USING btree (lower(btrim((username)::text)));


--
-- Name: uq_warehouse_layouts_one_draft_per_warehouse; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_warehouse_layouts_one_draft_per_warehouse ON public.warehouse_layouts USING btree (warehouse_id) WHERE (((status)::text = 'DRAFT'::text) AND (warehouse_id IS NOT NULL));


--
-- Name: uq_warehouse_layouts_one_published_per_warehouse; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_warehouse_layouts_one_published_per_warehouse ON public.warehouse_layouts USING btree (warehouse_id) WHERE (((status)::text = 'PUBLISHED'::text) AND (warehouse_id IS NOT NULL));


--
-- Name: uq_whhp_legacy_line_position; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_whhp_legacy_line_position ON public.warehouse_stock_holding_positions USING btree (holding_line_id, inventory_allocation_id) WHERE (physical_moved_at IS NULL);


--
-- Name: uq_whhp_physical_line_source; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_whhp_physical_line_source ON public.warehouse_stock_holding_positions USING btree (holding_line_id, inventory_allocation_id, return_location_id) WHERE (physical_moved_at IS NOT NULL);


--
-- Name: tasks task_guard_projection; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER task_guard_projection BEFORE UPDATE OF assigned_to_user_id ON public.tasks FOR EACH ROW EXECUTE FUNCTION public.apex_task_guard_projection();


--
-- Name: task_assignments task_project_assignee; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER task_project_assignee AFTER INSERT OR DELETE OR UPDATE ON public.task_assignments FOR EACH ROW EXECUTE FUNCTION public.apex_task_project_assignee();


--
-- Name: task_assignments task_require_assignment; Type: TRIGGER; Schema: public; Owner: -
--

CREATE CONSTRAINT TRIGGER task_require_assignment AFTER INSERT OR DELETE OR UPDATE ON public.task_assignments DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.apex_task_require_assignment();


--
-- Name: tasks task_seed_assignment; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER task_seed_assignment AFTER INSERT ON public.tasks FOR EACH ROW EXECUTE FUNCTION public.apex_task_seed_assignment();


--
-- Name: purchase_order_lines trg_0120_po_line_route; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_0120_po_line_route BEFORE INSERT OR UPDATE OF purchase_order_id, procurement_route ON public.purchase_order_lines FOR EACH ROW EXECUTE FUNCTION public.apex_0120_route_po_line();


--
-- Name: purchase_orders trg_0120_po_supplier_route; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_0120_po_supplier_route AFTER UPDATE OF supplier_id ON public.purchase_orders FOR EACH ROW EXECUTE FUNCTION public.apex_0120_route_po_supplier();


--
-- Name: suppliers trg_0120_supplier_route; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_0120_supplier_route AFTER UPDATE OF name ON public.suppliers FOR EACH ROW EXECUTE FUNCTION public.apex_0120_route_supplier_orders();


--
-- Name: factory_dispatch_line_batches trg_factory_dispatch_batch_lineage_0129; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_factory_dispatch_batch_lineage_0129 BEFORE INSERT OR DELETE OR UPDATE ON public.factory_dispatch_line_batches FOR EACH ROW EXECUTE FUNCTION public.dispatch_batch_lineage_0129();


--
-- Name: factory_dispatch_line_batches trg_factory_dispatch_batch_total_0129; Type: TRIGGER; Schema: public; Owner: -
--

CREATE CONSTRAINT TRIGGER trg_factory_dispatch_batch_total_0129 AFTER INSERT OR DELETE OR UPDATE ON public.factory_dispatch_line_batches DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.dispatch_batch_totals_0129();


--
-- Name: operations_order_lines trg_operations_sales_area; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_operations_sales_area BEFORE INSERT OR UPDATE OF area, area_id ON public.operations_order_lines FOR EACH ROW EXECUTE FUNCTION public.apex_sync_sales_area();


--
-- Name: operations_opening_import_batches trg_ops_import_protocol_0101; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_ops_import_protocol_0101 BEFORE INSERT OR UPDATE ON public.operations_opening_import_batches FOR EACH ROW EXECUTE FUNCTION public.ops_import_protocol_guard_0101();


--
-- Name: ready_dispatch_allocations trg_ready_dispatch_allocations_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_ready_dispatch_allocations_immutable BEFORE DELETE OR UPDATE ON public.ready_dispatch_allocations FOR EACH ROW EXECUTE FUNCTION public.ready_immutable_0126();


--
-- Name: ready_dispatch_allocations trg_ready_dispatch_allocations_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_ready_dispatch_allocations_lineage BEFORE INSERT ON public.ready_dispatch_allocations FOR EACH ROW EXECUTE FUNCTION public.ready_lineage_0126();


--
-- Name: ready_dispatch_batches trg_ready_dispatch_batches_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_ready_dispatch_batches_immutable BEFORE DELETE OR UPDATE ON public.ready_dispatch_batches FOR EACH ROW EXECUTE FUNCTION public.ready_immutable_0126();


--
-- Name: ready_to_ship_lines trg_ready_lines_date_required_0127; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_ready_lines_date_required_0127 BEFORE INSERT ON public.ready_to_ship_lines FOR EACH ROW EXECUTE FUNCTION public.ready_date_required_0127();


--
-- Name: ready_to_ship trg_ready_to_ship_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_ready_to_ship_immutable BEFORE DELETE OR UPDATE ON public.ready_to_ship FOR EACH ROW EXECUTE FUNCTION public.ready_immutable_0126();


--
-- Name: ready_to_ship trg_ready_to_ship_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_ready_to_ship_lineage BEFORE INSERT ON public.ready_to_ship FOR EACH ROW EXECUTE FUNCTION public.ready_lineage_0126();


--
-- Name: ready_to_ship_lines trg_ready_to_ship_lines_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_ready_to_ship_lines_immutable BEFORE DELETE OR UPDATE ON public.ready_to_ship_lines FOR EACH ROW EXECUTE FUNCTION public.ready_immutable_0126();


--
-- Name: ready_to_ship_lines trg_ready_to_ship_lines_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_ready_to_ship_lines_lineage BEFORE INSERT ON public.ready_to_ship_lines FOR EACH ROW EXECUTE FUNCTION public.ready_lineage_0126();


--
-- Name: ready_to_ship_releases trg_ready_to_ship_releases_immutable; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_ready_to_ship_releases_immutable BEFORE DELETE OR UPDATE ON public.ready_to_ship_releases FOR EACH ROW EXECUTE FUNCTION public.ready_immutable_0126();


--
-- Name: ready_to_ship_releases trg_ready_to_ship_releases_lineage; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_ready_to_ship_releases_lineage BEFORE INSERT ON public.ready_to_ship_releases FOR EACH ROW EXECUTE FUNCTION public.ready_lineage_0126();


--
-- Name: shipment_line_batches trg_shipment_batch_lineage_0129; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_shipment_batch_lineage_0129 BEFORE INSERT OR DELETE OR UPDATE ON public.shipment_line_batches FOR EACH ROW EXECUTE FUNCTION public.dispatch_batch_lineage_0129();


--
-- Name: shipment_line_batches trg_shipment_batch_total_0129; Type: TRIGGER; Schema: public; Owner: -
--

CREATE CONSTRAINT TRIGGER trg_shipment_batch_total_0129 AFTER INSERT OR DELETE OR UPDATE ON public.shipment_line_batches DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.dispatch_batch_totals_0129();


--
-- Name: admin_action_reversals admin_action_reversals_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admin_action_reversals
    ADD CONSTRAINT admin_action_reversals_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: admin_action_reversals admin_action_reversals_compensation_event_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admin_action_reversals
    ADD CONSTRAINT admin_action_reversals_compensation_event_id_fkey FOREIGN KEY (compensation_event_id) REFERENCES public.audit_events(id) ON DELETE RESTRICT;


--
-- Name: admin_action_reversals admin_action_reversals_holding_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admin_action_reversals
    ADD CONSTRAINT admin_action_reversals_holding_id_fkey FOREIGN KEY (holding_id) REFERENCES public.warehouse_stock_holdings(id) ON DELETE RESTRICT;


--
-- Name: admin_action_reversals admin_action_reversals_original_event_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admin_action_reversals
    ADD CONSTRAINT admin_action_reversals_original_event_id_fkey FOREIGN KEY (original_event_id) REFERENCES public.audit_events(id) ON DELETE RESTRICT;


--
-- Name: admin_action_reversals admin_action_reversals_po_type_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admin_action_reversals
    ADD CONSTRAINT admin_action_reversals_po_type_id_fkey FOREIGN KEY (po_type_id) REFERENCES public.po_types(id) ON DELETE RESTRICT;


--
-- Name: admin_action_reversals admin_action_reversals_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admin_action_reversals
    ADD CONSTRAINT admin_action_reversals_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: admin_action_reversals admin_action_reversals_reversal_event_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.admin_action_reversals
    ADD CONSTRAINT admin_action_reversals_reversal_event_id_fkey FOREIGN KEY (reversal_event_id) REFERENCES public.audit_events(id) ON DELETE RESTRICT;


--
-- Name: appearance_profiles appearance_profiles_configured_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.appearance_profiles
    ADD CONSTRAINT appearance_profiles_configured_by_user_id_fkey FOREIGN KEY (configured_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: attention_preference_categories attention_preference_categories_preference_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attention_preference_categories
    ADD CONSTRAINT attention_preference_categories_preference_id_fkey FOREIGN KEY (preference_id) REFERENCES public.attention_preferences(id) ON DELETE CASCADE;


--
-- Name: attention_preferences attention_preferences_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.attention_preferences
    ADD CONSTRAINT attention_preferences_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: audit_events audit_events_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: delivery_offer_revision_allocations delivery_offer_revision_allocation_inventory_allocation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_revision_allocations
    ADD CONSTRAINT delivery_offer_revision_allocation_inventory_allocation_id_fkey FOREIGN KEY (inventory_allocation_id) REFERENCES public.inventory_receipt_locations(id) ON DELETE RESTRICT;


--
-- Name: delivery_offer_revision_allocations delivery_offer_revision_allocations_inventory_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_revision_allocations
    ADD CONSTRAINT delivery_offer_revision_allocations_inventory_receipt_id_fkey FOREIGN KEY (inventory_receipt_id) REFERENCES public.inventory_receipts(id) ON DELETE RESTRICT;


--
-- Name: delivery_offer_revision_allocations delivery_offer_revision_allocations_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_revision_allocations
    ADD CONSTRAINT delivery_offer_revision_allocations_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: delivery_offer_revision_allocations delivery_offer_revision_allocations_location_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_revision_allocations
    ADD CONSTRAINT delivery_offer_revision_allocations_location_id_fkey FOREIGN KEY (location_id) REFERENCES public.locations(id) ON DELETE RESTRICT;


--
-- Name: delivery_offer_revision_allocations delivery_offer_revision_allocations_revision_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_revision_allocations
    ADD CONSTRAINT delivery_offer_revision_allocations_revision_line_id_fkey FOREIGN KEY (revision_line_id) REFERENCES public.delivery_offer_revision_lines(id) ON DELETE RESTRICT;


--
-- Name: delivery_offer_revision_lines delivery_offer_revision_lines_request_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_revision_lines
    ADD CONSTRAINT delivery_offer_revision_lines_request_line_id_fkey FOREIGN KEY (request_line_id) REFERENCES public.delivery_request_lines(id) ON DELETE RESTRICT;


--
-- Name: delivery_offer_revision_lines delivery_offer_revision_lines_revision_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_revision_lines
    ADD CONSTRAINT delivery_offer_revision_lines_revision_id_fkey FOREIGN KEY (revision_id) REFERENCES public.delivery_offer_revisions(id) ON DELETE RESTRICT;


--
-- Name: delivery_offer_revisions delivery_offer_revisions_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_revisions
    ADD CONSTRAINT delivery_offer_revisions_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: delivery_offer_revisions delivery_offer_revisions_offer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_revisions
    ADD CONSTRAINT delivery_offer_revisions_offer_id_fkey FOREIGN KEY (offer_id) REFERENCES public.delivery_request_offers(id) ON DELETE RESTRICT;


--
-- Name: delivery_offer_suggestions delivery_offer_suggestions_created_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_suggestions
    ADD CONSTRAINT delivery_offer_suggestions_created_by_user_id_fkey FOREIGN KEY (created_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: delivery_offer_suggestions delivery_offer_suggestions_offer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_suggestions
    ADD CONSTRAINT delivery_offer_suggestions_offer_id_fkey FOREIGN KEY (offer_id) REFERENCES public.delivery_request_offers(id) ON DELETE RESTRICT;


--
-- Name: delivery_offer_suggestions delivery_offer_suggestions_original_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_suggestions
    ADD CONSTRAINT delivery_offer_suggestions_original_item_id_fkey FOREIGN KEY (original_item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: delivery_offer_suggestions delivery_offer_suggestions_replacement_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_suggestions
    ADD CONSTRAINT delivery_offer_suggestions_replacement_item_id_fkey FOREIGN KEY (replacement_item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: delivery_offer_suggestions delivery_offer_suggestions_request_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_suggestions
    ADD CONSTRAINT delivery_offer_suggestions_request_line_id_fkey FOREIGN KEY (request_line_id) REFERENCES public.delivery_request_lines(id) ON DELETE RESTRICT;


--
-- Name: delivery_offer_suggestions delivery_offer_suggestions_revision_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_suggestions
    ADD CONSTRAINT delivery_offer_suggestions_revision_id_fkey FOREIGN KEY (revision_id) REFERENCES public.delivery_offer_revisions(id) ON DELETE RESTRICT;


--
-- Name: delivery_replacement_allocation_links delivery_replacement_allocation_links_mapping_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_allocation_links
    ADD CONSTRAINT delivery_replacement_allocation_links_mapping_id_fkey FOREIGN KEY (mapping_id) REFERENCES public.legacy_0102_delivery_replacement_mappings(id) ON DELETE RESTRICT;


--
-- Name: delivery_replacement_allocation_links delivery_replacement_allocation_links_offer_allocation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_allocation_links
    ADD CONSTRAINT delivery_replacement_allocation_links_offer_allocation_id_fkey FOREIGN KEY (offer_allocation_id) REFERENCES public.delivery_request_offer_allocation_lines(id) ON DELETE RESTRICT;


--
-- Name: delivery_replacement_groups delivery_replacement_groups_confirmed_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_groups
    ADD CONSTRAINT delivery_replacement_groups_confirmed_by_user_id_fkey FOREIGN KEY (confirmed_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: legacy_0102_delivery_replacement_groups delivery_replacement_groups_delivery_request_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.legacy_0102_delivery_replacement_groups
    ADD CONSTRAINT delivery_replacement_groups_delivery_request_id_fkey FOREIGN KEY (delivery_request_id) REFERENCES public.delivery_requests(id) ON DELETE RESTRICT;


--
-- Name: legacy_0102_delivery_replacement_groups delivery_replacement_groups_offer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.legacy_0102_delivery_replacement_groups
    ADD CONSTRAINT delivery_replacement_groups_offer_id_fkey FOREIGN KEY (offer_id) REFERENCES public.delivery_request_offers(id) ON DELETE RESTRICT;


--
-- Name: delivery_replacement_groups delivery_replacement_groups_offer_id_fkey1; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_groups
    ADD CONSTRAINT delivery_replacement_groups_offer_id_fkey1 FOREIGN KEY (offer_id) REFERENCES public.delivery_request_offers(id) ON DELETE RESTRICT;


--
-- Name: delivery_replacement_groups delivery_replacement_groups_operations_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_groups
    ADD CONSTRAINT delivery_replacement_groups_operations_order_id_fkey FOREIGN KEY (operations_order_id) REFERENCES public.operations_orders(id) ON DELETE RESTRICT;


--
-- Name: delivery_replacement_items delivery_replacement_items_group_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_items
    ADD CONSTRAINT delivery_replacement_items_group_id_fkey FOREIGN KEY (group_id) REFERENCES public.delivery_replacement_groups(id) ON DELETE RESTRICT;


--
-- Name: delivery_replacement_items delivery_replacement_items_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_items
    ADD CONSTRAINT delivery_replacement_items_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: legacy_0102_delivery_replacement_mappings delivery_replacement_mappings_delivery_request_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.legacy_0102_delivery_replacement_mappings
    ADD CONSTRAINT delivery_replacement_mappings_delivery_request_line_id_fkey FOREIGN KEY (delivery_request_line_id) REFERENCES public.delivery_request_lines(id) ON DELETE RESTRICT;


--
-- Name: legacy_0102_delivery_replacement_mappings delivery_replacement_mappings_offer_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.legacy_0102_delivery_replacement_mappings
    ADD CONSTRAINT delivery_replacement_mappings_offer_line_id_fkey FOREIGN KEY (offer_line_id) REFERENCES public.delivery_request_offer_lines(id) ON DELETE RESTRICT;


--
-- Name: legacy_0102_delivery_replacement_mappings delivery_replacement_mappings_operations_entry_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.legacy_0102_delivery_replacement_mappings
    ADD CONSTRAINT delivery_replacement_mappings_operations_entry_id_fkey FOREIGN KEY (operations_entry_id) REFERENCES public.operations_order_lines(id) ON DELETE RESTRICT;


--
-- Name: delivery_replacement_mappings delivery_replacement_mappings_original_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_mappings
    ADD CONSTRAINT delivery_replacement_mappings_original_id_fkey FOREIGN KEY (original_id) REFERENCES public.delivery_replacement_originals(id) ON DELETE RESTRICT;


--
-- Name: delivery_replacement_mappings delivery_replacement_mappings_replacement_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_mappings
    ADD CONSTRAINT delivery_replacement_mappings_replacement_id_fkey FOREIGN KEY (replacement_id) REFERENCES public.delivery_replacement_items(id) ON DELETE RESTRICT;


--
-- Name: legacy_0102_delivery_replacement_mappings delivery_replacement_mappings_replacement_row_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.legacy_0102_delivery_replacement_mappings
    ADD CONSTRAINT delivery_replacement_mappings_replacement_row_id_fkey FOREIGN KEY (replacement_row_id) REFERENCES public.delivery_replacement_rows(id) ON DELETE RESTRICT;


--
-- Name: delivery_replacement_originals delivery_replacement_originals_group_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_originals
    ADD CONSTRAINT delivery_replacement_originals_group_id_fkey FOREIGN KEY (group_id) REFERENCES public.delivery_replacement_groups(id) ON DELETE RESTRICT;


--
-- Name: delivery_replacement_originals delivery_replacement_originals_request_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_originals
    ADD CONSTRAINT delivery_replacement_originals_request_line_id_fkey FOREIGN KEY (request_line_id) REFERENCES public.delivery_request_lines(id) ON DELETE RESTRICT;


--
-- Name: delivery_replacement_rows delivery_replacement_rows_group_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_rows
    ADD CONSTRAINT delivery_replacement_rows_group_id_fkey FOREIGN KEY (group_id) REFERENCES public.legacy_0102_delivery_replacement_groups(id) ON DELETE RESTRICT;


--
-- Name: delivery_replacement_rows delivery_replacement_rows_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_rows
    ADD CONSTRAINT delivery_replacement_rows_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_approval_events delivery_request_approval_events_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_approval_events
    ADD CONSTRAINT delivery_request_approval_events_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_approval_events delivery_request_approval_events_approval_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_approval_events
    ADD CONSTRAINT delivery_request_approval_events_approval_id_fkey FOREIGN KEY (approval_id) REFERENCES public.delivery_request_approvals(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_approval_events delivery_request_approval_events_audit_event_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_approval_events
    ADD CONSTRAINT delivery_request_approval_events_audit_event_id_fkey FOREIGN KEY (audit_event_id) REFERENCES public.audit_events(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_approvals delivery_request_approvals_delivery_request_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_approvals
    ADD CONSTRAINT delivery_request_approvals_delivery_request_id_fkey FOREIGN KEY (delivery_request_id) REFERENCES public.delivery_requests(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_approvals delivery_request_approvals_reviewed_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_approvals
    ADD CONSTRAINT delivery_request_approvals_reviewed_by_user_id_fkey FOREIGN KEY (reviewed_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_approvals delivery_request_approvals_submitted_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_approvals
    ADD CONSTRAINT delivery_request_approvals_submitted_by_user_id_fkey FOREIGN KEY (submitted_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_lines delivery_request_lines_delivery_request_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_lines
    ADD CONSTRAINT delivery_request_lines_delivery_request_id_fkey FOREIGN KEY (delivery_request_id) REFERENCES public.delivery_requests(id) ON DELETE CASCADE;


--
-- Name: delivery_request_lines delivery_request_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_lines
    ADD CONSTRAINT delivery_request_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_lines delivery_request_lines_source_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_lines
    ADD CONSTRAINT delivery_request_lines_source_order_line_id_fkey FOREIGN KEY (source_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_offer_allocation_lines delivery_request_offer_allocation__inventory_allocation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offer_allocation_lines
    ADD CONSTRAINT delivery_request_offer_allocation__inventory_allocation_id_fkey FOREIGN KEY (inventory_allocation_id) REFERENCES public.inventory_receipt_locations(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_offer_allocation_lines delivery_request_offer_allocation_lin_inventory_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offer_allocation_lines
    ADD CONSTRAINT delivery_request_offer_allocation_lin_inventory_receipt_id_fkey FOREIGN KEY (inventory_receipt_id) REFERENCES public.inventory_receipts(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_offer_allocation_lines delivery_request_offer_allocation_lines_location_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offer_allocation_lines
    ADD CONSTRAINT delivery_request_offer_allocation_lines_location_id_fkey FOREIGN KEY (location_id) REFERENCES public.locations(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_offer_allocation_lines delivery_request_offer_allocation_lines_offer_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offer_allocation_lines
    ADD CONSTRAINT delivery_request_offer_allocation_lines_offer_line_id_fkey FOREIGN KEY (offer_line_id) REFERENCES public.delivery_request_offer_lines(id) ON DELETE CASCADE;


--
-- Name: delivery_request_offer_lines delivery_request_offer_lines_actual_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offer_lines
    ADD CONSTRAINT delivery_request_offer_lines_actual_item_id_fkey FOREIGN KEY (actual_item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_offer_lines delivery_request_offer_lines_delivery_request_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offer_lines
    ADD CONSTRAINT delivery_request_offer_lines_delivery_request_line_id_fkey FOREIGN KEY (delivery_request_line_id) REFERENCES public.delivery_request_lines(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_offer_lines delivery_request_offer_lines_offer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offer_lines
    ADD CONSTRAINT delivery_request_offer_lines_offer_id_fkey FOREIGN KEY (offer_id) REFERENCES public.delivery_request_offers(id) ON DELETE CASCADE;


--
-- Name: delivery_request_offers delivery_request_offers_created_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offers
    ADD CONSTRAINT delivery_request_offers_created_by_user_id_fkey FOREIGN KEY (created_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: delivery_request_offers delivery_request_offers_delivery_request_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offers
    ADD CONSTRAINT delivery_request_offers_delivery_request_id_fkey FOREIGN KEY (delivery_request_id) REFERENCES public.delivery_requests(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_offers delivery_request_offers_responded_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offers
    ADD CONSTRAINT delivery_request_offers_responded_by_user_id_fkey FOREIGN KEY (responded_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: delivery_request_offers delivery_request_offers_supersedes_offer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offers
    ADD CONSTRAINT delivery_request_offers_supersedes_offer_id_fkey FOREIGN KEY (supersedes_offer_id) REFERENCES public.delivery_request_offers(id) ON DELETE RESTRICT;


--
-- Name: delivery_requests delivery_requests_assigned_warehouse_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_requests
    ADD CONSTRAINT delivery_requests_assigned_warehouse_user_id_fkey FOREIGN KEY (assigned_warehouse_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: delivery_requests delivery_requests_requested_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_requests
    ADD CONSTRAINT delivery_requests_requested_by_user_id_fkey FOREIGN KEY (requested_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: delivery_requests delivery_requests_source_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_requests
    ADD CONSTRAINT delivery_requests_source_order_id_fkey FOREIGN KEY (source_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: erp_email_attachments erp_email_attachments_message_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_attachments
    ADD CONSTRAINT erp_email_attachments_message_id_fkey FOREIGN KEY (message_id) REFERENCES public.erp_email_messages(id) ON DELETE CASCADE;


--
-- Name: erp_email_messages erp_email_messages_initiated_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_messages
    ADD CONSTRAINT erp_email_messages_initiated_by_user_id_fkey FOREIGN KEY (initiated_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: erp_email_messages erp_email_messages_notification_delivery_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_messages
    ADD CONSTRAINT erp_email_messages_notification_delivery_id_fkey FOREIGN KEY (notification_delivery_id) REFERENCES public.notification_email_deliveries(id) ON DELETE RESTRICT;


--
-- Name: erp_email_messages erp_email_messages_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_messages
    ADD CONSTRAINT erp_email_messages_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: erp_email_messages erp_email_messages_sender_config_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_messages
    ADD CONSTRAINT erp_email_messages_sender_config_id_fkey FOREIGN KEY (sender_config_id) REFERENCES public.erp_email_sender(id) ON DELETE RESTRICT;


--
-- Name: erp_email_recipients erp_email_recipients_message_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_recipients
    ADD CONSTRAINT erp_email_recipients_message_id_fkey FOREIGN KEY (message_id) REFERENCES public.erp_email_messages(id) ON DELETE CASCADE;


--
-- Name: erp_email_sender erp_email_sender_updated_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_sender
    ADD CONSTRAINT erp_email_sender_updated_by_user_id_fkey FOREIGN KEY (updated_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: erp_email_submissions erp_email_submissions_message_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_submissions
    ADD CONSTRAINT erp_email_submissions_message_id_fkey FOREIGN KEY (message_id) REFERENCES public.erp_email_messages(id) ON DELETE RESTRICT;


--
-- Name: erp_email_submissions erp_email_submissions_sender_config_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.erp_email_submissions
    ADD CONSTRAINT erp_email_submissions_sender_config_id_fkey FOREIGN KEY (sender_config_id) REFERENCES public.erp_email_sender(id) ON DELETE RESTRICT;


--
-- Name: factory_dispatch_line_batches factory_dispatch_line_batches_dispatch_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_dispatch_line_batches
    ADD CONSTRAINT factory_dispatch_line_batches_dispatch_line_id_fkey FOREIGN KEY (dispatch_line_id) REFERENCES public.purchase_order_dispatch_lines(id) ON DELETE RESTRICT;


--
-- Name: factory_dispatch_line_batches factory_dispatch_line_batches_ready_dispatch_allocation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_dispatch_line_batches
    ADD CONSTRAINT factory_dispatch_line_batches_ready_dispatch_allocation_id_fkey FOREIGN KEY (ready_dispatch_allocation_id) REFERENCES public.ready_dispatch_allocations(id) ON DELETE RESTRICT;


--
-- Name: factory_dispatch_submissions factory_dispatch_submissions_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_dispatch_submissions
    ADD CONSTRAINT factory_dispatch_submissions_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: factory_dispatch_submissions factory_dispatch_submissions_dispatch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_dispatch_submissions
    ADD CONSTRAINT factory_dispatch_submissions_dispatch_id_fkey FOREIGN KEY (dispatch_id) REFERENCES public.purchase_order_dispatches(id) ON DELETE RESTRICT;


--
-- Name: factory_dispatch_submissions factory_dispatch_submissions_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_dispatch_submissions
    ADD CONSTRAINT factory_dispatch_submissions_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: factory_internal_sends factory_internal_sends_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_internal_sends
    ADD CONSTRAINT factory_internal_sends_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: factory_internal_sends factory_internal_sends_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_internal_sends
    ADD CONSTRAINT factory_internal_sends_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: factory_order_actions factory_order_actions_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_order_actions
    ADD CONSTRAINT factory_order_actions_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: factory_order_actions factory_order_actions_factory_order_request_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_order_actions
    ADD CONSTRAINT factory_order_actions_factory_order_request_id_fkey FOREIGN KEY (factory_order_request_id) REFERENCES public.factory_order_requests(id) ON DELETE RESTRICT;


--
-- Name: factory_order_requests factory_order_requests_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_order_requests
    ADD CONSTRAINT factory_order_requests_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: factory_order_requests factory_order_requests_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_order_requests
    ADD CONSTRAINT factory_order_requests_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: factory_purchase_order_documents factory_purchase_order_documents_generated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_purchase_order_documents
    ADD CONSTRAINT factory_purchase_order_documents_generated_by_fkey FOREIGN KEY (generated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: factory_purchase_order_documents factory_purchase_order_documents_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_purchase_order_documents
    ADD CONSTRAINT factory_purchase_order_documents_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: factory_quantity_decisions factory_quantity_decisions_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_quantity_decisions
    ADD CONSTRAINT factory_quantity_decisions_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: factory_quantity_decisions factory_quantity_decisions_confirmation_event_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_quantity_decisions
    ADD CONSTRAINT factory_quantity_decisions_confirmation_event_id_fkey FOREIGN KEY (confirmation_event_id) REFERENCES public.supplier_confirmation_events(id) ON DELETE RESTRICT;


--
-- Name: factory_quantity_decisions factory_quantity_decisions_proposal_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_quantity_decisions
    ADD CONSTRAINT factory_quantity_decisions_proposal_id_fkey FOREIGN KEY (proposal_id) REFERENCES public.factory_quantity_proposals(id) ON DELETE RESTRICT;


--
-- Name: factory_quantity_proposals factory_quantity_proposals_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_quantity_proposals
    ADD CONSTRAINT factory_quantity_proposals_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: factory_quantity_proposals factory_quantity_proposals_submitted_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_quantity_proposals
    ADD CONSTRAINT factory_quantity_proposals_submitted_by_fkey FOREIGN KEY (submitted_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: factory_response_draft_lines factory_response_draft_lines_purchase_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_response_draft_lines
    ADD CONSTRAINT factory_response_draft_lines_purchase_order_line_id_fkey FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: factory_response_draft_lines factory_response_draft_lines_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_response_draft_lines
    ADD CONSTRAINT factory_response_draft_lines_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: factory_supplier_access factory_supplier_access_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_supplier_access
    ADD CONSTRAINT factory_supplier_access_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: factory_supplier_access factory_supplier_access_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_supplier_access
    ADD CONSTRAINT factory_supplier_access_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE RESTRICT;


--
-- Name: factory_supplier_access factory_supplier_access_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_supplier_access
    ADD CONSTRAINT factory_supplier_access_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: warehouse_holding_action_lines fk_0097_act_destination_allocation_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_holding_action_lines
    ADD CONSTRAINT fk_0097_act_destination_allocation_id FOREIGN KEY (destination_allocation_id) REFERENCES public.inventory_receipt_locations(id) ON DELETE RESTRICT;


--
-- Name: warehouse_holding_action_lines fk_0097_act_destination_location_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_holding_action_lines
    ADD CONSTRAINT fk_0097_act_destination_location_id FOREIGN KEY (destination_location_id) REFERENCES public.locations(id) ON DELETE RESTRICT;


--
-- Name: warehouse_holding_action_lines fk_0097_act_movement_activity_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_holding_action_lines
    ADD CONSTRAINT fk_0097_act_movement_activity_id FOREIGN KEY (movement_activity_id) REFERENCES public.stock_activities(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holding_positions fk_0097_pos_movement_activity_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_positions
    ADD CONSTRAINT fk_0097_pos_movement_activity_id FOREIGN KEY (movement_activity_id) REFERENCES public.stock_activities(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holding_positions fk_0097_pos_return_location_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_positions
    ADD CONSTRAINT fk_0097_pos_return_location_id FOREIGN KEY (return_location_id) REFERENCES public.locations(id) ON DELETE RESTRICT;


--
-- Name: delivery_replacement_groups fk_0104_drg_allocation_owner_request_line_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_replacement_groups
    ADD CONSTRAINT fk_0104_drg_allocation_owner_request_line_id FOREIGN KEY (allocation_owner_request_line_id) REFERENCES public.delivery_request_lines(id) ON DELETE RESTRICT;


--
-- Name: delivery_offer_revision_lines fk_0104_drl_fulfillment_owner_request_line_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_revision_lines
    ADD CONSTRAINT fk_0104_drl_fulfillment_owner_request_line_id FOREIGN KEY (fulfillment_owner_request_line_id) REFERENCES public.delivery_request_lines(id) ON DELETE RESTRICT;


--
-- Name: delivery_offer_revision_lines fk_0104_drl_replacement_group_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_offer_revision_lines
    ADD CONSTRAINT fk_0104_drl_replacement_group_id FOREIGN KEY (replacement_group_id) REFERENCES public.delivery_replacement_groups(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_offer_lines fk_0104_drol_fulfillment_owner_line_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offer_lines
    ADD CONSTRAINT fk_0104_drol_fulfillment_owner_line_id FOREIGN KEY (fulfillment_owner_line_id) REFERENCES public.delivery_request_offer_lines(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_offer_lines fk_0104_drol_replacement_group_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_offer_lines
    ADD CONSTRAINT fk_0104_drol_replacement_group_id FOREIGN KEY (replacement_group_id) REFERENCES public.delivery_replacement_groups(id) ON DELETE RESTRICT;


--
-- Name: operations_bookings fk_0104_ob_fulfillment_owner_booking_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_bookings
    ADD CONSTRAINT fk_0104_ob_fulfillment_owner_booking_id FOREIGN KEY (fulfillment_owner_booking_id) REFERENCES public.operations_bookings(id) ON DELETE RESTRICT;


--
-- Name: operations_bookings fk_0104_ob_replacement_group_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_bookings
    ADD CONSTRAINT fk_0104_ob_replacement_group_id FOREIGN KEY (replacement_group_id) REFERENCES public.delivery_replacement_groups(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_replacement_original_lines fk_0104_tro_operations_booking_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_replacement_original_lines
    ADD CONSTRAINT fk_0104_tro_operations_booking_id FOREIGN KEY (operations_booking_id) REFERENCES public.operations_bookings(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_replacement_original_lines fk_0104_tro_operations_order_line_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_replacement_original_lines
    ADD CONSTRAINT fk_0104_tro_operations_order_line_id FOREIGN KEY (operations_order_line_id) REFERENCES public.operations_order_lines(id) ON DELETE RESTRICT;


--
-- Name: inbound_receipt_lines fk_119_inbound_receipt_lines_purchase_order_line_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipt_lines
    ADD CONSTRAINT fk_119_inbound_receipt_lines_purchase_order_line_id FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: inventory_receipts fk_119_inventory_receipts_purchase_order_line_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_receipts
    ADD CONSTRAINT fk_119_inventory_receipts_purchase_order_line_id FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_email_attempts fk_119_purchase_order_email_attempts_confirmed_by; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_email_attempts
    ADD CONSTRAINT fk_119_purchase_order_email_attempts_confirmed_by FOREIGN KEY (confirmed_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: warehouse_receipts fk_119_warehouse_receipts_purchase_order_line_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_receipts
    ADD CONSTRAINT fk_119_warehouse_receipts_purchase_order_line_id FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: warehouse_receipts fk_121_receipt_dispatch_line; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_receipts
    ADD CONSTRAINT fk_121_receipt_dispatch_line FOREIGN KEY (dispatch_line_id) REFERENCES public.purchase_order_dispatch_lines(id) ON DELETE RESTRICT;


--
-- Name: delivery_requests fk_delivery_requests_cancelled_by_user; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_requests
    ADD CONSTRAINT fk_delivery_requests_cancelled_by_user FOREIGN KEY (cancelled_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: delivery_requests fk_delivery_requests_celiac_area; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_requests
    ADD CONSTRAINT fk_delivery_requests_celiac_area FOREIGN KEY (celiac_area_id) REFERENCES public.sales_areas(id) ON DELETE RESTRICT;


--
-- Name: delivery_requests fk_delivery_requests_operations_order_id_operations_orders; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_requests
    ADD CONSTRAINT fk_delivery_requests_operations_order_id_operations_orders FOREIGN KEY (operations_order_id) REFERENCES public.operations_orders(id) ON DELETE RESTRICT;


--
-- Name: delivery_request_lines fk_drq_lines_ops_entry_ops_lines; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.delivery_request_lines
    ADD CONSTRAINT fk_drq_lines_ops_entry_ops_lines FOREIGN KEY (operations_entry_id) REFERENCES public.operations_order_lines(id) ON DELETE RESTRICT;


--
-- Name: factory_purchase_order_documents fk_factory_document_request_po; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_purchase_order_documents
    ADD CONSTRAINT fk_factory_document_request_po FOREIGN KEY (request_id, purchase_order_id) REFERENCES public.factory_order_requests(id, purchase_order_id) ON DELETE RESTRICT;


--
-- Name: factory_quantity_proposal_lines fk_factory_quantity_line_canonical_po; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_quantity_proposal_lines
    ADD CONSTRAINT fk_factory_quantity_line_canonical_po FOREIGN KEY (purchase_order_line_id, purchase_order_id) REFERENCES public.purchase_order_lines(id, purchase_order_id) ON DELETE RESTRICT;


--
-- Name: factory_quantity_proposal_lines fk_factory_quantity_line_proposal_po; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_quantity_proposal_lines
    ADD CONSTRAINT fk_factory_quantity_line_proposal_po FOREIGN KEY (proposal_id, purchase_order_id) REFERENCES public.factory_quantity_proposals(id, purchase_order_id) ON DELETE RESTRICT;


--
-- Name: factory_quantity_proposals fk_factory_quantity_proposal_request_po; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_quantity_proposals
    ADD CONSTRAINT fk_factory_quantity_proposal_request_po FOREIGN KEY (factory_order_request_id, purchase_order_id) REFERENCES public.factory_order_requests(id, purchase_order_id) ON DELETE RESTRICT;


--
-- Name: factory_internal_sends fk_factory_send_document_po; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.factory_internal_sends
    ADD CONSTRAINT fk_factory_send_document_po FOREIGN KEY (document_id, purchase_order_id) REFERENCES public.factory_purchase_order_documents(id, purchase_order_id) ON DELETE RESTRICT;


--
-- Name: inbound_receipt_lines fk_inbound_receipt_lines_warehouse_receipt; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipt_lines
    ADD CONSTRAINT fk_inbound_receipt_lines_warehouse_receipt FOREIGN KEY (warehouse_receipt_id) REFERENCES public.warehouse_receipts(id) ON DELETE SET NULL;


--
-- Name: inventory_receipts fk_inventory_receipts_dispatch; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_receipts
    ADD CONSTRAINT fk_inventory_receipts_dispatch FOREIGN KEY (dispatch_id) REFERENCES public.purchase_order_dispatches(id) ON DELETE SET NULL;


--
-- Name: inventory_receipts fk_inventory_receipts_purchase_order; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_receipts
    ADD CONSTRAINT fk_inventory_receipts_purchase_order FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE SET NULL;


--
-- Name: inventory_receipts fk_inventory_receipts_shipment; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_receipts
    ADD CONSTRAINT fk_inventory_receipts_shipment FOREIGN KEY (shipment_id) REFERENCES public.shipments(id) ON DELETE SET NULL;


--
-- Name: inventory_receipts fk_inventory_receipts_warehouse_receipt; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_receipts
    ADD CONSTRAINT fk_inventory_receipts_warehouse_receipt FOREIGN KEY (warehouse_receipt_id) REFERENCES public.warehouse_receipts(id) ON DELETE SET NULL;


--
-- Name: items fk_items_item_type_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.items
    ADD CONSTRAINT fk_items_item_type_id FOREIGN KEY (item_type_id) REFERENCES public.item_types(id) ON DELETE RESTRICT;


--
-- Name: items fk_items_supplier_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.items
    ADD CONSTRAINT fk_items_supplier_id FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE RESTRICT;


--
-- Name: locations fk_locations_warehouse_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locations
    ADD CONSTRAINT fk_locations_warehouse_id FOREIGN KEY (warehouse_id) REFERENCES public.warehouses(id) ON DELETE RESTRICT;


--
-- Name: operations_bookings fk_operations_bookings_header; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_bookings
    ADD CONSTRAINT fk_operations_bookings_header FOREIGN KEY (booking_header_id) REFERENCES public.operations_booking_headers(id) ON DELETE RESTRICT;


--
-- Name: operations_bookings fk_operations_bookings_replacement_item; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_bookings
    ADD CONSTRAINT fk_operations_bookings_replacement_item FOREIGN KEY (replacement_item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: operations_bookings fk_operations_bookings_source_delivery_request_line; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_bookings
    ADD CONSTRAINT fk_operations_bookings_source_delivery_request_line FOREIGN KEY (source_delivery_request_line_id) REFERENCES public.delivery_request_lines(id) ON DELETE RESTRICT;


--
-- Name: operations_order_lines fk_operations_lines_item_id_items; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_order_lines
    ADD CONSTRAINT fk_operations_lines_item_id_items FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: operations_order_lines fk_operations_lines_po_type; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_order_lines
    ADD CONSTRAINT fk_operations_lines_po_type FOREIGN KEY (po_type_id) REFERENCES public.po_types(id) ON DELETE RESTRICT;


--
-- Name: operations_order_lines fk_operations_lines_removed_by_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_order_lines
    ADD CONSTRAINT fk_operations_lines_removed_by_users FOREIGN KEY (removed_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: operations_order_lines fk_operations_lines_salesman_user; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_order_lines
    ADD CONSTRAINT fk_operations_lines_salesman_user FOREIGN KEY (salesman_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: operations_order_lines fk_operations_lines_supervisor_user; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_order_lines
    ADD CONSTRAINT fk_operations_lines_supervisor_user FOREIGN KEY (supervisor_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: operations_order_lines fk_operations_order_lines_area_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_order_lines
    ADD CONSTRAINT fk_operations_order_lines_area_id FOREIGN KEY (area_id) REFERENCES public.sales_areas(id) ON DELETE RESTRICT;


--
-- Name: operations_booking_headers fk_ops_booking_headers_source_delivery_request; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_booking_headers
    ADD CONSTRAINT fk_ops_booking_headers_source_delivery_request FOREIGN KEY (source_delivery_request_id) REFERENCES public.delivery_requests(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_import_batches fk_ops_import_dismissed_by; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_batches
    ADD CONSTRAINT fk_ops_import_dismissed_by FOREIGN KEY (dismissed_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_import_batches fk_ops_import_job_actor; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_batches
    ADD CONSTRAINT fk_ops_import_job_actor FOREIGN KEY (job_actor_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_import_rows fk_ops_import_stage_order; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_rows
    ADD CONSTRAINT fk_ops_import_stage_order FOREIGN KEY (operations_order_id) REFERENCES public.operations_orders(id) ON DELETE RESTRICT;


--
-- Name: operations_sales_transfers fk_ops_sales_transfer_actor; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_sales_transfers
    ADD CONSTRAINT fk_ops_sales_transfer_actor FOREIGN KEY (requested_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: operations_sales_transfers fk_ops_sales_transfer_entry; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_sales_transfers
    ADD CONSTRAINT fk_ops_sales_transfer_entry FOREIGN KEY (operations_entry_id) REFERENCES public.operations_order_lines(id) ON DELETE RESTRICT;


--
-- Name: operations_sales_transfers fk_ops_sales_transfer_from_user; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_sales_transfers
    ADD CONSTRAINT fk_ops_sales_transfer_from_user FOREIGN KEY (from_salesman_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: operations_sales_transfers fk_ops_sales_transfer_to_user; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_sales_transfers
    ADD CONSTRAINT fk_ops_sales_transfer_to_user FOREIGN KEY (to_salesman_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_cancellation_actions fk_po_cancellation_actions_line_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_actions
    ADD CONSTRAINT fk_po_cancellation_actions_line_id FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_cancellation_requests fk_po_cancellation_requests_line_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_requests
    ADD CONSTRAINT fk_po_cancellation_requests_line_id FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_corrections fk_po_correction_factory_request_po; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_corrections
    ADD CONSTRAINT fk_po_correction_factory_request_po FOREIGN KEY (factory_order_request_id, purchase_order_id) REFERENCES public.factory_order_requests(id, purchase_order_id) ON DELETE RESTRICT;


--
-- Name: purchase_order_correction_lines fk_po_correction_line_canonical_po; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_correction_lines
    ADD CONSTRAINT fk_po_correction_line_canonical_po FOREIGN KEY (purchase_order_line_id, purchase_order_id) REFERENCES public.purchase_order_lines(id, purchase_order_id) ON DELETE RESTRICT;


--
-- Name: purchase_order_correction_lines fk_po_correction_line_parent_po; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_correction_lines
    ADD CONSTRAINT fk_po_correction_line_parent_po FOREIGN KEY (correction_id, purchase_order_id) REFERENCES public.purchase_order_corrections(id, purchase_order_id) ON DELETE RESTRICT;


--
-- Name: purchase_order_dispatch_lines fk_po_dispatch_lines_purchase_order; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_dispatch_lines
    ADD CONSTRAINT fk_po_dispatch_lines_purchase_order FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_email_attempts fk_po_email_attempt_erp_message; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_email_attempts
    ADD CONSTRAINT fk_po_email_attempt_erp_message FOREIGN KEY (erp_email_message_id) REFERENCES public.erp_email_messages(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_dispatches fk_purchase_order_dispatches_voided_by_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_dispatches
    ADD CONSTRAINT fk_purchase_order_dispatches_voided_by_users FOREIGN KEY (voided_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: purchase_orders fk_purchase_orders_supplier_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_orders
    ADD CONSTRAINT fk_purchase_orders_supplier_id FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE RESTRICT;


--
-- Name: shipment_line_batches fk_shipment_batch_ready_allocation; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_line_batches
    ADD CONSTRAINT fk_shipment_batch_ready_allocation FOREIGN KEY (ready_dispatch_allocation_id) REFERENCES public.ready_dispatch_allocations(id) ON DELETE RESTRICT;


--
-- Name: shipment_lines fk_shipment_lines_purchase_order; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_lines
    ADD CONSTRAINT fk_shipment_lines_purchase_order FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: shipments fk_shipments_voided_by_users; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipments
    ADD CONSTRAINT fk_shipments_voided_by_users FOREIGN KEY (voided_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: stock_activities fk_stock_0097_from_inventory_allocation_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_activities
    ADD CONSTRAINT fk_stock_0097_from_inventory_allocation_id FOREIGN KEY (from_inventory_allocation_id) REFERENCES public.inventory_receipt_locations(id) ON DELETE RESTRICT;


--
-- Name: stock_activities fk_stock_0097_to_inventory_allocation_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_activities
    ADD CONSTRAINT fk_stock_0097_to_inventory_allocation_id FOREIGN KEY (to_inventory_allocation_id) REFERENCES public.inventory_receipt_locations(id) ON DELETE RESTRICT;


--
-- Name: stock_activities fk_stock_activities_dispatch; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_activities
    ADD CONSTRAINT fk_stock_activities_dispatch FOREIGN KEY (dispatch_id) REFERENCES public.purchase_order_dispatches(id) ON DELETE SET NULL;


--
-- Name: stock_activities fk_stock_activities_from_location; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_activities
    ADD CONSTRAINT fk_stock_activities_from_location FOREIGN KEY (from_location_id) REFERENCES public.locations(id) ON DELETE SET NULL;


--
-- Name: stock_activities fk_stock_activities_item; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_activities
    ADD CONSTRAINT fk_stock_activities_item FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: stock_activities fk_stock_activities_purchase_order; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_activities
    ADD CONSTRAINT fk_stock_activities_purchase_order FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE SET NULL;


--
-- Name: stock_activities fk_stock_activities_shipment; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_activities
    ADD CONSTRAINT fk_stock_activities_shipment FOREIGN KEY (shipment_id) REFERENCES public.shipments(id) ON DELETE SET NULL;


--
-- Name: stock_activities fk_stock_activities_to_location; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_activities
    ADD CONSTRAINT fk_stock_activities_to_location FOREIGN KEY (to_location_id) REFERENCES public.locations(id) ON DELETE SET NULL;


--
-- Name: stock_activities fk_stock_activities_transfer_out; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_activities
    ADD CONSTRAINT fk_stock_activities_transfer_out FOREIGN KEY (transfer_out_id) REFERENCES public.transfer_outs(id) ON DELETE SET NULL;


--
-- Name: stock_activities fk_stock_activities_transfer_return; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_activities
    ADD CONSTRAINT fk_stock_activities_transfer_return FOREIGN KEY (transfer_return_id) REFERENCES public.transfer_out_returns(id) ON DELETE SET NULL;


--
-- Name: stock_activities fk_stock_activities_warehouse_receipt; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_activities
    ADD CONSTRAINT fk_stock_activities_warehouse_receipt FOREIGN KEY (warehouse_receipt_id) REFERENCES public.warehouse_receipts(id) ON DELETE SET NULL;


--
-- Name: transfer_out_lines fk_transfer_out_lines_batch_line_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_lines
    ADD CONSTRAINT fk_transfer_out_lines_batch_line_id FOREIGN KEY (batch_line_id) REFERENCES public.transfer_out_batch_lines(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_lines fk_transfer_out_lines_replacement_pair; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_lines
    ADD CONSTRAINT fk_transfer_out_lines_replacement_pair FOREIGN KEY (replacement_pair_id) REFERENCES public.transfer_out_replacement_original_lines(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_replacement_original_lines fk_tro_replacement_original_replacement_item; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_replacement_original_lines
    ADD CONSTRAINT fk_tro_replacement_original_replacement_item FOREIGN KEY (replacement_item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: users fk_users_blocked_by; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_blocked_by FOREIGN KEY (blocked_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: users fk_users_removed_by; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_removed_by FOREIGN KEY (removed_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: warehouse_damage_reports fk_warehouse_damage_reports_inbound_line; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_damage_reports
    ADD CONSTRAINT fk_warehouse_damage_reports_inbound_line FOREIGN KEY (inbound_receipt_line_id) REFERENCES public.inbound_receipt_lines(id) ON DELETE SET NULL;


--
-- Name: warehouse_layout_objects fk_warehouse_layout_objects_location_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_layout_objects
    ADD CONSTRAINT fk_warehouse_layout_objects_location_id FOREIGN KEY (location_id) REFERENCES public.locations(id) ON DELETE RESTRICT;


--
-- Name: warehouse_layouts fk_warehouse_layouts_warehouse_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_layouts
    ADD CONSTRAINT fk_warehouse_layouts_warehouse_id FOREIGN KEY (warehouse_id) REFERENCES public.warehouses(id) ON DELETE RESTRICT;


--
-- Name: warehouse_receipts fk_warehouse_receipts_shipment_line_batch; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_receipts
    ADD CONSTRAINT fk_warehouse_receipts_shipment_line_batch FOREIGN KEY (shipment_line_batch_id) REFERENCES public.shipment_line_batches(id) ON DELETE RESTRICT;


--
-- Name: warehouse_receipts fk_warehouse_receipts_shipment_line_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_receipts
    ADD CONSTRAINT fk_warehouse_receipts_shipment_line_id FOREIGN KEY (shipment_line_id) REFERENCES public.shipment_lines(id) ON DELETE RESTRICT;


--
-- Name: hospital_item_codes hospital_item_codes_created_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.hospital_item_codes
    ADD CONSTRAINT hospital_item_codes_created_by_user_id_fkey FOREIGN KEY (created_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: hospital_item_codes hospital_item_codes_hospital_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.hospital_item_codes
    ADD CONSTRAINT hospital_item_codes_hospital_id_fkey FOREIGN KEY (hospital_id) REFERENCES public.hospitals(id) ON DELETE RESTRICT;


--
-- Name: hospital_item_codes hospital_item_codes_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.hospital_item_codes
    ADD CONSTRAINT hospital_item_codes_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: hospital_item_codes hospital_item_codes_updated_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.hospital_item_codes
    ADD CONSTRAINT hospital_item_codes_updated_by_user_id_fkey FOREIGN KEY (updated_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: hospitals hospitals_created_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.hospitals
    ADD CONSTRAINT hospitals_created_by_user_id_fkey FOREIGN KEY (created_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: hospitals hospitals_updated_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.hospitals
    ADD CONSTRAINT hospitals_updated_by_user_id_fkey FOREIGN KEY (updated_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: inbound_receipt_batches inbound_receipt_batches_inbound_receipt_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipt_batches
    ADD CONSTRAINT inbound_receipt_batches_inbound_receipt_line_id_fkey FOREIGN KEY (inbound_receipt_line_id) REFERENCES public.inbound_receipt_lines(id) ON DELETE CASCADE;


--
-- Name: inbound_receipt_batches inbound_receipt_batches_inventory_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipt_batches
    ADD CONSTRAINT inbound_receipt_batches_inventory_receipt_id_fkey FOREIGN KEY (inventory_receipt_id) REFERENCES public.inventory_receipts(id) ON DELETE SET NULL;


--
-- Name: inbound_receipt_batches inbound_receipt_batches_warehouse_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipt_batches
    ADD CONSTRAINT inbound_receipt_batches_warehouse_receipt_id_fkey FOREIGN KEY (warehouse_receipt_id) REFERENCES public.warehouse_receipts(id) ON DELETE SET NULL;


--
-- Name: inbound_receipt_lines inbound_receipt_lines_inbound_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipt_lines
    ADD CONSTRAINT inbound_receipt_lines_inbound_receipt_id_fkey FOREIGN KEY (inbound_receipt_id) REFERENCES public.inbound_receipts(id) ON DELETE CASCADE;


--
-- Name: inbound_receipt_lines inbound_receipt_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipt_lines
    ADD CONSTRAINT inbound_receipt_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: inbound_receipt_lines inbound_receipt_lines_shipment_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipt_lines
    ADD CONSTRAINT inbound_receipt_lines_shipment_line_id_fkey FOREIGN KEY (shipment_line_id) REFERENCES public.shipment_lines(id) ON DELETE SET NULL;


--
-- Name: inbound_receipts inbound_receipts_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipts
    ADD CONSTRAINT inbound_receipts_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: inbound_receipts inbound_receipts_dispatch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipts
    ADD CONSTRAINT inbound_receipts_dispatch_id_fkey FOREIGN KEY (dispatch_id) REFERENCES public.purchase_order_dispatches(id) ON DELETE SET NULL;


--
-- Name: inbound_receipts inbound_receipts_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipts
    ADD CONSTRAINT inbound_receipts_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE SET NULL;


--
-- Name: inbound_receipts inbound_receipts_shipment_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inbound_receipts
    ADD CONSTRAINT inbound_receipts_shipment_id_fkey FOREIGN KEY (shipment_id) REFERENCES public.shipments(id) ON DELETE SET NULL;


--
-- Name: inventory_receipt_locations inventory_receipt_locations_location_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_receipt_locations
    ADD CONSTRAINT inventory_receipt_locations_location_id_fkey FOREIGN KEY (location_id) REFERENCES public.locations(id) ON DELETE RESTRICT;


--
-- Name: inventory_receipt_locations inventory_receipt_locations_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_receipt_locations
    ADD CONSTRAINT inventory_receipt_locations_receipt_id_fkey FOREIGN KEY (receipt_id) REFERENCES public.inventory_receipts(id) ON DELETE CASCADE;


--
-- Name: inventory_receipts inventory_receipts_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_receipts
    ADD CONSTRAINT inventory_receipts_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: inventory_receipts inventory_receipts_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_receipts
    ADD CONSTRAINT inventory_receipts_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: inventory_receipts inventory_receipts_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_receipts
    ADD CONSTRAINT inventory_receipts_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: inventory_stock_removals inventory_stock_removals_inventory_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_stock_removals
    ADD CONSTRAINT inventory_stock_removals_inventory_receipt_id_fkey FOREIGN KEY (inventory_receipt_id) REFERENCES public.inventory_receipts(id) ON DELETE RESTRICT;


--
-- Name: inventory_stock_removals inventory_stock_removals_removed_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.inventory_stock_removals
    ADD CONSTRAINT inventory_stock_removals_removed_by_fkey FOREIGN KEY (removed_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: invoice_lines invoice_lines_invoice_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invoice_lines
    ADD CONSTRAINT invoice_lines_invoice_id_fkey FOREIGN KEY (invoice_id) REFERENCES public.invoices(id) ON DELETE CASCADE;


--
-- Name: invoice_lines invoice_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invoice_lines
    ADD CONSTRAINT invoice_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: invoice_lines invoice_lines_operations_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invoice_lines
    ADD CONSTRAINT invoice_lines_operations_order_id_fkey FOREIGN KEY (operations_order_id) REFERENCES public.operations_orders(id) ON DELETE RESTRICT;


--
-- Name: invoice_lines invoice_lines_operations_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invoice_lines
    ADD CONSTRAINT invoice_lines_operations_order_line_id_fkey FOREIGN KEY (operations_order_line_id) REFERENCES public.operations_order_lines(id) ON DELETE RESTRICT;


--
-- Name: invoice_lines invoice_lines_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invoice_lines
    ADD CONSTRAINT invoice_lines_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: invoice_lines invoice_lines_purchase_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invoice_lines
    ADD CONSTRAINT invoice_lines_purchase_order_line_id_fkey FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: invoice_lines invoice_lines_sales_rep_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invoice_lines
    ADD CONSTRAINT invoice_lines_sales_rep_user_id_fkey FOREIGN KEY (sales_rep_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: invoices invoices_cancelled_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invoices
    ADD CONSTRAINT invoices_cancelled_by_user_id_fkey FOREIGN KEY (cancelled_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: invoices invoices_created_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invoices
    ADD CONSTRAINT invoices_created_by_user_id_fkey FOREIGN KEY (created_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: invoices invoices_updated_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.invoices
    ADD CONSTRAINT invoices_updated_by_user_id_fkey FOREIGN KEY (updated_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: item_types item_types_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.item_types
    ADD CONSTRAINT item_types_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: item_types item_types_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.item_types
    ADD CONSTRAINT item_types_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: items items_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.items
    ADD CONSTRAINT items_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: items items_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.items
    ADD CONSTRAINT items_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: local_factory_receipt_submissions local_factory_receipt_submissions_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.local_factory_receipt_submissions
    ADD CONSTRAINT local_factory_receipt_submissions_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: local_factory_receipt_submissions local_factory_receipt_submissions_inbound_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.local_factory_receipt_submissions
    ADD CONSTRAINT local_factory_receipt_submissions_inbound_receipt_id_fkey FOREIGN KEY (inbound_receipt_id) REFERENCES public.inbound_receipts(id) ON DELETE RESTRICT;


--
-- Name: local_factory_receipt_submissions local_factory_receipt_submissions_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.local_factory_receipt_submissions
    ADD CONSTRAINT local_factory_receipt_submissions_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: locations locations_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locations
    ADD CONSTRAINT locations_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: locations locations_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locations
    ADD CONSTRAINT locations_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: minimum_stock_import_rows minimum_stock_import_rows_import_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_import_rows
    ADD CONSTRAINT minimum_stock_import_rows_import_id_fkey FOREIGN KEY (import_id) REFERENCES public.minimum_stock_imports(id) ON DELETE RESTRICT;


--
-- Name: minimum_stock_import_rows minimum_stock_import_rows_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_import_rows
    ADD CONSTRAINT minimum_stock_import_rows_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: minimum_stock_imports minimum_stock_imports_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_imports
    ADD CONSTRAINT minimum_stock_imports_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: minimum_stock_levels minimum_stock_levels_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_levels
    ADD CONSTRAINT minimum_stock_levels_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: minimum_stock_levels minimum_stock_levels_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.minimum_stock_levels
    ADD CONSTRAINT minimum_stock_levels_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: navigation_main_module_overrides navigation_main_module_overrides_updated_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.navigation_main_module_overrides
    ADD CONSTRAINT navigation_main_module_overrides_updated_by_user_id_fkey FOREIGN KEY (updated_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: navigation_submodule_overrides navigation_submodule_overrides_updated_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.navigation_submodule_overrides
    ADD CONSTRAINT navigation_submodule_overrides_updated_by_user_id_fkey FOREIGN KEY (updated_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: notification_email_deliveries notification_email_deliveries_actor_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_email_deliveries
    ADD CONSTRAINT notification_email_deliveries_actor_user_id_fkey FOREIGN KEY (actor_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: notification_email_deliveries notification_email_deliveries_delivery_offer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_email_deliveries
    ADD CONSTRAINT notification_email_deliveries_delivery_offer_id_fkey FOREIGN KEY (delivery_offer_id) REFERENCES public.delivery_request_offers(id) ON DELETE RESTRICT;


--
-- Name: notification_email_deliveries notification_email_deliveries_delivery_request_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_email_deliveries
    ADD CONSTRAINT notification_email_deliveries_delivery_request_id_fkey FOREIGN KEY (delivery_request_id) REFERENCES public.delivery_requests(id) ON DELETE RESTRICT;


--
-- Name: notification_email_deliveries notification_email_deliveries_notification_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_email_deliveries
    ADD CONSTRAINT notification_email_deliveries_notification_id_fkey FOREIGN KEY (notification_id) REFERENCES public.notifications(id) ON DELETE CASCADE;


--
-- Name: notification_email_deliveries notification_email_deliveries_recipient_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_email_deliveries
    ADD CONSTRAINT notification_email_deliveries_recipient_user_id_fkey FOREIGN KEY (recipient_user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: notification_email_deliveries notification_email_deliveries_sales_order_request_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_email_deliveries
    ADD CONSTRAINT notification_email_deliveries_sales_order_request_id_fkey FOREIGN KEY (sales_order_request_id) REFERENCES public.sales_order_requests(id) ON DELETE RESTRICT;


--
-- Name: notification_email_deliveries notification_email_deliveries_sender_connection_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notification_email_deliveries
    ADD CONSTRAINT notification_email_deliveries_sender_connection_id_fkey FOREIGN KEY (sender_connection_id) REFERENCES public.user_email_connections(id) ON DELETE SET NULL;


--
-- Name: notifications notifications_delivery_offer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_delivery_offer_id_fkey FOREIGN KEY (delivery_offer_id) REFERENCES public.delivery_request_offers(id) ON DELETE RESTRICT;


--
-- Name: notifications notifications_recipient_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_recipient_user_id_fkey FOREIGN KEY (recipient_user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: notifications notifications_sales_order_request_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_sales_order_request_id_fkey FOREIGN KEY (sales_order_request_id) REFERENCES public.sales_order_requests(id) ON DELETE RESTRICT;


--
-- Name: notifications notifications_task_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_task_id_fkey FOREIGN KEY (task_id) REFERENCES public.tasks(id) ON DELETE CASCADE;


--
-- Name: notifications notifications_task_message_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.notifications
    ADD CONSTRAINT notifications_task_message_id_fkey FOREIGN KEY (task_message_id) REFERENCES public.task_messages(id) ON DELETE SET NULL;


--
-- Name: operations_batch_allocation_lines operations_batch_allocation_lines_allocation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_batch_allocation_lines
    ADD CONSTRAINT operations_batch_allocation_lines_allocation_id_fkey FOREIGN KEY (allocation_id) REFERENCES public.operations_batch_allocations(id) ON DELETE CASCADE;


--
-- Name: operations_batch_allocation_lines operations_batch_allocation_lines_inventory_allocation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_batch_allocation_lines
    ADD CONSTRAINT operations_batch_allocation_lines_inventory_allocation_id_fkey FOREIGN KEY (inventory_allocation_id) REFERENCES public.inventory_receipt_locations(id) ON DELETE RESTRICT;


--
-- Name: operations_batch_allocation_lines operations_batch_allocation_lines_inventory_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_batch_allocation_lines
    ADD CONSTRAINT operations_batch_allocation_lines_inventory_receipt_id_fkey FOREIGN KEY (inventory_receipt_id) REFERENCES public.inventory_receipts(id) ON DELETE RESTRICT;


--
-- Name: operations_batch_allocation_lines operations_batch_allocation_lines_location_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_batch_allocation_lines
    ADD CONSTRAINT operations_batch_allocation_lines_location_id_fkey FOREIGN KEY (location_id) REFERENCES public.locations(id) ON DELETE RESTRICT;


--
-- Name: operations_batch_allocations operations_batch_allocations_consumed_transfer_out_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_batch_allocations
    ADD CONSTRAINT operations_batch_allocations_consumed_transfer_out_id_fkey FOREIGN KEY (consumed_transfer_out_id) REFERENCES public.transfer_outs(id) ON DELETE RESTRICT;


--
-- Name: operations_batch_allocations operations_batch_allocations_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_batch_allocations
    ADD CONSTRAINT operations_batch_allocations_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: operations_batch_allocations operations_batch_allocations_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_batch_allocations
    ADD CONSTRAINT operations_batch_allocations_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: operations_batch_allocations operations_batch_allocations_operations_booking_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_batch_allocations
    ADD CONSTRAINT operations_batch_allocations_operations_booking_id_fkey FOREIGN KEY (operations_booking_id) REFERENCES public.operations_bookings(id) ON DELETE RESTRICT;


--
-- Name: operations_batch_allocations operations_batch_allocations_operations_entry_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_batch_allocations
    ADD CONSTRAINT operations_batch_allocations_operations_entry_id_fkey FOREIGN KEY (operations_entry_id) REFERENCES public.operations_order_lines(id) ON DELETE RESTRICT;


--
-- Name: operations_batch_allocations operations_batch_allocations_released_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_batch_allocations
    ADD CONSTRAINT operations_batch_allocations_released_by_fkey FOREIGN KEY (released_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: operations_booking_headers operations_booking_headers_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_booking_headers
    ADD CONSTRAINT operations_booking_headers_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: operations_booking_headers operations_booking_headers_operations_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_booking_headers
    ADD CONSTRAINT operations_booking_headers_operations_order_id_fkey FOREIGN KEY (operations_order_id) REFERENCES public.operations_orders(id) ON DELETE RESTRICT;


--
-- Name: operations_bookings operations_bookings_cancelled_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_bookings
    ADD CONSTRAINT operations_bookings_cancelled_by_fkey FOREIGN KEY (cancelled_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: operations_bookings operations_bookings_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_bookings
    ADD CONSTRAINT operations_bookings_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: operations_bookings operations_bookings_delivered_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_bookings
    ADD CONSTRAINT operations_bookings_delivered_by_fkey FOREIGN KEY (delivered_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: operations_bookings operations_bookings_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_bookings
    ADD CONSTRAINT operations_bookings_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: operations_bookings operations_bookings_operations_entry_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_bookings
    ADD CONSTRAINT operations_bookings_operations_entry_id_fkey FOREIGN KEY (operations_entry_id) REFERENCES public.operations_order_lines(id) ON DELETE RESTRICT;


--
-- Name: operations_bookings operations_bookings_transfer_out_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_bookings
    ADD CONSTRAINT operations_bookings_transfer_out_id_fkey FOREIGN KEY (transfer_out_id) REFERENCES public.transfer_outs(id) ON DELETE RESTRICT;


--
-- Name: operations_historical_openings operations_historical_openings_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_historical_openings
    ADD CONSTRAINT operations_historical_openings_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: operations_historical_openings operations_historical_openings_import_batch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_historical_openings
    ADD CONSTRAINT operations_historical_openings_import_batch_id_fkey FOREIGN KEY (import_batch_id) REFERENCES public.operations_opening_import_batches(id) ON DELETE RESTRICT;


--
-- Name: operations_historical_openings operations_historical_openings_import_row_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_historical_openings
    ADD CONSTRAINT operations_historical_openings_import_row_id_fkey FOREIGN KEY (import_row_id) REFERENCES public.operations_opening_import_rows(id) ON DELETE RESTRICT;


--
-- Name: operations_historical_openings operations_historical_openings_operations_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_historical_openings
    ADD CONSTRAINT operations_historical_openings_operations_line_id_fkey FOREIGN KEY (operations_line_id) REFERENCES public.operations_order_lines(id) ON DELETE RESTRICT;


--
-- Name: operations_historical_openings operations_historical_openings_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_historical_openings
    ADD CONSTRAINT operations_historical_openings_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: operations_import_file_chunks operations_import_file_chunks_batch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_import_file_chunks
    ADD CONSTRAINT operations_import_file_chunks_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES public.operations_opening_import_batches(id) ON DELETE RESTRICT;


--
-- Name: operations_import_workers operations_import_workers_current_batch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_import_workers
    ADD CONSTRAINT operations_import_workers_current_batch_id_fkey FOREIGN KEY (current_batch_id) REFERENCES public.operations_opening_import_batches(id) ON DELETE SET NULL;


--
-- Name: operations_opening_corrections operations_opening_corrections_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_corrections
    ADD CONSTRAINT operations_opening_corrections_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_corrections operations_opening_corrections_opening_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_corrections
    ADD CONSTRAINT operations_opening_corrections_opening_id_fkey FOREIGN KEY (opening_id) REFERENCES public.operations_historical_openings(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_import_batches operations_opening_import_batches_committed_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_batches
    ADD CONSTRAINT operations_opening_import_batches_committed_by_fkey FOREIGN KEY (committed_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_import_batches operations_opening_import_batches_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_batches
    ADD CONSTRAINT operations_opening_import_batches_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_import_invoice_selections operations_opening_import_invoice_selectio_invoice_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_invoice_selections
    ADD CONSTRAINT operations_opening_import_invoice_selectio_invoice_line_id_fkey FOREIGN KEY (invoice_line_id) REFERENCES public.invoice_lines(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_import_invoice_selections operations_opening_import_invoice_selections_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_invoice_selections
    ADD CONSTRAINT operations_opening_import_invoice_selections_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_import_invoice_selections operations_opening_import_invoice_selections_stage_row_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_invoice_selections
    ADD CONSTRAINT operations_opening_import_invoice_selections_stage_row_id_fkey FOREIGN KEY (stage_row_id) REFERENCES public.operations_opening_import_rows(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_import_rows operations_opening_import_rows_batch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_rows
    ADD CONSTRAINT operations_opening_import_rows_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES public.operations_opening_import_batches(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_import_rows operations_opening_import_rows_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_rows
    ADD CONSTRAINT operations_opening_import_rows_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_import_rows operations_opening_import_rows_operations_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_rows
    ADD CONSTRAINT operations_opening_import_rows_operations_line_id_fkey FOREIGN KEY (operations_line_id) REFERENCES public.operations_order_lines(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_import_rows operations_opening_import_rows_po_type_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_rows
    ADD CONSTRAINT operations_opening_import_rows_po_type_id_fkey FOREIGN KEY (po_type_id) REFERENCES public.po_types(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_import_rows operations_opening_import_rows_salesman_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_rows
    ADD CONSTRAINT operations_opening_import_rows_salesman_user_id_fkey FOREIGN KEY (salesman_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_import_rows operations_opening_import_rows_supervisor_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_import_rows
    ADD CONSTRAINT operations_opening_import_rows_supervisor_user_id_fkey FOREIGN KEY (supervisor_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_invoice_matches operations_opening_invoice_matches_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_invoice_matches
    ADD CONSTRAINT operations_opening_invoice_matches_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_invoice_matches operations_opening_invoice_matches_import_batch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_invoice_matches
    ADD CONSTRAINT operations_opening_invoice_matches_import_batch_id_fkey FOREIGN KEY (import_batch_id) REFERENCES public.operations_opening_import_batches(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_invoice_matches operations_opening_invoice_matches_invoice_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_invoice_matches
    ADD CONSTRAINT operations_opening_invoice_matches_invoice_line_id_fkey FOREIGN KEY (invoice_line_id) REFERENCES public.invoice_lines(id) ON DELETE RESTRICT;


--
-- Name: operations_opening_invoice_matches operations_opening_invoice_matches_opening_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_opening_invoice_matches
    ADD CONSTRAINT operations_opening_invoice_matches_opening_id_fkey FOREIGN KEY (opening_id) REFERENCES public.operations_historical_openings(id) ON DELETE RESTRICT;


--
-- Name: operations_order_lines operations_order_lines_operations_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_order_lines
    ADD CONSTRAINT operations_order_lines_operations_order_id_fkey FOREIGN KEY (operations_order_id) REFERENCES public.operations_orders(id) ON DELETE CASCADE;


--
-- Name: operations_orders operations_orders_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_orders
    ADD CONSTRAINT operations_orders_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: operations_orders operations_orders_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_orders
    ADD CONSTRAINT operations_orders_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: operations_po_import_changes operations_po_import_changes_applied_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_po_import_changes
    ADD CONSTRAINT operations_po_import_changes_applied_by_fkey FOREIGN KEY (applied_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: operations_po_import_changes operations_po_import_changes_batch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_po_import_changes
    ADD CONSTRAINT operations_po_import_changes_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES public.operations_opening_import_batches(id) ON DELETE RESTRICT;


--
-- Name: operations_po_import_changes operations_po_import_changes_operations_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_po_import_changes
    ADD CONSTRAINT operations_po_import_changes_operations_line_id_fkey FOREIGN KEY (operations_line_id) REFERENCES public.operations_order_lines(id) ON DELETE RESTRICT;


--
-- Name: operations_po_import_changes operations_po_import_changes_operations_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_po_import_changes
    ADD CONSTRAINT operations_po_import_changes_operations_order_id_fkey FOREIGN KEY (operations_order_id) REFERENCES public.operations_orders(id) ON DELETE RESTRICT;


--
-- Name: operations_po_import_changes operations_po_import_changes_stage_row_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operations_po_import_changes
    ADD CONSTRAINT operations_po_import_changes_stage_row_id_fkey FOREIGN KEY (stage_row_id) REFERENCES public.operations_opening_import_rows(id) ON DELETE RESTRICT;


--
-- Name: password_reset_requests password_reset_requests_completed_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.password_reset_requests
    ADD CONSTRAINT password_reset_requests_completed_by_user_id_fkey FOREIGN KEY (completed_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: password_reset_requests password_reset_requests_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.password_reset_requests
    ADD CONSTRAINT password_reset_requests_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: po_types po_types_created_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.po_types
    ADD CONSTRAINT po_types_created_by_user_id_fkey FOREIGN KEY (created_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: po_types po_types_updated_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.po_types
    ADD CONSTRAINT po_types_updated_by_user_id_fkey FOREIGN KEY (updated_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: purchase_order_amendment_lines purchase_order_amendment_lines_amendment_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_amendment_lines
    ADD CONSTRAINT purchase_order_amendment_lines_amendment_id_fkey FOREIGN KEY (amendment_id) REFERENCES public.purchase_order_amendments(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_amendment_lines purchase_order_amendment_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_amendment_lines
    ADD CONSTRAINT purchase_order_amendment_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_amendment_lines purchase_order_amendment_lines_purchase_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_amendment_lines
    ADD CONSTRAINT purchase_order_amendment_lines_purchase_order_line_id_fkey FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_amendments purchase_order_amendments_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_amendments
    ADD CONSTRAINT purchase_order_amendments_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: purchase_order_amendments purchase_order_amendments_issued_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_amendments
    ADD CONSTRAINT purchase_order_amendments_issued_by_fkey FOREIGN KEY (issued_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: purchase_order_amendments purchase_order_amendments_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_amendments
    ADD CONSTRAINT purchase_order_amendments_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_cancellation_actions purchase_order_cancellation_action_cancellation_request_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_actions
    ADD CONSTRAINT purchase_order_cancellation_action_cancellation_request_id_fkey FOREIGN KEY (cancellation_request_id) REFERENCES public.purchase_order_cancellation_requests(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_cancellation_actions purchase_order_cancellation_actions_performed_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_actions
    ADD CONSTRAINT purchase_order_cancellation_actions_performed_by_fkey FOREIGN KEY (performed_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: purchase_order_cancellation_actions purchase_order_cancellation_actions_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_actions
    ADD CONSTRAINT purchase_order_cancellation_actions_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_cancellation_request_lines purchase_order_cancellation_reques_cancellation_request_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_request_lines
    ADD CONSTRAINT purchase_order_cancellation_reques_cancellation_request_id_fkey FOREIGN KEY (cancellation_request_id) REFERENCES public.purchase_order_cancellation_requests(id) ON DELETE CASCADE;


--
-- Name: purchase_order_cancellation_request_lines purchase_order_cancellation_request_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_request_lines
    ADD CONSTRAINT purchase_order_cancellation_request_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_cancellation_request_lines purchase_order_cancellation_request_purchase_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_request_lines
    ADD CONSTRAINT purchase_order_cancellation_request_purchase_order_line_id_fkey FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_cancellation_requests purchase_order_cancellation_requests_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_requests
    ADD CONSTRAINT purchase_order_cancellation_requests_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_cancellation_requests purchase_order_cancellation_requests_requested_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_cancellation_requests
    ADD CONSTRAINT purchase_order_cancellation_requests_requested_by_fkey FOREIGN KEY (requested_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: purchase_order_correction_lines purchase_order_correction_lines_cancellation_action_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_correction_lines
    ADD CONSTRAINT purchase_order_correction_lines_cancellation_action_id_fkey FOREIGN KEY (cancellation_action_id) REFERENCES public.purchase_order_cancellation_actions(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_correction_lines purchase_order_correction_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_correction_lines
    ADD CONSTRAINT purchase_order_correction_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_corrections purchase_order_corrections_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_corrections
    ADD CONSTRAINT purchase_order_corrections_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_corrections purchase_order_corrections_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_corrections
    ADD CONSTRAINT purchase_order_corrections_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_dispatch_lines purchase_order_dispatch_lines_dispatch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_dispatch_lines
    ADD CONSTRAINT purchase_order_dispatch_lines_dispatch_id_fkey FOREIGN KEY (dispatch_id) REFERENCES public.purchase_order_dispatches(id) ON DELETE CASCADE;


--
-- Name: purchase_order_dispatch_lines purchase_order_dispatch_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_dispatch_lines
    ADD CONSTRAINT purchase_order_dispatch_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_dispatch_lines purchase_order_dispatch_lines_purchase_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_dispatch_lines
    ADD CONSTRAINT purchase_order_dispatch_lines_purchase_order_line_id_fkey FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_dispatches purchase_order_dispatches_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_dispatches
    ADD CONSTRAINT purchase_order_dispatches_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: purchase_order_dispatches purchase_order_dispatches_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_dispatches
    ADD CONSTRAINT purchase_order_dispatches_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_dispatches purchase_order_dispatches_purchase_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_dispatches
    ADD CONSTRAINT purchase_order_dispatches_purchase_order_line_id_fkey FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_dispatches purchase_order_dispatches_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_dispatches
    ADD CONSTRAINT purchase_order_dispatches_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: purchase_order_email_attempts purchase_order_email_attempts_attempted_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_email_attempts
    ADD CONSTRAINT purchase_order_email_attempts_attempted_by_fkey FOREIGN KEY (attempted_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: purchase_order_email_attempts purchase_order_email_attempts_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_email_attempts
    ADD CONSTRAINT purchase_order_email_attempts_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_lines purchase_order_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_lines
    ADD CONSTRAINT purchase_order_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_lines purchase_order_lines_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_lines
    ADD CONSTRAINT purchase_order_lines_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE CASCADE;


--
-- Name: purchase_order_ready_events purchase_order_ready_events_created_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_ready_events
    ADD CONSTRAINT purchase_order_ready_events_created_by_user_id_fkey FOREIGN KEY (created_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_ready_events purchase_order_ready_events_purchase_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_ready_events
    ADD CONSTRAINT purchase_order_ready_events_purchase_order_line_id_fkey FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_shortfalls purchase_order_shortfalls_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_shortfalls
    ADD CONSTRAINT purchase_order_shortfalls_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_shortfalls purchase_order_shortfalls_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_shortfalls
    ADD CONSTRAINT purchase_order_shortfalls_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_shortfalls purchase_order_shortfalls_purchase_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_shortfalls
    ADD CONSTRAINT purchase_order_shortfalls_purchase_order_line_id_fkey FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_shortfalls purchase_order_shortfalls_reordered_po_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_shortfalls
    ADD CONSTRAINT purchase_order_shortfalls_reordered_po_id_fkey FOREIGN KEY (reordered_po_id) REFERENCES public.purchase_orders(id) ON DELETE SET NULL;


--
-- Name: purchase_order_shortfalls purchase_order_shortfalls_supplier_response_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_shortfalls
    ADD CONSTRAINT purchase_order_shortfalls_supplier_response_line_id_fkey FOREIGN KEY (supplier_response_line_id) REFERENCES public.supplier_response_lines(id) ON DELETE SET NULL;


--
-- Name: purchase_order_updates purchase_order_updates_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_updates
    ADD CONSTRAINT purchase_order_updates_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_updates purchase_order_updates_cancellation_request_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_updates
    ADD CONSTRAINT purchase_order_updates_cancellation_request_id_fkey FOREIGN KEY (cancellation_request_id) REFERENCES public.purchase_order_cancellation_requests(id) ON DELETE RESTRICT;


--
-- Name: purchase_order_updates purchase_order_updates_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_order_updates
    ADD CONSTRAINT purchase_order_updates_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: purchase_orders purchase_orders_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_orders
    ADD CONSTRAINT purchase_orders_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: purchase_orders purchase_orders_requester_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_orders
    ADD CONSTRAINT purchase_orders_requester_id_fkey FOREIGN KEY (requester_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: purchase_orders purchase_orders_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_orders
    ADD CONSTRAINT purchase_orders_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: ready_dispatch_allocations ready_dispatch_allocations_batch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_dispatch_allocations
    ADD CONSTRAINT ready_dispatch_allocations_batch_id_fkey FOREIGN KEY (batch_id) REFERENCES public.ready_dispatch_batches(id) ON DELETE RESTRICT;


--
-- Name: ready_dispatch_allocations ready_dispatch_allocations_dispatch_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_dispatch_allocations
    ADD CONSTRAINT ready_dispatch_allocations_dispatch_line_id_fkey FOREIGN KEY (dispatch_line_id) REFERENCES public.purchase_order_dispatch_lines(id) ON DELETE RESTRICT;


--
-- Name: ready_dispatch_allocations ready_dispatch_allocations_ready_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_dispatch_allocations
    ADD CONSTRAINT ready_dispatch_allocations_ready_line_id_fkey FOREIGN KEY (ready_line_id) REFERENCES public.ready_to_ship_lines(id) ON DELETE RESTRICT;


--
-- Name: ready_dispatch_batches ready_dispatch_batches_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_dispatch_batches
    ADD CONSTRAINT ready_dispatch_batches_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: ready_dispatch_batches ready_dispatch_batches_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_dispatch_batches
    ADD CONSTRAINT ready_dispatch_batches_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE RESTRICT;


--
-- Name: ready_to_ship ready_to_ship_created_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship
    ADD CONSTRAINT ready_to_ship_created_by_user_id_fkey FOREIGN KEY (created_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: ready_to_ship ready_to_ship_legacy_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship
    ADD CONSTRAINT ready_to_ship_legacy_purchase_order_id_fkey FOREIGN KEY (legacy_purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: ready_to_ship_lines ready_to_ship_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship_lines
    ADD CONSTRAINT ready_to_ship_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: ready_to_ship_lines ready_to_ship_lines_legacy_ready_event_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship_lines
    ADD CONSTRAINT ready_to_ship_lines_legacy_ready_event_id_fkey FOREIGN KEY (legacy_ready_event_id) REFERENCES public.purchase_order_ready_events(id) ON DELETE RESTRICT;


--
-- Name: ready_to_ship_lines ready_to_ship_lines_purchase_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship_lines
    ADD CONSTRAINT ready_to_ship_lines_purchase_order_line_id_fkey FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: ready_to_ship_lines ready_to_ship_lines_ready_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship_lines
    ADD CONSTRAINT ready_to_ship_lines_ready_id_fkey FOREIGN KEY (ready_id) REFERENCES public.ready_to_ship(id) ON DELETE RESTRICT;


--
-- Name: ready_to_ship ready_to_ship_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship
    ADD CONSTRAINT ready_to_ship_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: ready_to_ship_releases ready_to_ship_releases_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship_releases
    ADD CONSTRAINT ready_to_ship_releases_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: ready_to_ship_releases ready_to_ship_releases_ready_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship_releases
    ADD CONSTRAINT ready_to_ship_releases_ready_line_id_fkey FOREIGN KEY (ready_line_id) REFERENCES public.ready_to_ship_lines(id) ON DELETE RESTRICT;


--
-- Name: ready_to_ship ready_to_ship_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ready_to_ship
    ADD CONSTRAINT ready_to_ship_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE RESTRICT;


--
-- Name: sales_order_approval_lines sales_order_approval_lines_approval_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_approval_lines
    ADD CONSTRAINT sales_order_approval_lines_approval_id_fkey FOREIGN KEY (approval_id) REFERENCES public.sales_order_approvals(id) ON DELETE RESTRICT;


--
-- Name: sales_order_approval_lines sales_order_approval_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_approval_lines
    ADD CONSTRAINT sales_order_approval_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: sales_order_approval_lines sales_order_approval_lines_operations_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_approval_lines
    ADD CONSTRAINT sales_order_approval_lines_operations_order_line_id_fkey FOREIGN KEY (operations_order_line_id) REFERENCES public.operations_order_lines(id) ON DELETE RESTRICT;


--
-- Name: sales_order_approvals sales_order_approvals_operations_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_approvals
    ADD CONSTRAINT sales_order_approvals_operations_order_id_fkey FOREIGN KEY (operations_order_id) REFERENCES public.operations_orders(id) ON DELETE RESTRICT;


--
-- Name: sales_order_approvals sales_order_approvals_po_type_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_approvals
    ADD CONSTRAINT sales_order_approvals_po_type_id_fkey FOREIGN KEY (po_type_id) REFERENCES public.po_types(id) ON DELETE RESTRICT;


--
-- Name: sales_order_approvals sales_order_approvals_requester_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_approvals
    ADD CONSTRAINT sales_order_approvals_requester_id_fkey FOREIGN KEY (requester_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: sales_order_approvals sales_order_approvals_reviewed_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_approvals
    ADD CONSTRAINT sales_order_approvals_reviewed_by_user_id_fkey FOREIGN KEY (reviewed_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: sales_order_approvals sales_order_approvals_salesman_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_approvals
    ADD CONSTRAINT sales_order_approvals_salesman_user_id_fkey FOREIGN KEY (salesman_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: sales_order_approvals sales_order_approvals_supervisor_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_approvals
    ADD CONSTRAINT sales_order_approvals_supervisor_user_id_fkey FOREIGN KEY (supervisor_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: sales_order_line_changes sales_order_line_changes_operations_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_line_changes
    ADD CONSTRAINT sales_order_line_changes_operations_order_line_id_fkey FOREIGN KEY (operations_order_line_id) REFERENCES public.operations_order_lines(id) ON DELETE RESTRICT;


--
-- Name: sales_order_line_changes sales_order_line_changes_requester_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_line_changes
    ADD CONSTRAINT sales_order_line_changes_requester_id_fkey FOREIGN KEY (requester_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: sales_order_line_changes sales_order_line_changes_reviewed_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_line_changes
    ADD CONSTRAINT sales_order_line_changes_reviewed_by_user_id_fkey FOREIGN KEY (reviewed_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: sales_order_request_lines sales_order_request_lines_approved_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_request_lines
    ADD CONSTRAINT sales_order_request_lines_approved_line_id_fkey FOREIGN KEY (approved_line_id) REFERENCES public.operations_order_lines(id) ON DELETE RESTRICT;


--
-- Name: sales_order_request_lines sales_order_request_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_request_lines
    ADD CONSTRAINT sales_order_request_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: sales_order_request_lines sales_order_request_lines_po_type_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_request_lines
    ADD CONSTRAINT sales_order_request_lines_po_type_id_fkey FOREIGN KEY (po_type_id) REFERENCES public.po_types(id) ON DELETE RESTRICT;


--
-- Name: sales_order_request_lines sales_order_request_lines_request_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_request_lines
    ADD CONSTRAINT sales_order_request_lines_request_id_fkey FOREIGN KEY (request_id) REFERENCES public.sales_order_requests(id) ON DELETE RESTRICT;


--
-- Name: sales_order_request_lines sales_order_request_lines_salesman_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_request_lines
    ADD CONSTRAINT sales_order_request_lines_salesman_user_id_fkey FOREIGN KEY (salesman_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: sales_order_request_lines sales_order_request_lines_supervisor_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_request_lines
    ADD CONSTRAINT sales_order_request_lines_supervisor_user_id_fkey FOREIGN KEY (supervisor_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: sales_order_requests sales_order_requests_approved_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_requests
    ADD CONSTRAINT sales_order_requests_approved_order_id_fkey FOREIGN KEY (approved_order_id) REFERENCES public.operations_orders(id) ON DELETE RESTRICT;


--
-- Name: sales_order_requests sales_order_requests_decided_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_requests
    ADD CONSTRAINT sales_order_requests_decided_by_user_id_fkey FOREIGN KEY (decided_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: sales_order_requests sales_order_requests_requested_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_order_requests
    ADD CONSTRAINT sales_order_requests_requested_by_user_id_fkey FOREIGN KEY (requested_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: sales_profiles sales_profiles_supervisor_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_profiles
    ADD CONSTRAINT sales_profiles_supervisor_user_id_fkey FOREIGN KEY (supervisor_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: sales_profiles sales_profiles_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales_profiles
    ADD CONSTRAINT sales_profiles_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: shipment_activities shipment_activities_performed_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_activities
    ADD CONSTRAINT shipment_activities_performed_by_fkey FOREIGN KEY (performed_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: shipment_activities shipment_activities_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_activities
    ADD CONSTRAINT shipment_activities_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: shipment_activities shipment_activities_shipment_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_activities
    ADD CONSTRAINT shipment_activities_shipment_id_fkey FOREIGN KEY (shipment_id) REFERENCES public.shipments(id) ON DELETE RESTRICT;


--
-- Name: shipment_comments shipment_comments_created_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_comments
    ADD CONSTRAINT shipment_comments_created_by_user_id_fkey FOREIGN KEY (created_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: shipment_comments shipment_comments_deleted_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_comments
    ADD CONSTRAINT shipment_comments_deleted_by_user_id_fkey FOREIGN KEY (deleted_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: shipment_comments shipment_comments_shipment_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_comments
    ADD CONSTRAINT shipment_comments_shipment_id_fkey FOREIGN KEY (shipment_id) REFERENCES public.shipments(id) ON DELETE RESTRICT;


--
-- Name: shipment_comments shipment_comments_updated_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_comments
    ADD CONSTRAINT shipment_comments_updated_by_user_id_fkey FOREIGN KEY (updated_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: shipment_line_batches shipment_line_batches_shipment_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_line_batches
    ADD CONSTRAINT shipment_line_batches_shipment_line_id_fkey FOREIGN KEY (shipment_line_id) REFERENCES public.shipment_lines(id) ON DELETE CASCADE;


--
-- Name: shipment_lines shipment_lines_dispatch_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_lines
    ADD CONSTRAINT shipment_lines_dispatch_line_id_fkey FOREIGN KEY (dispatch_line_id) REFERENCES public.purchase_order_dispatch_lines(id) ON DELETE RESTRICT;


--
-- Name: shipment_lines shipment_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_lines
    ADD CONSTRAINT shipment_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: shipment_lines shipment_lines_purchase_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_lines
    ADD CONSTRAINT shipment_lines_purchase_order_line_id_fkey FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: shipment_lines shipment_lines_shipment_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipment_lines
    ADD CONSTRAINT shipment_lines_shipment_id_fkey FOREIGN KEY (shipment_id) REFERENCES public.shipments(id) ON DELETE CASCADE;


--
-- Name: shipments shipments_dispatch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipments
    ADD CONSTRAINT shipments_dispatch_id_fkey FOREIGN KEY (dispatch_id) REFERENCES public.purchase_order_dispatches(id) ON DELETE RESTRICT;


--
-- Name: shipments shipments_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipments
    ADD CONSTRAINT shipments_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: shipments shipments_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.shipments
    ADD CONSTRAINT shipments_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: stock_activities stock_activities_inventory_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_activities
    ADD CONSTRAINT stock_activities_inventory_receipt_id_fkey FOREIGN KEY (inventory_receipt_id) REFERENCES public.inventory_receipts(id) ON DELETE RESTRICT;


--
-- Name: stock_activities stock_activities_performed_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_activities
    ADD CONSTRAINT stock_activities_performed_by_fkey FOREIGN KEY (performed_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: supplier_confirmation_event_lines supplier_confirmation_event_lines_event_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_confirmation_event_lines
    ADD CONSTRAINT supplier_confirmation_event_lines_event_id_fkey FOREIGN KEY (event_id) REFERENCES public.supplier_confirmation_events(id) ON DELETE RESTRICT;


--
-- Name: supplier_confirmation_event_lines supplier_confirmation_event_lines_purchase_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_confirmation_event_lines
    ADD CONSTRAINT supplier_confirmation_event_lines_purchase_order_line_id_fkey FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: supplier_confirmation_events supplier_confirmation_events_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_confirmation_events
    ADD CONSTRAINT supplier_confirmation_events_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: supplier_confirmation_events supplier_confirmation_events_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_confirmation_events
    ADD CONSTRAINT supplier_confirmation_events_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: supplier_confirmation_events supplier_confirmation_events_supplier_response_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_confirmation_events
    ADD CONSTRAINT supplier_confirmation_events_supplier_response_id_fkey FOREIGN KEY (supplier_response_id) REFERENCES public.supplier_responses(id) ON DELETE RESTRICT;


--
-- Name: supplier_response_lines supplier_response_lines_purchase_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_response_lines
    ADD CONSTRAINT supplier_response_lines_purchase_order_line_id_fkey FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: supplier_response_lines supplier_response_lines_supplier_response_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_response_lines
    ADD CONSTRAINT supplier_response_lines_supplier_response_id_fkey FOREIGN KEY (supplier_response_id) REFERENCES public.supplier_responses(id) ON DELETE CASCADE;


--
-- Name: supplier_responses supplier_responses_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_responses
    ADD CONSTRAINT supplier_responses_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: supplier_responses supplier_responses_recorded_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_responses
    ADD CONSTRAINT supplier_responses_recorded_by_fkey FOREIGN KEY (recorded_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: supplier_responses supplier_responses_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_responses
    ADD CONSTRAINT supplier_responses_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: suppliers suppliers_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.suppliers
    ADD CONSTRAINT suppliers_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: suppliers suppliers_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.suppliers
    ADD CONSTRAINT suppliers_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: table_layout_columns table_layout_columns_table_layout_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.table_layout_columns
    ADD CONSTRAINT table_layout_columns_table_layout_id_fkey FOREIGN KEY (table_layout_id) REFERENCES public.table_layouts(id) ON DELETE CASCADE;


--
-- Name: table_layouts table_layouts_configured_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.table_layouts
    ADD CONSTRAINT table_layouts_configured_by_user_id_fkey FOREIGN KEY (configured_by_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: task_assignments task_assignments_assigned_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.task_assignments
    ADD CONSTRAINT task_assignments_assigned_by_user_id_fkey FOREIGN KEY (assigned_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: task_assignments task_assignments_removed_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.task_assignments
    ADD CONSTRAINT task_assignments_removed_by_user_id_fkey FOREIGN KEY (removed_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: task_assignments task_assignments_task_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.task_assignments
    ADD CONSTRAINT task_assignments_task_id_fkey FOREIGN KEY (task_id) REFERENCES public.tasks(id) ON DELETE CASCADE;


--
-- Name: task_assignments task_assignments_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.task_assignments
    ADD CONSTRAINT task_assignments_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: task_messages task_messages_sender_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.task_messages
    ADD CONSTRAINT task_messages_sender_user_id_fkey FOREIGN KEY (sender_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: task_messages task_messages_task_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.task_messages
    ADD CONSTRAINT task_messages_task_id_fkey FOREIGN KEY (task_id) REFERENCES public.tasks(id) ON DELETE CASCADE;


--
-- Name: tasks tasks_assigned_to_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tasks
    ADD CONSTRAINT tasks_assigned_to_user_id_fkey FOREIGN KEY (assigned_to_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: tasks tasks_created_by_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.tasks
    ADD CONSTRAINT tasks_created_by_user_id_fkey FOREIGN KEY (created_by_user_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_batch_lines transfer_out_batch_lines_inventory_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_batch_lines
    ADD CONSTRAINT transfer_out_batch_lines_inventory_receipt_id_fkey FOREIGN KEY (inventory_receipt_id) REFERENCES public.inventory_receipts(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_batch_lines transfer_out_batch_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_batch_lines
    ADD CONSTRAINT transfer_out_batch_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_batch_lines transfer_out_batch_lines_transfer_out_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_batch_lines
    ADD CONSTRAINT transfer_out_batch_lines_transfer_out_id_fkey FOREIGN KEY (transfer_out_id) REFERENCES public.transfer_outs(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_lines transfer_out_lines_inventory_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_lines
    ADD CONSTRAINT transfer_out_lines_inventory_receipt_id_fkey FOREIGN KEY (inventory_receipt_id) REFERENCES public.inventory_receipts(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_lines transfer_out_lines_inventory_receipt_location_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_lines
    ADD CONSTRAINT transfer_out_lines_inventory_receipt_location_id_fkey FOREIGN KEY (inventory_receipt_location_id) REFERENCES public.inventory_receipt_locations(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_lines transfer_out_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_lines
    ADD CONSTRAINT transfer_out_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_lines transfer_out_lines_location_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_lines
    ADD CONSTRAINT transfer_out_lines_location_id_fkey FOREIGN KEY (location_id) REFERENCES public.locations(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_lines transfer_out_lines_transfer_out_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_lines
    ADD CONSTRAINT transfer_out_lines_transfer_out_id_fkey FOREIGN KEY (transfer_out_id) REFERENCES public.transfer_outs(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_replacement_original_lines transfer_out_replacement_original_l_purchase_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_replacement_original_lines
    ADD CONSTRAINT transfer_out_replacement_original_l_purchase_order_line_id_fkey FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_replacement_original_lines transfer_out_replacement_original_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_replacement_original_lines
    ADD CONSTRAINT transfer_out_replacement_original_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_replacement_original_lines transfer_out_replacement_original_lines_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_replacement_original_lines
    ADD CONSTRAINT transfer_out_replacement_original_lines_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_replacement_original_lines transfer_out_replacement_original_lines_transfer_out_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_replacement_original_lines
    ADD CONSTRAINT transfer_out_replacement_original_lines_transfer_out_id_fkey FOREIGN KEY (transfer_out_id) REFERENCES public.transfer_outs(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_return_lines transfer_out_return_lines_inventory_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_return_lines
    ADD CONSTRAINT transfer_out_return_lines_inventory_receipt_id_fkey FOREIGN KEY (inventory_receipt_id) REFERENCES public.inventory_receipts(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_return_lines transfer_out_return_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_return_lines
    ADD CONSTRAINT transfer_out_return_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_return_lines transfer_out_return_lines_return_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_return_lines
    ADD CONSTRAINT transfer_out_return_lines_return_id_fkey FOREIGN KEY (return_id) REFERENCES public.transfer_out_returns(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_return_lines transfer_out_return_lines_transfer_out_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_return_lines
    ADD CONSTRAINT transfer_out_return_lines_transfer_out_line_id_fkey FOREIGN KEY (transfer_out_line_id) REFERENCES public.transfer_out_lines(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_return_locations transfer_out_return_locations_inventory_receipt_location_i_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_return_locations
    ADD CONSTRAINT transfer_out_return_locations_inventory_receipt_location_i_fkey FOREIGN KEY (inventory_receipt_location_id) REFERENCES public.inventory_receipt_locations(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_return_locations transfer_out_return_locations_location_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_return_locations
    ADD CONSTRAINT transfer_out_return_locations_location_id_fkey FOREIGN KEY (location_id) REFERENCES public.locations(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_return_locations transfer_out_return_locations_return_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_return_locations
    ADD CONSTRAINT transfer_out_return_locations_return_line_id_fkey FOREIGN KEY (return_line_id) REFERENCES public.transfer_out_return_lines(id) ON DELETE RESTRICT;


--
-- Name: transfer_out_returns transfer_out_returns_confirmed_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_returns
    ADD CONSTRAINT transfer_out_returns_confirmed_by_fkey FOREIGN KEY (confirmed_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: transfer_out_returns transfer_out_returns_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_returns
    ADD CONSTRAINT transfer_out_returns_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: transfer_out_returns transfer_out_returns_transfer_out_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_out_returns
    ADD CONSTRAINT transfer_out_returns_transfer_out_id_fkey FOREIGN KEY (transfer_out_id) REFERENCES public.transfer_outs(id) ON DELETE RESTRICT;


--
-- Name: transfer_outs transfer_outs_confirmed_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_outs
    ADD CONSTRAINT transfer_outs_confirmed_by_fkey FOREIGN KEY (confirmed_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: transfer_outs transfer_outs_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transfer_outs
    ADD CONSTRAINT transfer_outs_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: user_dashboard_layouts user_dashboard_layouts_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_dashboard_layouts
    ADD CONSTRAINT user_dashboard_layouts_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: user_dashboard_widgets user_dashboard_widgets_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_dashboard_widgets
    ADD CONSTRAINT user_dashboard_widgets_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE SET NULL;


--
-- Name: user_dashboard_widgets user_dashboard_widgets_item_type_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_dashboard_widgets
    ADD CONSTRAINT user_dashboard_widgets_item_type_id_fkey FOREIGN KEY (item_type_id) REFERENCES public.item_types(id) ON DELETE SET NULL;


--
-- Name: user_dashboard_widgets user_dashboard_widgets_layout_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_dashboard_widgets
    ADD CONSTRAINT user_dashboard_widgets_layout_id_fkey FOREIGN KEY (layout_id) REFERENCES public.user_dashboard_layouts(id) ON DELETE CASCADE;


--
-- Name: user_dashboard_widgets user_dashboard_widgets_sales_rep_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_dashboard_widgets
    ADD CONSTRAINT user_dashboard_widgets_sales_rep_user_id_fkey FOREIGN KEY (sales_rep_user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: user_dashboard_widgets user_dashboard_widgets_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_dashboard_widgets
    ADD CONSTRAINT user_dashboard_widgets_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE SET NULL;


--
-- Name: user_dashboard_widgets user_dashboard_widgets_warehouse_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_dashboard_widgets
    ADD CONSTRAINT user_dashboard_widgets_warehouse_id_fkey FOREIGN KEY (warehouse_id) REFERENCES public.warehouses(id) ON DELETE SET NULL;


--
-- Name: user_email_connections user_email_connections_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_email_connections
    ADD CONSTRAINT user_email_connections_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: user_module_permissions user_module_permissions_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_module_permissions
    ADD CONSTRAINT user_module_permissions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: user_notification_preferences user_notification_preferences_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_notification_preferences
    ADD CONSTRAINT user_notification_preferences_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: user_quick_modules user_quick_modules_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_quick_modules
    ADD CONSTRAINT user_quick_modules_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: user_table_columns user_table_columns_configuration_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_table_columns
    ADD CONSTRAINT user_table_columns_configuration_id_fkey FOREIGN KEY (configuration_id) REFERENCES public.user_table_configurations(id) ON DELETE CASCADE;


--
-- Name: user_table_configurations user_table_configurations_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_table_configurations
    ADD CONSTRAINT user_table_configurations_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: user_table_layout_columns user_table_layout_columns_user_table_layout_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_table_layout_columns
    ADD CONSTRAINT user_table_layout_columns_user_table_layout_id_fkey FOREIGN KEY (user_table_layout_id) REFERENCES public.user_table_layouts(id) ON DELETE CASCADE;


--
-- Name: user_table_layouts user_table_layouts_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.user_table_layouts
    ADD CONSTRAINT user_table_layouts_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: warehouse_damage_reports warehouse_damage_reports_dispatch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_damage_reports
    ADD CONSTRAINT warehouse_damage_reports_dispatch_id_fkey FOREIGN KEY (dispatch_id) REFERENCES public.purchase_order_dispatches(id) ON DELETE RESTRICT;


--
-- Name: warehouse_damage_reports warehouse_damage_reports_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_damage_reports
    ADD CONSTRAINT warehouse_damage_reports_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: warehouse_damage_reports warehouse_damage_reports_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_damage_reports
    ADD CONSTRAINT warehouse_damage_reports_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: warehouse_damage_reports warehouse_damage_reports_reported_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_damage_reports
    ADD CONSTRAINT warehouse_damage_reports_reported_by_fkey FOREIGN KEY (reported_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: warehouse_damage_reports warehouse_damage_reports_shipment_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_damage_reports
    ADD CONSTRAINT warehouse_damage_reports_shipment_id_fkey FOREIGN KEY (shipment_id) REFERENCES public.shipments(id) ON DELETE RESTRICT;


--
-- Name: warehouse_damage_reports warehouse_damage_reports_warehouse_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_damage_reports
    ADD CONSTRAINT warehouse_damage_reports_warehouse_receipt_id_fkey FOREIGN KEY (warehouse_receipt_id) REFERENCES public.warehouse_receipts(id) ON DELETE RESTRICT;


--
-- Name: warehouse_holding_action_lines warehouse_holding_action_lines_action_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_holding_action_lines
    ADD CONSTRAINT warehouse_holding_action_lines_action_id_fkey FOREIGN KEY (action_id) REFERENCES public.warehouse_holding_actions(id) ON DELETE RESTRICT;


--
-- Name: warehouse_holding_action_lines warehouse_holding_action_lines_holding_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_holding_action_lines
    ADD CONSTRAINT warehouse_holding_action_lines_holding_line_id_fkey FOREIGN KEY (holding_line_id) REFERENCES public.warehouse_stock_holding_lines(id) ON DELETE RESTRICT;


--
-- Name: warehouse_holding_action_lines warehouse_holding_action_lines_holding_position_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_holding_action_lines
    ADD CONSTRAINT warehouse_holding_action_lines_holding_position_id_fkey FOREIGN KEY (holding_position_id) REFERENCES public.warehouse_stock_holding_positions(id) ON DELETE RESTRICT;


--
-- Name: warehouse_holding_action_lines warehouse_holding_action_lines_inventory_allocation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_holding_action_lines
    ADD CONSTRAINT warehouse_holding_action_lines_inventory_allocation_id_fkey FOREIGN KEY (inventory_allocation_id) REFERENCES public.inventory_receipt_locations(id) ON DELETE RESTRICT;


--
-- Name: warehouse_holding_action_lines warehouse_holding_action_lines_inventory_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_holding_action_lines
    ADD CONSTRAINT warehouse_holding_action_lines_inventory_receipt_id_fkey FOREIGN KEY (inventory_receipt_id) REFERENCES public.inventory_receipts(id) ON DELETE RESTRICT;


--
-- Name: warehouse_holding_action_lines warehouse_holding_action_lines_location_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_holding_action_lines
    ADD CONSTRAINT warehouse_holding_action_lines_location_id_fkey FOREIGN KEY (location_id) REFERENCES public.locations(id) ON DELETE RESTRICT;


--
-- Name: warehouse_holding_actions warehouse_holding_actions_actor_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_holding_actions
    ADD CONSTRAINT warehouse_holding_actions_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: warehouse_holding_actions warehouse_holding_actions_holding_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_holding_actions
    ADD CONSTRAINT warehouse_holding_actions_holding_id_fkey FOREIGN KEY (holding_id) REFERENCES public.warehouse_stock_holdings(id) ON DELETE RESTRICT;


--
-- Name: warehouse_holding_actions warehouse_holding_actions_transfer_out_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_holding_actions
    ADD CONSTRAINT warehouse_holding_actions_transfer_out_id_fkey FOREIGN KEY (transfer_out_id) REFERENCES public.transfer_outs(id) ON DELETE RESTRICT;


--
-- Name: warehouse_layout_objects warehouse_layout_objects_layout_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_layout_objects
    ADD CONSTRAINT warehouse_layout_objects_layout_id_fkey FOREIGN KEY (layout_id) REFERENCES public.warehouse_layouts(id) ON DELETE CASCADE;


--
-- Name: warehouse_layouts warehouse_layouts_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_layouts
    ADD CONSTRAINT warehouse_layouts_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: warehouse_layouts warehouse_layouts_published_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_layouts
    ADD CONSTRAINT warehouse_layouts_published_by_fkey FOREIGN KEY (published_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: warehouse_layouts warehouse_layouts_source_layout_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_layouts
    ADD CONSTRAINT warehouse_layouts_source_layout_id_fkey FOREIGN KEY (source_layout_id) REFERENCES public.warehouse_layouts(id) ON DELETE SET NULL;


--
-- Name: warehouse_layouts warehouse_layouts_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_layouts
    ADD CONSTRAINT warehouse_layouts_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: warehouse_receipts warehouse_receipts_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_receipts
    ADD CONSTRAINT warehouse_receipts_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: warehouse_receipts warehouse_receipts_dispatch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_receipts
    ADD CONSTRAINT warehouse_receipts_dispatch_id_fkey FOREIGN KEY (dispatch_id) REFERENCES public.purchase_order_dispatches(id) ON DELETE RESTRICT;


--
-- Name: warehouse_receipts warehouse_receipts_inventory_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_receipts
    ADD CONSTRAINT warehouse_receipts_inventory_receipt_id_fkey FOREIGN KEY (inventory_receipt_id) REFERENCES public.inventory_receipts(id) ON DELETE RESTRICT;


--
-- Name: warehouse_receipts warehouse_receipts_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_receipts
    ADD CONSTRAINT warehouse_receipts_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: warehouse_receipts warehouse_receipts_shipment_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_receipts
    ADD CONSTRAINT warehouse_receipts_shipment_id_fkey FOREIGN KEY (shipment_id) REFERENCES public.shipments(id) ON DELETE RESTRICT;


--
-- Name: warehouse_shortage_reports warehouse_shortage_reports_dispatch_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_shortage_reports
    ADD CONSTRAINT warehouse_shortage_reports_dispatch_id_fkey FOREIGN KEY (dispatch_id) REFERENCES public.purchase_order_dispatches(id) ON DELETE RESTRICT;


--
-- Name: warehouse_shortage_reports warehouse_shortage_reports_inbound_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_shortage_reports
    ADD CONSTRAINT warehouse_shortage_reports_inbound_receipt_id_fkey FOREIGN KEY (inbound_receipt_id) REFERENCES public.inbound_receipts(id) ON DELETE RESTRICT;


--
-- Name: warehouse_shortage_reports warehouse_shortage_reports_inbound_receipt_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_shortage_reports
    ADD CONSTRAINT warehouse_shortage_reports_inbound_receipt_line_id_fkey FOREIGN KEY (inbound_receipt_line_id) REFERENCES public.inbound_receipt_lines(id) ON DELETE RESTRICT;


--
-- Name: warehouse_shortage_reports warehouse_shortage_reports_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_shortage_reports
    ADD CONSTRAINT warehouse_shortage_reports_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: warehouse_shortage_reports warehouse_shortage_reports_purchase_order_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_shortage_reports
    ADD CONSTRAINT warehouse_shortage_reports_purchase_order_id_fkey FOREIGN KEY (purchase_order_id) REFERENCES public.purchase_orders(id) ON DELETE RESTRICT;


--
-- Name: warehouse_shortage_reports warehouse_shortage_reports_purchase_order_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_shortage_reports
    ADD CONSTRAINT warehouse_shortage_reports_purchase_order_line_id_fkey FOREIGN KEY (purchase_order_line_id) REFERENCES public.purchase_order_lines(id) ON DELETE RESTRICT;


--
-- Name: warehouse_shortage_reports warehouse_shortage_reports_recorded_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_shortage_reports
    ADD CONSTRAINT warehouse_shortage_reports_recorded_by_fkey FOREIGN KEY (recorded_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: warehouse_shortage_reports warehouse_shortage_reports_shipment_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_shortage_reports
    ADD CONSTRAINT warehouse_shortage_reports_shipment_id_fkey FOREIGN KEY (shipment_id) REFERENCES public.shipments(id) ON DELETE RESTRICT;


--
-- Name: warehouse_shortage_reports warehouse_shortage_reports_shipment_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_shortage_reports
    ADD CONSTRAINT warehouse_shortage_reports_shipment_line_id_fkey FOREIGN KEY (shipment_line_id) REFERENCES public.shipment_lines(id) ON DELETE RESTRICT;


--
-- Name: warehouse_shortage_reports warehouse_shortage_reports_warehouse_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_shortage_reports
    ADD CONSTRAINT warehouse_shortage_reports_warehouse_receipt_id_fkey FOREIGN KEY (warehouse_receipt_id) REFERENCES public.warehouse_receipts(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holding_lines warehouse_stock_holding_lines_holding_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_lines
    ADD CONSTRAINT warehouse_stock_holding_lines_holding_id_fkey FOREIGN KEY (holding_id) REFERENCES public.warehouse_stock_holdings(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holding_lines warehouse_stock_holding_lines_inventory_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_lines
    ADD CONSTRAINT warehouse_stock_holding_lines_inventory_receipt_id_fkey FOREIGN KEY (inventory_receipt_id) REFERENCES public.inventory_receipts(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holding_lines warehouse_stock_holding_lines_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_lines
    ADD CONSTRAINT warehouse_stock_holding_lines_item_id_fkey FOREIGN KEY (item_id) REFERENCES public.items(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holding_lines warehouse_stock_holding_lines_original_allocation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_lines
    ADD CONSTRAINT warehouse_stock_holding_lines_original_allocation_id_fkey FOREIGN KEY (original_allocation_id) REFERENCES public.inventory_receipt_locations(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holding_lines warehouse_stock_holding_lines_original_location_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_lines
    ADD CONSTRAINT warehouse_stock_holding_lines_original_location_id_fkey FOREIGN KEY (original_location_id) REFERENCES public.locations(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holding_positions warehouse_stock_holding_positions_holding_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_positions
    ADD CONSTRAINT warehouse_stock_holding_positions_holding_line_id_fkey FOREIGN KEY (holding_line_id) REFERENCES public.warehouse_stock_holding_lines(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holding_positions warehouse_stock_holding_positions_inventory_allocation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_positions
    ADD CONSTRAINT warehouse_stock_holding_positions_inventory_allocation_id_fkey FOREIGN KEY (inventory_allocation_id) REFERENCES public.inventory_receipt_locations(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holding_positions warehouse_stock_holding_positions_inventory_receipt_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_positions
    ADD CONSTRAINT warehouse_stock_holding_positions_inventory_receipt_id_fkey FOREIGN KEY (inventory_receipt_id) REFERENCES public.inventory_receipts(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holding_positions warehouse_stock_holding_positions_location_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_positions
    ADD CONSTRAINT warehouse_stock_holding_positions_location_id_fkey FOREIGN KEY (location_id) REFERENCES public.locations(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holding_transfers warehouse_stock_holding_transfers_holding_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_transfers
    ADD CONSTRAINT warehouse_stock_holding_transfers_holding_line_id_fkey FOREIGN KEY (holding_line_id) REFERENCES public.warehouse_stock_holding_lines(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holding_transfers warehouse_stock_holding_transfers_inventory_allocation_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_transfers
    ADD CONSTRAINT warehouse_stock_holding_transfers_inventory_allocation_id_fkey FOREIGN KEY (inventory_allocation_id) REFERENCES public.inventory_receipt_locations(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holding_transfers warehouse_stock_holding_transfers_transfer_out_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_transfers
    ADD CONSTRAINT warehouse_stock_holding_transfers_transfer_out_id_fkey FOREIGN KEY (transfer_out_id) REFERENCES public.transfer_outs(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holding_transfers warehouse_stock_holding_transfers_transfer_out_line_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holding_transfers
    ADD CONSTRAINT warehouse_stock_holding_transfers_transfer_out_line_id_fkey FOREIGN KEY (transfer_out_line_id) REFERENCES public.transfer_out_lines(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holdings warehouse_stock_holdings_cancelled_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holdings
    ADD CONSTRAINT warehouse_stock_holdings_cancelled_by_fkey FOREIGN KEY (cancelled_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: warehouse_stock_holdings warehouse_stock_holdings_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holdings
    ADD CONSTRAINT warehouse_stock_holdings_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: warehouse_stock_holdings warehouse_stock_holdings_hospital_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holdings
    ADD CONSTRAINT warehouse_stock_holdings_hospital_id_fkey FOREIGN KEY (hospital_id) REFERENCES public.hospitals(id) ON DELETE RESTRICT;


--
-- Name: warehouse_stock_holdings warehouse_stock_holdings_warehouse_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouse_stock_holdings
    ADD CONSTRAINT warehouse_stock_holdings_warehouse_id_fkey FOREIGN KEY (warehouse_id) REFERENCES public.warehouses(id) ON DELETE RESTRICT;


--
-- Name: warehouses warehouses_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouses
    ADD CONSTRAINT warehouses_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: warehouses warehouses_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.warehouses
    ADD CONSTRAINT warehouses_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: workflow_task_links workflow_task_links_delivery_offer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workflow_task_links
    ADD CONSTRAINT workflow_task_links_delivery_offer_id_fkey FOREIGN KEY (delivery_offer_id) REFERENCES public.delivery_request_offers(id) ON DELETE RESTRICT;


--
-- Name: workflow_task_links workflow_task_links_delivery_request_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workflow_task_links
    ADD CONSTRAINT workflow_task_links_delivery_request_id_fkey FOREIGN KEY (delivery_request_id) REFERENCES public.delivery_requests(id) ON DELETE RESTRICT;


--
-- Name: workflow_task_links workflow_task_links_sales_order_request_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workflow_task_links
    ADD CONSTRAINT workflow_task_links_sales_order_request_id_fkey FOREIGN KEY (sales_order_request_id) REFERENCES public.sales_order_requests(id) ON DELETE RESTRICT;


--
-- Name: workflow_task_links workflow_task_links_task_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.workflow_task_links
    ADD CONSTRAINT workflow_task_links_task_id_fkey FOREIGN KEY (task_id) REFERENCES public.tasks(id) ON DELETE RESTRICT;


--
-- PostgreSQL database dump complete
--

