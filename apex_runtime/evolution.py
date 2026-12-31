"""Automatic expansion policy shared by packaging, PRE_DEPLOY and old web workers.

Only the immutable first upgrade needs a bespoke review. Later expansions use
ordinary literal Alembic operations. A session flag cannot reclassify DDL.
"""
import ast
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import re

from .release import COMPATIBILITY_ONLY

BASE = {'healthcare': '20261217_0337_adjust', 'life': 'life_0049_adjust'}
INVENTORY = {'healthcare': '20261217_0344_inventory', 'life': 'life_0050_remarks'}
NOTES = '20261217_0345_notes'
KNOWN = {'healthcare': (BASE['healthcare'], INVENTORY['healthcare'], NOTES),
         'life': (BASE['life'], INVENTORY['life'])}
REVIEWED = {
    INVENTORY['healthcare']: 'e2bcdddda655194b7565ad073d9ca57164653273f87fc32418c0ae3cc39fa909',
    INVENTORY['life']: '5afc963474b9761dbde8bae88413736c6efbbbb1dcc781c970fa5501e373b035',
    NOTES: '556dbba2c7ad08c61389d3b1c5a3d49d4bada48ac21b4bf13efde0c287f2f9a1',
}
TABLES = {INVENTORY['healthcare']: ('celiac_hospitals','celiac_request_po_lines',
                                    'damage_sample_requests','damage_sample_lines'),
          NOTES: ('celiac_notes','celiac_note_invoices','celiac_note_lines',
                  'celiac_note_events','celiac_note_quantities')}
COLUMNS = {INVENTORY['healthcare']: (('stock_adjustment_requests','remarks'),
                                     ('delivery_requests','celiac_hospital_id'),
                                     ('delivery_requests','celiac_internal_po')),
           INVENTORY['life']: (('stock_adjustment_requests','remarks'),),
           NOTES: (('delivery_requests','celiac_note_id'),)}
_ID = re.compile(r'[a-z_][a-z0-9_]{0,62}\Z')
_RESERVED = {'alembic_version','alembic_version_life','apex_database_identity','intercompany_peers'}
_TYPES = {'BigInteger','Integer','SmallInteger','Boolean','String','Text','DateTime','Date',
          'Time','Float','Numeric','LargeBinary','Uuid','UUID','JSON','Unicode','UnicodeText',
          'BIGINT','INTEGER','VARCHAR','TEXT','BOOLEAN','TIMESTAMP','NUMERIC','DECIMAL'}
_TABLE_PARTS = {'Column','ForeignKey','PrimaryKeyConstraint','UniqueConstraint','Identity'}
_RAW_ADD = re.compile(
    r'\s*ALTER\s+TABLE\s+(?:public\.)?([a-z_][a-z0-9_]*)\s+ADD\s+(?:COLUMN\s+)?'
    r'([a-z_][a-z0-9_]*)\s+(?:BIGINT|INT(?:EGER)?|SMALLINT|TEXT|UUID|BOOLEAN|DATE|'
    r'JSONB?|TIMESTAMPTZ|TIMESTAMP(?: WITH(?:OUT)? TIME ZONE)?|BYTEA|VARCHAR(?:\(\d+\))?|'
    r'NUMERIC(?:\(\d+(?:,\s*\d+)?\))?)(?:\s+NULL)?\s*;?\s*\Z', re.I | re.ASCII)


def _require(condition):
    if not condition:
        raise ValueError('Migration outside the online expansion policy. Use a separately reviewed transition.')


def _name(value):
    _require(isinstance(value, str) and _ID.fullmatch(value) and value not in _RESERVED)
    return value


def _literal(node):
    return ast.literal_eval(node)


def _call(node, module):
    _require(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
             and isinstance(node.func.value, ast.Name) and node.func.value.id == module)
    return node.func.attr


def _part(node, new_table=False):
    if isinstance(node, ast.Attribute):
        _require(isinstance(node.value, ast.Name) and node.value.id == 'sa' and node.attr in _TYPES)
    elif isinstance(node, ast.Call):
        kind = _call(node, 'sa')
        _require(kind in _TYPES or kind in (_TABLE_PARTS if new_table else {'Column'}))
        for arg in node.args:
            _part(arg, new_table)
        for kw in node.keywords:
            _require(kw.arg in {'nullable','primary_key','autoincrement','timezone','precision',
                                'scale','length','name','as_uuid','always','start','increment'})
            _literal(kw.value)
    else:
        _literal(node)


