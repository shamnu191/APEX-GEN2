"""Two-phase, atomic master imports. The client keeps its own file between steps."""
from collections import Counter
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile, BadZipFile
from openpyxl.utils.exceptions import InvalidFileException

from flask import abort, current_app, jsonify, request, send_file
from flask_login import current_user
from itsdangerous import URLSafeTimedSerializer, BadSignature
from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import func, select
from sqlalchemy.orm import aliased, joinedload

from ...core.delivery_cost_access import is_delivery_cost_label, delivery_cost_item_predicate
from ...extensions import db
from ..items.models import Item, MeasurementUnit
from ..items.units import clean_name, match_values, resolve_text
from ..suppliers.models import Supplier
from ..suppliers.services import supplier_identity_key
from . import bp
from .common import require, tr
from .master_models import Bom, BomEntry, FactoryItem, ProductionLine, UnitConversion
from .masters import _after_save, _can_edit, _filter, _roles, _text, _write_items
from .uom_conversion import format_qty


SCHEMA = {
    'finished': {
        'Finished Products': ('Item Code', 'Item Name', 'Unit of Measurement', 'Production Line', 'Content per Piece', 'Content UOM', 'Active'),
        'BOM': ('Finished Product Code', 'Raw Material Code', 'Quantity per Piece', 'Stock UOM', 'Entered Quantity', 'Entered UOM', 'Version', 'Status'),
    },
    'raw': {
        'Raw Materials': ('Material Code', 'Material Name', 'Unit of Measurement', 'Supplier Name'),
    },
}
MAX_ROWS = 5000
MAX_FILE = 8 * 1024 * 1024


def _append(sheet, values, *, header=False):
    cells = []
    for value in values:
        cell = WriteOnlyCell(sheet, value=str(value or ''))
        cell.data_type = 's'  # Untrusted text such as a product beginning with "=" is never a formula.
        cell.alignment = Alignment(vertical='center', wrap_text=True)
        cell.font = Font(name='Calibri', size=11, color='FFFFFF' if header else '153457', bold=header)
        if header:
            cell.fill = PatternFill('solid', fgColor='007D79')
        cells.append(cell)
    sheet.append(cells)


