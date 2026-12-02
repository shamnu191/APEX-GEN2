"""Read the active screen's CSS dependencies without rendering business data.

Only stylesheet links, template inheritance and includes reach the isolated
Jinja environment.  The application's context processors, helpers, records and
macros are never executed.  Route conditions remain authoritative; a local
component guarded by unavailable record data contributes its own dependencies.
"""
from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

from flask import current_app
from jinja2 import BaseLoader, Environment, TemplateNotFound, nodes
from jinja2.visitor import NodeTransformer

from .source_text import SourceTextError, source_name


_UNKNOWN = object()
_LINK = re.compile(r"<link\b[^>]*\brel\s*=\s*['\"]stylesheet['\"][^>]*>", re.I)
_TOKEN = re.compile(r"__APEX_ASSET_(\d+)__")


def _value(node, context):
    """Evaluate only literals and comparisons against presentation metadata."""
    if isinstance(node, nodes.Const):
        return node.value
    if isinstance(node, nodes.Name):
        return context.get(node.name, _UNKNOWN)
    if isinstance(node, (nodes.List, nodes.Tuple)):
        values = [_value(child, context) for child in node.items]
        return values if all(value is not _UNKNOWN for value in values) else _UNKNOWN
    if isinstance(node, nodes.Getattr):
        parent = _value(node.node, context)
        return parent.get(node.attr, _UNKNOWN) if isinstance(parent, dict) else _UNKNOWN
    if isinstance(node, nodes.Getitem):
        parent, key = _value(node.node, context), _value(node.arg, context)
        if isinstance(parent, dict) and key is not _UNKNOWN:
            return parent.get(key, _UNKNOWN)
        return _UNKNOWN
    if isinstance(node, nodes.Filter) and node.name in ('default', 'd'):
        # Missing record data is unknown, rather than a false route condition.
        return _value(node.node, context)
    if isinstance(node, nodes.Test) and node.name in ('defined', 'undefined'):
        value = _value(node.node, context)
        return _UNKNOWN if value is _UNKNOWN else node.name == 'defined'
    if isinstance(node, nodes.Not):
        value = _value(node.node, context)
        return _UNKNOWN if value is _UNKNOWN else not value
    if isinstance(node, (nodes.And, nodes.Or)):
        left, right = _value(node.left, context), _value(node.right, context)
        known = [value for value in (left, right) if value is not _UNKNOWN]
        if isinstance(node, nodes.And) and any(not value for value in known):
            return False
        if isinstance(node, nodes.Or) and any(bool(value) for value in known):
            return True
        if len(known) == 2:
            return bool(left and right) if isinstance(node, nodes.And) else bool(left or right)
        return _UNKNOWN
    if isinstance(node, nodes.Compare):
        left = _value(node.expr, context)
        for operand in node.ops:
            right = _value(operand.expr, context)
            if left is _UNKNOWN or right is _UNKNOWN:
                return _UNKNOWN
            try:
                checks = {'eq': lambda: left == right, 'ne': lambda: left != right,
                          'in': lambda: left in right, 'notin': lambda: left not in right,
                          'gt': lambda: left > right, 'gteq': lambda: left >= right,
                          'lt': lambda: left < right, 'lteq': lambda: left <= right}
                if operand.op not in checks:
                    return _UNKNOWN
                if not checks[operand.op]():
                    return False
            except (TypeError, ValueError):
                return _UNKNOWN
            left = right
        return True
    if isinstance(node, nodes.CondExpr):
        condition = _value(node.test, context)
        if condition is not _UNKNOWN:
            return _value(node.expr1 if condition else node.expr2, context)
        return _UNKNOWN
    if isinstance(node, nodes.Call) and isinstance(node.node, nodes.Getattr) and node.node.attr == 'get':
        mapping = _value(node.node.node, context)
        args = [_value(arg, context) for arg in node.args]
        if isinstance(mapping, dict) and 1 <= len(args) <= 2 and all(arg is not _UNKNOWN for arg in args):
            return mapping.get(*args)
    return _UNKNOWN


