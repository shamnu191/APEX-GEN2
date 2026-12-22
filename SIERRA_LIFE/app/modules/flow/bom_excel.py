"""BOM Excel entry for the Finished Products master. No staged database writes."""
from collections import Counter
from hashlib import sha256
import json
import re

from flask import abort, jsonify, request, send_file
from flask_login import current_user
from sqlalchemy import select, text
from sqlalchemy.orm import joinedload
from werkzeug.datastructures import MultiDict

from ...extensions import db
from ...core.delivery_cost_access import delivery_cost_item_predicate
from ..items.models import Item, MeasurementUnit
from . import bp, bom_sheet as sheet, masters
from .bom_units import UnitList
from .catalog import CatalogState
from .common import require
from .master_models import FactoryItem, UnitConversion
from .uom_conversion import choices, common_units, format_qty, in_stock_units


def _access():
    require('masters', edit=True)
    require('bom', edit=True)


def _source():
    identity = db.session.scalar(text(
        "SELECT instance_id FROM apex_database_identity WHERE id=1 AND workspace='life'"))
    if not identity:
        abort(503)
    return str(identity)


def _digest(data):
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), default=str).encode()).hexdigest()


def _material(item):
    return f'{item.item_code} — {item.item_name}'


def _qty(value):
    return format_qty(value) if value is not None else ''


def _get(row, i):
    return row[i] if i < len(row) else ''


