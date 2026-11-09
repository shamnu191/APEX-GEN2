"""Optional persistent product-image settings for each independent workspace."""
from __future__ import annotations

import os
import re
from urllib.parse import urlsplit


def spaces_configuration(workspace):
    if workspace not in {'healthcare', 'life'}:
        raise ValueError('Unknown product-image workspace.')

    def setting(name, default=''):
        return os.getenv(f'{workspace.upper()}_{name}', os.getenv(name, default)).strip()

    values = {name: setting(name) for name in (
        'SPACES_BUCKET', 'SPACES_REGION', 'SPACES_ACCESS_KEY_ID',
        'SPACES_SECRET_ACCESS_KEY', 'SPACES_ENDPOINT_URL',
    )}
    prefix = setting('SPACES_PREFIX', 'apex-gen2').strip('/')
    if '\\' in prefix or any(part in {'.', '..'} for part in prefix.split('/')):
        raise RuntimeError('SPACES_PREFIX must be a relative object prefix without parent traversal.')
    values['SPACES_PREFIX'] = prefix
    required = tuple(values[name] for name in (
        'SPACES_BUCKET', 'SPACES_REGION', 'SPACES_ACCESS_KEY_ID', 'SPACES_SECRET_ACCESS_KEY',
    ))
    if any(required) and not all(required):
        raise RuntimeError(f'{workspace.title()} Spaces requires bucket, region, access key and secret together.')
    if all(required):
        if not re.fullmatch(r'[a-z0-9-]+', values['SPACES_REGION']):
            raise RuntimeError('SPACES_REGION must be a valid region identifier.')
        endpoint = values['SPACES_ENDPOINT_URL']
        if endpoint:
            parsed = urlsplit(endpoint)
            if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
                    or parsed.path not in ('', '/') or parsed.query or parsed.fragment):
                raise RuntimeError('SPACES_ENDPOINT_URL must be an HTTPS origin without credentials or a path.')
    return values
