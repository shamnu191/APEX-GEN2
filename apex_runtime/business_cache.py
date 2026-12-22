"""Authorized, revisioned business display windows (both independent workspaces).

No per-user response lives in application RAM. A reviewed dataset policy and a
signed, short-lived receipt bind each IndexedDB window to its exact request and
live authorization. PostgreSQL statement triggers advance local table clocks in
the business transaction, including bulk SQL and changes by another worker.
"""
from __future__ import annotations

from functools import lru_cache, wraps
from hashlib import sha256
from importlib import import_module
from pathlib import Path
import copy
import hashlib
import hmac
import json
import re

from flask import current_app, g, has_app_context, has_request_context, jsonify, make_response, request, render_template, url_for
from flask_login import current_user
from flask_wtf.csrf import generate_csrf
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy import bindparam, event, text

SCHEMA = '0329.1'
MAX_CURSOR = 6000  # below Gunicorn/ingress per-header limits
MAX_ROWS = 500
MAX_AGE = 86400
DENIED = re.compile(r'password|secret|credential|csrf|(?:^|_)token|authorization|session_cookie|private_key|client_secret|smtp|oauth|connection_string|database_url|signed_url|download_url', re.I)
IDENTITY = re.compile(r'(?:^id$|_id$)')
CSRF_MARKER = '__APEX_CURRENT_CSRF_TOKEN__'
VARIATIONS = ('Accept', 'X-APEX-Preview', 'X-APEX-Cards-Only', 'X-APEX-Results', 'X-Requested-With', 'X-Invoice-Fragment')


@lru_cache(maxsize=1)
def registry():
    value=json.loads((Path(__file__).parent/'catalog_data/business_cache_0304.json').read_text())
    for workspace in value['workspaces'].values():
        for policy in workspace['policies'].values():
            policy['sources']=workspace['source_profiles'][policy['sources_profile']]
    return value


def _module(namespace, name):
    return import_module(namespace + '.app.' + name)


def _hash(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), default=str).encode()).hexdigest()


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='apex-business-display-0304')


def _registered_policies(workspace, app=None):
    policies = registry()['workspaces'][workspace]['policies']
    if workspace == 'healthcare':
        # These local records are independently persistent. Do not rely on a
        # progress snapshot or dispatch row also being touched to invalidate
        # approved amendments, customer requests or receiving destinations.
        dependencies = {
            key: ('customer_factory_amendment', 'customer_factory_delivery_request',
                  'customer_factory_schedule_amendment', 'customer_factory_schedule_line')
            for key in ('procurement.my_orders', 'procurement.my_order_details',
                        'procurement.my_order_preview', 'procurement.pending_orders',
                        'procurement.open_orders', 'procurement.po_details')
        }
        for endpoints, sources in (
            (('inventory.pending_allocation',),
             ('supplier_responses', 'purchase_orders', 'purchase_order_lines',
              'purchase_order_dispatches', 'customer_factory_progress')),
            (tuple(key for key in policies if key.startswith(('warehouse_receipts.', 'local_factory_receiving.', 'shipments.'))),
             ('supplier_responses','customer_factory_progress','purchase_order_lines','purchase_orders')),
            (('procurement.purchase_orders', 'procurement.po_details', 'procurement.open_orders',
              'shipments.upcoming_shipments', 'warehouse_receipts.list_receipts'),
             ('customer_factory_schedule_amendment', 'customer_factory_schedule_line', 'customer_factory_progress')),
            (('procurement.my_orders', 'procurement.my_order_details', 'procurement.my_order_preview',
              'procurement.pending_orders', 'procurement.open_orders', 'procurement.po_details',
              'procurement.factory_delivery_view', 'procurement.purchase_orders'),
             ('warehouse_receipts','purchase_order_dispatches','purchase_order_dispatch_lines')),
            (('asn_booking.index', 'asn_booking.details', 'operations.booked_qty'),
             ('healthcare_guarantee_letter_asns', 'healthcare_guarantee_letter_asn_allocations')),
            (('warehouse_receipts.list_receipts', 'local_factory_receiving.local_order_details'),
             ('factory_dispatch_destination', 'warehouses')),
        ):
            for endpoint in endpoints:
                # A view can depend on more than one relationship family.
                # Adding receiving destinations must not discard its schedule
                # clocks, or leave a previously cached request/approval stale.
                dependencies[endpoint] = set(dependencies.get(endpoint, ())) | set(sources)
        policies = {key: dict(policy, sources=sorted(set(policy['sources']) |
                    set(dependencies.get(key, ())))) if key in dependencies else policy
                    for key, policy in policies.items()}
    if workspace == 'healthcare':
        policies = {k: dict(v, sources=sorted(set(v['sources']) | {'raw_lots'}))
                    if 'inventory_receipt_locations' in v['sources'] else v for k, v in policies.items()}
    if workspace == 'life':
        dependencies = {
            'warehouse_receipts.list_receipts': {'raw_requests','raw_lines','raw_dispatches','raw_lots'},
            'inventory.pending_allocation': {'flow_source_line','flow_work','flow_batch','flow_batch_allocation','raw_parts','raw_receipts','raw_lots','raw_links',
                                             'raw_requests','raw_dispatches','supplier_responses','purchase_orders',
                                             'purchase_order_lines','purchase_order_dispatches'}
        }
        policies = {key: dict(policy, sources=sorted(set(policy['sources']) | dependencies[key]))
                    if key in dependencies else policy for key,policy in policies.items()}
    app=app or (current_app if has_app_context() else None)
    if app is not None:
        extra=app.extensions.get('apex_business_cache_registered',{}).get(workspace,{})
        if extra:
            merged = {**policies,**extra}
            if workspace == 'life' and 'flow.orders' in extra:
                from SIERRA_LIFE.app.modules.flow.material_inventory import CACHE_COMMITMENT_SOURCES
                for key in ('inventory.list_inventory','inventory.inventory_summary',
                            'inventory.inventory_summary_details','inventory.inventory_details','inventory.item_analysis'):
                    if key in merged:
                        deps={'flow_raw_lot','flow_production_booking','flow_production_order','flow_reservation',
                              'flow_item','item_measurement_units','locations','warehouses','inventory_receipts',
                              'inventory_receipt_locations','stock_activities','inventory_stock_removals'}
                        deps.update(CACHE_COMMITMENT_SOURCES)
                        merged[key]=dict(merged[key],sources=sorted(set(merged[key]['sources'])|deps),
                                         requires_window_authorization=True)
                        # Reviewed display fields only. The action context and
                        # its live quantity/permission checks remain no-store.
                        catalog = registry()['workspaces']['life']
                        approved = set(merged[key].get('fields', ()))
                        if 'fields' not in merged[key]:
                            approved.update(catalog['common_fields'])
                            approved.update(catalog['fields'][merged[key]['fields_profile']])
                        merged[key]['fields'] = sorted(approved | {'stock_issue_is_control', 'stock_actions_url'})
                for key in ('factory.order_requests','factory.confirmed_orders','operations.order_tracking'):
                    if key in policies:
                        sources = set(policies[key]['sources']) | set(extra['flow.orders']['sources'])
                        merged[key] = dict(policies[key], sources=sorted(sources), factory_scope=True,
                                           requires_window_authorization=True)
            return merged
    return policies