class Products:
    """Batched snapshots of only visible finished goods and their editable recipes."""

    def __init__(self, manifest=None, lock=False):
        source = _source()
        query = masters._filter('finished').options(joinedload(Item.uom))
        if manifest is not None:
            if manifest.get('source') != source or 'products' not in manifest:
                raise ValueError('Use a template from this Sierra Life database.')
            ids = [p[0] for p in manifest['products']]
            query = query.where(Item.id.in_(ids)).order_by(None).order_by(Item.id)
        if lock:
            query = query.with_for_update(of=Item)
        items = {x.id: x for x in db.session.scalars(query.limit(sheet.MAX_ROWS + 1))}
        if len(items) > sheet.MAX_ROWS:
            raise ValueError('More than 5,000 products match. Narrow the register filters and try again.')
        if manifest is None:
            ids = list(items)
        elif len(items) != len(ids):
            abort(403)
        profiles = select(FactoryItem).where(FactoryItem.item_id.in_(ids)).order_by(FactoryItem.item_id)
        if lock:
            profiles = profiles.with_for_update()
        self.profiles = {x.item_id: x for x in db.session.scalars(profiles)}
        self.blocked = set(db.session.scalars(select(CatalogState.item_id).where(
            CatalogState.item_id.in_(ids), (CatalogState.problem.is_not(None) | ~CatalogState.eligible))))
        versions = masters._bom_load(ids, lock=lock)
        self.current = {i: versions.get((i, 'DRAFT')) or versions.get((i, 'APPROVED')) for i in ids}
        entries = [e for bom in self.current.values() if bom for e in bom.entries]
        old_mids = {e.material_id for e in entries}
        old_rates = {e.conversion_id for e in entries if e.conversion_id}
        rate_sources = dict(db.session.execute(select(UnitConversion.id, UnitConversion.source_id)
                                               .where(UnitConversion.id.in_(old_rates))).all()) if old_rates else {}
        raw = (select(Item).join(FactoryItem, FactoryItem.item_id == Item.id).join(Item.uom).where(
            FactoryItem.kind == 'RAW', Item.is_active, MeasurementUnit.is_active, ~delivery_cost_item_predicate())
            .options(joinedload(Item.uom)).order_by(Item.item_code, Item.id))
        materials = {m.id: m for m in db.session.scalars(raw)}
        labels = Counter(_material(m) for m in materials.values())
        self.raw = {_material(m): m for m in materials.values() if labels[_material(m)] == 1}
        self.options = choices({i: x.uom for i, x in materials.items()}, masters._rates(list(materials)), common_units())
        if old_mids - materials.keys():
            materials.update({m.id: m for m in db.session.scalars(
                select(Item).where(Item.id.in_(old_mids - materials.keys())))})
        self.units = UnitList()
        self.items = items
        self.lines = {str(line.id): line.name for line in masters._lines() if line.active}
        self.initial, self.versions, self.old = {}, {}, {}
        products = []
        groups = 2
        for pk in ids:
            item, profile, bom = items[pk], self.profiles[pk], self.current[pk]
            content = bom or profile
            values = [item.item_code, item.item_name, _qty(content.content_qty),
                      self.units.labels.get(content.content_uom_id, '')]
            previous = {}
            if bom:
                for e in sorted(bom.entries, key=lambda x: x.id):
                    uid = e.measured_uom_id or rate_sources.get(e.conversion_id) or e.uom_id
                    display = [_material(materials[e.material_id]), _qty(e.measured_qty or e.qty), self.units.labels[uid]]
                    previous[e.material_id] = display
                    values.extend(display)
            groups = max(groups, len(previous))
            self.old[pk], self.initial[pk] = previous, values
            revision = _digest([item.uom_id, profile.line_id, profile.content_qty, profile.content_uom_id,
                                [(b.id, b.version, b.status) for b in
                                 (versions.get((pk, 'DRAFT')), versions.get((pk, 'APPROVED'))) if b], values])
            products.append([pk, item.item_code, item.item_name, revision])
            self.versions[pk] = revision
        if groups > sheet.MAX_GROUPS:
            raise ValueError('A current recipe exceeds the supported material count. Review it in the individual editor.')
        self.manifest = manifest or dict(source=source, groups=groups, products=products,
            materials={label: [m.id, m.uom_id] for label, m in self.raw.items()},
            units={str(uid): label for uid, label in self.units.live.items()})

    def material_labels(self):
        return [s for s, m in self.raw.items() if self.manifest['materials'].get(s) == [m.id, m.uom_id]]

    def unit_labels(self):
        return [s for s, uid in self.units.canonical.items() if self.manifest['units'].get(str(uid)) == s]

    def view(self, rows):
        return dict(token=sheet.pack(self.manifest), groups=self.manifest['groups'], limit=sheet.MAX_GROUPS,
                    rows=rows, materials=self.material_labels(), units=self.unit_labels(), lines=self.lines)

    def identity(self, records):
        seen = {}
        for r, (values, (pk, code, name, stamp)) in enumerate(zip(records, self.manifest['products']), 2):
            if not any(values):
                values[:] = [code, name]
            if values[0] in seen:
                raise ValueError(sheet.at(r, 0, f'Duplicate product from row {seen[values[0]]}.'))
            seen[values[0]] = r
            if values[0] != code or self.items[pk].item_code != code:
                raise ValueError(sheet.at(r, 0, 'Product code changed. Download the original product list again.'))
            if _get(values, 1) != name or self.items[pk].item_name != name:
                raise ValueError(sheet.at(r, 1, 'Product name does not match the original code.'))

    def resolve(self, value):
        uid = self.units.resolve(value)
        if self.manifest['units'].get(str(uid)) != self.units.live[uid]:
            raise ValueError('Unit identity changed. Download a fresh template.')
        return uid

    def check_row(self, number, record, values, selected):
        pk, code, name, revision = record
        item, profile, bom = self.items[pk], self.profiles[pk], self.current[pk]
        initial = self.initial[pk]
        line = str(profile.line_id or '')
        errors, removed = [], []
        report = dict(row=number, status='unchanged', errors=errors, removed=removed, line=self.lines.get(line, ''),
                      choose=False, previous=initial[2:] if bom else [], replacement=bool(bom))
        if revision != self.versions[pk]:
            errors.append(sheet.at(number, 0, 'The BOM, product or production line changed. Download a fresh template.'))
        # Clearing an entire recipe, including its content, is never a deletion.
        if not any(values[2:]) or values[2:] == initial[2:]:
            if errors:
                report['status'] = 'invalid'
            return report, None

        def problem(c, message):
            errors.append(sheet.at(number, c, message))

        def weight(c):
            try:
                qty = masters._decimal(_get(values, c))
                values[c] = format_qty(qty)
                return qty
            except ValueError as exc:
                problem(c, str(exc))

        def unit(c):
            try:
                uid = self.resolve(_get(values, c))
                values[c] = self.units.live[uid]
                return uid
            except ValueError as exc:
                if _get(values, c) in self.units.technical:
                    values[c] = ''
                problem(c, str(exc))

        qty, content_unit = weight(2), unit(3)
        recipe, seen = {}, set()
        for c in range(4, len(values), 3):
            group = values[c:c+3]
            if not any(group):
                continue
            for offset in range(3):
                if not _get(group, offset):
                    problem(c+offset, 'Complete this material group or clear all three cells.')
            material = self.raw.get(group[0])
            entered = weight(c+1) if _get(group, 1) else None
            source = unit(c+2) if _get(group, 2) else None
            if not group[0]:
                continue
            if not material or self.manifest['materials'].get(group[0]) != [material.id, material.uom_id]:
                problem(c, 'Choose the exact active material code and name from the original list.')
                continue
            mid = material.id
            if mid in seen:
                problem(c, 'Duplicate material. Use it only once in this recipe.')
                continue
            seen.add(mid)
            if not entered or not source:
                continue
            opts = [o for o in self.options[mid] if o['source'] == str(source)]
            if len(opts) != 1:
                allowed = ', '.join(dict.fromkeys(self.units.live[int(o['source'])] for o in self.options[mid]))
                problem(c+2, 'Choose one compatible unit with a single conversion. Available units include ' + allowed + '.')
                continue
            option = opts[0]
            try:
                canonical = in_stock_units(entered, option)
            except ValueError as exc:
                problem(c+1, str(exc))
                continue
            recipe[mid] = (values[c:c+3], option['id'], format_qty(canonical))
        if not seen:
            problem(4, 'Add at least one complete material. A blank recipe cannot replace a saved BOM.')
        old = self.old[pk]
        removed.extend(triple for mid, triple in old.items() if mid not in seen)
        if not errors and initial[2:4] == values[2:4] and old == {mid: data[0] for mid, data in recipe.items()}:
            return report, None
        if (not item.is_active or not item.uom or not item.uom.is_active or item.uom_correction_required
                or item.id in self.blocked):
            problem(0, 'Check the active product, order unit and Healthcare synchronization in Finished Products.')
        if not line:
            report['choose'] = True
            line = selected.get(str(number), '')
            if not isinstance(line, str) or line not in self.lines:
                problem(0, 'Choose an authorized active production line during review.')
            else:
                report['line'] = self.lines[line]
        elif line not in self.lines:
            problem(0, 'The assigned production line is inactive or out of scope.')
        if errors:
            report['status'] = 'invalid'
            return report, None
        report['status'] = 'changed' if bom else 'new'
        form = MultiDict({'line': line, 'content_qty': format_qty(qty), 'content_unit': str(content_unit),
                          'version': str(bom.id) if bom else ''})
        for mid, (triple, choice, _) in recipe.items():
            form.add('material', str(mid))
            form[f'qty-{mid}'] = triple[1]
            form[f'unit-{mid}'] = choice
        return report, (pk, form, recipe, number)


    def review(self, records, selected):
        self.identity(records)
        if not isinstance(selected, dict):
            raise ValueError('Choose a valid production line.')
        reports, edits = [], []
        for r, (original, values) in enumerate(zip(self.manifest['products'], records), 2):
            report, change = self.check_row(r, original, values, selected)
            reports.append(report)
            if change:
                edits.append(change)
        counts = Counter(p['status'] for p in reports)
        result = dict(reports=reports, counts={k: counts[k] for k in ('new', 'changed', 'unchanged', 'invalid')})
        if not counts['invalid'] and edits:
            approval = _digest([current_user.id, self.manifest, records, reports,
                                [(pk, list(form.items(multi=True)), recipe) for pk, form, recipe, _ in edits]])
            result['review'] = sheet.pack({'approval': approval})
        return result, edits


