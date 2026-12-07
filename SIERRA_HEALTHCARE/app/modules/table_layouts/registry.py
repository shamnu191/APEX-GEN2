"""Compile current table definitions from the components that render the tables.

Eligible HTML tables declare data-layout-key and data-layout-column on their
headers. Metadata belongs on that same markup, not in a separately maintained
catalog. JS renderers can consume a JSON object following the marker
``/* apex-table-definition */`` or a list following ``/* apex-table-definitions */``.
The compiler reads those same objects. Compilation occurs once per worker; no
business rows or browser history are needed. Deployments get a content revision.
"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from functools import lru_cache
import hashlib
from html import unescape
from html.parser import HTMLParser
import importlib
import json
import logging
from pathlib import Path
import re
from threading import RLock

from jinja2 import Environment, TemplateError, meta

from .source_text import SourceTextError, read_source_text

_APP = Path(__file__).resolve().parents[2]
_DEFAULT_WORKSPACE = 'life' if _APP.parent.name == 'SIERRA_LIFE' else 'healthcare'
_IDENTITY = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,189}$")
_TOKENS = re.compile(r"({{.*?}}|{%.*?%}|{#.*?#})", re.S)
_JS_SCHEMA = re.compile(r"/\*\s*apex-table-definitions?\s*\*/\s*")
_ENV = Environment()
_LOG = logging.getLogger(__name__)


class DefinitionError(ValueError):
    """A component's metadata cannot safely describe an authorized table."""


def display_metadata(value):
    """Fill optional display names from stable identities, including legacy nulls.

    ``setdefault`` does not replace an explicit JSON null. Such a label used to
    reach the catalog sort and fail the entire page before any table appeared.
    This projection never changes table/column identities or saved preferences.
    """
    key = value['key']
    for name, fallback in (('module_id', key.split('.')[0]),
                           ('submodule_id', key.rsplit('.', 1)[0])):
        if not isinstance(value.get(name), str) or not value[name].strip():
            value[name] = fallback
    for name, fallback in (('module', value['module_id'].replace('_', ' ').title()),
                           ('label', key.rsplit('.', 1)[-1].replace('_', ' ').title())):
        if not isinstance(value.get(name), str) or not value[name].strip():
            value[name] = fallback
    return value


def _authorization_metadata(value):
    """Malformed access metadata must never become an unprotected definition."""
    for name in ('permissions', 'workspaces'):
        if name not in value:
            continue
        entries = value[name]
        if not isinstance(entries, (list, tuple)) or any(not isinstance(entry, str) or not _IDENTITY.fullmatch(entry) for entry in entries):
            raise DefinitionError(f'{name} must contain stable identities.')
        if name == 'workspaces' and any(entry not in {'healthcare', 'life'} for entry in entries):
            raise DefinitionError('Unknown workspace ownership.')
    if 'access_rules' in value:
        rules = value['access_rules']
        if not isinstance(rules, (list, tuple)) or any(
            not isinstance(rule, (list, tuple)) or len(rule) != 2
            or not isinstance(rule[0], str) or not _IDENTITY.fullmatch(rule[0])
            or rule[1] not in ('view', 'edit') for rule in rules
        ):
            raise DefinitionError('Access rules must contain a permission and capability.')
    for name in ('admin_only', 'self_service'):
        if name in value and type(value[name]) is not bool:
            raise DefinitionError(f'{name} must be a boolean.')


def _bool(value, default=False):
    return default if value is None else str(value).lower() in {'1', 'true', 'yes'}


def _list(value):
    return [part for part in re.split(r"[\s,]+", value or '') if part]


def _json(value, default):
    if not value:
        return default
    try:
        return json.loads(unescape(value))
    except (TypeError, ValueError):
        return default


def _number(value, default=None):
    try:
        return int(str(value).removesuffix('px'))
    except (TypeError, ValueError):
        return default


def _plain(value):
    value = re.sub(r"{{.*?}}|{%.*?%}|\$\{.*?\}", '', value or '', flags=re.S)
    return ' '.join(unescape(re.sub(r'<[^>]+>', ' ', value)).split())


@lru_cache(maxsize=4096)
def _expression_variables(expression):
    # Immutable source metadata only. User identity and expression values are
    # never retained; authorization still projects each request independently.
    return frozenset(meta.find_undeclared_variables(_ENV.parse('{{ ' + expression + ' }}')))


@lru_cache(maxsize=1024)
def _compiled_expression(expression):
    return _ENV.compile_expression(expression)


