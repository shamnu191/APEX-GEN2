"""Healthcare-only availability plans, with existing CSRF and permissions."""
from io import BytesIO
import json
from flask import jsonify, request, render_template, url_for, send_file, redirect
from flask_login import login_required, current_user
from sqlalchemy import select, func, or_
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.security import permission_required, module_permissions
from SIERRA_HEALTHCARE.app.core.excel import xlsx_multi_sheet_response_bytes
from . import direct_services as service, direct_io, rules
from .direct_models import DirectAllocation as Header, DirectAllocationLine as Line
from .excel_book_io import MAX_FILE_BYTES, ExcelBookingFileError


def report(header):
    rows = service.record_rows(header)
    summary, batches, locations = [], [], []
    for row in rows:
        identity = [header.reference, row['excel_row'], row.get('po_number',''), row.get('line_number',''), row['item_name'], row['item_code']]
        summary.append(identity+[int(row['requested_qty']),int(row['qty']),int(row['unallocated']),row['allocation_status'],
            'Not Required' if header.link_status=='NOT_REQUIRED' else 'Historical Direct Entry',int(row['active_qty']),header.status,
            'Availability Check Only' if header.link_status=='NOT_REQUIRED' else 'Historical Direct Entry'])
        for b in row['display_batches']:
            batches.append(identity+[b['batch'],b['mfg_date'],b['exp_date'],int(b['qty'])])
        for b in row['batches']:
            locations.append(identity+[b['batch'],b.get('mfg_date'),b.get('exp_date'),b['warehouse'],b['location'],
                b['inventory_id'],b['allocation_id'],int(b['qty'])])
    base=['Allocation Reference','Upload Row Number','PO Number','Line Number','Product Name','Item Code']
    specs=[]
    for name, headers, data in [
        ('Allocation Summary',base+['Requested Qty','Proposed Qty' if header.link_status=='NOT_REQUIRED' else 'Original Allocated Qty','Shortfall Qty','Availability Result','PO Link Status','Active Reserved Qty','Record Status','Allocation Mode'],summary),
        ('Batch Allocation',base+['Batch','MFG','EXP','Proposed Qty' if header.link_status=='NOT_REQUIRED' else 'Original Allocated Qty'],batches),
        ('Location Allocation',base+['Batch','MFG','EXP','Warehouse','Physical Location','Inventory Receipt ID','Inventory Allocation ID','Proposed Qty' if header.link_status=='NOT_REQUIRED' else 'Original Allocated Qty'],locations)]:
        specs.append(dict(name=name,headers=headers,rows=data,report_name=('AVAILABILITY CHECK — ' if header.link_status=='NOT_REQUIRED' else 'HISTORICAL DIRECT ENTRY — ')+header.reference,
            typed_value_formats=True,text_columns=['Allocation Reference','PO Number','Line Number','Item Code','Batch','Inventory Receipt ID','Inventory Allocation ID'],
            wrap_columns=['Product Name','MFG','EXP','Physical Location'],column_widths={h:24 if h!='Product Name' else 40 for h in headers}))
    return xlsx_multi_sheet_response_bytes(specs,report_name='Direct Entry Availability — Proposed Quantities Only'
        if header.link_status=='NOT_REQUIRED' else 'Historical Direct Entry — Original Reservation History')