def _policies(workspace, app=None):
    from .selective_cache import select_policies
    owner = app or (current_app._get_current_object() if has_app_context() else None)
    if owner is not None and 'apex_selective_policies' in owner.extensions:
        return owner.extensions['apex_selective_policies']
    result = select_policies(_registered_policies(workspace, owner), workspace)
    if owner is not None and owner.extensions.get('apex_business_cache_installed'):
        owner.extensions['apex_selective_policies'] = result
    return result


def register_dataset(app, workspace, policy):
    """Code-owned registration for a future approved read, before ``install``.

    Registration never grants access or creates a database. The original route
    must enforce its endpoint/record permissions, and a forward migration must
    register every source clock. Unknown fields and missing clocks fail closed.
    """
    if workspace not in {'healthcare','life'} or app._got_first_request or app.extensions.get('apex_business_cache_installed'):
        raise ValueError('Register reviewed datasets during workspace startup.')
    required={'key','endpoint','methods','format','sources','fields','authorization','read_only'}
    if not isinstance(policy,dict) or not required.issubset(policy) or policy['read_only'] is not True:
        raise ValueError('An explicit read-only dataset, field, source and authorization policy is required.')
    value=copy.deepcopy(policy)
    if (not re.fullmatch(r'[a-z][a-z0-9_]*\.[a-zA-Z0-9_]+',value['key'])
        or not value['authorization'] or not value['methods']
        or not set(value['methods'])<={'GET','POST'} or value['format'] not in {'json','html','mixed'}
        or any(not re.fullmatch(r'[a-z][a-z0-9_]*',s) for s in value['sources'])
        or any(not isinstance(f,str) or DENIED.search(f) or f in {'__proto__','prototype','constructor'} for f in value['fields'])):
        raise ValueError('Invalid or sensitive business dataset policy.')
    if value['endpoint'] not in app.view_functions:
        raise ValueError('Register the existing authorized route before its dataset.')
    extras=app.extensions.setdefault('apex_business_cache_registered',{}).setdefault(workspace,{})
    if value['key'] in registry()['workspaces'][workspace]['policies'] or value['key'] in extras:
        raise ValueError('Duplicate stable business dataset identity.')
    value.update(schema=304,max_bytes=min(int(value.get('max_bytes',8*1024*1024)),8*1024*1024))
    value.setdefault('requires_window_authorization',True)
    extras[value['key']]=value
    app.extensions.pop('apex_business_cache_public',None)


