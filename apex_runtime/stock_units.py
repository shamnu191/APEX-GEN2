"""Local reference catalogue shared with the Life standard unit seed."""
import json
from pathlib import Path
from functools import lru_cache

@lru_cache(maxsize=1)
def catalog():
    path=Path(__file__).resolve().parents[1]/'SIERRA_LIFE/app/data/uom_catalog_0292.json'
    units=json.loads(path.read_text(encoding='utf8'))['units']
    rows={}
    aliases={}
    for u in sorted(units,key=lambda u:u['priority']):
        code=u['code']
        values=[v for v in [code,u['name'],u['symbol'],u['display_label'],*u['aliases']] if v]
        values=[v['value'] if isinstance(v,dict) else v for v in values]
        rows[code]=(u['display_label'],' '.join(values).casefold())
        for v in [code,u['name'],u['display_label'],*u['aliases']]:
            if not v:
                continue
            sensitive=isinstance(v,dict) and v.get('case_sensitive')
            raw=v['value'] if isinstance(v,dict) else v
            aliases.setdefault(('symbol',raw) if sensitive else raw.casefold(),set()).add(code)
        if u['symbol']:
            aliases.setdefault(('symbol',u['symbol']),set()).add(code)
        aliases.setdefault((u['name']+' ['+code+']').casefold(),set()).add(code)
        aliases.setdefault((u['display_label']+' ['+code+']').casefold(),set()).add(code)
    return rows,aliases

def resolve(value):
    rows,aliases=catalog()
    token=str(value or '').strip()
    if not token:
        return ''
    if token in ('ML','ml','mL'):
        return 'MLT'
    if token in rows:
        return token
    hits=aliases.get(token.casefold(),set()) | aliases.get(('symbol',token),set())
    if len(hits)!=1:
        raise ValueError('Unknown or ambiguous Stock UOM. Select a catalogue code.')
    return next(iter(hits))

def label(code):
    return catalog()[0].get(code,(code or 'Choose unit',))[0]
