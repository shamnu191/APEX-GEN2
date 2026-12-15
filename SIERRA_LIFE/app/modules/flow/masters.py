"""Sierra Life products, material identities and version-controlled bills of material."""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
import re

from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import joinedload, selectinload

from ...core.delivery_cost_access import delivery_cost_item_predicate, is_delivery_cost_label, item_cost_visibility_predicate
from ...core.references import reserve_serial_references
from ...core.timezone import utcnow, format_business_datetime
from ...extensions import db
from ..items.models import Item, MeasurementUnit
from ..items.units import clean_name, selected_unit, search_units
from ..suppliers.models import Supplier
from . import bp
from .common import audit, can, page, require, configuration_scope, tr, unscoped_master
from .uom_conversion import choices, common_units, format_qty, in_stock_units, standard_factor
from .master_models import Bom, BomEntry, FactoryItem, ProductionLine, UnitConversion


def _roles(kind):
    if kind not in ('finished', 'raw'):
        abort(404)
    return ('masters', 'bom') if kind == 'finished' else 'raw'


def _can_edit(kind):
    return can('masters' if kind == 'finished' else 'raw', edit=True)


def _title(kind):
    return tr('Finished Products', 'المنتجات النهائية') if kind == 'finished' else tr('Raw Materials', 'المواد الخام')


def _home(kind, **args):
    return url_for('flow.finished_products' if kind == 'finished' else 'flow.raw_materials', **args)


def _id(value):
    if not re.fullmatch(r'[1-9]\d{0,18}', str(value or '')) or int(value) > 9223372036854775807:
        raise ValueError('Choose a valid record.')
    return int(value)


def _text(value, maxlen, label):
    value = clean_name(value)
    if not value or len(value) > maxlen or any(ord(c) < 32 for c in value):
        raise ValueError(f'{label} must have 1–{maxlen} characters.')
    return value


def _decimal(value):
    raw = str(value or '').strip()
    if len(raw)>50 or not re.fullmatch(r'(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)',raw):
        raise ValueError('Enter a positive decimal quantity per piece.')
    try:
        number = Decimal(raw)
    except InvalidOperation:
        raise ValueError('Enter a positive quantity per piece.') from None
    if (not number.is_finite() or number <= 0 or number >= 10**13
            or number != number.quantize(Decimal('0.000000001'))):
        raise ValueError('Quantity per piece must be positive with up to nine decimal places and thirteen whole digits.')
    return number


def _rates(ids):
    if not ids:
        return {}
    stmt = (select(UnitConversion)
            .where(UnitConversion.material_id.in_(ids), UnitConversion.active.is_(True),
                   UnitConversion.source.has(MeasurementUnit.is_active.is_(True)))
            .options(joinedload(UnitConversion.source), joinedload(UnitConversion.target))
            .order_by(UnitConversion.id))
    result = defaultdict(list)
    for rate in db.session.scalars(stmt):
        result[rate.material_id].append(rate)
    return result