def _can_read(namespace, workspace, endpoint, method='GET'):
    if not current_user.is_authenticated or not current_user.is_active or current_user.must_change_password:
        return False
    from .submodule_access import endpoint_access
    if not endpoint_access(current_user, workspace, endpoint, method=method):
        return False
    security = _module(namespace, 'core.security')
    rules = _module(namespace, 'core.permissions').endpoint_policy(endpoint, method)
    if rules:
        return security.has_any_permission(current_user, rules)
    # Reviewed read endpoints without an explicit legacy policy inherit only
    # their installed submodule boundary. Admin is never inferred this way.
    return not endpoint.startswith('admin.') or bool(current_user.is_admin)


def _source_versions(db, sources):
    if not sources:
        return {}
    stmt = text('SELECT source_table,revision FROM browser_cache_sources WHERE source_table IN :sources').bindparams(bindparam('sources', expanding=True))
    rows = db.session.execute(stmt, {'sources': tuple(sorted(set(sources)))}).all()
    found = {row[0]: str(row[1]) for row in rows}
    if set(found) != set(sources):
        raise RuntimeError('Business cache schema is incomplete. Run the reviewed workspace migration.')
    if 'delivery_request_offers' in sources:
        # Match each workspace's existing active-offer predicate. Healthcare
        # has removal-review holds; Life has no removal-run column or workflow.
        # Indexed status/date probes advance the token at the next deadline.
        probes = ["""(SELECT expires_at FROM delivery_request_offers
             WHERE status='AWAITING_RESPONSE' AND expires_at>CURRENT_TIMESTAMP
             ORDER BY expires_at LIMIT 1)"""]
        offers = db.metadata.tables['delivery_request_offers']
        if 'inventory_removal_run_id' in offers.c:
            probes.append("""(SELECT expires_at FROM delivery_request_offers
             WHERE status='CHANGES_REQUESTED' AND inventory_removal_run_id IS NOT NULL
               AND expires_at>CURRENT_TIMESTAMP ORDER BY expires_at LIMIT 1)""")
        deadline=db.session.scalar(text('SELECT min(expires_at)::text FROM (' +
            ' UNION ALL '.join(probes) + ') upcoming'))
        found['__offer_deadline__']=deadline or ''
    return found


def _available_sources(workspace):
    return set().union(*(set(p['sources']) for p in _policies(workspace).values())) | set(registry()['security_sources'])


def _security_versions(namespace, workspace):
    # These clocks contain no credentials or grants. Changes to any assignment
    # invalidate authorization scope before an old row can be displayed.
    db = _module(namespace, 'extensions').db
    sources = set(registry()['workspaces'][workspace]['security_sources']) - {
        'users','user_module_permissions','user_submodule_grants','user_workspace_access_states'}
    if workspace=='life':
        sources.update(('flow_profile','flow_team_access','flow_customer_access','flow_line','flow_item'))
    # Account flags are already read from this user's current login; hash only
    # this user's canonical grants, not every user's login/theme timestamps.
    from .user_access import local_grants
    presentation=db.session.execute(text("""SELECT id,md5(coalesce(ui_preferences::text,''))
        FROM user_dashboard_layouts WHERE user_id=:id"""),{'id':current_user.id}).first()
    return {'relationships':_source_versions(db,sources),'grants':local_grants(current_user),
            # One indexed owner row; no full preference/business response is
            # stored in app RAM and other users' settings never invalidate this
            # user's partition. The content digest detects updates and deletion.
            'presentation':list(presentation) if presentation else None,
            'shell':{name:getattr(current_user,name,None) for name in
                     ('navigation_mode','sidebar_collapsed','sidebar_structure_mode','sidebar_preference_version','appearance_theme','quick_module_limit')}}


