"""Authorized preview documents use current components and synthetic values."""
from copy import deepcopy
import json
from pathlib import Path

from flask import current_app, render_template
from flask_login import current_user

from .source_text import read_source_text

from .registry import TABLE_REGISTRY, _APP, _TableBlocks, _project_markup, _source_values
from .preview_context import _alternate_contexts, generic_table, representative_context, sample_value, source_row_template


def _supplier_sample(renderer, *, international=False):
    """Display-only line states consumed by the existing supplier components."""
    answered = renderer == 'supplier-review'
    lines, operational = [], []
    for index, total in enumerate((1250, 375, 12480, 92)):
        line_id, quantity = str(index + 1), str(total)
        remarks = sample_value({'key': 'remarks'}, index)
        lines.append({
            'purchase_order_line_id': line_id,
            'po_line': str((index + 1) * 10).zfill(6),
            'item_name': sample_value({'key': 'item'}, index),
            'item_code': 'NUT-PLUS-0248-' + str(index + 1).zfill(2),
            'current_qty_exact': quantity, 'ordered_qty_exact': quantity,
            'confirmed_qty_exact': quantity if answered else '0',
            'response_recorded': answered, 'confirmation_ready': True,
            'is_issued': True, 'procurement_route': 'INTERNATIONAL' if international else 'LOCAL_FACTORY',
            'local_received_qty': '0',
            'eta': ('2027-01-15', '2027-02-28', '2027-03-07', '2027-04-19')[index] if answered else '',
            'remarks': remarks,
        })
        operational.append({'id_exact': line_id, 'ordered_qty_exact': quantity,
                            'dispatched_qty': '0', 'comments_text': remarks})
    return {'supplier_review': {'read_only': answered, 'can_confirm': not answered, 'lines': lines},
            'supplier_operational': operational}


