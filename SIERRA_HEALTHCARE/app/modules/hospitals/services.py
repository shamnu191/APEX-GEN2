"""Hospital master validation, XLSX identity protection, and atomic code upserts."""
from __future__ import annotations

from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key

import hashlib
import io
import json
import re
from collections import Counter
from itertools import islice
from typing import Iterable

from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.hospitals.models import Hospital, HospitalItemCode
from SIERRA_HEALTHCARE.app.modules.items.models import Item

HEADERS = ("HOSPITAL", "ITEM CODE", "NUPCO", "ITEM NAME", "HOSPITAL CODE")
INTERNAL_HEADERS = ("HOSPITAL ID", "ITEM ID", "ORIGINAL CODE", "ROW SIGNATURE")
EXPORT_LIMIT = 20000
IMPORT_LIMIT = 20000
CODE_LIMIT = 255

class HospitalError(ValueError):
    pass


def hospital_name(value):
    name = re.sub(r"\s+", " ", str(value or "").strip())
    if not name or len(name) > 300:
        raise HospitalError("Enter a Hospital Name (1–300 characters).")
    return name


def clean_code(value):
    code = str(value or "").strip()
    if not code or len(code) > CODE_LIMIT or any(ord(c) < 32 for c in code):
        raise HospitalError("Hospital Code must contain 1–255 valid text characters.")
    if code.startswith(("=", "+", "-", "@")):
        raise HospitalError("Hospital Code cannot start with a spreadsheet formula character.")
    return code


def save_hospital(*, hospital_id=None, name, active=True, actor_id):
    name = hospital_name(name)
    key = name.casefold()
    row = db.session.get(Hospital, hospital_id, with_for_update=True) if hospital_id else None
    if hospital_id and row is None:
        raise HospitalError("Hospital not found.")
    conflict = db.session.scalar(select(Hospital.id).where(Hospital.name_key == key, Hospital.id != (row.id if row else -1)))
    if conflict:
        raise HospitalError("A Hospital with this name already exists.")
    previous = {"name": row.name, "active": row.is_active} if row else None
    if row and previous == {"name": name, "active": bool(active)}:
        return row
    if not row:
        row = Hospital(name=name, name_key=key, is_active=bool(active), created_by_user_id=actor_id)
        db.session.add(row)
    else:
        row.name = name
        row.name_key = key
        row.is_active = bool(active)
    row.updated_by_user_id = actor_id
    row.updated_at = utcnow()
    try:
        db.session.flush()
        add_audit_event(module="hospital_list", action="hospital_updated" if previous else "hospital_created",
                        summary=f"Hospital {row.name} {'updated' if previous else 'created'}.",
                        entity_type="hospital", entity_id=row.id, actor_id=actor_id,
                        metadata={"before": previous, "after": {"name": row.name, "active": row.is_active}})
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise HospitalError("Hospital Name already exists.") from None
    except Exception:
        db.session.rollback()
        raise
    return row


def set_code(*, hospital_id, item_id, code, actor_id, mapping_id=None, expected_code=None):
    code = clean_code(code)
    hospital = db.session.get(Hospital, hospital_id)
    item = db.session.get(Item, item_id)
    if not hospital or not item:
        raise HospitalError("Select a valid Hospital and Item.")
    if mapping_id is None and (not hospital.is_active or not item.is_active):
        raise HospitalError("New codes require an active Hospital and Item.")
    stmt = select(HospitalItemCode).where(HospitalItemCode.hospital_id == hospital_id, HospitalItemCode.item_id == item_id).with_for_update()
    row = db.session.scalar(stmt)
    if mapping_id is not None and (row is None or row.id != mapping_id):
        raise HospitalError("Hospital Code mapping no longer matches this Hospital and Item.")
    if row and mapping_id is None:
        raise HospitalError("This item already has a Hospital Code for this Hospital. Use Edit.")
    if row and expected_code is not None and row.hospital_code != expected_code:
        raise HospitalError("Hospital Code was updated by another user. Refresh before editing.")
    if row and row.hospital_code == code:
        return row
    old = row.hospital_code if row else None
    if row is None:
        row = HospitalItemCode(hospital_id=hospital_id, item_id=item_id, hospital_code=code, created_by_user_id=actor_id)
        db.session.add(row)
    else:
        row.hospital_code = code
    row.updated_by_user_id = actor_id
    row.updated_at = utcnow()
    try:
        db.session.flush()
        add_audit_event(module="hospital_codes", action="hospital_code_updated" if old is not None else "hospital_code_created",
                        summary=f"Hospital Item Code {'updated' if old is not None else 'created'} for Hospital {hospital_id}, Item {item_id}.",
                        entity_type="hospital_item_code", entity_id=row.id, actor_id=actor_id,
                        metadata={"hospital_id": hospital_id, "item_id": item_id, "old": old, "new": code})
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise HospitalError("This Hospital and Item already have a mapping.") from None
    except Exception:
        db.session.rollback()
        raise
    return row