def augment_context(context, namespace, workspace):
    """Only called after the workspace's existing live session authorization."""
    result = dict(context)
    result.update(schema=SCHEMA, dataset_version=304, version=304,
                  max_bytes=10*1024*1024*1024, default_max_bytes=10*1024*1024*1024,
                  capacity_options_mb=[10,25,50,100,250,500,1024,2048,5120,10240])
    result.pop('max_queries', None)
    result.pop('max_entries', None)
    result.pop('business_policies',None)
    result['allowed_business_datasets'] = []
    identity_display=_module(namespace,'core.identity_presentation').login_presentation(current_user)
    result['shared_user_id']=identity_display['shared_login_id']
    family_origin=current_app.config.get('APP_BASE_URL') or request.host_url.rstrip('/')
    family_key=str(current_app.config.get('FEDERATION_SERVICE_KEY') or current_app.secret_key)
    result['deployment_family']=hmac.new(family_key.encode(),family_origin.encode(),hashlib.sha256).hexdigest()[:32]
    # Staff status does not imply unrestricted record ownership (Tasks, for
    # example). Every non-admin waits for the original window authorization.
    result['requires_window_authorization'] = True
    result['csrf_token'] = generate_csrf()  # ephemeral; client NEVER persists context
    try:
        security = _security_versions(namespace, workspace)
        db = _module(namespace, 'extensions').db
        identity = g.get('apex_verified_identity')
        if not identity:
            row = db.session.execute(text('SELECT workspace, instance_id::text FROM apex_database_identity WHERE id=1')).one()
            if row[0] != workspace:
                raise RuntimeError('Business cache workspace identity does not match.')
            identity = row[1]
        result['database_identity']=str(identity)
        result['deployment']=_hash([result['deployment'],str(identity)])[:32]
    except Exception:
        # A rolled-back savepoint leaves the request's read session usable on
        # deployments not yet migrated. Ordinary online business reads continue.
        db = _module(namespace, 'extensions').db
        if not (db.session.new or db.session.dirty or db.session.deleted):
            db.session.rollback()
        result['business_cache_available'] = False
        return result
    result['scope'] = _hash([result['scope'], security])
    # The session bootstrap needs the complete authorized catalog. Ordinary
    # conditional reads already checked their exact endpoint; don't recompute
    # hundreds of unrelated endpoint decisions for each 304 response.
    if request.endpoint == 'browser_cache.session_context':
        allowed = {p['key'] for p in _policies(workspace).values()
                   if p['endpoint'] in current_app.view_functions and
                   _can_read(namespace, workspace, p['endpoint'], p['methods'][0])}
        # Routing/shape policy is code-owned and already in the verified page.
        # Transmit only the live allowed identities instead of repeating tens
        # of kilobytes of identical route metadata on every module opening.
        result['allowed_business_datasets'] = sorted(allowed)
    result['business_cache_available'] = True
    return result


def public_policies(app, workspace):
    """Code-owned public routing/shape metadata, never grants or business data."""
    cached = app.extensions.get('apex_business_cache_public')
    if cached is not None:
        return cached
    result = []
    for p in _policies(workspace,app).values():
        if p.get('live_transfer'):
            # A peer stock window and its single-use submission key cannot
            # be reconstructed from a local cached page. Keep dependency
            # registration and the authorized local revision feed.
            continue
        if p['endpoint'] not in app.view_functions:
            continue
        for rule in app.url_map.iter_rules(p['endpoint']):
            if not set(rule.methods) & set(p['methods']):
                continue
            # Mounted Life paths retain their own namespace.
            prefix = '/life' if workspace == 'life' else ''
            pattern = re.escape(prefix + str(rule))
            pattern = re.sub(r'<(?:int:)?[A-Za-z_][A-Za-z_0-9]*>', r'[A-Za-z0-9_-]+', pattern)
            pattern = re.sub(r'<(?:path|string):[A-Za-z_][A-Za-z_0-9]*>', r'[^?]+', pattern)
            result.append({'dataset':p['key'],'pattern':'^'+pattern+'$',
                           'methods':p['methods'],'schema':304,'format':p['format'],
                           'max_bytes':p['max_bytes'],'page':bool(p.get('page')),
                           'facets_only':bool(p.get('facets_only')),
                           'dependency_group':p.get('sources_profile',p['key']),
                           'requires_window_authorization':bool(p.get('requires_window_authorization'))})
    app.extensions['apex_business_cache_public'] = result
    return result


def _context(namespace):
    return _module(namespace, 'modules.browser_cache.services').cache_context(current_user)


def _request_identity(context, policy):
    body = request.get_json(silent=True) if request.method == 'POST' else None
    if body is not None and len(request.get_data(cache=True)) > 256*1024:
        raise ValueError('This display query is too large for a reusable window.')
    return _hash({'partition':{k:context[k] for k in ('user_id','deployment','workspace','scope','schema')},
                  'dataset':policy['key'],'path':request.path,'method':request.method,
                  'query':sorted((k,request.args.getlist(k)) for k in request.args), 'body':body,
                  'view':[(k,request.headers.get(k,'')) for k in VARIATIONS]})


def _read_receipt(raw, identity):
    if not raw or len(raw) > MAX_CURSOR:
        return None
    try:
        value = _signer().loads(raw, max_age=MAX_AGE)
        if isinstance(value,dict) and value.get('identity') == identity:
            return value
    except BadData:
        pass
    return None


def _revision_epoch():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    day = datetime.now(ZoneInfo(current_app.config.get('APP_TIMEZONE','Asia/Riyadh'))).date().isoformat()
    return [day,SCHEMA,current_app.extensions.get('apex_asset_manifest',{}).get('version','')]


def _revision(db, policy, versions=None):
    return _hash([versions if versions is not None else _source_versions(db, policy['sources']),_revision_epoch()])


