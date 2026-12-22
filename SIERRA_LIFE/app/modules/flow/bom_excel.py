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

    def __init__(self, manifest=None, lock=False, rows=None):
        source = _source()
        query = masters._filter('finished').options(joinedload(Item.uom))
        if manifest is not None:
            if manifest.get('source') != source or 'products' not in manifest:
                raise ValueError('Use a template from this Sierra Life database.')
            # Never lock unrelated products from a filtered template.
            codes = {r[0] for r in rows if any(r[4:])}
            ids = [p[0] for p in manifest['products'] if p[1] in codes]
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
            self.old[pk], self.initial[pk] = previous, values
            revision = _digest([item.uom_id, profile.line_id, profile.content_qty, profile.content_uom_id,
                                [(b.id, b.version, b.status) for b in
                                 (versions.get((pk, 'DRAFT')), versions.get((pk, 'APPROVED'))) if b], values])
            products.append([pk, item.item_code, item.item_name, revision])
            self.versions[pk] = revision
        self.manifest = manifest or dict(source=source, layout='components', products=products,
            materials={label: [m.id, m.uom_id] for label, m in self.raw.items()},
            units={str(uid): label for uid, label in self.units.live.items()})

        self.identities = {p[1]: p for p in self.manifest['products']}
        if len(self.identities) != len(self.manifest['products']):
            raise ValueError('The product list contains an ambiguous code. Review Finished Products.')

    def material_labels(self):
        return [s for s, m in self.raw.items() if self.manifest['materials'].get(s) == [m.id, m.uom_id]]

    def unit_labels(self):
        return [s for s, uid in self.units.canonical.items() if self.manifest['units'].get(str(uid)) == s]

    def view(self, rows):
        return dict(token=sheet.pack(self.manifest),
                    rows=rows, materials=self.material_labels(), units=self.unit_labels(), lines=self.lines)

    def component_rows(self):
        for pk, values in self.initial.items():
            for triple in self.old[pk].values() or [('', '', '')]:
                yield [*values[:4], *triple]

    def resolve(self, value):
        uid = self.units.resolve(value)
        if self.manifest['units'].get(str(uid)) != self.units.live[uid]:
            raise ValueError('Unit identity changed. Download a fresh template.')
        return uid

    def check_product(self, record, rows, selected):
        """Validate every component before constructing a single Save & Activate form."""
        first, head = rows[0]
        code = head[0]
        errors, removed, proposal = [], [], []
        report = dict(row=first, status='unchanged', errors=errors, removed=removed,
                      line='', choose=False, previous=[], replacement=False, proposed=proposal)

        def problem(r, column, message):
            errors.append(f'{code or "Missing product"} · {sheet.at(r, column, message)}')
            report['status'] = 'invalid'

        if not record:
            problem(first, 0, 'Use an exact finished product code included in this template.')
            return report, None
        pk, _, name, revision = record
        item, profile, bom = self.items[pk], self.profiles[pk], self.current[pk]
        line = str(profile.line_id or '')
        initial = self.initial[pk]
        report.update(previous=initial[2:] if bom else [], replacement=bool(bom),
                      line=self.lines.get(line, ''))
        if len(rows) > sheet.MAX_COMPONENTS:
            problem(rows[sheet.MAX_COMPONENTS][0], 4, 'The BOM editor supports up to 1,000 different materials per recipe.')
            return report, None
        if item.item_code != code or item.item_name != name:
            problem(first, 0, 'Product identity changed. Download a fresh template.')
            return report, None

        # An exact, untouched recipe stays read-only even if one of its
        # old units or materials has since been retired. No substitution or
        # activation is allowed on this path.
        if (bom and all(values[:4] == initial[:4] for _, values in rows)
                and Counter(tuple(values[4:]) for _, values in rows)
                == Counter(map(tuple, self.old[pk].values()))):
            return report, None

        def weight(r, values, c):
            try:
                qty = masters._decimal(values[c])
                values[c] = format_qty(qty)
                return qty
            except ValueError as exc:
                problem(r, c, str(exc))

        def unit(r, values, c):
            try:
                uid = self.resolve(values[c])
                values[c] = self.units.live[uid]
                return uid
            except ValueError as exc:
                if values[c] in self.units.technical:
                    values[c] = ''
                problem(r, c, str(exc))

        qty = content_unit = None
        recipe, seen = {}, {}
        for r, values in rows:
            if values[1] != name:
                problem(r, 1, 'Item Name does not match the original code.')
            row_qty, row_unit = weight(r, values, 2), unit(r, values, 3)
            if r == first:
                qty, content_unit = row_qty, row_unit
                proposal.extend(values[2:4])
            else:
                if row_qty and qty and row_qty != qty:
                    problem(r, 2, f'Repeat the per-piece weight from row {first}.')
                if row_unit and content_unit and row_unit != content_unit:
                    problem(r, 3, f'Repeat the product unit from row {first}.')
            for c in (4, 5, 6):
                if not values[c]:
                    problem(r, c, 'Complete this ingredient or clear all three material cells.')
            entered = weight(r, values, 5) if values[5] else None
            source = unit(r, values, 6) if values[6] else None
            proposal.extend(values[4:])
            if not values[4]:
                continue
            material = self.raw.get(values[4])
            if not material or self.manifest['materials'].get(values[4]) != [material.id, material.uom_id]:
                problem(r, 4, 'Choose the exact active material code and name from the original list.')
                continue
            mid = material.id
            if mid in seen:
                problem(r, 4, f'Duplicate material from row {seen[mid]}. Use each ingredient once.')
                continue
            seen[mid] = r
            if not entered or not source:
                continue
            opts = [o for o in self.options[mid] if o['source'] == str(source)]
            if len(opts) != 1:
                allowed = ', '.join(dict.fromkeys(self.units.live[int(o['source'])] for o in self.options[mid]))
                problem(r, 6, 'Choose a compatible unit with one approved conversion. Available units include ' + allowed + '.')
                continue
            try:
                canonical = in_stock_units(entered, opts[0])
            except ValueError as exc:
                problem(r, 5, str(exc))
                continue
            recipe[mid] = (values[4:], opts[0]['id'], format_qty(canonical))

        old = self.old[pk]
        # Compare by material ID. Moving a component in Excel is not a revision.
        if not errors and initial[2:4] == head[2:4] and old == {mid: data[0] for mid, data in recipe.items()}:
            return report, None
        if revision != self.versions[pk]:
            problem(first, 0, 'The BOM, product or production line changed. Download a fresh template.')
        removed.extend(triple for mid, triple in old.items() if mid not in seen)
        if (not item.is_active or not item.uom or not item.uom.is_active or item.uom_correction_required
                or item.id in self.blocked):
            problem(first, 0, 'Check the active product, order unit and Healthcare synchronization in Finished Products.')
        if not line:
            report['choose'] = True
            line = selected.get(str(first), '')
            if not isinstance(line, str) or line not in self.lines:
                problem(first, 0, 'Choose an authorized active production line during review.')
            else:
                report['line'] = self.lines[line]
        elif line not in self.lines:
            problem(first, 0, 'The assigned production line is inactive or out of scope.')
        if errors:
            return report, None
        report['status'] = 'changed' if bom else 'new'
        form = MultiDict({'line': line, 'content_qty': format_qty(qty), 'content_unit': str(content_unit),
                          'version': str(bom.id) if bom else ''})
        for mid, (triple, choice, _) in recipe.items():
            form.add('material', str(mid))
            form[f'qty-{mid}'] = triple[1]
            form[f'unit-{mid}'] = choice
        return report, (pk, form, recipe, first)

    def review(self, records, selected):
        if not isinstance(selected, dict):
            raise ValueError('Choose a valid production line.')
        reports, edits, by_code = [], [], {}
        for r, row in enumerate(records, 2):
            if not any(row[4:]):
                continue  # Empty starters and omitted products cannot delete a recipe.
            row.extend([''] * (len(sheet.HEADINGS) - len(row)))
            by_code.setdefault(row[0], []).append((r, row))
        for code, rows in by_code.items():
            report, change = self.check_product(self.identities.get(code), rows, selected)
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
    rows = data.get('rows')
    if (manifest.get('layout') != 'components' or 'products' not in manifest
            or not isinstance(rows, list) or len(rows) > sheet.MAX_SHEET_ROWS):
        raise ValueError('Use the seven-column BOM template and add one ingredient per row.')
    for r, row in enumerate(rows, 2):
        if not isinstance(row, list) or len(row) > len(sheet.HEADINGS):
            raise ValueError(sheet.at(r, 0, 'Unexpected row or column.'))
        for c, value in enumerate(row):
            if not isinstance(value, str) or len(value) > 1024 or re.search(r'[\x00-\x08\x0b-\x0c\x0e-\x1f]', value):
                raise ValueError(sheet.at(r, c, 'Invalid cell. Use plain text or a decimal.'))
            if c >= 2:
                row[c] = value.strip()
        while row and not row[-1]:
            row.pop()
    return Products(manifest, lock, rows), rows, data