class _StylesOnly(NodeTransformer):
    def __init__(self, context):
        self.context = dict(context)

    def _body(self, body):
        result = []
        for node in body:
            value = self.visit(node)
            if value is not None:
                result.extend(value if isinstance(value, list) else [value])
        return result

    def visit_Template(self, node, *args, **kwargs):
        node.body = self._body(node.body)
        return node

    def visit_Block(self, node, *args, **kwargs):
        node.body = _StylesOnly(self.context)._body(node.body)
        return node

    def visit_Output(self, node, *args, **kwargs):
        markup = ''.join(child.data if isinstance(child, nodes.TemplateData) else f'__APEX_ASSET_{index}__'
                         for index, child in enumerate(node.nodes))
        found = []
        for match in _LINK.finditer(markup):
            for token in _TOKEN.finditer(match.group()):
                expression = node.nodes[int(token.group(1))]
                if not (isinstance(expression, nodes.Call) and isinstance(expression.node, nodes.Name)
                        and expression.node.name == 'url_for' and expression.args
                        and _value(expression.args[0], self.context) == 'static'):
                    continue
                filename = next((_value(arg.value, self.context) for arg in expression.kwargs if arg.key == 'filename'), None)
                if isinstance(filename, str) and filename.endswith('.css') and not filename.startswith('/') and '..' not in PurePosixPath(filename).parts:
                    found.append((match.start() + token.start(), nodes.TemplateData(filename + '\n')))
        for token in _TOKEN.finditer(markup):
            expression = node.nodes[int(token.group(1))]
            if isinstance(expression, nodes.Call) and isinstance(expression.node, nodes.Name) and expression.node.name == 'super':
                found.append((token.start(), expression))
        if found:
            return nodes.Output([value for _, value in sorted(found, key=lambda item: item[0])]).set_lineno(node.lineno)
        return None

    def visit_If(self, node, *args, **kwargs):
        result = []
        for branch in [node, *node.elif_]:
            condition = _value(branch.test, self.context)
            if condition is _UNKNOWN or condition:
                result.extend(_StylesOnly(self.context)._body(branch.body))
            if condition is not _UNKNOWN and condition:
                return result
        return result + _StylesOnly(self.context)._body(node.else_)

    def visit_For(self, node, *args, **kwargs):
        # Each component's stylesheet is needed once regardless of row count.
        return _StylesOnly(self.context)._body(node.body) + _StylesOnly(self.context)._body(node.else_)

    def visit_With(self, node, *args, **kwargs):
        local = dict(self.context)
        for target, expression in zip(node.targets, node.values):
            if isinstance(target, nodes.Name):
                local[target.name] = _value(expression, self.context)
        return _StylesOnly(local)._body(node.body)

    def visit_Assign(self, node, *args, **kwargs):
        if isinstance(node.target, nodes.Name):
            self.context[node.target.name] = _value(node.node, self.context)
        return None

    def visit_Extends(self, node, *args, **kwargs):
        template = _value(node.template, self.context)
        if isinstance(template, str):
            node.template = nodes.Const(template)
            return node
        return None

    def visit_Include(self, node, *args, **kwargs):
        template = _value(node.template, self.context)
        if isinstance(template, (str, list, tuple)):
            node.template = nodes.Const(template)
            # A source fragment may reference a component absent from this
            # independent workspace; it has no stylesheet dependency here.
            node.ignore_missing = True
            return node
        return None

    def generic_visit(self, node, *args, **kwargs):
        # Never execute business helpers, imported macros or arbitrary output.
        return None


