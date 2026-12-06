"""Bounded Original PO coverage budgets for Delivery Note physical pools.

Original PO connections may reserve only part of a physical row, including
several PO lines for the same Item ID. Remaining unconnected units stay free.
The permanent source/coverage IDs define a stable allocation order; no stock
record or stored historical connection is rewritten by this calculation.
"""
from collections import defaultdict, deque
from datetime import datetime
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.invoices.models import InvoiceLine
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNotePOLink, DeliveryNotePOLinkCoverage, DeliveryNotePOLinkPhysical
from SIERRA_HEALTHCARE.app.modules.delivery_notes.po_links import active_predicate
from .models import DeliveryPhysical, DeliveryReconciliation, DeliveryReconciliationPhysical, DeliveryReconciliationCoverage, DeliveryConnectionCorrection

MAX_PO_POOL_ROWS = 5000


class _Flow:
    def __init__(self):
        self.edges = defaultdict(list)

    def add(self, source, target, quantity):
        forward = [target, int(quantity), None, int(quantity)]
        backward = [source, 0, forward, 0]
        forward[2] = backward
        self.edges[source].append(forward); self.edges[target].append(backward)
        return forward

    def run(self, source, target):
        total = 0
        while True:
            parents = {source: None}; queue = deque((source,))
            while queue and target not in parents:
                node = queue.popleft()
                for edge in self.edges[node]:
                    if edge[1] > 0 and edge[0] not in parents:
                        parents[edge[0]] = (node, edge); queue.append(edge[0])
            if target not in parents: return total
            quantity = 9223372036854775807; node = target
            while node != source:
                previous, edge = parents[node]; quantity = min(quantity, edge[1]); node = previous
            node = target
            while node != source:
                previous, edge = parents[node]; edge[1] -= quantity; edge[2][1] += quantity; node = previous
            total += quantity


def _consume(budgets, items, sources, targets, *, strict):
    """Match each selected physical quantity independently, with shared targets."""
    flow = _Flow(); target_quantities = defaultdict(int)
    for row in targets:
        line_id = row.get('operations_order_line_id')
        target_quantities[(int(row['item_id']), int(line_id) if line_id is not None else None)] += int(row['covered_qty'])
    tracked = []
    for physical_id, requested in sorted(sources.items()):
        if physical_id not in budgets: continue
        budget = budgets[physical_id]; item = items[physical_id]
        quantity = int(requested) if strict else min(int(requested), budget['free'] + sum(budget['lines'].values()))
        flow.add('start', ('physical', physical_id), quantity)
        # Matching an already reserved PO line takes precedence over free units.
        for line_id, available in sorted(budget['lines'].items()):
            edge = flow.add(('physical', physical_id), ('reserved', physical_id, line_id), available)
            tracked.append((physical_id, line_id, edge))
            if (item, line_id) in target_quantities:
                flow.add(('reserved', physical_id, line_id), ('target', item, line_id), available)
        edge = flow.add(('physical', physical_id), ('free', physical_id), budget['free'])
        tracked.append((physical_id, None, edge))
        for (target_item, line_id), needed in target_quantities.items():
            if target_item == item: flow.add(('free', physical_id), ('target', item, line_id), needed)
    for (item, line_id), quantity in target_quantities.items():
        flow.add(('target', item, line_id), 'finish', quantity)
    matched = flow.run('start', 'finish')
    required = sum(int(qty) for qty in sources.values())
    if strict and (matched != required or matched != sum(target_quantities.values())):
        from SIERRA_HEALTHCARE.app.modules.invoices.services import InvoiceValidationError
        raise InvoiceValidationError('Original reconciliation must retain the connected PO-line quantities. Use its matching PO lines, the genuinely unassigned part of the delivery, or an authorized PO connection correction.')
    consumed = defaultdict(int)
    for physical_id, line_id, edge in tracked:
        quantity = edge[3] - edge[1]; consumed[physical_id] += quantity
        if line_id is None: budgets[physical_id]['free'] -= quantity
        else: budgets[physical_id]['lines'][line_id] -= quantity
    if not strict:
        # Prior authorized history is preserved even if it predates these PO
        # constraints. It still consumes its real physical stock exactly once.
        for physical_id, requested in sources.items():
            _consume_any(budgets.get(physical_id), max(0, int(requested) - consumed[physical_id]))