def _signer():
    return URLSafeTimedSerializer(business_signing_key(), salt="apex-hospital-code-xlsx-v1")


def sign_row(hospital_id, item_id, original):
    return _signer().dumps([int(hospital_id), int(item_id), original])


def verify_row(signature, hospital_id, item_id, original):
    try:
        values = _signer().loads(signature, max_age=30 * 86400)
    except (BadSignature, SignatureExpired, TypeError):
        raise HospitalError("Workbook row identity is invalid or has expired. Download a fresh template.") from None
    if values != [hospital_id, item_id, original]:
        raise HospitalError("Workbook row identity or original code was altered.")


def scoped_hospitals(hospital_id=None):
    stmt = select(Hospital).where(Hospital.is_active.is_(True)).order_by(Hospital.name, Hospital.id)
    if hospital_id:
        stmt = stmt.where(Hospital.id == int(hospital_id))
    return stmt


def scoped_items(*, supplier_id=None, item_type_id=None, q=""):
    stmt = select(Item).where(Item.is_active.is_(True)).order_by(Item.item_name, Item.id)
    if supplier_id:
        stmt = stmt.where(Item.supplier_id == int(supplier_id))
    if item_type_id:
        stmt = stmt.where(Item.item_type_id == int(item_type_id))
    if q:
        pattern = f"%{str(q).strip()}%"
        from sqlalchemy import or_
        stmt = stmt.where(or_(Item.item_code.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)), Item.item_name.ilike(pattern)))
    return stmt


def iter_scoped_rows(*, hospital_id=None, supplier_id=None, item_type_id=None, q="", status="ALL"):
    """Bounded chunk loading, not a raw SQL cross join or per-item ORM query."""
    hospitals = db.session.scalars(scoped_hospitals(hospital_id)).all()
    item_stmt = scoped_items(supplier_id=supplier_id, item_type_id=item_type_id, q=q)
    from sqlalchemy import func
    count = db.session.scalar(select(func.count()).select_from(item_stmt.order_by(None).subquery())) or 0
    if len(hospitals) * count > EXPORT_LIMIT:
        raise HospitalError(f"Selection contains {len(hospitals) * count:,} combinations. Filter to {EXPORT_LIMIT:,} rows or fewer.")
    for hospital in hospitals:
        offset = 0
        while True:
            items = db.session.scalars(item_stmt.limit(500).offset(offset)).all()
            if not items:
                break
            ids = [item.id for item in items]
            existing = {row.item_id: row.hospital_code for row in db.session.scalars(select(HospitalItemCode).where(HospitalItemCode.hospital_id == hospital.id, HospitalItemCode.item_id.in_(ids)))}
            for item in items:
                old = existing.get(item.id)
                if status == "ASSIGNED" and old is None or status == "MISSING" and old is not None:
                    continue
                yield (hospital, item, old)
            offset += len(items)


