"""Attach read-only workflow facts only AFTER existing route authorization.

No global business-data endpoint is introduced. Stage requests revisit the same
record URL and therefore pass the same permission and row-scope checks.
"""
import json
import re
from html import escape
from flask import request, current_app, g, jsonify
from flask_login import current_user
from apex_runtime.workflow import public_view
from apex_runtime.workflow_provider import WorkflowProvider

ROUTES={
    'auto_allocation.direct_view':('direct_allocation','allocation_id'),
    'factory_proposals.proposal_details':('factory_proposal','proposal_id'),
    'procurement.review_cancellation_page':('cancellation','request_id'),
    'procurement.dispatch_details':('dispatch','dispatch_id'),
    'factory_dispatch.dispatch_details':('dispatch','dispatch_id'),
    'local_factory_receiving.local_order_details':('local_receiving','po_id'),
    'procurement.my_order_details':('procurement','po_id'),
    'procurement.my_order_preview':('procurement','po_id'),
    'procurement.po_details':('procurement','po_id'),
    'procurement.order_status':('procurement','po_id'),
    'factory.order_details':('factory','po_id'),
    'factory.confirmed_order_details':('factory','po_id'),
    'factory_dispatch.dispatch_history':('factory','po_id'),
    'factory_dispatch.ready_stage_form':('factory','po_id'),
    'operations.order_tracking':('sales','?po_id'),
    'operations.delivery_schedule_preview':('booking','booking_id'),
    'operations.booking_details':('booking','booking_id'),
    'operations.delivery_request_schedule_preview':('request','request_id'),
    'operations.approval_details':('sales_approval','request_id'),
    'asn_booking.detail':('asn','asn_id'),'asn_booking.preview':('asn','asn_id'),
    'warehouse_stock_holdings.details':('holding','holding_id'),
    'operations_stock_holdings.detail_page':('holding','holding_id'),
    'operations_stock_holdings.details':('holding','holding_id'),
    'delivery_requests.request_details':('request','request_id'),
    'delivery_requests.operations_request_details':('request','request_id'),
    'delivery_requests.approval_details':('request','request_id'),
    'transfer_out.transfer_details':('transfer','transfer_id'),
    'transfer_out.return_transfer':('transfer','transfer_id'),
    'shipments.shipment_details':('shipment','shipment_id'),
    'warehouse_receipts.receipt_details':('receiving','shipment_id'),
    'inventory.inventory_details':('inventory','receipt_id'),
    'inventory.allocate_pending_line':('inbound_line','line_id'),
    'expired_stock.details':('expired','receipt_id'),
    # The Operations invoice register mounts its committed API lifecycle itself.
    # Never inject the old receipt-only tracker for legacy selected_invoice links.
    'invoices.invoice_details':('invoice','invoice_id'),
    'invoices.invoice_quick_view':('invoice','invoice_id'),
    'auto_allocation.draft_view':('auto_allocation','draft_id'),
    'auto_allocation.draft_details':('auto_allocation','draft_id'),
    'tasks.task_details':('task','task_id'),
    'ready_to_ship.ready_details':('ready','ready_id'),
}

