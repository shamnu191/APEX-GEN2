"""Fail-closed financial archival evidence check for a destructive business reset.

A verified backup is mandatory separately. This validates an independently
approved private archive/retention evidence *artifact* and its checksum, not
local legal requirements: the signer must actually review applicable laws.
No endpoint can create this evidence; it is provisioned outside the web app.
"""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from datetime import datetime, timezone, timedelta

from flask import current_app

REQUIRED_FIELDS = ('approval_reference','archive_reference','archive_sha256','archive_path',
                   'authorized_reviewer','reviewed_at','legal_retention_reviewed')


def _secure_file(value):
    path = Path(str(value or ''))
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise ValueError('A private absolute regular file is required.')
    for p in path.parents:
        if p.is_symlink():
            raise ValueError('Symlinked archive storage is not permitted.')
    resolved = path.resolve()
    from .backup import APP_ROOT
    if resolved == APP_ROOT or APP_ROOT in resolved.parents:
        raise ValueError('Financial retention evidence must be outside the web application directory.')
    info = resolved.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('Financial archive evidence is not an independent regular file.')
    if os.name != 'nt' and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077):
        raise ValueError('Archive evidence must have private owner-only permissions.')
    return resolved


def verify_retention_evidence(database_instance_id, *, required):
    """Return a safe summary for audit/digest; no path or underlying data escapes."""
    if not required:
        return {'required': False, 'verified_artifact': False, 'authorization_reference': None}
    from .constants import SCOPE_VERSION
    configured = current_app.config.get('HEALTHCARE_FINANCIAL_RETENTION_MANIFEST') or os.environ.get('HEALTHCARE_FINANCIAL_RETENTION_MANIFEST')
    try:
        manifest_path = _secure_file(configured)
        if manifest_path.stat().st_size > 32768:
            raise ValueError('Archive evidence manifest is too large.')
        with manifest_path.open('r', encoding='utf-8') as stream:
            doc = json.load(stream)
        if not isinstance(doc, dict) or any(key not in doc for key in REQUIRED_FIELDS):
            raise ValueError('Financial retention evidence is incomplete.')
        if (doc.get('workspace') != 'healthcare' or str(doc.get('database_instance_id')) != str(database_instance_id)
                or doc.get('scope_version') != SCOPE_VERSION or doc['legal_retention_reviewed'] is not True):
            raise ValueError('Archive retention review does not cover this database or scope.')
        for key in ('approval_reference','archive_reference','authorized_reviewer'):
            if not isinstance(doc.get(key), str) or not 8 <= len(doc[key].strip()) <= 200:
                raise ValueError('Financial retention approval fields are invalid.')
        moment = datetime.fromisoformat(doc['reviewed_at'])
        if moment.tzinfo is None:
            raise ValueError('Retention review date requires a timezone.')
        now = datetime.now(timezone.utc)
        if not now - timedelta(days=30) <= moment.astimezone(timezone.utc) <= now + timedelta(minutes=2):
            raise ValueError('Legal retention approval is stale or from the future.')
        if not re.fullmatch(r'[0-9a-f]{64}', str(doc['archive_sha256'])):
            raise ValueError('Archive digest is invalid.')
        archive = _secure_file(doc['archive_path'])
        if not archive.stat().st_size:
            raise ValueError('Financial archive is empty.')
        digest = hashlib.sha256()
        with archive.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        if digest.hexdigest() != doc['archive_sha256']:
            raise ValueError('The archived artifact checksum does not match the retention evidence.')
        return {'required': True, 'verified_artifact': True,
                'authorization_reference': doc['approval_reference'],
                'archive_reference': doc['archive_reference'],
                'authorized_reviewer': doc['authorized_reviewer'],
                'archive_sha256': doc['archive_sha256'],
                'reviewed_at': doc['reviewed_at']}
    except (ValueError, TypeError, KeyError, OSError, json.JSONDecodeError):
        return {'required': True, 'verified_artifact': False, 'authorization_reference': None,
                'reason': 'Financial records exist. A current private legal-retention approval and checksum-verified archive for this Healthcare database are required. The application cannot determine legal compliance automatically.'}