# Native Excel dropdowns follow the existing Inventory Entry template pattern:
# veryHidden lookup worksheets + named ranges + INDEX/MATCH formulas, no macros.
TEMPLATE_ROWS = 500
LOOKUP_LIMIT = 30000
SNAPSHOT_LIMIT = 50000
VISIBLE_HEADERS = ("HOSPITAL", "ITEM", "ITEM CODE", "NUPCO", "HOSPITAL CODE")


def _item_display(item):
    # Item Code is the unique identity anchor; the other fields aid selection.
    return f"{item.item_code} | {item.item_name} | {item.nupco_code or ''}"


def _sign_lookup(kind, identity, *fields):
    return _signer().dumps([kind, int(identity), *[str(field or '') for field in fields]])


def _verify_lookup(signature, kind, identity, *fields):
    try:
        values = _signer().loads(str(signature or ''), max_age=30 * 86400)
    except (BadSignature, SignatureExpired, TypeError):
        raise HospitalError("Excel lookup metadata is invalid or expired. Download a new template.") from None
    if values != [kind, int(identity), *[str(field or '') for field in fields]]:
        raise HospitalError("Excel lookup identity was altered. Download a new template.")


def make_workbook(*, hospitals, items, rows=(), template=True):
    """500 dropdown-ready rows (or mapped export rows), with signed hidden catalogs.

    Uses the same openpyxl native-Excel lookup technique as Inventory Upload.
    No Hospital x Item Cartesian product is generated for a blank template.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Protection, Border, Side, Alignment
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.workbook.defined_name import DefinedName

    hospitals = list(hospitals)
    items = list(items)
    if len(hospitals) > LOOKUP_LIMIT or len(items) > LOOKUP_LIMIT:
        raise HospitalError(f"Too many dropdown choices. Filter to {LOOKUP_LIMIT:,} Hospitals/Items or fewer.")
    hospital_by_id = {int(h.id): h for h in hospitals}
    item_by_id = {int(i.id): i for i in items}
    # Export tuples include (Hospital, Item, Code); import only saved mappings.
    export_rows = []
    for hospital, item, code in rows:
        if hospital.id not in hospital_by_id:
            hospital_by_id[hospital.id] = hospital
            hospitals.append(hospital)
        if item.id not in item_by_id:
            item_by_id[item.id] = item
            items.append(item)
        export_rows.append((hospital, item, code))
        if len(export_rows) > EXPORT_LIMIT:
            raise HospitalError(f"Export exceeds {EXPORT_LIMIT:,} rows; narrow the filters.")

    wb = Workbook()
    wb.calculation.calcMode = "auto"
    wb.calculation.fullCalcOnLoad = True
    wb.calculation.forceFullCalc = True
    ws = wb.active
    ws.title = "Hospital Codes"
    ws.append(VISIBLE_HEADERS)
    for c in ws[1]:
        c.font = Font(name="Aptos", size=10, color="FFFFFF", bold=True)
        c.fill = PatternFill("solid", fgColor="243B53")
        c.alignment = Alignment(vertical="center")
    ws.row_dimensions[1].height = 27
    ws.freeze_panes = "A2"
    # Keep empty dropdown rows for entry templates only. A filtered
    # workbook contains one visible row per match, including zero.
    length = max(TEMPLATE_ROWS, len(export_rows)) if template else len(export_rows)
    ws.auto_filter.ref = f"A1:E{length + 1}"
    for col, width in {"A":35,"B":66,"C":22,"D":22,"E":25,"F":18,"G":18}.items():
        ws.column_dimensions[col].width = width
    for col in ("F", "G"):
        ws.column_dimensions[col].hidden = True
    ws['F1'] = 'HOSPITAL ID'
    ws['G1'] = 'ITEM ID'

    hosp_ws = wb.create_sheet('_HOSPITAL_LOOKUP')
    hosp_ws.append(('Hospital', 'Hospital ID', 'Signature'))
    for h in hospitals:
        hosp_ws.append((h.name, str(h.id), _sign_lookup('hospital', h.id, h.name)))
    item_ws = wb.create_sheet('_ITEM_LOOKUP')
    item_ws.append(('Select Item', 'Item ID', 'Item Code', 'NUPCO', 'Item Name', 'Signature'))
    for i in items:
        item_ws.append((_item_display(i), str(i.id), str(i.item_code or ''), str(i.nupco_code or ''), str(i.item_name or ''),
                        _sign_lookup('item', i.id, i.item_code, i.nupco_code, i.item_name)))

    # Signed as-downloaded code snapshots support optimistic concurrency even when
    # the user changes the selected Hospital or Item in any row.
    snap_ws = wb.create_sheet('_CODE_SNAPSHOT')
    snap_ws.append(('Hospital ID', 'Item ID', 'Original Code', 'Signature'))
    ids_h = [h.id for h in hospitals]
    ids_i = [i.id for i in items]
    if ids_h and ids_i:
        count_snapshot = 0
        stmt = select(HospitalItemCode).where(HospitalItemCode.hospital_id.in_(ids_h), HospitalItemCode.item_id.in_(ids_i)).order_by(HospitalItemCode.id)
        for m in db.session.scalars(stmt).yield_per(500):
            count_snapshot += 1
            if count_snapshot > SNAPSHOT_LIMIT:
                raise HospitalError(f"Too many existing code snapshots ({count_snapshot:,}). Filter to {SNAPSHOT_LIMIT:,} mappings or fewer.")
            snap_ws.append((str(m.hospital_id), str(m.item_id), m.hospital_code,
                            sign_row(m.hospital_id, m.item_id, m.hospital_code)))
    for helper in (hosp_ws, item_ws, snap_ws):
        helper.sheet_state = 'veryHidden'
        helper.protection.sheet = True

    wb.defined_names.add(DefinedName('HOSPITAL_CHOICES', attr_text=f"'_HOSPITAL_LOOKUP'!$A$2:$A${max(2,hosp_ws.max_row)}"))
    wb.defined_names.add(DefinedName('HOSPITAL_ITEM_CHOICES', attr_text=f"'_ITEM_LOOKUP'!$A$2:$A${max(2,item_ws.max_row)}"))
    for target, formula, title in ((f'A2:A{max(TEMPLATE_ROWS,len(export_rows))+1}', '=HOSPITAL_CHOICES', 'Hospital'),
                                    (f'B2:B{max(TEMPLATE_ROWS,len(export_rows))+1}', '=HOSPITAL_ITEM_CHOICES', 'Item')):
        dv = DataValidation(type='list', formula1=formula, allow_blank=True)
        dv.errorTitle = f'Select {title}'; dv.error = f'Choose {title} from the dropdown.'
        dv.showErrorMessage = True; dv.showDropDown = False
        ws.add_data_validation(dv)
        if length:
            dv.add(target)

    last = max(2, item_ws.max_row)
    last_h = max(2, hosp_ws.max_row)
    edit_fill = PatternFill('solid', fgColor='FFFDF5')
    calc_fill = PatternFill('solid', fgColor='EEF2F6')
    grid = Border(bottom=Side(style='hair', color='DDE4EA'))
    for r in range(2, length+2):
        if r-2 < len(export_rows):
            h, i, code = export_rows[r-2]
            ws.cell(r, 1, h.name)
            ws.cell(r, 2, _item_display(i))
            ws.cell(r, 5, code or '')
        for col in (1,2,5):
            c = ws.cell(r,col)
            c.number_format = '@'
            c.fill = edit_fill
            c.protection = Protection(locked=False)
            c.border = grid
        for col in (3,4,6,7):
            c=ws.cell(r,col)
            c.number_format='@'
            c.fill = calc_fill
            c.protection = Protection(locked=True)
            c.border = grid
        ws.cell(r,3, f'=IF($B{r}="","",IFERROR(INDEX(_ITEM_LOOKUP!$C$2:$C${last},MATCH($B{r},_ITEM_LOOKUP!$A$2:$A${last},0)),""))')
        ws.cell(r,4, f'=IF($B{r}="","",IFERROR(INDEX(_ITEM_LOOKUP!$D$2:$D${last},MATCH($B{r},_ITEM_LOOKUP!$A$2:$A${last},0)),""))')
        ws.cell(r,6, f'=IF($A{r}="","",IFERROR(INDEX(_HOSPITAL_LOOKUP!$B$2:$B${last_h},MATCH($A{r},_HOSPITAL_LOOKUP!$A$2:$A${last_h},0)),""))')
        ws.cell(r,7, f'=IF($B{r}="","",IFERROR(INDEX(_ITEM_LOOKUP!$B$2:$B${last},MATCH($B{r},_ITEM_LOOKUP!$A$2:$A${last},0)),""))')
    # Input cells alone are unlocked. Users cannot accidentally overwrite formulas.
    ws.protection.sheet = True
    ws.protection.autoFilter = False
    ws.protection.selectUnlockedCells = False
    ws.protection.selectLockedCells = True
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output


def preview_workbook(file_obj):
    """Validate native dropdown selections using signed ID catalogs + live DB.

    Formula cached results are deliberately ignored because read_only XLSX may
    not include caches: canonical code/nupco are calculated server-side from Item.
    """
    from openpyxl import load_workbook
    workbook = None
    try:
        workbook = load_workbook(file_obj, read_only=True, data_only=False)
        required = {'Hospital Codes','_HOSPITAL_LOOKUP','_ITEM_LOOKUP','_CODE_SNAPSHOT'}
        if not required.issubset(workbook.sheetnames):
            raise HospitalError('Invalid Hospital Codes dropdown template. Download the current template.')
        ws = workbook['Hospital Codes']
        headers = next(ws.iter_rows(max_row=1, max_col=5, values_only=True), ())
        if tuple(str(h or '').strip().upper() for h in headers) != VISIBLE_HEADERS:
            raise HospitalError('Hospital Codes template headers were changed.')
        # Validate signed lookup catalogs; names alone never decide an Item ID.
        hospital_lookup, item_lookup, snapshot = {}, {}, {}
        for display, hid, signature in workbook['_HOSPITAL_LOOKUP'].iter_rows(min_row=2, max_col=3, values_only=True):
            if not display and not hid: continue
            _verify_lookup(signature, 'hospital', hid, display)
            if display in hospital_lookup or int(hid) in hospital_lookup.values():
                raise HospitalError('Duplicate Hospital dropdown identity in workbook.')
            hospital_lookup[str(display)] = int(hid)
        for display, iid, code, nupco, name, signature in workbook['_ITEM_LOOKUP'].iter_rows(min_row=2, max_col=6, values_only=True):
            if not display and not iid: continue
            _verify_lookup(signature, 'item', iid, code, nupco, name)
            if str(display) != f"{code} | {name} | {nupco or ''}":
                raise HospitalError('Item dropdown label was altered.')
            if display in item_lookup or int(iid) in (val[0] for val in item_lookup.values()):
                raise HospitalError('Duplicate Item dropdown identity in workbook.')
            item_lookup[str(display)] = (int(iid), str(code or ''), str(nupco or ''), str(name or ''))
        for hid, iid, old, signature in workbook['_CODE_SNAPSHOT'].iter_rows(min_row=2, max_col=4, values_only=True):
            if not hid and not iid: continue
            key = (int(hid), int(iid))
            verify_row(signature, key[0], key[1], old)
            if key in snapshot: raise HospitalError('Duplicate code snapshot in workbook.')
            snapshot[key] = old

        parsed, errors, seen, counts = [], [], set(), Counter()
        for n, cells in enumerate(ws.iter_rows(min_row=2, max_col=7), start=2):
            if n > IMPORT_LIMIT + 1:
                raise HospitalError(f'Excel contains more than {IMPORT_LIMIT:,} rows.')
            vals = [c.value for c in cells]
            hname, item_display, _code_formula, _nupco_formula, raw_code = vals[:5]
            if not any(v is not None and str(v).strip() for v in (hname, item_display, raw_code)):
                continue
            try:
                if not hname or not item_display:
                    raise HospitalError('Select both Hospital and Item using their Excel dropdowns.')
                hname, item_display = str(hname).strip(), str(item_display).strip()
                if hname not in hospital_lookup or item_display not in item_lookup:
                    raise HospitalError('Hospital or Item is not a valid selection from this workbook.')
                if cells[2].data_type != 'f' or cells[3].data_type != 'f' or cells[5].data_type != 'f' or cells[6].data_type != 'f':
                    raise HospitalError('Calculated Item Code/NUPCO/identity cells were changed. Download a new template.')
                hid = hospital_lookup[hname]
                iid, item_code, nupco, name = item_lookup[item_display]
                key=(hid,iid)
                if key in seen: raise HospitalError('Duplicate Hospital + Item mapping in workbook.')
                seen.add(key)
                code = str(raw_code or '').strip()
                if cells[4].data_type == 'f': raise HospitalError('Hospital Code must be plain text, not an Excel formula.')
                parsed.append(dict(row=n,hospital_id=hid,item_id=iid,hospital_name=hname,item_code=item_code,
                                   nupco_code=nupco,item_name=name,original=snapshot.get(key),code=code))
            except (HospitalError,ValueError,TypeError) as exc:
                errors.append({'row':n,'message':str(exc)})
        if not parsed and not errors:
            raise HospitalError('No Hospital Codes were entered. Select Hospital, Item and Code first.')
        ids_h={r['hospital_id'] for r in parsed}
        ids_i={r['item_id'] for r in parsed}
        hospitals={h.id:h for h in db.session.scalars(select(Hospital).where(Hospital.id.in_(ids_h)))}
        items={i.id:i for i in db.session.scalars(select(Item).where(Item.id.in_(ids_i)))}
        existing={(m.hospital_id,m.item_id):m for m in db.session.scalars(select(HospitalItemCode).where(
            HospitalItemCode.hospital_id.in_(ids_h),HospitalItemCode.item_id.in_(ids_i)))}
        changes=[]
        for rec in parsed:
            try:
                h,i=hospitals.get(rec['hospital_id']),items.get(rec['item_id'])
                if not h or not i:
                    raise HospitalError('Hospital or Item no longer exists.')
                if (h.name != rec['hospital_name'] or str(i.item_code or '') != rec['item_code']
                        or str(i.nupco_code or '') != rec['nupco_code'] or str(i.item_name or '') != rec['item_name']):
                    raise HospitalError('Hospital/Item master has changed since download. Download a fresh template.')
                row=existing.get((h.id,i.id))
                current=row.hospital_code if row else None
                if not rec['code']:
                    counts['SKIPPED BLANK']+=1
                    continue
                value=clean_code(rec['code'])
                if value==current:
                    counts['UNCHANGED']+=1
                    continue
                if current != rec['original']:
                    raise HospitalError('Hospital Code changed since download; stale workbook cannot overwrite it.')
                if not h.is_active or not i.is_active:
                    raise HospitalError('New/updated codes require active Hospital and Item.')
                kind='UPDATE' if row else 'NEW'
                counts[kind]+=1
                changes.append({'row':rec['row'],'hospital_id':h.id,'item_id':i.id,'original':current,'code':value,'kind':kind})
            except HospitalError as exc:
                errors.append({'row':rec['row'],'message':str(exc)})
        return {'counts':{k:counts[k] for k in ('NEW','UPDATE','UNCHANGED','SKIPPED BLANK')},
                'errors':errors,'error_count':len(errors),'changes':changes}
    except HospitalError:
        raise
    except Exception as exc:
        raise HospitalError(f'Could not read XLSX template: {type(exc).__name__}.') from None
    finally:
        if workbook is not None:
            workbook.close()

def commit_workbook(file_obj, *, actor_id, expected_hash):
    """Preview+save reuse the uploaded bytes; DB snapshot rechecked under pair/parent locks."""
    content = file_obj.read()
    if hashlib.sha256(content).hexdigest() != expected_hash or len(content) > 12 * 1024 * 1024:
        raise HospitalError("Uploaded workbook differs from preview or is too large.")
    result = preview_workbook(io.BytesIO(content))
    if result["error_count"]:
        raise HospitalError("Import contains validation errors. Review the preview and download a fresh template where needed.")
    changes = result["changes"]
    if not changes:
        return result["counts"]
    try:
        # Serialize imports of the same parent Hospital, preventing duplicate pair races.
        hids = sorted({row["hospital_id"] for row in changes})
        db.session.scalars(select(Hospital).where(Hospital.id.in_(hids)).order_by(Hospital.id).with_for_update()).all()
        items = {row["item_id"] for row in changes}
        db.session.scalars(select(Item).where(Item.id.in_(items)).order_by(Item.id).with_for_update()).all()
        # Lock existing mappings too: manual edits lock the mapping rather than parent Hospital.
        db.session.scalars(select(HospitalItemCode).where(
            HospitalItemCode.hospital_id.in_(hids), HospitalItemCode.item_id.in_(items)
        ).order_by(HospitalItemCode.id).with_for_update()).all()
        db.session.expire_all()
        result = preview_workbook(io.BytesIO(content))  # authoritative recheck under locks
        if result["error_count"]:
            raise HospitalError("Workbook is stale or invalid. No rows were imported.")
        # A repeat upload yields UNCHANGED; signed original is allowed to be old only if code matches target already.
        for rec in result["changes"]:
            stmt = select(HospitalItemCode).where(HospitalItemCode.hospital_id == rec["hospital_id"], HospitalItemCode.item_id == rec["item_id"]).with_for_update()
            row = db.session.scalar(stmt)
            if row is None:
                row = HospitalItemCode(hospital_id=rec["hospital_id"], item_id=rec["item_id"], hospital_code=rec["code"], created_by_user_id=actor_id)
                db.session.add(row)
            else:
                row.hospital_code = rec["code"]
            row.updated_by_user_id = actor_id
            row.updated_at = utcnow()
            db.session.flush()
            add_audit_event(module="hospital_codes", action="hospital_code_import", summary=f"Hospital Code {rec['kind'].lower()} by bulk import.", entity_type="hospital_item_code", entity_id=row.id, actor_id=actor_id, metadata={k: rec[k] for k in ("hospital_id", "item_id", "original", "code", "row")})
        db.session.commit()
        return result["counts"]
    except IntegrityError:
        db.session.rollback()
        raise HospitalError("Another user added the same Hospital Code. Refresh and retry.") from None
    except Exception:
        db.session.rollback()
        raise


def iter_assigned_rows(*, hospital_id=None, supplier_id=None, item_type_id=None, q=""):
    """Direct indexed mapping export, without enumerating the Hospital × Item product."""
    from sqlalchemy import or_, func
    stmt = (select(Hospital, Item, HospitalItemCode.hospital_code)
            .join(HospitalItemCode, HospitalItemCode.hospital_id == Hospital.id)
            .join(Item, Item.id == HospitalItemCode.item_id))
    if hospital_id:
        stmt = stmt.where(Hospital.id == int(hospital_id))
    if supplier_id:
        stmt = stmt.where(Item.supplier_id == int(supplier_id))
    if item_type_id:
        stmt = stmt.where(Item.item_type_id == int(item_type_id))
    if q:
        pattern = f"%{str(q).strip()}%"
        stmt = stmt.where(or_(Item.item_code.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)), Item.item_name.ilike(pattern), HospitalItemCode.hospital_code.ilike(pattern)))
    count = db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    if count > EXPORT_LIMIT:
        raise HospitalError(f"Export has {count:,} mappings. Filter to {EXPORT_LIMIT:,} rows or fewer.")
    for hospital, item, code in db.session.execute(stmt.order_by(Hospital.name, Item.item_name).execution_options(yield_per=500)):
        yield hospital, item, code