def _filter(kind, *, permit_unclassified=True):
    status = request.args.get('status', '').lower()
    stmt = select(Item).outerjoin(FactoryItem, FactoryItem.item_id == Item.id)
    if kind=='raw' and status == 'unclassified' and permit_unclassified and _can_edit(kind):
        from .catalog import linked
        stmt = stmt.where(FactoryItem.item_id.is_(None), ~delivery_cost_item_predicate(), ~linked(Item.id))
    else:
        stmt = stmt.where(FactoryItem.kind == kind.upper())
        if kind == 'finished':
            # Signed products keep their Healthcare names, including labels
            # reserved for services in other modules.
            from .catalog import CatalogState
            stmt = stmt.where(configuration_scope(FactoryItem.line_id), or_(
                item_cost_visibility_predicate(current_user),
                exists(select(CatalogState.id).where(CatalogState.item_id==Item.id))))
        else:
            stmt = stmt.where(item_cost_visibility_predicate(current_user))
    if status in ('active', 'inactive'):
        stmt = stmt.where(Item.is_active.is_(status == 'active'))
    if kind == 'finished':
        if request.args.get('line_id') == 'unassigned':
            stmt = stmt.where(FactoryItem.line_id.is_(None))
        elif request.args.get('line_id'):
            stmt = stmt.where(FactoryItem.line_id == _id(request.args['line_id']))
        bom = request.args.get('bom')
        if bom in ('draft', 'approved', 'missing'):
            test = exists(select(Bom.id).where(Bom.item_id == Item.id, Bom.status == (
                'DRAFT' if bom == 'draft' else 'APPROVED')))
            stmt = stmt.where(~test if bom == 'missing' else test)
    q = request.args.get('q', '').strip()[:300]
    if q:
        expressions = [Item.item_code.icontains(q, autoescape=True), Item.item_name.icontains(q, autoescape=True)]
        if kind == 'raw':
            expressions.append(Item.supplier.has(Supplier.name.icontains(q, autoescape=True)))
        stmt = stmt.where(or_(*expressions))
    sort = request.args.get('sort')
    return stmt.order_by(Item.item_code if sort == 'code' else Item.id if sort == 'old' else Item.id.desc(), Item.id)


def _lines():
    return list(db.session.scalars(select(ProductionLine).where(configuration_scope(ProductionLine.id)).order_by(ProductionLine.name)))


def _listing(kind):
    require(_roles(kind))
    stmt = _filter(kind).options(joinedload(Item.uom))
    result = page(stmt.options(joinedload(Item.supplier)) if kind == 'raw' else stmt)
    ids = [i.id for i in result.items]
    if kind=='raw' and ids:
        from sqlalchemy import text
        source_ids=dict(db.session.execute(text('SELECT life_item_id,healthcare_item_id FROM raw_links WHERE life_item_id=ANY(:ids)'),dict(ids=ids)).all())
        for item in result.items:
            if item.id in source_ids:
                item.source_display_code=item.item_code.removesuffix(f'~RAW-{source_ids[item.id]}')
    profiles, versions = {}, defaultdict(dict)
    if kind == 'finished' and ids:
        status = select(FactoryItem.item_id,ProductionLine.name,Bom.status,Bom.version).outerjoin(
            ProductionLine,ProductionLine.id==FactoryItem.line_id).outerjoin(Bom,
                (Bom.item_id==FactoryItem.item_id)&Bom.status.in_(('DRAFT','APPROVED'))).where(
                    FactoryItem.item_id.in_(ids),configuration_scope(FactoryItem.line_id))
        for pk, name, stage, version in db.session.execute(status):
            profiles[pk] = name or tr("Not assigned","غير معيّن")
            if stage:
                versions[pk][stage] = version
    elif request.args.get('status','').lower() != 'unclassified' or not _can_edit(kind):
        profiles = dict.fromkeys(ids,True)
    issues, total, recovery = [], 0, None
    issue_page = max(1,min(request.args.get('issue_page',1,type=int),1000000))
    if kind == 'finished' and unscoped_master():
        from .catalog import conflicts, recovery_counts
        recovery=recovery_counts()
        issues, total = conflicts(page=issue_page, size=result.per_page, keyword=request.args.get('q','').strip()[:300])
    def issue_url(index):
        return _home('finished',**{**request.args.to_dict(),'issue_page':index})+'#ff-sync-issues'
    return render_template('flow/master_list.html', issues=issues, recovery=recovery, issue_page=issue_page, total_issues=total, issue_url=issue_url, kind=kind, title=_title(kind), editable=_can_edit(kind),
                           records=result, profiles=profiles, versions=versions, home=_home(kind),
                           lines=_lines() if kind == 'finished' else [])


@bp.get('/finished-products')
def finished_products():
    return _listing('finished')


@bp.get('/raw-materials')
def raw_materials():
    return _listing('raw')


from . import lines as _production_lines

