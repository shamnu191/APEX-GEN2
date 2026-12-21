"""Workspace-local destinations, identity columns and native detail links."""
from dataclasses import dataclass
from functools import lru_cache
from flask import url_for, current_app

# Some masters expose a JSON editor only. Show a bounded, read-only record
# within their own register instead of sending the browser to the JSON route.
DETAIL_FIELDS={
    'supplier':'name is_active', 'type':'name is_active', 'hospital':'hospital_code',
    'warehouse':'warehouse_name is_active is_rack_based is_3d_enabled',
    'pending':'status placed_at planned_etd', 'opened':'status placed_at planned_etd',
    'shortfall':'status ordered_qty confirmed_qty shortfall_qty created_at',
    'receipt':'batch mfg_date exp_date received_qty accepted_qty missing_qty created_at',
    'inbound':'source_type status created_at updated_at',
    'hold':'held_for status created_at cancelled_at',
    'ohold':'held_for status created_at cancelled_at',
    'floor':'name active created_at', 'denom':'item_name is_active',
    'loaded':'transit_at delivered_at eta', 'raw':'created_at',
    'dispatch_req':'state qty desired source_po_reference source_line_number created_at',
    'review':'status ordered confirmed due_date',
}


@dataclass(frozen=True)
class Target:
    key: str
    node: str
    table: str
    label: str
    status: str
    endpoint: str
    name: str
    icon: str
    color: str
    action: str

    def link(self, identity, reference):
        if self.key in ('item','material') and current_app.extensions['apex_jump_workspace']=='life':
            return url_for('flow.master_details',kind='finished' if self.key=='item' else 'raw',item_id=identity)
        if self.key=='raw' and self.endpoint=='raw.delivery':
            return url_for(self.endpoint,view='requests',q=reference)
        if self.key=='dispatch_req':
            return url_for(self.endpoint,status='all',q=reference)
        if self.key=='header':
            return url_for(self.endpoint,schedule_selected='asn:'+str(identity))
        if self.key=='schedule_dr':
            return url_for(self.endpoint,schedule_selected='drq:'+str(identity))
        endpoint, _, field = self.action.partition(' ')
        if not field:
            field, endpoint = endpoint, self.endpoint
        value = identity
        if field.startswith('?'):
            value, field = reference, field[1:]
        if field.startswith('+'):
            value, field = 'D'+str(identity), field[1:]
        return url_for(endpoint, **{field:value}) if field else None


