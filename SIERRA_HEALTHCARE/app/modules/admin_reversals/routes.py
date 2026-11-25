"""Admin Profile entry point, read-only history and protected POST confirmations."""
from __future__ import annotations
from flask import Blueprint, abort, current_app, jsonify, render_template, request, session, url_for
from flask_login import current_user, login_required
from sqlalchemy import select
from sqlalchemy.exc import ProgrammingError
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.security import admin_required
from SIERRA_HEALTHCARE.app.core.timezone import format_business_datetime
from .models import AdminActionReversal as Reversal
from .policy import ReversalError, ReversalConflict, STATES
from .queries import history_page, activation_time, FILTER_STATES
from .handlers import assess
from .review import committed_review
from .services import (_event, preview_reversal, confirm_reversal, ReauthenticationError)

bp=Blueprint('admin_reversals',__name__,url_prefix='/admin/action-history',template_folder='templates')

COVERAGE = (
 ('PO Type name / color / status edits','Supported','Verified before/after values, latest effective edit and current uniqueness validation.'),
 ('Order-level Planned ETD edit','Supported before dispatch','Latest effective edit; no single-PO or multi-PO Dispatch lineage. Uses existing ETD service.'),
 ('Unused Warehouse Holding creation','Supported','Entire reservation must be unused. Canonical Cancel releases reservations only; physical stock is unchanged.'),
 ('Holding release / partially transferred Holding','Blocked / existing workflow','Release reversal does not recreate reservations. Review available stock and create a new validated Holding; Transfers must be resolved first.'),
 ('Inventory / relocation / receipt / placement','Existing correction workflow','No safe automated reverse-movement handler is registered here. Current stock, reservations, downstream usage and physical evidence require the existing reviewed workflow.'),
 ('Transfer Out / Return','Existing correction / return workflow','Never pretend physically shipped goods returned, and never restore the same quantity twice.'),
 ('Shipments / Procurement state changes','Existing correction workflow','Review current Dispatch/Receipt lineage and use allowed transitions; no backward status overwrite.'),
 ('Invoices / Operations / Bookings / Delivery Requests','Existing correction workflow','Use canonical cancellation/correction. Remaining quantities are not copied from old snapshots.'),
 ('Tasks / other master-data edits','Existing correction workflow','Use existing validated edits; message history and dependencies are retained. No arbitrary snapshot restore.'),
 ('Passwords / sessions / OAuth / sent email / external payments','Not reversible','No secrets captured; no old credentials restored; no sent communication recalled or replayed.'),
 ('Incomplete old history','History unavailable','No invented before-values, bulk classification or historical snapshot backfill.'),
)

@bp.before_request
def reject_inactive_access():
    if current_user.is_authenticated and getattr(current_user,'access_status','ACTIVE')!='ACTIVE':
        abort(403)

@bp.after_request
def protect_response(response):
    response.headers['Cache-Control']='no-store, private'
    response.headers['Pragma']='no-cache'
    return response


def _auth_version():
    # Existing session version is the authority, not a client JSON field.
    return int(session.get('auth_version',0))


def _public_links(data, event=None):
    from SIERRA_HEALTHCARE.app.core.reference_presentation import linked_text
    if event is None and data.get("action_id"):
        event = _event(data["action_id"])
    endpoint=data.pop('correction_endpoint',None)
    data['correction_url']=url_for(endpoint) if endpoint and endpoint in current_app.view_functions else None
    for dependency in data.get('dependencies',[]):
        if event is not None:
            if (event.entity_type in ('WarehouseStockHolding','warehouse_stock_holding')
                    and dependency.get('reference') == event.reference):
                dependency['holding_id'] = str(event.entity_id)
            dependency['reference'] = linked_text(event, dependency.get('reference'))
        if dependency.get('audit_id'):
            dependency['url']=url_for('admin_reversals.view_event',event_id=int(dependency['audit_id']))
        elif dependency.get('transfer_id') and 'transfer_out.list_transfers' in current_app.view_functions:
            dependency['url']=url_for('transfer_out.list_transfers',q=dependency.get('reference') or '')
        elif dependency.get('holding_id') and 'warehouse_stock_holdings.list_holdings' in current_app.view_functions:
            from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHolding
            holding=db.session.get(WarehouseStockHolding,int(dependency['holding_id']))
            if holding is not None: dependency['reference']=holding.display_reference
            dependency['url']=url_for('warehouse_stock_holdings.list_holdings',open=dependency['holding_id'])
    return data


