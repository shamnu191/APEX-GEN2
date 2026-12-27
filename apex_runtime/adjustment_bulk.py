"""Workspace-local, paginated stock adjustment reviews. No authority travels with the ID list."""
from flask import abort, jsonify, request, url_for
from flask_login import current_user
from sqlalchemy import select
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
        # Freeze only the authorized IDs. Every chosen request (including
        # other pages) obtains its own *live* review before confirmation.
        pending = (select(proposal.id, proposal.reference)
                   .where(*scope).order_by(proposal.id.desc()))
        manifest = [dict(id=str(key), reference=ref,
                         url=url_for('stock_adjustment.decide', adjustment_id=key))
                    for key, ref in session.execute(pending)]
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
    blocked = service.blocked_lines(current_user, (pr for pr, _ in rows.values()), live)
    details = {}
    for key, (pr, name) in rows.items():
        state = live.get(pr.receipt_id, (None, None, {}))
        receipt, item, _ = state
        review = service.review(current_user, pr, live=state, blocked=blocked)
        problems = list(review['problems'])
        changes = []
        for entry in pr.lines:
            row = review['rows'].get(entry.position_id)
            changes.append(dict(
                warehouse=row['warehouse'].warehouse_code if row else f'#{entry.warehouse_id}',
                location=row['location'].display_name if row else f'Location #{entry.location_id}',
                position=str(entry.position_id), line=str(entry.id),
                submitted=service.number(entry.before_qty),
                current=service.number(row['before']) if row else '—',
                available=service.number(row['available']) if row else '—',
                direction=entry.direction.title(), quantity=service.number(entry.change_qty),
                result=service.number(row['after']) if row and 'after' in row else '—'))
        details[str(key)] = dict(requester=name, date=stamp(pr.created_at),
            item=f'{item.item_code} · {item.item_name}' if item else 'Unavailable',
            batch=pr.batch, uom=service.unit_display(receipt, item) if item else '—',
            remarks=pr.remarks or '—', lines=changes, problem=' '.join(problems),
            review=review['token'], changed=review['changed'])
    if manifest:
        for item in manifest[:PAGE_SIZE]:
            item['review'] = details.get(item['id'], {}).get('review', '')
    return jsonify(ok=True, page_size=PAGE_SIZE, manifest=manifest, details=details)

