"""Credential-free deployment source checks shared by Docker and the migration CLI."""
import hashlib
import os
from pathlib import Path

from .migration_integrity import verify_sources

ROOT = Path(__file__).resolve().parents[1]


def migration_profile(workspace):
    if workspace == 'life':
        return 'life'
    if workspace != 'healthcare':
        raise ValueError('Unknown database workspace.')
    value = os.getenv('HEALTHCARE_MIGRATION_PROFILE', '').strip().lower()
    if os.getenv('APEX_ENV', '').strip().lower() == 'production' and value != 'cloud':
        raise ValueError('Production requires HEALTHCARE_MIGRATION_PROFILE=cloud. The uploaded local history is different from the verified DigitalOcean history.')
    value = value or 'local'
    if value not in {'local', 'cloud'}:
        raise ValueError('HEALTHCARE_MIGRATION_PROFILE must be local or cloud.')
    return value


def migration_directory(workspace):
    profile = migration_profile(workspace)
    if workspace == 'life':
        return ROOT/'SIERRA_LIFE'/'migrations_life'
    return ROOT/'SIERRA_HEALTHCARE'/('migrations_cloud' if profile == 'cloud' else 'migrations')


def source_digest(workspace):
    root=migration_directory(workspace)
    h=hashlib.sha256()
    # Include frozen schema SQL referenced by Life's initial migration.
    paths=[p for p in root.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix not in {'.pyc','.pyo'}]
    if workspace=='life':paths+=list((root.parent/'migrations/schema').glob('*.sql'))
    paths += sorted((ROOT/'apex_runtime').glob('*_0327.py'))
    paths += [ROOT/"apex_runtime/signal_schema_0330.py",ROOT/"apex_runtime/notification_schema_0337.py"]
    paths += [ROOT/'apex_runtime'/name for name in ('database.py','migration_integrity.py',
        'evolution.py','proof.py','overlap.py','release.py','source_validation.py')]
    paths += list((root.parent/'tools').glob('*.py'))
    for path in sorted(paths):
        h.update(str(path.relative_to(ROOT)).encode());h.update(path.read_bytes())
    return h.hexdigest()


def validate_source_integrity(workspace):
    """Offline source gate; no credentials or database connection are required."""
    source = verify_sources(ROOT)
    profile = migration_profile(workspace)
    key = 'life' if workspace == 'life' else 'healthcare_' + profile
    if key not in source['histories']:
        raise ValueError('The selected Healthcare migration profile is not included in this complete release.')
    return {'workspace': workspace, 'profile': profile, **source['histories'][key],
            'source_integrity': source['source_integrity'],
            'verified_file_count': source['verified_file_count'], 'source_digest': source_digest(workspace)}


