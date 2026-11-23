"""Healthcare Sales PO export data, Facility Types and append-only DOE/penalties.

Additive, forward-only schema. Never posts DOE, changes quantities, seeds master
values, touches inventory or modifies the independent Sierra Life database.
"""
from pathlib import Path
import re
from alembic import op
import sqlalchemy as sa

revision = "20261122_0204_sales_doe"
down_revision = "20261122_0203_item_removal"
branch_labels = None
depends_on = None

NEW_COLUMNS = {'operations_order_lines': ['delivery_mode', 'facility_type_id'], 'sales_order_approval_lines': ['delivery_mode', 'facility_type_id']}
TABLE_COLUMNS = {'facility_types': {'id': {'type': 'BIGINT', 'nullable': False}, 'name': {'type': 'VARCHAR(120)', 'nullable': False}, 'description': {'type': 'TEXT', 'nullable': True}, 'is_active': {'type': 'BOOLEAN', 'nullable': False}, 'created_by_user_id': {'type': 'BIGINT', 'nullable': True}, 'updated_by_user_id': {'type': 'BIGINT', 'nullable': True}, 'created_at': {'type': 'TIMESTAMP WITH TIME ZONE', 'nullable': False}, 'updated_at': {'type': 'TIMESTAMP WITH TIME ZONE', 'nullable': False}}, 'sales_doe_entries': {'id': {'type': 'BIGINT', 'nullable': False}, 'doe_reference': {'type': 'VARCHAR(48)', 'nullable': False}, 'operations_order_id': {'type': 'BIGINT', 'nullable': False}, 'operations_order_line_id': {'type': 'BIGINT', 'nullable': False}, 'item_id': {'type': 'BIGINT', 'nullable': False}, 'quantity': {'type': 'BIGINT', 'nullable': False}, 'unit_price_difference': {'type': 'NUMERIC(18, 3)', 'nullable': False}, 'doe_value': {'type': 'NUMERIC(38, 3)', 'nullable': False}, 'effective_date': {'type': 'DATE', 'nullable': False}, 'remarks': {'type': 'TEXT', 'nullable': True}, 'submission_token': {'type': 'VARCHAR(64)', 'nullable': False}, 'payload_digest': {'type': 'VARCHAR(64)', 'nullable': False}, 'created_by': {'type': 'BIGINT', 'nullable': False}, 'created_at': {'type': 'TIMESTAMP WITH TIME ZONE', 'nullable': False}}, 'sales_doe_reversals': {'id': {'type': 'BIGINT', 'nullable': False}, 'doe_entry_id': {'type': 'BIGINT', 'nullable': False}, 'reason': {'type': 'TEXT', 'nullable': False}, 'submission_token': {'type': 'VARCHAR(64)', 'nullable': False}, 'payload_digest': {'type': 'VARCHAR(64)', 'nullable': False}, 'created_by': {'type': 'BIGINT', 'nullable': False}, 'created_at': {'type': 'TIMESTAMP WITH TIME ZONE', 'nullable': False}}, 'sales_po_penalties': {'id': {'type': 'BIGINT', 'nullable': False}, 'penalty_reference': {'type': 'VARCHAR(48)', 'nullable': False}, 'operations_order_id': {'type': 'BIGINT', 'nullable': False}, 'operations_order_line_id': {'type': 'BIGINT', 'nullable': True}, 'description': {'type': 'TEXT', 'nullable': False}, 'penalty_date': {'type': 'DATE', 'nullable': True}, 'remarks': {'type': 'TEXT', 'nullable': True}, 'submission_token': {'type': 'VARCHAR(64)', 'nullable': False}, 'payload_digest': {'type': 'VARCHAR(64)', 'nullable': False}, 'created_by': {'type': 'BIGINT', 'nullable': False}, 'created_at': {'type': 'TIMESTAMP WITH TIME ZONE', 'nullable': False}}, 'sales_po_penalty_corrections': {'id': {'type': 'BIGINT', 'nullable': False}, 'penalty_id': {'type': 'BIGINT', 'nullable': False}, 'version': {'type': 'BIGINT', 'nullable': False}, 'description': {'type': 'TEXT', 'nullable': False}, 'penalty_date': {'type': 'DATE', 'nullable': True}, 'remarks': {'type': 'TEXT', 'nullable': True}, 'reason': {'type': 'TEXT', 'nullable': False}, 'submission_token': {'type': 'VARCHAR(64)', 'nullable': False}, 'payload_digest': {'type': 'VARCHAR(64)', 'nullable': False}, 'created_by': {'type': 'BIGINT', 'nullable': False}, 'created_at': {'type': 'TIMESTAMP WITH TIME ZONE', 'nullable': False}}}
TABLE_CONSTRAINTS = {'facility_types': ['ck_facility_types_description_length', 'ck_facility_types_name_trimmed'], 'sales_doe_entries': ['ck_sales_doe_exact_value', 'ck_sales_doe_finite_rate', 'ck_sales_doe_positive_quantity', 'fk_sales_doe_line_order', 'uq_sales_doe_actor_token', 'uq_sales_doe_reference'], 'sales_doe_reversals': ['ck_sales_doe_reversal_reason', 'uq_sales_doe_reversal_actor_token', 'uq_sales_doe_reversal_entry'], 'sales_po_penalties': ['ck_sales_penalty_description', 'fk_sales_penalty_line_order', 'uq_sales_penalty_actor_token', 'uq_sales_penalty_reference'], 'sales_po_penalty_corrections': ['ck_sales_penalty_correction_text', 'ck_sales_penalty_correction_version', 'uq_sales_penalty_correction_actor_token', 'uq_sales_penalty_correction_version']}
TABLE_INDEXES = {'facility_types': ['ix_facility_types_active_name', 'uq_facility_types_name_ci'], 'sales_doe_entries': ['ix_sales_doe_line_created'], 'sales_doe_reversals': [], 'sales_po_penalties': ['ix_sales_penalty_order_line'], 'sales_po_penalty_corrections': []}
IMMUTABLE_TABLES = ("sales_doe_entries", "sales_doe_reversals", "sales_po_penalties", "sales_po_penalty_corrections")