@bp.get('/masters/<kind>/<mode>.xlsx')
def master_download(kind,mode):
    require(_roles(kind))
    if mode not in ('export','template') or (kind=='finished' and mode=='template'):
        abort(404)
    if mode == 'export':
        from apex_runtime.report_filters import validate
        validate(choices={'status': ('active', 'inactive'), 'sort': ('old', 'code'),
            'bom': ('draft', 'approved', 'missing') if kind == 'finished' else ()}, fields=('size','line_id','issue_page'))
        if request.args.get('action_required'):
            abort(400, description='Action Required is unavailable for this report. Reapply Search.')
        if request.args.get('line_id'):
            if kind != 'finished':
                abort(400, description='Production line is unavailable for Raw Materials.')
            if request.args['line_id'] != 'unassigned':
                validate(ids=('line_id',))
    book = Workbook(write_only=True)
    for name, columns in SCHEMA[kind].items():
        sheet = book.create_sheet(name)
        sheet.freeze_panes = 'A2'
        sheet.sheet_view.showGridLines = True
        sheet.row_dimensions[1].height = 32
        for column,width in enumerate((30,48,32,36,25,25,16,18)[:len(columns)],1):
            sheet.column_dimensions[get_column_letter(column)].width = width
        if mode == 'template':
            for column in ('A','B'):
                sheet.column_dimensions[column].number_format = '@'
        _append(sheet, columns, header=True)
    if mode == 'export':
        stmt = _filter(kind,permit_unclassified=False)
        products = stmt.add_columns(ProductionLine.name,FactoryItem.content_qty,MeasurementUnit.display_label).outerjoin(
            ProductionLine,FactoryItem.line_id==ProductionLine.id).outerjoin(
            MeasurementUnit,MeasurementUnit.id==FactoryItem.content_uom_id).options(joinedload(Item.supplier),joinedload(Item.uom))
        for item,line,qty,label in db.session.execute(products.execution_options(yield_per=400)):
            extra = ((line,format_qty(qty) if qty else '',label,'Yes' if item.is_active else 'No')
                     if kind=='finished' else (item.supplier.name,))
            _append(book.worksheets[0], (item.item_code,item.item_name,item.uom_export_value,*extra))
        if kind == 'finished':
            material = aliased(Item)
            ids = stmt.with_only_columns(Item.id, maintain_column_froms=True).order_by(None)
            # A draft-filtered register must show that revision even if an older approval exists.
            prior = aliased(Bom)
            active = select(prior.id).where(prior.item_id==Bom.item_id,prior.status=='APPROVED').exists()
            revision = ((Bom.status=='DRAFT') if request.args.get('bom')=='draft' else
                        (Bom.status=='APPROVED') | ((Bom.status=='DRAFT') & ~active))
            source = aliased(MeasurementUnit)
            recipes = select(Item.item_code,material.item_code,BomEntry.qty,MeasurementUnit.display_label,
                BomEntry.measured_qty,source.display_label,Bom.version,Bom.status).select_from(Item).join(
                Bom,Bom.item_id==Item.id).join(BomEntry,BomEntry.bom_id==Bom.id).join(
                material,material.id==BomEntry.material_id).join(
                MeasurementUnit,MeasurementUnit.id==BomEntry.uom_id).outerjoin(
                UnitConversion,UnitConversion.id==BomEntry.conversion_id).outerjoin(
                source,source.id==func.coalesce(BomEntry.measured_uom_id,UnitConversion.source_id)).where(
                Item.id.in_(ids), revision
            ).order_by(Item.id,BomEntry.id)
            for code,raw,qty,unit,entered,measured,ver,status in db.session.execute(recipes.execution_options(yield_per=400)):
                _append(book.worksheets[1], (code,raw,format_qty(qty),unit,format_qty(entered or qty),measured or unit,ver,status))
    output = BytesIO()
    book.save(output)
    output.seek(0)
    return send_file(output,as_attachment=True,download_name=f"Sierra_Life_{kind}_{mode}.xlsx",
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',max_age=0)


def _read(data,kind):
    # Limit expanded size and row count before making any DB writes.
    sheets, total = {}, 0
    try:
        with ZipFile(BytesIO(data)) as z:
            if len(z.infolist())>350 or sum(x.file_size for x in z.infolist()) > 32*1024*1024 or any(
                    s.lower().endswith(('.exe','.bin')) and not s.lower().startswith('xl/printersettings/')
                    for s in z.namelist()):
                raise ValueError('Use a plain .xlsx file under 32 MB expanded.')
            for s in z.namelist():
                if s.endswith('.xml') and b'<!DOCTYPE' in z.read(s):
                    raise ValueError('External XML definitions are not accepted.')
        book = load_workbook(BytesIO(data),read_only=True,data_only=False,keep_links=False)
        try:
            if book.sheetnames != list(SCHEMA[kind]):
                raise ValueError('Use only these sheets in order — ' + ', '.join(SCHEMA[kind]))
            for name, headers in SCHEMA[kind].items():
                sheet = book[name]
                sheet.reset_dimensions()
                rows = sheet.iter_rows()
                first = next(rows,())
                values = [clean_name(c.value) for c in first]
                if tuple(values[:len(headers)]) != headers or any(values[len(headers):]):
                    raise ValueError(f'{name} has unexpected headings. Download the current template.')
                out = sheets[name] = []
                for index, row in enumerate(rows,2):
                    if index > MAX_ROWS+1:
                        raise ValueError('Workbook exceeds 5,000 rows. Split into smaller uploads by product.')
                    if not any(c.value is not None for c in row):
                        continue
                    total += 1
                    if total > MAX_ROWS:
                        raise ValueError('Use at most 5,000 combined rows per upload.')
                    errors = []
                    if any(c.data_type in ('e','f') for c in row):
                        errors.append('Paste values only. Formulas and Excel errors are not allowed.')
                    if any(c.value is not None for c in row[len(headers):]):
                        errors.append('Unexpected data outside template columns.')
                    values = [clean_name(c.value) if c.value is not None else '' for c in row[:len(headers)]]
                    values.extend([''] * (len(headers)-len(values)))
                    if any(len(v)>600 for v in values):
                        errors.append('Cell text is too long.')
                        values = [v[:600] for v in values]
                    out.append(dict(sheet=name,row=index,values=values,errors=errors,warnings=[],operation='Create'))
        finally:
            book.close()
    except (BadZipFile,KeyError,TypeError,OverflowError,OSError,IndexError,SyntaxError,InvalidFileException,RuntimeError) as exc:
        raise ValueError('The workbook could not be read. Use a fresh, unencrypted Excel template.') from exc
    if not total:
        raise ValueError('The workbook has no data rows.')
    return sheets


def _validated(kind, sheets, *, apply=False):
    from .catalog import linked
    if kind != 'raw':
        abort(405)
    base = sheets['Raw Materials']
    counts = Counter(row['values'][0] for row in base)
    codes = set(counts)
    stmt = select(Item).where(Item.item_code.in_(codes),~delivery_cost_item_predicate()).order_by(Item.id)
    if apply:
        stmt = stmt.with_for_update()
    items = {i.item_code:i for i in db.session.scalars(stmt)}
    ids = [i.id for i in items.values()]
    profiles = {p.item_id:p for p in db.session.scalars(select(FactoryItem).where(FactoryItem.item_id.in_(ids)))}
    units = match_values([r['values'][2] for r in base])
    protected = set(db.session.scalars(select(Item.id).where(Item.id.in_(ids),linked(Item.id)))) if ids else set()
    keys = {supplier_identity_key(r['values'][3]) for r in base}
    supplier_rows = select(Supplier).where(Supplier.identity_key.in_(keys), Supplier.is_active.is_(True))
    if apply:
        supplier_rows = supplier_rows.order_by(Supplier.id).with_for_update(read=True)
    suppliers = {s.identity_key:s for s in db.session.scalars(supplier_rows)}
    records, signature = {}, []
    for r in base:
        code, name, unit, source = r['values']
        errors = r['errors']
        row = items.get(code)
        p = profiles.get(row.id) if row else None
        if counts[code] > 1:
            errors.append('Duplicate code in this workbook.')
        if row:
            r['operation'] = 'Update' if p else 'Classify'
            r['warnings'].append('Existing Item ID ' + str(row.id) + ' will be kept.')
            if row.id in protected and not p:
                errors.append('This code is reserved for a Healthcare product.')
            if p and p.kind != kind.upper():
                errors.append('This code belongs to the other master.')
            if row.item_name != name:
                r['warnings'].append('Previous name — '+row.item_name)
            if not row.is_active:
                r['warnings'].append('Remains inactive. Edit manually to activate.')
        if is_delivery_cost_label(name):
            errors.append('A service cannot be manufactured.')
        supplier, line = None,None
        try:
            _text(code,100,'Code')
            _text(name,300,'Name')
            uom = resolve_text(unit,matches=units)
            if row and row.uom_id and row.uom_id != uom.id:
                errors.append('Changing an assigned unit would reinterpret recorded quantities.')
            supplier = suppliers.get(supplier_identity_key(source))
            if not supplier:
                errors.append('Supplier Setup Required. Enter an active Supplier Master name.')
            elif row and row.supplier_id != supplier.id:
                r['warnings'].append('Supplier will change from '+row.manufacturer+'.')
            if not errors:
                records[code] = dict(item=row,profile=p,code=code,name=name,active=row.is_active if row else True,
                                     unit=uom,line=line,supplier=supplier)
                signature.append((code,row.id if row else None,str(row.updated_at) if row else None,uom.id,
                                  line.id if line else None,supplier.id if supplier else None))
        except ValueError as exc:
            errors.append(str(exc))
    return base,records,signature


@bp.post('/masters/<kind>/upload')
def master_upload(kind):
    require(_roles(kind))
    if kind != 'raw':
        abort(405)
    if not _can_edit(kind):
        abort(403)
    uploaded = request.files.get('file')
    if not uploaded or not uploaded.filename.lower().endswith('.xlsx'):
        raise ValueError('Choose a .xlsx workbook.')
    data = uploaded.read(MAX_FILE+1)
    if not data or len(data)>MAX_FILE:
        raise ValueError('Workbook size must be at most 8 MB.')
    token = request.form.get('preview','')
    rows,records,signature = _validated(kind,_read(data,kind),apply=bool(token))
    invalid = sum(bool(r['errors']) for r in rows)
    serializer = URLSafeTimedSerializer(current_app.config['SECRET_KEY'],salt='life-raw-materials-0310')
    fingerprint = [str(current_user.id),kind,sha256(data).hexdigest(),sha256(repr(signature).encode()).hexdigest()]
    if not token:
        return jsonify(rows=rows,invalid=invalid,warnings=sum(bool(r['warnings']) for r in rows),
                       preview='' if invalid else serializer.dumps(fingerprint))
    try:
        expected = serializer.loads(token,max_age=1800)
    except BadSignature:
        raise ValueError('Preview expired. Review the workbook again.') from None
    if invalid or expected != fingerprint:
        raise ValueError('The workbook or master data changed. Preview it again.')
    reason = _text(request.form.get('reason'),500,'Import remarks')
    changes = list(records.values())
    created = sum(r['item'] is None for r in changes)
    _write_items(changes,kind,reason)
    if changes:
        _after_save(kind,changes)
    db.session.commit()
    return jsonify(message=tr(
        f'Created {created} · Updated or classified {len(changes)-created}',
        f'تم الإنشاء {created} · تم التحديث أو التصنيف {len(changes)-created}'))
