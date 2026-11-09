"""Batched canonical Sales resolution for Operations XLSX; no account creation.

Manual and workbook paths share pair-validation rules. A Supervisor may be the
MedRep on an own business record without a self-reporting SalesProfile edge.
"""
from collections import defaultdict
from itertools import zip_longest
from sqlalchemy import select, func, or_
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import SalesProfile, User
from SIERRA_HEALTHCARE.app.core.upload_contracts import chunks
from .sales_assignment_policy import (MEDREP_ROLES, assignment_supervisor_id,
                                      validate_profile_pair)


def resolve_sales_rows(rows, row_errors, error_type, *, lock=False):
    # Preserve submitted aliases (username/email/name) when preview substitutes a
    # canonical display label. Re-resolving just the label at commit could become
    # ambiguous or select a different person after a rename.
    inputs = [dict(row.get('_sales_inputs') or {
        key: str(row.get(key) or '').strip() for key in ('supervisor', 'med_rep')
    }) for row in rows]
    # Partial updates may retain a counterpart by its canonical User ID. A
    # retained display name is never reinterpreted as an alias, and retained
    # None is an explicit instruction to keep that side unassigned.
    keep_ids = [dict(row.get('_sales_keep_ids') or {}) for row in rows]
    names = sorted({str(value).strip().lower() for pair, keep in zip(inputs, keep_ids)
                    for field, value in pair.items() if value and field not in keep})
    retained_ids = sorted({int(value) for keep in keep_ids for field, value in keep.items()
                           if field in {'supervisor', 'med_rep'} and value is not None})
    profiles, aliases = {}, defaultdict(dict)
    for batch, retained in zip_longest(chunks(names), chunks(retained_ids), fillvalue=()):
        lookup = or_(func.lower(func.btrim(SalesProfile.display_name)).in_(batch),
                     func.lower(func.btrim(User.username)).in_(batch),
                     func.lower(func.btrim(User.email)).in_(batch))
        if retained:
            lookup = or_(lookup, SalesProfile.user_id.in_(retained))
        stmt = (select(SalesProfile, User.username, User.email)
                .join(User, User.id == SalesProfile.user_id)
                .where(SalesProfile.active.is_(True), User.is_active.is_(True), User.access_status == 'ACTIVE',
                       SalesProfile.sales_role.in_(MEDREP_ROLES),
                       lookup))
        if lock:
            stmt = stmt.order_by(SalesProfile.user_id).with_for_update(read=True, of=(SalesProfile, User)).execution_options(populate_existing=True)
        for profile, username, email in db.session.execute(stmt):
            profiles[int(profile.user_id)] = profile
            for name in (profile.display_name, username, email):
                if name:
                    aliases[str(name).strip().lower()][int(profile.user_id)] = profile
    parent_ids = sorted({assignment_supervisor_id(p) for p in profiles.values()
                         if assignment_supervisor_id(p) and assignment_supervisor_id(p) not in profiles})
    parents = {uid: p for uid, p in profiles.items() if p.sales_role == 'SUPERVISOR'}
    for batch in chunks(parent_ids):
        stmt = (select(SalesProfile).join(User, User.id == SalesProfile.user_id)
                .where(SalesProfile.user_id.in_(batch), SalesProfile.sales_role == 'SUPERVISOR',
                       SalesProfile.active.is_(True), User.is_active.is_(True), User.access_status == 'ACTIVE'))
        if lock:
            stmt = stmt.order_by(SalesProfile.user_id).with_for_update(read=True, of=(SalesProfile, User)).execution_options(populate_existing=True)
        for profile in db.session.execute(stmt).scalars():
            parents[int(profile.user_id)] = profile
    for row, raw, keep in zip(rows, inputs, keep_ids):
        def error(field, entered, message):
            row_errors.setdefault(row['excel_row'], []).append(error_type(row['excel_row'], field, entered, message))
        supervisor, medrep = None, None
        supervisor_text = str(raw.get('supervisor') or '').strip()
        medrep_text = str(raw.get('med_rep') or '').strip()
        if 'supervisor' in keep:
            retained = keep['supervisor']
            supervisor = profiles.get(int(retained)) if retained is not None else None
            if retained is not None and (supervisor is None or supervisor.sales_role != 'SUPERVISOR'):
                error('Supervisor', str(retained), 'The existing Supervisor is no longer an active canonical Sales assignment. Include a valid Supervisor to change it.')
                continue
        elif supervisor_text:
            matches = [p for p in aliases.get(supervisor_text.lower(), {}).values() if p.sales_role == 'SUPERVISOR']
            if len(matches) != 1:
                error('Supervisor', supervisor_text, 'Select one existing active Supervisor; this name is unknown or ambiguous. Use the unique username or email.')
                continue
            supervisor = matches[0]
        if 'med_rep' in keep:
            retained = keep['med_rep']
            medrep = profiles.get(int(retained)) if retained is not None else None
            if retained is not None and (medrep is None or medrep.sales_role not in MEDREP_ROLES):
                error('Med Rep', str(retained), 'The existing MedRep is no longer an active canonical Sales assignment. Include a valid MedRep to change it.')
                continue
        elif medrep_text:
            matches = [p for p in aliases.get(medrep_text.lower(), {}).values() if p.sales_role in MEDREP_ROLES]
            # A unique explicitly selected Supervisor is valid canonical context
            # for an otherwise ambiguous name. Never pick an arbitrary first row.
            if len(matches) > 1 and supervisor is not None:
                matches = [p for p in matches if assignment_supervisor_id(p) == int(supervisor.user_id)]
            if len(matches) != 1:
                error('Med Rep', medrep_text, 'Select one existing active MedRep or Supervisor; this name is unknown or ambiguous. Use the unique username or email.')
                continue
            medrep = matches[0]
        if medrep is not None and supervisor is None and 'supervisor' not in keep:
            supervisor = parents.get(assignment_supervisor_id(medrep))
        try:
            sid, rid, sname, rname = validate_profile_pair(supervisor, medrep)
            if lock and 'salesman_user_id' in row and (
                    row.get('salesman_user_id') != rid or row.get('supervisor_user_id') != sid):
                raise ValueError('Sales assignment changed after validation. Validate the workbook again.')
        except ValueError as exc:
            error('Supervisor / Med Rep', medrep_text or supervisor_text, str(exc))
            continue
        row.update(supervisor_user_id=sid, salesman_user_id=rid,
                   supervisor=sname, med_rep=rname, _sales_inputs=raw)