# This specific audited history transition preserves old reads and writes.
# Its entire source is pinned. Ordinary future additive migrations still
# use the literal policy and need no entry here or rollout configuration.
UNIT_REVIEW = '20261222_0362_units'
_UNIT_SOURCE = '125ff0c8615840e3ba9dee91492ed8ff7b634effcb23525e3c10290d9ddc7ca2'
_UNIT_GUARD_BODY = '39e252980e5eee6e2f24e6a7bf9852fb6d269d27ac2dca33c1ae7dde3c18427e'
GL_DELETE = '20261223_0367_gl_delete'
_GL_DELETE_SOURCE = 'b7ad4df8851d4a1e8ed4d629b6212c04136a6e3851eca976e18f9c763aada667'
GL_HISTORY = '20261219_0347_gl_archive'
_GL_SOURCE = '35c92f627d7fff9b5c7349f98b31ec3e2dff4df84a77d49e3828a61071ae500a'


# Reviewed expansion of one named CHECK. The ordinary additive policy is
# unchanged. Pin both the owning history and the exact SQL for this step.
ASN_REOPEN = ('20261230_0392_reopen', 'ecaaf89cf328f4c6d66041e4c74e48c0c547045caffb5ea662772157b967c4b0')
ADJUST_ZERO = {
    'healthcare': ('20261227_0382_adjust_zero', '811ceb1fc28cc81d703c37c5d8710364b08659b88f9ef0a27f2459586a630e8b'),
    'life': ('life_0055_adjust_zero', 'a5a84a7c7d833d4995b07c574acddef5dd400fbbb47e9f8bbbec9d16f7d77c8a'),
}


def _declarations(module, *, reviewed_sql=False, widen_check=False):
    """Return precise new tables/columns or stop before touching either database.

    Restrict the executable upgrade to inspectable, additive operations. No
    arbitrary SQL, table rewrites, existing-table indexes, NOT NULL additions,
    unbounded backfills or autocommit blocks on the ordinary rollout path.
    """
    tables, columns, indexes = set(), set(), set()
    upgrade = None
    for node in module.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        if isinstance(node, ast.Import):
            _require(all(i.name == 'sqlalchemy' and i.asname == 'sa' for i in node.names))
        elif isinstance(node, ast.ImportFrom):
            _require(node.level == 0 and node.module == 'alembic'
                     and all(i.name == 'op' and not i.asname for i in node.names))
        elif isinstance(node, (ast.Assign,ast.AnnAssign)):
            keys = node.targets if isinstance(node,ast.Assign) else [node.target]
            _require(all(isinstance(k,ast.Name) and k.id in
                         {'revision','down_revision','branch_labels','depends_on'} for k in keys))
            if isinstance(node,ast.AnnAssign):
                _require(not any(isinstance(t,ast.Call) for t in ast.walk(node.annotation)))
            _literal(node.value)
        elif isinstance(node, ast.FunctionDef):
            _require(node.name in {'upgrade','downgrade'} and not node.decorator_list
                     and not node.args.args and not node.args.kwonlyargs and not node.args.posonlyargs
                     and not node.args.vararg and not node.args.kwarg and
                     (not node.returns or isinstance(node.returns,ast.Constant)))
            if node.name == 'upgrade':
                _require(upgrade is None)
                upgrade = node
        else:
            _require(False)
    _require(upgrade is not None)
    for stmt in upgrade.body:
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
            continue
        _require(isinstance(stmt,ast.Expr))
        op = stmt.value
        kind = _call(op,'op')
        args = op.args
        _require(all(kw.arg == 'schema' and _literal(kw.value) in (None,'public')
                     or (kind == 'create_index' and kw.arg == 'unique' and type(_literal(kw.value)) is bool)
                     for kw in op.keywords))
        if kind == 'add_column':
            _require(len(args)==2 and _call(args[1],'sa') == 'Column')
            table, col = _name(_literal(args[0])), args[1]
            _part(col)
            _require(len(col.args)==2 and all(kw.arg=='nullable' and _literal(kw.value) is True
                                             for kw in col.keywords))
            _require(isinstance(col.args[1],(ast.Call,ast.Attribute)))
            if isinstance(col.args[1],ast.Call):
                _require(_call(col.args[1],'sa') in _TYPES)
            name = _name(_literal(col.args[0]))
        elif kind == 'execute':
            _require(len(args)==1 and not op.keywords)
            if reviewed_sql:
                # Only audited, fingerprinted extensions may contain procedural SQL.
                continue
            found = _RAW_ADD.fullmatch(_literal(args[0]))
            _require(found)
            table, name = map(_name, (v.lower() for v in found.groups()))
        elif kind == 'create_table':
            _require(len(args)>=2)
            table = _name(_literal(args[0]))
            _require(table not in tables)
            tables.add(table)
            for arg in args[1:]:
                _require(_call(arg,'sa') in {'Column','PrimaryKeyConstraint','UniqueConstraint'})
                _part(arg, True)
                if _call(arg,'sa') == 'Column':
                    columns.add((table,_name(_literal(arg.args[0]))))
            _require((table,'id') in columns)
            continue
        elif kind == 'create_index':
            _require(len(args)==3 and _literal(args[1]) in tables)
            indexes.add(_name(_literal(args[0])))
            _require(all(_name(n) for n in _literal(args[2])))
            continue
        else:
            _require(False)
        _require((table,name) not in columns)
        columns.add((table,name))
    _require(tables or columns or (widen_check and reviewed_sql))
    return (frozenset(tables),frozenset(columns),frozenset(indexes))