_SMART_SOURCES = {
    'inventory.list_inventory': ('inventory_receipts','inventory_receipt_locations','items','suppliers','item_types','locations','warehouses'),
    'inventory.inventory_summary': ('inventory_receipts','inventory_receipt_locations','items','suppliers','item_types','locations','warehouses'),
    'inventory.item_analysis': ('items','suppliers','item_types','warehouses'),
    'operations.order_tracking': ('operations_order_lines','operations_orders','items','item_types','po_types','sales_areas','sales_profiles','users'),
    'operations.booked_qty': (),
    'asn_booking.index': (),
}


def _query_policy(policy):
    """Metadata drafts depend on master relationships, never stock ledgers."""
    if (not policy.get('factory_scope') and request.args.get('_smart')=='1' and request.args.get('_facets')=='1'
        and policy['endpoint'] in _SMART_SOURCES):
        return {**policy,'sources':list(_SMART_SOURCES[policy['endpoint']])}
    return policy


# Reviewed one-record serializers. Every unrelated dependency must be unchanged
# before the indexed journal may prove that this exact detail is unchanged.
DETAIL_SOURCES = {
    'items.item_details': ('items','item_id'),
    'suppliers.supplier_details': ('suppliers','supplier_id'),
    'item_types.item_type_details': ('item_types','item_type_id'),
    'po_types.details': ('po_types','type_id'),
    'facility_types.details': ('facility_types','type_id'),
    'hospitals.hospital_details': ('hospitals','hospital_id'),
    'hospital_codes.code_details': ('hospital_item_codes','mapping_id'),
    'warehouses.warehouse_details': ('warehouses','warehouse_id'),
    'locations.location_details': ('locations','location_id'),
}


def _unchanged_detail(db,policy,previous,versions):
    spec=DETAIL_SOURCES.get(policy['endpoint'])
    old=previous.get('versions') if previous else None
    if not spec or not isinstance(old,dict) or set(old)!=set(versions):
        return False
    if previous.get('epoch')!=_revision_epoch():
        return False
    source,argument=spec
    changed={key for key in versions if versions[key]!=old.get(key)}
    if changed!={source}:
        return False
    before,after=int(old[source]),int(versions[source])
    if before>=after or after-before>=128:
        return False  # controlled refresh after the bounded journal horizon
    identity=(request.view_args or {}).get(argument)
    if not isinstance(identity,int) or not 0<identity<=9223372036854775807:
        return False
    changed_record=db.session.scalar(text('''SELECT EXISTS (
        SELECT 1 FROM browser_cache_changes c
        JOIN browser_cache_sources s ON s.id=c.source_id
        WHERE s.source_table=:source AND c.revision>:before
          AND (c.record_id=:identity OR c.operation='R'))'''),
        {'source':source,'before':before,'identity':identity})
    return not changed_record and _source_versions(db,policy['sources'])==versions


def _safe_json(raw, allowed, *, depth=0, key=''):
    if depth > 35:
        raise ValueError('Deep display payload not approved.')
    if isinstance(raw,dict):
        out = {}
        for name,value in raw.items():
            if not isinstance(name,str) or DENIED.search(name) or name in {'__proto__','prototype','constructor'}:
                raise ValueError('Sensitive or unknown display field.')
            # Dynamic dictionaries may use permanent numeric record IDs. Every
            # other field must be in this dataset's frozen reviewed vocabulary.
            if name not in allowed and not re.fullmatch(r'[1-9][0-9]{0,18}',name):
                raise ValueError('Unregistered display field: '+name[:80])
            out[name] = _safe_json(value,allowed,depth=depth+1,key=name)
        return out
    if isinstance(raw,list):
        if len(raw) > 2000:
            raise ValueError('Unbounded display collection.')
        if key.endswith('_ids') or key == 'ids':
            return [str(v) if isinstance(v,int) and not isinstance(v,bool) else _safe_json(v,allowed,depth=depth+1) for v in raw]
        return [_safe_json(value,allowed,depth=depth+1) for value in raw]
    if isinstance(raw,int) and not isinstance(raw,bool) and (IDENTITY.search(key) or abs(raw)>9007199254740991):
        return str(raw)
    if isinstance(raw,str) and len(raw)>1024*1024:
        raise ValueError('Unbounded display text.')
    if isinstance(raw,str):
        csrf=getattr(g,'csrf_token',None)
        if csrf:
            raw=raw.replace(str(csrf),CSRF_MARKER)
        if re.search(r'<[A-Za-z]',raw):
            raw=_scrub_html(raw)
    return raw


def _pointer(path, key):
    return path+'/'+str(key).replace('~','~0').replace('/','~1')