def _evaluate(expression, context):
    """Evaluate code-owned scalar expressions without running business helpers."""
    try:
        if _expression_variables(expression) - context.keys():
            return None, False
        return _compiled_expression(expression)(**context), True
    except Exception:
        return None, False


def _source_values(source):
    """Resolve literal component bindings declared before a table.

    Only values composed of scalar literals are retained. Row expressions,
    request state, permission helpers and application calls remain unevaluated.
    This covers source-owned header tuples without a second column catalog.
    """
    values = {}
    def literal(value):
        if value is None or type(value) in (str, bool, int, float):
            return True
        if isinstance(value, (list, tuple)) and len(value) <= 200:
            return all(literal(item) for item in value)
        if isinstance(value, dict) and len(value) <= 200:
            return all(isinstance(key, str) and literal(item) for key, item in value.items())
        return False
    for match in re.finditer(r'{%[-\s]*set\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*-?%}', source, re.S):
        try:
            expression = _ENV.parse('{{ ' + match[2] + ' }}').body[0].nodes[0]
            value = expression.as_const()
        except Exception:
            continue
        if literal(value):
            values[match[1]] = value
    return values


def _project_markup(source, context):
    """Select declared table variants without rendering operational templates."""
    # Literal header loops are themselves the authoritative column definition
    # (for example the Sales PO quantity headings). Expand their code-owned
    # scalar values without evaluating row loops or loading application data.
    tokens = _TOKENS.split(source)
    expanded, index = [], 0
    while index < len(tokens):
        token = tokens[index]
        match = re.fullmatch(r'{%\s*for\s+([A-Za-z_][A-Za-z0-9_, ]*)\s+in\s+(.*?)\s*%}', token, re.S)
        if match:
            depth, end = 1, index + 1
            while end < len(tokens):
                if re.match(r'{%\s*for\s', tokens[end]):depth += 1
                elif re.match(r'{%\s*endfor\s*%}', tokens[end]):depth -= 1
                if not depth:break
                end += 1
            values, known = _evaluate(match[2], context)
            if not depth and known and isinstance(values, (list, tuple)) and len(values) <= 200:
                names = [name.strip() for name in match[1].split(',')]
                body = ''.join(tokens[index+1:end])
                for value in values:
                    parts = (value,) if len(names) == 1 else value
                    if not isinstance(parts, (list, tuple)) or len(parts) != len(names):continue
                    expanded.append(_project_markup(body, {**context, **dict(zip(names, parts))}))
                index = end + 1
                continue
        expanded.append(token)
        index += 1
    source = ''.join(expanded)
    result, frames = [], []
    active = True
    for token in _TOKENS.split(source):
        if token.startswith('{#'):
            continue
        if token.startswith('{%'):
            command = token[2:-2].strip().strip('-').strip()
            if command.startswith('if '):
                value, known = _evaluate(command[3:], context)
                frames.append({'parent': active, 'known': known, 'taken': bool(value) if known else False})
                active = active and (bool(value) if known else True)
            elif command.startswith('elif ') and frames:
                frame = frames[-1]
                value, known = _evaluate(command[5:], context)
                active = frame['parent'] and (not frame['taken'] and bool(value) if known and frame['known'] else True)
                frame['taken'] = frame['taken'] or (bool(value) if known else False)
                frame['known'] = frame['known'] and known
            elif command == 'else' and frames:
                frame = frames[-1]
                active = frame['parent'] and (not frame['taken'] if frame['known'] else True)
            elif command == 'endif' and frames:
                active = frames.pop()['parent']
            continue
        if not active:
            continue
        if token.startswith('{{'):
            value, known = _evaluate(token[2:-2].strip(), context)
            result.append(str(value) if known and value is not None else token)
        else:
            result.append(token)
    return ''.join(result)


class _TableBlocks(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=False)
        self.source = source
        self.offsets = [0] + [match.end() for match in re.finditer('\n', source)]
        self.stack, self.blocks = [], []
        self.feed(source)

    def _position(self):
        line, column = self.getpos()
        return self.offsets[line - 1] + column

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            self.stack.append((self._position(), dict(attrs), self.get_starttag_text()))

    def handle_endtag(self, tag):
        if tag == 'table' and self.stack:
            start, attrs, opening = self.stack.pop()
            end = self.source.find('>', self._position()) + 1
            self.blocks.append((start, end, attrs, opening, self.source[start:end]))


