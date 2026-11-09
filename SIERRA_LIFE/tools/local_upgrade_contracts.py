"""Reviewed local catch-up contracts for 0102 -> 0132, not new migrations.

Historical migration scripts stay byte-for-byte unchanged. In particular 0103
retains two legacy tables by renaming them, and refuses populated legacy
workflows, except intact Delivery Request task links reviewed by the scoped
history-retention policy. Nothing here stamps, drops, or converts business rows.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
import sqlalchemy as sa

import compat_0102_task_history as retained_history

BASE = "20261026_0102"
COMPAT = "20261027_0103_compat"
FLOW = "20261027_0104_flow"
EMAIL = "20261028_0105_email_suggest"
CONFIRM = "20261028_0106_confirm"
RESPONSE = "20261028_0107_response"
CELIAC = "20261030_0113_celiac"
SMART_IMPORT = "20261030_0114_smart_import"
TASK_ASSIGNMENTS = "20261101_0117_task_assignees"
DELIVERY_LOCATION = "20261101_0118_delivery_location"
FACTORY_PROCUREMENT = "20261101_0119_factory"
SIERRA_RESTORATION = "20261102_0120_sierra"
FACTORY_INTERNAL = "20261102_0121_factory"
FACTORY_REQUESTER = "20261102_0122_requester"
PERSONAL_TABLES = "20261103_0125_personal"
READY_TO_SHIP = "20261103_0126_ready"
READY_ITEMS = "20261103_0127_ready_items"
WORKSPACES = "20261103_0128_workspaces"
DISPATCH_BATCHES = "20261103_0129_batches"
TABLE_DESIGNER = "20261103_0131_designer"
DRQ_APPROVAL = "20261104_0132_drq_approval"
STOCK_PLANNING = "20261104_0133_stock_planning"
WORKFLOW = "20261104_0134_workflow"
PO_CONTROLS = "20261105_0137_po_closed"
LINE_CANCELLATION = "20261105_0138_line_cancelled"
INTERCOMPANY = '20261107_0147_intercompany'
INTERCOMPANY_PEER = '20261107_0147_peer'
INTERCOMPANY_QUEUE = '20261107_0147_queue'
TARGET = INTERCOMPANY_QUEUE
REVIEWED_CHAIN = (BASE, COMPAT, FLOW, EMAIL, CONFIRM, RESPONSE, CELIAC, SMART_IMPORT, TASK_ASSIGNMENTS, DELIVERY_LOCATION, FACTORY_PROCUREMENT, SIERRA_RESTORATION, FACTORY_INTERNAL, FACTORY_REQUESTER, PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)
RENAMES = {
    "delivery_replacement_groups": "legacy_0102_delivery_replacement_groups",
    "delivery_replacement_mappings": "legacy_0102_delivery_replacement_mappings",
}
SOURCE_HASHES = {
    '20261107_0147_queue.py': '74198bfe4ecdeb741b441943387d5b37623ea24d1b51f23f664e9a366d5196b4',
    '20261107_0147_peer.py': '42337f4ae4a7234c39a34d860c30dad088e4ed5e3ef9e98963e878012bfd7db2',
    '20261107_0147_intercompany.py': '7974f10a66cae94289b49a7317f309822c25df1df5ee2e6995910985b1a8af81',
    "20261105_0138_line_cancelled.py": "67a88b5074739e1704ed0afd3bba43ec7f488be92299407517f9af3f18a7d75f",
    "20261105_0137_po_closed.py": "296c6c718891334bbdc909bebcfcea79ce66b48409239af97807f6dbf0d1ee45",
    "20261104_0134_workflow.py": "ca7e9cbc696a07cdde99bb1cf0afddda11360b5e2551e7a70a76540d965b7acc",
    "20261104_0133_stock_planning.py": "ee78459a4391a1aaafb6a91a05b7570dce175b8a213ab24a7c0feeb6a814a387",
    "20261104_0132_drq_approval.py": "e3862e9130547552c8153de1b70b0e029771ea1d3345127c32b75a246433035e",
    '20261103_0131_table_designer.py': '647dd5678873871a12446cc477f5c018bac971cda31a73d60a26213253b558ca',
    '20261103_0129_dispatch_batches.py': 'cc756171767e85ace7bbaa79594144039d5df99f06fd3dd34b0f2609ffdd7cea',
    '20261103_0128_workspaces.py': 'c265882ce63f82f360c04e11a55ad3a62a277edb384e38662b654ada384f6a9b',
    '20261103_0127_ready_items.py': 'a0e9ccdda8a1ace5c286251f6e4e8bf154c9af7aa5d8c64cd0b2dc7e55548b44',
    '20261103_0126_ready_to_ship.py': '10693523f13742e30a97cc01c9686ba7d82553e1177f27a01e41910df2a72216',
    '20261103_0125_personal_table_layouts.py': '0cb66856afc0e897c98f5d363d7a746799f0bc349dc8939b7639ce8d3425b1b5',
    "20261102_0122_requester_approval.py": "89d4fe83a46d8ece3ef9bed609582412440dfb873088fb4a817144886c8444c9",
    "20261102_0121_factory_internal.py": "2c1d6728499754bc603d7532c77996272169a69d0c906f3e8887f2b07c94b333",
    "20261102_0120_sierra_restoration.py": "89affd21bbf5c9c96c92815baf96909486d4fe8819851d76d2de380155d02d64",
    "20261101_0119_factory_procurement.py": "655b83b955a4ddd4bdd7718752ce1407aea06067f82cb7f24da749e88ee37d46",
    "20261101_0118_delivery_location.py": "1afc84dce96a110219f3aa3e725fe3cc2efaeb1d22df48b1288e6f7987db5fc7",
    "20261101_0117_task_assignees.py": "eda82a3841822e0573bf122a5bd1bc2d4dcde017297aaca07e48fa0eef070aac",
    "20261030_0114_smart_import.py": "c8c20e2722c84dc45fd691e6af481a0993162949c108b2cc481ff9ef2bd6976e",
    "20261030_0113_celiac_requests.py": "7dedd191dec4dff6161bfaff94696f97422d9965f521e04050b2624426459b16",
    "20261028_0107_response.py": "84ca313625549ffa593c9b19c20f715b35500534498d92a6a6a6562f83538f71",
    "20261026_0102_local_workflows_and_experience.py": "626e6131773a6bfb6d9dc06f9bb86b69d682db65f7d5e1ba8900ec239a7a69b6",
    "20261027_0103_compat.py": "becf177dc7ef4f5730863617003317ff83953ed4a0cb6ad4f9d9a74a36b0c233",
    "20261027_0104_flow_collective_replies.py": "fa6ec1f1b0e3ac37a06ee07b7ede5998a39c6bf3394a879ffc8b9e368933889e",
    "20261028_0105_email_suggest.py": "fd118e1d6fd8e24dc32fa68196f8f9822530f7052d9c13fe041bf182c123d058",
    "20261028_0106_confirm.py": "b8f396294ea7a4f4e5001bf5600ecfb23fc8a274d738286f89fb1d3fb1bfbae4",
}

CELIAC_NEW_TABLES = frozenset({"sales_areas"})
CELIAC_ADDITIONS = {
    "operations_order_lines": {"area_id": "BIGINT"},
    "delivery_requests": {
        "celiac_area_id": "BIGINT", "hospital_name": "VARCHAR(300)",
        "number_of_meals": "BIGINT", "replacement_allowed": "BOOLEAN",
        "celiac_submission_key": "VARCHAR(36)",
    },
}

SMART_IMPORT_NEW_TABLES = frozenset({"operations_po_import_changes"})
SMART_IMPORT_ADDITIONS = {
    "operations_opening_import_batches": {
        "comparison_version": ("INTEGER", False),
        "compared_at": ("TIMESTAMP WITH TIME ZONE", True),
    },
    "operations_opening_import_rows": {
        "operations_order_id": ("BIGINT", True),
        "expected_record_hash": ("VARCHAR(64)", True),
        "proposal_hash": ("VARCHAR(64)", True),
    },
}
SMART_IMPORT_CHANGE_COLUMNS = {
    "id": ("BIGINT", False), "batch_id": ("BIGINT", False),
    "stage_row_id": ("BIGINT", False), "operations_order_id": ("BIGINT", False),
    "operations_line_id": ("BIGINT", False), "field_name": ("VARCHAR(64)", False),
    "column_label": ("VARCHAR(120)", False), "value_type": ("VARCHAR(16)", False),
    "change_type": ("VARCHAR(24)", False), "old_value": ("TEXT", True),
    "new_value": ("TEXT", True), "created_at": ("TIMESTAMP WITH TIME ZONE", False),
    "applied_by": ("BIGINT", True), "applied_at": ("TIMESTAMP WITH TIME ZONE", True),
}

TASK_ASSIGNMENT_NEW_TABLES = frozenset({"task_assignments"})
TASK_ASSIGNMENT_COLUMNS = {
    "id": ("BIGINT", False), "task_id": ("BIGINT", False),
    "user_id": ("BIGINT", False), "assigned_by_user_id": ("BIGINT", False),
    "assigned_at": ("TIMESTAMP WITH TIME ZONE", False),
    "removed_by_user_id": ("BIGINT", True), "removed_at": ("TIMESTAMP WITH TIME ZONE", True),
}
# PostgreSQL preserves prosrc; whitespace normalization ignores source indentation
# while still detecting a disabled/no-op or changed trigger implementation.
TASK_ASSIGNMENT_FUNCTION_HASHES = {
    "apex_task_seed_assignment": "de74e40549a7e421dd259eaa717bcdf167fdaa627fc731e2e75671fbb7d71131",
    "apex_task_project_assignee": "2c26cae8cb43902ed42b4d3e24edb5c1490943c36e1e5b09c9fccd5cccfea23d",
    "apex_task_guard_projection": "1e25991d6602c615389ff04bd6156d02c4bf495a78406413e3afefcb1c18d0d8",
    "apex_task_require_assignment": "588ad0f4015abcf78ea9ecaa060eeab8abcb8be3f2faa5fe8665488929353100",
}

# Frozen from the CREATE TABLE statements of the authentic 0103 migration.
COMPAT_TABLES = {'sales_order_approvals': {'columns': {'id': {'type': 'BIGINT', 'nullable': False},
                                       'request_ref': {'type': 'VARCHAR(32)', 'nullable': False},
                                       'requester_id': {'type': 'BIGINT', 'nullable': False},
                                       'submission_token': {'type': 'VARCHAR(64)', 'nullable': False},
                                       'payload_digest': {'type': 'VARCHAR(64)', 'nullable': False},
                                       'po_number': {'type': 'VARCHAR(120)', 'nullable': False},
                                       'status': {'type': 'VARCHAR(16)', 'nullable': False},
                                       'version': {'type': 'INTEGER', 'nullable': False},
                                       'operations_order_id': {'type': 'BIGINT', 'nullable': True},
                                       'po_type_id': {'type': 'BIGINT', 'nullable': True},
                                       'supervisor_user_id': {'type': 'BIGINT', 'nullable': True},
                                       'salesman_user_id': {'type': 'BIGINT', 'nullable': False},
                                       'area': {'type': 'VARCHAR(180)', 'nullable': True},
                                       'hospital': {'type': 'VARCHAR(300)', 'nullable': True},
                                       'hospital_internal_po': {'type': 'VARCHAR(180)', 'nullable': True},
                                       'tender': {'type': 'VARCHAR(180)', 'nullable': True},
                                       'moh_code': {'type': 'VARCHAR(160)', 'nullable': True},
                                       'hospital_code': {'type': 'VARCHAR(160)', 'nullable': True},
                                       'remarks': {'type': 'TEXT', 'nullable': True},
                                       'reviewed_by_user_id': {'type': 'BIGINT', 'nullable': True},
                                       'reviewed_at': {'type': 'TIMESTAMP WITH TIME ZONE', 'nullable': True},
                                       'review_remarks': {'type': 'TEXT', 'nullable': True},
                                       'created_at': {'type': 'TIMESTAMP WITH TIME ZONE', 'nullable': False}},
                           'foreign_keys': [(('requester_id',), 'users', ('id',)),
                                            (('operations_order_id',), 'operations_orders', ('id',)),
                                            (('po_type_id',), 'po_types', ('id',)),
                                            (('supervisor_user_id',), 'users', ('id',)),
                                            (('salesman_user_id',), 'users', ('id',)),
                                            (('reviewed_by_user_id',), 'users', ('id',))],
                           'constraints': ['uq_sales_approval_submit',
                                           'uq_sales_approval_ref',
                                           'ck_sales_approval_status']},
 'sales_order_approval_lines': {'columns': {'id': {'type': 'BIGINT', 'nullable': False},
                                            'approval_id': {'type': 'BIGINT', 'nullable': False},
                                            'position': {'type': 'INTEGER', 'nullable': False},
                                            'item_id': {'type': 'BIGINT', 'nullable': False},
                                            'quantity': {'type': 'BIGINT', 'nullable': False},
                                            'schedule_date': {'type': 'DATE', 'nullable': True},
                                            'price_wo_vat': {'type': 'NUMERIC(18, 3)', 'nullable': True},
                                            'vat_rate': {'type': 'INTEGER', 'nullable': True},
                                            'operations_order_line_id': {'type': 'BIGINT', 'nullable': True}},
                                'foreign_keys': [(('approval_id',), 'sales_order_approvals', ('id',)),
                                                 (('item_id',), 'items', ('id',)),
                                                 (('operations_order_line_id',),
                                                  'operations_order_lines',
                                                  ('id',))],
                                'constraints': ['uq_sales_approval_line_position', 'ck_sales_approval_line_qty']},
 'delivery_offer_revisions': {'columns': {'id': {'type': 'BIGINT', 'nullable': False},
                                          'offer_id': {'type': 'BIGINT', 'nullable': False},
                                          'version': {'type': 'INTEGER', 'nullable': False},
                                          'event': {'type': 'VARCHAR(32)', 'nullable': False},
                                          'status': {'type': 'VARCHAR(32)', 'nullable': False},
                                          'actor_id': {'type': 'BIGINT', 'nullable': False},
                                          'remarks': {'type': 'TEXT', 'nullable': True},
                                          'warehouse_remarks': {'type': 'TEXT', 'nullable': True},
                                          'created_at': {'type': 'TIMESTAMP WITH TIME ZONE', 'nullable': False}},
                              'foreign_keys': [(('offer_id',), 'delivery_request_offers', ('id',)),
                                               (('actor_id',), 'users', ('id',))],
                              'constraints': ['uq_delivery_revision_version']},
 'delivery_replacement_groups': {'columns': {'id': {'type': 'BIGINT', 'nullable': False},
                                             'offer_id': {'type': 'BIGINT', 'nullable': False},
                                             'version': {'type': 'INTEGER', 'nullable': False},
                                             'position': {'type': 'INTEGER', 'nullable': False},
                                             'operations_order_id': {'type': 'BIGINT', 'nullable': False},
                                             'confirmed_by_user_id': {'type': 'BIGINT', 'nullable': False},
                                             'equivalence_remarks': {'type': 'TEXT', 'nullable': False},
                                             'created_at': {'type': 'TIMESTAMP WITH TIME ZONE',
                                                            'nullable': False}},
                                 'foreign_keys': [(('offer_id',), 'delivery_request_offers', ('id',)),
                                                  (('operations_order_id',), 'operations_orders', ('id',)),
                                                  (('confirmed_by_user_id',), 'users', ('id',))],
                                 'constraints': ['uq_delivery_replacement_group_position']},
 'delivery_offer_revision_lines': {'columns': {'id': {'type': 'BIGINT', 'nullable': False},
                                               'revision_id': {'type': 'BIGINT', 'nullable': False},
                                               'request_line_id': {'type': 'BIGINT', 'nullable': False},
                                               'disposition': {'type': 'VARCHAR(24)', 'nullable': False},
                                               'original_qty': {'type': 'BIGINT', 'nullable': False},
                                               'physical_qty': {'type': 'BIGINT', 'nullable': False},
                                               'unable_remark': {'type': 'TEXT', 'nullable': True}},
                                   'foreign_keys': [(('revision_id',), 'delivery_offer_revisions', ('id',)),
                                                    (('request_line_id',), 'delivery_request_lines', ('id',))],
                                   'constraints': ['uq_delivery_revision_line']},
 'delivery_replacement_items': {'columns': {'id': {'type': 'BIGINT', 'nullable': False},
                                            'group_id': {'type': 'BIGINT', 'nullable': False},
                                            'item_id': {'type': 'BIGINT', 'nullable': False},
                                            'quantity': {'type': 'BIGINT', 'nullable': False}},
                                'foreign_keys': [(('group_id',), 'delivery_replacement_groups', ('id',)),
                                                 (('item_id',), 'items', ('id',))],
                                'constraints': ['uq_delivery_group_item', 'ck_delivery_group_item_qty']},
 'delivery_replacement_originals': {'columns': {'id': {'type': 'BIGINT', 'nullable': False},
                                                'group_id': {'type': 'BIGINT', 'nullable': False},
                                                'request_line_id': {'type': 'BIGINT', 'nullable': False},
                                                'qty_to_satisfy': {'type': 'BIGINT', 'nullable': False}},
                                    'foreign_keys': [(('group_id',), 'delivery_replacement_groups', ('id',)),
                                                     (('request_line_id',), 'delivery_request_lines', ('id',))],
                                    'constraints': ['uq_delivery_group_original',
                                                    'ck_delivery_group_original_qty']},
 'delivery_offer_revision_allocations': {'columns': {'id': {'type': 'BIGINT', 'nullable': False},
                                                     'revision_line_id': {'type': 'BIGINT', 'nullable': False},
                                                     'item_id': {'type': 'BIGINT', 'nullable': False},
                                                     'inventory_receipt_id': {'type': 'BIGINT', 'nullable': False},
                                                     'inventory_allocation_id': {'type': 'BIGINT',
                                                                                 'nullable': False},
                                                     'location_id': {'type': 'BIGINT', 'nullable': False},
                                                     'quantity': {'type': 'BIGINT', 'nullable': False}},
                                         'foreign_keys': [(('revision_line_id',),
                                                           'delivery_offer_revision_lines',
                                                           ('id',)),
                                                          (('item_id',), 'items', ('id',)),
                                                          (('inventory_receipt_id',),
                                                           'inventory_receipts',
                                                           ('id',)),
                                                          (('inventory_allocation_id',),
                                                           'inventory_receipt_locations',
                                                           ('id',)),
                                                          (('location_id',), 'locations', ('id',))],
                                         'constraints': ['ck_delivery_revision_allocation_qty']},
 'delivery_replacement_mappings': {'columns': {'id': {'type': 'BIGINT', 'nullable': False},
                                               'original_id': {'type': 'BIGINT', 'nullable': False},
                                               'replacement_id': {'type': 'BIGINT', 'nullable': False},
                                               'physical_qty': {'type': 'BIGINT', 'nullable': False},
                                               'satisfied_qty': {'type': 'BIGINT', 'nullable': False}},
                                   'foreign_keys': [(('original_id',), 'delivery_replacement_originals', ('id',)),
                                                    (('replacement_id',), 'delivery_replacement_items', ('id',))],
                                   'constraints': ['uq_delivery_group_mapping', 'ck_delivery_group_mapping_qty']}}


def verify_source_files(root):
    for name, expected in SOURCE_HASHES.items():
        path = Path(root) / "migrations" / "versions" / name
        if not path.is_file() or hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != expected:
            raise ValueError("Missing or changed authentic migration: " + name +
                             ". Use one complete source version; do not stamp or mix migrations.")


def _matches_type(actual, expected):
    # PostgreSQL reflection uses TIMESTAMP(timezone=True), not a literal SQL name.
    if expected == "TIMESTAMP WITH TIME ZONE":
        return isinstance(actual, sa.DateTime) and bool(actual.timezone)
    return str(actual).upper() == expected.upper()


def compat_postcheck(connection, history):
    """Check the retained compatibility schema after 0103 (or later)."""
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    problems = []
    migration = history.get_revision(COMPAT).module
    for name in migration.LEGACY_BUSINESS_TABLES:
        retained = RENAMES.get(name, name)
        if retained not in tables:
            problems.append("Retained legacy table missing: " + retained)
    for name, contract in COMPAT_TABLES.items():
        if name not in tables:
            problems.append("Compatibility table missing: " + name)
            continue
        columns = {c["name"]: c for c in inspector.get_columns(name, schema="public")}
        for field, expected in contract["columns"].items():
            actual = columns.get(field)
            if actual is None or not _matches_type(actual["type"], expected["type"]):
                problems.append("Missing/wrong type: " + name + "." + field)
            elif bool(actual.get("nullable", True)) != expected["nullable"]:
                problems.append("Wrong nullability: " + name + "." + field)
        if not columns.get("id", {}).get("identity"):
            problems.append("BIGINT identity generator missing: " + name)
        if inspector.get_pk_constraint(name, schema="public").get("constrained_columns") != ["id"]:
            problems.append("Canonical primary key missing: " + name)
        fks = inspector.get_foreign_keys(name, schema="public")
        for source, target, target_cols in contract["foreign_keys"]:
            if not any(tuple(f.get("constrained_columns", ())) == source and
                       f.get("referred_table") == target and
                       f.get("referred_schema") in (None, "public") and
                       tuple(f.get("referred_columns", ())) == target_cols for f in fks):
                problems.append("Canonical foreign key missing: " + name + "." + ",".join(source))
        names = {c["name"] for c in inspector.get_check_constraints(name, schema="public")}
        names.update(c["name"] for c in inspector.get_unique_constraints(name, schema="public"))
        if set(contract["constraints"]) - names:
            problems.append("Compatibility constraints missing: " + name)
    for name, fields in {
        "delivery_request_offers": {"version": "INTEGER", "change_request_remarks": "TEXT"},
        "user_dashboard_layouts": {"ui_preferences": "JSONB"},
    }.items():
        actual = {c["name"]: c for c in inspector.get_columns(name, schema="public")} if name in tables else {}
        for field, kind in fields.items():
            if field not in actual or not _matches_type(actual[field]["type"], kind):
                problems.append("Compatibility column missing/wrong: " + name + "." + field)
    if "delivery_request_offers" in tables:
        unique = inspector.get_unique_constraints("delivery_request_offers", schema="public")
        if not any(u.get("column_names") == ["delivery_request_id"] for u in unique):
            problems.append("Canonical one-offer-per-request uniqueness missing.")
    # The original legacy columns and their table identities must stay retained.
    for old, retained in RENAMES.items():
        if retained in tables:
            actual = {c["name"] for c in inspector.get_columns(retained, schema="public")}
            if migration.REQUIRED_COLUMNS[old] - actual:
                problems.append("Retained legacy columns missing: " + retained)
    return problems


def revision_postcheck(connection, history, revision):
    if revision.revision == COMPAT:
        return compat_postcheck(connection, history)
    if revision.revision == CELIAC:
        return celiac_precheck(connection, applied=True)
    if revision.revision == SMART_IMPORT:
        return smart_import_precheck(connection, applied=True)
    if revision.revision == TASK_ASSIGNMENTS:
        return task_assignees_precheck(connection, applied=True, verify_backfill=True)
    if revision.revision == DELIVERY_LOCATION:
        return delivery_location_precheck(connection, history, applied=True, verify_empty=True)
    if revision.revision == FACTORY_PROCUREMENT:
        #0120 intentionally restores existing routes/issued versions. Its exact
        #before/after proof replaces119's one-time all-INTERNATIONAL backfill.
        return factory_procurement_precheck(connection, history, applied=True,
                                            verify_backfill=TARGET == FACTORY_PROCUREMENT,
                                            local_dispatch=TARGET in (FACTORY_INTERNAL, FACTORY_REQUESTER, PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE))
    if revision.revision == SIERRA_RESTORATION:
        return revision.module.precheck(connection, applied=True, verify_backfill=True)
    if revision.revision == FACTORY_REQUESTER:
        return revision.module.precheck(connection, applied=True, verify_empty=True)
    if revision.revision == PERSONAL_TABLES:
        return revision.module.precheck(connection, applied=True, verify_empty=True)
    if revision.revision == READY_TO_SHIP:
        return revision.module.precheck(connection, applied=True, verify_backfill=True)
    if revision.revision == WORKSPACES:
        return revision.module.precheck(connection, applied=True, verify_backfill=True)
    if revision.revision == TABLE_DESIGNER:
        return revision.module.precheck(connection, applied=True, verify_backfill=True)
    if revision.revision in (READY_ITEMS, DISPATCH_BATCHES):
        return revision.module.precheck(connection, applied=True, verify_legacy_null=True)
    if revision.revision == FACTORY_INTERNAL:
        problems = revision.module.precheck(connection, applied=True, verify_backfill=True)
        problems.extend(factory_internal_catalog_problems(connection, history))
        return problems
    if revision.revision == RESPONSE and TARGET in (FACTORY_PROCUREMENT, SIERRA_RESTORATION, FACTORY_INTERNAL, FACTORY_REQUESTER, PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE):
        return _retained_response_problems(revision.module.precheck(connection, applied=True))
    return revision.module.precheck(connection, applied=True)


def celiac_precheck(connection, *, applied):
    """Validate the reviewed additive 0113 relationships without writing data."""
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    problems = []
    if not applied:
        if CELIAC_NEW_TABLES.intersection(tables):
            problems.append("Future 0113 Sales Area table exists under an earlier revision.")
        for table, expected in CELIAC_ADDITIONS.items():
            if table in tables:
                columns = {c["name"] for c in inspector.get_columns(table, schema="public")}
                if columns.intersection(expected):
                    problems.append("Future 0113 columns exist under an earlier revision: " + table)
        if "delivery_requests" in tables and connection.execute(sa.text(
                "SELECT count(*) FROM public.delivery_requests WHERE request_type = 'CELIAC'"
        )).scalar_one():
            problems.append("Existing Celiac requests need a reviewed lineage conversion before 0113; no request was changed.")
        return problems
    if "sales_areas" not in tables:
        return ["0113 Sales Area table is missing."]
    area_columns = {c["name"]: c for c in inspector.get_columns("sales_areas", schema="public")}
    for field, kind in {"id": "BIGINT", "name": "VARCHAR(180)"}.items():
        column = area_columns.get(field)
        if column is None or not _matches_type(column["type"], kind) or column.get("nullable", True):
            problems.append("Missing/wrong 0113 column: sales_areas." + field)
    if not area_columns.get("id", {}).get("identity"):
        problems.append("Sales Area BIGINT identity is missing.")
    if inspector.get_pk_constraint("sales_areas", schema="public").get("constrained_columns") != ["id"]:
        problems.append("Sales Area canonical primary key is missing.")
    area_indexes = inspector.get_indexes("sales_areas", schema="public")
    if not any(i.get("name") == "uq_sales_areas_name_ci" and i.get("unique") for i in area_indexes):
        problems.append("Sales Area case-insensitive uniqueness is missing.")
    if "ck_sales_areas_name" not in {c["name"] for c in inspector.get_check_constraints("sales_areas", schema="public")}:
        problems.append("Sales Area name validation is missing.")
    for table, expected in CELIAC_ADDITIONS.items():
        if table not in tables:
            problems.append("Required 0113 parent table missing: " + table)
            continue
        columns = {c["name"]: c for c in inspector.get_columns(table, schema="public")}
        for field, kind in expected.items():
            column = columns.get(field)
            if column is None or not _matches_type(column["type"], kind) or not column.get("nullable", True):
                problems.append("Missing/wrong 0113 column: " + table + "." + field)
        area_fk = "area_id" if table == "operations_order_lines" else "celiac_area_id"
        fks = inspector.get_foreign_keys(table, schema="public")
        if not any(f.get("constrained_columns") == [area_fk] and f.get("referred_table") == "sales_areas"
                   and f.get("referred_columns") == ["id"] and f.get("referred_schema") in (None, "public")
                   and f.get("options", {}).get("ondelete") == "RESTRICT" for f in fks):
            problems.append("Canonical 0113 Area foreign key missing: " + table)
    if "delivery_requests" in tables:
        uniques = inspector.get_unique_constraints("delivery_requests", schema="public")
        if not any(u.get("column_names") == ["requested_by_user_id", "celiac_submission_key"] for u in uniques):
            problems.append("Celiac submission idempotency constraint is missing.")
        checks = {c["name"]: c.get("sqltext", "") for c in inspector.get_check_constraints("delivery_requests", schema="public")}
        check = checks.get("ck_delivery_requests_celiac_fields", "")
        if not all(field in check for field in ("celiac_area_id", "hospital_name", "number_of_meals", "replacement_allowed", "celiac_submission_key", "request_mode")):
            problems.append("Celiac required-field/mode validation constraint is missing.")
    expected_indexes = {
        "operations_order_lines": ("ix_operations_lines_area_type_order", ["area_id", "po_type_id", "is_active", "operations_order_id", "id"]),
        "delivery_requests": ("ix_delivery_requests_celiac_area_created", ["celiac_area_id", "created_at", "id"]),
    }
    for table, (name, columns) in expected_indexes.items():
        if table in tables and not any(i.get("name") == name and i.get("column_names") == columns
                                      for i in inspector.get_indexes(table, schema="public")):
            problems.append("Celiac query index is missing: " + name)
    # Detect disabled or disconnected trigger definitions as well as data drift.
    trigger_ok = connection.execute(sa.text(
        "SELECT EXISTS (SELECT 1 FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
        "JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_proc p ON p.oid=t.tgfoid "
        "WHERE n.nspname='public' AND c.relname='operations_order_lines' "
        "AND t.tgname='trg_operations_sales_area' AND NOT t.tgisinternal "
        "AND t.tgenabled IN ('O','A') AND p.proname='apex_sync_sales_area')"
    )).scalar_one()
    if not trigger_ok:
        problems.append("Sales Order Area synchronization trigger is missing or disabled.")
    if not problems:
        mismatch = connection.execute(sa.text(
            "SELECT count(*) FROM public.operations_order_lines line "
            "LEFT JOIN public.sales_areas area ON area.id=line.area_id "
            "WHERE CASE WHEN line.area IS NULL OR length(btrim(line.area))=0 "
            "THEN line.area_id IS NOT NULL ELSE area.id IS NULL "
            "OR lower(btrim(line.area)) <> lower(area.name) END"
        )).scalar_one()
        if mismatch:
            problems.append("Sales Order Area identity is inconsistent with existing source values.")
    return problems


def smart_import_precheck(connection, *, applied):
    """Check the additive 0114 preview/audit contract without changing records."""
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    problems = []
    parents = ("operations_opening_import_batches", "operations_opening_import_rows",
               "operations_orders", "operations_order_lines", "users")
    for table in parents:
        if table not in tables:
            problems.append("Required 0114 parent table is missing: " + table)
            continue
        columns = {c["name"]: c for c in inspector.get_columns(table, schema="public")}
        if "id" not in columns or not _matches_type(columns["id"]["type"], "BIGINT"):
            problems.append("Canonical 0114 parent BIGINT identity is missing: " + table)
    if not applied:
        if SMART_IMPORT_NEW_TABLES.intersection(tables):
            problems.append("Future 0114 comparison audit table exists under an earlier revision.")
        for table, expected in SMART_IMPORT_ADDITIONS.items():
            if table in tables:
                columns = {c["name"] for c in inspector.get_columns(table, schema="public")}
                if columns.intersection(expected):
                    problems.append("Future 0114 columns exist under an earlier revision: " + table)
        return problems

    audit_table = "operations_po_import_changes"
    contracts = {**SMART_IMPORT_ADDITIONS, audit_table: SMART_IMPORT_CHANGE_COLUMNS}
    reflected = {}
    for table, expected in contracts.items():
        if table not in tables:
            problems.append("Required 0114 table is missing: " + table)
            continue
        columns = {c["name"]: c for c in inspector.get_columns(table, schema="public")}
        reflected[table] = columns
        for field, (kind, nullable) in expected.items():
            actual = columns.get(field)
            if (actual is None or not _matches_type(actual["type"], kind)
                    or bool(actual.get("nullable", True)) != nullable):
                problems.append("Missing/wrong 0114 column: " + table + "." + field)
    batch_table = "operations_opening_import_batches"
    if batch_table in reflected:
        default = str(reflected[batch_table].get("comparison_version", {}).get("default") or "").strip()
        if not re.fullmatch(r"(?:0|'0')(?:::(?:integer|int4))?", default):
            problems.append("The legacy-preserving comparison version default is missing.")
        checks = {c["name"]: c.get("sqltext", "") for c in inspector.get_check_constraints(batch_table, schema="public")}
        check = checks.get("ck_ops_import_comparison_version", "")
        if "comparison_version" not in check or set(re.findall(r"\b\d+\b", check)) != {"0", "1"}:
            problems.append("The supported comparison-version constraint is missing.")
    if audit_table in reflected:
        columns = reflected[audit_table]
        if not columns.get("id", {}).get("identity"):
            problems.append("The comparison audit BIGINT identity generator is missing.")
        if inspector.get_pk_constraint(audit_table, schema="public").get("constrained_columns") != ["id"]:
            problems.append("The comparison audit canonical primary key is missing.")
        if not any(u.get("column_names") == ["stage_row_id", "field_name"]
                   for u in inspector.get_unique_constraints(audit_table, schema="public")):
            problems.append("One-change-per-staged-field uniqueness is missing.")
        checks = {c["name"]: c.get("sqltext", "") for c in inspector.get_check_constraints(audit_table, schema="public")}
        check = checks.get("ck_ops_po_import_change_value_type", "")
        if "value_type" not in check or set(re.findall(r"'([^']*)'", check)) != {"text", "integer", "decimal", "date", "reference"}:
            problems.append("The comparison audit value-type constraint is missing.")

    relationships = {
        "operations_opening_import_rows": {"operations_order_id": "operations_orders"},
        audit_table: {
            "batch_id": "operations_opening_import_batches", "stage_row_id": "operations_opening_import_rows",
            "operations_order_id": "operations_orders", "operations_line_id": "operations_order_lines",
            "applied_by": "users",
        },
    }
    for table, expected in relationships.items():
        if table not in tables:
            continue
        fks = inspector.get_foreign_keys(table, schema="public")
        for column, target in expected.items():
            if not any(f.get("constrained_columns") == [column] and f.get("referred_table") == target
                       and f.get("referred_columns") == ["id"] and f.get("referred_schema") in (None, "public")
                       and f.get("options", {}).get("ondelete") == "RESTRICT" for f in fks):
                problems.append("Canonical 0114 RESTRICT foreign key is missing: " + table + "." + column)
    indexes = {
        "operations_opening_import_rows": {"ix_ops_import_stage_order": ["operations_order_id"]},
        audit_table: {
            "ix_ops_po_import_change_batch": ["batch_id", "id"],
            "ix_ops_po_import_change_line": ["operations_line_id", "applied_at", "id"],
            "ix_ops_po_import_change_stage": ["stage_row_id"],
            "ix_ops_po_import_change_actor": ["applied_by", "applied_at", "id"],
        },
    }
    for table, expected in indexes.items():
        if table not in tables:
            continue
        actual = inspector.get_indexes(table, schema="public")
        for name, columns in expected.items():
            if not any(i.get("name") == name and i.get("column_names") == columns for i in actual):
                problems.append("Required 0114 comparison/audit index is missing: " + name)
    return problems


def task_assignees_precheck(connection, *, applied, verify_backfill=False):
    """Read-only normalized Task schema, trigger and data-integrity contract.

    ``verify_backfill`` is used immediately after the reviewed migration, while
    the guided transaction still locks every preexisting table. Live databases
    may legitimately contain new shared assignments and removal history.
    """
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    problems = []
    parents = {
        "users": {"id": ("BIGINT", False)},
        "tasks": {"id": ("BIGINT", False), "created_by_user_id": ("BIGINT", False),
                  "assigned_to_user_id": ("BIGINT", False), "created_at": ("TIMESTAMP WITH TIME ZONE", False)},
    }
    reflected = {}
    for table, expected in parents.items():
        if table not in tables:
            problems.append("Required 0117 parent table is missing: " + table)
            continue
        columns = {c["name"]: c for c in inspector.get_columns(table, schema="public")}
        reflected[table] = columns
        for field, (kind, nullable) in expected.items():
            actual = columns.get(field)
            if actual is None or not _matches_type(actual["type"], kind) or bool(actual.get("nullable", True)) != nullable:
                problems.append("Missing/wrong 0117 parent column: " + table + "." + field)
        if inspector.get_pk_constraint(table, schema="public").get("constrained_columns") != ["id"]:
            problems.append("Canonical 0117 parent primary key is missing: " + table)
    if not applied:
        if TASK_ASSIGNMENT_NEW_TABLES.intersection(tables):
            problems.append("Future 0117 Task Assignment table exists under an earlier revision.")
        if "assignment_version" in reflected.get("tasks", {}):
            problems.append("Future 0117 Task assignment version exists under an earlier revision.")
        return problems
    if "task_assignments" not in tables:
        return problems + ["0117 Task Assignment table is missing."]
    if not set(parents).issubset(tables):
        return problems
    columns = {c["name"]: c for c in inspector.get_columns("task_assignments", schema="public")}
    for field, (kind, nullable) in TASK_ASSIGNMENT_COLUMNS.items():
        actual = columns.get(field)
        if actual is None or not _matches_type(actual["type"], kind) or bool(actual.get("nullable", True)) != nullable:
            problems.append("Missing/wrong 0117 column: task_assignments." + field)
    if not columns.get("id", {}).get("identity"):
        problems.append("The Task Assignment BIGINT identity generator is missing.")
    if inspector.get_pk_constraint("task_assignments", schema="public").get("constrained_columns") != ["id"]:
        problems.append("The Task Assignment canonical primary key is missing.")
    version = reflected.get("tasks", {}).get("assignment_version")
    if version is None or not _matches_type(version["type"], "BIGINT") or bool(version.get("nullable", True)):
        problems.append("Missing/wrong 0117 column: tasks.assignment_version")
    elif not re.fullmatch(r"(?:1|'1')(?:::(?:bigint|int8))?", str(version.get("default") or "").strip()):
        problems.append("The legacy-preserving Task assignment version default is missing.")
    checks = {c["name"]: c.get("sqltext", "") for c in inspector.get_check_constraints("tasks", schema="public")}
    normalize = lambda value: re.sub(r"[\s()\"]", "", str(value)).lower()
    if normalize(checks.get("ck_tasks_assignment_version", "")) != "assignment_version>0":
        problems.append("The positive Task assignment version constraint is missing.")
    checks = {c["name"]: c.get("sqltext", "") for c in inspector.get_check_constraints("task_assignments", schema="public")}
    if normalize(checks.get("ck_task_assignments_removal", "")) != "removed_atisnull=removed_by_user_idisnull":
        problems.append("The paired Task removal identity/timestamp constraint is missing.")
    if not any(row.get("column_names") == ["task_id", "user_id"]
               for row in inspector.get_unique_constraints("task_assignments", schema="public")):
        problems.append("One canonical Task/User assignment uniqueness is missing.")
    fks = inspector.get_foreign_keys("task_assignments", schema="public")
    for column, target, ondelete in (("task_id", "tasks", "CASCADE"), ("user_id", "users", "RESTRICT"),
                                    ("assigned_by_user_id", "users", "RESTRICT"), ("removed_by_user_id", "users", "RESTRICT")):
        if not any(row.get("constrained_columns") == [column] and row.get("referred_table") == target
                   and row.get("referred_columns") == ["id"] and row.get("referred_schema") in (None, "public")
                   and row.get("options", {}).get("ondelete") == ondelete for row in fks):
            problems.append("Canonical 0117 foreign key is missing/wrong: task_assignments." + column)
    indexes = {row.get("name"): row for row in inspector.get_indexes("task_assignments", schema="public")}
    for name, fields, predicate in (
        ("ix_task_assignments_user_active_task", ["user_id", "task_id"], "removed_atisnull"),
        ("ix_task_assignments_user_history", ["user_id", "id"], ""),
        ("ix_task_assignments_assigned_by", ["assigned_by_user_id"], ""),
        ("ix_task_assignments_removed_by", ["removed_by_user_id"], "removed_by_user_idisnotnull"),
    ):
        row = indexes.get(name, {})
        where = row.get("dialect_options", {}).get("postgresql_where", "")
        if row.get("column_names") != fields or normalize(where) != predicate:
            problems.append("Required 0117 assignment index is missing/wrong: " + name)

    # Validate timing/events, column scope, deferral, enablement, function identity
    # and the reviewed implementation. A same-named no-op trigger cannot pass.
    triggers = connection.execute(sa.text("""
        SELECT t.tgname AS name, c.relname AS table_name, t.tgenabled AS enabled,
               t.tgtype::integer AS trigger_type, t.tgdeferrable AS deferrable,
               t.tginitdeferred AS initially_deferred, t.tgnargs AS argument_count,
               t.tgqual IS NULL AS unconditional, t.tgconstraint <> 0 AS constraint_trigger,
               p.proname AS function_name, pn.nspname AS function_schema,
               p.prosrc AS function_source, p.prosecdef AS security_definer,
               l.lanname AS language, p.prorettype::regtype::text AS return_type,
               ARRAY(SELECT a.attname FROM unnest(t.tgattr::smallint[]) WITH ORDINALITY AS x(attnum,ord)
                     JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=x.attnum ORDER BY x.ord) AS update_columns
        FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_proc p ON p.oid=t.tgfoid
        JOIN pg_namespace pn ON pn.oid=p.pronamespace JOIN pg_language l ON l.oid=p.prolang
        WHERE n.nspname='public' AND c.relname IN ('tasks','task_assignments') AND NOT t.tgisinternal
    """)).mappings()
    actual_triggers = {row["name"]: row for row in triggers}
    for name, table, function, trigger_type, deferred, update_columns in (
        ("task_seed_assignment", "tasks", "apex_task_seed_assignment", 5, False, []),
        ("task_project_assignee", "task_assignments", "apex_task_project_assignee", 29, False, []),
        ("task_guard_projection", "tasks", "apex_task_guard_projection", 19, False, ["assigned_to_user_id"]),
        ("task_require_assignment", "task_assignments", "apex_task_require_assignment", 29, True, []),
    ):
        row = actual_triggers.get(name)
        if row is None:
            problems.append("Required 0117 Task trigger is missing: " + name)
            continue
        digest = hashlib.sha256(" ".join(row["function_source"].split()).encode()).hexdigest()
        if (row["table_name"] != table or row["enabled"] != "O" or row["trigger_type"] != trigger_type
                or bool(row["deferrable"]) != deferred or bool(row["initially_deferred"]) != deferred
                or bool(row["constraint_trigger"]) != deferred or row["argument_count"] != 0
                or not row["unconditional"] or list(row["update_columns"]) != update_columns
                or row["function_name"] != function or row["function_schema"] != "public"
                or row["security_definer"] or row["language"] != "plpgsql" or row["return_type"] != "trigger"
                or digest != TASK_ASSIGNMENT_FUNCTION_HASHES[function]):
            problems.append("Required 0117 Task trigger/function is changed or disabled: " + name)
    invalid_constraints = connection.execute(sa.text("""
        SELECT count(*) FROM pg_constraint WHERE conrelid IN ('public.tasks'::regclass,'public.task_assignments'::regclass)
        AND NOT convalidated
    """)).scalar_one()
    if invalid_constraints:
        problems.append("Task/assignment constraints are present but not validated.")
    # Avoid querying an incomplete schema; earlier messages give exact repairs
    # to review without the guard attempting an automatic repair itself.
    if problems:
        return problems
    drift = connection.execute(sa.text("""
        SELECT count(*) FROM public.tasks t
        LEFT JOIN (SELECT task_id,min(user_id) AS first_user FROM public.task_assignments
                   WHERE removed_at IS NULL GROUP BY task_id) a ON a.task_id=t.id
        WHERE a.first_user IS NULL OR t.assigned_to_user_id IS DISTINCT FROM a.first_user
    """)).scalar_one()
    if drift:
        problems.append("Task active membership is missing or differs from its compatibility projection.")
    if verify_backfill:
        drift = connection.execute(sa.text("""
            SELECT count(*) FROM public.tasks t WHERE t.assignment_version <> 1
            OR (SELECT count(*) FROM public.task_assignments a WHERE a.task_id=t.id) <> 1
            OR NOT EXISTS (SELECT 1 FROM public.task_assignments a WHERE a.task_id=t.id
                AND a.user_id=t.assigned_to_user_id AND a.assigned_by_user_id=t.created_by_user_id
                AND a.assigned_at=t.created_at AND a.removed_at IS NULL AND a.removed_by_user_id IS NULL)
        """)).scalar_one()
        if drift:
            problems.append("The 0117 legacy Task assignment backfill did not preserve every original assignee, creator and timestamp.")
    return problems


def delivery_location_precheck(connection, history, *, applied, verify_empty=False):
    """Use the hash-verified additive revision's exact relational field contract."""
    revision = history.get_revision(DELIVERY_LOCATION)
    return revision.module.precheck(connection, applied=applied, verify_empty=verify_empty)


