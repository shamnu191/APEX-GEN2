"""Strict display-only inputs, validated against the user's current column scope."""
from .policy import LayoutError

SCHEMA_VERSION = 2
COLUMN_FIELDS = frozenset({'width', 'body_alignment', 'header_alignment', 'visible', 'position', 'formatting'})
APPEARANCE_FIELDS = frozenset({'borders', 'density', 'wrap_text', 'formatting'})
FORMAT_BORDER_MODES = frozenset({'none', 'all', 'outside', 'inside', 'horizontal', 'vertical', 'top', 'bottom', 'left', 'right'})
FORMAT_COLORS = frozenset({'default', 'surface', 'muted', 'accent', 'info', 'success', 'warning', 'danger'})
FORMAT_NUMBERS = frozenset({'source', 'grouped', 'plain'})
FORMAT_CELL_FIELDS = frozenset({'bold', 'wrap_text', 'background_color', 'text_color', 'borders', 'border_width', 'border_color', 'height'})
FORMAT_TABLE_FIELDS = frozenset({'borders', 'border_width', 'border_color'})


def validated_formatting(value, *, column=False, strict=True):
    """Only typed display choices; never CSS, HTML, selectors or number values.

    Reads ignore obsolete/invalid properties so a compatible application update
    cannot turn a saved preference into an unauthorized style or broken table.
    Writes reject those same properties, rather than guessing user intent.
    """
    if value is None:
        return {}
    scopes = {'header', 'body'} if column else {'table', 'header', 'body'}
    if not isinstance(value, dict):
        if strict:
            raise LayoutError('Table formatting must contain valid display settings.')
        return {}
    if strict and set(value) - scopes:
        raise LayoutError('Unsupported formatting selection.')
    result = {}
    for scope, styles in value.items():
        if scope not in scopes:
            continue
        if not isinstance(styles, dict):
            if strict:
                raise LayoutError('Formatting selections must contain display settings.')
            continue
        allowed = set(FORMAT_TABLE_FIELDS if scope == 'table' else FORMAT_CELL_FIELDS)
        if scope == 'body':
            allowed.add('numeric_format')
        if scope != 'table' and not column:
            allowed.add('alignment')
        if strict and set(styles) - allowed:
            raise LayoutError('Unsupported heading or data formatting setting.')
        normalized = {}
        for name, setting in styles.items():
            if name not in allowed or setting is None:
                continue
            valid = False
            if name in {'bold', 'wrap_text'}:
                valid = type(setting) is bool
            elif name == 'alignment':
                valid = setting in ('left', 'center', 'right')
            elif name == 'borders':
                valid = isinstance(setting, str) and setting in FORMAT_BORDER_MODES
            elif name in {'background_color', 'text_color', 'border_color'}:
                valid = isinstance(setting, str) and setting in FORMAT_COLORS
            elif name == 'border_width':
                valid = type(setting) is int and 1 <= setting <= 4
            elif name == 'height':
                valid = type(setting) is int and 24 <= setting <= 160
            elif name == 'numeric_format':
                valid = isinstance(setting, str) and setting in FORMAT_NUMBERS
            if not valid:
                if strict:
                    raise LayoutError('Choose a supported formatting value; colors and borders use the ERP theme palette.')
                continue
            normalized[name] = setting
        if normalized:
            result[scope] = normalized
    return result


def expected_version(payload, *, reset=False):
    allowed = {'version'} if reset else {'version', 'columns', 'appearance'}
    if not isinstance(payload, dict) or set(payload) - allowed:
        raise LayoutError('Only personal table appearance settings are accepted.')
    version = payload.get('version')
    if type(version) is not int or version < 0 or version > 2147483646:
        raise LayoutError('Reload the current personal layout before saving.')
    return version


def validate_personal_configuration(definition, payload):
    version = expected_version(payload)
    columns = payload.get('columns', {})
    appearance = payload.get('appearance', {})
    if not isinstance(columns, dict) or len(columns) > 200:
        raise LayoutError('Invalid column settings.')
    if not isinstance(appearance, dict) or set(appearance) - APPEARANCE_FIELDS:
        raise LayoutError('Unsupported table appearance property.')
    allowed = {column['key']: column for column in definition['columns']}
    normalized = {}
    explicit_positions = set()
    for key, values in columns.items():
        if key not in allowed or not isinstance(values, dict) or set(values) - COLUMN_FIELDS:
            raise LayoutError('Unknown or unauthorized column or display setting.')
        column = allowed[key]
        width = values.get('width')
        minimum = int(column.get('min_width', 48))
        if width is not None and (type(width) is not int or not minimum <= width <= 900):
            raise LayoutError(f"{column['label']}: width must be {minimum}–900 pixels, or Auto.")
        out = {'width': width}
        for field in ('body_alignment', 'header_alignment'):
            value = values.get(field)
            if value not in (None, 'left', 'center', 'right'):
                raise LayoutError('Alignment must be Left, Center, Right or Default.')
            out[field] = value
        visible = values.get('visible')
        if visible is not None and type(visible) is not bool:
            raise LayoutError('Column visibility must be a checkbox value.')
        if visible is False and column.get('required'):
            raise LayoutError(f"{column['label']} is required for this workflow and cannot be hidden.")
        out['visible'] = visible
        position = values.get('position')
        if position is not None:
            if type(position) is not int or not 0 <= position < len(allowed):
                raise LayoutError('Column order contains an invalid position.')
            if position in explicit_positions:
                raise LayoutError('Each column must have a distinct position.')
            if column.get('fixed_position') and position != column['position']:
                raise LayoutError(f"{column['label']} must remain in its protected position.")
            explicit_positions.add(position)
        out['position'] = position
        if 'formatting' in values:
            formatting = validated_formatting(values['formatting'], column=True)
            out['formatting'] = formatting or None
        if any(value is not None for value in out.values()):
            normalized[key] = out
    # A partial order is accepted only if it remains unambiguous after combining
    # unchanged columns. This prevents a hidden control from drifting accidentally.
    if explicit_positions:
        resulting = [normalized.get(key, {}).get('position') for key in allowed]
        resulting = [value if value is not None else allowed[key]['position']
                     for key, value in zip(allowed, resulting)]
        if len(set(resulting)) != len(resulting):
            raise LayoutError('Submit a complete, non-overlapping column order.')
    if allowed and not any(
        normalized.get(key, {}).get('visible') if normalized.get(key, {}).get('visible') is not None
        else column.get('default_visible', True)
        for key, column in allowed.items()
    ):
        raise LayoutError('Keep at least one column visible in this table.')
    borders = appearance.get('borders')
    density = appearance.get('density')
    wrap_text = appearance.get('wrap_text')
    if borders not in (None, 'none', 'horizontal', 'grid'):
        raise LayoutError('Choose No Borders, Horizontal Lines, Full Grid Borders or Default.')
    if density not in (None, 'compact', 'normal'):
        raise LayoutError('Choose Compact, Normal or Default row spacing.')
    if wrap_text is not None and type(wrap_text) is not bool:
        raise LayoutError('Wrap Text must be On, Off or Default.')
    normalized_appearance = {'borders': borders, 'density': density, 'wrap_text': wrap_text}
    if 'formatting' in appearance:
        formatting = validated_formatting(appearance['formatting'])
        if formatting:
            normalized_appearance['formatting'] = formatting
    return version, normalized, normalized_appearance