def _schema_error():
    db.session.rollback()
    return jsonify(ok=False,message='Action History & Revert requires the additive 20261024_0095 schema. No database changes were attempted. Validate the migration on an isolated restored PostgreSQL database.'),503


@bp.get('/')
@login_required
@admin_required
def history():
    try:
        if request.args.get('_facets')=='1':
            from SIERRA_HEALTHCARE.app.core.facets import render_facets,enum
            from .queries import history_statement
            return render_facets(lambda a:history_statement(a,timezone_name=current_app.config.get('APP_TIMEZONE','Asia/Riyadh'))[0],
                {'eligibility':enum(*[key for key in FILTER_STATES if key])})
        page,filters=history_page(request.args,timezone_name=current_app.config.get('APP_TIMEZONE','Asia/Riyadh'))
        enabled=activation_time()
        return render_template('admin_reversals/history.html',history_page=page,filters=filters,
                               filter_states=FILTER_STATES,activation_at=enabled,coverage=COVERAGE)
    except ReversalError as exc:
        return render_template('admin_reversals/unavailable.html',message=str(exc)),400
    except ProgrammingError:
        db.session.rollback()
        return render_template('admin_reversals/unavailable.html',message='Action History & Revert schema is not available. Validate and apply revision 20261024_0095 only through the normal backed-up migration procedure. No schema changes were attempted here.'),503


@bp.get('/<int:event_id>')
@login_required
@admin_required
def view_event(event_id):
    try:
        event=_event(event_id)
        result=_public_links(assess(event).public(), event=event)
        actor=db.session.scalar(select(User.username).where(User.id==event.actor_id)) if event.actor_id else None
        review=committed_review(event)
        original={'id':str(event.id),'reference':event.display_reference or '—','summary':event.display_summary,
                  'action':event.action.replace('_',' ').title(),'module':event.module.replace('_',' ').title(),
                  'actor':actor or 'System / historical actor','date':format_business_datetime(event.created_at)}
        return render_template('admin_reversals/detail.html',original=original,assessment=result,reversal=None,committed_review=review)
    except ReversalError as exc:
        return render_template('admin_reversals/unavailable.html',message=str(exc)),404
    except ProgrammingError:
        return _schema_error()


@bp.post('/<int:event_id>/preview')
@login_required
@admin_required
def preview(event_id):
    try:
        result=preview_reversal(action_id=event_id,actor_id=current_user.id,auth_version=_auth_version())
        result=_public_links(result)
        db.session.rollback()  # release read transaction before the Admin reviews
        return jsonify(ok=True,preview=result)
    except PermissionError:
        db.session.rollback();abort(403)
    except ReversalError as exc:
        db.session.rollback();return jsonify(ok=False,message=str(exc)),400
    except ProgrammingError:
        return _schema_error()


@bp.post('/<int:event_id>/confirm')
@login_required
@admin_required
def confirm(event_id):
    payload=request.get_json(silent=True)
    if not isinstance(payload,dict):
        return jsonify(ok=False,message='A JSON confirmation is required.'),400
    # Data is allowlisted; reject attempts to inject target IDs/values or SQL.
    if set(payload) - {'preview_token','reason','confirmed','current_password'}:
        return jsonify(ok=False,message='Unsupported confirmation fields. Review a new server-generated preview.'),400
    try:
        result=confirm_reversal(action_id=event_id,actor_id=current_user.id,auth_version=_auth_version(),
            preview_token=payload.get('preview_token'),reason=payload.get('reason'),confirmed=payload.get('confirmed'),
            password=payload.get('current_password'))
        result['history_url']=url_for('admin_reversals.view_event',event_id=event_id)
        return jsonify(result)
    except PermissionError:
        abort(403)
    except ReauthenticationError as exc:
        return jsonify(ok=False,message=str(exc)),403
    except ReversalConflict as exc:
        return jsonify(ok=False,message=str(exc),refresh_preview=True),409
    except ReversalError as exc:
        return jsonify(ok=False,message=str(exc)),400
    except ProgrammingError:
        return _schema_error()
    except Exception:
        # No exception payload/SQL/credentials in the browser. SQLAlchemy session
        # is already rolled back by the service; repeat defensively.
        db.session.rollback()
        return jsonify(ok=False,message='Reversal could not be completed. No partial reversal was committed. Review the history before retrying.'),500