def factory_procurement_precheck(connection, history, *, applied, verify_backfill=False, local_dispatch=False):
    """Validate the frozen119 normalized schema and approved constraint revisions."""
    revision = history.get_revision(FACTORY_PROCUREMENT)
    problems = revision.module.precheck(connection, applied=applied, verify_backfill=verify_backfill)
    if local_dispatch:
        #121 replaces exactly this119 check to add a real LOCAL Dispatch-line
        #source. Its complete replacement is verified by121's own precheck.
        superseded = "119 required check missing/wrong: warehouse_receipts.ck_warehouse_receipts_canonical_source"
        problems = [problem for problem in problems if problem != superseded]
    return problems


def factory_internal_catalog_problems(connection, history):
    """Check physical enforcement for exactly the reviewed 0121 additions.

    Reflection verifies definitions, but a matching FK/CHECK can be NOT VALID
    and a matching index can cover only a predicate. Neither is an acceptable
    substitute for the validated canonical relationships and complete indexes.
    The hash-verified migration stays unchanged; older unrelated constraints
    and indexes are outside this additive catalog check.
    """
    if connection.dialect.name != "postgresql":
        return ["121 physical integrity requires the centralized PostgreSQL database."]
    internal = history.get_revision(FACTORY_INTERNAL).module
    new_tables = frozenset(internal.NEW_TABLE_CONTRACT)
    changed_constraints = {
        (table, name) for table, checks in internal.CHECKS.items() for name in checks
    } | {("warehouse_receipts", "fk_121_receipt_dispatch_line")}
    tables = tuple(sorted(new_tables | {table for table, _ in changed_constraints}))
    constraints_query = sa.text("""
        SELECT relation.relname AS table_name, definition.conname AS constraint_name,
               definition.contype, definition.convalidated,
               COALESCE((to_jsonb(definition)->>'conenforced')::boolean, TRUE) AS enforced,
               target_namespace.nspname AS target_schema, backing.relname AS backing_index
        FROM pg_constraint definition
        JOIN pg_class relation ON relation.oid=definition.conrelid
        JOIN pg_namespace namespace ON namespace.oid=relation.relnamespace
        LEFT JOIN pg_class target ON target.oid=definition.confrelid
        LEFT JOIN pg_namespace target_namespace ON target_namespace.oid=target.relnamespace
        LEFT JOIN pg_class backing ON backing.oid=definition.conindid
        WHERE namespace.nspname='public' AND relation.relname IN :tables
          AND definition.contype IN ('p','u','f','c')
    """).bindparams(sa.bindparam("tables", expanding=True))
    constraints = connection.execute(constraints_query, {"tables": tables}).mappings()
    required_indexes = {
        (table, name) for table, spec in internal.NEW_TABLE_CONTRACT.items()
        for name in spec["indexes"]
    } | {("warehouse_receipts", "ix_warehouse_receipts_dispatch_line_created")}
    problems = []
    for row in constraints:
        key = (row["table_name"], row["constraint_name"])
        if row["table_name"] not in new_tables and key not in changed_constraints:
            continue
        if not row["convalidated"] or not row["enforced"]:
            problems.append("121 constraint is not validated/enforced: " + ".".join(key))
        if row["contype"] == "f" and row["target_schema"] != "public":
            problems.append("121 canonical FK targets an unexpected schema: " + ".".join(key))
        if row["table_name"] in new_tables and row["contype"] in ("p", "u"):
            if row["backing_index"]:
                required_indexes.add((row["table_name"], row["backing_index"]))
            else:
                problems.append("121 primary/unique backing index is missing: " + ".".join(key))
    indexes_query = sa.text("""
        SELECT relation.relname AS table_name, index_relation.relname AS index_name,
               definition.indisvalid, definition.indisready, definition.indislive,
               definition.indexprs IS NULL AS plain_columns,
               definition.indpred IS NULL AS complete_index
        FROM pg_index definition
        JOIN pg_class relation ON relation.oid=definition.indrelid
        JOIN pg_namespace namespace ON namespace.oid=relation.relnamespace
        JOIN pg_class index_relation ON index_relation.oid=definition.indexrelid
        WHERE namespace.nspname='public' AND relation.relname IN :tables
    """).bindparams(sa.bindparam("tables", expanding=True))
    indexes = {
        (row["table_name"], row["index_name"]): row
        for row in connection.execute(indexes_query, {"tables": tables}).mappings()
    }
    for key in sorted(required_indexes):
        row = indexes.get(key)
        if row is None or not all(row[field] for field in (
                "indisvalid", "indisready", "indislive", "plain_columns", "complete_index")):
            problems.append("121 required index is missing, invalid or incomplete: " + ".".join(key))
    return problems