def _request_data(lock=False):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValueError('Open a BOM Excel Template first.')
    manifest = sheet.unpack(data.get('token'))
    groups = data.get('groups')
    rows = data.get('rows')
    if ('products' not in manifest or type(groups) is not int
            or not manifest['groups'] <= groups <= sheet.MAX_GROUPS
            or not isinstance(rows, list) or len(rows) != len(manifest['products'])):
        raise ValueError('Keep the template product list and complete material groups.')
    for r, row in enumerate(rows, 2):
        if not isinstance(row, list) or len(row) > 4 + groups * 3:
            raise ValueError(sheet.at(r, 0, 'Unexpected row or column.'))
        for c, value in enumerate(row):
            if not isinstance(value, str) or len(value) > 1024 or re.search(r'[\x00-\x08\x0b-\x0c\x0e-\x1f]', value):
                raise ValueError(sheet.at(r, c, 'Invalid cell. Use plain text or a decimal.'))
            if c >= 2:
                row[c] = value.strip()
        while row and not row[-1]:
            row.pop()
    manifest['groups'] = groups
    return Products(manifest, lock), rows, data


def _json(**result):
    response = jsonify(ok=True, **result)
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.get('/masters/finished/bom-excel/template')
def master_bom_template():
    _access()
    products = Products()
    return _json(**products.view(list(products.initial.values())))


