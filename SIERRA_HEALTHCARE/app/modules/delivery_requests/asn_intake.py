"""Requester entry for original-item ASN requests. No stock or booking writes."""
from datetime import timedelta
from uuid import uuid4

from flask import current_app, flash, jsonify, render_template, request, url_for
from flask_login import current_user, login_required

from apex_runtime.business_dates import today
from ...core.security import module_permissions
from ...core.workflow_actions import begin_action
from .po_submission import saved_reference, submission_key
from ...extensions import db
from .models import REQUEST_MODE_ORIGINAL_ONLY
from .routes import bp, _require_order_tracking_edit
from .services import DeliveryRequestValidationError, create_delivery_request


def require_future(window):
    first = window.get('from', window.get('from_date'))
    last = window.get('to', window.get('to_date'))
    day = today()
    if not first or not last or first <= day or last <= day or first > last:
        raise DeliveryRequestValidationError('Select dates after today in Saudi Arabia, with the end on or after the start.')


def _fields(data):
    if not isinstance(data, dict) or set(data) - {'lines', 'remarks', 'requested_delivery', 'request_key'}:
        raise DeliveryRequestValidationError('Submit original PO lines, requested dates and optional remarks only.')
    timing = data.get('requested_delivery')
    if not isinstance(timing, dict) or set(timing) - {'mode', 'from', 'to'}:
        raise DeliveryRequestValidationError('Enter a valid delivery date or range.')
    if not isinstance(data.get('remarks', ''), str):
        raise DeliveryRequestValidationError('Enter remarks as text.')
    lines = data.get('lines')
    if not isinstance(lines, list) or not 1 <= len(lines) <= 300:
        raise DeliveryRequestValidationError('Select between 1 and 300 Sales PO lines.')
    quantities, pos = {}, {}
    for line in lines:
        if not isinstance(line, dict) or set(line) != {'entry_id', 'po_number', 'quantity'}:
            raise DeliveryRequestValidationError('Use only original PO lines and their requested quantities.')
        raw = str(line['entry_id'])
        if not raw.isascii() or not raw.isdigit() or len(raw) > 19 or not 0 < int(raw) < 2**63:
            raise DeliveryRequestValidationError('Choose a valid Sales PO line.')
        entry_id = int(raw)
        if entry_id in pos:
            raise DeliveryRequestValidationError('The same PO line cannot be added twice.')
        if not isinstance(line['po_number'], str) or not line['po_number'].strip():
            raise DeliveryRequestValidationError('Select a Sales PO for each line.')
        qty = str(line['quantity'])
        if not qty.isascii() or not qty.isdigit() or len(qty) > 19:
            raise DeliveryRequestValidationError('Requested Qty must be a positive whole number.')
        quantities[entry_id] = qty
        pos[entry_id] = line['po_number'].strip()
    return quantities, pos


def render_intake(row=None, *, requester=False):
    config = {'poUrl': url_for('delivery_requests.lookup_operations_pos'),
              'lineUrl': url_for('delivery_requests.lookup_operations_po_lines'),
              'saveUrl': url_for('delivery_requests.asn_request_page'),
              'backUrl': url_for('delivery_requests.request_page'),
              'initial': None}
    if row is None:
        config['submissionKey'] = str(uuid4())
    else:
        from .approval_routes import editor_config
        original = editor_config(row, requester=requester)
        config['atomicResubmission'] = requester
        config.update({key: original[key] for key in ('mode', 'version', 'saveUrl', 'resubmitUrl', 'backUrl')})
        from .quantity_eligibility import preparation_quantity_snapshots_by_line_ids
        limits = preparation_quantity_snapshots_by_line_ids([line.operations_entry_id for line in row.lines])
        lines = []
        for line in row.lines:
            source = line.operations_entry
            snapshot = limits.get(source.id)
            lines.append(dict(operations_entry_id=str(source.id), line_number=source.line_number,
                              po_number=source.order.external_po_number, item_name=line.item.item_name,
                              item_code=line.item.item_code, requested_qty=str(line.requested_qty),
                              requestable_qty=str(max(0, snapshot.bookable_qty) if snapshot else 0)))
        config['initial'] = dict(lines=lines, requested_delivery=original['initial']['requested_delivery'],
                                 remarks=row.remarks or '')
    return render_template('delivery_requests/asn_intake.html', config=config,
                           earliest=(today() + timedelta(days=1)).isoformat(), edited_row=row)


@bp.route('/operations/request/asn', methods=['GET', 'POST'])
@login_required
def asn_request_page():
    _require_order_tracking_edit()
    if request.method == 'GET':
        return render_intake()
    try:
        data = request.get_json(silent=True)
        quantities, pos = _fields(data)
        # A retry from the same review cannot create a second request or task.
        # Older open forms have no key and still use the validated server route.
        action, replay = None, False
        if 'request_key' in data:
            data['request_key'] = submission_key(data['request_key'])
            try:
                action, replay = begin_action(current_user, 'asn_delivery_submit', data)
            except ValueError as exc:
                raise DeliveryRequestValidationError('This review was already submitted with different values. Check My Delivery Requests.') from exc
        if replay:
            reference = saved_reference(action.result)
            request_id = action.result['id']
        else:
            row = create_delivery_request(requested_lines=quantities, requested_by_user=current_user,
                asn_pos=pos, request_mode=REQUEST_MODE_ORIGINAL_ONLY, requested_delivery=data['requested_delivery'],
                remarks=data.get('remarks'), commit=False)
            if row.approval_required or row.status != 'PENDING_ASN_BOOKING':
                raise DeliveryRequestValidationError('The request did not reach ASN Booking Request. Please retry.')
            reference, request_id = row.request_ref, str(row.id)
            if action is not None:
                action.result = dict(id=request_id, sales_po_id='')
        response = dict(ok=True, reference=reference, request_id=request_id, status='PENDING_ASN_BOOKING',
                        redirect_url=url_for('delivery_requests.operations_requests')
                        if module_permissions(current_user, 'operations_delivery_request').view
                        else url_for('operations.order_tracking'))
        db.session.commit()
    except DeliveryRequestValidationError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 400
    except PermissionError:
        db.session.rollback()
        return jsonify(ok=False, error='This request is outside your current access.'), 403
    except Exception:
        db.session.rollback()
        current_app.logger.exception('ASN request save failed for user %s', current_user.id)
        return jsonify(ok=False, error='Unable to save the ASN request. Check My Delivery Requests before retrying.'), 500
    flash(f"ASN Request {response['reference']} sent to ASN Booking Request.", 'success')
    return jsonify(response)
