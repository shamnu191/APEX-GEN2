"""Normalized alternatives tied to a canonical, append-only proposal revision."""
from sqlalchemy import select
from sqlalchemy.orm import joinedload
from SIERRA_HEALTHCARE.app.extensions import db
from .revision_models import DeliveryOfferRevision
from .suggestion_models import DeliveryOfferSuggestion


def current_suggestions(offer, request_line_ids=None):
    if offer is None:
        return []
    latest = (select(DeliveryOfferRevision.id).where(DeliveryOfferRevision.offer_id == int(offer.id),
        DeliveryOfferRevision.event.in_(('WAREHOUSE_REPLIED','WAREHOUSE_REVISED')))
        .order_by(DeliveryOfferRevision.version.desc()).limit(1).scalar_subquery())
    statement = (select(DeliveryOfferSuggestion).where(DeliveryOfferSuggestion.offer_id == int(offer.id),
        DeliveryOfferSuggestion.revision_id == latest)
        .options(joinedload(DeliveryOfferSuggestion.replacement_item),joinedload(DeliveryOfferSuggestion.original_item))
        .order_by(DeliveryOfferSuggestion.request_line_id,DeliveryOfferSuggestion.id))
    if request_line_ids is not None:
        statement = statement.where(DeliveryOfferSuggestion.request_line_id.in_(request_line_ids))
    return list(db.session.scalars(statement))


def persist_suggestions(offer, revision, suggestions, by_id, actor_id):
    for row in suggestions:
        original = by_id[row['request_line_id']]
        revision.suggestions.append(DeliveryOfferSuggestion(offer_id=int(offer.id),
            request_line_id=int(original.id),original_item_id=int(original.item_id),
            replacement_item_id=row['item_id'],suggested_qty=row['quantity'],
            uncovered_qty_snapshot=row['uncovered_qty'],remarks=row['remarks'] or None,
            created_by_user_id=int(actor_id),status='PROPOSED'))


def suggestion_editor_rows(offer):
    return [{'request_line_id':str(s.request_line_id),'item_id':str(s.replacement_item_id),
        'quantity':str(s.suggested_qty),'remarks':s.remarks or '',
        'item':{'id':str(s.replacement_item_id),'item_code':s.replacement_item.item_code,
                'nupco_code':s.replacement_item.nupco_code,'item_name':s.replacement_item.item_name}}
        for s in current_suggestions(offer)]
