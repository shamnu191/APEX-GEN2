"""Checks XLSX-provided values against the current canonical Operations line.

Used at preview and again *after* canonical line locks at save. These fields
are validation evidence; they never overwrite an Order or an Invoice snapshot.
"""
from decimal import Decimal
from SIERRA_HEALTHCARE.app.core.upload_contracts import money

CONTEXT_KEYS = ('value', 'tender', 'hospital_store', 'sales_rep')


def context_errors(values, line, quantity):
    from .services import calculate_line_value, canonical_unit_price
    errors=[]
    expected = {
        'tender': line.tender or '',
        'hospital_store': line.hospital or '',
        'sales_rep': line.med_rep or (line.salesman_user.username if line.salesman_user else ''),
    }
    labels={'tender':'Tender', 'hospital_store':'Hospital / NUPCO Store', 'sales_rep':'Sales Representative'}
    def text(value): return ' '.join(str(value or '').strip().casefold().split())
    for key, canonical in expected.items():
        supplied=values.get(key)
        if supplied is not None and str(supplied).strip() and text(supplied) != text(canonical):
            errors.append((labels[key], f'{labels[key]} does not match the selected Sales Orders line. Leave it blank to derive the canonical value.'))
    if values.get('value') not in (None, ''):
        try:
            actual=money(values['value'], 'Value')
            target=calculate_line_value(quantity, canonical_unit_price(line))
            if actual != target:
                errors.append(('Value','Value does not match canonical line pricing × Invoice Quantity. Leave it blank to calculate.'))
        except ValueError as exc:
            errors.append(('Value',str(exc)))
    return errors
