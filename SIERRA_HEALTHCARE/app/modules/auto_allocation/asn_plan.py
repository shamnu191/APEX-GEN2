"""Request-local ASN planning. No models, live demand, bookings or inventory writes."""
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from io import BytesIO
from math import ceil, floor
import re

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


# The PO upload and the screen share Excel's exact whole-quantity range.
MAX_QTY = 10**15 - 1
FULL_REQUIRED = 'Full quantity required at or below Minimum ASN Qty'


@dataclass(frozen=True)
class Demand:
    po: str
    line: str
    name: str
    qty: int
    priority: int
    area: str = ""


@dataclass(frozen=True)
class Stock:
    name: str
    batch: str
    mfg: date
    exp: date
    qty: int


def item_key(name):
    return ' '.join(name.split()).casefold()


def _minimum_asn_qty(form):
    value = str(form.get('minimum_asn_qty', '')).strip()
    if hasattr(form, 'getlist') and len(form.getlist('minimum_asn_qty')) > 1:
        raise ValueError('Enter Minimum ASN Qty only once.')
    if not value:
        return 0
    # Accept plain digits or correctly grouped thousands. Do not silently
    # round decimals, strip signs, or turn malformed input into a blank.
    if not re.fullmatch(r'[0-9]+|[1-9][0-9]{0,2}(?:,[0-9]{3})+', value):
        raise ValueError('Minimum ASN Qty must be a whole number of PCS. Leave blank or enter 0 to disable it.')
    digits = value.replace(',', '').lstrip('0') or '0'
    if len(digits) > len(str(MAX_QTY)):
        raise ValueError(f'Minimum ASN Qty cannot exceed {MAX_QTY:,} PCS.')
    return int(digits)


def settings(form):
    values = []
    for key, label, fallback in (('coverage', 'Minimum PO Coverage', 0),
                                 ('distribution', 'Stock Distribution', 100),
                                 ('shelf', 'Minimum Shelf Life', 0)):
        text = str(form.get(key, '')).strip() or str(fallback)
        if len(text) > 40 or not re.fullmatch(r'(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)', text) or Fraction(text) > 100:
            raise ValueError(f'{label} must be a percentage from 0 to 100.')
        values.append(Fraction(text) / 100)
    if values[1] < values[0]:
        raise ValueError('Stock Distribution must be equal to or greater than Minimum PO Coverage.')
    return (*values, _minimum_asn_qty(form))


class Report:
    def __init__(self):
        self.book = Workbook(write_only=True)
        self.rows = {}
        self.allocations = self._sheet('ASN Allocation',
            ('PO', 'Line', 'Area', 'Item Name', 'Batch', 'MFG', 'EXP', 'Requested Qty',
             'Qty', 'Shelf Life %', 'GL', 'ASN Type', 'Priority'),
            (21, 14, 24, 51, 21, 16, 16, 21, 16, 17, 10, 27, 15))
        self.usage = self._sheet('Inventory Usage',
            ('Item Name', 'Batch', 'MFG', 'EXP', 'Allocated', 'Remaining'),
            (51, 21, 16, 16, 18, 18))

    def _sheet(self, title, headers, widths):
        sheet = self.book.create_sheet(title)
        sheet.freeze_panes = 'A2'
        sheet.sheet_view.showGridLines = False
        for i, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(i)].width = width
        sheet.row_dimensions[1].height = 26
        cells = []
        for label in headers:
            cell = WriteOnlyCell(sheet, value=label)
            cell.font = Font(name='Calibri', color='FFFFFF', bold=True)
            cell.fill = PatternFill('solid', fgColor='086E69')
            cell.alignment = Alignment(vertical='center')
            cells.append(cell)
        sheet.append(cells)
        self.rows[sheet] = (1, get_column_letter(len(headers)))
        return sheet

    def append(self, sheet, *values):
        row, last = self.rows[sheet]
        cells = []
        for value in values:
            cell = WriteOnlyCell(sheet, value=float(value) if isinstance(value, Fraction) else value)
            if isinstance(value, str):
                # Even identifiers beginning with '=' must stay literal in Excel.
                cell.data_type, cell.number_format = 's', '@'
            elif isinstance(value, date):
                cell.number_format = 'DD-MM-YYYY'
            elif isinstance(value, Fraction):
                cell.number_format = '0.00%'
            else:
                cell.number_format = '#,##0'
            cells.append(cell)
        sheet.append(cells)
        self.rows[sheet] = row + 1, last

    def finish(self):
        for sheet, (count, last) in self.rows.items():
            sheet.auto_filter.ref = f'A1:{last}{count}'
        buffer = BytesIO()
        self.book.save(buffer)
        return buffer.getvalue()