def _sql():
    return (Path(__file__).resolve().parents[1] / "schema" / "sales_po_doe_0204.sql").read_text(encoding="utf-8")


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    required = {"apex_database_identity", "users", "items", "operations_orders", "operations_order_lines", "sales_order_approval_lines"}
    if missing := required - tables:
        return ["Required Healthcare Sales PO tables are missing: " + ", ".join(sorted(missing))]
    identity = connection.execute(sa.text("SELECT workspace,instance_id FROM public.apex_database_identity WHERE id=1")).one_or_none()
    if not identity or identity.workspace != "healthcare" or identity.instance_id is None:
        return ["0204 requires the identified Sierra Healthcare database."]
    if "alembic_version_life" in tables:
        return ["A Sierra Life migration marker exists in this target; no Sales PO changes are allowed."]
    columns = {t: {c["name"]: c for c in inspector.get_columns(t,schema="public")} for t in NEW_COLUMNS}
    if not applied:
        if set(TABLE_COLUMNS) & tables or any(set(names) & set(columns[table]) for table,names in NEW_COLUMNS.items()):
            return ["0204 objects already exist before the recorded revision. Inspect the sanitized status; do not stamp or repeat unknown changes."]
        return []
    problems = []
    for table, expected in TABLE_COLUMNS.items():
        if table not in tables:
            problems.append("Missing 0204 table: " + table)
            continue
        actual = {c["name"]:c for c in inspector.get_columns(table,schema="public")}
        for name, spec in expected.items():
            column = actual.get(name)
            if column is None:
                problems.append("Missing 0204 column: " + table + "." + name)
            elif re.sub(r"\s+", "", str(column["type"].compile(dialect=connection.dialect)).upper()) != re.sub(r"\s+", "", spec["type"].upper()) or column["nullable"] != spec["nullable"]:
                problems.append("Unexpected 0204 column type/nullability: " + table + "." + name)
        checks = {c["name"] for c in inspector.get_check_constraints(table,schema="public")}
        unique = {c["name"] for c in inspector.get_unique_constraints(table,schema="public")}
        foreign = {c["name"] for c in inspector.get_foreign_keys(table,schema="public")}
        pk = {inspector.get_pk_constraint(table,schema="public").get("name")}
        if missing := set(TABLE_CONSTRAINTS[table]) - checks - unique - foreign - pk:
            problems.append("Missing 0204 constraints: " + table + ": " + ", ".join(sorted(missing)))
        if missing := set(TABLE_INDEXES[table]) - {c["name"] for c in inspector.get_indexes(table,schema="public")}:
            problems.append("Missing 0204 indexes: " + table + ": " + ", ".join(sorted(missing)))
    for table, names in NEW_COLUMNS.items():
        for name in names:
            if name not in columns[table]:problems.append("Missing Sales PO field: " + table + "." + name)
        fks = {tuple(c["constrained_columns"]):c for c in inspector.get_foreign_keys(table,schema="public")}
        fk = fks.get(("facility_type_id",), {})
        if fk.get("referred_table") != "facility_types" or fk.get("options",{}).get("ondelete") != "RESTRICT":
            problems.append("Missing canonical Facility Type relationship: " + table)
    triggers = set(connection.execute(sa.text("""SELECT c.relname,t.tgname FROM pg_trigger t
        JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')
          AND t.tgqual IS NULL AND t.tgnargs=0""")).all())
    expected_triggers = {(name, "trg_sales_fulfillment_evidence_0204") for name in IMMUTABLE_TABLES}
    expected_triggers |= {("sales_doe_entries", "trg_sales_doe_identity_0204"), ("operations_order_lines", "trg_sales_doe_identity_0204")}
    for table,name in expected_triggers:
        if (table,name) not in triggers:problems.append("Missing Sales PO evidence guard: " + table + "." + name)
    for name, body in re.findall(r"CREATE OR REPLACE FUNCTION public\.(\w+)\([^;]*?AS \$\$(.*?)\$\$", _sql(), re.S):
        actual = connection.scalar(sa.text("SELECT p.prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname=:name"), {"name":name})
        if not isinstance(actual,str) or actual.strip() != body.strip():
            problems.append("Reviewed Sales PO evidence function differs: " + name)
    return problems


def upgrade():
    connection = op.get_bind()
    if problems := precheck(connection, applied=False):
        raise RuntimeError("0204 Healthcare Sales PO precheck failed: " + " ".join(problems))
    blocks = re.findall(r"DO \$migration0204\$.*?END \$migration0204\$;", _sql(), re.S)
    if len(blocks) != 24:
        raise RuntimeError("The reviewed 0204 schema statements are incomplete; no change was applied.")
    op.execute("SET LOCAL search_path TO public")
    for block in blocks:op.execute(block)
    if problems := precheck(connection, applied=True):
        raise RuntimeError("0204 Healthcare Sales PO verification failed: " + " ".join(problems))


def downgrade():
    raise RuntimeError("0204 is forward-only. DOE, penalties and Facility Type history must not be discarded.")