def _consume_any(budget, quantity):
    if not budget: return
    take = min(quantity, budget['free']); budget['free'] -= take; quantity -= take
    for identity in sorted(budget['lines']):
        take = min(quantity, budget['lines'][identity]); budget['lines'][identity] -= take; quantity -= take
        if not quantity: break


def _ids_from_sources(sources):
    return {int(row['delivery_physical_id']) for row in sources if str(row.get('delivery_physical_id') or '').isdigit()}


def _load(physical_ids, excluded_connections=()):
    """Expand exact related PO pools, never scan the entire delivery register."""
    identities = set(map(int, physical_ids)); links = set(); reconciliations = set()
    excluded = {int(str(key).split(':', 1)[1]) for key in excluded_connections if str(key).startswith('R:')}
    if not identities: return {}, {}, []
    initial = set(db.session.scalars(select(DeliveryNotePOLinkPhysical.link_id).join(DeliveryNotePOLink,
        DeliveryNotePOLink.id == DeliveryNotePOLinkPhysical.link_id).where(
            DeliveryNotePOLinkPhysical.delivery_physical_id.in_(identities), active_predicate(), DeliveryNotePOLink.method == 'ORIGINAL')))
    if not initial: return {}, {}, []
    for unused in range(20):
        previous = (len(identities), len(links), len(reconciliations))
        links.update(db.session.scalars(select(DeliveryNotePOLinkPhysical.link_id).join(DeliveryNotePOLink,
            DeliveryNotePOLink.id == DeliveryNotePOLinkPhysical.link_id).where(
                DeliveryNotePOLinkPhysical.delivery_physical_id.in_(identities), active_predicate(), DeliveryNotePOLink.method == 'ORIGINAL')))
        identities.update(db.session.scalars(select(DeliveryNotePOLinkPhysical.delivery_physical_id).where(
            DeliveryNotePOLinkPhysical.link_id.in_(links), DeliveryNotePOLinkPhysical.delivery_physical_id.is_not(None))))
        reconciliations.update(db.session.scalars(select(DeliveryReconciliationPhysical.reconciliation_id)
            .join(DeliveryReconciliation, DeliveryReconciliation.id == DeliveryReconciliationPhysical.reconciliation_id)
            .where(DeliveryReconciliationPhysical.delivery_physical_id.in_(identities),
                DeliveryReconciliation.revoked_correction_id.is_(None), DeliveryReconciliation.id.not_in(excluded))))
        identities.update(db.session.scalars(select(DeliveryReconciliationPhysical.delivery_physical_id).where(
            DeliveryReconciliationPhysical.reconciliation_id.in_(reconciliations))))
        if len(identities) > MAX_PO_POOL_ROWS:
            from SIERRA_HEALTHCARE.app.modules.invoices.services import InvoiceValidationError
            raise InvoiceValidationError('This connected PO pool is too large for one correction. Select a smaller source relationship.')
        if previous == (len(identities), len(links), len(reconciliations)): break
    else:
        from SIERRA_HEALTHCARE.app.modules.invoices.services import InvoiceValidationError
        raise InvoiceValidationError('Review this highly interconnected PO pool in smaller source relationships.')
    from .queries import physical_quantities_subquery
    net = physical_quantities_subquery('dn_po_authority_net', transfer_line_ids=select(DeliveryPhysical.transfer_out_line_id).where(DeliveryPhysical.id.in_(identities)))
    budgets = {}; items = {}
    for identity, item, quantity in db.session.execute(select(net.c.physical_id, net.c.item_id, net.c.net_qty).where(net.c.physical_id.in_(identities))):
        budgets[int(identity)] = {'free': int(quantity), 'lines': defaultdict(int)}; items[int(identity)] = int(item)
    events = []
    for link in db.session.scalars(select(DeliveryNotePOLink).where(DeliveryNotePOLink.id.in_(links)).order_by(DeliveryNotePOLink.id)):
        when = link.created_at
        if link.created_correction_id:
            correction = db.session.get(DeliveryConnectionCorrection, link.created_correction_id)
            original = (correction.previous_values.get('connection') or {}).get('allocation_started_at')
            if original: when = datetime.fromisoformat(original)
        sources = [(int(row.delivery_physical_id), int(row.physical_qty)) for row in db.session.scalars(select(DeliveryNotePOLinkPhysical)
            .where(DeliveryNotePOLinkPhysical.link_id == link.id, DeliveryNotePOLinkPhysical.delivery_physical_id.is_not(None)).order_by(DeliveryNotePOLinkPhysical.id))]
        targets = [(int(row.operations_order_line_id), int(line.item_id), int(row.covered_qty)) for row, line in db.session.execute(
            select(DeliveryNotePOLinkCoverage, OperationsOrderLine).join(OperationsOrderLine, OperationsOrderLine.id == DeliveryNotePOLinkCoverage.operations_order_line_id)
            .where(DeliveryNotePOLinkCoverage.link_id == link.id).order_by(DeliveryNotePOLinkCoverage.id))]
        events.append((when, 0, link.id, 'PO', sources, targets))
    for reconciliation in db.session.scalars(select(DeliveryReconciliation).where(DeliveryReconciliation.id.in_(reconciliations)).order_by(DeliveryReconciliation.id)):
        sources = {int(row.delivery_physical_id): int(row.physical_qty) for row in db.session.scalars(select(DeliveryReconciliationPhysical)
            .where(DeliveryReconciliationPhysical.reconciliation_id == reconciliation.id).order_by(DeliveryReconciliationPhysical.id))}
        targets = [{'item_id': int(line.item_id), 'operations_order_line_id': line.operations_order_line_id, 'covered_qty': int(row.covered_qty)}
            for row, line in db.session.execute(select(DeliveryReconciliationCoverage, InvoiceLine).join(InvoiceLine, InvoiceLine.id == DeliveryReconciliationCoverage.invoice_line_id)
                .where(DeliveryReconciliationCoverage.reconciliation_id == reconciliation.id).order_by(DeliveryReconciliationCoverage.id))]
        events.append((reconciliation.created_at, 1, reconciliation.id, reconciliation.method, sources, targets))
    for when, kind, identity, method, sources, targets in sorted(events, key=lambda row: (row[0], row[1], row[2])):
        if method == 'PO':
            source_budget = [[pid, min(quantity, budgets.get(pid, {}).get('free', 0))] for pid, quantity in sources]
            for line_id, item, quantity in targets:
                for source in source_budget:
                    pid, available = source
                    if items.get(pid) != item: continue
                    take = min(quantity, available)
                    if take:
                        budgets[pid]['free'] -= take; budgets[pid]['lines'][line_id] += take
                        source[1] -= take; quantity -= take
        elif method == 'ORIGINAL': _consume(budgets, items, sources, targets, strict=False)
        else:
            for pid, quantity in sources.items(): _consume_any(budgets.get(pid), quantity)
    return budgets, items, events


