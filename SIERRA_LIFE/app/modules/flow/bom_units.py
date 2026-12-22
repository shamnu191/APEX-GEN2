"""Human labels for the BOM workbook only. Stock conversions stay in uom_conversion."""
from collections import Counter, defaultdict
from unicodedata import normalize

from sqlalchemy import select

from ...extensions import db
from ..items.models import MeasurementUnit, MeasurementUnitAlias


_FAMILIAR = {'H87': 'PCS', 'KGM': 'kg', 'GRM': 'grams', 'MGM': 'mg', 'LTR': 'L', 'MLT': 'mL'}
_SYMBOLS = {'KGM': ('kg',), 'GRM': ('g',), 'MGM': ('mg',), 'LTR': ('L', 'l'), 'MLT': ('mL', 'ml')}
_WORDS = {'H87': ('pcs', 'pc', 'piece', 'pieces'), 'GRM': ('gram', 'grams', 'gramme', 'grammes'),
          'KGM': ('kilogram', 'kilograms', 'kilo', 'kilos'), 'MGM': ('milligram', 'milligrams'),
          'LTR': ('litre', 'litres', 'liter', 'liters'),
          'MLT': ('millilitre', 'millilitres', 'milliliter', 'milliliters')}


def clean(value):
    return ' '.join(normalize('NFC', str(value or '')).split())


class UnitList:
    def __init__(self):
        units = list(db.session.scalars(select(MeasurementUnit).order_by(
            MeasurementUnit.priority, MeasurementUnit.name, MeasurementUnit.id)))
        self.labels, self.live = {}, {}
        self.technical = {u.code for u in units}
        self.exact, self.words = defaultdict(set), defaultdict(set)
        self.canonical = {}
        active = {u.id: u for u in units if u.is_active}
        names = Counter(clean(u.name).casefold() for u in units)
        for u in units:
            name, symbol = clean(u.name), clean(u.symbol)
            common = u.kind == 'STANDARD' and u.code in _FAMILIAR
            label = _FAMILIAR[u.code] if common else name
            if not common and (names[name.casefold()] > 1 or name in _FAMILIAR.values()):
                extra = symbol if symbol and symbol != u.code else ('custom unit' if u.kind == 'CUSTOM' else '')
                if extra:
                    label = f'{name} ({extra})'
            self.labels[u.id] = label
            if not u.is_active:
                continue
            self.live[u.id] = label
            self.exact[label].add(u.id)
            if common:
                for word in _WORDS[u.code]:
                    self.words[word].add(u.id)
                for sym in _SYMBOLS.get(u.code, ()):
                    self.exact[sym].add(u.id)
            else:
                if name:
                    self.words[name.casefold()].add(u.id)
                if symbol and symbol != u.code:
                    self.exact[symbol].add(u.id)
        for uid, alias, sensitive in db.session.execute(select(
                MeasurementUnitAlias.uom_id, MeasurementUnitAlias.value, MeasurementUnitAlias.case_sensitive)):
            u = active.get(uid)
            value = clean(alias)
            if not u or value == u.code or not value or (u.kind == 'STANDARD' and u.code in _FAMILIAR):
                continue
            if sensitive or len(value) <= 3 or value == u.symbol:
                self.exact[value].add(uid)
            else:
                self.words[value.casefold()].add(uid)
        totals = Counter(self.live.values())
        for uid, label in self.live.items():
            if totals[label] == 1:
                self.canonical[label] = uid

    def resolve(self, value):
        value = clean(value)
        if value in self.canonical:
            return self.canonical[value]
        matches = self.exact.get(value) or self.words.get(value.casefold())
        if not matches:
            raise ValueError('Unknown or inactive unit. Choose a readable unit from the list.')
        if len(matches) != 1:
            raise ValueError('Ambiguous unit. Select its full name from the list.')
        return next(iter(matches))