@bp.get('/masters/<kind>/lookup/<resource>')
def master_lookup(kind, resource):
    require(_roles(kind))
    if resource == 'source' and kind == 'finished':
        require('bom',edit=True)
    elif not _can_edit(kind):
        abort(403)
    q = request.args.get('q', '').strip()[:200]
    if resource in ('units','content','source'):
        rows, more = search_units(q)
    elif resource == 'suppliers' and kind == 'raw':
        suppliers = db.session.scalars(select(Supplier).where(Supplier.is_active.is_(True),
            Supplier.name.icontains(q, autoescape=True)).order_by(Supplier.name).limit(41))
        rows = [dict(id=str(s.id), label=s.name) for s in suppliers]
        more = len(rows) > 40
    elif resource == 'materials' and kind == 'finished':
        items = list(db.session.scalars(select(Item).join(FactoryItem, FactoryItem.item_id == Item.id).join(Item.uom)
            .options(joinedload(Item.uom)).where(FactoryItem.kind == 'RAW', Item.is_active.is_(True),
                ~delivery_cost_item_predicate(), MeasurementUnit.is_active.is_(True),
                or_(Item.item_code.icontains(q,autoescape=True), Item.item_name.icontains(q, autoescape=True)))
            .order_by((Item.item_code == q).desc(), Item.item_code).limit(41)))
        rates = _rates([i.id for i in items])
        units = choices({i.id:i.uom for i in items},rates,common_units())
        rows = [dict(id=str(i.id), code=i.item_code, label=i.item_name, unit=i.uom_display,
                     units=units[i.id]) for i in items]
        more = len(rows) > 40
    else:
        abort(404)
    return jsonify(results=rows[:40], more=more), 200, {'Cache-Control':'private, no-store'}


def _read_item(pk, kind, *, lock=False):
    row = db.session.scalar(select(Item).where(Item.id == pk).with_for_update()) if lock else db.session.get(Item, pk)
    if not row:
        abort(404)
    if is_delivery_cost_label(row.item_name):
        from .catalog import CatalogState
        if kind!='finished' or not db.session.scalar(select(CatalogState.id).where(CatalogState.item_id==pk)):
            abort(404)
    profile = db.session.scalar(select(FactoryItem).where(
        FactoryItem.item_id==pk, FactoryItem.kind==kind.upper(),
        configuration_scope(FactoryItem.line_id) if kind=='finished' else True))
    if not profile:
        if kind != 'raw' or not _can_edit(kind) or db.session.get(FactoryItem,pk):
            abort(404)
        from .catalog import linked
        if db.session.scalar(select(linked(pk))):
            abort(404)
    return row, profile


@bp.get('/masters/<kind>/new', defaults={'item_id': None})
@bp.get('/masters/<kind>/<int:item_id>')
def master_details(kind, item_id):
    require(_roles(kind))
    if kind=='finished' and item_id is None:
        return redirect(_home(kind))
    item, profile = _read_item(_id(item_id),kind) if item_id is not None else (None,None)
    if item_id is None and not _can_edit(kind):
        abort(403)
    versions, selected, latest, draft = None, None, None, None
    editable = _can_edit(kind)
    can_configure = True
    if kind == 'finished':
        can_configure = can_configure_product(item)
        history = select(Bom).where(Bom.item_id==item.id).order_by(Bom.version.desc())
        versions = page(history)
        # Keep both active versions available even when browsing older pages.
        current = {r.status:r for r in db.session.scalars(history.where(Bom.status.in_(('APPROVED','DRAFT'))))}
        latest, draft = current.get('APPROVED'),current.get('DRAFT')
        selected = draft or latest
        if request.args.get('version'):
            selected = db.session.scalar(history.where(Bom.id == _id(request.args['version']))) or abort(404)
        editable = editable and can_configure and can('bom',edit=True) and selected == (draft or latest)
    entries = list(db.session.scalars(select(BomEntry).where(BomEntry.bom_id == selected.id)
                   .options(joinedload(BomEntry.material), joinedload(BomEntry.uom),
                            joinedload(BomEntry.measured_uom),
                            joinedload(BomEntry.conversion).joinedload(UnitConversion.source))
                   .order_by(BomEntry.id))) if selected else []
    rates = _rates([e.material_id for e in entries])
    units = common_units()
    options = choices({e.material_id:e.uom for e in entries},rates,units)
    # Old conversions may be retired. Show the original input for audit and
    # require a current authorized selection before saving a replacement.
    for e in entries:
        e.display_unit = e.measured_uom or (e.conversion.source if e.conversion else e.uom)
        e.choice = ('rate:'+str(e.conversion_id)) if e.conversion_id else str(e.display_unit.id)
        e.current_option = any(o['id']==e.choice for o in options[e.material_id])
    content = selected or profile
    return render_template('flow/master_form.html', format_qty=format_qty, kind=kind, title=_title(kind), home=_home(kind),
        item=item, profile=profile, latest=latest, draft=draft, selected=selected, versions=versions, entries=entries,
        lines=_lines() if kind == 'finished' else [], format_time=format_business_datetime,
        rates=rates, options=options, units=units, content=content, can_configure=can_configure,
        configuration_notice=None if can_configure else _configuration_notice(item), editable=editable,
        can_approve=can('bom',edit=True) and can_configure and selected is not None and selected == draft)