def _retained_response_problems(problems):
    """Only119's two explicitly superseded0107 checks are replaced."""
    superseded = {"Explicit zero response is not accepted by the event constraint.",
                  "Unrecognized confirmation history mode."}
    return [problem for problem in problems if problem not in superseded]


def sierra_preservation_expressions(history, *, alias="original"):
    """Expected values for exactly120's three authorized historical projections.

    Every other original column stays in the ordinary preservation fingerprint.
    This is not a table/column exclusion and cannot authorize arbitrary writes.
    Source history is hash-verified before this function is used.
    """
    if alias != "original":
        raise ValueError("The reviewed preservation projection requires its fixed table alias.")
    migration = history.get_revision(SIERRA_RESTORATION).module
    approved = {"purchase_order_lines": ("procurement_route",),
                "purchase_orders": ("issued_version",),
                "purchase_order_amendments": ("status",)}
    if migration.APPROVED_CHANGED_COLUMNS != approved or migration.NEW_TABLES or migration.ADDITIONS:
        raise ValueError("The0120 historical transformation contract differs from its reviewed scope.")
    issued = "CASE WHEN " + migration.PLACED_EVIDENCE_SQL + " THEN po.document_version ELSE po.issued_version END"
    return {
        "purchase_order_lines": {"procurement_route": """CASE WHEN EXISTS (
            SELECT 1 FROM public.purchase_orders po JOIN public.suppliers supplier ON supplier.id=po.supplier_id
            WHERE po.id=original.purchase_order_id AND supplier.name ILIKE '%sierra%'
        ) THEN 'LOCAL_FACTORY' ELSE 'INTERNATIONAL' END"""},
        "purchase_orders": {"issued_version": "(SELECT " + issued + " FROM public.purchase_orders po WHERE po.id=original.id)"},
        "purchase_order_amendments": {"status": "CASE WHEN original.status='PREPARED' AND original.document_version <= (SELECT "
            + issued + " FROM public.purchase_orders po WHERE po.id=original.purchase_order_id) THEN 'ISSUED' ELSE original.status END"},
    }