def install(app):
    @app.after_request
    def workflow_response(response):
        spec=ROUTES.get(request.endpoint)
        if (not spec or getattr(g, 'factory_supplier_preview', False) or request.method!='GET' or response.status_code!=200 or not current_user.is_authenticated
            or response.direct_passthrough or request.args.get('_facets')=='1'
            or request.headers.get('X-APEX-Cards-Only')=='1'):
            return response
        kind,key=spec
        identity=request.args.get(key[1:],type=int) if key.startswith('?') else (request.view_args or {}).get(key)
        if not identity or not 0<int(identity)<=9223372036854775807:return response
        provider=WorkflowProvider('SIERRA_HEALTHCARE.app',current_user)
        if kind=='local_receiving' and hasattr(g,'receiving_dispatch'):
            # Only a verified dispatch supplies receiving facts. PO-level
            # quantities, siblings and status stay on Procurement endpoints.
            if g.receiving_dispatch is None:
                response.headers['Cache-Control']='private, no-store'
                return response
            from apex_runtime.workflow import workflow
            dispatch_id, reference, dispatched_at, accounted = g.receiving_dispatch
            value=workflow('local_receiving',dispatch_id,reference,[
                provider.event('dispatched','Dispatched',True,at=dispatched_at,reference=reference),
                provider.event('received','Received',accounted)])
        elif kind=='inbound_line' and getattr(g,'life_receipt_placement',False):
            # The placement card already shows the live receipt-specific
            # physical quantity. Do not add a second balance drill-down.
            response.headers['Cache-Control']='private, no-store'
            return response
        elif kind=='invoice':
            from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import detail_data
            try:detail=detail_data(current_user,identity)
            except PermissionError:return response
            lifecycle=detail['lifecycle']
            stages=[dict(s,rows=[],quantities=[],completed_lines=0,total_lines=0,partial_lines=0,
                excluded_lines=0,show_quantities=False,note=s.get('detail')) for s in lifecycle['stages']]
            cancellation=lifecycle.get('cancellation')
            if cancellation and cancellation['status']=='FULL':
                stages.append(dict(key='cancelled',label='Cancelled',state='cancelled',rows=[],quantities=[],
                    completed_lines=0,total_lines=0,partial_lines=0,excluded_lines=0,show_quantities=False,
                    note=cancellation.get('reason'),evidence={k:v for k,v in {
                        'reference':cancellation.get('reference'),'date':cancellation.get('date_display'),
                        'reason':cancellation.get('reason')}.items() if v}))
            value=dict(schema=1,kind='invoice',id=str(identity),reference=detail['invoice_number'],stages=stages,
                note='Partially Cancelled' if lifecycle['partially_cancelled'] else None)
        elif kind=='sales':value=provider.sales(identity,detail_key=request.args.get('workflow_stage'),page=request.args.get('workflow_page',1,type=int) or 1)
        elif kind=='asn':value=provider.asn(identity,detail_key=request.args.get('workflow_stage'),page=request.args.get('workflow_page',1,type=int) or 1)
        elif kind=='factory':value=provider.procurement(identity,factory=True)
        elif kind=='procurement':value=provider.procurement(identity,open_orders=request.args.get('context','').strip().lower()=='open',pending_orders=request.args.get('context','').strip().lower()=='pending')
        elif kind=='receiving':value=provider.shipment(identity,receiving=True)
        elif kind=='holding' and response.is_json:
            payload=response.get_json()
            detail=payload.get('holding') if isinstance(payload,dict) else None
            if isinstance(detail,dict) and detail.get('purpose')=='CELIAC':
                from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.celiac import holding_workflow
                value=holding_workflow(detail)
            else:value=provider.holding(identity)
        else:value=getattr(provider,kind)(identity)
        if not value:return response
        if request.args.get('workflow_stage'):
            data=public_view(value,detail_key=request.args['workflow_stage'],page=request.args.get('workflow_page',1,type=int) or 1)
            result=jsonify(ok=bool(data),workflow=data)
            result.status_code=200 if data else 404
            result.headers['Cache-Control']='private, no-store'
            result.vary.add('Cookie')
            return result
        value=public_view(value)
        value['details_url']=request.full_path.rstrip('?')
        if response.is_json:
            data=response.get_json()
            if isinstance(data,dict):
                data['workflow']=value
                response.set_data(current_app.json.dumps(data))
        elif response.mimetype=='text/html':
            html=response.get_data(as_text=True)
            marker='<div class="apex-workflow-source" data-apex-workflow="'+escape(json.dumps(value,separators=(',',':')),quote=True)+'"></div>'
            # Preview extraction keeps only its selected-record subtree. Place
            # the source INSIDE that subtree, never in the left record queue.
            match=re.search(r'<(?:article|section|div)\b[^>]*(?:class="[^"]*\baw-detail\b[^"]*"|data-schedule-record="[^"]*"|data-asn-editor(?:[ =])|data-invoice-quick-view-content)[^>]*>',html)
            if not match:match=re.search(r'<section\b[^>]*id="apexMainContent"[^>]*>',html)
            if not match:match=re.search(r'<main\b[^>]*>',html)
            if match:html=html[:match.end()]+marker+html[match.end():]
            else:html=marker+html
            response.set_data(html)
        response.headers['Cache-Control']='private, no-store'
        response.vary.add('Cookie')
        return response
