"""One WSGI application; two immutable, independently scoped Flask/ORM components."""
from pathlib import Path
from types import MappingProxyType
import importlib
import os

from dotenv import load_dotenv
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.test import Client
from werkzeug.wrappers import Response

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = MappingProxyType({'healthcare': 'SIERRA_HEALTHCARE.app', 'life': 'SIERRA_LIFE.app'})


class LocalTransport:
    """Retains signed, replay-checked API envelopes without loopback HTTP workers.

    Invocations get a fresh destination request/app context and destination session.
    No session, mapped entity, credentials or transaction crosses this boundary.
    """
    def __init__(self, applications):
        self.applications = MappingProxyType(dict(applications))

    def send(self, source, path, body, headers):
        from flask import current_app
        if source not in self.applications or current_app._get_current_object() is not self.applications[source]:
            raise RuntimeError('Integration source is not the current server-owned workspace.')
        if not path.startswith('/_integration/v1/'):
            raise RuntimeError('Only registered integration API operations may cross workspaces.')
        peer = 'life' if source == 'healthcare' else 'healthcare'
        # Never forward the caller's browser cookie, Authorization or database session.
        client = Client(self.applications[peer], Response, use_cookies=False)
        response = client.post(path, data=body, headers=headers, buffered=True,
                               environ_overrides={'apex.internal_transport': True})
        return response


class CombinedApplication:
    def __init__(self, applications):
        self.applications = MappingProxyType(dict(applications))
        self.wsgi = DispatcherMiddleware(applications['healthcare'], {'/life': applications['life']})
        from .configuration import boolean_setting
        if boolean_setting('APEX_TRUST_PROXY', False):
            # Enable only behind the single trusted App Platform ingress proxy.
            self.wsgi = ProxyFix(self.wsgi, x_for=1, x_proto=1, x_host=1)

    def __call__(self, environ, start_response):
        if environ.get('PATH_INFO') == '/healthz':
            return Response('APEX GEN2\n', content_type='text/plain')(environ, start_response)
        if environ.get('PATH_INFO') == '/readyz':
            from .readiness import databases_ready
            from .release import BUILD
            ready = databases_ready(self.applications)
            return Response('Ready\n' if ready else 'Not Ready\n', status=200 if ready else 503,
                            content_type='text/plain', headers={'Cache-Control': 'no-store','X-APEX-Rollout': BUILD, 'X-APEX-Schema-Protocol': 'expand-v1'})(environ, start_response)
        # Public callers cannot access infrastructure administration/API methods.
        # All legitimate calls use the authenticated in-process boundary above.
        path = environ.get('PATH_INFO', '')
        if path.startswith(('/_integration/', '/life/_integration/')):
            return Response('Not Found', status=404)(environ, start_response)
        from .request_observability import observe_stream
        return observe_stream(self.wsgi, environ, start_response)


def create_application(overrides=None):
    """Read deployment configuration once. Never mutate a global engine on switch."""
    load_dotenv(ROOT / '.env', override=False)
    # Fail before starting if both explicit business URLs name the same target.
    from .configuration import validate_targets, validate_production_configuration, workspace_config
    validate_targets()
    validate_production_configuration()
    applications = {}
    for name, package in PACKAGES.items():
        module = importlib.import_module(package)
        config = workspace_config(name)
        config.update((overrides or {}).get(name, {}))
        class Settings(module.Config):
            pass
        for key, value in config.items():
            setattr(Settings, key, value)
        application = module.create_app(Settings)
        from .documents.web import register as register_documents
        register_documents(application, name)
        # Configure this workspace's ORM relationships once before serving
        # traffic. Otherwise the first login and first Life handoff each
        # compile hundreds of mappers while the browser waits. No database
        # connection, user data or authorization is involved here.
        module.db.Model.registry.configure()
        application.config['APEX_COMBINED'] = True
        application.config['APPLICATION_ROOT'] = '/life' if name == 'life' else '/'
        application.config['SESSION_COOKIE_PATH'] = '/life' if name == 'life' else '/'
        application.config['REMEMBER_COOKIE_PATH'] = application.config['SESSION_COOKIE_PATH']
        # Compile code-owned table metadata once before this worker serves a
        # request. This reads source definitions only, never business tables or
        # an inactive workspace's records. Authorization remains request-scoped.
        try:
            with application.app_context():
                registry = importlib.import_module(package + '.modules.table_layouts.registry').TABLE_REGISTRY
                application.extensions['apex_table_metadata_revision'] = registry.revision
        except Exception as error:
            # Table customization is secondary. Its own endpoint reports a
            # retryable error while ordinary business pages remain available.
            application.logger.error('Table metadata preparation failed: workspace=%s error_type=%s', name, type(error).__name__)
        from .readiness import install
        install(application,name)
        from .workspace_tabs import install as install_tabs
        install_tabs(application)
        applications[name] = application
    transport = LocalTransport(applications)
    for application in applications.values():
        application.extensions['apex_transport'] = transport
    combined = CombinedApplication(applications)
    from .traffic_control import install as install_traffic_control
    install_traffic_control(combined)
    return combined