def _provider(path):
    """Read typed definitions already used by the operational renderer."""
    module_name, _, names = path.partition(':')
    if not module_name.startswith('SIERRA_HEALTHCARE.app.') or not names:
        raise ValueError('Table column providers must be application definitions.')
    module = importlib.import_module(module_name)
    values = []
    for name in names.split('+'):
        value = getattr(module, name)
        values.extend(value if isinstance(value, (list, tuple)) else (value,))
    result = []
    for value in values:
        if isinstance(value, dict):
            column = deepcopy(value)
        elif isinstance(value, tuple):
            column = {'key': value[0], 'label': value[1], 'default_alignment': 'right', 'default_width': 148}
        else:
            column = {'key': value.key, 'label': value.label,
                      'default_width': getattr(value, 'width_px', 145),
                      'default_alignment': getattr(value, 'alignment', 'right' if getattr(value, 'numeric', False) else 'left'),
                      'default_visible': bool(getattr(value, 'always_visible', False) or getattr(value, 'default_visible', True)),
                      'required': bool(getattr(value, 'always_visible', False)),
                      'wrap_allowed': bool(getattr(value, 'long_text', False)),
                      'sortable': bool(getattr(value, 'sortable', False)),
                      'format': 'money' if getattr(value, 'money', False) else 'date' if getattr(value, 'date', False) else 'number' if getattr(value, 'numeric', False) else 'text'}
        result.append(column)
    return result


