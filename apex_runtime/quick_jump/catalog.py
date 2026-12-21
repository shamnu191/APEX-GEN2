"""The searchable surface is an explicit allowlist. No schema or table scans at runtime."""
from dataclasses import dataclass
from functools import lru_cache
import re

@dataclass(frozen=True)
class Source:
    key: str
    table: str
    fields: tuple
    kind: str
    owner: str = 'id'
    bridge: tuple = ()

    def expression(self, alias=''):
        values = [f'upper(btrim({alias}{field}::text))' for field in self.fields]
        if len(values) == 1:
            return values[0]
        return 'ARRAY[' + ','.join(values) + ']'

    def match(self):
        return self.expression() + (' = upper(:needle)' if len(self.fields)==1
                                    else ' @> ARRAY[upper(:needle)]')

    @property
    def index(self):
        return 'apx_jump_' + self.key


@lru_cache(maxsize=2)
def sources(workspace):
    out = []
    def add(key, table, fields, kind=None, owner='id', bridge=()):
        spec=Source(key,table,tuple(fields.split()),kind or key,owner,bridge)
        assert all(re.fullmatch('[a-z][a-z_0-9]*', name)
                   for name in (key,table,owner,*spec.fields,*bridge))
        out.append(spec)
    add('task','tasks','task_ref')
    add('item','items','item_ref item_code nupco_code')
    add('supplier','suppliers','supplier_ref')
    add('type','item_types','code')
    add('hospital','hospital_item_codes','hospital_code')
    add('warehouse','warehouses','warehouse_code')
    add('place','locations','location_ref')
    add('po','purchase_orders','po_ref')
    add('amendment','purchase_order_amendments','amendment_ref','po','purchase_order_id')
    add('response','supplier_responses','response_ref supplier_reference','po','purchase_order_id')
    add('cancellation','purchase_order_cancellation_requests','request_ref','po','purchase_order_id')
    add('shortfall','purchase_order_shortfalls','shortfall_ref')
    add('dispatch','purchase_order_dispatches','dispatch_ref')
    add('ready','ready_to_ship','ready_ref')
    add('shipment','shipments','shipment_ref bl_number container_number')
    add('shipbatch','shipment_line_batches','batch_number' + (' batch_ref' if workspace=='healthcare' else ''),'shipment','shipment_line_id',('shipment_lines','id','shipment_id'))
    add('receipt','warehouse_receipts','receipt_ref batch')
    add('inbound','inbound_receipts','receipt_ref')
    add('stock','inventory_receipts','inventory_ref batch')
    add('movement','stock_activities','activity_ref')
    add('movement_origin','stock_activities','source_reference')
    add('adjust','stock_adjustment_requests','reference')
    add('damage','warehouse_damage_reports','damage_ref')
    add('shortage','warehouse_shortage_reports','shortage_ref')
    add('hold','warehouse_stock_holdings','holding_ref')
    add('transfer','transfer_outs','transfer_ref external_reference')
    add('returned','transfer_out_returns','return_ref','transfer','transfer_out_id')
    add('batchout','transfer_out_lines','batch','transfer','transfer_out_id')
    add('sales','operations_orders','external_po_number operations_ref')
    add('internal','operations_order_lines','hospital_internal_po','line')
    add('booking','operations_bookings','booking_ref')
    add('allocate','operations_batch_allocations','allocation_ref','booking','operations_booking_id')
    add('header','operations_booking_headers','booking_ref')
    add('invoice','invoices','invoice_number gr_number sus_number asn_number' + (' customer_reference e_inv_number deletion_reference' if workspace=='healthcare' else ''))
    add('raw','raw_requests','reference')
    add('rawout','raw_dispatches','reference','raw','request_id')
    add('rawin','raw_receipts','reference','raw','dispatch_id',('raw_dispatches','id','request_id'))
    add('order_change','purchase_order_cancellation_actions','action_ref','po','purchase_order_id')
    add('email','purchase_order_email_attempts','email_ref','po','purchase_order_id')
    add('confirmed','supplier_confirmation_events','supplier_reference','po','purchase_order_id')
    add('shipment_event','shipment_activities','activity_ref','shipment','shipment_id')
    add('staged','ready_dispatch_batches','batch_ref','dispatch_batch')
    add('legacy_removal','inventory_stock_removals','removal_ref','stock','inventory_receipt_id')
    add('warehouse_batch','inbound_receipt_batches','batch','inbound','inbound_receipt_line_id',('inbound_receipt_lines','id','inbound_receipt_id'))
    add('transfer_batch','transfer_out_batch_lines','batch','transfer','transfer_out_id')
    add('return_batch','transfer_out_return_lines','batch','transfer','return_id',('transfer_out_returns','id','transfer_out_id'))
    add('raw_batch','raw_lots','batch','raw','dispatch_id',('raw_dispatches','id','request_id'))
    add('sales_approval','sales_order_approvals','request_ref')
    add('approval_po','sales_order_approvals','po_number hospital_internal_po','sales_approval')
    add('sales_request','sales_order_requests','request_ref','sales','approved_order_id')
    if workspace=='healthcare':
        add('amended','invoice_history','history_ref','invoice','invoice_id')
        add('return_coverage','customer_delivery_coverage_adjustments','adjustment_ref','transfer','transfer_return_id',('transfer_out_returns','id','transfer_out_id'))
        add('recon_physical','customer_delivery_reconciliation_physical','physical_ref','iline','reconciliation_id',('customer_delivery_reconciliation_coverages','reconciliation_id','invoice_line_id'))
        add('connection','customer_delivery_arrangements','arrangement_ref','transfer','id',('customer_delivery_shipments','arrangement_id','transfer_out_id'))
        add('coverage','customer_delivery_coverages','coverage_ref','transfer','shipment_id',('customer_delivery_shipments','id','transfer_out_id'))
        add('physical','customer_delivery_physical','physical_ref','transfer','shipment_id',('customer_delivery_shipments','id','transfer_out_id'))
        add('fix','customer_delivery_connection_corrections','correction_ref','invoice','invoice_id')
        add('reconciled','customer_delivery_reconciliation_coverages','coverage_ref','iline','invoice_line_id')
        add('reconciliation','customer_delivery_reconciliations','reconciliation_ref','iline','id',('customer_delivery_reconciliation_coverages','reconciliation_id','invoice_line_id'))
        add('committed','customer_delivery_reconciliation_commitments','commitment_ref','iline','invoice_line_id')
        add('direct_sheet','direct_excel_allocations','reference')
        add('draft_line','auto_allocation_draft_lines','booking_reference','auto','draft_id')
        add('reopen','delivery_request_reopenings','reopen_ref','dr','delivery_request_id')
        add('note_event','celiac_note_events','reference','celiac','note_id')
        add('note_link','delivery_note_po_links','link_ref','note','delivery_note_id')
        add('note_log','delivery_note_history','history_ref','note','delivery_note_id')
        add('covered','delivery_note_po_link_coverages','line_ref','note','link_id',('delivery_note_po_links','id','delivery_note_id'))
        add('note_actual','delivery_note_po_link_physical','line_ref','note','link_id',('delivery_note_po_links','id','delivery_note_id'))
        add('remark','invoice_remarks','remark_ref','invoice','invoice_id')
        add('cancel_line','invoice_cancellation_lines','cancellation_line_ref','iline','invoice_line_id')
        add('submitted','invoice_final_submission_links','link_ref','invoice','invoice_id')
        add('market_line','invoice_marketplace_lines','link_line_ref','iline','invoice_line_id')
        add('market_link','invoice_marketplace_links','link_ref','invoice','invoice_id')
        add('incoming_batch','incoming_shipment_batches','batch_number','handover','line_id',('incoming_shipment_lines','id','handover_id'))
        add('revision','celiac_denomination_revisions','revision_ref','denom','configuration_id',('celiac_item_configurations','id','item_id'))
        add('glbatch','healthcare_guarantee_letter_lines','batch','gl','letter_id')
        add('samplebatch','damage_sample_lines','batch','damage_sample','request_id')
        add('asn','asn_booking_headers','asn_number proforma_number')
        add('dr','delivery_requests','request_ref')
        add('offer','delivery_request_offers','offer_ref','dr','delivery_request_id')
        add('note','delivery_notes','note_ref customer_reference')
        add('noteline','delivery_note_lines','line_ref','note','delivery_note_id')
        add('celiac','celiac_notes','reference')
        add('gl','healthcare_guarantee_letters','reference proforma_number')
        add('iline','invoice_lines','line_ref')
        wf='gr_number proforma_number rgr_number marketplace_reference nupco_gr_number nupco_invoice_number hospital_portal_reference hospital_approval_reference payment_reference'
        add('workflow','invoice_workflows','workflow_ref '+wf.removeprefix('gr_number '),'invoice','invoice_id')
        add('lineflow','invoice_line_workflows','line_workflow_ref asn_number '+wf,'iline','invoice_line_id')
        add('payment','invoice_payments','payment_ref external_reference','invoice','invoice_id')
        add('icancel','invoice_cancellations','cancellation_ref','invoice','invoice_id')
        add('submission','invoice_final_submissions','submission_ref external_reference','invoice','id',('invoice_final_submission_links','final_submission_id','invoice_id'))
        add('market','invoice_marketplace_submissions','submission_ref external_reference','invoice','id',('invoice_marketplace_links','submission_id','invoice_id'))
        add('delivery','customer_delivery_shipments','shipment_ref','transfer','transfer_out_id')
        add('reference','customer_booking_invoice_allocations','allocation_ref','iline','invoice_line_id')
        add('damage_sample','damage_sample_requests','reference serial_number')
        add('auto','auto_allocation_drafts','draft_ref')
        add('expiry','expired_returns','return_ref')
        add('penalty','sales_po_penalties','penalty_reference','line','operations_order_line_id')
        add('doe','sales_doe_entries','doe_reference','line','operations_order_line_id')
        add('handover','incoming_shipment_handovers','source_reference dispatch_reference bl_number container_number')
        add('incoming','incoming_shipment_lines','source_po_reference','handover','handover_id')
        add('denomination','celiac_item_denominations','denomination_ref','denom','item_id')
        add('config','celiac_item_configurations','configuration_ref','denom','item_id')
    else:
        add('local_receipt','life_receipt_acknowledgements','source_receipt_reference batch_number','dispatch','dispatch_id')
        add('shipment_receipt','shipment_receipt_acknowledgements','destination_receipt_ref batch_number','shipment','shipment_id')
        add('source_supplier','flow_catalog_supplier','source_ref','supplier','supplier_id')
        add('line_ref','flow_work','item_line_reference','work')
        add('child','flow_child','reference','work','id',('flow_work','child_id','id'))
        add('customerpo','life_customer_orders','customer_order_reference','po','purchase_order_id')
        add('customer_order','life_sales_order_customers','customer_order_reference','sales','operations_order_id')
        add('floor','flow_line','code')
        add('batch','flow_batch','batch_number')
        add('dispatch_req','flow_delivery_request','source_reference')
        add('request_po','flow_delivery_request','source_po_reference','dispatch_req')
    assert len(set(row.index for row in out))==len(out)
    return tuple(out)