def _windows(payload):
    windows = {}
    remaining = [MAX_ROWS]
    def walk(value,path=''):
        if isinstance(value,list) and value and len(value)<=remaining[0] and all(
            isinstance(row,dict) and re.fullmatch(r'[1-9][0-9]{0,18}',str(row.get('id',''))) for row in value):
            ids=[str(row['id']) for row in value]
            if len(ids)==len(set(ids)):
                remaining[0]-=len(value)
                windows[path]=value
                return {'__apex_window__':path}
        if isinstance(value,dict):return {k:walk(v,_pointer(path,k)) for k,v in value.items()}
        # Arrays with no permanent identity are metadata, never record indexes.
        if isinstance(value,list):return [walk(v,_pointer(path,i)) for i,v in enumerate(value)]
        return value
    skeleton=walk(payload)
    hashes={path:{str(row['id']):_hash(row)[:24] for row in rows} for path,rows in windows.items()}
    return skeleton,windows,hashes


def _scrub_html(body):
    """Approved server-rendered list/detail templates, never browser form state.

    A CSRF value is hydrated from the newly verified session in memory. No
    login/security/email/upload template is registered. All executable code is
    the existing code-owned template/asset version bound into the receipt.
    """
    csrf = str(generate_csrf())
    body = body.replace(csrf, CSRF_MARKER)
    body = re.sub(r'(<input\b[^>]*type=["\']password["\'][^>]*\bvalue=)["\'][^"\']*["\']',r'\1""',body,flags=re.I)
    # Flash messages can contain one-time passwords even when the destination
    # itself is an approved business register. Never persist a flashed page.
    if re.search(r'class=["\'][^"\']*\balerts\b',body):
        raise ValueError('Flash message responses are not persistent business data.')
    if re.search(r'(?:access_token|refresh_token|temporary_password|client_secret|password_hash|form_token|client_token|reply_token|workflow_token|state_token|request_key|idempotency_key)["\']?\s*[:=]',body,re.I):
        raise ValueError('Sensitive template state.')
    from html.parser import HTMLParser
    class SafePage(HTMLParser):
        def handle_starttag(self,tag,attrs):
            for name,value in attrs:
                token_name=name.lower().replace('-','_')
                if name.lower()=='name' and tag.lower()=='input':
                    token_name=(value or '').lower().replace('-','_')
                if ('token' in token_name or 'nonce' in token_name or
                    token_name.endswith(('request_key','idempotency_key','operation_key'))):
                    if 'csrf' not in token_name:
                        raise ValueError('One-time action forms require fresh online data.')
                if value and re.search(r'[?&](?:X-Amz-(?:Signature|Credential)|access_token|refresh_token|signature|auth_token)=',value,re.I):
                    raise ValueError('Signed private URLs are not persistent display data.')
    SafePage().feed(body)
    return body


def _headers(response, context, policy, revision, receipt, etag):
    response.headers['Cache-Control']='no-store, private'
    response.headers['X-APEX-Business-Cache']='safe'
    response.headers['X-APEX-Business-Dataset']=policy['key']
    response.headers['X-APEX-Business-Scope']=context['scope']
    response.headers['X-APEX-Lookup-Scope']=context['scope']
    response.headers['X-APEX-Cache-Schema']=context['schema']
    response.headers['X-APEX-Workspace']=context['workspace']
    response.headers['X-APEX-Business-Revision']=revision
    response.headers['X-APEX-Business-Cursor']=receipt
    response.set_etag(etag)
    response.vary.add('Cookie')
    response.vary.add('X-APEX-Business-Read')
    return response