class _AssetLoader(BaseLoader):
    """Retain Flask's explicit UTF-8 loader and tolerate a leading UTF-8 BOM."""
    def __init__(self, app):
        self.app = app

    def get_source(self, environment, template):
        try:
            source, filename, uptodate = self.app.jinja_env.loader.get_source(environment, template)
        except UnicodeDecodeError as error:
            # Match Flask's application/blueprint search order to identify the
            # unreadable file without revealing absolute installation paths.
            loaders = [self.app.jinja_loader, *(blueprint.jinja_loader for blueprint in self.app.iter_blueprints())]
            paths = (Path(directory) / template for loader in loaders
                     for directory in getattr(loader, 'searchpath', ()))
            path = next((path for path in paths if path.is_file()), None)
            name = source_name(path, self.app.root_path) if path else 'templates/' + template
            raise SourceTextError(name, f'Expected UTF-8 text (optional BOM); decoding failed at byte {error.start}.') from error
        return source.removeprefix('\ufeff'), filename, uptodate


class _AssetEnvironment(Environment):
    def __init__(self, app, context):
        super().__init__(loader=_AssetLoader(app), autoescape=False)
        self.app = app
        self.context = context
        self.loaded = set()

    def _parse(self, source, name, filename):
        if name:
            self.loaded.add(name)
        tree = self.app.jinja_env.parse(source, name=name, filename=filename)
        return _StylesOnly(self.context).visit(tree)


def _template_name(value, app):
    if not isinstance(value, str):
        return None
    value = value.replace('\\', '/')
    if value.startswith('/'):
        try:
            value = Path(value).resolve().relative_to(Path(app.root_path).resolve()).as_posix()
        except ValueError:
            return None
    if '/templates/' in value:
        value = value.split('/templates/', 1)[1]
    elif value.startswith('templates/'):
        value = value[len('templates/'):]
    if not value or '..' in PurePosixPath(value).parts:
        return None
    return value


def stylesheets(blueprint, endpoint, templates=()):
    """Return current static CSS filenames in the operational cascade order.

    Supply the owning page and any separately injected source fragments.  Both
    Jinja names and repository-relative ``.../templates/...`` paths are accepted.
    Duplicate stylesheet links are retained because their last position can
    change the cascade.  No records, session preferences or source URLs are read.
    """
    from ...core.layout_sections import EXTRA
    from ...core.queue_sort import QUEUES
    from ...core.side_cards import CATALOG

    app = current_app._get_current_object()
    endpoint = str(endpoint or '')
    context = {'request': {'blueprint': str(blueprint or ''), 'endpoint': endpoint,
                           'method': 'GET', 'headers': {}},
               'current_user': {'is_authenticated': True},
               'workspace_key': 'life' if app.import_name.startswith('SIERRA_LIFE') else 'healthcare',
               'full_view': endpoint.endswith('.full_view'),
               'queue_sort_config': endpoint in QUEUES,
               'module_section_configuration': endpoint in set(CATALOG) | EXTRA}
    environment = _AssetEnvironment(app, context)
    names, owner = [], None
    for supplied in ((templates,) if isinstance(templates, str) else templates or ()):
        name = _template_name(supplied, app)
        if not name or name in names:
            continue
        try:
            source, filename, _ = environment.loader.get_source(environment, name)
        except TemplateNotFound:
            continue
        names.append(name)
        if owner is None and list(app.jinja_env.parse(source, name=name, filename=filename).find_all(nodes.Extends)):
            owner = name
    owner = owner or 'layouts/base.html'
    rendered = environment.get_template(owner).render()
    fragments = [name for name in names if name not in environment.loaded]
    if fragments:
        # Injected fragments live in content, before the base's trailing CSS.
        source = '{% extends ' + repr(owner) + ' %}{% block content %}{{ super() }}'
        source += ''.join('{% include ' + repr(name) + ' %}' for name in fragments)
        rendered = environment.from_string(source + '{% endblock %}').render()
    root = Path(app.static_folder).resolve()
    return [name for name in rendered.splitlines() if (root / name).is_file()]