def _configuration_notice(item):
    from .catalog import CatalogState, _ERRORS
    state = db.session.scalar(select(CatalogState).where(CatalogState.item_id == item.id))
    if state and state.problem:
        return tr(*_ERRORS.get(state.problem, _ERRORS["mapping"]))
    if not state or not state.verified_at:
        return tr('Awaiting a signed Healthcare catalog update. Saved manufacturing details are retained.',
                  'بانتظار تحديث موقّع لدليل الرعاية الصحية. تم الاحتفاظ بتفاصيل التصنيع المحفوظة.')
    if not state.eligible:
        return tr('Healthcare no longer lists this item under a supplier containing Sierra Life.',
                  'لم يعد هذا الصنف مدرجاً في الرعاية الصحية تحت مورّد يتضمن اسمه Sierra Life.')
    if state.source_active is False:
        return tr('This item is inactive in Healthcare. Reactivate the existing item there to resume configuration.',
                  'هذا الصنف غير نشط في الرعاية الصحية. أعد تفعيله هناك لاستئناف الإعداد.')
    if item.uom_correction_required or not item.uom_id:
        return tr('The signed order unit needs review in synchronization notices.',
                  'راجع وحدة الطلب الموقّعة في تنبيهات المزامنة.')
    return tr('Review the local item and its Healthcare mapping in synchronization notices.',
              'راجع الصنف المحلي وربطه بالرعاية الصحية في تنبيهات المزامنة.')


def can_configure_product(item):
    from .catalog import can_configure
    return bool(item and item.is_active and item.uom and item.uom.is_active
                and not item.uom_correction_required and can_configure(item.id))


def _state(item, profile):
    return dict(code=item.item_code, name=item.item_name, active=item.is_active,
                kind=profile.kind if profile else None, uom_id=str(item.uom_id or ''),
                supplier_id=str(item.supplier_id), line_id=str(profile.line_id or '') if profile else None,
                content_qty=profile.content_qty if profile else None,
                content_uom_id=str(profile.content_uom_id or '') if profile else None)


def _write_items(records, kind, reason):
    """Use one allocation of serial numbers and one ORM batch for new identities."""
    if kind != 'raw':
        raise ValueError('Product identity is maintained in Healthcare.')
    actor = current_user.id
    refs = iter(reserve_serial_references('ITM', sum(r['item'] is None for r in records)))
    for r in records:
        row, profile = r['item'], r['profile']
        r['before'] = _state(row,profile) if row else None
        if not row:
            row = r['item'] = Item(item_ref=next(refs), created_by=actor)
            db.session.add(row)
        row.item_code, row.item_name, row.is_active = r['code'], r['name'], r['active']
        row.uom_id, row.uom_correction_required = r['unit'].id, False
        if r['supplier']:
            row.supplier_id, row.manufacturer = r['supplier'].id, r['supplier'].name
        row.updated_by, row.updated_at = actor, utcnow()
    db.session.flush()
    for r in records:
        row, profile = r['item'], r['profile']
        if not profile:
            profile = r['profile'] = FactoryItem(item_id=row.id, kind=kind.upper(), classified_by=actor)
            db.session.add(profile)
        profile.line_id = r['line'].id if r['line'] else None
        audit('Factory item updated' if r['before'] else 'Factory item created', row, before=r['before'],
              after=_state(row,profile), reason=reason, line_id=profile.line_id)
    db.session.flush()


