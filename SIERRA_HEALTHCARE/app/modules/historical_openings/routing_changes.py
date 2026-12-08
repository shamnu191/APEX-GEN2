"""Review and apply uploaded PO classifications using the invoice authority.

The existing import batch owns the saved confirmation. Source rows remain
staged until the final all-or-nothing import transaction. A combined preview
also handles invoices whose source lines span several POs in one workbook.
"""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy import and_, case, select
from sqlalchemy.orm import aliased

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.po_classification import is_marketplace_type
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
from .models import OpeningImportRow as Stage, SalesPOImportChange as Change
from .request_imports import ensure_current, RequestBudget
from .rules import OpeningValidationError
from .services import require_reason
from .smart_comparison import require_import_actor, StaleComparison


def _plans(batch):
    """Resolve only changed parents and their resulting Marketplace presence.

    All source lookup is set based. No invoice is queried here and no type
    master is created. The saved ASN flag is preserved when Excel omits it;
    it is cleared only when no applicable Marketplace line will remain.
    """
    changes = db.session.execute(select(Stage.operations_order_id,
        Stage.operations_line_id, Stage.po_type_id)
        .join(Change, Change.stage_row_id == Stage.id)
        .where(Stage.batch_id == batch.id, Stage.status == 'VALID',
            Stage.action == 'UPDATE_LINE', Change.field_name == 'po_type_id',
            Stage.item_id.is_not(None), Stage.payload['line_type'].as_string() == 'NORMAL')
        .order_by(Stage.operations_order_id, Stage.operations_line_id)).all()
    if not changes:
        return []
    proposed = defaultdict(dict)
    for order_id, line_id, type_id in changes:
        if order_id is None or line_id is None:
            raise StaleComparison('A changed PO classification has lost its source identity. Compare again.')
        proposed[int(order_id)][int(line_id)] = int(type_id) if type_id is not None else None
    orders = list(db.session.scalars(select(OperationsOrder)
        .where(OperationsOrder.id.in_(sorted(proposed))).order_by(OperationsOrder.id)
        .execution_options(populate_existing=True)))
    if {int(order.id) for order in orders} != set(proposed):
        raise StaleComparison('A Sales PO changed after comparison. Compare the workbook again.')
    marketplace_ids = [row.id for row in db.session.scalars(select(POType)) if is_marketplace_type(row)]
    new_types = defaultdict(list)
    for order_id, type_id in db.session.execute(select(Stage.operations_order_id, Stage.po_type_id)
            .where(Stage.batch_id == batch.id, Stage.status == 'VALID', Stage.action == 'NEW_LINE',
                Stage.operations_order_id.in_(sorted(proposed)), Stage.item_id.is_not(None),
                Stage.payload['line_type'].as_string() == 'NORMAL', Stage.po_type_id.is_not(None))):
        new_types[int(order_id)].append(int(type_id))
    has_marketplace = set()
    if marketplace_ids:
        update_row = aliased(Stage)
        proposed_type = case((update_row.id.is_not(None), update_row.po_type_id),
            else_=OperationsOrderLine.po_type_id)
        has_marketplace.update(db.session.scalars(select(OperationsOrderLine.operations_order_id)
            .outerjoin(update_row, and_(update_row.batch_id == batch.id,
                update_row.status == 'VALID', update_row.action == 'UPDATE_LINE',
                update_row.operations_line_id == OperationsOrderLine.id))
            .where(OperationsOrderLine.operations_order_id.in_(sorted(proposed)),
                OperationsOrderLine.is_active.is_(True), OperationsOrderLine.line_type == 'NORMAL',
                OperationsOrderLine.item_id.is_not(None), proposed_type.in_(marketplace_ids)).distinct()))
        has_marketplace.update(order_id for order_id, type_ids in new_types.items()
            if set(type_ids).intersection(marketplace_ids))
    return [{'order': order, 'proposed_types': proposed[int(order.id)],
             'marketplace_asn_po': bool(order.marketplace_asn_po and order.id in has_marketplace),
             'new_type_ids': new_types[int(order.id)]}
            for order in orders]


def preview_import_routing(batch, *, actor, expected_version):
    require_import_actor(actor)
    ensure_current(batch)
    if type(expected_version) is not int or expected_version != batch.version:
        raise StaleComparison('The comparison version changed. Review the current comparison.')
    if (batch.comparison_version != 1 or batch.state != 'VALID'
            or batch.processed_rows != batch.total_rows or not batch.compared_at):
        raise OpeningValidationError('Finish a valid workbook comparison before reviewing invoice workflows.')
    budget = RequestBudget('classification-preview', 30)
    plans = _plans(batch)
    budget.check(database=True)
    if not plans:
        return {'changed': False, 'orders': [], 'affected_lines': [],
                'eligible_invoices': [], 'retained_invoices': []}
    from SIERRA_HEALTHCARE.app.modules.invoices.po_routing import preview_po_routing_changes
    try:
        impact = preview_po_routing_changes(plans, actor=actor)
    except (ValueError, PermissionError) as exc:
        raise OpeningValidationError(str(exc)) from None
    # This metadata is bound to the existing BIGINT batch identity and actor.
    # The helper token additionally binds current source and invoice evidence.
    batch.summary = {**(batch.summary or {}), 'classification_preview': {
        'version': batch.version, 'source_digest': batch.source_digest,
        'confirmation_token': impact['confirmation_token']}}
    budget.check()
    return dict(impact, changed=True)


def apply_import_routing(batch, *, actor, reason):
    plans = _plans(batch)
    if not plans:
        return None
    saved = (batch.summary or {}).get('classification_preview') or {}
    if (saved.get('version') != batch.version or saved.get('source_digest') != batch.source_digest
            or not saved.get('confirmation_token')):
        raise StaleComparison('Review the affected invoice workflows in Confirm & Apply Updates before saving this classification change.')
    reason = require_reason(reason or batch.reconciliation_reason)
    from SIERRA_HEALTHCARE.app.modules.invoices.po_routing import apply_po_routing_changes
    try:
        impact = apply_po_routing_changes(plans, actor=actor, reason=reason,
            confirmation_token=saved['confirmation_token'])
    except (ValueError, PermissionError) as exc:
        raise StaleComparison(str(exc)) from None
    # The routing authority protects issued invoices. This import transaction
    # still owns the actual PO/source updates and their existing field audit.
    for plan in plans:
        order = plan['order']
        order.marketplace_asn_po = plan['marketplace_asn_po']
        order.updated_by = actor.id
        order.updated_at = utcnow()
    batch.reconciliation_reason = reason
    return impact