@bp.post('/masters/finished/bom-excel/download')
def master_bom_download():
    _access()
    products, rows, _ = _request_data()
    products.identity(rows)
    # Incomplete work may be downloaded and completed offline. Never refresh
    # the saved product/version snapshot just because columns were added.
    material_set = set(products.material_labels())
    for r, (row, original) in enumerate(zip(rows, products.manifest['products']), 2):
        pk = original[0]
        if products.versions[pk] != original[3]:
            raise ValueError(sheet.at(r, 0, 'The recipe has changed. Download a fresh template.'))
        for c in range(3, len(row)):
            if not row[c] or _get(products.initial[pk], c) == row[c]:
                continue
            if c % 3 == 0:
                try:
                    row[c] = products.units.live[products.resolve(row[c])]
                except ValueError as exc:
                    raise ValueError(sheet.at(r, c, str(exc))) from None
            elif c % 3 == 1 and row[c] not in material_set:
                raise ValueError(sheet.at(r, c, 'Select an existing material by code and name.'))
    out = sheet.write_sheet(products.manifest, rows, products.material_labels(), products.unit_labels())
    response = send_file(out, as_attachment=True, download_name='Sierra_Life_BOM_Template.xlsx',
                         mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.post('/masters/finished/bom-excel/upload')
def master_bom_upload():
    _access()
    manifest, rows = sheet.read_sheet(request.files.get('file'))
    products = Products(manifest)
    result, _ = products.review(rows, {})
    return _json(**products.view(rows), **result)


@bp.post('/masters/finished/bom-excel/review')
def master_bom_review():
    _access()
    products, rows, data = _request_data()
    result, _ = products.review(rows, data.get('selected', {}))
    return _json(rows=rows, lines=products.lines, **result)


@bp.post('/masters/finished/bom-excel/confirm')
def master_bom_confirm():
    _access()
    products, rows, data = _request_data(lock=True)
    result, changes = products.review(rows, data.get('selected', {}))
    if result['counts']['invalid']:
        raise ValueError(next(report['errors'][0] for report in result['reports'] if report['errors']))
    if not changes:
        return _json(saved=0)
    if not data.get('review') or sheet.unpack(data['review']) != sheet.unpack(result['review']):
        raise ValueError('The reviewed values have changed. Review the workbook again before confirming.')
    if result['counts']['changed'] and data.get('replace') is not True:
        raise ValueError('Confirm replacement of the existing recipes and the listed removals.')
    reason = masters._text(data.get('reason') if isinstance(data.get('reason'), str) else '', 500, 'Reason for edit')
    # Same Save & Activate routine and audit hooks as the individual editor.
    # A failure at any position rolls back the entire import.
    for pk, form, recipe, number in sorted(changes, key=lambda edit: edit[0]):
        try:
            masters._configure(products.items[pk], products.profiles[pk], form, reason)
        except ValueError as exc:
            raise ValueError(sheet.at(number, 0, str(exc))) from None
    db.session.commit()
    return _json(saved=len(changes))