def _active_materials(ids):
    if not ids:
        return {}
    stmt = select(Item).join(FactoryItem, FactoryItem.item_id == Item.id).join(Item.uom).where(
        Item.id.in_(ids), Item.is_active.is_(True), ~delivery_cost_item_predicate(),
        FactoryItem.kind == 'RAW', MeasurementUnit.is_active.is_(True)).options(
        joinedload(Item.uom)).order_by(Item.id).with_for_update(of=(Item, MeasurementUnit), read=True)
    return {r.id:r for r in db.session.scalars(stmt)}


def _bom_load(ids, lock=False):
    if not ids:
        return {}
    stmt = select(Bom).where(Bom.item_id.in_(ids), Bom.status.in_(('DRAFT','APPROVED'))).options(selectinload(Bom.entries))
    if lock:
        stmt = stmt.order_by(Bom.item_id,Bom.version).with_for_update()
    return {(b.item_id, b.status):b for b in db.session.scalars(stmt)}


def _measurement(entry):
    return (entry.qty,entry.uom_id,entry.customer_supplied,entry.conversion_id,
            entry.measured_qty,entry.measured_uom_id)


def _draft_recipe(item, profile, versions, recipe, reason):
    """Do not edit a prior BOM. Net content and entered units are versioned too."""
    draft = versions.get((item.id,'DRAFT'))
    current = draft or versions.get((item.id,'APPROVED'))
    if not recipe:
        if current:
            raise ValueError('A replacement BOM needs at least one raw material. The saved version remains unchanged.')
        return False
    if (current and {e.material_id:_measurement(e) for e in current.entries}==recipe
            and current.content_qty==profile.content_qty and current.content_uom_id==profile.content_uom_id):
        return False
    if draft:
        draft.status = 'RETIRED'
        draft.retired_at = utcnow()
        db.session.flush()
    bom = Bom(item_id=item.id,version=(current.version if current else 0)+1,
              created_by=current_user.id,status='DRAFT',
              content_qty=profile.content_qty,content_uom_id=profile.content_uom_id)
    bom.entries = [BomEntry(material_id=mid,qty=qty,uom_id=uid,customer_supplied=cust,
                            conversion_id=conversion,measured_qty=entered,measured_uom_id=source)
                   for mid,(qty,uid,cust,conversion,entered,source) in recipe.items()]
    db.session.add(bom)
    db.session.flush()
    audit('BOM revision drafted', bom, before={'previous_id':str(current.id) if current else None},
          after={'item_id':str(item.id),'version':bom.version,'material_count':len(recipe),
                 'content_qty':bom.content_qty,'content_uom_id':str(bom.content_uom_id)},
          reason=reason,line_id=profile.line_id)
    return True


