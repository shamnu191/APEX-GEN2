"""Workspace-local, paginated stock adjustment reviews. No authority travels with the ID list."""
from flask import abort, jsonify, request, url_for
from flask_login import current_user
from sqlalchemy import select, func
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import selectinload

PAGE_SIZE = 10


def review_page(service, user_model, line, stamp):
    if not service.reviewer(current_user):
        abort(403)
    proposal = service.Adjustment
    session = service.db.session
    scope = (service.review_scope(current_user), proposal.status == 'PENDING')
    manifest = None
    raw = request.args.getlist('id')
    if not raw:
        # Only the immutable review evidence travels across pages. The live ledger
        # is loaded for visible requests and is mandatory again under posting locks.
        pending = (select(proposal.id, proposal.reference, proposal.digest,
                    func.array_agg(aggregate_order_by(line.snapshot, line.position_id)))
                   .join(line, line.adjustment_id == proposal.id)
                   .where(*scope).group_by(proposal.id).order_by(proposal.id.desc()))
        manifest = [dict(id=str(key), reference=ref,
                         review=service.review_token(current_user, key, digest, signatures),
                         url=url_for('stock_adjustment.decide', adjustment_id=key))
                    for key, ref, digest, signatures in session.execute(pending)]
        raw = [r['id'] for r in manifest[:PAGE_SIZE]]
    if len(raw) > PAGE_SIZE or len(set(raw)) != len(raw):
        abort(400)
    try:
        ids = [service.identifier(i) for i in raw]
    except service.Invalid:
        abort(400)
    query = (select(proposal, user_model.username)
             .join(user_model, user_model.id == proposal.requested_by)
             .options(selectinload(proposal.lines))
             .where(*scope, proposal.id.in_(ids)))
    rows = {pr.id: (pr, name) for pr, name in session.execute(query)} if ids else {}
    live = service.stock_set(current_user, {pr.receipt_id for pr, _ in rows.values()})
    details = {}
    for key, (pr, name) in rows.items():
        state = live.get(pr.receipt_id, (None, None, {}))
        receipt, item, _ = state
        review = service.review(current_user, pr, live=state)
        problems = list(review['problems'])
        if review['changed']:
            problems.append('Stock changed since submission. Open the request for a fresh review.')
        changes = []
        for entry in pr.lines:
            row = review['rows'].get(entry.position_id)
            if row:
                changes.append(dict(warehouse=row['warehouse'].warehouse_code,
                    location=row['location'].display_name,
                    position=str(entry.position_id),
                    current=service.number(row['before']), direction=entry.direction.title(),
                    quantity=service.number(entry.change_qty),
                    result=service.number(row['after']) if 'after' in row else '—'))
        details[str(key)] = dict(requester=name, date=stamp(pr.created_at),
            item=f'{item.item_code} · {item.item_name}' if item else 'Unavailable',
            batch=pr.batch, uom=service.unit_display(receipt, item) if item else '—',
            remarks=pr.remarks or '—', lines=changes, problem=' '.join(problems),
            review=review['token'])
    return jsonify(ok=True, page_size=PAGE_SIZE, manifest=manifest, details=details)

