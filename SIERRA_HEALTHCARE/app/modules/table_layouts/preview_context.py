"""Source-owned table surroundings and representative, non-business samples.

Container geometry is deliberately absent here. The preview browser lays out
the same classes with the operational stylesheets at the real viewport size.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
from html import escape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from types import SimpleNamespace as Record

from .source_text import SourceTextError, read_source_text

_VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}
_CONTAINERS = {'main', 'section', 'article', 'aside', 'div', 'form', 'fieldset', 'dialog', 'details', 'table', 'tbody', 'tr', 'td'}
_INCLUDE = re.compile(r"{%[-\s]*(?:include|extends)\s+['\"]([^'\"]+)['\"]")
_EXPR = re.compile(r'{{.*?}}|{%.*?%}|{#.*?#}|\$\{.*?\}', re.S)


def _alternate_contexts(context):
    from .registry import DefinitionError
    if not isinstance(context, dict):
        raise DefinitionError('A table preview context must be an object.')
    alternates = context.get('alternates')
    # Optional fields in older compatible metadata may explicitly contain null.
    if alternates is None:
        return []
    if not isinstance(alternates, (list, tuple)):
        raise DefinitionError('Alternate table previews must be a list.')
    return alternates


def public_context(context):
    from .registry import DefinitionError
    alternates = _alternate_contexts(context)
    value = {}
    for key in ('id', 'kind', 'label', 'structure_revision'):
        if context.get(key) is None:
            continue
        if not isinstance(context[key], str):
            raise DefinitionError('Table preview labels and identities must be text.')
        value[key] = context[key]
    value['alternates'] = [public_context(child) for child in alternates]
    return value


def _attrs(values):
    """Only inert presentation attributes from trusted application source."""
    result = {}
    for key, value in dict(values).items():
        if key in {'class', 'id', 'style', 'role', 'colspan', 'rowspan', 'scope'} or key.startswith('data-'):
            if key.startswith('data-layout-') and key not in {'data-layout-column', 'data-layout-key'}:
                continue
            value = _EXPR.sub('', value or '').strip()
            if (value or key.startswith('data-')) and '<' not in value and '>' not in value:
                result[key] = value
    return result


@dataclass
class Node:
    tag: str
    attrs: dict = field(default_factory=dict)
    parent: object = None
    children: list = field(default_factory=list)
    start: int = 0
    end: int = 0


class SourceTree(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.source = source
        self.offsets = [0] + [m.end() for m in re.finditer('\n', source)]
        self.root = Node('root')
        self.stack = [self.root]
        self.nodes = []
        self.feed(source)

    def position(self):
        line, column = self.getpos()
        return self.offsets[line - 1] + column

    def handle_starttag(self, tag, attrs):
        node = Node(tag, dict(attrs), self.stack[-1], start=self.position())
        self.stack[-1].children.append(node)
        self.nodes.append(node)
        if tag not in _VOID:
            self.stack.append(node)
        else:
            node.end = self.position() + len(self.get_starttag_text())

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                end = self.source.find('>', self.position()) + 1
                for node in self.stack[index:]:
                    node.end = end
                self.stack = self.stack[:index]
                break

    def ancestors_at(self, offset):
        candidates = [n for n in self.nodes if n.start < offset and (n.end == 0 or n.end > offset) and n.tag in _CONTAINERS]
        return candidates


def _shell(node, depth=0):
    value = {'tag': node.tag, 'attrs': _attrs(node.attrs)}
    if depth < 2:
        value['children'] = [_shell(child, depth + 1) for child in node.children if child.tag in _CONTAINERS and child.tag != 'table'][:8]
    return value


def _path(nodes):
    result = []
    for index, node in enumerate(nodes):
        value = _shell(node, 3)
        child = nodes[index + 1] if index + 1 < len(nodes) else None
        classes = node.attrs.get('class', '')
        if any(name in classes.split() for name in ('aw-split', 'wf-grid', 'osh-list-layout')):
            before = node.children[:node.children.index(child)] if child in node.children else node.children[:1]
            value['before'] = [_shell(n) for n in before if n.tag in _CONTAINERS][:1]
        result.append(value)
    return result


class ContextCompiler:
    def __init__(self, root, *, on_error=None):
        self.root = Path(root)
        self.templates = {}
        self.template_errors = {}
        self._ancestry_cache = {}
        for path in self.root.rglob('*.html'):
            parts = path.parts
            if 'templates' in parts:
                name = '/'.join(parts[parts.index('templates') + 1:])
                try:
                    self.templates[name] = (path, read_source_text(path, self.root))
                except SourceTextError as error:
                    if on_error is None:
                        raise
                    self.template_errors[name] = error
                    on_error(error.source, '', error)
        self.parents = {}
        for name, (_, source) in self.templates.items():
            if name == 'layouts/base.html':
                continue
            for match in _INCLUDE.finditer(source):
                if match[1] != 'layouts/base.html':
                    self.parents.setdefault(match[1], []).append((name, match.start()))

    def require_templates(self, names, seen=None):
        """Do not compile a preview which depends on an unreadable template."""
        seen = set() if seen is None else seen
        for name in names:
            if not name or name in seen:
                continue
            seen.add(name)
            if name in self.template_errors:
                raise self.template_errors[name]
            if name in self.templates:
                self.require_templates((match[1] for match in _INCLUDE.finditer(self.templates[name][1])), seen)

    def name(self, path):
        parts = Path(path).parts
        return '/'.join(parts[parts.index('templates') + 1:]) if 'templates' in parts else ''

    def at(self, source, offset, values=None):
        """Project declared branches before locating a source-owned container.

        A marker retains the location even when preceding Jinja branches are
        removed. Unknown business conditions are never executed.
        """
        from .registry import _project_markup
        cache_key = (source, offset, json.dumps(values or {}, sort_keys=True))
        if cache_key in self._ancestry_cache:
            return deepcopy(self._ancestry_cache[cache_key])
        marker = '<apex-preview-source-anchor></apex-preview-source-anchor>'
        projected = _project_markup(source[:offset] + marker + source[offset:], values or {})
        position = projected.find(marker)
        if position < 0:
            return []
        result = _path(SourceTree(projected).ancestors_at(position))
        self._ancestry_cache[cache_key] = result
        return deepcopy(result)

    def mounted(self, context):
        name, selector = context.get('template'), context.get('mount')
        if name in self.template_errors:
            raise self.template_errors[name]
        if name not in self.templates or not selector:
            return None
        from .registry import _project_markup
        source = _project_markup(self.templates[name][1], context.get('values', {}))
        tree = SourceTree(source)
        def matches(node):
            if selector.startswith('#'):
                return node.attrs.get('id') == selector[1:]
            if selector.startswith('.'):
                return selector[1:] in node.attrs.get('class', '').split()
            attribute = re.fullmatch(r'\[([\w-]+)(?:=[\"\']?([^\"\']+)[\"\']?)?\]', selector)
            return bool(attribute and attribute[1] in node.attrs and
                        (attribute[2] is None or node.attrs[attribute[1]] == attribute[2]))
        node = next((node for node in tree.nodes if matches(node)), None)
        return _path(tree.ancestors_at(node.start) + [node]) if node else None

    def chain(self, name, stop=None, seen=(), values=None):
        if name in self.template_errors:
            raise self.template_errors[name]
        if name == stop or name in seen or len(seen) > 7:
            return [], [name]
        parents = self.parents.get(name, [])
        # A native workspace is the ordinary context; full-screen variants are
        # selectable explicitly on components which are also used in a preview.
        parents = sorted(parents, key=lambda value: ('full' in value[0], not value[0].endswith('_workspace.html'), value[0]))
        if stop:
            def leads(value):
                return value[0] == stop or stop in self.chain(value[0], None, (*seen, name), values)[1]
            parents = sorted(parents, key=lambda value: not leads(value))
        if not parents:
            return [], [name]
        owner, offset = parents[0]
        before, names = self.chain(owner, stop, (*seen, name), values)
        return before + self.at(self.templates[owner][1], offset, values), names + [name]

    def describe(self, path, offset, attrs, block, explicit=None):
        name = self.name(path)
        context = deepcopy(explicit or {})
        if attrs.get('data-layout-context'):
            context.update(json.loads(attrs['data-layout-context']))
        local = self.at(read_source_text(path, self.root), offset, context.get('values'))
        ancestors, templates = self.chain(name, context.get('fragment') or context.get('template'), values=context.get('values')) if name else ([], [])
        ancestors += local
        mounted = self.mounted(context)
        if mounted is not None:
            ancestors = mounted + local
        if context.get('host') == 'aurora':
            # An injected fragment stops at its actual shared presenter; the
            # record shell itself comes from aurora_records.js at runtime.
            if context.get('fragment'):
                ancestors, names = self.chain(name, context['fragment'], values=context.get('values'))
                ancestors += local
                templates += names
        if 'kind' not in context:
            classes = ' '.join(a['attrs'].get('class', '') for a in ancestors)
            if any(a['tag'] == 'dialog' or 'erp-modal' in a['attrs'].get('class', '').split() for a in ancestors):
                context['kind'] = 'modal'
            elif any(a['tag'] == 'table' for a in ancestors):
                context['kind'] = 'nested'
            elif re.search(r'\b(?:aw-split|ar-split|wf-grid|osh-list-layout)\b', classes):
                context['kind'] = 'right-panel'
            else:
                context['kind'] = 'full-page'
        context.setdefault('template', templates[0] if templates else name)
        context['templates'] = list(dict.fromkeys([context.get('template'), *context.get('templates', []), *templates]))
        context['templates'] = [v for v in context['templates'] if v and v != 'layouts/base.html']
        if context.get('renderer') == 'record-page':
            # Aurora's actual page presenter replaces the source page's shell
            # with its shared record table. Its queue owns the outer assets.
            ancestors = []
            context['templates'] = list(dict.fromkeys([context['template'], *context.get('asset_templates', [])]))
        self.require_templates([*context['templates'], context.get('fragment'), context.get('source_template')])
        from .preview_routes import resolve
        owner = resolve(context['templates'], context.get('blueprint') or (name or path.parent.name).split('/')[0], context.get('endpoint'))
        context.update({key: value for key, value in owner.items() if value})
        context['ancestry'] = ancestors
        context['table_attrs'] = _attrs(attrs)
        alternate_attrs = {key: value for key, value in attrs.items() if key != 'data-layout-context'}
        context['alternates'] = [self.describe(path, offset, alternate_attrs, block, explicit=value)
                                 for value in _alternate_contexts(context)]
        context['structure_revision'] = sha256((json.dumps(context, sort_keys=True) + block).encode()).hexdigest()[:16]
        return context

    def javascript(self, context):
        context = deepcopy(context or {})
        context.setdefault('kind', 'full-page')
        context.setdefault('ancestry', [])
        name = context.get('template', '')
        mounted = self.mounted(context)
        if mounted is not None:
            context['ancestry'] = mounted
        context['templates'] = list(dict.fromkeys([name, *context.get('templates', [])]))
        context['templates'] = [name for name in context['templates'] if name]
        self.require_templates(context['templates'])
        from .preview_routes import resolve
        context.update({key: value for key, value in resolve(context['templates'], context.get('blueprint'), context.get('endpoint')).items() if value})
        context['structure_revision'] = sha256(json.dumps(context, sort_keys=True).encode()).hexdigest()[:16]
        context['alternates'] = [self.javascript(value) for value in _alternate_contexts(context)]
        return context


def _tag(tag, attrs):
    return '<' + tag + ''.join(' ' + key + '="' + escape(str(value), quote=True) + '"' for key, value in attrs.items()) + '>'


def sample_value(column, index):
    key = column['key'].lower()
    if key in {'receipt', 'paid', 'is_paid', 'received_receipt', 'is_enabled', 'enabled', 'approved'}:
        return ['Yes', 'No', 'Yes', 'No'][index % 4]
    if key in {'item_id', 'product_id'}:
        return 'ITM-0247-' + str(index + 1).zfill(4)
    if key in {'item_type', 'item_type_name', 'product_type'}:
        return 'Nutrition'
    if key in {'po', 'po_id', 'po_ref', 'po_number', 'purchase_order', 'order_ref'}:
        return 'PO-0247-' + str(index + 1).zfill(4)
    if key in {'invoice', 'invoice_id', 'invoice_ref', 'invoice_number'}:
        return 'INV-0247-' + str(index + 1).zfill(4)
    if key in {'shipment', 'shipment_id', 'shipment_ref'}:
        return 'SHP-0247-' + str(index + 1).zfill(4)
    if key in {'asn', 'gr', 'sus'}:
        return key.upper() + '-0247-' + str(index + 1).zfill(4)
    if key in {'reference', 'ref'} or key.endswith(('_ref', '_reference')):
        return 'REF-0247-' + str(index + 1).zfill(4)
    if key == 'type' or key.endswith('_type'):
        return 'Standard'
    if column.get('format') == 'number' or re.search(r'qty|quantity|confirmed|production|dispatch|transit|received|remaining|available|booked|ordered|invoiced|on_hold', key):
        return ['1,250', '375', '12,480', '92'][index % 4]
    if re.search(r'price|value|amount|vat', key):
        return ['1,250.750', '375.125', '12,480.000', '92.500'][index % 4]
    if re.search(r'(?:^|_)(?:date|mfg|exp|eta)(?:_|$)', key) or key in {'created', 'updated'} or key.endswith('_at'):
        return ['15-Jan-2027', '28-Feb-2027', '07-Mar-2027', '19-Apr-2027'][index % 4]
    if re.search(r'po_line|line_number|^line$', key):
        return ['000010', '000020', '000030', '000040'][index % 4]
    if re.search(r'nupco', key):
        return '0501800000030' + str(index)
    if re.search(r'item_code|sku', key):
        return 'NUT-PLUS-0247-' + str(index + 1)
    if re.search(r'item|product|description', key):
        return 'Nutritional Formula Plus — vanilla flavour, complete oral and tube feeding nutrition 24 × 200 ml'
    if 'location' in key:
        return 'Central Distribution Warehouse · Aisle A-12 · Rack 04 · Bin 06'
    if 'batch' in key:
        return 'LOT-2027-0247-' + str(index + 1).zfill(3)
    if 'status' in key:
        return ['Partially Received', 'Awaiting Warehouse Response', 'Confirmed', 'Available'][index % 4]
    if re.search(r'remark|reason|note|title', key):
        return 'Please verify the recorded batch, expiry date and delivery location before completing this order.'
    if re.search(r'supplier|warehouse|facility|hospital', key):
        return 'Central Medical Supplies and Regional Distribution Centre'
    return 'Reference 0247-' + str(index + 1).zfill(4)


def _body_cells(block, columns):
    tree = SourceTree(block)
    table = next((n for n in tree.nodes if n.tag == 'table'), None)
    rows = [n for n in tree.nodes if n.tag == 'tr' and n.parent and n.parent.tag == 'tbody' and n.parent.parent is table]
    allowed = {c['key'] for c in columns}
    chosen = next((n for n in rows if len([c for c in n.children if c.tag in {'td', 'th'} and c.attrs.get('colspan', '1') == '1']) >= len(columns)), None)
    cells = [n for n in chosen.children if n.tag in {'td', 'th'}] if chosen else []
    by_key = {n.attrs.get('data-layout-column'): n for n in cells if n.attrs.get('data-layout-column') in allowed}
    return tree, by_key, cells, chosen


def source_row_template(source, identity, fragments=None, *, _fragment=False, _trail=()):
    """Read an explicitly marked current JS row without evaluating JavaScript.

    Interpolated business values become representative cells. Nested literal
    markup keeps the real wrappers/controls of an illustrative source branch.
    No functions, business reads, listeners or transaction handlers execute.
    """
    from .registry import DefinitionError
    if not isinstance(identity, str) or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.:-]{0,189}', identity):
        raise DefinitionError('A preview row requires a stable source identity.')
    fragments = fragments or {}
    if (not isinstance(fragments, dict) or len(fragments) > 32
            or any(not isinstance(name, str) or not re.fullmatch(r'[A-Za-z_$][\w$]{0,99}', name)
                   for name in fragments)):
        raise DefinitionError('Preview fragments require stable source function identities.')
    if identity in _trail or len(_trail) > 8:
        raise DefinitionError('Preview source fragments contain a circular reference.')
    marker_kind = 'fragment' if _fragment else 'row'
    marker = re.compile(r'/\*\s*apex-table-' + marker_kind + r':\s*' + re.escape(identity) + r'\s*\*/')
    matches = list(marker.finditer(source))
    if len(matches) != 1:
        raise DefinitionError('The current source row must have one matching marker.')
    tail = source[matches[0].end():]
    first = re.search(r"[`'\"]", tail)
    if first is None or first.start() > 300:
        raise DefinitionError('The current source row has no adjacent literal markup.')

    def literal(text, start, depth=0):
        if depth > 24:
            raise DefinitionError('The current preview row is nested too deeply.')
        quote, index, output = text[start], start + 1, []
        while index < len(text):
            char = text[index]
            if char == '\\':
                if index + 1 >= len(text):
                    break
                escaped = text[index + 1]
                output.append({'n': '\n', 'r': '\r', 't': '\t'}.get(escaped, escaped))
                index += 2
            elif char == quote:
                return ''.join(output), index + 1
            elif quote == '`' and text.startswith('${', index):
                markup, index = expression(text, index + 2, depth + 1)
                output.append(markup)
            else:
                output.append(char)
                index += 1
        raise DefinitionError('The current preview row contains unfinished markup.')

    def expression(text, index, depth):
        balance, markup, helpers = 1, [], []
        while index < len(text):
            char = text[index]
            if char in "'\"`":
                value, index = literal(text, index, depth)
                if re.search(r'<[A-Za-z][\w:-]*(?:\s|>)', value):
                    markup.append(value)
                continue
            if text.startswith('/*', index):
                end = text.find('*/', index + 2)
                if end < 0:
                    break
                index = end + 2
                continue
            if text.startswith('//', index):
                end = text.find('\n', index + 2)
                index = len(text) if end < 0 else end + 1
                continue
            function = re.match(r'([A-Za-z_$][\w$]*)\s*\(', text[index:])
            if function and function[1] in fragments:
                helpers.append(source_row_template(source, fragments[function[1]], fragments,
                                                   _fragment=True, _trail=(*_trail, identity)))
                index += function.end()
                continue
            if char == '{':
                balance += 1
            elif char == '}':
                balance -= 1
                if not balance:
                    return (markup[0] if markup else ''.join(helpers)), index + 1
            index += 1
        raise DefinitionError('The current preview row contains an unfinished expression.')

    markup, _ = literal(tail, first.start())
    if _fragment:
        if not re.search(r'<[A-Za-z][\w:-]*(?:\s|>)', markup):
            raise DefinitionError('The current preview fragment has no literal markup.')
        return markup
    if not re.search(r'<(?:td|th)\b', markup, re.I):
        raise DefinitionError('The current preview row has no table cells.')
    return markup if re.match(r'\s*<tr\b', markup, re.I) else '<tr>' + markup + '</tr>'


def _preview_column_context(block, definition, source_values):
    """Scalar presentation metadata only; no line-value/business providers."""
    from importlib import import_module
    from .registry import _APP
    table = next((node for node in SourceTree(block).nodes if node.tag == 'table'), None)
    provider = table.attrs.get('data-layout-provider', '') if table else ''
    typed = {}
    if provider:
        module, _, names = provider.partition(':')
        if module.startswith(_APP.parent.name + '.app.') and names:
            module = import_module(module)
            for name in names.split('+'):
                values = getattr(module, name)
                for value in values if isinstance(values, (list, tuple)) else (values,):
                    if hasattr(value, 'key'):
                        typed[value.key] = dict(vars(value))
                    elif isinstance(value, dict) and value.get('key'):
                        typed[value['key']] = dict(value)
    for column in definition['columns']:
        value = typed.setdefault(column['key'], {})
        value.update(key=column['key'], label=column['label'])
        value.setdefault('width_px', column.get('default_width', 145))
        value.setdefault('numeric', column.get('format') in {'number', 'money'})
        value.setdefault('quantity', column.get('format') == 'number')
        value.setdefault('money', column.get('format') == 'money')
        value.setdefault('date', column.get('format') == 'date')
        value.setdefault('always_visible', bool(column.get('required')))
        value.setdefault('sortable', bool(column.get('sortable')))
    context = {'full_view': True, 'hidden_col': False, 'state': {}, 'filters': {},
               'column_filters': {}, 'value': 0, 'po_type_filter_options': [], 'po_type_options': []}
    context.update(definition.get('render_context', {}).get('values', {}))
    context.update(source_values or {})
    if definition['key'] in {'factory.order_lines', 'factory.confirmed_lines'}:
        # A preview is one coherent representative response state. Discovery
        # still sees every source branch; the sample only exposes controls the
        # current permitted definition supports. No Factory records are read.
        editable = any(column['key'] == 'select' for column in definition['columns'])
        context.update(has_editable_lines=editable, line={
            'editable': editable, 'is_new': False, 'draft': None, 'proposal': None,
            'purchase_order_line_id': 1, 'line_number': '000010',
            'expected_ordered_qty': 1250, 'expected_confirmed_qty': 1250,
            'expected_response_recorded': True, 'expected_response_updated_at': None,
            'effective_ordered_qty': 1250, 'confirmed_qty': 1250, 'response_recorded': True,
            'additional_confirmed_qty': 0, 'shortfall_qty': 0, 'waiting_qty': 0,
            'eta': '2027-01-15', 'status': 'CONFIRMED', 'status_label': 'Confirmed',
            'item_name': sample_value({'key': 'item'}, 0),
            'item_code': 'NUT-PLUS-0247', 'nupco_code': '05018000000301',
            'remarks': sample_value({'key': 'remarks'}, 0),
        }, dispatch={'dispatch_status': 'Not Dispatched', 'dispatched_qty': 0,
                     'remaining_to_dispatch': 1250, 'ready_reserved_qty': 0, 'received_qty': 0})
        context['_preview_cell_values'] = {'ordered_qty': '1,250', 'confirmed_qty': '1,250',
                                           'eta': '2027-01-15', 'status': 'Confirmed'}
        context['_preview_control_values'] = {'confirmed_qty': '1250', 'eta': '2027-01-15',
                                               'remarks': context['line']['remarks']}
    elif definition['key'] == 'items.list.itemlistpanel':
        context.update(item={'is_active': True}, _preview_cell_values={'status': 'Active'})
    elif definition['key'] == 'invoices.invoice_list':
        context['_preview_cell_values'] = {'status': 'Active'}
    if provider:
        # Keep original identities until source cells are mapped; authorization
        # filters the emitted rows, so a denied leading cell cannot shift them.
        heading = block.partition('</thead>')[0]
        for variable in re.findall(r'{%\s*for\s+\w+\s+in\s+(\w+)\s*%}', heading):
            context[variable] = list(typed.values())
        context['default_columns'] = list(typed)
    return context, typed


def _preview_macros(definition):
    from .registry import _APP
    from jinja2 import Environment, nodes
    pending = list(definition.get('render_context', {}).get('templates', []))
    macros, seen = {}, set()
    while pending:
        name = pending.pop(0)
        if not name or name in seen:
            continue
        seen.add(name)
        choices = [_APP / 'templates' / name, _APP / 'modules' / name.split('/')[0] / 'templates' / name]
        path = next((candidate for candidate in choices if candidate.is_file()), None)
        if path is None:
            continue
        source = read_source_text(path)
        pending.extend(re.findall(r"{%[-\s]*from\s+['\"]([^'\"]+)['\"]\s+import", source))
        for match in re.finditer(r'{%[-\s]*macro\s+(\w+)\((.*?)\)\s*-?%}(.*?){%[-\s]*endmacro\s*-?%}', source, re.S):
            node = next(Environment().parse(match.group()).find_all(nodes.Macro))
            macros.setdefault(match[1], ([arg.name for arg in node.args], node.defaults, match[3]))
    return macros


def _preview_expand_macros(markup, context, macros, project, depth=0):
    if depth > 4:
        return markup
    from jinja2 import Environment, nodes
    from .preview_assets import _value, _UNKNOWN
    def expand(match):
        if match[1] not in macros:
            return match.group()
        call = next(Environment().parse(match.group()).find_all(nodes.Call))
        names, defaults, body = macros[match[1]]
        local = dict(context)
        for name, default in zip(names[-len(defaults):] if defaults else [], defaults):
            value = _value(default, context)
            local[name] = '' if value is _UNKNOWN else value
        for name, argument in zip(names, call.args):
            value = _value(argument, context)
            local[name] = '' if value is _UNKNOWN else value
        for argument in call.kwargs:
            value = _value(argument.value, context)
            local[argument.key] = '' if value is _UNKNOWN else value
        return _preview_expand_macros(project(body, local), local, macros, project, depth + 1)
    return re.sub(r'{{\s*(\w+)\(.*?\)\s*}}', expand, markup, flags=re.S)


def _preview_node_attrs(node):
    attrs = _attrs(node.attrs)
    for key in ('type', 'placeholder', 'inputmode', 'min', 'max', 'step', 'maxlength', 'rows', 'autocomplete', 'aria-label', 'title', 'pattern'):
        if key in node.attrs:
            value = _EXPR.sub('', node.attrs[key] or '').strip()
            if value:
                attrs[key] = value
    if node.tag == 'option':
        if 'value' in node.attrs:
            attrs['value'] = _EXPR.sub('', node.attrs['value'] or '')
        if 'selected' in node.attrs:
            attrs['selected'] = 'selected'
    if node.tag in {'input', 'select', 'textarea', 'button'}:
        if 'disabled' not in node.attrs:
            attrs['data-preview-active-control'] = 'true'
        attrs['disabled'] = 'disabled'
    if node.tag == 'a':
        attrs['href'] = '#'
    return attrs


def _preview_structure(node, content, *, source='', literal=False, column=None, index=0, control_value=None):
    if node.tag in {'script', 'style', 'link'} or 'hidden' in node.attrs:
        return ''
    attrs = _preview_node_attrs(node)
    if control_value is not None and node.tag == 'input' and attrs.get('type') not in {'checkbox', 'radio', 'file'}:
        attrs['value'] = control_value
    if node.tag in _VOID:
        return _tag(node.tag, attrs)
    if node.children:
        value = ''.join(_preview_structure(child, content, source=source, literal=literal, column=column, index=index, control_value=control_value) for child in node.children)
    elif node.tag == 'textarea' and control_value is not None:
        value = escape(control_value)
    elif literal or (node.tag == 'option' and source):
        from html import unescape
        fragment = source[node.start:node.end]
        fragment = fragment.partition('>')[2].rsplit('</', 1)[0]
        value = escape(unescape(re.sub(r'<[^>]+>', '', _EXPR.sub('', fragment))).strip())
    elif node.tag == 'small' and column and column.get('wrap_allowed'):
        value = 'NUPCO 05018000000301 · NUT-PLUS-0247'
    elif node.tag == 'button':
        # Keep the source control's caption and natural width. Dynamic labels
        # still receive an inert representative value; no handler executes.
        from html import unescape
        fragment = source[node.start:node.end].partition('>')[2].rsplit('</', 1)[0] if source else ''
        caption = unescape(re.sub(r'<[^>]+>', '', _EXPR.sub('', fragment))).strip()
        value = escape(caption) if caption else (content if column and column.get('key') not in {'action', 'actions', 'edit_line', 'select'} else 'View')
    else:
        value = content
    return _tag(node.tag, attrs) + value + '</' + node.tag + '>'


def generic_table(block, definition, project, source_values=None):
    context, metadata = _preview_column_context(block, definition, source_values)
    projected = project(block, context)
    from .registry import _Headers
    original_columns = _Headers(projected).columns
    render_columns = definition['columns']
    if definition.get('render_context', {}).get('columns_from_headings') is True:
        # One registered identity can have several source-owned tab layouts.
        # Keep its complete preference catalog, but render only this context's
        # real headings, in source order and within the authorized definition.
        if not original_columns:
            raise ValueError('The source context has no registered table headings.')
        permitted = {column['key']: column for column in definition['columns']}
        render_columns = [permitted[column['key']] for column in original_columns if column['key'] in permitted]
    original_columns = original_columns or definition['columns']
    tree, keyed, cells, row_node = _body_cells(projected, original_columns)
    def key_of(node):
        return next((node.attrs[key] for key in ('data-layout-column', 'data-ops-column', 'data-invoice-column', 'data-booking-column') if node.attrs.get(key)), None)
    # Match authoritative aliases before applying any denied-column projection.
    keyed.update({key_of(cell): cell for cell in cells if key_of(cell)})
    for position, column in enumerate(original_columns):
        if position < len(cells):
            keyed.setdefault(column['key'], cells[position])
    table = next((node for node in tree.nodes if node.tag == 'table'), None)
    attrs = _attrs(table.attrs) if table else {'class': 'erp-table'}
    attrs['data-layout-key'] = definition['key']
    html = [_tag('table', attrs)]
    colgroups = [node for node in tree.nodes if node.tag == 'colgroup' and node.parent is table]
    if colgroups:
        cols = [node for node in colgroups[0].children if node.tag == 'col']
        original = {column['key']: position for position, column in enumerate(original_columns)}
        html.append('<colgroup>' + ''.join(_tag('col', _attrs(cols[original[column['key']]].attrs)) for column in render_columns if column['key'] in original and original[column['key']] < len(cols)) + '</colgroup>')
    head = next((node for node in tree.nodes if node.tag == 'thead' and node.parent is table), None)
    rows = [node for node in (head.children if head else []) if node.tag == 'tr']
    macros = _preview_macros(definition) if any('filter' in row.attrs.get('class', '') for row in rows) else {}
    html.append(_tag('thead', _attrs(head.attrs) if head else {}))
    for row_index, row in enumerate(rows or [None]):
        headings = {key_of(node): node for node in (row.children if row else []) if node.tag in {'th', 'td'} and key_of(node)}
        html.append(_tag('tr', _attrs(row.attrs) if row else {}))
        for column in render_columns:
            node = headings.get(column['key'])
            attrs = _attrs(node.attrs) if node else {}
            attrs.update({'data-layout-column': column['key'], 'scope': 'col'})
            content = escape(column['label']) if row_index == 0 else ''
            if node and row_index == 0 and node.children:
                wrapper = next((child for child in node.children if child.tag in {'a', 'span', 'strong', 'div', 'label'}), None)
                if wrapper:
                    content = _tag(wrapper.tag, _preview_node_attrs(wrapper)) + content + '</' + wrapper.tag + '>'
            elif node and row_index:
                cell_markup = projected[node.start:node.end]
                cell_context = {**context, 'column': metadata.get(column['key'], column), 'key': column['key'], 'label': column['label']}
                expanded = _preview_expand_macros(cell_markup, cell_context, macros, project)
                fragment = SourceTree(expanded)
                cell = next((child for child in fragment.nodes if child.tag in {'th', 'td'}), None)
                if cell:
                    content = ''.join(_preview_structure(child, '', source=expanded, literal=True) for child in cell.children)
            html.append(_tag('th', attrs) + content + '</th>')
        html.append('</tr>')
    body = row_node.parent if row_node else next((node for node in tree.nodes if node.tag == 'tbody' and node.parent is table), None)
    html.append('</thead>' + _tag('tbody', _attrs(body.attrs) if body else {}))
    for index in range(4):
        html.append(_tag('tr', _attrs(row_node.attrs) if row_node else {}))
        for column in render_columns:
            node = keyed.get(column['key'])
            attrs = _attrs(node.attrs) if node else {}
            attrs.pop('rowspan', None)
            attrs.pop('colspan', None)
            attrs['data-layout-column'] = column['key']
            content = escape(context.get('_preview_cell_values', {}).get(column['key'], sample_value(column, index)))
            control_value = context.get('_preview_control_values', {}).get(column['key'])
            if column['key'] in {'action', 'actions', 'edit_line', 'select'}:
                if node and node.children:
                    content = ''.join(_preview_structure(child, 'View', source=projected, column=column, index=index, control_value=control_value) for child in node.children)
                else:
                    content = '<button type="button" class="btn btn-row-action" data-preview-active-control="true" disabled>View</button>' if column['key'] != 'select' else '<input type="checkbox" data-preview-active-control="true" disabled>'
            elif node and node.children:
                content = ''.join(_preview_structure(child, content, source=projected, column=column, index=index, control_value=control_value) for child in node.children)
            html.append(_tag('td', attrs) + content + '</td>')
        html.append('</tr>')
    return ''.join(html) + '</tbody></table>'


def representative_context(kind):
    item = Record(item_name='Nutritional Formula Plus — vanilla flavour, complete oral and tube feeding nutrition 24 × 200 ml', item_code='NUT-PLUS-0247', nupco_code='05018000000301', uom='PCS')
    if kind == 'sales-items':
        lines = [Record(id=i + 1, line_number=str((i + 1) * 10).zfill(6), item=item, item_code=item.item_code,
                        product_description=item.item_name, area='Central Region', is_cancelled=False,
                        delivered=0, stock_coverage=Record(status='AVAILABLE', label='Available for Allocation')) for i in range(4)]
        quantities = {line.id: Record(quantity=1250, invoiced_qty=375, requested_qty=125, on_hold_qty=125,
                                     booked_qty=250, remaining_qty=500) for line in lines}
        return {'w': Record(lines=Record(items=lines), quantities=quantities, requested={line.id: 125 for line in lines}, active_requests={})}
    if kind == 'delivery-comparison':
        batch = Record(batch='LOT-2027-0247-001', mfg_date=None, exp_date=None, selected_qty=1250, warehouse='Central Warehouse', location='Aisle A-12 · Rack 04')
        line = Record(id=1, requested_qty=1250, item=item, celiac_uom='PCS', operations_line=None, operations_order=None)
        original = Record(line=line, covered=1250, unsatisfied=0, original_stock_covered=1250, substitution_proposed=0)
        proposed = Record(item=item, item_id=1, quantity=1250, kind='Original Stock', suggestion_only=False, batch_details=[batch])
        group = {'items': [proposed], 'originals': [original], 'collective': False, 'status': 'Original Stock', 'partial_scope': False, 'remarks': '', 'warning': ''}
        return {'comparison_groups': [group, deepcopy(group)], 'requester_view': True,
                'delivery_request': Record(status='STOCK_PROPOSED', offer=True, is_celiac=False),
                'request_summary': Record(response_visible=True, coverage=Record(text='All Covered'))}
    return {}