def _validate_draft(draft, materials):
    rates = _rates(list(materials))
    units = choices({mid:m.uom for mid,m in materials.items()},rates,common_units())
    for entry in draft.entries:
        mid = entry.material_id
        if mid not in materials or materials[mid].uom_id != entry.uom_id:
            raise ValueError('Restore or replace inactive raw materials and verify their units.')
        if entry.measured_qty is None:
            continue
        if entry.conversion_id:
            # A pre-upgrade manual conversion remains auditable. Approval still
            # requires its active authorisation and a matching standard factor.
            rate = next((r for r in rates.get(mid,()) if r.id==entry.conversion_id),None)
            if not rate or rate.target_id!=entry.uom_id or (entry.measured_uom_id and entry.measured_uom_id!=rate.source_id):
                raise ValueError('The conversion was retired. Review and save a new recipe before approval.')
            exact = standard_factor(rate.source,rate.target)
            if exact is not None and exact!=rate.factor:
                raise ValueError('The draft references a conflicting conversion. Save with the standard unit.')
            choice = {'factor':rate.factor}
        else:
            choice = next((u for u in units[mid] if u['id']==str(entry.measured_uom_id)),None)
        if not choice or in_stock_units(entry.measured_qty,choice)!=entry.qty:
            raise ValueError('Review the measured quantity and unit before approving this draft.')


def _configure(item, profile, form, reason):
    require('bom',edit=True)
    # Healthcare owns identity. A forged edit request must not change or
    # reclassify a local Item, even with Finished Products Edit.
    if not item or not profile or not can_configure_product(item):
        raise ValueError('Review the active Healthcare product and resolve any synchronization issues first.')
    if any(k in form for k in ('code','name','unit','active','supplier','alternative')):
        raise ValueError('Only the manufacturing fields can be configured in Sierra Life.')
    line = db.session.get(ProductionLine, _id(form.get('line')), with_for_update={'read':True})
    if not line or not line.active:
        raise ValueError('Select an active production line.')
    require('masters',edit=True,line_id=line.id)
    content_qty = _decimal(form.get('content_qty'))
    content_unit = selected_unit(form.get('content_unit'),custom_name=form.get('content_custom'),actor_id=current_user.id)
    ids = [_id(v) for v in form.getlist('material')]
    if len(ids)>1000 or len(ids)!=len(set(ids)):
        raise ValueError('Enter each raw material once. Limit 1,000 entries per BOM.')
    materials = _active_materials(ids)
    if len(materials)!=len(ids):
        raise ValueError('One of the selected raw materials is inactive or missing a valid unit.')
    versions = _bom_load([item.id],lock=True)
    current = versions.get((item.id,'DRAFT')) or versions.get((item.id,'APPROVED'))
    if form.get('version','') != (str(current.id) if current else ''):
        raise ValueError('The current BOM changed. Review it before saving.')
    options = choices({mid:r.uom for mid,r in materials.items()},_rates(ids),common_units())
    recipe = {}
    for mid in ids:
        entered = _decimal(form.get(f'qty-{mid}'))
        selected = form.get(f'unit-{mid}')
        option = next((o for o in options[mid] if o['id']==selected),None)
        if not option:
            raise ValueError('Select a compatible unit or an approved material conversion.')
        quantity = in_stock_units(entered,option)
        source = int(option['source'])
        conversion = int(option['conversion']) if option['conversion'] else None
        stock_unit = materials[mid].uom_id
        recipe[mid] = (quantity,stock_unit,False,conversion,
                       entered if source!=stock_unit else None,source if source!=stock_unit else None)
    before = _state(item,profile)
    profile.line_id,profile.content_qty,profile.content_uom_id = line.id,content_qty,content_unit.id
    item.updated_at,item.updated_by = utcnow(),current_user.id
    if not recipe:
        raise ValueError('Add at least one raw material before activating the BOM.')
    drafted = _draft_recipe(item,profile,versions,recipe,reason)
    versions=_bom_load([item.id],lock=True)
    if versions.get((item.id,'DRAFT')):
        _activate_bom(item,profile,versions,reason)
    db.session.flush()
    audit('Manufacturing details updated',profile,before=before,after=_state(item,profile),reason=reason,line_id=line.id)
    _after_save('finished',[dict(item=item)])
    return drafted


