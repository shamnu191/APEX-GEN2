"""Pure validation of registered presentation keys and display-only values."""
from .registry import TABLE_REGISTRY

class LayoutError(ValueError): pass
class LayoutConflict(LayoutError): pass

class DefinitionUnavailable(LayoutError):
    """One authorized current table definition cannot be safely projected."""


def validate_configuration(table_key, payload):
    table=TABLE_REGISTRY.get(table_key)
    if table is None:
        raise LayoutError('Unknown table identity.')
    if not isinstance(payload,dict) or set(payload)-{'version','columns'}:
        raise LayoutError('Only version and display-column settings are accepted.')
    version=payload.get('version')
    if type(version) is not int or version < 0 or version > 2147483646:
        raise LayoutError('A valid current layout version is required.')
    columns=payload.get('columns')
    if not isinstance(columns,dict) or len(columns)>200:
        raise LayoutError('Invalid column settings.')
    allowed={c['key']:c for c in table['columns']}
    normalized={}
    for key,settings in columns.items():
        if key not in allowed or not isinstance(settings,dict) or set(settings)-{'width','body_alignment','header_alignment'}:
            raise LayoutError('Unsupported column or display property. Column visibility and business values cannot be changed here.')
        width=settings.get('width')
        minimum=int(allowed[key].get('min_width',48))
        if width is not None and (type(width) is not int or width<minimum or width>900):
            raise LayoutError(f"{allowed[key]['label']}: width must be {minimum}–900 pixels.")
        out={'width':width}
        for field in ('body_alignment','header_alignment'):
            value=settings.get(field)
            if value not in (None,'left','center','right'):
                raise LayoutError('Alignment must be Left, Center, Right or Default.')
            out[field]=value
        if any(v is not None for v in out.values()): normalized[key]=out
    return version,normalized