def session_response(context):
    """Validate the live context on every request; omit unchanged policy bytes."""
    import time
    etag=_hash([{k:v for k,v in context.items() if k!='csrf_token'},int(time.time()//300)])
    response=make_response('',304) if request.if_none_match.contains(etag) else jsonify(context)
    response.set_etag(etag)
    response.headers['Cache-Control']='no-store, private'
    response.vary.add('Cookie')
    return response


def _navigation_shell(namespace,workspace,policy):
    if (not policy.get('page') or request.method!='GET' or request.headers.get('X-APEX-Business-Read')
        or request.headers.get('X-Requested-With') or request.headers.get('X-APEX-Preview')
        or request.args.get('_apex_live')=='1' or request.args.get('_facets')=='1'
        or request.cookies.get('apex_business_cache_'+workspace)!='1'
        or ('text/html' not in request.headers.get('Accept','') and request.headers.get('Sec-Fetch-Dest')!='document')):
        return None
    if not _can_read(namespace,workspace,policy['endpoint']):
        return None
    try:
        context=_context(namespace)
    except PermissionError:
        return None  # original protected route supplies its normal denial
    if not context.get('business_cache_available') or not context.get('enabled'):
        return None
    policies=[p for p in public_policies(current_app,workspace) if p['dataset']==policy['key']]
    config={'sessionUrl':url_for('browser_cache.session_context'),
            'lookupBase':url_for('browser_cache.lookup',dataset='__dataset__').replace('__dataset__',''),
            'revisionsUrl':url_for('browser_cache.business_revisions'),
            'logoutPath':url_for('auth.logout'),'workspace':workspace,'businessPolicies':policies}
    response=make_response(render_template('browser_cache/loading.html',cache_configuration=config,
        cache_workspace=workspace,cache_user_id=context['user_id']))
    response.headers['Cache-Control']='no-store, private'
    return response


def install(app, db, namespace, workspace):
    """Register after existing guards. Each wrapper runs AFTER blueprint hooks.

    Only a signed prior successful response can avoid the original view. Cold
    requests and changed revisions always execute every original record guard.
    """
    policies=_policies(workspace,app)
    app.extensions['apex_selective_policies'] = policies
    _install_commit_invalidation(app,db,workspace,policies)
    for policy in policies.values():
        endpoint=policy['endpoint']
        if policy.get('live_transfer'):
            continue
        if endpoint not in app.view_functions:
            continue
        original=app.view_functions[endpoint]
        def wrap(view,policy):
            @wraps(view)
            def cached_view(*args,**kwargs):
                effective_policy=_query_policy(policy)
                return execute(view,effective_policy,*args,**kwargs)
            def execute(view,policy,*args,**kwargs):
                if (request.method not in policy['methods'] or request.headers.get('X-APEX-Business-Read')!='1'
                    or (policy.get('facets_only') and request.args.get('_facets')!='1')
                    or not _can_read(namespace,workspace,policy['endpoint'],request.method)):
                    return view(*args,**kwargs)
                try:
                    context=_context(namespace)
                    if not context.get('enabled') or not context.get('business_cache_available'):
                        return view(*args,**kwargs)
                    identity=_request_identity(context,policy)
                    # Optional cache metadata must not leave PostgreSQL's
                    # transaction aborted before the authoritative view runs.
                    # Preserve any earlier request work outside this savepoint.
                    with db.session.begin_nested():
                        versions=_source_versions(db,policy['sources'])
                        revision=_revision(db,policy,versions)
                        previous=_read_receipt(request.headers.get('X-APEX-Business-Cursor',''),identity)
                        if previous and previous.get('revision')==revision and request.if_none_match.contains(previous.get('etag','')):
                            response=make_response('',304)
                            return _headers(response,context,policy,revision,request.headers['X-APEX-Business-Cursor'],previous['etag'])
                        if (previous and request.if_none_match.contains(previous.get('etag',''))
                            and _unchanged_detail(db,policy,previous,versions)):
                            receipt=_signer().dumps({**previous,'revision':revision,'versions':versions})
                            return _headers(make_response('',304),context,policy,revision,receipt,previous['etag'])
                except PermissionError:
                    return jsonify(ok=False,error='This display is no longer authorized.',purge=True),403
                except Exception as exc:
                    app.logger.info('Business display cache bypass: endpoint=%s reason=%s',policy['endpoint'],type(exc).__name__)
                    return view(*args,**kwargs)
                response=make_response(view(*args,**kwargs))
                if response.status_code!=200 or response.is_streamed or response.direct_passthrough:
                    return response
                body=response.get_data()
                # Never persist a whole authenticated document, including its
                # live navigation, CSRF fields, notifications and user shell.
                if response.mimetype=='text/html' and re.search(br'<!doctype|<html(?:\s|>)',body[:4096],re.I):
                    return response
                if len(body)>policy['max_bytes']:
                    return response
                try:
                    with db.session.begin_nested():
                        current_revision=_revision(db,policy)
                except PermissionError:
                    return jsonify(ok=False,error='This display is no longer authorized.',purge=True),403
                except Exception as exc:
                    app.logger.info('Business display revision bypass: endpoint=%s reason=%s',policy['endpoint'],type(exc).__name__)
                    return response
                try:
                    # A concurrent write during a display read can never certify
                    # that old payload with a newer revision. Discard this cache
                    # attempt; the authoritative response remains usable online.
                    if revision!=current_revision:
                        return response
                    hashes={}
                    if response.is_json:
                        catalog=registry()['workspaces'][workspace]
                        allowed=set(policy['fields']) if 'fields' in policy else set(catalog['common_fields'])|set(catalog['fields'][policy['fields_profile']])
                        if policy['endpoint']=='items.item_details':
                            allowed.update(('item_version','stock_uom','stock_label','stock_confirmed','factory_order_uom','catalog_product'))
                        payload=_safe_json(response.get_json(),allowed)
                        if isinstance(payload,dict) and payload.get('ok') is False:
                            return response
                        skeleton,windows,hashes=_windows(payload)
                        etag=_hash([identity,revision,payload])
                        if previous and isinstance(previous.get('rows'),dict) and windows:
                            delta={}
                            for path,rows in windows.items():
                                old=previous['rows'].get(path,{})
                                new=hashes[path]
                                delta[path]={'records':[row for row in rows if old.get(str(row['id']))!=new[str(row['id'])]],
                                             'order':[str(row['id']) for row in rows],
                                             'removed':[rid for rid in old if rid not in new]}
                            envelope={'apex_business_delta':1,'base':'"'+previous['etag']+'"','skeleton':skeleton,'windows':delta}
                            # Sparse changes only; don't inflate a tiny snapshot.
                            if len(json.dumps(envelope))<len(json.dumps(payload)):
                                payload=envelope
                        response.set_data(app.json.dumps(payload))
                    elif response.mimetype=='text/html' and policy['format'] in {'html','mixed'}:
                        html=_scrub_html(body.decode(response.charset if hasattr(response,'charset') else 'utf-8'))
                        etag=_hash([identity,revision,html])
                        response.set_data(html)
                    else:
                        return response
                    receipt=_signer().dumps({'identity':identity,'revision':revision,'etag':etag,'rows':hashes,
                                           'versions':versions if policy['endpoint'] in DETAIL_SOURCES else {},'epoch':_revision_epoch()})
                    if len(receipt)>MAX_CURSOR:
                        receipt=_signer().dumps({'identity':identity,'revision':revision,'etag':etag,'rows':{},
                                               'versions':versions if policy['endpoint'] in DETAIL_SOURCES else {},'epoch':_revision_epoch()})
                    return _headers(response,context,policy,revision,receipt,etag)
                except (ValueError,TypeError,UnicodeError) as exc:
                    app.logger.info('Business display policy bypass: endpoint=%s reason=%s',policy['endpoint'],str(exc)[:140])
                    return response
            return cached_view
        app.view_functions[endpoint]=wrap(original,policy)

    @app.context_processor
    def business_cache_configuration():
        return {'business_cache_public_policies':public_policies(app,workspace)}
    app.extensions['apex_business_cache_installed']=True


def revisions(namespace, workspace):
    keys=request.args.getlist('dataset')
    if not keys:
        keys=[k for k in request.args.get('datasets','').split(',') if k]
    if not keys or len(set(keys))>32:
        return jsonify(ok=False,error='Choose between one and 32 registered datasets.'),400
    context=_context(namespace)
    policies=_policies(workspace)
    if any(key not in policies or not _can_read(namespace,workspace,policies[key]['endpoint'],policies[key]['methods'][0]) for key in keys):
        return jsonify(ok=False,error='These display datasets are no longer authorized.',purge=True),403
    db=_module(namespace,'extensions').db
    sources=set().union(*(set(policies[key]['sources']) for key in keys))
    versions=_source_versions(db,sources)
    epoch=_revision_epoch()
    values={key:_hash([{s:versions[s] for s in list(policies[key]['sources'])+
                       (['__offer_deadline__'] if 'delivery_request_offers' in policies[key]['sources'] else [])},epoch]) for key in keys}
    return jsonify(ok=True,scope=context['scope'],workspace=workspace,schema=context['schema'],revisions=values)


def _install_commit_invalidation(app,db,workspace,policies):
    """Notify this device only after a real commit; PostgreSQL tracks peers.

    Collect compact source names from this transaction's pending journal, never
    business rows. A failed optional notification lookup cannot abort a business
    transaction; clock-based synchronization remains authoritative.
    """
    marker='apex_business_sources_'+workspace
    sources=sorted(set().union(*(set(p['sources']) for p in policies.values())))
    def active(session):
        return (has_request_context() and current_app._get_current_object() is app
                and request.method not in {'GET','HEAD','OPTIONS'}
                and request.cookies.get('apex_business_cache_'+workspace)=='1'
                and not session.in_nested_transaction())
    def before_commit(session):
        if not active(session):
            return
        session.info.pop(marker,None)
        session.flush()
        connection=session.connection()
        try:
            # This savepoint belongs to the Connection, not a nested Session
            # commit. It cannot publish an invalidation or recurse these hooks.
            with connection.begin_nested():
                names=set(connection.scalars(text('''SELECT s.source_table FROM browser_cache_pending p
                    JOIN browser_cache_sources s ON s.id=p.source_id
                    WHERE p.transaction_id=txid_current_if_assigned()
                    AND s.source_table IN :sources''').bindparams(bindparam('sources', expanding=True)),
                    {'sources': sources}))
            if names:
                session.info[marker]=names
        except Exception as exc:
            app.logger.info('Business cache notification deferred to revision sync: %s',type(exc).__name__)
    def after_commit(session):
        if not active(session):
            return
        names=session.info.pop(marker,set())
        if names:
            prior=getattr(g,marker,set())
            setattr(g,marker,prior|names)
    def after_rollback(session):
        session.info.pop(marker,None)
    event.listen(db.session.session_factory,'before_commit',before_commit)
    event.listen(db.session.session_factory,'after_commit',after_commit)
    event.listen(db.session.session_factory,'after_rollback',after_rollback)
    @app.after_request
    def committed_groups(response):
        names=getattr(g,marker,set())
        if names:
            groups={p.get('sources_profile',p['key']) for p in policies.values() if names.intersection(p['sources'])}
            if groups:
                response.headers['X-APEX-Business-Invalidated-Groups']=json.dumps(sorted(groups),separators=(',',':'))
        return response
