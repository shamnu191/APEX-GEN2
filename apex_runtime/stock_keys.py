"""Healthcare eligibility key. This is a search value, never a record identity."""
import re

# Python str.split whitespace, including non-breaking and ideographic spaces.
SPACE = '[\t\n\v\f\r\x1c-\x20\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+'
NAME_SQL = "replace(replace(lower(btrim(regexp_replace({field}, '" + SPACE + "', ' ', 'g'))), 'ß', 'ss'), 'ς', 'σ')"


def item_key(name):
    return ' '.join((name or '').split()).lower().replace('ß','ss').replace('ς','σ')