def _groups(picks, total):
    # Test all high-shelf-life contributions together, once per PO line.
    high = [p for p in picks if p[2] >= Fraction(66, 100)]
    if len(high) == len(picks):
        return [(False, picks)]
    if sum(p[1] for p in high) >= max(100, (3 * total + 9) // 10):
        return [(True, [p for p in picks if p[2] < Fraction(66, 100)]), (False, high)]
    return [(True, picks)]


def _quotas(units, weights):
    """Hamilton apportionment. Insertion order is upload order for exact ties."""
    total = sum(weights.values())
    if units >= total:
        return weights.copy()
    shares, fractions = {}, {}
    for key, weight in weights.items():
        shares[key], fractions[key] = divmod(units * weight, total)
    left = units - sum(shares.values())
    for key in sorted(fractions, key=fractions.get, reverse=True)[:left]:
        shares[key] += 1
    return shares


def _share(lines, stock, funded, minimum):
    """Freeze balances, apportion twice, then recheck the coverage floor before picking."""
    if not stock:
        return {}
    candidates = {line: line.qty - funded[line] for line in lines
                  if line.qty > funded[line] and (funded[line] or minimum[line] <= stock)}
    while candidates:
        areas = defaultdict(dict)
        for line, qty in candidates.items():
            areas[item_key(line.area)][line] = qty
        budgets = _quotas(stock, {area: sum(rows.values()) for area, rows in areas.items()})
        extras = {}
        for area, rows in areas.items():
            extras.update(_quotas(budgets[area], rows))
        rejected = [line for line, extra in extras.items()
                    if extra and funded[line] + extra < minimum[line]]
        if not rejected:
            return extras
        for line in rejected:
            del candidates[line]
    return {}


def plan(demand, stock, today, options):
    coverage, distribution, cutoff, threshold = options
    sharing = 0 < distribution < 1
    inventory = defaultdict(deque)
    available = defaultdict(int)
    remaining = {s: s.qty for s in stock}
    stock_names = {item_key(s.name) for s in stock}
    by_item = defaultdict(list)
    for line in demand:
        if sharing and not line.area.strip():
            raise ValueError('Enter Area for every positive PO line when sharing excess stock.')
        by_item[item_key(line.name)].append(line)
    notes, life = [], {}
    for s in sorted(stock, key=lambda s: (s.exp, s.mfg, s.batch)):
        key = item_key(s.name)
        life[s] = Fraction((s.exp - today).days, (s.exp - s.mfg).days)
        if key not in by_item:
            notes.append(['Stock', s.batch, s.name, '', '', 'No matching PO item'])
        elif s.qty and life[s] > 0 and life[s] >= cutoff:
            inventory[key].append(s)
            available[key] += s.qty

    picks = defaultdict(dict)
    funded = defaultdict(int)
    # Classify each original line once, before either pass or any GL split.
    # Zero distribution still means no allocation, even on a small line.
    full = {line for line in demand if 0 < line.qty <= threshold} if threshold and distribution else set()
    minimum = {line: line.qty if line in full else ceil(coverage * line.qty) for line in demand}

    def take(line, quantity):
        key = item_key(line.name)
        available[key] -= quantity
        funded[line] += quantity
        while quantity:
            lot = inventory[key][0]
            amount = min(quantity, remaining[lot])
            picks[line][lot] = picks[line].get(lot, 0) + amount
            remaining[lot] -= amount
            quantity -= amount
            if not remaining[lot]:
                inventory[key].popleft()

    ordered = sorted(demand, key=lambda row: row.priority)
    skipped = {}
    eligible_at_turn = {}
    for line in ordered:
        key = item_key(line.name)
        target = line.qty if line in full else floor(distribution * line.qty)
        proposed = min(target, available[key])
        if proposed and proposed >= minimum[line]:
            take(line, proposed)
        elif line in full:
            # No partial pick and no change to the FEFO queue. Later lines
            # may use this balance, so retain the value seen at this turn.
            eligible_at_turn[line] = available[key]
            skipped[line] = FULL_REQUIRED
        elif key not in stock_names:
            skipped[line] = 'No matching stock item'
        elif distribution == 0:
            skipped[line] = 'Stock distribution is 0%'
        elif target == 0 or target < minimum[line]:
            skipped[line] = f'Whole-unit rounding leaves no valid initial quantity (minimum {minimum[line]}, target {target})'
        elif not available[key]:
            skipped[line] = 'No eligible stock remaining'
        else:
            skipped[line] = f'Available {available[key]} is below minimum {minimum[line]}'

    if sharing:
        extras = {}
        for key, lines in by_item.items():
            participants = (line for line in lines if line not in full)
            extras.update(_share(participants, available[key], funded, minimum))
        # Only after all quotas are fixed does priority matter for batch selection.
        for line in ordered:
            if extras.get(line):
                take(line, extras[line])

    report = Report()
    serial = allocated = short = 0
    for line in ordered:
        qty = funded[line]
        allocated += qty
        short += line.qty - qty
        if line in skipped or qty < line.qty:
            reason = skipped.get(line, 'Insufficient eligible stock')
            if line in skipped and qty:
                reason += f'. Area sharing supplied {qty}.'
            note = [line.po, line.line, line.name, line.qty, line.qty - qty, reason]
            if line in eligible_at_turn:
                note.append(eligible_at_turn[line])
            notes.append(note)
        if not qty:
            continue
        rows = [(s, n, life[s]) for s, n in picks[line].items()]
        for gl, group in _groups(rows, qty):
            serial += 1
            label = f"ASN-{serial} {'With' if gl else 'Without'} GL"
            for lot, amount, fraction in group:
                report.append(report.allocations, line.po, line.line, line.area, line.name, lot.batch,
                              lot.mfg, lot.exp, line.qty, amount, fraction, 'Yes' if gl else 'No',
                              label, line.priority)
    for s in stock:
        report.append(report.usage, s.name, s.batch, s.mfg, s.exp, s.qty - remaining[s], remaining[s])
    return report.finish(), dict(groups=serial, allocated=str(allocated), unfilled=str(short),
                                 notes=notes, date=today.isoformat())