def _json(**result):
    response = jsonify(ok=True, **result)
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.get('/masters/finished/bom-excel/template')
def master_bom_template():
    _access()
    products = Products()
    return _download(products, list(products.component_rows()))


@bp.post('/masters/finished/bom-excel/download')
def master_bom_download():
    _access()
    products, rows, _ = _request_data()
    # Re-export entered data without rebasing any signed product versions.
    for r, row in enumerate(rows, 2):
        if not any(row[4:]):
            continue
        identity = products.identities.get(row[0])
        if not identity or _get(row, 1) != identity[2]:
            raise ValueError(sheet.at(r, 0, 'Keep the original product code and name.'))
        if products.versions[identity[0]] != identity[3]:
            raise ValueError(sheet.at(r, 0, 'The recipe has changed. Download a fresh template.'))
        for c in (3, 6):
            if _get(row, c):
                try:
                    row[c] = products.units.live[products.resolve(row[c])]
                except ValueError as exc:
                    raise ValueError(sheet.at(r, c, str(exc))) from None
    return _download(products, rows)


def _download(products, rows):
    out = sheet.write_sheet(products.manifest, rows, products.material_labels(), products.unit_labels())
    response = send_file(out, as_attachment=True, download_name='Sierra_Life_BOM_Template.xlsx',
                         mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.post('/masters/finished/bom-excel/upload')
def master_bom_upload():
    _access()
    manifest, rows = sheet.read_sheet(request.files.get('file'))
    products = Products(manifest, rows=rows)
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
            raise ValueError(f"{products.items[pk].item_code} · {sheet.at(number, 0, str(exc))}") from None
    db.session.commit()
    return _json(saved=len(changes))