def constraints(physical_ids, *, excluded_connections=()):
    budgets, items, unused = _load(physical_ids, excluded_connections)
    return {identity: {'unassigned_qty': str(row['free']),
        'line_quantities': {str(line): str(qty) for line, qty in row['lines'].items() if qty}}
        for identity, row in budgets.items() if identity in set(map(int, physical_ids))}


def validate(sources, targets, *, excluded_connections=(), additional_groups=()):
    selected = _ids_from_sources(sources)
    selected.update(identity for group in additional_groups for identity in _ids_from_sources(group.get('sources', ())))
    budgets, items, unused = _load(selected, excluded_connections)
    if not budgets: return
    for group in additional_groups:
        quantities = {int(row['delivery_physical_id']): int(row['assigned_qty']) for row in group['sources'] if str(row.get('delivery_physical_id') or '').isdigit()}
        if not quantities: continue
        if group['method'] == 'ORIGINAL': _consume(budgets, items, quantities, group['targets'], strict=True)
        else:
            for identity, qty in quantities.items(): _consume_any(budgets.get(identity), qty)
    quantities = {int(row['delivery_physical_id']): int(row['assigned_qty']) for row in sources if str(row.get('delivery_physical_id') or '').isdigit()}
    _consume(budgets, items, quantities, targets, strict=True)
