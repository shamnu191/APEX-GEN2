"""Discover template owners from current routes without invoking view functions."""
from __future__ import annotations

import ast
from functools import lru_cache
import inspect
from pathlib import Path

from flask import current_app, has_app_context

from .source_text import read_source_text


_APP = Path(__file__).resolve().parents[2]


def _name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _name(node.value)
        return parent + '.' + node.attr if parent else ''
    return ''


def _strings(node, values):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.Name):
        return values.get(node.id, set())
    if isinstance(node, ast.IfExp):
        return _strings(node.body, values) | _strings(node.orelse, values)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return set().union(*(_strings(child, values) for child in node.elts))
    return set()


def _scoped_nodes(body):
    # Preserve the original depth-first order and lexical-scope boundaries
    # without recursively yielding every descendant through every ancestor.
    pending = list(reversed(body))
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            pending.extend(reversed(list(ast.iter_child_nodes(node))))


def _functions(body, prefix=''):
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = prefix + node.name
            yield name, node
            yield from _functions(node.body, name + '.')
        elif isinstance(node, ast.ClassDef):
            yield from _functions(node.body, prefix + node.name + '.')


def _qualified(name, module, imports):
    first, _, rest = name.partition('.')
    if first in imports:
        return imports[first] + ('.' + rest if rest else '')
    return module + '.' + name


@lru_cache(maxsize=2)
def _catalog(root):
    root = Path(root)
    package = root.parent.name + '.app'
    functions, blueprint_values, blueprint_links, pending = {}, {}, {}, []
    for path in sorted(root.rglob('*.py')):
        relative = path.relative_to(root).with_suffix('')
        parts = list(relative.parts)
        is_package = parts[-1] == '__init__'
        if is_package:
            parts.pop()
        module = '.'.join([package, *parts])
        package_name = module if is_package else module.rpartition('.')[0]
        tree = ast.parse(read_source_text(path, root), filename=str(path))
        imports, values = {}, {}
        for node in tree.body:
            if isinstance(node, ast.ImportFrom):
                base = package_name.split('.')
                if node.level:
                    base = base[:len(base) - node.level + 1]
                    imported = '.'.join([*base, *([node.module] if node.module else [])])
                else:
                    imported = node.module or ''
                for alias in node.names:
                    if alias.name != '*':
                        imports[alias.asname or alias.name] = imported + '.' + alias.name
                        blueprint_links[module + '.' + (alias.asname or alias.name)] = imported + '.' + alias.name
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    imports[alias.asname or alias.name.split('.')[0]] = alias.name if alias.asname else alias.name.split('.')[0]
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if not isinstance(target, ast.Name):
                        continue
                    values[target.id] = _strings(node.value, values)
                    if isinstance(node.value, ast.Call) and _name(node.value.func).split('.')[-1] == 'Blueprint' and node.value.args:
                        names = _strings(node.value.args[0], values)
                        if len(names) == 1:
                            blueprint_values[module + '.' + target.id] = next(iter(names))
        for name, function in _functions(tree.body):
            local = dict(values)
            descendants = list(_scoped_nodes(function.body))
            for node in descendants:
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            local[target.id] = _strings(node.value, local)
            templates, calls = set(), set()
            for node in descendants:
                if not isinstance(node, ast.Call):
                    continue
                call = _qualified(_name(node.func), module, imports)
                if call.endswith('.render_template') and node.args:
                    templates.update(value for value in _strings(node.args[0], local) if value.endswith('.html'))
                else:
                    calls.add(call)
            identity = module + '.' + name
            functions[identity] = {'templates': templates, 'calls': calls}
            for decorator in function.decorator_list:
                if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
                    continue
                if decorator.func.attr not in {'get', 'route'}:
                    continue
                methods = next((kw.value for kw in decorator.keywords if kw.arg == 'methods'), None)
                if methods is not None and 'GET' not in _strings(methods, local):
                    continue
                owner = _qualified(_name(decorator.func.value), module, imports)
                endpoint = next((kw.value for kw in decorator.keywords if kw.arg == 'endpoint'), None)
                names = _strings(endpoint, local) if endpoint is not None else {function.name}
                if len(names) == 1:
                    pending.append((owner, next(iter(names)), identity))
    # Local/imported render helpers are followed structurally. No helper runs.
    changed = True
    while changed:
        changed = False
        for spec in functions.values():
            inherited = set().union(*(functions[call]['templates'] for call in spec['calls'] if call in functions))
            if inherited - spec['templates']:
                spec['templates'].update(inherited)
                changed = True
    def blueprint(identity):
        seen = set()
        while identity not in seen:
            seen.add(identity)
            if identity in blueprint_values:
                return blueprint_values[identity]
            identity = blueprint_links.get(identity)
            if not identity:
                break
        return None
    routes = {}
    for owner, name, identity in pending:
        name_space = blueprint(owner)
        if name_space:
            routes[name_space + '.' + name] = identity
    return functions, routes


def clear_cache():
    """Allow the table registry's explicit source reload to see new routes."""
    _catalog.cache_clear()


def _bindings(functions, static_routes):
    if not has_app_context():
        return static_routes
    app = current_app._get_current_object()
    get_routes = {rule.endpoint for rule in app.url_map.iter_rules() if 'GET' in rule.methods}
    result = {}
    for endpoint, view in app.view_functions.items():
        if endpoint not in get_routes:
            continue
        unwrapped = inspect.unwrap(view)
        identity = getattr(unwrapped, '__module__', '') + '.' + getattr(unwrapped, '__qualname__', getattr(unwrapped, '__name__', '')).replace('.<locals>.', '.')
        if identity not in functions:
            identity = static_routes.get(endpoint, identity)
        result[endpoint] = identity
    return result


def resolve(templates, blueprint=None, endpoint=None):
    """Return a legitimate current endpoint and its source template owner.

    Explicit source-owned endpoints win. Otherwise current registered view
    bindings restrict the AST candidates to this independent application.
    Ambiguous fullscreen/edit variants should supply explicit component metadata.
    """
    names = [name for name in ((templates,) if isinstance(templates, str) else templates or ()) if name]
    functions, static_routes = _catalog(str(_APP))
    bindings = _bindings(functions, static_routes)
    if endpoint and endpoint in bindings:
        return {'blueprint': endpoint.rpartition('.')[0], 'endpoint': endpoint, 'template': names[0] if names else ''}
    candidates = []
    for identity, function in bindings.items():
        owned = functions.get(function, {}).get('templates', set())
        for index, name in enumerate(names):
            if name not in owned:
                continue
            namespace, _, leaf = identity.rpartition('.')
            stem = Path(name).stem
            penalty = any(term in leaf for term in ('full_view', 'export', 'download', 'preview', 'partial'))
            rank = (index, namespace != blueprint if blueprint else False,
                    leaf != stem, penalty, len(identity), identity)
            candidates.append((rank, {'blueprint': namespace, 'endpoint': identity, 'template': name}))
    if candidates:
        return min(candidates, key=lambda pair: pair[0])[1]
    return {'blueprint': blueprint or '', 'endpoint': '', 'template': names[0] if names else ''}


def endpoint_for(template, blueprint=None):
    return resolve((template,), blueprint=blueprint)['endpoint']
