"""Reviewed 0321 read policies; business mutations always use local PostgreSQL."""


def install_healthcare_datasets(app):
    from apex_runtime.business_cache import register_dataset
    fields = '''ok rows id reference po_number issue_date creator line_count item_count batch_count
        document_status asn_id asn_number proforma_number booking_status delivery_date
        page pages per_page total recipient attention template_version wording closing_wording
        lines void_reason po_line_id item_id inventory_id line_number item_name item_code batch
        mfg_date exp_date quantity uom'''.split()
    from apex_runtime.business_cache import registry
    catalog=registry()['workspaces']['healthcare']
    sources=sorted(set(catalog['source_profiles'][catalog['policies']['asn_booking.index']['sources_profile']]) | {
        'healthcare_guarantee_letters','healthcare_guarantee_letter_lines',
        'healthcare_guarantee_letter_stock','healthcare_guarantee_letter_asns',
        'healthcare_guarantee_letter_asn_allocations','users'})
    for endpoint, kind in (('index','html'), ('records','json'), ('detail','html'), ('preview','html')):
        name='guarantee_letters.'+endpoint
        register_dataset(app,'healthcare',dict(key=name,endpoint=name,methods=['GET'],
            format=kind,fields=fields,sources=sources,read_only=True,
            authorization='Live GL submodule grant and existing authorized Sales PO/item scope',
            page=endpoint=='index',requires_window_authorization=True))