@lru_cache(maxsize=8)
def lineage(workspace, directory):
    """Walk real parent edges. A sorted version label is never authority."""
    from .migration_integrity import records_for
    records = records_for(directory)
    parents = {p for r in records.values() for p in r['parents']}
    heads = set(records) - parents
    _require(len(heads) == 1)
    cursor = heads.pop()
    backwards = []
    while cursor != BASE[workspace]:
        _require(cursor in records and cursor not in backwards)
        record = records[cursor]
        _require(len(record['parents'])==1 and not record['depends'])
        backwards.append(cursor)
        cursor = record['parents'][0]
    chain = (cursor,*reversed(backwards))
    expected = KNOWN[workspace]
    if COMPATIBILITY_ONLY:
        _require(chain == expected[:1])
    else:
        _require(chain[:len(expected)] == expected)
    changes = {}
    fingerprints = {}
    for revision in chain[1:]:
        path = Path(directory)/'versions'/records[revision]['file']
        raw = path.read_bytes()
        fingerprint = sha256(raw).hexdigest()
        if revision in REVIEWED:
            _require(fingerprint == REVIEWED[revision])
            changes[revision] = (frozenset(TABLES.get(revision,())),frozenset(COLUMNS[revision]),frozenset())
        else:
            _require(re.fullmatch('[A-Za-z0-9_]{1,32}',revision))
            reviewed_sql = {'20261231_0398_flavours': '0193418e95b12338e3856860665a6cbfdc075d24095f30947b85a1f59942765d', '20261226_0378_checks': 'f8c37c7236dc8e582199bda6a3fb6a2f99417ce55d0e48c7dde13738d4a8b81a', '20261225_0374_warehouse': 'a7f8aa9bb96f2c6f46accff183b0f7711657d71a5da8e8373a094b63405e8ca7', '20261224_0373_evidence': '8869bdc09ceb39aee3885dd21b0ebbc5caa271aa98162c29b6f5a6a07ac4343e', GL_DELETE: _GL_DELETE_SOURCE, GL_HISTORY: _GL_SOURCE, UNIT_REVIEW: _UNIT_SOURCE}.get(revision)
            if revision == ASN_REOPEN[0]:
                _require(workspace == 'healthcare' and fingerprint == ASN_REOPEN[1])
                reviewed_sql = ASN_REOPEN[1]
            elif revision == ADJUST_ZERO[workspace][0]:
                reviewed_sql = ADJUST_ZERO[workspace][1]
                _require(fingerprint == reviewed_sql)
            elif reviewed_sql:
                _require(workspace == 'healthcare' and fingerprint == reviewed_sql)
            changes[revision] = _declarations(ast.parse(raw), reviewed_sql=bool(reviewed_sql),
                widen_check=(revision, fingerprint) in (ADJUST_ZERO[workspace], ASN_REOPEN))
            fingerprints[revision] = fingerprint
    return chain,changes,fingerprints


@lru_cache(maxsize=2)
def plan(workspace):
    from .database import migration_directory
    return lineage(workspace, migration_directory(workspace))


def additions(workspace, pending):
    _, changes, _ = plan(workspace)
    tables, columns, indexes = set(), set(), set()
    for revision in pending:
        t,c,i = changes[revision]
        tables.update(t)
        columns.update(c)
        indexes.update(i)
    return tables, columns, indexes


def check_plan(workspace, revision, pending, source_head, forward=False):
    chain = plan(workspace)[0]
    if source_head != chain[-1]:
        return False
    if forward:
        return not pending and revision not in chain
    return revision in chain and list(chain[chain.index(revision)+1:]) == pending