@lru_cache(maxsize=2)
def targets(w):
    life=w=='life'
    out={}
    def add(key, table, label, status, endpoint, title, icon='so', action='?q', node=None):
        color={'so':'jBlue','invoice':'jBlue','asn':'jTeal','moveOut':'jTeal',
               'delivery':'jAmber','schedule':'jPurple','tasks':'jPurple','shelf':'jTeal',
               'factory':'jTeal','panels':'jBlue','date':'jPurple'}[icon]
        if key in ('note','celiac'): icon,color='so','jAmber'
        if key=='stock': color='jBlue'
        if key=='qa': icon,color='schedule','jPurple'
        if key=='finished': icon,color='asn','jBlue'
        out[key]=Target(key,node or key,table,label,status,endpoint,title,icon,color,action)
    add('task','tasks','task_ref','status','tasks.list_tasks','Tasks','tasks','tasks.task_details task_id')
    add('item','items','item_code','item_name','items.list_items','Finished Products' if life else 'Item Master','shelf','open_item')
    add('supplier','suppliers','supplier_ref','name','suppliers.list_suppliers','Supplier Master','panels')
    add('type','item_types','code','name','item_types.list_item_types','Item Type Master','panels')
    add('hospital','hospital_item_codes','hospital_code','','hospital_codes.list_codes','Hospital Codes','panels')
    add('warehouse','warehouses','warehouse_code','warehouse_name','warehouses.list_warehouses','Warehouse Master','shelf')
    add('place','locations','location_ref','main_location','locations.list_locations','Location Master','shelf','open_location')
    add('po','purchase_orders','po_ref','status','procurement.purchase_orders','Purchase Orders','so','open')
    add('own','purchase_orders','po_ref','status','procurement.my_orders','Order Request','so','procurement.my_order_details po_id','po')
    add('pending','purchase_orders','po_ref','status','procurement.pending_orders','Pending Orders','schedule','open','po')
    add('opened','purchase_orders','po_ref','status','procurement.open_orders','Open Orders','so','open','po')
    add('shortfall','purchase_order_shortfalls','shortfall_ref','status','procurement.shortfall_orders','Shortfall Orders','so','open_shortfall')
    add('ready','ready_to_ship','ready_ref','','ready_to_ship.list_ready','Ready to Ship','delivery','ready_to_ship.ready_details ready_id')
    add('shipment','shipments','shipment_ref','status','shipments.upcoming_shipments','Shipments','delivery','open')
    add('receipt','warehouse_receipts','receipt_ref','batch','warehouse_receipts.list_receipts','Warehouse Receipt','shelf')
    add('inbound','inbound_receipts','receipt_ref','status','warehouse_receipts.list_receipts','Warehouse Receipt','shelf')
    add('stock','inventory_receipts','inventory_ref','batch','inventory.list_inventory','Inventory','shelf','open_inventory')
    add('movement','stock_activities','activity_ref','activity_type','inventory.movement_history','Movement History','moveOut','open_activity')
    add('adjust','stock_adjustment_requests','reference','status','stock_adjustment.index','Stock Adjustment','shelf','stock_adjustment.detail adjustment_id')
    add('damage','warehouse_damage_reports','damage_ref','','damage_reports.list_reports','Damage Reports','shelf','damage_reports.view_report report_id')
    add('shortage','warehouse_shortage_reports','shortage_ref','','shortage_reports.list_reports','Shortage Report','shelf','shortage_reports.view_report report_id')
    add('hold','warehouse_stock_holdings','holding_ref','status','warehouse_stock_holdings.list_holdings','Holded Stock by Warehouse' if life else 'Celiac Holding','shelf')
    add('transfer','transfer_outs','transfer_ref','status','transfer_out.list_transfers','Transfer Out','moveOut','open_transfer')
    add('invoice','invoices','invoice_number','status','invoices.list_invoices','Invoices','invoice','invoices.invoice_details invoice_id')
    add('child_booking','operations_bookings','booking_ref','status','operations.booked_qty','Delivery Schedule','schedule','open_booking')
    if not life:
        add('header','operations_booking_headers','booking_ref','','operations.booked_qty','Delivery Schedule','schedule','open_booking')
        add('schedule_dr','delivery_requests','request_ref','status','operations.booked_qty','Delivery Schedule','schedule','schedule_selected')
    add('sales_approval','sales_order_approvals','request_ref','status','operations.sales_approvals','Sales Order Approval','tasks','operations.approval_details request_id')
    add('raw','raw_requests','reference','','raw.delivery' if life else 'raw.requests','Raw Material Delivery Request' if life else 'Raw Material Request','delivery','?q' if life else 'raw.detail rid')
    if life:
        add('review','flow_work','item_line_reference','status','factory.order_requests','Review PO Request','so','?q','work')
        add('work','flow_work','item_line_reference','status','operations.order_tracking','Sales Orders','so','work_id')
        add('floor','flow_line','code','name','flow.production_lines','Production Lines','factory')
        add('material','items','item_code','item_name','flow.raw_materials','Raw Materials','shelf','?q','item')
        add('prod','flow_production_order',"'PRD-'||t.id",'status','flow.production','Production','factory','selected')
        add('direct','flow_direct_order',"'PRD-D'||t.id",'status','flow.production','Production','factory','+selected')
        add('qa','flow_batch','batch_number','status','flow.quality','Quarantine','factory','batch_id','batch')
        add('finished','flow_batch','batch_number','status','flow.finished','Finished Products','factory','batch_id','batch')
        add('dispatch_req','flow_delivery_request','source_reference','state','flow.dispatch_requests','Dispatch Request','delivery')
        add('loaded','flow_load',"(select dispatch_ref from purchase_order_dispatches where id=t.dispatch_id)",'','flow.dispatched','Dispatched','delivery')
        add('shipping','flow_batch','batch_number','status','flow.shipping','Ready to Dispatch','moveOut','batch_id','batch')
    else:
        add('sales','operations_orders','external_po_number','operations_ref','operations.order_tracking','Sales PO','so','po_id')
        add('asn','asn_booking_headers','asn_number','status','asn_booking.index','ASN Booking','asn','asn_booking.detail asn_id')
        add('dr','delivery_requests','request_ref','status','delivery_requests.list_requests','Delivery Requests','delivery','delivery_requests.request_details request_id')
        add('mine','delivery_requests','request_ref','status','delivery_requests.operations_requests','My Delivery Requests','delivery','delivery_requests.operations_request_details request_id','dr')
        add('approval','delivery_requests','request_ref','status','delivery_requests.approval_list','Delivery Request Approval','tasks','delivery_requests.approval_details request_id','dr')
        add('note','delivery_notes','note_ref','status','delivery_notes.list_notes','Delivery Notes','delivery','selected')
        add('celiac','celiac_notes','reference','status','celiac_notes.index','Celiac Delivery Notes','delivery','id')
        add('gl','healthcare_guarantee_letters','reference','po_number','guarantee_letters.index','GL','invoice','guarantee_letters.detail letter_id')
        add('damage_sample','damage_sample_requests','reference','status','damage_samples.index','Damage and Samples','shelf','damage_samples.detail record_id')
        add('direct_sheet','direct_excel_allocations','reference','status','auto_allocation.hub','Auto Allocation','panels','auto_allocation.direct_view allocation_id')
        add('auto','auto_allocation_drafts','draft_ref','status','auto_allocation.hub','Auto Allocation','panels','auto_allocation.draft_view draft_id')
        add('expiry','expired_returns','return_ref','po_number','expired_return.index','Expired Return','shelf','expired_return.detail return_id')
        add('handover','incoming_shipment_handovers','source_reference','status','warehouse_receipts.list_receipts','Warehouse Receipt','shelf','open_incoming')
        add('denom','items','item_code','item_name','celiac_denominations.index','Item Celiac Denomination','shelf')
        add('ohold','warehouse_stock_holdings','holding_ref','status','operations_stock_holdings.list_holdings','Stock Holding','shelf','?q','hold')
    return out