def document_data(definition, context_id=None):
    raw = TABLE_REGISTRY[definition['key']]
    context = deepcopy(raw.get('render_context') or {})
    if context_id:
        selected = next((value for value in _alternate_contexts(context) if value.get('id') == context_id), None)
        if selected is None:
            from .policy import LayoutError
            raise LayoutError('Unknown table preview context.')
        context = {**context, **selected}
    context.setdefault('kind', 'full-page')
    context.setdefault('blueprint', raw.get('module_id', 'core'))
    context.setdefault('endpoint', '')
    context.setdefault('ancestry', [])
    context.setdefault('templates', [context['template']] if context.get('template') else [])
    definition = deepcopy(definition)
    definition['render_context'] = context
    data = {'definition': definition, 'context': context, 'html': '', 'rows': [], 'open_order': None, 'left_percent': None}
    if context.get('endpoint'):
        from SIERRA_HEALTHCARE.app.core.side_cards import definition as card_definition, configuration
        try:
            spec = card_definition(current_user, context['endpoint'])
            data['left_percent'] = configuration(current_user, spec)['left_percent']
        except (KeyError, ValueError):
            pass
        except Exception as exc:
            from werkzeug.exceptions import Forbidden, NotFound
            if not isinstance(exc, (Forbidden, NotFound)):
                raise
    if context.get('renderer') in {'supplier-review', 'supplier-response'}:
        international = (context.get('enhancer') == 'supplier-order-modal'
                         and context.get('values', {}).get('page_mode') == 'all')
        data.update(_supplier_sample(context['renderer'], international=international))
        if context.get('enhancer') == 'supplier-order-modal':
            from SIERRA_HEALTHCARE.app.core.security import module_permissions
            data['supplier_can_qty_adjust'] = bool(international and module_permissions(current_user, 'procurement_purchase_orders').edit)
        return data
    if context.get('renderer') in {'record-table', 'open-orders'}:
        for index in range(4):
            row = {}
            for column in definition['columns']:
                value = sample_value(column, index)
                if column.get('format') == 'number':
                    value = value.replace(',', '')
                row[column.get('field', column['key'])] = value
                row[column['key']] = value
            data['rows'].append(row)
        if definition['key'] == 'inventory.movement_preview':
            # These are display-only examples of the existing ledger fields.
            # The operational renderer still receives only its canonical API data.
            samples = (
                ('Inventory', 'INT-0248-0001'),
                ('Item', 'Nutritional Formula Plus — vanilla flavour, 24 × 200 ml'),
                ('Batch', 'BATCH-2027-001'),
                ('Movement Type', 'Warehouse transfer'),
                ('Event Date', '15-Jan-2027'),
                ('From', 'Central Warehouse / A-01-02'),
                ('To', 'Distribution Warehouse / B-03-01'),
                ('Move Quantity', '1,250'),
                ('Reference', 'TRO-0248-0001'),
            )
            data['rows'] = [dict(label=label, field=label, value=value, details=value)
                            for label, value in samples]
        if context['renderer'] == 'open-orders':
            for index, row in enumerate(data['rows']):
                total = (1250, 375, 12500, 500)[index]
                stage = total // 5
                row.update(line_id=index+1, line_number=str((index+1)*10).zfill(6),
                           item_name=sample_value({'key':'item'},index), item_code='NUT-PLUS-0247',
                           confirmed=str(total), under_production=str(stage), ready=str(stage),
                           dispatched=str(stage), in_transit=str(stage), received=str(stage),
                           remaining=str(stage * 2), response_confirmed=str(total),
                           received_percent='20.0%', progress_valid=True, review=False,
                           discrepancy=False, segments=[])
                for column in definition['columns']:
                    if column['key'] in {'under_production','ready','dispatched','in_transit','received'}:
                        row['segments'].append({'key':column['key'],'label':column['label'],'quantity':str(stage),'percent':20,'percent_label':'20.0%'})
            data['open_order'] = {'lines': data['rows']}
        return data
    source = read_source_text(_APP.parent / raw['source'])
    blocks = _TableBlocks(source).blocks
    selected = next((value for value in blocks if value[2].get('data-layout-key') == definition['key']
                  or definition['key'] in [v['key'] for v in json.loads(value[2].get('data-layout-variants') or '[]')]), None)
    block = selected[-1] if selected else next((value[-1] for value in blocks), '<table class="erp-table"></table>')
    sample_kind = context.get('sample')
    if sample_kind == 'sales-items':
        # The operational component's literal column bindings also drive its
        # colgroup. Keep them when rendering the extracted preview table.
        values = _source_values(source[:selected[0]]) if selected else {}
        data['html'] = current_app.jinja_env.from_string(block).render(
            **{**values, **representative_context(sample_kind)})
    elif sample_kind == 'delivery-comparison':
        rendered = render_template(context['source_template'], **representative_context(sample_kind))
        data['html'] = next(block for _,_,attrs,_,block in _TableBlocks(rendered).blocks if attrs.get('data-layout-key') == definition['key'])
    else:
        values = {**(_source_values(source[:selected[0]]) if selected else {}), **context.get('values', {}), **context.get('variant_context', {})}
        if context.get('row_template'):
            import re
            row_source = source
            if context.get('row_source'):
                from .registry import DefinitionError
                path = (_APP.parent / context['row_source']).resolve()
                if not path.is_relative_to(_APP.resolve()) or path.suffix != '.js' or not path.is_file():
                    raise DefinitionError('The preview row source must be current workspace JavaScript.')
                row_source = read_source_text(path)
            row = source_row_template(row_source, context['row_template'], context.get('row_fragments'))
            if re.search(r'<tbody\b', block, re.I):
                block = re.sub(r'(<tbody\b[^>]*>).*?(</tbody>)', lambda match: match[1] + row + match[2],
                               block, count=1, flags=re.I | re.S)
            else:
                block = block.replace('</table>', '<tbody>' + row + '</tbody></table>')
        data['html'] = generic_table(block, definition, _project_markup, source_values=values)
    return data