def register_direct(bp):
    view=permission_required('operations_booked_qty','view')
    edit=permission_required('operations_booked_qty','edit')
    @bp.get('/direct/template.xlsx')
    @login_required
    @edit
    def direct_template():
        service.require_access(current_user,edit=True)
        return send_file(BytesIO(direct_io.template_bytes()),as_attachment=True,download_name='Direct_Allocation_Template.xlsx',
                         mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    @bp.post('/api/direct/upload')
    @login_required
    @edit
    def direct_upload():
        service.require_access(current_user,edit=True)
        if request.form.get('allocation_mode') != 'DIRECT_ENTRY': raise rules.AllocationError('Choose Direct Entry for this availability check.')
        if any(request.form.get(k) for k in ('minimum_coverage','distribution_percent','draft_id','review_token')):
            raise rules.AllocationError('Direct Entry does not use Sales PO percentages or booking drafts. Reopen Upload Excel.')
        upload=request.files.get('file')
        if not upload or not upload.filename.lower().endswith('.xlsx'): raise rules.AllocationError('Choose the Direct Entry XLSX workbook.')
        try:
            choices=json.loads(request.form.get('item_choices') or '{}')
        except (ValueError,TypeError): raise rules.AllocationError('Choose valid Item Master matches.') from None
        try:
            header,errors,repeated=service.allocate(current_user,upload.stream.read(MAX_FILE_BYTES+1),request.form.get('submission_token'),choices)
        except ExcelBookingFileError as exc: raise rules.AllocationError(str(exc)) from None
        if errors:
            db.session.rollback()
            return jsonify(ok=False,message='Resolve these rows before checking availability.',errors=errors),422
        result={'ok':True,'id':str(header.id),'reference':header.reference,'repeated':repeated,
                'view_url':url_for('auto_allocation.direct_view',allocation_id=header.id),
                'message':'Availability proposal saved. No stock was booked or reserved.'}
        db.session.commit()
        return jsonify(result),200 if repeated else 201

    @bp.get('/direct')
    @login_required
    @view
    def direct_list():
        from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
        per_page = list_size()
        service.require_access(current_user)
        page=max(1,min(request.args.get('page',1,type=int),1000000));search=str(request.args.get('q') or '').strip()[:120]
        stmt=select(Header)
        if search:
            pattern='%'+search.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
            stmt=stmt.where(or_(Header.reference.ilike(pattern,escape='\\'),select(Line.id).where(Line.allocation_id==Header.id,
                or_(Line.po_number.ilike(pattern,escape='\\'),Line.line_number.ilike(pattern,escape='\\'))).exists()))
        count=db.session.scalar(select(func.count()).select_from(stmt.subquery()))
        pages=max(1,(count+per_page-1)//per_page);page=min(page,pages)
        headers=list(db.session.scalars(stmt.order_by(Header.created_at.desc(),Header.id.desc()).limit(per_page).offset((page-1)*per_page)))
        return render_template('auto_allocation/direct_list.html',page_navigation=None,headers=headers,page=page,pages=pages,total=count,search=search)

    @bp.get('/direct/<int:allocation_id>')
    @login_required
    @view
    def direct_view(allocation_id):
        header=service.get_record(current_user,allocation_id)
        return render_template('auto_allocation/direct_view.html',page_navigation=None,record=header,rows=service.record_rows(header),
            can_edit=module_permissions(current_user,'operations_booked_qty').edit,snapshot=service.proposal_snapshot(header))

    @bp.get('/api/direct/<int:allocation_id>/lines/<int:line_id>/sources')
    @login_required
    @view
    def direct_sources(allocation_id,line_id):
        result=service.proposal_sources(current_user,allocation_id,line_id,search=request.args.get('q'),
            warehouse_id=request.args.get('warehouse_id'),page=request.args.get('page',1,type=int) or 1)
        return jsonify(ok=True,**result)

    @bp.post('/api/direct/<int:allocation_id>/proposal')
    @login_required
    @edit
    def direct_update_proposal(allocation_id):
        from apex_runtime.workflow import public_view
        from apex_runtime.workflow_provider import WorkflowProvider
        header=service.update_proposal(current_user,allocation_id,request.get_json(silent=True))
        rows=service.record_rows(header)
        workflow=public_view(WorkflowProvider('SIERRA_HEALTHCARE.app',current_user).direct_allocation(header.id))
        workflow['details_url']=url_for('auto_allocation.direct_view',allocation_id=header.id)
        result={'ok':True,'snapshot':service.proposal_snapshot(header),
                'html':render_template('auto_allocation/_direct_rows.html',record=header,rows=rows,can_edit=True),
                'workflow':workflow,
                'message':'Availability proposal updated. No stock was booked or reserved.'}
        db.session.commit()
        return jsonify(result)

    @bp.get('/direct/<int:allocation_id>/report.xlsx')
    @login_required
    @view
    def direct_report(allocation_id):
        header=service.get_record(current_user,allocation_id)
        return send_file(report(header),as_attachment=True,download_name=header.reference+'_Allocation.xlsx',mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    @bp.post('/direct/<int:allocation_id>/close')
    @login_required
    @edit
    def direct_close(allocation_id):
        header,repeated=service.close(current_user,allocation_id,request.form.get('action'),request.form.get('reason'))
        db.session.commit()
        return redirect(url_for('auto_allocation.direct_view',allocation_id=header.id),code=303)