def check_current_schema(connection, history, current):
    """Check prerequisites only when they should exist at the current revision.

    In particular, do not demand 0104/0105 columns from a legitimate 0102 DB.
    Every pending migration still runs its own original in-transaction precheck.
    """
    if current not in REVIEWED_CHAIN:
        return ["Unknown migration history. No automatic repair is permitted."]
    position = REVIEWED_CHAIN.index(current)
    # Later checks also inspect columns when earlier revision branches are skipped.
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema="public"))
    if current == BASE:
        problems = retained_history.precheck(connection, history.get_revision(COMPAT).module)
    else:
        problems = compat_postcheck(connection, history)
        problems.extend(history.get_revision(FLOW).module.precheck(
            connection, applied=position >= REVIEWED_CHAIN.index(FLOW)))
    # 0105 requires columns introduced by 0104. Earlier sources must not be
    # rejected merely for lacking those pending columns.
    if position >= REVIEWED_CHAIN.index(FLOW):
        problems.extend(history.get_revision(EMAIL).module.precheck(
            connection, applied=position >= REVIEWED_CHAIN.index(EMAIL)))
    else:
        unexpected = tables.intersection(history.get_revision(EMAIL).module.NEW_COLUMNS)
        if unexpected:
            problems.append("Future email tables already exist under an earlier revision: " + ", ".join(sorted(unexpected)))
    # 0106 depends on canonical Procurement tables that already exist at 0102.
    problems.extend(history.get_revision(CONFIRM).module.precheck(connection, applied=position >= REVIEWED_CHAIN.index(CONFIRM)))
    # 0107 depends on 0106 event tables. Do not demand them on older databases.
    if position >= REVIEWED_CHAIN.index(CONFIRM):
        response_problems = history.get_revision(RESPONSE).module.precheck(connection, applied=position >= REVIEWED_CHAIN.index(RESPONSE))
        if current in (FACTORY_PROCUREMENT, SIERRA_RESTORATION, FACTORY_INTERNAL, FACTORY_REQUESTER, PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE):
            #119 retains zero responses and explicitly supports signed revision
            #deltas plus Factory history modes. Its exact checks replace only
            #these two superseded0107 checks; every other legacy check stays.
            response_problems = _retained_response_problems(response_problems)
        problems.extend(response_problems)
    else:
        inspector=sa.inspect(connection)
        for table, fields in history.get_revision(RESPONSE).module.ADDITIONS.items():
            if table in tables:
                actual={c['name'] for c in inspector.get_columns(table,schema="public")}
                if actual.intersection(fields):problems.append("Future 0107 columns exist under an older revision: "+table)

    problems.extend(celiac_precheck(connection, applied=position >= REVIEWED_CHAIN.index(CELIAC)))
    problems.extend(smart_import_precheck(connection, applied=position >= REVIEWED_CHAIN.index(SMART_IMPORT)))
    problems.extend(task_assignees_precheck(connection, applied=current in (TASK_ASSIGNMENTS, DELIVERY_LOCATION, FACTORY_PROCUREMENT, SIERRA_RESTORATION, FACTORY_INTERNAL, FACTORY_REQUESTER, PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)))
    problems.extend(delivery_location_precheck(connection, history, applied=current in (DELIVERY_LOCATION, FACTORY_PROCUREMENT, SIERRA_RESTORATION, FACTORY_INTERNAL, FACTORY_REQUESTER, PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)))
    if current in (DELIVERY_LOCATION, FACTORY_PROCUREMENT, SIERRA_RESTORATION, FACTORY_INTERNAL, FACTORY_REQUESTER, PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE):
        problems.extend(factory_procurement_precheck(connection, history,
            applied=current in (FACTORY_PROCUREMENT, SIERRA_RESTORATION, FACTORY_INTERNAL, FACTORY_REQUESTER, PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE),
            local_dispatch=current in (FACTORY_INTERNAL, FACTORY_REQUESTER, PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)))
    else:
        future = history.get_revision(FACTORY_PROCUREMENT).module
        if future.NEW_TABLES.intersection(tables):
            problems.append("Future119 relational tables exist under an earlier revision.")
        inspector = sa.inspect(connection)
        for table, fields in future.ADDITIONS.items():
            if table in tables and set(fields).intersection(column["name"] for column in inspector.get_columns(table, schema="public")):
                problems.append("Future119 columns exist under an earlier revision: " + table)
    if SIERRA_RESTORATION in REVIEWED_CHAIN:
        restoration = history.get_revision(SIERRA_RESTORATION).module
        if current in (FACTORY_PROCUREMENT, SIERRA_RESTORATION, FACTORY_INTERNAL, FACTORY_REQUESTER, PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE):
            problems.extend(restoration.precheck(connection, applied=current in (SIERRA_RESTORATION, FACTORY_INTERNAL, FACTORY_REQUESTER, PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)))
        else:
            # Before119 the full120 prerequisites are not present; reject only
            # actual future routing functions rather than inventing old columns.
            for name in restoration.FUNCTION_BODIES:
                if connection.execute(sa.text("SELECT EXISTS(SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname=:name)"), {"name": name}).scalar_one():
                    problems.append("Future0120 routing function exists under an earlier revision: " + name)
    internal = history.get_revision(FACTORY_INTERNAL).module
    if current in (SIERRA_RESTORATION, FACTORY_INTERNAL, FACTORY_REQUESTER, PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE):
        problems.extend(internal.precheck(connection, applied=current in (FACTORY_INTERNAL, FACTORY_REQUESTER, PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)))
        if current in (FACTORY_INTERNAL, FACTORY_REQUESTER, PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE):
            problems.extend(factory_internal_catalog_problems(connection, history))
    else:
        #Do not demand121 prerequisites from valid older schemas.
        if internal.NEW_TABLES.intersection(tables):
            problems.append("Future121 normalized tables exist under an earlier revision.")
        inspector = sa.inspect(connection)
        for table, fields in internal.ADDITIONS.items():
            if table in tables and set(fields).intersection(c["name"] for c in inspector.get_columns(table, schema="public")):
                problems.append("Future121 columns exist under an earlier revision: " + table)
        if "user_module_permissions" in tables and connection.execute(sa.text(
            "SELECT EXISTS(SELECT 1 FROM user_module_permissions WHERE permission_key='factory_confirmed_orders')"
        )).scalar_one():
            problems.append("Future121 permission exists under an earlier revision.")
    requester = history.get_revision(FACTORY_REQUESTER).module
    if current in (FACTORY_INTERNAL, FACTORY_REQUESTER, PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE):
        problems.extend(requester.precheck(connection, applied=current in (FACTORY_REQUESTER, PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)))
    else:
        if requester.NEW_TABLES.intersection(tables):
            problems.append("Future122 normalized tables exist under an earlier revision.")
        inspector = sa.inspect(connection)
        for table, fields in requester.ADDITIONS.items():
            if table in tables and set(fields).intersection(c["name"] for c in inspector.get_columns(table, schema="public")):
                problems.append("Future122 columns exist under an earlier revision: " + table)
    personal = history.get_revision(PERSONAL_TABLES).module
    problems.extend(personal.precheck(connection, applied=current in (PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)))
    ready = history.get_revision(READY_TO_SHIP).module
    if current in (PERSONAL_TABLES, READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE):
        problems.extend(ready.precheck(connection, applied=current in (READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)))
    else:
        # Older supported databases receive the full 126 prerequisite check
        # only after the intervening immutable migrations have run.
        if ready.NEW_TABLES.intersection(tables):
            problems.append("Future126 Ready to Ship tables exist under an earlier revision.")
        if "user_module_permissions" in tables:
            future_permissions = connection.execute(sa.text(
                "SELECT EXISTS(SELECT 1 FROM user_module_permissions WHERE permission_key IN :keys)"
            ).bindparams(sa.bindparam("keys", expanding=True)), {"keys": tuple(ready.PERMISSION_KEYS)}).scalar_one()
            if future_permissions:
                problems.append("Future126 Ready to Ship permissions exist under an earlier revision.")
    item_ready = history.get_revision(READY_ITEMS).module
    if current in (READY_TO_SHIP, READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE):
        problems.extend(item_ready.precheck(connection, applied=current in (READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)))
    else:
        # Before126 the staging tables do not exist. Detect a premature127
        # date column without demanding prerequisites from future revisions.
        for table, fields in item_ready.ADDITIONS.items():
            if table in tables and set(fields).intersection(c["name"] for c in sa.inspect(connection).get_columns(table, schema="public")):
                problems.append("Future127 Ready Date columns exist under an earlier revision: " + table)
    workspaces = history.get_revision(WORKSPACES).module
    if current in (READY_ITEMS, WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE):
        problems.extend(workspaces.precheck(connection, applied=current in (WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)))
    elif "users" in tables and "is_factory_account" in {
            c["name"] for c in sa.inspect(connection).get_columns("users", schema="public")}:
        problems.append("Future128 Factory Account entitlement exists under an earlier revision.")
    dispatch_batches = history.get_revision(DISPATCH_BATCHES).module
    if current in (WORKSPACES, DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE):
        problems.extend(dispatch_batches.precheck(connection, applied=current in (DISPATCH_BATCHES, TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)))
    else:
        if dispatch_batches.NEW_TABLES.intersection(tables):
            problems.append("Future129 Dispatch Batch tables exist under an earlier revision.")
        for table, fields in dispatch_batches.ADDITIONS.items():
            if table in tables and set(fields).intersection(c["name"] for c in inspector.get_columns(table, schema="public")):
                problems.append("Future129 Ready Batch relationships exist under an earlier revision: " + table)
    designer = history.get_revision(TABLE_DESIGNER).module
    if position >= REVIEWED_CHAIN.index(PERSONAL_TABLES):
        problems.extend(designer.precheck(connection, applied=current in (TABLE_DESIGNER, DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)))
    else:
        for table, fields in designer.ADDITIONS.items():
            if table in tables and set(fields).intersection(c["name"] for c in sa.inspect(connection).get_columns(table, schema="public")):
                problems.append("Future131 Table Designer formatting exists under an earlier revision: " + table)
    problems.extend(history.get_revision(DRQ_APPROVAL).module.precheck(connection, applied=current in (DRQ_APPROVAL, STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)))
    problems.extend(history.get_revision(STOCK_PLANNING).module.precheck(connection, applied=current in (STOCK_PLANNING, WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)))
    problems.extend(history.get_revision(WORKFLOW).module.precheck(connection, applied=current in (WORKFLOW, PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)))
    problems.extend(history.get_revision(PO_CONTROLS).module.precheck(connection, applied=current in (PO_CONTROLS, LINE_CANCELLATION, INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE)))
    problems.extend(history.get_revision(LINE_CANCELLATION).module.precheck(connection, applied=position >= REVIEWED_CHAIN.index(LINE_CANCELLATION)))
    for revision in (INTERCOMPANY, INTERCOMPANY_PEER, INTERCOMPANY_QUEUE):
        problems.extend(history.get_revision(revision).module.precheck(connection, applied=position >= REVIEWED_CHAIN.index(revision)))
    return problems


def capture_retained_oids(connection, renames):
    """Read table identities so an empty table cannot be silently recreated."""
    if not renames:
        return {}
    result = {}
    for old in sorted(renames):
        oid = connection.execute(sa.text(
            "SELECT c.oid::bigint FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='public' AND c.relname=:name AND c.relkind IN ('r','p')"),
            {"name": old}).scalar_one_or_none()
        if oid is None:
            raise ValueError("Legacy table identity missing before migration: " + old)
        result[old] = int(oid)
    return result


def verify_retained_oids(connection, renames, before):
    for old, retained in renames.items():
        oid = connection.execute(sa.text(
            "SELECT c.oid::bigint FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='public' AND c.relname=:name AND c.relkind IN ('r','p')"),
            {"name": retained}).scalar_one_or_none()
        if oid is None or int(oid) != before.get(old):
            raise ValueError("Legacy table was not retained under its declared name: " + retained)