def _after_save(kind, records):
    from .orders import revalidate
    if kind == 'finished':
        revalidate([r['item'].id for r in records])
    else:
        changed = [r['item'].id for r in records if r['before'] and
                   (r['before']['active'] != r['active'] or r['before']['supplier_id'] != str(r['item'].supplier_id)
                    or r['before']['kind'] != 'RAW' or r['before']['uom_id'] != str(r['unit'].id))]
        if changed:
            from .materials import reconcile
            affected = list(db.session.scalars(select(Bom.item_id).join(BomEntry,Bom.id==BomEntry.bom_id)
                .where(Bom.status=='APPROVED',BomEntry.material_id.in_(changed)).distinct()))
            if affected:
                revalidate(affected)
            reconcile(material_ids=changed)


@bp.post('/masters/<kind>/save')
def master_save(kind):
    require(_roles(kind))
    if not _can_edit(kind):
        abort(403)
    form = request.form
    row, profile = _read_item(_id(form['id']),kind,lock=True) if form.get('id') else (None,None)
    if row and row.updated_at.isoformat() != form.get('snapshot'):
        raise ValueError('This item changed. Refresh and review the current values.')
    reason = _text(form.get('reason'),500,'Reason for edit') if row else None
    if kind == 'finished':
        item, drafted = row, _configure(row,profile,form,reason)
    else:
        code = _text(form.get('code'),100,'Material code')
        name = _text(form.get('name'),300,'Material name')
        if is_delivery_cost_label(name):
            raise ValueError('A service item cannot be manufactured.')
        if db.session.scalar(select(Item.id).where(Item.item_code == code,Item.id != (row.id if row else 0))):
            raise ValueError('This material code is already in use. Search for it before editing.')
        unit = selected_unit(form.get('unit'),custom_name=form.get('custom'),actor_id=current_user.id)
        if row and row.uom_id and row.uom_id != unit.id:
            raise ValueError('Changing this unit would reinterpret recorded quantities. Keep the existing unit.')
        supplier = db.session.get(Supplier, _id(form.get('supplier')), with_for_update={'read':True})
        if not supplier or (not supplier.is_active and form.get('active') == '1'):
            raise ValueError('Supplier Setup Required. Select an active supplier.')
        record = dict(item=row,profile=profile,code=code,name=name,active=form.get('active')=='1',
                      unit=unit,line=None,supplier=supplier)
        _write_items([record],kind,reason)
        _after_save(kind,[record])
        item, drafted = record['item'],False
    target = url_for('flow.master_details', kind=kind, item_id=item.id)
    db.session.commit()
    if request.headers.get('X-Apex-Material')=='save':
        return jsonify(ok=True,url=target,message=tr('BOM saved and activated.','تم حفظ قائمة المواد وتفعيلها.') if kind=='finished' else tr('Material saved.','تم حفظ المادة.'))
    flash(tr('BOM saved and activated.', 'تم حفظ قائمة المواد وتفعيلها.') if kind=='finished'
          else tr('Saved.', 'تم الحفظ.'),'success')
    return redirect(target)


def _activate_bom(item,profile,versions,reason):
    require('bom',edit=True,line_id=profile.line_id)
    approved=versions.get((item.id,'APPROVED'))
    draft=versions.get((item.id,'DRAFT'))
    if not draft or not draft.entries:
        raise ValueError('Add valid raw materials before activating the BOM.')
    materials = _active_materials([e.material_id for e in draft.entries])
    _validate_draft(draft,materials)
    if draft.content_uom_id:
        selected_unit(draft.content_uom_id)
    if approved:
        approved.status, approved.retired_at = 'RETIRED', utcnow()
        db.session.flush()
    draft.status,draft.approved_at,draft.approved_by = 'APPROVED',utcnow(),current_user.id
    item.updated_at = utcnow()
    db.session.flush()
    audit('BOM approved', draft, before={'previous_approved_id':str(approved.id) if approved else None},
          after={'item_id':str(item.id),'version':draft.version,'status':draft.status}, reason=reason,line_id=profile.line_id)
    from .materials import reconcile, refresh_uncommitted_boms
    from .orders import revalidate
    revalidate(item.id)
    affected=refresh_uncommitted_boms(item_ids=[item.id],reason=reason)
    reconcile(affected['work_ids'],material_ids=affected['material_ids'])