class _Headers(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.in_head = False
        self.current = None
        self.columns = []
        self.feed(source)

    def handle_starttag(self, tag, pairs):
        attrs = dict(pairs)
        if tag == 'table':
            self.depth += 1
        if self.depth != 1:
            return
        if tag == 'thead':
            self.in_head = True
        if tag == 'th' and self.in_head:
            self.current = (attrs, [])

    def handle_data(self, value):
        if self.current is not None and self.depth == 1:
            self.current[1].append(value)

    def handle_endtag(self, tag):
        if tag == 'th' and self.current is not None and self.depth == 1:
            attrs, text = self.current
            self.current = None
            if attrs.get('data-layout-column-provider'):
                columns = _provider(attrs['data-layout-column-provider'])
            else:
                key = attrs.get('data-layout-column') or attrs.get('data-ops-column') or attrs.get('data-invoice-column') or attrs.get('data-booking-column')
                if not key or not _IDENTITY.fullmatch(key):
                    return
                label = attrs.get('data-layout-label') or _plain(' '.join(text)) or attrs.get('aria-label') or key.replace('_', ' ').title()
                columns = [{'key': key, 'label': label}]
            for column in columns:
                if any(existing['key'] == column['key'] for existing in self.columns):
                    continue
                classes = attrs.get('class', '')
                column.update({key: value for key, value in {
                    'min_width': _number(attrs.get('data-layout-min-width')),
                    'default_min_width': _number(attrs.get('data-layout-default-min-width')),
                    'default_width': _number(attrs.get('data-layout-width')),
                    'default_alignment': attrs.get('data-layout-align') or ('right' if re.search(r'quantity|number|numeric|\bnum\b', classes) else None),
                    'format': attrs.get('data-layout-format') or ('number' if re.search(r'quantity|number|numeric|\bnum\b', classes) else None),
                }.items() if value is not None})
                for attr, key in (('required', 'required'), ('fixed', 'fixed_position'), ('visible', 'default_visible'), ('wrap', 'wrap_allowed'), ('sortable', 'sortable')):
                    if 'data-layout-' + attr in attrs:
                        column[key] = _bool(attrs['data-layout-' + attr])
                if 'data-layout-required' not in attrs and any(_bool(attrs.get(key)) for key in ('data-ops-always-visible', 'data-invoice-always-visible', 'data-booking-always-visible')):
                    column['required'] = True
                if attrs.get('data-layout-permissions'):
                    column['permissions'] = _list(attrs['data-layout-permissions'])
                if attrs.get('data-layout-access-rules'):
                    column['access_rules'] = json.loads(unescape(attrs['data-layout-access-rules']))
                self.columns.append(column)
        if tag == 'thead' and self.depth == 1:
            self.in_head = False
        if tag == 'table':
            self.depth -= 1


def _normalize(definition, source):
    if not isinstance(definition, dict):
        raise DefinitionError('A table definition must be an object.')
    value = deepcopy(definition)
    key = value.get('key', '')
    if not isinstance(key, str) or not _IDENTITY.fullmatch(key):
        raise DefinitionError('A table requires a stable technical identity.')
    display_metadata(value)
    value.setdefault('permissions', [])
    value.setdefault('admin_only', False)
    value.setdefault('self_service', False)
    value.setdefault('workspaces', ['life'] if key.startswith('factory.') else [_DEFAULT_WORKSPACE])
    _authorization_metadata(value)
    value['source'] = source
    value['schema_version'] = 3
    columns, seen = [], set()
    if not isinstance(value.get('columns'), (list, tuple)):
        raise DefinitionError('Table columns must be a list of current definitions.')
    for column in value['columns']:
        if not isinstance(column, dict):
            raise DefinitionError('Column definitions must be objects.')
        column_key = column.get('key', '')
        if not isinstance(column_key, str) or not _IDENTITY.fullmatch(column_key) or len(column_key) > 120:
            raise DefinitionError('A column requires a stable technical identity.')
        if column_key in seen:
            raise DefinitionError('Duplicate column identity.')
        seen.add(column_key)
        if not isinstance(column.get('label'), str) or not column['label'].strip():
            column['label'] = column_key.replace('_', ' ').title()
        _authorization_metadata(column)
        column.setdefault('min_width', 48)
        column.setdefault('max_width', 900)
        column.setdefault('default_width', 145)
        for name in ('min_width', 'max_width', 'default_width'):
            width = column[name]
            if name == 'default_width' and width is None:
                continue
            if type(width) is not int or not 1 <= width <= 900:
                raise DefinitionError(f'{name} must be a valid pixel width.')
        if column['max_width'] < column['min_width']:
            raise DefinitionError('Column maximum width is below its minimum.')
        if 'default_min_width' in column:
            width = column['default_min_width']
            if type(width) is not int or not column['min_width'] <= width <= column['max_width']:
                raise DefinitionError('Default minimum width must fit the column limits.')
        column.setdefault('default_alignment', None)
        if column['default_alignment'] not in (None, 'left', 'center', 'right'):
            raise DefinitionError('Unsupported column alignment.')
        column.setdefault('default_visible', True)
        column.setdefault('required', column_key in {'select', 'action', 'actions', 'edit_line'})
        column.setdefault('fixed_position', column_key in {'select', 'action', 'actions', 'edit_line'})
        # New text fields have a readable default. Existing components retain
        # their explicit atomic settings for numbers, identifiers and controls.
        column.setdefault('wrap_allowed', column.get('format', 'text') == 'text'
                          and column_key not in {'select', 'action', 'actions', 'edit_line'})
        column.setdefault('sortable', False)
        column.setdefault('format', 'text')
        for name in ('default_visible', 'required', 'fixed_position', 'wrap_allowed', 'sortable'):
            if type(column[name]) is not bool:
                raise DefinitionError(f'{name} must be a boolean.')
        column['position'] = len(columns)
        columns.append(column)
    if not columns:
        raise DefinitionError('No current columns could be read from the table component.')
    value['columns'] = columns
    return value


def compile_registry(app_root=None, *, diagnostics=None):
    """Compile code-owned definitions for startup and release validation."""
    root = Path(app_root or _APP)
    from .preview_context import ContextCompiler
    from .preview_routes import clear_cache
    clear_cache()
    registry, issues = {}, []

    def unavailable(source, key, error):
        issue = {'source': source, 'table_key': key if isinstance(key, str) else '',
                 'reason': str(error)[:300]}
        if issue in issues:
            return
        issues.append(issue)
        _LOG.error('Table definition unavailable: %s [%s]: %s', source, issue['table_key'], issue['reason'])

    contexts = ContextCompiler(root, on_error=unavailable)
    metadata_errors = (ValueError, TypeError, KeyError, AttributeError, ImportError, TemplateError)
    files = sorted(path for path in root.rglob('*') if path.suffix == '.html' or
                   (path.suffix == '.js' and 'static/js' in path.as_posix()))
    for path in files:
        relative = 'app/' + path.relative_to(root).as_posix()
        if '/table_layouts/templates/' in relative:
            continue
        try:
            source = read_source_text(path, root)
        except SourceTextError as error:
            unavailable(relative, '', error)
            continue
        if 'data-layout-key' not in source and 'apex-table-definition' not in source:
            continue
        for start, _, attrs, _, block in _TableBlocks(source).blocks:
            if attrs.get('data-layout-eligible') == 'false' or attrs.get('data-record-source') == 'true':
                continue
            raw_key = attrs.get('data-layout-key')
            if not raw_key:
                continue
            if not attrs.get('data-layout-variants') and ('${' in raw_key or '{{' in raw_key):
                # Shared renderers interpolate their identity; their adjacent
                # JSON definitions own those instances, not this template stub.
                continue
            try:
                variants = json.loads(unescape(attrs['data-layout-variants'])) if attrs.get('data-layout-variants') else [{'key': raw_key}]
                if not isinstance(variants, list) or not variants:
                    raise DefinitionError('Table variants must be a nonempty list.')
            except metadata_errors as error:
                unavailable(relative, raw_key, error)
                continue
            for variant in variants:
                try:
                    if not isinstance(variant, dict):
                        raise DefinitionError('A table variant must be an object.')
                    heading_end = block.find('</thead>')
                    heading_source = block[:heading_end+8] + '</table>' if heading_end >= 0 else block
                    projected = _project_markup(heading_source, {**_source_values(source[:start]), **variant.get('context', {})})
                    columns = _provider(attrs['data-layout-provider']) if attrs.get('data-layout-provider') else _Headers(projected).columns
                    definition = {
                        'key': variant['key'],
                        'module': attrs.get('data-layout-module') or raw_key.split('.')[0].replace('_', ' ').title(),
                        'label': attrs.get('data-layout-label') or attrs.get('aria-label') or variant['key'].rsplit('.', 1)[-1].replace('_', ' ').title(),
                        'permissions': _list(attrs.get('data-layout-permissions')),
                        'admin_only': _bool(attrs.get('data-layout-admin')),
                        'self_service': _bool(attrs.get('data-layout-self-service')),
                        'workspaces': _list(attrs.get('data-layout-workspaces')) or (['life'] if variant['key'].startswith('factory.') else [_DEFAULT_WORKSPACE]),
                        'columns': columns,
                    }
                    for name, attribute in (('module_id', 'data-layout-module-id'), ('submodule_id', 'data-layout-submodule-id'), ('global_fallback', 'data-layout-global-fallback'), ('default_sizing', 'data-layout-defaults')):
                        if attrs.get(attribute):
                            definition[name] = attrs[attribute]
                    if attrs.get('data-layout-access-rules'):
                        definition['access_rules'] = json.loads(unescape(attrs['data-layout-access-rules']))
                    definition.update({key: value for key, value in variant.items() if key not in {'context', 'columns', 'render_context'}})
                    normalized = _normalize(definition, relative)
                    normalized['render_context'] = contexts.describe(path, start, attrs, block, explicit=variant.get('render_context'))
                    normalized['render_context']['variant_context'] = variant.get('context', {})
                    json.dumps(normalized, allow_nan=False)
                    registry[normalized['key']] = normalized
                except metadata_errors as error:
                    unavailable(relative, variant.get('key', raw_key) if isinstance(variant, dict) else raw_key, error)
        for marker in _JS_SCHEMA.finditer(source):
            try:
                definitions, _ = json.JSONDecoder().raw_decode(source[marker.end():])
                if isinstance(definitions, dict):
                    definitions = [definitions]
                if not isinstance(definitions, list):
                    raise DefinitionError('Component definitions must be an object or list.')
            except metadata_errors as error:
                unavailable(relative, '', error)
                continue
            for definition in definitions:
                try:
                    if not isinstance(definition, dict) or type(definition.get('eligible', True)) is not bool:
                        raise DefinitionError('A component definition requires boolean eligibility.')
                    if not definition.get('eligible', True):
                        continue
                    normalized = _normalize(definition, relative)
                    normalized['render_context'] = contexts.javascript(definition.get('render_context'))
                    json.dumps(normalized, allow_nan=False)
                    registry[normalized['key']] = normalized
                except metadata_errors as error:
                    unavailable(relative, definition.get('key', '') if isinstance(definition, dict) else '', error)
    if diagnostics is not None:
        diagnostics.extend(issues)
    revision = hashlib.sha256(json.dumps(registry, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:20]
    for definition in registry.values():
        definition['registry_revision'] = revision
    return registry, revision


class _CurrentRegistry(Mapping):
    def __init__(self):
        self._registry = None
        self._revision = None
        self._issues = []
        self._lock = RLock()

    def _load(self):
        if self._registry is None:
            with self._lock:
                if self._registry is None:
                    issues = []
                    self._registry, self._revision = compile_registry(diagnostics=issues)
                    self._issues = issues
        return self._registry

    def __getitem__(self, key):
        return self._load()[key]

    def __iter__(self):
        return iter(self._load())

    def __len__(self):
        return len(self._load())

    @property
    def revision(self):
        self._load()
        return self._revision

    @property
    def issues(self):
        self._load()
        return tuple(deepcopy(self._issues))

    def refresh(self):
        """Explicit application reload hook; never scan on ordinary requests."""
        with self._lock:
            issues = []
            self._registry, self._revision = compile_registry(diagnostics=issues)
            self._issues = issues
        return self._revision


TABLE_REGISTRY = _CurrentRegistry()