@bp.post('/masters/bom/<int:item_id>/approve')
def master_approve(item_id):
    require('bom', edit=True)
    item, profile = _read_item(item_id,'finished',lock=True)
    versions = _bom_load([item_id],lock=True)
    approved = versions.get((item_id,'APPROVED'))
    draft = versions.get((item_id,'DRAFT'))
    if not draft or draft.id != _id(request.form.get('version')) or not draft.entries:
        raise ValueError('No matching draft is awaiting approval.')
    if (not profile or not profile.line or not profile.line.active or not can_configure_product(item)
            or item.updated_at.isoformat() != request.form.get('snapshot')):
        raise ValueError('Review current product, unit and production line before approval.')
    _activate_bom(item,profile,versions,_text(request.form.get('reason'),500,'Activation remarks'))
    db.session.commit()
    flash(tr('BOM approved. Pending setup was rechecked.', 'تم اعتماد قائمة المواد وإعادة التحقق من الطلبات المعلقة.'), 'success')
    return redirect(url_for('flow.master_details', kind='finished', item_id=item_id))




@bp.post('/masters/bom/<int:item_id>/conversion')
def master_rate(item_id):
    require('bom',edit=True)
    item, profile = _read_item(item_id,'finished',lock=True)
    if not profile or not can_configure_product(item):
        abort(404)
    form = request.form
    version = _id(form.get('version'))
    source_material = _id(form.get('material_id'))
    reason = _text(form.get('reason'),500,'Authorization remarks')
    if not db.session.scalar(select(BomEntry.id).join(Bom,Bom.id==BomEntry.bom_id).where(
            Bom.item_id==item.id,Bom.id==version,Bom.status.in_(('APPROVED','DRAFT')),
            BomEntry.material_id==source_material)):
        raise ValueError('Review the active recipe before changing unit conversions.')
    material = _active_materials([source_material]).get(source_material)
    if not material:
        raise ValueError('Choose an active raw material.')
    if form.get('retire'):
        rate = db.session.get(UnitConversion,_id(form['retire']),with_for_update=True)
        if not rate or not rate.active or rate.material_id != material.id:
            raise ValueError('The selected conversion is no longer active.')
        rate.active,rate.retired_at,rate.retired_by = False,utcnow(),current_user.id
        audit('Material conversion retired',rate,before={'active':True},after={'active':False},reason=reason)
    else:
        unit = selected_unit(_id(form.get('source')))
        if unit.id == material.uom_id or form.get('verified')!='1':
            raise ValueError('Select a different unit and confirm that the factor is approved for this material.')
        if standard_factor(unit, material.uom) is not None:
            raise ValueError('This standard conversion is provided automatically and cannot be overridden.')
        factor = _decimal(form.get('factor'))
        if db.session.scalar(select(UnitConversion.id).where(
                UnitConversion.material_id==material.id,UnitConversion.source_id==unit.id,
                UnitConversion.active.is_(True))):
            raise ValueError('Retire the existing conversion before approving a replacement.')
        rate = UnitConversion(material_id=material.id,source_id=unit.id,target_id=material.uom_id,
                              factor=factor,approved_by=current_user.id)
        db.session.add(rate)
        db.session.flush()
        audit('Material conversion approved',rate,after=dict(material_id=str(material.id),
              source_id=str(unit.id),target_id=str(material.uom_id),factor=str(factor)),reason=reason)
    db.session.commit()
    if request.headers.get('X-Apex-Material')=='rate':
        return jsonify(ok=True,url=url_for('flow.master_details',kind='finished',item_id=item_id,version=version),
                       message=tr('Unit conversion saved.','تم حفظ تحويل الوحدة.'))
    flash(tr('Unit conversion saved. Existing BOM quantities are unchanged.',
             'تم حفظ تحويل الوحدة. بقيت كميات القوائم الحالية كما هي.'),'success')
    return redirect(url_for('flow.master_details',kind='finished',item_id=item_id,version=version))
